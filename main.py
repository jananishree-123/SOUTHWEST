"""
Southwest Fare Intelligence Suite v3.0.0
main.py — Unified Entry Point

Modes:
  python main.py                  → Production server (Dashboard + API)
  python main.py --cli            → Interactive single scrape
  python main.py --batch          → Run batch from batch_routes.json
  python main.py --multi-date BOS MDW next_7_days
  python main.py --schedule       → Run scheduler daemon
"""

import io
import os
import sys
import logging
import threading
from datetime import datetime
from dotenv import load_dotenv

# UTF-8 safety (Windows terminals)
if sys.stdout.encoding and sys.stdout.encoding.lower() != "utf-8":
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
if sys.stderr.encoding and sys.stderr.encoding.lower() != "utf-8":
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")

load_dotenv()

# Ensure dirs exist
for _d in ("data", "logs"):
    os.makedirs(os.path.join(os.path.dirname(os.path.abspath(__file__)), _d), exist_ok=True)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    handlers=[
        logging.FileHandler(
            os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs", "production.log")
        ),
        logging.StreamHandler(sys.stdout),
    ],
)
logger = logging.getLogger("SouthwestV3")

from waitress import serve
from dashboard import app
from airports import SOUTHWEST_AIRPORTS, validate_airport, get_airport_display, resolve_airport_with_google_api


# ─────────────────────────────────────────────────────────────────────────────
# CLI helpers
# ─────────────────────────────────────────────────────────────────────────────

def _search_airport(query):
    query = query.lower()
    return [
        code for code, info in SOUTHWEST_AIRPORTS.items()
        if query in info["city"].lower() or query in code.lower()
    ]


def _get_validated_airport(prompt):
    while True:
        val = input(prompt).strip().upper()
        if validate_airport(val):
            print(f"  ✓  {get_airport_display(val)}")
            return val
        
        # 1. Search locally first
        matches = _search_airport(val)
        if matches:
            print("  Did you mean one of these?")
            for i, m in enumerate(matches[:5]):
                print(f"    {i+1}. {get_airport_display(m)}")
            choice = input("  Select number or search again: ").strip()
            if choice.isdigit() and 1 <= int(choice) <= len(matches):
                selected = matches[int(choice) - 1]
                print(f"  ✓  {get_airport_display(selected)}")
                return selected
        else:
            # 2. Try Google API resolver using Gemini fallback
            google_key = os.getenv("GOOGLE_API_KEY")
            if google_key:
                print(f"  Searching '{val}' via Google Airport Resolver...")
                resolved_code = resolve_airport_with_google_api(val, google_key)
                if resolved_code and validate_airport(resolved_code):
                    print(f"  ✓  Resolved via Google API: {get_airport_display(resolved_code)}")
                    return resolved_code
            
            print(f"  '{val}' is not a valid Southwest airport.")


# ─────────────────────────────────────────────────────────────────────────────
# Mode handlers
# ─────────────────────────────────────────────────────────────────────────────

def start_interactive_mode():
    print("\n" + "=" * 55)
    print("    SOUTHWEST INTELLIGENCE SUITE v3.0.0 — CLI")
    print("=" * 55)
    origin      = _get_validated_airport("Origin (city or code): ")
    destination = _get_validated_airport("Destination (city or code): ")
    today       = datetime.now().strftime("%m/%d/%Y")
    date        = input(f"Travel date MM/DD/YYYY [default {today}]: ").strip() or today
    print(f"\nScraping {origin} → {destination} on {date}...\n")
    import subprocess
    subprocess.run([sys.executable, "raw_southwest.py", origin, destination, date])


def start_batch_mode():
    """Run batch_routes.json with user-specified date scope."""
    import json
    batch_file = os.path.join(os.path.dirname(os.path.abspath(__file__)), "batch_routes.json")
    if not os.path.exists(batch_file):
        print(f"ERROR: {batch_file} not found.")
        sys.exit(1)

    with open(batch_file) as f:
        routes = json.load(f)

    dates = input("Date scope [today / next_7_days / next_14_days, default=today]: ").strip() or "today"
    workers = input("Max parallel workers [default=3]: ").strip()
    workers = int(workers) if workers.isdigit() else 3

    for r in routes:
        r["dates"] = dates

    print(f"\nRunning {len(routes)} routes with {workers} workers, date scope: {dates}\n")

    from multi_scraper import scrape_multi_route

    def _on_progress(event):
        t = event.get("type")
        if t == "batch_done":
            print(f"\n✅  BATCH COMPLETE — {event['total_flights']} flights in {event['elapsed']}s")
        else:
            status = event.get("status", "")
            icon = {"running": "↺", "done": "✓", "failed": "✗"}.get(status, "?")
            suffix = (
                f"{event['flights']} flights" if status == "done"
                else f"ERR: {event.get('error','')[:50]}" if status == "failed"
                else ""
            )
            print(f"  {icon}  {event.get('route','')} {event.get('date','')}  {suffix}")

    result = scrape_multi_route(
        routes,
        max_workers=workers,
        on_progress=_on_progress,
        output_tag="cli_batch",
    )

    print(f"\n{'='*55}")
    print(f"  Done: {result.done_count}  |  Failed: {result.failed_count}")
    print(f"  Total flights: {result.total_flights}")
    if result.aggregate_csv:
        print(f"  Aggregate CSV: {result.aggregate_csv}")
    print(f"{'='*55}\n")


def start_multidate_mode(args):
    """python main.py --multi-date BOS MDW next_7_days"""
    if len(args) < 3:
        print("Usage: python main.py --multi-date ORIGIN DEST [date_scope]")
        sys.exit(1)

    origin = args[0].upper()
    dest   = args[1].upper()
    scope  = args[2] if len(args) > 2 else "next_7_days"

    if not validate_airport(origin):
        print(f"Invalid airport: {origin}")
        sys.exit(1)
    if not validate_airport(dest):
        print(f"Invalid airport: {dest}")
        sys.exit(1)

    print(f"\nMulti-date scrape: {origin} → {dest}, scope: {scope}\n")

    from multi_scraper import scrape_multi_date

    def _on_progress(event):
        t = event.get("type")
        if t == "batch_done":
            print(f"\n✅  COMPLETE — {event['total_flights']} flights in {event['elapsed']}s")
            if event.get("aggregate_csv"):
                print(f"  CSV: {event['aggregate_csv']}")
        else:
            status = event.get("status", "")
            icon = {"running": "↺", "done": "✓", "failed": "✗"}.get(status, "?")
            suffix = f"{event['flights']} flights" if status == "done" else ""
            print(f"  {icon}  {event.get('date','')}  {suffix}")

    result = scrape_multi_date(
        origin, dest, dates=scope, on_progress=_on_progress
    )

    print(f"\n  Total flights: {result.total_flights}")
    if result.aggregate_csv:
        print(f"  Aggregate CSV: {result.aggregate_csv}")


def start_schedule_mode():
    from scheduler import main as sched_main
    print("Starting scheduler daemon...")
    sched_main()


def start_api_server():
    try:
        import uvicorn
        api_port = int(os.getenv("API_PORT", 8000))
        logger.info(f"Starting FastAPI on port {api_port}...")
        uvicorn.run("api:app", host="0.0.0.0", port=api_port, log_level="warning")
    except Exception as e:
        logger.error(f"FastAPI failed: {e}")


def start_production_server():
    port = int(os.getenv("PORT", 5000))

    api_thread = threading.Thread(target=start_api_server, daemon=True)
    api_thread.start()
    logger.info("FastAPI thread launched (port 8000)")

    logger.info(f"Dashboard starting on port {port}...")
    print(f"""
╔══════════════════════════════════════════════╗
║  Southwest Fare Intelligence v3.0.0  B2B     ║
╠══════════════════════════════════════════════╣
║  Dashboard  →  http://localhost:{port}          ║
║  API        →  http://localhost:8000/docs    ║
║  Portal     →  http://localhost:8000/portal  ║
╚══════════════════════════════════════════════╝

  NEW in v3.0.0:
  • Multi-route parallel batch scraping
  • Multi-date scraping (1 route × N dates)
  • Live SSE batch progress streams
  • Batch CSV/Excel aggregation
  • God-level dark UI with fare calendar

  CLI modes:
    python main.py --cli
    python main.py --batch
    python main.py --multi-date BOS MDW next_7_days
    python main.py --schedule
""")
    serve(app, host="0.0.0.0", port=port, threads=8)


# ─────────────────────────────────────────────────────────────────────────────
# Entry point
# ─────────────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    args = sys.argv[1:]

    if not args:
        start_production_server()
    elif args[0] == "--cli":
        start_interactive_mode()
    elif args[0] == "--batch":
        start_batch_mode()
    elif args[0] == "--multi-date":
        start_multidate_mode(args[1:])
    elif args[0] == "--schedule":
        start_schedule_mode()
    elif args[0] == "--api-only":
        start_api_server()
    else:
        print(f"Unknown flag: {args[0]}")
        print("Usage: python main.py [--cli | --batch | --multi-date ORIG DEST SCOPE | --schedule | --api-only]")
        sys.exit(1)
