import csv
import json
import os
import re
from datetime import datetime
from rich.console import Console
from rich.table import Table
from rich.panel import Panel

def validate_csv(filepath):
    console = Console()

    if not os.path.exists(filepath):
        console.print(f"[bold red]Validation Error:[/bold red] File not found: {filepath}")
        return False

    expected_fields = [
        "date", "airline", "flight_name", "flight_num", "aircraft", "route",
        "departure", "arrival", "duration", "stops", "layover", "amenities",
        "WGA_Price", "WGA_Seats", "WGAP_Price", "WGAP_Seats", "Anytime_Price",
        "Anytime_Seats", "Business_Price", "Business_Seats", "scrape_time"
    ]

    results = {
        "filepath": filepath,
        "timestamp": datetime.now().isoformat(),
        "total_records": 0,
        "checks": {},
        "overall_score": 0
    }

    with open(filepath, 'r', encoding='utf-8') as f:
        reader = csv.DictReader(f)
        headers = reader.fieldnames or []
        records = list(reader)

    total = len(records)
    results["total_records"] = total

    if total == 0:
        console.print("[bold yellow]Warning:[/bold yellow] CSV is empty. Validation cannot proceed.")
        return False

    missing_fields = [f for f in expected_fields if f not in headers]
    c1_pass = len(missing_fields) == 0
    results["checks"]["c1_headers"] = {
        "name": "Header Field Verification",
        "status": "PASS" if c1_pass else "FAIL",
        "affected": len(missing_fields),
        "percentage": 100.0 if c1_pass else 0.0,
        "details": missing_fields
    }

    c2_dep_missing = c3_arr_missing = c4_seat_price_bug = c5_wga_price_invalid = 0
    c6_route_invalid = c7_time_invalid = c8_flight_num_invalid = c9_duration_invalid = 0
    c10_stops_invalid = c11_all_fares_na = 0
    total_cells = 0
    valid_cells = 0

    for row in records:
        for field in expected_fields:
            total_cells += 1
            val = str(row.get(field, "")).strip()
            if val and val.lower() not in ["n/a", "unknown", "not available"]:
                valid_cells += 1

        dep = str(row.get("departure", "")).strip()
        if not dep or dep.lower() == "n/a": c2_dep_missing += 1

        arr = str(row.get("arrival", "")).strip()
        if not arr or arr.lower() == "n/a": c3_arr_missing += 1

        seat_bug = any("$" in str(row.get(sf, ""))
                       for sf in ["WGA_Seats", "WGAP_Seats", "Anytime_Seats", "Business_Seats"])
        if seat_bug: c4_seat_price_bug += 1

        wga_p = str(row.get("WGA_Price", "")).strip()
        if not (re.match(r'^\$\d+', wga_p) or wga_p in ["Sold Out", "N/A"]):
            c5_wga_price_invalid += 1

        route = str(row.get("route", "")).strip()
        if not re.match(r'^[A-Z]{3}-[A-Z]{3}(-[A-Z]{3})?$', route):
            c6_route_invalid += 1

        s_time = str(row.get("scrape_time", "")).strip()
        try:
            datetime.strptime(s_time, "%Y-%m-%d %H:%M:%S")
        except Exception:
            c7_time_invalid += 1

        fnum = str(row.get("flight_num", "")).strip()
        if not re.match(r'^\d+(/\d+)*$', fnum): c8_flight_num_invalid += 1

        dur = str(row.get("duration", "")).strip()
        if not re.match(r'^\d+h \d+m$', dur): c9_duration_invalid += 1

        stops = str(row.get("stops", "")).strip()
        if stops not in ["Nonstop", "1 stop", "2 stops"]: c10_stops_invalid += 1

        all_na = all(row.get(pf, "") == "N/A"
                     for pf in ["WGA_Price", "WGAP_Price", "Anytime_Price", "Business_Price"])
        if all_na: c11_all_fares_na += 1

    def add_check(key, name, count):
        results["checks"][key] = {
            "name": name,
            "status": "FAIL" if count > 0 else "PASS",
            "affected": count,
            "percentage": round((count / total) * 100, 1)
        }

    add_check("c2_dep",      "Missing Departure Time",      c2_dep_missing)
    add_check("c3_arr",      "Missing Arrival Time",        c3_arr_missing)
    add_check("c4_seat_bug", "Seat-Price Confusion Bug",    c4_seat_price_bug)
    add_check("c5_wga",      "Invalid WGA Price Format",    c5_wga_price_invalid)
    add_check("c6_route",    "Invalid Route Pattern",       c6_route_invalid)
    add_check("c7_time",     "Invalid Scrape Timestamp",    c7_time_invalid)
    add_check("c8_fnum",     "Invalid Flight Number",       c8_flight_num_invalid)
    add_check("c9_dur",      "Invalid Duration Format",     c9_duration_invalid)
    add_check("c10_stops",   "Invalid Stops Value",         c10_stops_invalid)
    add_check("c11_all_na",  "All Fares N/A (Scrape Fail)", c11_all_fares_na)

    score = round((valid_cells / total_cells) * 100, 1) if total_cells > 0 else 0
    results["overall_score"] = score

    # FIX BUG-03: Save validation JSON (was commented out + had 'r' mode bug)
    json_path = filepath.rsplit('.', 1)[0] + "_validation.json"
    with open(json_path, 'w', encoding='utf-8') as jf:
        json.dump(results, jf, indent=4)

    # Print Report
    table = Table(title="Data Quality Validation Report", expand=True)
    table.add_column("Check Name", style="cyan")
    table.add_column("Status", justify="center")
    table.add_column("Affected", justify="right", style="yellow")
    table.add_column("Percentage", justify="right")

    for k, v in results["checks"].items():
        st_color = "green" if v["status"] == "PASS" else "red"
        table.add_row(
            v["name"],
            f"[bold {st_color}]{v['status']}[/bold {st_color}]",
            str(v["affected"]),
            f"{v['percentage']}%"
        )

    score_color = "green" if score > 95 else "yellow" if score >= 80 else "red"
    console.print("\n")
    console.print(table)
    console.print(f"Overall Quality Score: [bold {score_color}]{score}%[/bold {score_color}]")
    console.print(f"[dim]Report saved to: {json_path}[/dim]\n")

    if score < 80:
        warning = Panel("[bold red]DATA QUALITY WARNING — review output before delivering to clients.[/bold red]",
                        border_style="red")
        console.print(warning)

    return results


if __name__ == "__main__":
    import sys
    if len(sys.argv) > 1:
        validate_csv(sys.argv[1])
    else:
        print("Usage: python validator.py <path_to_csv>")
