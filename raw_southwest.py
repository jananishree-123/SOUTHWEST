"""
Southwest Fare Intelligence Suite — Core Scrape Engine
Version: 2.0.0 (B2B Production)

Usage:
  python raw_southwest.py DAL HOU 06/15/2026
  python raw_southwest.py DAL HOU 06/15/2026 --json-output
  python raw_southwest.py DAL HOU 06/15/2026 --no-dashboard
  python raw_southwest.py DAL HOU 06/15/2026 --no-excel --no-validate
"""

# ── Stdlib ────────────────────────────────────────────────────────────────────
import argparse
import csv
import io
import json
import os
import random
import re
import sys
import time
from collections import deque
from datetime import datetime

# ── UTF-8 safety (Windows terminals) ─────────────────────────────────────────
if sys.stdout.encoding and sys.stdout.encoding.lower() != "utf-8":
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
if sys.stderr.encoding and sys.stderr.encoding.lower() != "utf-8":
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")

# ── Third-party ───────────────────────────────────────────────────────────────
from seleniumbase import SB
from rich import box
from rich.columns import Columns
from rich.console import Console
from rich.layout import Layout
from rich.live import Live
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

# ── Local modules ─────────────────────────────────────────────────────────────
from stats_tracker import StatsTracker
from validator import validate_csv
from excel_exporter import export_to_excel
from airports import validate_airport, get_airport_display

# ── Optional AI parser ────────────────────────────────────────────────────────
try:
    import ollama
except ImportError:
    ollama = None


# ═══════════════════════════════════════════════════════════════════════════════
# ARG PARSING
# ═══════════════════════════════════════════════════════════════════════════════
def parse_args():
    p = argparse.ArgumentParser(
        description="Southwest Fare Intelligence — Core Scrape Engine"
    )
    p.add_argument("origin",      nargs="?", default=None, help="Origin airport code (e.g. DAL)")
    p.add_argument("destination", nargs="?", default=None, help="Destination airport code (e.g. HOU)")
    p.add_argument("date",        nargs="?", default=None, help="Travel date MM/DD/YYYY")

    p.add_argument("--json-output",   action="store_true",
                   help="Print flight data as JSON to stdout (for S3/API delivery). "
                        "Suppresses all Rich TUI output.")
    p.add_argument("--no-dashboard",  action="store_true",
                   help="Disable live Rich TUI (useful in CI/cron)")
    p.add_argument("--no-excel",      action="store_true",
                   help="Skip Excel export")
    p.add_argument("--no-validate",   action="store_true",
                   help="Skip data quality validation step")
    p.add_argument("--proxy",         default=None,
                   help="Override proxy (user:pass@ip:port)")
    return p.parse_args()


# ═══════════════════════════════════════════════════════════════════════════════
# DATA VOLUME TRACKER
# Tracks exactly how much data was collected per scrape session.
# ═══════════════════════════════════════════════════════════════════════════════
class DataVolumeTracker:
    def __init__(self, origin: str, destination: str, travel_date: str):
        self.origin       = origin
        self.destination  = destination
        self.travel_date  = travel_date
        self.session_id   = datetime.utcnow().strftime("%Y%m%d_%H%M%S")
        self.started_at   = datetime.utcnow()
        self.finished_at  = None

        # Raw counts
        self.cards_found       = 0   # Total flight cards on page
        self.cards_parsed      = 0   # Cards successfully parsed
        self.cards_failed      = 0   # Cards that threw exceptions

        # Field-level coverage
        self.total_fields      = 0   # Total data cells attempted
        self.populated_fields  = 0   # Non-N/A cells

        # Fare coverage per fare class
        self.fare_counts = {
            "WGA": 0, "WGAP": 0, "Anytime": 0, "Business": 0
        }
        self.fare_sold_out = {
            "WGA": 0, "WGAP": 0, "Anytime": 0, "Business": 0
        }

        # Output volumes
        self.csv_rows        = 0
        self.csv_size_bytes  = 0
        self.excel_size_bytes= 0
        self.json_size_bytes = 0

    def record_card(self, flight: dict):
        """Call once per successfully parsed flight dict."""
        self.cards_parsed += 1
        schema = [
            "date","airline","flight_name","flight_num","aircraft","route",
            "departure","arrival","duration","stops","layover","amenities",
            "WGA_Price","WGA_Seats","WGAP_Price","WGAP_Seats",
            "Anytime_Price","Anytime_Seats","Business_Price","Business_Seats",
            "scrape_time"
        ]
        for field in schema:
            self.total_fields += 1
            val = str(flight.get(field, "N/A")).strip()
            if val and val.lower() not in ("n/a", "unknown", "not available", ""):
                self.populated_fields += 1

        for fc in ["WGA", "WGAP", "Anytime", "Business"]:
            p = str(flight.get(f"{fc}_Price", "N/A"))
            if p.startswith("$"):
                self.fare_counts[fc] += 1
            elif p == "Sold Out":
                self.fare_sold_out[fc] += 1

    def finish(self, csv_path: str = None, excel_path: str = None):
        self.finished_at = datetime.utcnow()
        if csv_path and os.path.exists(csv_path):
            self.csv_size_bytes = os.path.getsize(csv_path)
            with open(csv_path, newline="", encoding="utf-8") as f:
                self.csv_rows = sum(1 for _ in f) - 1
        if excel_path and os.path.exists(excel_path):
            self.excel_size_bytes = os.path.getsize(excel_path)

    @property
    def elapsed_seconds(self) -> float:
        end = self.finished_at or datetime.utcnow()
        return (end - self.started_at).total_seconds()

    @property
    def field_coverage_pct(self) -> float:
        if self.total_fields == 0:
            return 0.0
        return round((self.populated_fields / self.total_fields) * 100, 1)

    @property
    def parse_success_rate(self) -> float:
        total = self.cards_found or 1
        return round((self.cards_parsed / total) * 100, 1)

    def to_dict(self) -> dict:
        return {
            "session_id":          self.session_id,
            "route":               f"{self.origin}-{self.destination}",
            "travel_date":         self.travel_date,
            "started_at":          self.started_at.isoformat(),
            "finished_at":         (self.finished_at or datetime.utcnow()).isoformat(),
            "elapsed_seconds":     round(self.elapsed_seconds, 2),
            # Volume
            "cards_found":         self.cards_found,
            "cards_parsed":        self.cards_parsed,
            "cards_failed":        self.cards_failed,
            # Quality
            "field_coverage_pct":  self.field_coverage_pct,
            "parse_success_rate":  self.parse_success_rate,
            # Fare breakdown
            "fare_available": {
                "WGA":      self.fare_counts["WGA"],
                "WGAP":     self.fare_counts["WGAP"],
                "Anytime":  self.fare_counts["Anytime"],
                "Business": self.fare_counts["Business"],
            },
            "fare_sold_out": {
                "WGA":      self.fare_sold_out["WGA"],
                "WGAP":     self.fare_sold_out["WGAP"],
                "Anytime":  self.fare_sold_out["Anytime"],
                "Business": self.fare_sold_out["Business"],
            },
            # Output sizes
            "csv_rows":           self.csv_rows,
            "csv_size_bytes":     self.csv_size_bytes,
            "excel_size_bytes":   self.excel_size_bytes,
            "json_size_bytes":    self.json_size_bytes,
        }


# ═══════════════════════════════════════════════════════════════════════════════
# COST TRACKER
# Estimates per-scrape cost for B2B billing and internal accounting.
# ═══════════════════════════════════════════════════════════════════════════════
class CostTracker:
    # Cost constants — adjust to your actual pricing
    PROXY_COST_PER_GB       = 8.00   # USD per GB (residential proxy)
    AVG_BYTES_PER_SCRAPE    = 2.5e6  # ~2.5 MB per full Southwest results page
    BROWSER_OVERHEAD_MB     = 0.8    # Chrome process overhead estimate
    COMPUTE_COST_PER_HOUR   = 0.05   # USD/hr for a t3.small equivalent VM
    STORAGE_COST_PER_GB_MO  = 0.023  # S3 standard storage

    def __init__(self, volume: DataVolumeTracker):
        self.volume = volume

    @property
    def proxy_cost_usd(self) -> float:
        total_bytes = self.AVG_BYTES_PER_SCRAPE + (
            self.BROWSER_OVERHEAD_MB * 1_000_000
        )
        gb = total_bytes / 1_073_741_824
        return round(gb * self.PROXY_COST_PER_GB, 6)

    @property
    def compute_cost_usd(self) -> float:
        hours = self.volume.elapsed_seconds / 3600
        return round(hours * self.COMPUTE_COST_PER_HOUR, 6)

    @property
    def storage_cost_usd(self) -> float:
        total_bytes = self.volume.csv_size_bytes + self.volume.excel_size_bytes
        gb = total_bytes / 1_073_741_824
        return round(gb * self.STORAGE_COST_PER_GB_MO, 8)

    @property
    def total_cost_usd(self) -> float:
        return round(
            self.proxy_cost_usd + self.compute_cost_usd + self.storage_cost_usd, 6
        )

    @property
    def cost_per_record_usd(self) -> float:
        rows = self.volume.csv_rows or 1
        return round(self.total_cost_usd / rows, 8)

    # B2B pricing: what you would charge per scrape at different tiers
    @property
    def suggested_price_starter_usd(self) -> float:
        return round(max(0.10, self.total_cost_usd * 20), 2)

    @property
    def suggested_price_business_usd(self) -> float:
        return round(max(0.05, self.total_cost_usd * 10), 2)

    @property
    def suggested_price_enterprise_usd(self) -> float:
        return round(max(0.02, self.total_cost_usd * 5), 2)

    def to_dict(self) -> dict:
        return {
            "proxy_cost_usd":     self.proxy_cost_usd,
            "compute_cost_usd":   self.compute_cost_usd,
            "storage_cost_usd":   self.storage_cost_usd,
            "total_cost_usd":     self.total_cost_usd,
            "cost_per_record_usd":self.cost_per_record_usd,
            "suggested_b2b_pricing": {
                "starter_per_call":    self.suggested_price_starter_usd,
                "business_per_call":   self.suggested_price_business_usd,
                "enterprise_per_call": self.suggested_price_enterprise_usd,
            },
        }


# ═══════════════════════════════════════════════════════════════════════════════
# PROXY LOADER
# ═══════════════════════════════════════════════════════════════════════════════
def load_proxies() -> list[str]:
    proxy_file = os.path.join(os.path.dirname(os.path.abspath(__file__)), "proxies.txt")
    if not os.path.exists(proxy_file):
        return []
    with open(proxy_file, "r") as f:
        return [
            line.strip() for line in f
            if line.strip() and not line.startswith("#")
        ]


def select_proxy(override: str = None) -> tuple[str | None, str]:
    """Returns (proxy_string, display_label). Uses ProxyRotator when available."""
    if override:
        return override, override.split("@")[-1]

    # Prefer health-aware rotator
    try:
        from proxies_rotate import ProxyRotator
        proxy_file = os.path.join(os.path.dirname(os.path.abspath(__file__)), "proxies.txt")
        rotator = ProxyRotator(proxy_file)
        best = rotator.get_best_proxy()
        if best:
            return best, best.split("@")[-1]
    except Exception:
        pass

    # Fallback: verified random
    proxies = load_proxies()
    if not proxies:
        return None, "None (Direct)"

    random.shuffle(proxies)
    for p in proxies[:8]:
        if _verify_proxy(p):
            return p, p.split("@")[-1]

    # Last resort: unverified
    chosen = random.choice(proxies)
    return chosen, f"{chosen.split('@')[-1]} (unverified)"


def _verify_proxy(proxy_str: str) -> bool:
    import requests
    try:
        parts = proxy_str.split("@")
        if len(parts) == 2:
            p_dict = {"http": f"http://{proxy_str}", "https": f"http://{proxy_str}"}
        else:
            p_dict = {"http": f"http://{proxy_str}", "https": f"http://{proxy_str}"}
        r = requests.get("https://api.ipify.org", proxies=p_dict, timeout=5)
        return r.status_code == 200
    except Exception:
        return False


# ═══════════════════════════════════════════════════════════════════════════════
# FARE EXTRACTION
# ═══════════════════════════════════════════════════════════════════════════════
FARE_MAP = [
    ("Business Select",     "Business"),
    ("Choice Extra",        "Business"),
    ("Anytime",             "Anytime"),
    ("Choice Preferred",    "Anytime"),
    ("Wanna Get Away Plus", "WGAP"),
    ("Choice",              "WGAP"),
    ("Wanna Get Away",      "WGA"),
    ("Basic",               "WGA"),
]


def extract_fares(html_str: str) -> dict:
    from bs4 import BeautifulSoup

    fares = {
        "WGA_Price": "N/A",      "WGA_Seats": "N/A",
        "WGAP_Price": "N/A",     "WGAP_Seats": "N/A",
        "Anytime_Price": "N/A",  "Anytime_Seats": "N/A",
        "Business_Price": "N/A", "Business_Seats": "N/A",
    }
    if not html_str:
        return fares

    try:
        soup = BeautifulSoup(html_str, "html.parser")

        for btn in soup.find_all("button"):
            aria     = btn.get("aria-label", "").strip()
            btn_text = btn.get_text(separator=" ").strip()
            combined = f"{aria} {btn_text}"

            fare_key = None
            for label, key in FARE_MAP:
                if label.lower() in aria.lower():
                    fare_key = key
                    break
            if not fare_key:
                continue

            # Sold out / unavailable
            if any(x in combined.lower() for x in ("sold out", "unavailable")):
                fares[f"{fare_key}_Price"] = "Sold Out"
                fares[f"{fare_key}_Seats"] = "N/A"
                continue

            # Price — try aria-label first, then BEM classes, then child spans
            price = "N/A"
            price_matches = re.findall(r"\$\s?([\d,]+)", combined)
            if price_matches:
                price = f"${price_matches[0].replace(',', '')}"

            if price == "N/A":
                p_el = btn.select_one(
                    ".fare-button--value-total, [class*='--value-total']"
                )
                if p_el:
                    raw = p_el.get_text().strip().replace(",", "")
                    price = raw if raw.startswith("$") else f"${raw}"

            if price == "N/A":
                for span in btn.find_all(["span", "div"]):
                    t = span.get_text().strip()
                    m = re.search(r"\$?\s?([\d,]+)", t)
                    if m:
                        raw = m.group(1).replace(",", "")
                        if raw.isdigit() and 1 <= len(raw) <= 5:
                            price = f"${raw}"
                            break

            fares[f"{fare_key}_Price"] = price

            # Seats remaining
            seats = "Available"
            for inv in btn.select(
                "[class*='inventory'], [class*='seats'], "
                "[class*='left'], [class*='remaining']"
            ):
                t = inv.text.strip()
                if t:
                    m = re.search(r"(\d+)\s*left", t, re.I)
                    seats = f"{m.group(1)} left" if m else t
                    break
            fares[f"{fare_key}_Seats"] = seats

        # Sanity: seats column must not contain prices
        for fc in ("WGA", "WGAP", "Anytime", "Business"):
            s_val = fares[f"{fc}_Seats"]
            if s_val not in ("N/A", "Available") and s_val.startswith("$"):
                fares[f"{fc}_Seats"] = "Available"

            # If price found but seats still N/A → mark as Available
            if fares[f"{fc}_Price"] not in ("N/A", "Sold Out") \
               and fares[f"{fc}_Seats"] == "N/A":
                fares[f"{fc}_Seats"] = "Available"

    except Exception:
        pass

    return fares


# ═══════════════════════════════════════════════════════════════════════════════
# FLIGHT CARD PARSER
# ═══════════════════════════════════════════════════════════════════════════════
def process_flight_card(
    html_str: str,
    origin: str,
    destination: str,
    day: str,
    volume: DataVolumeTracker,
) -> dict | None:
    try:
        from bs4 import BeautifulSoup

        soup       = BeautifulSoup(html_str, "html.parser")
        clean_info = " ".join(soup.get_text(separator=" ").split())

        # Flight number
        flight_number = ""
        f_match = re.search(r"#\s?(\d+(\s?/\s?\d+)?)", clean_info)
        if f_match:
            flight_number = f_match.group(1).replace(" ", "")

        # Aircraft
        aircraft_model = "Boeing 737"
        if "737-800" in clean_info:   aircraft_model = "Boeing 737-800"
        elif "737-700" in clean_info: aircraft_model = "Boeing 737-700"
        elif "MAX" in clean_info:     aircraft_model = "Boeing 737 MAX 8"

        f_btn  = soup.select_one("button.flight-numbers--button")
        f_aria = f_btn.get("aria-label", "") if f_btn else ""
        if f_aria and "Boeing" in f_aria:
            a_match = re.search(r"Boeing\s?[\d\-MAX\s]+", f_aria)
            if a_match:
                aircraft_model = a_match.group().strip()

        # Times
        time_matches = re.findall(r"(\d{1,2}:\d{2}\s?[AP]M)", clean_info)
        departs = time_matches[0].replace(" ", " ") if len(time_matches) >= 1 else "N/A"
        arrives = time_matches[1].replace(" ", " ") if len(time_matches) >= 2 else "N/A"

        # Route, stops, layover
        route   = f"{origin}-{destination}"
        stops   = "Nonstop"
        layover = "Direct"
        s_match = re.search(r"\b(\d+)\s?stops?\b", clean_info, re.I)
        if s_match:
            n = s_match.group(1)
            stops = f"{n} stop" if n == "1" else f"{n} stops"
            l_match = re.search(r"Change planes\s?([A-Z]{3})", clean_info)
            if l_match:
                layover = l_match.group(1)
                route   = f"{origin}-{layover}-{destination}"

        # Duration
        duration  = ""
        dur_match = re.search(r"\d+h \d+m", clean_info)
        if dur_match:
            duration = dur_match.group()

        # Amenities
        amenities_list = []
        if re.search(r"wi-?fi", clean_info, re.I):       amenities_list.append("WiFi")
        if "Live TV" in clean_info:                       amenities_list.append("Live TV")
        if "Movies" in clean_info:                        amenities_list.append("Movies")
        if re.search(r"usb|power outlet", clean_info, re.I): amenities_list.append("USB Power")
        amenities_str = ", ".join(amenities_list) if amenities_list else "Standard"

        # Fare extraction (full aria-label based)
        fares = extract_fares(html_str)

        flight = {
            "date":        day,
            "airline":     "Southwest Airlines",
            "flight_name": f"Southwest Airlines Flight {flight_number}".strip(),
            "flight_num":  flight_number,
            "aircraft":    aircraft_model,
            "route":       route,
            "departure":   departs,
            "arrival":     arrives,
            "duration":    duration,
            "stops":       stops,
            "layover":     layover,
            "amenities":   amenities_str,
            **fares,
            "scrape_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }

        volume.record_card(flight)
        return flight

    except Exception as e:
        volume.cards_failed += 1
        return None


# ═══════════════════════════════════════════════════════════════════════════════
# RICH DASHBOARD (TUI)
# ═══════════════════════════════════════════════════════════════════════════════
class Dashboard:
    def __init__(self, stats: StatsTracker, volume: DataVolumeTracker,
                 cost: CostTracker, proxy_label: str):
        self.stats        = stats
        self.volume       = volume
        self.cost         = cost
        self.proxy_label  = proxy_label
        self.action       = "Initializing..."
        self.logs         = deque(maxlen=10)
        self.flights: list[dict] = []
        self.layout       = Layout()
        self._setup_layout()
        self.live         = None

    def _setup_layout(self):
        self.layout.split(
            Layout(name="header", size=3),
            Layout(name="body",   ratio=1),
            Layout(name="footer", size=11),
        )
        self.layout["body"].split_row(
            Layout(name="main_table", ratio=3),
            Layout(name="right_panel", ratio=1),
        )
        self.layout["right_panel"].split(
            Layout(name="stats",  ratio=2),
            Layout(name="volume", ratio=2),
            Layout(name="cost",   ratio=1),
        )

    def log(self, msg: str, style: str = "white"):
        ts = datetime.now().strftime("%H:%M:%S")
        self.logs.append(f"[{style}][{ts}] {msg}[/{style}]")

    def update_status(self, action: str):
        self.action = action
        self.log(action, "cyan")

    def add_flight(self, flight: dict):
        self.flights.append(flight)

    def _header(self):
        grid = Table.grid(expand=True)
        grid.add_column(ratio=1)
        grid.add_column(justify="right", ratio=1)
        grid.add_row(
            f"[bold white]SOUTHWEST INTELLIGENCE[/bold white]  "
            f"[dim]•[/dim]  [cyan]{self.action}[/cyan]",
            f"[dim]{datetime.now().strftime('%H:%M:%S')}[/dim]"
        )
        return Panel(grid, style="white", box=box.ROUNDED)

    def _flight_table(self):
        t = Table(title="Live Flight Feed", expand=True, title_style="bold cyan",
                  box=box.SIMPLE_HEAVY)
        t.add_column("#",        style="magenta", width=8)
        t.add_column("Dep",      style="cyan",    width=9)
        t.add_column("Arr",      style="cyan",    width=9)
        t.add_column("Dur",      style="yellow",  width=7)
        t.add_column("Stops",    style="yellow",  width=8)
        t.add_column("WGA",      style="green",   width=8)
        t.add_column("WGAP",     style="green",   width=8)
        t.add_column("Anytime",  style="green",   width=9)
        t.add_column("Business", style="green",   width=10)
        t.add_column("✓",        justify="center",width=3)

        for f in self.flights[-12:]:
            ok = "✅" if f.get("WGA_Price", "N/A") not in ("N/A", "") else "❌"
            t.add_row(
                str(f.get("flight_num",    "—")),
                str(f.get("departure",     "—")),
                str(f.get("arrival",       "—")),
                str(f.get("duration",      "—")),
                str(f.get("stops",         "—")),
                str(f.get("WGA_Price",     "N/A")),
                str(f.get("WGAP_Price",    "N/A")),
                str(f.get("Anytime_Price", "N/A")),
                str(f.get("Business_Price","N/A")),
                ok,
            )
        return Panel(t, border_style="dim white", box=box.SQUARE)

    def _stats_panel(self):
        t = Table.grid(padding=(0, 1))
        t.add_column(style="bold cyan", justify="right")
        t.add_column(style="white")
        t.add_row("Rating:",    self.stats.get_rating())
        t.add_row("Speed:",     f"{self.stats.duration:.1f}s")
        t.add_row("Success:",   f"[green]{self.stats.success_rate:.1f}%[/green]")
        t.add_row("Accuracy:",  f"[cyan]{self.stats.accuracy:.1f}%[/cyan]")
        t.add_row("Blocks:",    f"[yellow]{self.stats.blocks}[/yellow]")
        t.add_row("Proxy:",
                  self.proxy_label[:14] + ".."
                  if len(self.proxy_label) > 14 else self.proxy_label)
        return Panel(t, title="[bold yellow]Perf[/bold yellow]",
                     border_style="bold yellow", box=box.ROUNDED)

    def _volume_panel(self):
        v  = self.volume
        t  = Table.grid(padding=(0, 1))
        t.add_column(style="bold cyan", justify="right")
        t.add_column(style="white")
        t.add_row("Found:",   str(v.cards_found))
        t.add_row("Parsed:",  f"[green]{v.cards_parsed}[/green]")
        t.add_row("Failed:",  f"[red]{v.cards_failed}[/red]")
        t.add_row("Coverage:",f"{v.field_coverage_pct}%")
        t.add_row("WGA:",     str(v.fare_counts["WGA"]))
        t.add_row("WGAP:",    str(v.fare_counts["WGAP"]))
        t.add_row("CSV:",
                  f"{v.csv_size_bytes // 1024} KB" if v.csv_size_bytes else "—")
        return Panel(t, title="[bold blue]Volume[/bold blue]",
                     border_style="bold blue", box=box.ROUNDED)

    def _cost_panel(self):
        c = self.cost
        t = Table.grid(padding=(0, 1))
        t.add_column(style="bold cyan", justify="right")
        t.add_column(style="white")
        t.add_row("Total:", f"${c.total_cost_usd:.4f}")
        t.add_row("/rec",   f"${c.cost_per_record_usd:.6f}")
        return Panel(t, title="[bold magenta]Cost[/bold magenta]",
                     border_style="bold magenta", box=box.ROUNDED)

    def _log_panel(self):
        log_text = Text.from_markup("\n".join(self.logs))
        return Panel(log_text, title="[bold white]Activity[/bold white]",
                     border_style="dim white", box=box.ROUNDED)

    def render(self):
        self.layout["header"].update(self._header())
        self.layout["main_table"].update(self._flight_table())
        self.layout["stats"].update(self._stats_panel())
        self.layout["volume"].update(self._volume_panel())
        self.layout["cost"].update(self._cost_panel())
        self.layout["footer"].update(self._log_panel())
        return self.layout


# ═══════════════════════════════════════════════════════════════════════════════
# CORE SCRAPE FUNCTION
# ═══════════════════════════════════════════════════════════════════════════════
_CSV_FIELDS = [
    "date", "airline", "flight_name", "flight_num", "aircraft", "route",
    "departure", "arrival", "duration", "stops", "layover", "amenities",
    "WGA_Price", "WGA_Seats", "WGAP_Price", "WGAP_Seats",
    "Anytime_Price", "Anytime_Seats", "Business_Price", "Business_Seats",
    "scrape_time",
]


def run_scrape(
    sb,
    origin: str,
    destination: str,
    travel_date: str,
    stats: StatsTracker,
    volume: DataVolumeTracker,
    dash: Dashboard | None,
) -> tuple[list[dict], str | None]:

    flights_data: list[dict] = []
    filename: str | None     = None

    def _log(msg: str, style: str = "white"):
        if dash:
            dash.log(msg, style)
        else:
            ts = datetime.now().strftime("%H:%M:%S")
            print(f"[{ts}] {msg}", file=sys.stderr)

    def _status(msg: str):
        if dash:
            dash.update_status(msg)
        else:
            ts = datetime.now().strftime("%H:%M:%S")
            print(f"[{ts}] {msg}", file=sys.stderr)

    try:
        # ── DIRECT URL BYPASS ────────────────────────────────────────────────
        bypass_success = False
        try:
            parsed_date = None
            for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y", "%Y/%m/%d"):
                try:
                    parsed_date = datetime.strptime(travel_date.strip(), fmt)
                    break
                except ValueError:
                    continue
            if parsed_date:
                iso_date = parsed_date.strftime("%Y-%m-%d")
            else:
                parts = travel_date.replace("-", "/").split("/")
                m_str = parts[0].zfill(2)
                d_str = parts[1].zfill(2)
                if len(parts) == 3:
                    y_str = parts[2] if len(parts[2]) == 4 else f"20{parts[2]}"
                else:
                    now   = datetime.now()
                    y_str = str(now.year if int(m_str) >= now.month else now.year + 1)
                iso_date = f"{y_str}-{m_str}-{d_str}"

            direct_url = (
                f"https://www.southwest.com/air/booking/select-depart.html?"
                f"adultsCount=1&adultPassengersCount=1"
                f"&originationAirportCode={origin}"
                f"&destinationAirportCode={destination}"
                f"&departureDate={iso_date}"
                f"&departureTimeOfDay=ALL_DAY&fareType=USD"
                f"&int=HOMEQBOMAIR&passengerType=ADULT"
                f"&promoCode=&reset=true&tripType=oneway"
            )

            _status(f"Direct bypass → {iso_date}")
            sb.open(direct_url)
            sb.sleep(10)

            cur_url = sb.get_current_url()
            if (
                ("select-depart" in cur_url or "select-flights" in cur_url)
                and sb.is_element_visible(
                    ".select-detail, li.air-booking-select-detail"
                )
            ):
                _log("Direct bypass reached results page.", "green")
                bypass_success = True
            else:
                _log("Direct bypass redirected — trying form fallback.", "yellow")

        except Exception as e:
            _log(f"Direct bypass error: {e}", "yellow")

        # ── FORM FALLBACK ────────────────────────────────────────────────────
        if not bypass_success:
            _status("Opening booking form (fallback)...")
            found_form = False
            for attempt in range(3):
                try:
                    sb.open("https://www.southwest.com/air/booking/")
                    sb.sleep(2)
                    page_html = sb.get_html().lower()
                    if "access denied" in page_html or "blocked" in page_html:
                        stats.log_block()
                        _log(f"Blocked on attempt {attempt + 1}.", "red")
                        sb.sleep(3)
                        continue
                    sb.wait_for_element("input#originationAirportCode", timeout=10)
                    found_form = True
                    break
                except Exception:
                    _log(f"Form load attempt {attempt + 1} failed.", "yellow")
                    sb.sleep(2)

            if not found_form:
                raise RuntimeError(
                    "Cannot reach Southwest booking page. "
                    "Check proxy or network connection."
                )

            try:
                _status(f"Entering origin: {origin}")
                sb.type("input#originationAirportCode", origin)
                sb.sleep(0.5)
                try:
                    sb.click("li[role='option'], .airport-search--item button")
                except Exception:
                    pass

                _status(f"Entering destination: {destination}")
                sb.type("input#destinationAirportCode", destination)
                sb.sleep(0.5)
                try:
                    sb.click("li[role='option'], .airport-search--item button")
                except Exception:
                    pass

                _status("Setting one-way trip type")
                try:
                    sb.execute_script(
                        "document.querySelector('input#trip-type-one-way')?.click()"
                    )
                except Exception:
                    pass

                _status(f"Entering date: {travel_date}")
                parsed_date = None
                for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y", "%Y/%m/%d"):
                    try:
                        parsed_date = datetime.strptime(travel_date.strip(), fmt)
                        break
                    except ValueError:
                        continue
                if parsed_date:
                    formatted_date = parsed_date.strftime("%m/%d/%Y")
                else:
                    formatted_date = travel_date
                    if len(formatted_date.split("/")) == 2:
                        now = datetime.now()
                        y = (
                            now.year
                            if int(formatted_date.split("/")[0]) >= now.month
                            else now.year + 1
                        )
                        formatted_date = f"{formatted_date}/{y}"

                sb.execute_script(f"""
                    (function() {{
                        let el = document.querySelector('input#departureDate');
                        if (!el) return;
                        let s = Object.getOwnPropertyDescriptor(
                            window.HTMLInputElement.prototype, "value").set;
                        s.call(el, '{formatted_date}');
                        el.dispatchEvent(new Event('input',  {{bubbles: true}}));
                        el.dispatchEvent(new Event('change', {{bubbles: true}}));
                    }})();
                """)
                sb.sleep(0.5)

                _status("Submitting search form...")
                btn_sel = (
                    "button#flightBookingSubmit, "
                    "button#form-mixin--submit-button, "
                    "button[aria-label*='Search']"
                )
                try:
                    sb.click(btn_sel)
                except Exception:
                    sb.execute_script(
                        f"document.querySelector('{btn_sel}')?.click()"
                    )

            except Exception as e:
                _log(f"Form fill error: {e}", "yellow")

        # ── WAIT FOR RESULTS ─────────────────────────────────────────────────
        _status("Waiting for flight results...")
        found_results = False
        for _ in range(30):
            if sb.is_element_visible(
                ".select-detail, li.air-booking-select-detail"
            ):
                found_results = True
                break
            body_text = sb.get_text("body").lower()
            if any(
                x in body_text
                for x in ("oops!", "unable to find", "no flights available")
            ):
                _log("Southwest: no flights found for this route/date.", "yellow")
                break
            try:
                if sb.is_element_visible(
                    "button.nearby-airports-drawer--close-button"
                ):
                    sb.cdp.click(
                        "button.nearby-airports-drawer--close-button"
                    )
            except Exception:
                pass
            sb.sleep(2)

        if not found_results:
            _log("Results page not confirmed — attempting extraction anyway.", "dim")

        sb.sleep(1)

        # ── EXTRACT FLIGHT CARDS ─────────────────────────────────────────────
        _status("Extracting flight card HTML...")
        html_list: list[str] = sb.execute_script(
            "return Array.from("
            "  document.querySelectorAll('li.air-booking-select-detail')"
            ").map(el => el.outerHTML);"
        ) or []

        volume.cards_found = len(html_list)
        _log(f"Found {volume.cards_found} flight cards.", "cyan")

        # Resolve displayed date
        day = travel_date
        try:
            day_els = sb.find_elements(
                "div[class*='selected-date'], "
                "[aria-current='true'] span[class*='cal'], "
                ".date--display"
            )
            if day_els:
                extracted = day_els[0].text.strip()
                if extracted:
                    day = extracted
        except Exception:
            pass

        # Parse cards
        _status(f"Parsing {volume.cards_found} flight cards...")
        for i, html_str in enumerate(html_list):
            _status(f"Parsing card {i + 1} / {volume.cards_found}...")
            stats.log_attempt()
            result = process_flight_card(
                html_str, origin, destination, day, volume
            )
            if result:
                flights_data.append(result)
                if dash:
                    dash.add_flight(result)
                # Log quality into stats
                captured = sum(
                    1 for v in result.values()
                    if v and str(v).lower()
                    not in ("n/a", "available", "standard", "")
                )
                stats.log_success(min(captured, 12), 12)
            else:
                stats.log_failure("Card parse returned None")

        # ── SAVE CSV ─────────────────────────────────────────────────────────
        if flights_data:
            _status("Saving CSV...")
            data_dir = os.path.join(
                os.path.dirname(os.path.abspath(__file__)), "data"
            )
            os.makedirs(data_dir, exist_ok=True)
            ts = datetime.now().strftime("%Y%m%d_%H%M%S")
            filename = os.path.join(
                data_dir,
                f"southwest_fast_{origin}_{destination}_{ts}.csv"
            )
            with open(filename, "w", newline="", encoding="utf-8") as f:
                writer = csv.DictWriter(
                    f, fieldnames=_CSV_FIELDS, extrasaction="ignore"
                )
                writer.writeheader()
                writer.writerows(flights_data)

            _log(f"CSV saved → {os.path.basename(filename)}", "green")

        stats.flights_found = len(flights_data)
        return flights_data, filename

    except Exception as e:
        stats.log_failure(str(e))
        _log(f"Critical error: {e}", "bold red")
        return [], None


# ═══════════════════════════════════════════════════════════════════════════════
# MAIN ENTRY POINT
# ═══════════════════════════════════════════════════════════════════════════════
def main():
    args = parse_args()

    # ── Suppress all output in json-output mode ───────────────────────────────
    quiet = args.json_output

    console = Console(stderr=True) if quiet else Console()

    # ── Interactive input if not provided ─────────────────────────────────────
    origin = (args.origin or "").strip().upper()
    destination = (args.destination or "").strip().upper()
    travel_date = (args.date or "").strip()

    if not quiet:
        if not origin:
            origin = console.input("[bold cyan]Departure airport code (e.g. DAL): [/bold cyan]").upper()
        if not destination:
            destination = console.input("[bold cyan]Arrival airport code (e.g. HOU): [/bold cyan]").upper()
        if not travel_date:
            travel_date = (
                console.input(
                    f"[bold cyan]Travel date MM/DD/YYYY [Enter = today]: [/bold cyan]"
                ).strip()
                or datetime.now().strftime("%m/%d/%Y")
            )
    else:
        origin      = origin      or "BOS"
        destination = destination or "MDW"
        travel_date = travel_date or datetime.now().strftime("%m/%d/%Y")

    # ── Airport validation ────────────────────────────────────────────────────
    if not validate_airport(origin):
        msg = f"'{origin}' is not a valid Southwest airport code."
        if quiet:
            print(json.dumps({"error": msg}))
        else:
            console.print(
                Panel(f"[bold red]ERROR:[/bold red] {msg}", border_style="red")
            )
        sys.exit(1)

    if not validate_airport(destination):
        msg = f"'{destination}' is not a valid Southwest airport code."
        if quiet:
            print(json.dumps({"error": msg}))
        else:
            console.print(
                Panel(f"[bold red]ERROR:[/bold red] {msg}", border_style="red")
            )
        sys.exit(1)

    # ── Date normalization ────────────────────────────────────────────────────
    parts = travel_date.replace("-", "/").split("/")
    if len(parts) == 2:
        now = datetime.now()
        y = now.year if int(parts[0]) >= now.month else now.year + 1
        travel_date = f"{travel_date}/{y}"

    # ── Proxy selection ───────────────────────────────────────────────────────
    if not quiet:
        console.print(
            f"[dim]Selecting proxy...[/dim]", end=" "
        )
    proxy_str, proxy_label = select_proxy(args.proxy)
    if not quiet:
        console.print(
            f"[green]{'Using: ' + proxy_label if proxy_str else 'Direct (no proxy)'}[/green]"
        )

    # ── Trackers ──────────────────────────────────────────────────────────────
    stats  = StatsTracker()
    volume = DataVolumeTracker(origin, destination, travel_date)
    cost   = CostTracker(volume)

    # ── Browser init ──────────────────────────────────────────────────────────
    sb_kwargs: dict = dict(
        uc=True, test=True, locale="en",
        ad_block=True, incognito=True,
    )
    if proxy_str:
        sb_kwargs["proxy"] = proxy_str

    # ── Run ───────────────────────────────────────────────────────────────────
    flights_data: list[dict] = []
    filename: str | None     = None

    with SB(**sb_kwargs) as sb:
        if quiet or args.no_dashboard or not sys.stdout.isatty():
            # Silent mode — no TUI
            flights_data, filename = run_scrape(
                sb, origin, destination, travel_date, stats, volume, None
            )
        else:
            dash = Dashboard(stats, volume, cost, proxy_label)
            with Live(dash.render(), refresh_per_second=2, screen=True) as live:
                dash.live = live
                flights_data, filename = run_scrape(
                    sb, origin, destination, travel_date, stats, volume, dash
                )

    # ── Post-scrape ───────────────────────────────────────────────────────────
    stats.finish()
    volume.finish(
        csv_path=filename,
        excel_path=(filename.replace(".csv", ".xlsx") if filename else None),
    )

    # ── JSON output mode (BUG-04 FIX) ────────────────────────────────────────
    if args.json_output:
        payload = {
            "flights":  flights_data,
            "volume":   volume.to_dict(),
            "cost":     cost.to_dict(),
            "filename": filename,
        }
        print(json.dumps(payload, ensure_ascii=False))
        return

    # ── Stats JSON (always save) ──────────────────────────────────────────────
    if filename:
        stats_path = filename.replace(".csv", "_stats.json")
        stats_data = {
            "success_rate":   stats.success_rate,
            "accuracy":       stats.accuracy,
            "failure_rate":   stats.failure_rate,
            "blocks":         stats.blocks,
            "bugs":           stats.bugs,
            "duration":       stats.duration,
            "rating":         stats.get_rating(),
            "flights_found":  stats.flights_found,
        }
        with open(stats_path, "w", encoding="utf-8") as f:
            json.dump(stats_data, f, indent=4)

        # Volume + cost JSON
        meta_path = filename.replace(".csv", "_meta.json")
        with open(meta_path, "w", encoding="utf-8") as f:
            json.dump(
                {"volume": volume.to_dict(), "cost": cost.to_dict()},
                f, indent=4
            )

    # ── Excel export ──────────────────────────────────────────────────────────
    if filename and not args.no_excel:
        try:
            export_to_excel(filename)
            excel_path = filename.replace(".csv", ".xlsx")
            volume.excel_size_bytes = (
                os.path.getsize(excel_path) if os.path.exists(excel_path) else 0
            )
        except Exception as e:
            print(f"Excel export failed: {e}", file=sys.stderr)

    # ── Validation ────────────────────────────────────────────────────────────
    if filename and not args.no_validate:
        validate_csv(filename)

    # ── Terminal summary ──────────────────────────────────────────────────────
    stats.display_report()

    fare_summary = Table(
        title="Fare Availability Breakdown",
        title_style="bold cyan",
        expand=True
    )
    fare_summary.add_column("Fare Class",   style="magenta")
    fare_summary.add_column("Available",    style="green",  justify="right")
    fare_summary.add_column("Sold Out",     style="red",    justify="right")
    fare_summary.add_column("N/A",          style="dim",    justify="right")

    for fc, label in [
        ("WGA",      "Wanna Get Away"),
        ("WGAP",     "Wanna Get Away Plus"),
        ("Anytime",  "Anytime"),
        ("Business", "Business Select"),
    ]:
        avail    = sum(1 for f in flights_data if f.get(f"{fc}_Price","N/A").startswith("$"))
        sold_out = sum(1 for f in flights_data if f.get(f"{fc}_Price","N/A") == "Sold Out")
        na       = sum(1 for f in flights_data if f.get(f"{fc}_Price","N/A") == "N/A")
        fare_summary.add_row(label, str(avail), str(sold_out), str(na))

    vol_table = Table.grid(padding=(0, 2))
    vol_table.add_column(style="bold cyan", justify="right")
    vol_table.add_column(style="white")
    vol_table.add_row("Route:",       f"{origin} → {destination}")
    vol_table.add_row("Date:",        travel_date)
    vol_table.add_row("Flights:",     str(volume.cards_parsed))
    vol_table.add_row("Coverage:",    f"{volume.field_coverage_pct}%")
    vol_table.add_row("Duration:",    f"{volume.elapsed_seconds:.1f}s")
    vol_table.add_row("CSV size:",    f"{volume.csv_size_bytes // 1024} KB")
    vol_table.add_row("Cost/call:",   f"${cost.total_cost_usd:.5f}")
    vol_table.add_row("Cost/record:", f"${cost.cost_per_record_usd:.7f}")
    vol_table.add_row("B2B price:",   f"${cost.suggested_price_business_usd:.2f}/call")

    status_text   = "[bold green]MISSION ACCOMPLISHED[/bold green]" \
                    if flights_data else "[bold yellow]NO FLIGHTS FOUND[/bold yellow]"
    border_color  = "bold green" if flights_data else "bold yellow"

    console.print(
        Panel(
            Columns([vol_table, fare_summary]),
            title=status_text,
            subtitle=f"Output: {os.path.basename(filename) if filename else 'None'}",
            border_style=border_color,
            expand=True,
        )
    )


if __name__ == "__main__":
    main()
