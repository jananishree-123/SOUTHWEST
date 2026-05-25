"""
batch_manager.py — Centralized Batch State Store
Shared between API (FastAPI) and Dashboard (Flask) via thread-safe singleton.

Stores all active + recent batches in memory.
Writes batch summaries to disk for persistence across restarts.
"""

from __future__ import annotations

import json
import os
import threading
import uuid
from datetime import datetime, timedelta
from typing import Callable, Optional

_HERE = os.path.dirname(os.path.abspath(__file__))
_BATCH_LOG = os.path.join(_HERE, "data", "batch_history.jsonl")

os.makedirs(os.path.join(_HERE, "data"), exist_ok=True)


class BatchManager:
    """
    Thread-safe singleton that tracks all batch runs.
    Used by both Flask dashboard and FastAPI to share batch state.
    """

    _instance: Optional["BatchManager"] = None
    _init_lock = threading.Lock()

    def __new__(cls):
        with cls._init_lock:
            if cls._instance is None:
                cls._instance = super().__new__(cls)
                cls._instance._lock = threading.Lock()
                cls._instance._batches: dict[str, dict] = {}
                cls._instance._progress_callbacks: dict[str, list[Callable]] = {}
        return cls._instance

    # ── Batch lifecycle ───────────────────────────────────────────────────────

    def create_batch(self, batch_id: str, meta: dict) -> str:
        """Register a new batch run."""
        with self._lock:
            self._batches[batch_id] = {
                "batch_id":     batch_id,
                "status":       "running",
                "created_at":   datetime.utcnow().isoformat(),
                "finished_at":  None,
                "meta":         meta,
                "jobs":         [],
                "total_flights": 0,
                "aggregate_csv":  None,
                "aggregate_excel": None,
                "events":       [],        # rolling event log (last 200)
                "done":         0,
                "failed":       0,
                "total":        meta.get("total_jobs", 0),
            }
        return batch_id

    def update_job(self, batch_id: str, event: dict):
        """Update job state within a batch."""
        with self._lock:
            batch = self._batches.get(batch_id)
            if not batch:
                return

            # Update job record in the jobs list
            job_id = event.get("job_id")
            status = event.get("status", "")

            found = False
            for job in batch["jobs"]:
                if job["job_id"] == job_id:
                    job.update({
                        "status":   status,
                        "flights":  event.get("flights", job.get("flights", 0)),
                        "elapsed":  event.get("elapsed", 0),
                        "error":    event.get("error"),
                    })
                    found = True
                    break

            if not found:
                batch["jobs"].append({
                    "job_id":      job_id,
                    "route":       event.get("route", ""),
                    "date":        event.get("date", ""),
                    "status":      status,
                    "flights":     event.get("flights", 0),
                    "elapsed":     event.get("elapsed", 0),
                    "error":       event.get("error"),
                })

            # Aggregate counters
            if status == "done":
                batch["done"]  = sum(1 for j in batch["jobs"] if j["status"] == "done")
                batch["total_flights"] += event.get("flights", 0)
            elif status == "failed":
                batch["failed"] = sum(1 for j in batch["jobs"] if j["status"] == "failed")

            # Rolling event log
            batch["events"].append({
                **event,
                "ts": datetime.utcnow().isoformat(),
            })
            if len(batch["events"]) > 200:
                batch["events"] = batch["events"][-200:]

        # Notify SSE subscribers
        self._notify_subscribers(batch_id, event)

    def finish_batch(self, batch_id: str, result_dict: dict):
        """Mark batch as completed."""
        with self._lock:
            batch = self._batches.get(batch_id)
            if not batch:
                return
            batch["status"]          = "done"
            batch["finished_at"]     = datetime.utcnow().isoformat()
            batch["total_flights"]   = result_dict.get("total_flights", 0)
            batch["aggregate_csv"]   = result_dict.get("aggregate_csv")
            batch["aggregate_excel"] = result_dict.get("aggregate_excel")
            batch["done"]            = result_dict.get("done", 0)
            batch["failed"]          = result_dict.get("failed", 0)

        # Persist to disk
        self._append_history(self._batches[batch_id])
        self._notify_subscribers(batch_id, {"type": "batch_done", **result_dict})

    def fail_batch(self, batch_id: str, error: str):
        with self._lock:
            batch = self._batches.get(batch_id)
            if batch:
                batch["status"]      = "failed"
                batch["finished_at"] = datetime.utcnow().isoformat()
                batch["error"]       = error
        self._notify_subscribers(batch_id, {"type": "batch_failed", "error": error})

    # ── Query ─────────────────────────────────────────────────────────────────

    def get_batch(self, batch_id: str) -> Optional[dict]:
        with self._lock:
            b = self._batches.get(batch_id)
            return dict(b) if b else None

    def list_batches(self, limit: int = 50) -> list[dict]:
        with self._lock:
            batches = sorted(
                self._batches.values(),
                key=lambda b: b["created_at"],
                reverse=True,
            )
        return [
            {
                "batch_id":      b["batch_id"],
                "status":        b["status"],
                "created_at":    b["created_at"],
                "finished_at":   b["finished_at"],
                "total":         b["total"],
                "done":          b["done"],
                "failed":        b["failed"],
                "total_flights": b["total_flights"],
            }
            for b in batches[:limit]
        ]

    def pct_done(self, batch_id: str) -> float:
        b = self.get_batch(batch_id)
        if not b or not b["total"]:
            return 0.0
        return round(((b["done"] + b["failed"]) / b["total"]) * 100, 1)

    # ── SSE pub/sub ───────────────────────────────────────────────────────────

    def subscribe(self, batch_id: str, callback: Callable):
        with self._lock:
            if batch_id not in self._progress_callbacks:
                self._progress_callbacks[batch_id] = []
            self._progress_callbacks[batch_id].append(callback)

    def unsubscribe(self, batch_id: str, callback: Callable):
        with self._lock:
            cbs = self._progress_callbacks.get(batch_id, [])
            if callback in cbs:
                cbs.remove(callback)

    def _notify_subscribers(self, batch_id: str, event: dict):
        cbs = self._progress_callbacks.get(batch_id, [])
        for cb in list(cbs):
            try:
                cb(event)
            except Exception:
                pass

    # ── Cleanup ───────────────────────────────────────────────────────────────

    def cleanup_old(self, max_age_hours: int = 48):
        """Remove batches older than max_age_hours from memory."""
        cutoff = datetime.utcnow() - timedelta(hours=max_age_hours)
        with self._lock:
            stale = [
                bid for bid, b in self._batches.items()
                if datetime.fromisoformat(b["created_at"]) < cutoff
            ]
            for bid in stale:
                del self._batches[bid]
                self._progress_callbacks.pop(bid, None)

    # ── Persistence ──────────────────────────────────────────────────────────

    def _append_history(self, batch: dict):
        """Append a completed batch summary to the JSONL history file."""
        try:
            with open(_BATCH_LOG, "a", encoding="utf-8") as f:
                summary = {
                    k: v for k, v in batch.items()
                    if k not in ("events",)  # Don't persist raw events
                }
                f.write(json.dumps(summary, default=str) + "\n")
        except Exception:
            pass

    def load_history(self, limit: int = 100) -> list[dict]:
        """Load recent completed batches from the JSONL history file."""
        if not os.path.exists(_BATCH_LOG):
            return []
        results = []
        try:
            with open(_BATCH_LOG, encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if line:
                        try:
                            results.append(json.loads(line))
                        except Exception:
                            pass
        except Exception:
            pass
        # Most recent first
        results.reverse()
        return results[:limit]


# Module-level singleton
batch_manager = BatchManager()
