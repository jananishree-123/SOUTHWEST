"""
Southwest Fare Intelligence Suite v3.0.0
dashboard.py — Flask Dashboard with Multi-Route + Multi-Date Batch Support
"""

from __future__ import annotations

import csv
import glob
import json
import os
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime, timedelta
from flask import Flask, render_template, request, jsonify, Response, stream_with_context

from airports import SOUTHWEST_AIRPORTS, get_airports_by_region, AIRPORT_CODES
from batch_manager import batch_manager

app = Flask(__name__)
_HERE = os.path.dirname(os.path.abspath(__file__))

# ─────────────────────────────────────────────────────────────────────────────
# Single-scrape global state (legacy mode)
# ─────────────────────────────────────────────────────────────────────────────
scrape_status = {
    "is_running": False,
    "progress":   "Idle",
    "result_file": None,
    "quality_score": None,
    "flights": [],
}
_scrape_lock = threading.Lock()


def run_scraper_thread(engine: str, origin: str, destination: str, date: str):
    global scrape_status
    with _scrape_lock:
        scrape_status["is_running"]    = True
        scrape_status["progress"]      = "Initializing Engine..."
        scrape_status["flights"]       = []
        scrape_status["result_file"]   = None
        scrape_status["quality_score"] = None

    try:
        script_path = os.path.join(_HERE, "raw_southwest.py")
        env = {**os.environ, "PYTHONIOENCODING": "utf8", "PYTHONUNBUFFERED": "1"}
        cmd = [sys.executable, script_path, origin, destination, date]

        process = subprocess.Popen(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", env=env, bufsize=1,
        )

        while True:
            line = process.stdout.readline()
            if not line and process.poll() is not None:
                break
            line = line.strip()
            if line:
                with _scrape_lock:
                    if any(k in line for k in ("Verifying", "Bypassing", "Extracting",
                                               "Found", "Saving", "Parsing")):
                        scrape_status["progress"] = line[:120]

        process.wait()

        # Load latest CSV for this route
        data_dir = os.path.join(_HERE, "data")
        if os.path.exists(data_dir):
            files = [f for f in os.listdir(data_dir)
                     if f.endswith(".csv") and origin in f and destination in f]
            if files:
                latest = max(files, key=lambda x: os.path.getmtime(os.path.join(data_dir, x)))
                path   = os.path.join(data_dir, latest)
                with _scrape_lock:
                    scrape_status["result_file"] = latest
                    try:
                        with open(path, "r", encoding="utf-8-sig") as f:
                            scrape_status["flights"] = list(csv.DictReader(f))[-50:]
                    except Exception:
                        pass
                    stats_path = path.replace(".csv", "_stats.json")
                    if os.path.exists(stats_path):
                        with open(stats_path) as f:
                            scrape_status.update(json.load(f))

        with _scrape_lock:
            scrape_status["progress"] = "Complete"

    except Exception as e:
        with _scrape_lock:
            scrape_status["progress"] = f"Error: {e}"
    finally:
        with _scrape_lock:
            scrape_status["is_running"] = False


# ─────────────────────────────────────────────────────────────────────────────
# Routes
# ─────────────────────────────────────────────────────────────────────────────

@app.route("/")
def index():
    return render_template(
        "dashboard.html",
        airports=SOUTHWEST_AIRPORTS,
        regions=get_airports_by_region(),
        airport_codes=AIRPORT_CODES,
    )


@app.route("/api/scrape", methods=["POST"])
def start_scrape():
    global scrape_status
    with _scrape_lock:
        if scrape_status["is_running"]:
            return jsonify({"status": "error", "message": "Scrape already in progress"})

    data        = request.json or {}
    origin      = data.get("origin", "BOS").upper()
    destination = data.get("destination", "MDW").upper()
    date        = data.get("date", datetime.now().strftime("%m/%d/%Y"))
    engine      = data.get("engine", "AI Raw Engine")

    thread = threading.Thread(
        target=run_scraper_thread,
        args=(engine, origin, destination, date),
        daemon=True,
    )
    thread.start()
    return jsonify({"status": "success", "message": "Scrape started"})


@app.route("/api/status")
def get_status():
    with _scrape_lock:
        return jsonify(dict(scrape_status))


@app.route("/api/stream")
def stream():
    def generate():
        while True:
            with _scrape_lock:
                snap = dict(scrape_status)
            yield f"data: {json.dumps(snap)}\n\n"
            if not snap.get("is_running"):
                yield f"data: {json.dumps({**snap, 'done': True})}\n\n"
                break
            time.sleep(0.5)

    return Response(
        stream_with_context(generate()),
        mimetype="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# ─────────────────────────────────────────────────────────────────────────────
# Batch scrape (multi-route + multi-date)
# ─────────────────────────────────────────────────────────────────────────────

@app.route("/api/batch/submit", methods=["POST"])
def batch_submit():
    """
    Submit a batch job from the dashboard.

    Body JSON:
    {
      "routes": [
        {"origin": "BOS", "destination": "MDW", "dates": "next_7_days"},
        {"origin": "DAL", "destination": "HOU", "date": "05/20/2026"},
        ...
      ],
      "max_workers": 3,
      "output_tag": "morning_run"
    }
    """
    data = request.json or {}
    routes_raw  = data.get("routes", [])
    max_workers = int(data.get("max_workers", 3))
    output_tag  = data.get("output_tag", "")

    if not routes_raw:
        return jsonify({"status": "error", "message": "No routes provided"})

    # Compute total jobs
    from multi_scraper import RouteSpec
    total_jobs = 0
    for r in routes_raw:
        dr = r.get("date_range")
        spec = RouteSpec(
            origin=r.get("origin", "BOS").upper(),
            destination=r.get("destination", "MDW").upper(),
            dates=r.get("dates", r.get("date", "today")) if not dr else "today",
            date_range=tuple(dr) if dr else None,
        )
        total_jobs += len(spec.resolved_dates())

    batch_id = str(uuid.uuid4())

    # Register in batch manager
    batch_manager.create_batch(batch_id, {
        "total_jobs":  total_jobs,
        "routes":      len(routes_raw),
        "max_workers": max_workers,
        "source":      "dashboard",
    })

    def _run_batch():
        from multi_scraper import MultiScraper, BatchConfig, RouteSpec

        def _on_progress(event: dict):
            evt_type = event.get("type")
            if evt_type == "batch_done":
                batch_manager.finish_batch(batch_id, event)
            elif evt_type == "batch_failed":
                batch_manager.fail_batch(batch_id, event.get("error", ""))
            else:
                batch_manager.update_job(batch_id, event)

        try:
            specs = []
            for r in routes_raw:
                dr = r.get("date_range")
                specs.append(RouteSpec(
                    origin=r.get("origin", "BOS").upper(),
                    destination=r.get("destination", "MDW").upper(),
                    dates=r.get("dates", r.get("date", "today")) if not dr else "today",
                    date_range=tuple(dr) if dr else None,
                ))

            cfg     = BatchConfig(routes=specs, max_workers=max_workers, output_tag=output_tag)
            scraper = MultiScraper(cfg, on_progress=_on_progress)
            scraper.batch_id = batch_id
            scraper.run(show_tui=False)
        except Exception as e:
            batch_manager.fail_batch(batch_id, str(e))

    thread = threading.Thread(target=_run_batch, daemon=True)
    thread.start()

    return jsonify({
        "status":     "started",
        "batch_id":   batch_id,
        "total_jobs": total_jobs,
        "routes":     len(routes_raw),
    })


@app.route("/api/batch/status/<batch_id>")
def batch_status(batch_id: str):
    """Poll batch state."""
    batch = batch_manager.get_batch(batch_id)
    if not batch:
        return jsonify({"error": "Batch not found"}), 404
    return jsonify(batch)


@app.route("/api/batch/stream/<batch_id>")
def batch_stream(batch_id: str):
    """SSE stream for live batch progress."""
    import queue as _queue
    batch = batch_manager.get_batch(batch_id)
    if not batch:
        return jsonify({"error": "Not found"}), 404

    q: _queue.Queue = _queue.Queue(maxsize=200)

    def _cb(event: dict):
        try:
            q.put_nowait(json.dumps(event))
        except _queue.Full:
            pass

    batch_manager.subscribe(batch_id, _cb)

    def generate():
        try:
            # Initial snapshot
            snap = batch_manager.get_batch(batch_id)
            if snap:
                yield f"data: {json.dumps({'type': 'snapshot', **snap})}\n\n"

            while True:
                drained = False
                while True:
                    try:
                        msg = q.get_nowait()
                        yield f"data: {msg}\n\n"
                        drained = True
                    except _queue.Empty:
                        break

                snap = batch_manager.get_batch(batch_id)
                if snap and snap.get("status") in ("done", "failed"):
                    yield f"data: {json.dumps({'type': 'batch_done', **snap})}\n\n"
                    break

                if not drained:
                    time.sleep(0.4)
        finally:
            batch_manager.unsubscribe(batch_id, _cb)

    return Response(
        stream_with_context(generate()),
        mimetype="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.route("/api/batch/list")
def batch_list():
    return jsonify(batch_manager.list_batches(limit=30))


@app.route("/api/batch/history")
def batch_history():
    return jsonify(batch_manager.load_history(limit=50))


# ─────────────────────────────────────────────────────────────────────────────
# Data / history endpoints
# ─────────────────────────────────────────────────────────────────────────────

@app.route("/api/history")
def get_history():
    history = []
    data_dir = os.path.join(_HERE, "data")
    if not os.path.exists(data_dir):
        return jsonify(history)

    files = [f for f in os.listdir(data_dir) if f.endswith(".csv")]
    files.sort(key=lambda x: os.path.getmtime(os.path.join(data_dir, x)), reverse=True)

    for f in files[:30]:
        filepath = os.path.join(data_dir, f)
        try:
            parts = f.replace(".csv", "").split("_")
            if len(parts) >= 6:
                origin = parts[2] if not f.startswith("batch") else "BATCH"
                dest   = parts[3] if not f.startswith("batch") else ""
                ts     = "_".join(parts[4:6])
            else:
                origin, dest, ts = "N/A", "N/A", "N/A"

            with open(filepath, "r", encoding="utf-8") as ff:
                rows = sum(1 for _ in ff) - 1

            q_score = "N/A"
            j_path  = filepath.replace(".csv", "_validation.json")
            if os.path.exists(j_path):
                with open(j_path) as jf:
                    q_score = json.load(jf).get("overall_score", "N/A")

            history.append({
                "file":      f,
                "route":     f"{origin}-{dest}" if dest else origin,
                "timestamp": ts,
                "records":   rows,
                "quality":   q_score,
                "is_batch":  f.startswith("batch"),
            })
        except Exception:
            pass

    return jsonify(history)


@app.route("/api/price-history")
def price_history():
    route    = request.args.get("route", "")
    data_dir = os.path.join(_HERE, "data")
    history  = []
    if "-" not in route or not os.path.exists(data_dir):
        return jsonify(history)

    origin, dest = route.split("-", 1)
    pattern = os.path.join(data_dir, f"*_{origin}_{dest}_*.csv")

    for filepath in sorted(glob.glob(pattern)):
        try:
            with open(filepath, newline="", encoding="utf-8") as ff:
                rows = list(csv.DictReader(ff))
            if rows:
                ts     = rows[0].get("scrape_time", "")
                prices = []
                for r in rows:
                    p = r.get("WGA_Price", "N/A")
                    if p.startswith("$"):
                        try:
                            prices.append(float(p.replace("$", "").replace(",", "")))
                        except Exception:
                            pass
                if prices:
                    history.append({
                        "timestamp": ts,
                        "min_wga":   min(prices),
                        "avg_wga":   round(sum(prices) / len(prices), 2),
                        "max_wga":   max(prices),
                        "count":     len(prices),
                    })
        except Exception:
            pass

    return jsonify(history)


@app.route("/api/airports")
def airports_api():
    return jsonify(SOUTHWEST_AIRPORTS)


@app.route("/api/batch/load-preset", methods=["POST"])
def load_batch_preset():
    """Load from batch_routes.json with optional date override."""
    data      = request.json or {}
    dates     = data.get("dates", "today")
    max_w     = int(data.get("max_workers", 3))
    preset_f  = os.path.join(_HERE, "batch_routes.json")

    if not os.path.exists(preset_f):
        return jsonify({"error": "batch_routes.json not found"}), 404

    with open(preset_f) as f:
        routes = json.load(f)

    # Override dates
    for r in routes:
        r["dates"] = dates
        r.pop("date", None)

    # Reuse batch/submit logic
    with app.test_request_context(
        "/api/batch/submit",
        method="POST",
        json={"routes": routes, "max_workers": max_w, "output_tag": "preset"},
        content_type="application/json",
    ):
        return batch_submit()


if __name__ == "__main__":
    print("Southwest Fare Intelligence Suite v3.0.0 — Dashboard")
    print("  http://localhost:5000")
    app.run(port=5000, debug=False)
