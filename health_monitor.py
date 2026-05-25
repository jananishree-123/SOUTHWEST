#!/usr/bin/env python3
"""
Phase 6 — health_monitor.py
Runs every 5 minutes via cron. Checks service health and alerts via Telegram.
Cron: */5 * * * * python3 /opt/southwest-scraper/health_monitor.py
"""
import json
import os
import sqlite3
import time
from datetime import datetime, timedelta
from pathlib import Path

import psutil
import requests

CONFIG_FILE  = os.path.join(os.path.dirname(__file__), "alert_config.json")
_LOG_DIR     = os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs")
os.makedirs(_LOG_DIR, exist_ok=True)
HEALTH_FILE  = os.path.join(_LOG_DIR, "health.json")
STATE_FILE   = os.path.join(_LOG_DIR, "monitor_state.json")
API_URL      = "http://127.0.0.1:8000/health"
DB_PATH      = os.path.join(os.path.dirname(__file__), "clients.db")


def load_config() -> dict:
    with open(CONFIG_FILE) as f:
        return json.load(f)


def load_state() -> dict:
    if os.path.exists(STATE_FILE):
        with open(STATE_FILE) as f:
            return json.load(f)
    return {"consecutive_failures": 0, "last_alert": None}


def save_state(state: dict):
    with open(STATE_FILE, "w") as f:
        json.dump(state, f, indent=2)


def send_telegram(token: str, chat_id: str, message: str):
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    try:
        requests.post(url, json={"chat_id": chat_id, "text": message, "parse_mode": "Markdown"}, timeout=10)
    except Exception as e:
        print(f"Telegram send failed: {e}")


def check_api() -> tuple[bool, str]:
    try:
        r = requests.get(API_URL, timeout=10)
        if r.status_code == 200:
            return True, "API healthy"
        return False, f"API returned HTTP {r.status_code}"
    except Exception as e:
        return False, f"API unreachable: {e}"


def check_last_scrape(max_age_hours: int) -> tuple[bool, str]:
    try:
        conn = sqlite3.connect(DB_PATH)
        # Look at newest CSV file as proxy for last scrape time
        data_dir = os.path.join(os.path.dirname(__file__), "data")
        if not os.path.exists(data_dir):
            return False, "Data directory missing"
        files = sorted(Path(data_dir).glob("*.csv"), key=lambda p: p.stat().st_mtime)
        if not files:
            return False, "No CSV files found — no scrape has run"
        mtime = datetime.fromtimestamp(files[-1].stat().st_mtime)
        age   = datetime.now() - mtime
        if age > timedelta(hours=max_age_hours):
            return False, f"Last scrape was {age.total_seconds()/3600:.1f}h ago (limit: {max_age_hours}h)"
        return True, f"Last scrape: {mtime:%Y-%m-%d %H:%M}"
    except Exception as e:
        return False, f"Scrape check error: {e}"


def check_disk() -> tuple[bool, str]:
    usage = psutil.disk_usage("/")
    free_pct = (usage.free / usage.total) * 100
    if free_pct < 20:
        return False, f"Disk only {free_pct:.1f}% free (threshold: 20%)"
    return True, f"Disk: {free_pct:.1f}% free"


def check_ram() -> tuple[bool, str]:
    mem = psutil.virtual_memory()
    used_pct = mem.percent
    if used_pct > 85:
        return False, f"RAM usage {used_pct:.1f}% (threshold: 85%)"
    return True, f"RAM: {used_pct:.1f}% used"


def check_s3_latest(max_age_hours: int) -> tuple[bool, str]:
    try:
        import boto3
        s3  = boto3.client("s3")
        cfg = json.load(open("contracts/aggregate-intel.json"))
        bucket = cfg["s3_bucket"]
        obj  = s3.get_object(Bucket=bucket, Key="feeds/latest.json")
        last_mod = obj["LastModified"].replace(tzinfo=None)
        age = datetime.utcnow() - last_mod
        if age > timedelta(hours=max_age_hours + 1):
            return False, f"S3 latest.json is {age.total_seconds()/3600:.1f}h old"
        return True, f"S3 latest.json updated {age.total_seconds()/60:.0f}m ago"
    except Exception as e:
        return False, f"S3 check error: {e}"


def main():
    config = load_config()
    state  = load_state()

    checks = [
        ("API Health",    check_api()),
        ("Last Scrape",   check_last_scrape(config.get("scrape_max_age_hours", 3))),
        ("Disk Space",    check_disk()),
        ("RAM Usage",     check_ram()),
        ("S3 Feed",       check_s3_latest(config.get("scrape_max_age_hours", 3))),
    ]

    all_ok  = all(ok for _, (ok, _) in checks)
    results = {name: {"ok": ok, "msg": msg} for name, (ok, msg) in checks}

    # Write health file
    report = {"timestamp": datetime.utcnow().isoformat(), "all_ok": all_ok, "checks": results}
    os.makedirs(os.path.dirname(HEALTH_FILE), exist_ok=True)
    with open(HEALTH_FILE, "w") as f:
        json.dump(report, f, indent=2)

    # Print to stdout (useful for manual runs)
    print(f"\n[{datetime.utcnow():%Y-%m-%d %H:%M}] Health Check")
    for name, (ok, msg) in checks:
        icon = "✅" if ok else "❌"
        print(f"  {icon}  {name}: {msg}")

    # Handle alerting
    if not all_ok:
        state["consecutive_failures"] = state.get("consecutive_failures", 0) + 1
        threshold = config.get("alert_on_failure_count", 2)

        if state["consecutive_failures"] >= threshold:
            failed = [f"❌ *{n}*: {m}" for n, (ok, m) in checks if not ok]
            message = (
                f"🚨 *Southwest Scraper Alert*\n"
                f"Host: `{os.uname().nodename}`\n"
                f"Time: {datetime.utcnow():%Y-%m-%d %H:%M UTC}\n\n"
                + "\n".join(failed)
            )
            send_telegram(config["telegram_bot_token"], config["telegram_chat_id"], message)
            print(f"\n⚠️  Alert sent ({state['consecutive_failures']} consecutive failures)")
    else:
        if state.get("consecutive_failures", 0) > 0:
            # Recovery alert
            send_telegram(
                config["telegram_bot_token"], config["telegram_chat_id"],
                f"✅ *Southwest Scraper Recovered*\nAll checks passing at {datetime.utcnow():%H:%M UTC}"
            )
        state["consecutive_failures"] = 0

    save_state(state)


if __name__ == "__main__":
    main()
