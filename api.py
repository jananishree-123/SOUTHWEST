"""
Southwest Fare Intelligence API — v3.0.0
FastAPI B2B wrapper with:
  • Single-job scrape (existing)
  • Multi-route batch scrape (NEW)
  • Multi-date scrape (NEW)
  • Live SSE batch progress stream (NEW)
  • Batch result download (NEW)
  • Full auth, rate limiting, quota management
"""

from __future__ import annotations

import csv
import json
import os
import queue
import random
import sqlite3
import threading
import time
import uuid
from collections import defaultdict
from datetime import datetime, timedelta
from typing import Optional, List

from fastapi import FastAPI, Header, HTTPException, BackgroundTasks, Request
from fastapi.responses import JSONResponse, HTMLResponse, StreamingResponse
from pydantic import BaseModel

from batch_manager import batch_manager

# ─────────────────────────────────────────────────────────────────────────────
# App
# ─────────────────────────────────────────────────────────────────────────────
app = FastAPI(
    title="Southwest Fare Intelligence API",
    version="3.0.0",
    description="Real-time Southwest Airlines fare data. Multi-route, multi-date B2B scraping API.",
)

_HERE = os.path.dirname(os.path.abspath(__file__))

# ─────────────────────────────────────────────────────────────────────────────
# Database
# ─────────────────────────────────────────────────────────────────────────────
DB_PATH = os.path.join(_HERE, "clients.db")


def get_db():
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with get_db() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS clients (
                api_key      TEXT PRIMARY KEY,
                name         TEXT NOT NULL,
                tier         TEXT NOT NULL DEFAULT 'starter',
                calls_used   INTEGER NOT NULL DEFAULT 0,
                calls_limit  INTEGER NOT NULL DEFAULT 500,
                status       TEXT NOT NULL DEFAULT 'active',
                created_at   TEXT NOT NULL
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS batch_log (
                batch_id   TEXT PRIMARY KEY,
                api_key    TEXT NOT NULL,
                created_at TEXT NOT NULL,
                job_count  INTEGER NOT NULL DEFAULT 0,
                status     TEXT NOT NULL DEFAULT 'running'
            )
        """)
        conn.commit()


TIER_LIMITS = {"starter": 500, "business": 5000, "enterprise": 999999}
TIER_WORKERS = {"starter": 2,   "business": 4,    "enterprise": 8}

init_db()

# ─────────────────────────────────────────────────────────────────────────────
# Rate limiting
# ─────────────────────────────────────────────────────────────────────────────
_rate_store: dict[str, list[float]] = defaultdict(list)
RATE_LIMIT_PER_MINUTE = int(os.getenv("RATE_LIMIT_PER_MINUTE", "10"))


def check_rate_limit(api_key: str):
    now = time.time()
    _rate_store[api_key] = [t for t in _rate_store[api_key] if now - t < 60]
    if len(_rate_store[api_key]) >= RATE_LIMIT_PER_MINUTE:
        raise HTTPException(
            status_code=429,
            detail=f"Rate limit: max {RATE_LIMIT_PER_MINUTE} requests/minute",
        )
    _rate_store[api_key].append(now)


# ─────────────────────────────────────────────────────────────────────────────
# Auth
# ─────────────────────────────────────────────────────────────────────────────
def verify_key(x_api_key: str = Header(...)) -> sqlite3.Row:
    with get_db() as conn:
        row = conn.execute(
            "SELECT * FROM clients WHERE api_key = ?", (x_api_key,)
        ).fetchone()
    if not row or row["status"] != "active":
        raise HTTPException(status_code=403, detail="Invalid or inactive API key")
    if row["calls_used"] >= row["calls_limit"]:
        raise HTTPException(status_code=429, detail="Monthly quota reached")
    return row


def increment_usage(api_key: str, amount: int = 1):
    with get_db() as conn:
        conn.execute(
            "UPDATE clients SET calls_used = calls_used + ? WHERE api_key = ?",
            (amount, api_key),
        )
        conn.commit()


# ─────────────────────────────────────────────────────────────────────────────
# Legacy single-job store (kept for /scrape backward compat)
# ─────────────────────────────────────────────────────────────────────────────
_jobs: dict[str, dict] = {}
_jobs_lock = threading.Lock()
MAX_CONCURRENT = 5
FARE_MAP = [
    ("Business Select", "Business"), ("Anytime", "Anytime"),
    ("Wanna Get Away Plus", "WGAP"), ("Wanna Get Away", "WGA"),
    ("Choice Extra", "Business"), ("Choice Preferred", "Anytime"),
    ("Choice", "WGAP"), ("Basic", "WGA"),
]


def _active_count() -> int:
    with _jobs_lock:
        return sum(1 for j in _jobs.values() if j["status"] == "running")


def _cleanup_old_jobs():
    cutoff = datetime.utcnow() - timedelta(hours=24)
    with _jobs_lock:
        to_del = [jid for jid, j in _jobs.items()
                  if datetime.fromisoformat(j["created_at"]) < cutoff]
        for jid in to_del:
            del _jobs[jid]


def _load_proxy() -> Optional[str]:
    try:
        from proxies_rotate import ProxyRotator
        rotator = ProxyRotator(os.path.join(_HERE, "proxies.txt"))
        return rotator.get_best_proxy()
    except Exception:
        pass
    proxy_file = os.path.join(_HERE, "proxies.txt")
    if os.path.exists(proxy_file):
        with open(proxy_file) as f:
            proxies = [l.strip() for l in f if l.strip() and not l.startswith("#")]
        return random.choice(proxies) if proxies else None
    return None


# ─────────────────────────────────────────────────────────────────────────────
# Schemas
# ─────────────────────────────────────────────────────────────────────────────

class ScrapeRequest(BaseModel):
    origin:      str
    destination: str
    date:        str  # MM/DD/YYYY


class RouteItem(BaseModel):
    origin:      str
    destination: str
    dates:       str | List[str] = "today"
    # dates = "today" | "next_7_days" | "next_14_days" | "next_30_days"
    # dates = ["MM/DD/YYYY", "MM/DD/YYYY", ...]
    date_range:  Optional[List[str]] = None  # [start, end] inclusive


class BatchScrapeRequest(BaseModel):
    routes:       List[RouteItem]
    max_workers:  Optional[int]  = None   # Auto from tier if None
    output_tag:   Optional[str]  = ""


class MultiDateRequest(BaseModel):
    origin:      str
    destination: str
    dates:       str | List[str] = "next_7_days"
    max_workers: Optional[int]   = None


# ─────────────────────────────────────────────────────────────────────────────
# Background: single-job runner (legacy)
# ─────────────────────────────────────────────────────────────────────────────
def _run_single_scrape(job_id: str, origin: str, destination: str, date: str):
    import subprocess, sys
    with _jobs_lock:
        _jobs[job_id]["status"] = "running"
    try:
        result = subprocess.run(
            [sys.executable, os.path.join(_HERE, "raw_southwest.py"),
             origin, destination, date, "--json-output", "--no-dashboard"],
            capture_output=True, text=True, timeout=300, cwd=_HERE,
        )
        if result.returncode != 0:
            raise RuntimeError(result.stderr[-300:])

        payload = json.loads(result.stdout.strip())
        flights = payload.get("flights", [])
        with _jobs_lock:
            _jobs[job_id]["status"]       = "done"
            _jobs[job_id]["flights"]      = flights
            _jobs[job_id]["flight_count"] = len(flights)
            _jobs[job_id]["scrape_time"]  = datetime.utcnow().isoformat()
    except Exception as e:
        with _jobs_lock:
            _jobs[job_id]["status"] = "failed"
            _jobs[job_id]["error"]  = str(e)[:300]


# ─────────────────────────────────────────────────────────────────────────────
# Background: batch runner
# ─────────────────────────────────────────────────────────────────────────────
def _run_batch_background(batch_id: str, routes_raw: list, max_workers: int,
                           output_tag: str, api_key: str, job_count: int):
    from multi_scraper import scrape_multi_route, RouteSpec, BatchConfig, MultiScraper

    def _on_progress(event: dict):
        evt_type = event.get("type")
        if evt_type == "batch_done":
            batch_manager.finish_batch(batch_id, event)
        elif evt_type == "batch_failed":
            batch_manager.fail_batch(batch_id, event.get("error", "Unknown"))
        else:
            batch_manager.update_job(batch_id, event)

    try:
        specs = []
        for r in routes_raw:
            dr = r.get("date_range")
            specs.append(RouteSpec(
                origin=r["origin"].upper(),
                destination=r["destination"].upper(),
                dates=r.get("dates", "today") if not dr else "today",
                date_range=tuple(dr) if dr else None,
            ))

        cfg = BatchConfig(
            routes=specs,
            max_workers=max_workers,
            output_tag=output_tag,
        )
        scraper = MultiScraper(cfg, on_progress=_on_progress)
        scraper.batch_id = batch_id   # Force batch_id to match
        result = scraper.run(show_tui=False)

        # Charge quota — one call per job
        increment_usage(api_key, result.done_count)

        # Update DB log
        with get_db() as conn:
            conn.execute(
                "UPDATE batch_log SET status = ? WHERE batch_id = ?",
                ("done", batch_id),
            )
            conn.commit()

    except Exception as e:
        batch_manager.fail_batch(batch_id, str(e))
        with get_db() as conn:
            conn.execute(
                "UPDATE batch_log SET status = ? WHERE batch_id = ?",
                ("failed", batch_id),
            )
            conn.commit()


# ─────────────────────────────────────────────────────────────────────────────
# Endpoints
# ─────────────────────────────────────────────────────────────────────────────

@app.get("/health")
def health():
    _cleanup_old_jobs()
    batch_manager.cleanup_old(48)
    running = sum(1 for j in _jobs.values() if j.get("status") == "running")
    done    = sum(1 for j in _jobs.values() if j.get("status") == "done")
    batches = batch_manager.list_batches(limit=5)
    return {
        "status":        "ok",
        "version":       "3.0.0",
        "jobs_running":  running,
        "jobs_done":     done,
        "recent_batches": len(batches),
    }


# ── Single-job scrape (backward compat) ──────────────────────────────────────

@app.post("/scrape")
def scrape(
    req: ScrapeRequest,
    background_tasks: BackgroundTasks,
    x_api_key: str = Header(...),
):
    client = verify_key(x_api_key)
    check_rate_limit(client["api_key"])

    if _active_count() >= MAX_CONCURRENT:
        raise HTTPException(status_code=503, detail="Server busy — max concurrent jobs reached")

    job_id = str(uuid.uuid4())
    with _jobs_lock:
        _jobs[job_id] = {
            "status":     "queued",
            "flights":    [],
            "error":      None,
            "created_at": datetime.utcnow().isoformat(),
            "api_key":    client["api_key"],
        }

    background_tasks.add_task(
        _run_single_scrape, job_id,
        req.origin.upper(), req.destination.upper(), req.date,
    )
    return {"job_id": job_id, "status": "queued", "eta_seconds": 45}


@app.get("/result/{job_id}")
def get_result(job_id: str, x_api_key: str = Header(...)):
    client = verify_key(x_api_key)
    with _jobs_lock:
        job = _jobs.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    if job["api_key"] != client["api_key"]:
        raise HTTPException(status_code=403, detail="Access denied")
    if job["status"] == "done":
        increment_usage(client["api_key"])
    return {
        "status":       job["status"],
        "flights":      job.get("flights", []),
        "flight_count": job.get("flight_count", 0),
        "scrape_time":  job.get("scrape_time"),
        "error":        job.get("error"),
    }


# ── Batch scrape (multi-route + multi-date) ───────────────────────────────────

@app.post("/batch-scrape")
def batch_scrape(
    req: BatchScrapeRequest,
    background_tasks: BackgroundTasks,
    x_api_key: str = Header(...),
):
    """
    Submit a multi-route / multi-date batch job.

    Each RouteItem can specify:
      • dates: "today" | "next_7_days" | "next_14_days" | "next_30_days" | ["MM/DD/YYYY", ...]
      • date_range: ["MM/DD/YYYY", "MM/DD/YYYY"] (start + end, inclusive)

    Returns batch_id — poll /batch/{batch_id} or stream /batch/{batch_id}/stream.
    """
    client = verify_key(x_api_key)
    check_rate_limit(client["api_key"])

    # Expand total job count for quota pre-check
    from multi_scraper import RouteSpec
    total_jobs = 0
    routes_raw = []
    for r in req.routes:
        spec = RouteSpec(
            origin=r.origin.upper(),
            destination=r.destination.upper(),
            dates=r.dates if not r.date_range else "today",
            date_range=tuple(r.date_range) if r.date_range else None,
        )
        n = len(spec.resolved_dates())
        total_jobs += n
        routes_raw.append({
            "origin":      r.origin.upper(),
            "destination": r.destination.upper(),
            "dates":       r.dates,
            "date_range":  r.date_range,
        })

    # Check quota
    remaining = client["calls_limit"] - client["calls_used"]
    if total_jobs > remaining:
        raise HTTPException(
            status_code=429,
            detail=f"Batch needs {total_jobs} credits but you only have {remaining} remaining",
        )

    # Workers: tier-based auto or user override
    tier_workers = TIER_WORKERS.get(client["tier"], 2)
    max_workers  = min(req.max_workers or tier_workers, tier_workers)

    batch_id = str(uuid.uuid4())

    # Register batch
    batch_manager.create_batch(batch_id, {
        "total_jobs":  total_jobs,
        "routes":      len(req.routes),
        "max_workers": max_workers,
        "tier":        client["tier"],
    })

    # Log to DB
    with get_db() as conn:
        conn.execute(
            "INSERT INTO batch_log (batch_id, api_key, created_at, job_count, status) VALUES (?,?,?,?,?)",
            (batch_id, client["api_key"], datetime.utcnow().isoformat(), total_jobs, "running"),
        )
        conn.commit()

    background_tasks.add_task(
        _run_batch_background,
        batch_id, routes_raw, max_workers,
        req.output_tag or "", client["api_key"], total_jobs,
    )

    return {
        "batch_id":    batch_id,
        "status":      "queued",
        "total_jobs":  total_jobs,
        "max_workers": max_workers,
        "eta_seconds": total_jobs * 60 // max_workers,
        "poll_url":    f"/batch/{batch_id}",
        "stream_url":  f"/batch/{batch_id}/stream",
    }


@app.post("/multi-date-scrape")
def multi_date_scrape(
    req: MultiDateRequest,
    background_tasks: BackgroundTasks,
    x_api_key: str = Header(...),
):
    """
    Convenience endpoint: scrape one route across multiple dates in parallel.
    """
    client = verify_key(x_api_key)
    check_rate_limit(client["api_key"])

    from multi_scraper import RouteSpec
    spec = RouteSpec(
        origin=req.origin.upper(),
        destination=req.destination.upper(),
        dates=req.dates,
    )
    total_jobs = len(spec.resolved_dates())

    remaining = client["calls_limit"] - client["calls_used"]
    if total_jobs > remaining:
        raise HTTPException(status_code=429,
            detail=f"Need {total_jobs} credits, have {remaining}")

    tier_workers = TIER_WORKERS.get(client["tier"], 2)
    max_workers  = min(req.max_workers or tier_workers, tier_workers)

    batch_id   = str(uuid.uuid4())
    routes_raw = [{
        "origin":      req.origin.upper(),
        "destination": req.destination.upper(),
        "dates":       req.dates,
    }]

    batch_manager.create_batch(batch_id, {
        "total_jobs":  total_jobs,
        "routes":      1,
        "max_workers": max_workers,
        "tier":        client["tier"],
    })

    background_tasks.add_task(
        _run_batch_background,
        batch_id, routes_raw, max_workers,
        f"{req.origin}_{req.destination}", client["api_key"], total_jobs,
    )

    return {
        "batch_id":   batch_id,
        "status":     "queued",
        "total_jobs": total_jobs,
        "route":      f"{req.origin.upper()}-{req.destination.upper()}",
        "stream_url": f"/batch/{batch_id}/stream",
    }


@app.get("/batch/{batch_id}")
def get_batch(batch_id: str, x_api_key: str = Header(...)):
    """Poll batch status + results."""
    verify_key(x_api_key)
    batch = batch_manager.get_batch(batch_id)
    if not batch:
        raise HTTPException(status_code=404, detail="Batch not found")
    return batch


@app.get("/batch/{batch_id}/stream")
async def stream_batch(batch_id: str, request: Request):
    """
    Server-Sent Events stream for real-time batch progress.
    No auth required (batch_id is the implicit token).
    Connect and receive events until the batch completes.
    """
    batch = batch_manager.get_batch(batch_id)
    if not batch:
        raise HTTPException(status_code=404, detail="Batch not found")

    event_queue: queue.Queue = queue.Queue(maxsize=500)

    def _on_event(event: dict):
        try:
            event_queue.put_nowait(json.dumps(event))
        except queue.Full:
            pass

    batch_manager.subscribe(batch_id, _on_event)

    async def _generator():
        try:
            # Send current state immediately
            current = batch_manager.get_batch(batch_id)
            if current:
                yield f"data: {json.dumps({'type': 'snapshot', **current})}\n\n"

            while True:
                if await request.is_disconnected():
                    break

                # Drain event queue
                drained = False
                while True:
                    try:
                        msg = event_queue.get_nowait()
                        yield f"data: {msg}\n\n"
                        drained = True
                    except queue.Empty:
                        break

                # Check if done
                current = batch_manager.get_batch(batch_id)
                if current and current.get("status") in ("done", "failed"):
                    yield f"data: {json.dumps({'type': 'done', **current})}\n\n"
                    break

                if not drained:
                    import asyncio
                    await asyncio.sleep(0.5)
        finally:
            batch_manager.unsubscribe(batch_id, _on_event)

    return StreamingResponse(
        _generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )


@app.get("/batch/{batch_id}/download")
def download_batch_csv(batch_id: str, x_api_key: str = Header(...)):
    """Download the aggregated CSV for a completed batch."""
    verify_key(x_api_key)
    batch = batch_manager.get_batch(batch_id)
    if not batch:
        raise HTTPException(status_code=404, detail="Batch not found")
    if batch.get("status") != "done":
        raise HTTPException(status_code=409, detail="Batch not completed yet")

    csv_path = batch.get("aggregate_csv")
    if not csv_path or not os.path.exists(csv_path):
        raise HTTPException(status_code=404, detail="Aggregate CSV not available")

    def _iter_file():
        with open(csv_path, "rb") as f:
            while chunk := f.read(8192):
                yield chunk

    filename = os.path.basename(csv_path)
    return StreamingResponse(
        _iter_file(),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.get("/batches")
def list_batches(x_api_key: str = Header(...)):
    """List recent batch runs."""
    verify_key(x_api_key)
    return batch_manager.list_batches(limit=20)


@app.get("/usage")
def usage(x_api_key: str = Header(...)):
    client = verify_key(x_api_key)
    reset_date = (datetime.utcnow().replace(day=1) + timedelta(days=32)).replace(day=1)
    return {
        "tier":        client["tier"],
        "calls_used":  client["calls_used"],
        "calls_limit": client["calls_limit"],
        "resets":      reset_date.strftime("%Y-%m-%d"),
        "max_workers": TIER_WORKERS.get(client["tier"], 2),
    }


# ─────────────────────────────────────────────────────────────────────────────
# Client Portal (HTML)
# ─────────────────────────────────────────────────────────────────────────────

@app.get("/portal", response_class=HTMLResponse)
def portal():
    return """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>Southwest Fare Intelligence — Client Portal</title>
  <style>
    *{box-sizing:border-box;margin:0;padding:0}
    body{font-family:'Courier New',monospace;background:#080808;color:#e0e0e0;
         display:flex;justify-content:center;align-items:flex-start;
         min-height:100vh;padding:40px 20px}
    .card{background:#111;border:1px solid #222;border-radius:10px;
          padding:40px;max-width:640px;width:100%}
    h1{color:#00d4ff;font-size:1.1rem;letter-spacing:2px;margin-bottom:4px}
    .sub{color:#555;font-size:0.75rem;margin-bottom:28px;letter-spacing:1px}
    label{display:block;color:#888;font-size:0.78rem;margin-bottom:6px;letter-spacing:1px}
    input{width:100%;background:#0d0d0d;border:1px solid #333;color:#fff;
          padding:12px 14px;border-radius:6px;font-family:monospace;
          font-size:0.88rem;margin-bottom:16px;outline:none;
          transition:border-color .2s}
    input:focus{border-color:#00d4ff}
    .btn-row{display:flex;gap:10px;margin-bottom:20px}
    button{flex:1;background:#00d4ff;color:#000;border:none;padding:12px;
           border-radius:6px;font-weight:bold;cursor:pointer;
           font-size:0.88rem;letter-spacing:1px;transition:background .2s}
    button:hover{background:#00b8e0}
    button.sec{background:#1a1a1a;color:#00d4ff;border:1px solid #00d4ff}
    button.sec:hover{background:#00d4ff;color:#000}
    pre{background:#0a0a0a;border:1px solid #1e1e1e;padding:18px;
        border-radius:6px;font-size:0.8rem;overflow-x:auto;
        white-space:pre-wrap;color:#7ec8e3;min-height:60px;
        max-height:400px;overflow-y:auto}
    .err{color:#ff6b6b}
    .tag{display:inline-block;background:#1a2a1a;color:#00ff88;
         border:1px solid #00ff8833;padding:2px 8px;border-radius:3px;
         font-size:0.72rem;margin-right:6px;margin-top:4px}
    .section{margin-top:24px;border-top:1px solid #1e1e1e;padding-top:20px}
    h3{color:#00d4ff;font-size:0.88rem;margin-bottom:12px;letter-spacing:1px}
  </style>
</head>
<body>
  <div class="card">
    <h1>SOUTHWEST FARE INTELLIGENCE</h1>
    <div class="sub">B2B CLIENT PORTAL — v3.0.0</div>

    <label>API KEY</label>
    <input id="key" type="password" placeholder="sw_xxxxxxxxxxxxx..." />

    <div class="btn-row">
      <button onclick="loadUsage()">CHECK QUOTA</button>
      <button class="sec" onclick="testScrape()">TEST SCRAPE</button>
    </div>

    <pre id="result">Enter your API key above and click CHECK QUOTA.</pre>

    <div class="section">
      <h3>QUICK BATCH TEST</h3>
      <label>ORIGIN → DESTINATION (comma separated routes, e.g. BOS-MDW,DAL-HOU)</label>
      <input id="routes_input" placeholder="BOS-MDW,DAL-HOU,LAS-LAX" />
      <label>DATE RANGE</label>
      <input id="dates_input" value="next_7_days" />
      <button onclick="submitBatch()">SUBMIT BATCH JOB</button>
    </div>

    <pre id="batch_result" style="display:none;margin-top:16px"></pre>
  </div>

  <script>
    const API = '';
    async function loadUsage() {
      const key = document.getElementById('key').value.trim();
      const el  = document.getElementById('result');
      if (!key) { el.className='err'; el.textContent='Please enter an API key.'; return; }
      el.className = ''; el.textContent = 'Loading...';
      try {
        const r = await fetch(`${API}/usage`, { headers: { 'x-api-key': key } });
        const d = await r.json();
        if (!r.ok) { el.className='err'; el.textContent=JSON.stringify(d,null,2); return; }
        el.textContent = JSON.stringify(d, null, 2);
      } catch(e) { el.className='err'; el.textContent='Network error: ' + e; }
    }

    async function testScrape() {
      const key = document.getElementById('key').value.trim();
      const el  = document.getElementById('result');
      if (!key) { el.className='err'; el.textContent='Please enter an API key.'; return; }
      el.className=''; el.textContent = 'Submitting test scrape (BOS → MDW today)...';
      try {
        const r = await fetch(`${API}/scrape`, {
          method: 'POST',
          headers: { 'x-api-key': key, 'Content-Type': 'application/json' },
          body: JSON.stringify({ origin:'BOS', destination:'MDW',
                                 date: new Date().toLocaleDateString('en-US') })
        });
        const d = await r.json();
        el.textContent = JSON.stringify(d, null, 2);
      } catch(e) { el.className='err'; el.textContent='Error: ' + e; }
    }

    async function submitBatch() {
      const key    = document.getElementById('key').value.trim();
      const routes_raw = document.getElementById('routes_input').value.trim();
      const dates  = document.getElementById('dates_input').value.trim();
      const el     = document.getElementById('batch_result');
      el.style.display = 'block';
      if (!key)        { el.className='err'; el.textContent='Enter API key first.'; return; }
      if (!routes_raw) { el.className='err'; el.textContent='Enter routes.'; return; }

      const routes = routes_raw.split(',').map(s => {
        const parts = s.trim().split('-');
        return { origin: parts[0], destination: parts[1], dates: dates };
      });

      el.className=''; el.textContent = 'Submitting batch...';
      try {
        const r = await fetch(`${API}/batch-scrape`, {
          method: 'POST',
          headers: { 'x-api-key': key, 'Content-Type': 'application/json' },
          body: JSON.stringify({ routes })
        });
        const d = await r.json();
        el.textContent = JSON.stringify(d, null, 2);
      } catch(e) { el.className='err'; el.textContent='Error: ' + e; }
    }
  </script>
</body>
</html>"""


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("api:app", host="0.0.0.0",
                port=int(os.getenv("API_PORT", 8000)), reload=False)
