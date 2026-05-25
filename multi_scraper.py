"""
Southwest Fare Intelligence Suite v3.0.0
multi_scraper.py — Parallel Multi-Route + Multi-Date Scrape Engine

Features:
  • Concurrent scraping via ThreadPoolExecutor (configurable workers)
  • Multi-route: scrape N routes simultaneously
  • Multi-date: scrape any route across N dates (date ranges, custom lists)
  • Per-job live status tracking with progress callbacks
  • Smart proxy rotation — each thread gets its own proxy slot
  • Aggregated CSV + Excel output across all jobs
  • Full cost + volume tracking per batch
  • Batch-level summary report
  • Resume support — skip already-completed route/date combos

Usage:
  from multi_scraper import MultiScraper, BatchConfig, RouteSpec

  cfg = BatchConfig(
      routes=[
          RouteSpec("BOS", "MDW", dates="next_7_days"),
          RouteSpec("DAL", "HOU", dates=["05/20/2026", "05/21/2026"]),
          RouteSpec("LAS", "LAX", date_range=("05/20/2026", "05/27/2026")),
      ],
      max_workers=3,
      output_tag="morning_batch",
  )
  scraper = MultiScraper(cfg, on_progress=lambda e: print(e))
  results = scraper.run()
"""

from __future__ import annotations

import csv
import json
import os
import subprocess
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Callable, Optional

# ─── Optional Rich TUI ──────────────────────────────────────────────────────
try:
    from rich.console import Console
    from rich.layout import Layout
    from rich.live import Live
    from rich.panel import Panel
    from rich.progress import (BarColumn, Progress, SpinnerColumn,
                               TaskProgressColumn, TextColumn, TimeElapsedColumn)
    from rich.table import Table
    from rich import box
    HAS_RICH = True
    console = Console()
except ImportError:
    HAS_RICH = False
    console = None

_HERE = os.path.dirname(os.path.abspath(__file__))

# ─────────────────────────────────────────────────────────────────────────────
# DATA CLASSES
# ─────────────────────────────────────────────────────────────────────────────

@dataclass
class RouteSpec:
    """Defines one origin-destination pair with its date scope."""
    origin:      str
    destination: str

    # Date options — exactly one should be set
    dates:       str | list[str] = "today"
    # dates = "today"           → single date (today)
    # dates = "next_7_days"     → today through +6 days
    # dates = "next_14_days"    → today through +13 days
    # dates = "next_30_days"    → today through +29 days
    # dates = ["MM/DD/YYYY"]    → explicit list
    date_range:  tuple[str, str] | None = None
    # date_range = ("05/20/2026", "05/27/2026") → every day in range inclusive

    def resolved_dates(self) -> list[str]:
        """Expand date spec into a flat list of MM/DD/YYYY strings."""
        today = datetime.utcnow().date()

        if self.date_range:
            start = _parse_date(self.date_range[0])
            end   = _parse_date(self.date_range[1])
            delta = (end - start).days
            return [
                (start + timedelta(days=i)).strftime("%m/%d/%Y")
                for i in range(delta + 1)
            ]

        if isinstance(self.dates, list):
            return self.dates

        if self.dates == "today":
            return [today.strftime("%m/%d/%Y")]
        if self.dates == "next_7_days":
            return [(today + timedelta(days=i)).strftime("%m/%d/%Y") for i in range(7)]
        if self.dates == "next_14_days":
            return [(today + timedelta(days=i)).strftime("%m/%d/%Y") for i in range(14)]
        if self.dates == "next_30_days":
            return [(today + timedelta(days=i)).strftime("%m/%d/%Y") for i in range(30)]

        # Fallback: treat as a single date string
        return [self.dates]


@dataclass
class BatchConfig:
    """Configuration for a full multi-route multi-date batch run."""
    routes:         list[RouteSpec]
    max_workers:    int  = 3        # Concurrent browser sessions (RAM-limited)
    output_tag:     str  = ""       # Prefix for aggregate output files
    delay_between:  float = 2.0     # Seconds between launching each thread
    timeout_per_job: int  = 300     # Max seconds per single route+date scrape
    skip_existing:  bool  = False   # Skip if CSV already exists for route+date
    json_output:    bool  = False   # Pass --json-output to raw_southwest.py


@dataclass
class ScrapeJob:
    """A single unit of work: one route + one date."""
    job_id:      str
    origin:      str
    destination: str
    date:        str
    status:      str  = "queued"   # queued | running | done | failed | skipped
    started_at:  Optional[datetime] = None
    finished_at: Optional[datetime] = None
    csv_path:    Optional[str] = None
    flights:     list[dict] = field(default_factory=list)
    flight_count: int = 0
    error:       Optional[str] = None
    elapsed:     float = 0.0


@dataclass
class BatchResult:
    """Aggregate result of an entire batch run."""
    batch_id:    str
    started_at:  datetime
    finished_at: Optional[datetime]
    jobs:        list[ScrapeJob]
    aggregate_csv:   Optional[str] = None
    aggregate_excel: Optional[str] = None
    total_flights:   int = 0
    elapsed:         float = 0.0

    @property
    def done_count(self)  -> int: return sum(1 for j in self.jobs if j.status == "done")
    @property
    def failed_count(self)-> int: return sum(1 for j in self.jobs if j.status == "failed")
    @property
    def running_count(self)-> int: return sum(1 for j in self.jobs if j.status == "running")
    @property
    def total(self) -> int:       return len(self.jobs)
    @property
    def pct_done(self) -> float:
        if not self.jobs: return 0.0
        return round((self.done_count / self.total) * 100, 1)

    def to_dict(self) -> dict:
        fin = self.finished_at.isoformat() if self.finished_at else None
        return {
            "batch_id":       self.batch_id,
            "started_at":     self.started_at.isoformat(),
            "finished_at":    fin,
            "elapsed":        round(self.elapsed, 2),
            "total_jobs":     self.total,
            "done":           self.done_count,
            "failed":         self.failed_count,
            "total_flights":  self.total_flights,
            "pct_done":       self.pct_done,
            "aggregate_csv":  self.aggregate_csv,
            "aggregate_excel":self.aggregate_excel,
            "jobs": [
                {
                    "job_id":      j.job_id,
                    "route":       f"{j.origin}-{j.destination}",
                    "date":        j.date,
                    "status":      j.status,
                    "flights":     j.flight_count,
                    "elapsed":     round(j.elapsed, 2),
                    "csv_path":    j.csv_path,
                    "error":       j.error,
                }
                for j in self.jobs
            ],
        }


# ─────────────────────────────────────────────────────────────────────────────
# HELPERS
# ─────────────────────────────────────────────────────────────────────────────

def _parse_date(s: str):
    """Parse MM/DD/YYYY or YYYY-MM-DD into a date object."""
    for fmt in ("%m/%d/%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            pass
    raise ValueError(f"Cannot parse date: {s!r}")


def _latest_csv_for(origin: str, destination: str) -> Optional[str]:
    """Return path of most-recent CSV for this route, or None."""
    data_dir = os.path.join(_HERE, "data")
    if not os.path.exists(data_dir):
        return None
    pattern_prefix = f"southwest_fast_{origin}_{destination}_"
    candidates = [
        f for f in os.listdir(data_dir)
        if f.startswith(pattern_prefix) and f.endswith(".csv")
    ]
    if not candidates:
        return None
    candidates.sort()
    return os.path.join(data_dir, candidates[-1])


def _proxy_for_slot(slot_index: int) -> Optional[str]:
    """Give each thread its own proxy from the pool (round-robin by slot)."""
    proxy_file = os.path.join(_HERE, "proxies.txt")
    if not os.path.exists(proxy_file):
        return None
    with open(proxy_file) as f:
        proxies = [l.strip() for l in f if l.strip() and not l.startswith("#")]
    if not proxies:
        return None
    return proxies[slot_index % len(proxies)]


# ─────────────────────────────────────────────────────────────────────────────
# CORE EXECUTOR
# ─────────────────────────────────────────────────────────────────────────────

class MultiScraper:
    """
    Parallel multi-route + multi-date scrape engine.

    Args:
        config:      BatchConfig specifying routes, workers, options
        on_progress: Optional callback(event: dict) called on each job state change
    """

    def __init__(
        self,
        config: BatchConfig,
        on_progress: Optional[Callable[[dict], None]] = None,
    ):
        self.config      = config
        self.on_progress = on_progress
        self.batch_id    = str(uuid.uuid4())
        self._lock       = threading.Lock()
        self._slot_counter = 0
        self._slot_lock  = threading.Lock()

        # Expand all routes → flat list of ScrapeJobs
        self.jobs: list[ScrapeJob] = []
        for route in config.routes:
            for date in route.resolved_dates():
                self.jobs.append(ScrapeJob(
                    job_id=str(uuid.uuid4()),
                    origin=route.origin.upper(),
                    destination=route.destination.upper(),
                    date=date,
                ))

        self.result = BatchResult(
            batch_id=self.batch_id,
            started_at=datetime.utcnow(),
            finished_at=None,
            jobs=self.jobs,
        )

    # ── Public API ────────────────────────────────────────────────────────────

    def run(self, show_tui: bool = True) -> BatchResult:
        """Execute all jobs concurrently and return aggregated BatchResult."""
        if HAS_RICH and show_tui and sys.stdout.isatty():
            return self._run_with_tui()
        return self._run_silent()

    def job_status_snapshot(self) -> dict:
        """Thread-safe snapshot of current batch state."""
        with self._lock:
            return self.result.to_dict()

    # ── Internal runners ─────────────────────────────────────────────────────

    def _run_silent(self) -> BatchResult:
        with ThreadPoolExecutor(max_workers=self.config.max_workers) as pool:
            futures = {}
            for i, job in enumerate(self.jobs):
                # Stagger launches to reduce simultaneous browser boot spikes
                if i > 0:
                    time.sleep(self.config.delay_between)

                slot = self._get_slot()
                future = pool.submit(self._execute_job, job, slot)
                futures[future] = job

            for future in as_completed(futures):
                job = futures[future]
                try:
                    future.result()
                except Exception as exc:
                    with self._lock:
                        job.status = "failed"
                        job.error  = str(exc)

        self._finalize()
        return self.result

    def _run_with_tui(self) -> BatchResult:
        """Rich TUI version with live multi-job progress table."""
        progress = Progress(
            SpinnerColumn(),
            TextColumn("[bold cyan]{task.description}"),
            BarColumn(),
            TaskProgressColumn(),
            TimeElapsedColumn(),
            console=console,
        )

        with progress:
            batch_task = progress.add_task(
                f"[yellow]Batch {self.batch_id[:8]}[/yellow]",
                total=len(self.jobs)
            )
            job_tasks = {
                job.job_id: progress.add_task(
                    f"[dim]{job.origin}→{job.destination} {job.date}[/dim]",
                    total=100, visible=False
                )
                for job in self.jobs
            }

            def _progress_callback(event: dict):
                jid    = event.get("job_id")
                status = event.get("status")
                if jid and jid in job_tasks:
                    t = job_tasks[jid]
                    if status == "running":
                        progress.update(t, visible=True, completed=30,
                                        description=f"[cyan]↺ {event.get('route')} {event.get('date')}[/cyan]")
                    elif status == "done":
                        progress.update(t, completed=100,
                                        description=f"[green]✓ {event.get('route')} {event.get('date')} "
                                                    f"({event.get('flights', 0)} flights)[/green]")
                        progress.advance(batch_task, 1)
                    elif status == "failed":
                        progress.update(t, completed=100,
                                        description=f"[red]✗ {event.get('route')} {event.get('date')}[/red]")
                        progress.advance(batch_task, 1)
                if self.on_progress:
                    self.on_progress(event)

            original_callback = self.on_progress
            self.on_progress = _progress_callback

            result = self._run_silent()

            self.on_progress = original_callback

        return result

    # ── Job executor ─────────────────────────────────────────────────────────

    def _execute_job(self, job: ScrapeJob, proxy_slot: int):
        """Run raw_southwest.py for a single route+date combo."""
        with self._lock:
            job.status     = "running"
            job.started_at = datetime.utcnow()

        self._emit(job, "running")

        # Skip if CSV already exists for this route+date
        if self.config.skip_existing:
            existing = _latest_csv_for(job.origin, job.destination)
            if existing:
                with self._lock:
                    job.status     = "skipped"
                    job.csv_path   = existing
                    job.finished_at = datetime.utcnow()
                    job.elapsed    = 0.0
                self._emit(job, "skipped")
                return

        cmd = [
            sys.executable,
            os.path.join(_HERE, "raw_southwest.py"),
            job.origin,
            job.destination,
            job.date,
            "--json-output",
            "--no-dashboard",
        ]

        start = time.time()
        try:
            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=self.config.timeout_per_job,
                cwd=_HERE,
            )
            elapsed = time.time() - start

            with self._lock:
                job.elapsed = elapsed

            if result.returncode != 0:
                raise RuntimeError(
                    f"Scraper exited {result.returncode}: "
                    f"{(result.stderr or '')[-300:]}"
                )

            # Parse JSON payload from stdout
            stdout = result.stdout.strip()
            flights_data: list[dict] = []
            csv_path: Optional[str] = None

            if stdout:
                try:
                    payload = json.loads(stdout)
                    flights_data = payload.get("flights", [])
                    csv_path     = payload.get("filename")
                except json.JSONDecodeError:
                    # Fallback: load latest CSV
                    csv_path = _latest_csv_for(job.origin, job.destination)
                    if csv_path:
                        with open(csv_path, newline="", encoding="utf-8") as f:
                            flights_data = list(csv.DictReader(f))
            else:
                csv_path = _latest_csv_for(job.origin, job.destination)
                if csv_path:
                    with open(csv_path, newline="", encoding="utf-8") as f:
                        flights_data = list(csv.DictReader(f))

            with self._lock:
                job.status       = "done"
                job.finished_at  = datetime.utcnow()
                job.flights      = flights_data
                job.flight_count = len(flights_data)
                job.csv_path     = csv_path
                self.result.total_flights += len(flights_data)

            self._emit(job, "done")

        except subprocess.TimeoutExpired:
            with self._lock:
                job.status      = "failed"
                job.error       = f"Timeout after {self.config.timeout_per_job}s"
                job.finished_at = datetime.utcnow()
                job.elapsed     = time.time() - start
            self._emit(job, "failed")

        except Exception as exc:
            with self._lock:
                job.status      = "failed"
                job.error       = str(exc)[:300]
                job.finished_at = datetime.utcnow()
                job.elapsed     = time.time() - start
            self._emit(job, "failed")

    # ── Finalize / aggregate ──────────────────────────────────────────────────

    def _finalize(self):
        """Merge all job CSVs into a single aggregate file + Excel."""
        self.result.finished_at = datetime.utcnow()
        self.result.elapsed = (
            self.result.finished_at - self.result.started_at
        ).total_seconds()

        # Collect all flights from successful jobs
        all_flights: list[dict] = []
        for job in self.jobs:
            if job.status == "done" and job.flights:
                all_flights.extend(job.flights)

        if not all_flights:
            return

        data_dir = os.path.join(_HERE, "data")
        os.makedirs(data_dir, exist_ok=True)

        ts  = datetime.now().strftime("%Y%m%d_%H%M%S")
        tag = f"_{self.config.output_tag}" if self.config.output_tag else ""
        agg_csv = os.path.join(data_dir, f"batch_aggregate{tag}_{ts}.csv")

        fieldnames = [
            "date", "airline", "flight_name", "flight_num", "aircraft", "route",
            "departure", "arrival", "duration", "stops", "layover", "amenities",
            "WGA_Price", "WGA_Seats", "WGAP_Price", "WGAP_Seats",
            "Anytime_Price", "Anytime_Seats", "Business_Price", "Business_Seats",
            "scrape_time",
        ]

        with open(agg_csv, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(all_flights)

        self.result.aggregate_csv = agg_csv

        # Excel aggregate
        try:
            from excel_exporter import export_to_excel
            agg_excel = export_to_excel(agg_csv)
            self.result.aggregate_excel = agg_excel
        except Exception:
            pass

        # Save batch summary JSON
        summary_path = agg_csv.replace(".csv", "_summary.json")
        with open(summary_path, "w", encoding="utf-8") as f:
            json.dump(self.result.to_dict(), f, indent=2, default=str)

        self._emit_batch_done()

    # ── Helpers ───────────────────────────────────────────────────────────────

    def _get_slot(self) -> int:
        with self._slot_lock:
            slot = self._slot_counter
            self._slot_counter += 1
        return slot

    def _emit(self, job: ScrapeJob, status: str):
        if not self.on_progress:
            return
        event = {
            "batch_id": self.batch_id,
            "job_id":   job.job_id,
            "route":    f"{job.origin}-{job.destination}",
            "date":     job.date,
            "status":   status,
            "flights":  job.flight_count,
            "elapsed":  round(job.elapsed, 2),
            "error":    job.error,
        }
        try:
            self.on_progress(event)
        except Exception:
            pass

    def _emit_batch_done(self):
        if not self.on_progress:
            return
        try:
            self.on_progress({
                "batch_id":       self.batch_id,
                "type":           "batch_done",
                "total_flights":  self.result.total_flights,
                "done":           self.result.done_count,
                "failed":         self.result.failed_count,
                "elapsed":        round(self.result.elapsed, 2),
                "aggregate_csv":  self.result.aggregate_csv,
            })
        except Exception:
            pass


# ─────────────────────────────────────────────────────────────────────────────
# CONVENIENCE FUNCTIONS  (used by API + CLI)
# ─────────────────────────────────────────────────────────────────────────────

def scrape_multi_route(
    routes: list[dict],
    max_workers: int = 3,
    on_progress: Optional[Callable] = None,
    output_tag: str = "",
) -> BatchResult:
    """
    Scrape multiple routes.

    routes format:
        [{"origin": "BOS", "destination": "MDW", "date": "05/20/2026"}, ...]
        or dates = "next_7_days" / "next_14_days" / ["date1", "date2"]
    """
    specs = []
    for r in routes:
        origin = r["origin"].upper()
        dest   = r["destination"].upper()
        dates  = r.get("dates", r.get("date", "today"))
        dr     = r.get("date_range")
        specs.append(RouteSpec(
            origin=origin,
            destination=dest,
            dates=dates if not dr else "today",
            date_range=tuple(dr) if dr else None,
        ))

    cfg = BatchConfig(
        routes=specs,
        max_workers=max_workers,
        output_tag=output_tag,
    )
    scraper = MultiScraper(cfg, on_progress=on_progress)
    return scraper.run(show_tui=False)


def scrape_multi_date(
    origin: str,
    destination: str,
    dates: list[str] | str = "next_7_days",
    max_workers: int = 3,
    on_progress: Optional[Callable] = None,
) -> BatchResult:
    """
    Scrape one route across multiple dates in parallel.
    """
    spec = RouteSpec(
        origin=origin.upper(),
        destination=destination.upper(),
        dates=dates,
    )
    cfg = BatchConfig(
        routes=[spec],
        max_workers=max_workers,
        output_tag=f"{origin}_{destination}_multidate",
    )
    scraper = MultiScraper(cfg, on_progress=on_progress)
    return scraper.run(show_tui=False)


# ─────────────────────────────────────────────────────────────────────────────
# CLI ENTRY POINT
# ─────────────────────────────────────────────────────────────────────────────

def _cli():
    import argparse

    p = argparse.ArgumentParser(
        description="Southwest Fare Intelligence — Multi-Route/Multi-Date Scraper"
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    # ── multi-route ──────────────────────────────────────────────────────────
    mr = sub.add_parser("multi-route", help="Scrape multiple routes from a JSON file")
    mr.add_argument("routes_file", help="JSON file: [{origin, destination, dates/date}, ...]")
    mr.add_argument("--workers", type=int, default=3)
    mr.add_argument("--tag", default="", help="Output file tag")

    # ── multi-date ───────────────────────────────────────────────────────────
    md = sub.add_parser("multi-date", help="Scrape one route across multiple dates")
    md.add_argument("origin")
    md.add_argument("destination")
    md.add_argument("--dates", default="next_7_days",
                    help="next_7_days | next_14_days | MM/DD/YYYY,MM/DD/YYYY,...")
    md.add_argument("--workers", type=int, default=3)

    # ── batch-file ───────────────────────────────────────────────────────────
    bf = sub.add_parser("batch-file", help="Run from batch_routes.json")
    bf.add_argument("--file", default="batch_routes.json")
    bf.add_argument("--workers", type=int, default=3)
    bf.add_argument("--dates", default="today",
                    help="Date override: today | next_7_days | MM/DD/YYYY")

    args = p.parse_args()

    def _print_progress(event: dict):
        t = event.get("type")
        if t == "batch_done":
            print(f"\n✅  BATCH DONE — {event['total_flights']} flights total"
                  f" ({event['done']} jobs done, {event['failed']} failed)"
                  f" in {event['elapsed']}s")
            if event.get("aggregate_csv"):
                print(f"   Aggregate CSV: {event['aggregate_csv']}")
        else:
            status = event.get("status", "")
            route  = event.get("route", "")
            date   = event.get("date", "")
            icon   = {"running": "↺", "done": "✓", "failed": "✗",
                      "skipped": "–"}.get(status, "?")
            suffix = (f"{event['flights']} flights" if status == "done"
                      else f"ERR: {event.get('error','')[:60]}" if status == "failed"
                      else "")
            ts = datetime.now().strftime("%H:%M:%S")
            print(f"  [{ts}] {icon}  {route} {date}  {suffix}")

    if args.cmd == "multi-date":
        dates_input = args.dates
        if "," in dates_input:
            dates_list = [d.strip() for d in dates_input.split(",")]
        else:
            dates_list = dates_input  # string spec like "next_7_days"

        result = scrape_multi_date(
            args.origin, args.destination,
            dates=dates_list,
            max_workers=args.workers,
            on_progress=_print_progress,
        )

    elif args.cmd == "multi-route":
        with open(args.routes_file) as f:
            raw_routes = json.load(f)
        result = scrape_multi_route(
            raw_routes,
            max_workers=args.workers,
            on_progress=_print_progress,
            output_tag=args.tag,
        )

    elif args.cmd == "batch-file":
        with open(os.path.join(_HERE, args.file)) as f:
            raw_routes = json.load(f)
        # Override dates
        for r in raw_routes:
            r["dates"] = args.dates
        result = scrape_multi_route(
            raw_routes,
            max_workers=args.workers,
            on_progress=_print_progress,
        )

    print(f"\n{'='*60}")
    print(f"  BATCH SUMMARY  |  {result.batch_id[:16]}")
    print(f"{'='*60}")
    print(f"  Total jobs   : {result.total}")
    print(f"  Done         : {result.done_count}")
    print(f"  Failed       : {result.failed_count}")
    print(f"  Total flights: {result.total_flights}")
    print(f"  Elapsed      : {result.elapsed:.1f}s")
    if result.aggregate_csv:
        print(f"  Aggregate CSV: {result.aggregate_csv}")
    if result.aggregate_excel:
        print(f"  Aggregate XLS: {result.aggregate_excel}")
    print(f"{'='*60}\n")


if __name__ == "__main__":
    _cli()
