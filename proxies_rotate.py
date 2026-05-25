#!/usr/bin/env python3
"""
Phase 4 — Script 6: proxies_rotate.py
Checks each proxy in proxies.txt and marks dead ones.
Run as daily cron: 0 6 * * * python3 /opt/southwest-scraper/proxies_rotate.py
"""
import json
import os
import time
from datetime import datetime

import requests

PROXIES_FILE = os.path.join(os.path.dirname(__file__), "proxies.txt")
STATUS_FILE  = os.path.join(os.path.dirname(__file__), "proxies_status.json")
TEST_URL     = "https://httpbin.org/ip"
TIMEOUT_SEC  = 5


def load_proxies() -> list[str]:
    if not os.path.exists(PROXIES_FILE):
        return []
    with open(PROXIES_FILE) as f:
        return [l.strip() for l in f if l.strip()]


def check_proxy(proxy_str: str) -> bool:
    """Returns True if proxy is alive."""
    try:
        proxies = {"http": f"http://{proxy_str}", "https": f"http://{proxy_str}"}
        r = requests.get(TEST_URL, proxies=proxies, timeout=TIMEOUT_SEC)
        return r.status_code == 200
    except Exception:
        return False


def main():
    proxies = load_proxies()
    print(f"[{datetime.now():%Y-%m-%d %H:%M}] Checking {len(proxies)} proxies...")

    # Load existing status
    status: dict = {}
    if os.path.exists(STATUS_FILE):
        with open(STATUS_FILE) as f:
            status = json.load(f)

    alive, dead = 0, 0
    for proxy in proxies:
        is_alive = check_proxy(proxy)
        status[proxy] = {
            "alive": is_alive,
            "last_checked": datetime.utcnow().isoformat(),
        }
        if is_alive:
            alive += 1
            print(f"  ✅  {proxy}")
        else:
            dead += 1
            print(f"  ❌  {proxy} (dead)")

    with open(STATUS_FILE, "w") as f:
        json.dump(status, f, indent=2)

    print(f"\nDone. Alive: {alive} | Dead: {dead}")
    print(f"Status saved → {STATUS_FILE}")


if __name__ == "__main__":
    main()
