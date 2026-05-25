"""
create_client.py — B2B Client Management CLI v3.0.0

Usage:
  python create_client.py create  --name "Acme Corp" --tier business
  python create_client.py list
  python create_client.py reset   --key sw_xxxxxxx
  python create_client.py disable --key sw_xxxxxxx
  python create_client.py enable  --key sw_xxxxxxx
  python create_client.py delete  --key sw_xxxxxxx
  python create_client.py stats   --key sw_xxxxxxx
  python create_client.py upgrade --key sw_xxxxxxx --tier enterprise
"""

import argparse
import io
import os
import secrets
import sqlite3
import string
import sys
from datetime import datetime

# UTF-8 safety (Windows terminals)
if sys.stdout.encoding and sys.stdout.encoding.lower() != "utf-8":
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
if sys.stderr.encoding and sys.stderr.encoding.lower() != "utf-8":
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")

DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "clients.db")

TIER_LIMITS  = {"starter": 500, "business": 5000, "enterprise": 999999}
TIER_WORKERS = {"starter": 2,   "business": 4,    "enterprise": 8}


def get_db():
    conn = sqlite3.connect(DB_PATH)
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


def generate_key():
    alphabet = string.ascii_lowercase + string.digits
    token = ''.join(secrets.choice(alphabet) for _ in range(32))
    return f"sw_{token}"


def cmd_create(args):
    init_db()
    tier = args.tier.lower()
    if tier not in TIER_LIMITS:
        print(f"  ERROR: Unknown tier '{tier}'. Choose: starter, business, enterprise")
        return
    limit = TIER_LIMITS[tier]
    key   = generate_key()
    now   = datetime.utcnow().isoformat()
    with get_db() as conn:
        conn.execute(
            "INSERT INTO clients (api_key, name, tier, calls_limit, status, created_at) VALUES (?,?,?,?,?,?)",
            (key, args.name, tier, limit, "active", now),
        )
        conn.commit()
    print(f"""
  Client Created
  {'-'*45}
  Name      : {args.name}
  Tier      : {tier.upper()}
  API Key   : {key}
  Quota     : {limit:,} calls/month
  Workers   : {TIER_WORKERS[tier]} parallel
  Status    : active
  Created   : {now[:10]}
  {'-'*45}
""")


def cmd_list(args):
    init_db()
    rows = get_db().execute("SELECT * FROM clients ORDER BY created_at DESC").fetchall()
    if not rows:
        print("  No clients found.")
        return
    print(f"\n  {'NAME':<22} {'TIER':<12} {'USED':>7} {'LIMIT':>8} {'STATUS':<10} KEY")
    print("  " + "-" * 85)
    for r in rows:
        icon = "✓" if r['status'] == 'active' else "✗"
        print(f"  {r['name']:<22} {r['tier'].upper():<12} {r['calls_used']:>6} "
              f"{r['calls_limit']:>8}  {icon} {r['status']:<8} {r['api_key'][:18]}...")
    print(f"\n  Total: {len(rows)} client(s)\n")


def _get_row(key):
    row = get_db().execute("SELECT * FROM clients WHERE api_key=?", (key,)).fetchone()
    if not row:
        print(f"  ERROR: Key not found.")
    return row


def cmd_reset(args):
    init_db()
    row = _get_row(args.key)
    if not row: return
    with get_db() as conn:
        conn.execute("UPDATE clients SET calls_used=0 WHERE api_key=?", (args.key,))
        conn.commit()
    print(f"  Quota reset for {row['name']}")


def cmd_disable(args):
    init_db()
    row = _get_row(args.key)
    if not row: return
    with get_db() as conn:
        conn.execute("UPDATE clients SET status='disabled' WHERE api_key=?", (args.key,))
        conn.commit()
    print(f"  Disabled: {row['name']}")


def cmd_enable(args):
    init_db()
    row = _get_row(args.key)
    if not row: return
    with get_db() as conn:
        conn.execute("UPDATE clients SET status='active' WHERE api_key=?", (args.key,))
        conn.commit()
    print(f"  Enabled: {row['name']}")


def cmd_delete(args):
    init_db()
    confirm = input(f"  Delete {args.key[:16]}...? [yes/no]: ").strip()
    if confirm.lower() != "yes":
        print("  Cancelled.")
        return
    with get_db() as conn:
        conn.execute("DELETE FROM clients WHERE api_key=?", (args.key,))
        conn.commit()
    print("  Deleted.")


def cmd_stats(args):
    init_db()
    row = _get_row(args.key)
    if not row: return
    batches = get_db().execute(
        "SELECT status, COUNT(*) as cnt FROM batch_log WHERE api_key=? GROUP BY status",
        (args.key,),
    ).fetchall()
    pct = row['calls_used'] / max(row['calls_limit'], 1) * 100
    print(f"""
  Stats: {row['name']}
  {'-'*35}
  Tier      : {row['tier'].upper()}
  Status    : {row['status']}
  Quota     : {row['calls_used']:,} / {row['calls_limit']:,} ({pct:.1f}%)
  Workers   : {TIER_WORKERS.get(row['tier'], 2)} parallel
  Created   : {row['created_at'][:10]}
""")
    if batches:
        print("  Batches:")
        for b in batches:
            print(f"    {b['status']:>8}: {b['cnt']}")
    print()


def cmd_upgrade(args):
    init_db()
    tier = args.tier.lower()
    if tier not in TIER_LIMITS:
        print("  ERROR: Invalid tier.")
        return
    row = _get_row(args.key)
    if not row: return
    with get_db() as conn:
        conn.execute("UPDATE clients SET tier=?, calls_limit=? WHERE api_key=?",
                     (tier, TIER_LIMITS[tier], args.key))
        conn.commit()
    print(f"  Upgraded {row['name']} → {tier.upper()} ({TIER_LIMITS[tier]:,} calls, {TIER_WORKERS[tier]} workers)")


def main():
    p   = argparse.ArgumentParser(description="Southwest Intelligence — Client Manager v3")
    sub = p.add_subparsers(dest="cmd", required=True)

    c = sub.add_parser("create")
    c.add_argument("--name", required=True)
    c.add_argument("--tier", default="starter", choices=list(TIER_LIMITS))

    sub.add_parser("list")

    for cmd_name in ("reset", "disable", "enable", "delete", "stats"):
        s = sub.add_parser(cmd_name)
        s.add_argument("--key", required=True)

    up = sub.add_parser("upgrade")
    up.add_argument("--key", required=True)
    up.add_argument("--tier", required=True, choices=list(TIER_LIMITS))

    args = p.parse_args()
    {
        "create":  cmd_create,
        "list":    cmd_list,
        "reset":   cmd_reset,
        "disable": cmd_disable,
        "enable":  cmd_enable,
        "delete":  cmd_delete,
        "stats":   cmd_stats,
        "upgrade": cmd_upgrade,
    }[args.cmd](args)


if __name__ == "__main__":
    main()
