#!/usr/bin/env python3
"""
Phase 5 — scheduler.py
Reads all contract JSON files from contracts/ and runs S3FeedDelivery
for each on its configured schedule. Run as a background process.
"""
import glob
import json
import logging
import os
import time
from datetime import datetime

import schedule

from s3_delivery import S3FeedDelivery

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler(os.path.join(
            os.path.dirname(os.path.abspath(__file__)), "logs", "scheduler.log"
        )),
    ],
)
log = logging.getLogger(__name__)

CONTRACTS_DIR = os.path.join(os.path.dirname(__file__), "contracts")


def load_contracts() -> list[dict]:
    configs = []
    for path in glob.glob(os.path.join(CONTRACTS_DIR, "*.json")):
        try:
            with open(path) as f:
                cfg = json.load(f)
            cfg["_path"] = path
            configs.append(cfg)
            log.info(f"Loaded contract: {cfg['client_id']} ({path})")
        except Exception as e:
            log.error(f"Failed to load {path}: {e}")
    return configs


def make_job(contract_path: str):
    def job():
        start = datetime.utcnow()
        try:
            delivery = S3FeedDelivery(contract_path)
            delivery.run_scheduled_job()
            duration = (datetime.utcnow() - start).total_seconds()
            log.info(f"✅ Job complete for {contract_path} in {duration:.1f}s")
        except Exception as e:
            log.error(f"❌ Job FAILED for {contract_path}: {e}")
    return job


def main():
    contracts = load_contracts()
    if not contracts:
        log.warning(f"No contracts found in {CONTRACTS_DIR}. Waiting...")

    for contract in contracts:
        freq_hours = contract.get("delivery_frequency_hours", 2)
        job_fn = make_job(contract["_path"])
        schedule.every(freq_hours).hours.do(job_fn)
        log.info(f"Scheduled {contract['client_id']} every {freq_hours} hours")
        # Run immediately on startup
        job_fn()

    log.info("Scheduler running. Press Ctrl+C to stop.")
    while True:
        schedule.run_pending()
        time.sleep(30)


if __name__ == "__main__":
    main()
