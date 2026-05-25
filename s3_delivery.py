#!/usr/bin/env python3
"""
Phase 5 — s3_delivery.py
Scheduled S3 data feed delivery for enterprise clients.
"""
import gzip
import io
import json
import os
import time
from datetime import datetime, timedelta

import boto3
import requests

class S3FeedDelivery:
    def __init__(self, config_file: str):
        with open(config_file) as f:
            self.config = json.load(f)
        self.client_id = self.config["client_id"]
        self.bucket    = self.config["s3_bucket"]
        self.routes    = self.config["routes"]
        self.s3        = boto3.client("s3")

    # ------------------------------------------------------------------
    def scrape_all_routes(self) -> list[dict]:
        """Scrape all routes defined in the contract config."""
        all_flights = []
        errors = []

        for route in self.routes:
            origin = route["origin"]
            dest   = route["destination"]
            dates  = self._resolve_dates(route.get("dates", "next_7_days"))

            for date in dates:
                try:
                    flights = self._scrape_route(origin, dest, date)
                    all_flights.extend(flights)
                    print(f"  ✅  {origin}→{dest} {date}: {len(flights)} flights")
                except Exception as e:
                    msg = f"{origin}→{dest} {date}: {e}"
                    errors.append(msg)
                    print(f"  ❌  {msg}")

        return all_flights, errors

    def _resolve_dates(self, date_spec: str) -> list[str]:
        today = datetime.utcnow().date()
        if date_spec == "next_7_days":
            return [(today + timedelta(days=i)).strftime("%m/%d/%Y") for i in range(7)]
        return [date_spec]

    def _scrape_route(self, origin: str, dest: str, date: str) -> list[dict]:
        """Import and call the scraper. Runs in subprocess to isolate browser state."""
        import subprocess, sys, json as _json
        result = subprocess.run(
            [sys.executable, "raw_southwest.py", origin, dest, date, "--json-output"],
            capture_output=True, text=True, timeout=180,
            cwd=os.path.dirname(os.path.abspath(__file__))
        )
        if result.returncode != 0:
            raise RuntimeError(result.stderr[-500:])
        # Parse JSON output if available, fallback to latest CSV
        try:
            return _json.loads(result.stdout)
        except Exception:
            return self._load_latest_csv(origin, dest)

    def _load_latest_csv(self, origin: str, dest: str) -> list[dict]:
        import csv, glob
        pattern = os.path.join("data", f"southwest_fast_{origin}_{dest}_*.csv")
        files = sorted(glob.glob(pattern))
        if not files:
            return []
        with open(files[-1], newline="", encoding="utf-8") as f:
            return list(csv.DictReader(f))

    # ------------------------------------------------------------------
    def upload_feed(self, data: list[dict], errors: list[str] = None):
        if not data:
            raise ValueError("No data to upload — aborting to avoid empty feed.")

        now       = datetime.utcnow()
        ts_key    = now.strftime("%Y%m%d_%H%M")
        date_key  = now.strftime("%Y-%m-%d")

        payload   = json.dumps(data, ensure_ascii=False, default=str).encode()
        compressed = gzip.compress(payload)

        metadata = {
            "client-id":    self.client_id,
            "record-count": str(len(data)),
            "generated-at": now.isoformat(),
        }

        def _put(key: str):
            self.s3.put_object(
                Bucket=self.bucket,
                Key=key,
                Body=compressed,
                ContentType="application/json",
                ContentEncoding="gzip",
                Metadata=metadata,
            )
            print(f"  Uploaded → s3://{self.bucket}/{key}")

        _put(f"feeds/{ts_key}.json")
        _put("feeds/latest.json")

        # Append to daily archive (merge)
        archive_key = f"daily-archive/{date_key}.json"
        try:
            existing_obj = self.s3.get_object(Bucket=self.bucket, Key=archive_key)
            existing     = json.loads(gzip.decompress(existing_obj["Body"].read()))
        except Exception as _s3err:
            # BUG-10 FIX: boto3 uses botocore.exceptions.ClientError,
            # not self.s3.exceptions.NoSuchKey (which doesn't exist).
            from botocore.exceptions import ClientError
            if isinstance(_s3err, ClientError) and \
               _s3err.response.get("Error", {}).get("Code") in \
               ("NoSuchKey", "404", "NoSuchBucket"):
                existing = []   # First upload — no archive yet
            else:
                raise           # Real error — re-raise

        merged     = existing + data
        m_payload  = gzip.compress(json.dumps(merged, default=str).encode())
        self.s3.put_object(
            Bucket=self.bucket, Key=archive_key,
            Body=m_payload, ContentType="application/json",
            ContentEncoding="gzip", Metadata=metadata,
        )

        # Health report
        self._write_health("ok", len(data), errors or [])
        return f"feeds/{ts_key}.json"

    def _write_health(self, status: str, records: int, errors: list[str]):
        report = {
            "status":    status,
            "records":   records,
            "timestamp": datetime.utcnow().isoformat(),
            "errors":    errors,
        }
        self.s3.put_object(
            Bucket=self.bucket, Key="health/last_run.json",
            Body=json.dumps(report).encode(),
            ContentType="application/json",
        )

    def _send_webhook(self, s3_key: str, records: int):
        webhook = self.config.get("notification_webhook")
        if not webhook:
            return
        try:
            requests.post(webhook, json={
                "client_id":        self.client_id,
                "timestamp":        datetime.utcnow().isoformat(),
                "records_delivered": records,
                "s3_key":           s3_key,
                "status":           "delivered",
            }, timeout=10)
            print("  Webhook sent ✅")
        except Exception as e:
            print(f"  Webhook failed: {e}")

    # ------------------------------------------------------------------
    def run_scheduled_job(self):
        print(f"\n[{datetime.utcnow():%Y-%m-%d %H:%M}] Starting delivery for {self.client_id}")
        start = time.time()
        try:
            data, errors = self.scrape_all_routes()
            s3_key = self.upload_feed(data, errors)
            self._send_webhook(s3_key, len(data))
            duration = time.time() - start
            print(f"✅  Delivery complete — {len(data)} records in {duration:.1f}s")
        except Exception as e:
            print(f"❌  Delivery FAILED: {e}")
            self._write_health("failed", 0, [str(e)])


if __name__ == "__main__":
    import sys
    cfg = sys.argv[1] if len(sys.argv) > 1 else "contracts/aggregate-intel.json"
    S3FeedDelivery(cfg).run_scheduled_job()
