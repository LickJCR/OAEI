#!/usr/bin/env python3
"""Process queued GitHub webhook deliveries and trigger targeted metadata collection."""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

try:
    from research_lab.antigravity_pool.scripts.github_auth import configured_token
except ModuleNotFoundError:
    from github_auth import configured_token


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_LEDGER_DIR = ROOT / "ledger"
DEFAULT_DB = Path("/var/lib/oaei-agy-pool/webhook/events.sqlite3")
COLLECTOR = ROOT / "scripts" / "collect_github.py"
TAXONOMY_SYNC = ROOT / "scripts" / "sync_taxonomy.py"
COLLECT_EVENTS = {"push", "release", "create", "delete", "fork"}


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def tracked_repositories(ledger_dir: Path) -> set[str]:
    data = json.loads((ledger_dir / "projects.json").read_text(encoding="utf-8"))
    return {str(item["repo"]) for item in data.get("projects", []) if item.get("repo")}


def reconcile_taxonomy(ledger_dir: Path) -> None:
    command = [sys.executable, str(TAXONOMY_SYNC), "--ledger-dir", str(ledger_dir), "--write"]
    publish_path = os.environ.get("OAEI_TAXONOMY_PUBLISH_PATH")
    if publish_path:
        command.extend(["--publish-path", publish_path])
    subprocess.run(command, check=True, text=True, capture_output=True, env=os.environ.copy(), timeout=120)


def process(database: sqlite3.Connection, ledger_dir: Path, limit: int) -> tuple[int, int]:
    tracked = tracked_repositories(ledger_dir)
    token_available = bool(configured_token())
    rows = database.execute(
        "SELECT delivery_id,event_name,repo,status,attempts FROM deliveries WHERE status='queued' ORDER BY received_at LIMIT ?",
        (limit,),
    ).fetchall()
    applied = 0
    failed = 0
    for delivery_id, event_name, repo, _status, attempts in rows:
        if repo not in tracked:
            database.execute("UPDATE deliveries SET status='ignored', attempts=attempts+1 WHERE delivery_id=?", (delivery_id,))
            continue
        if event_name not in COLLECT_EVENTS:
            database.execute("UPDATE deliveries SET status='recorded', attempts=attempts+1 WHERE delivery_id=?", (delivery_id,))
            applied += 1
            continue
        if not token_available:
            database.execute(
                "UPDATE deliveries SET status='blocked_auth', attempts=attempts+1, last_error=? WHERE delivery_id=?",
                ("GITHUB_TOKEN is not configured; targeted collector was not started", delivery_id),
            )
            failed += 1
            continue
        command = [sys.executable, str(COLLECTOR), "--ledger", str(ledger_dir / "projects.json"), "--repo", repo, "--write"]
        environment = os.environ.copy()
        try:
            subprocess.run(command, check=True, text=True, capture_output=True, env=environment, timeout=120)
            reconcile_taxonomy(ledger_dir)
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
            message = str(exc)[:500]
            next_status = "failed" if attempts + 1 >= 3 else "queued"
            database.execute(
                "UPDATE deliveries SET status=?, attempts=attempts+1, last_error=? WHERE delivery_id=?",
                (next_status, message, delivery_id),
            )
            failed += 1
            continue
        database.execute(
            "UPDATE deliveries SET status='applied', attempts=attempts+1, last_error=NULL WHERE delivery_id=?",
            (delivery_id,),
        )
        applied += 1
    database.commit()
    return applied, failed


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ledger-dir", type=Path, default=DEFAULT_LEDGER_DIR)
    parser.add_argument("--database", type=Path, default=DEFAULT_DB)
    parser.add_argument("--limit", type=int, default=20)
    args = parser.parse_args()
    try:
        database = sqlite3.connect(args.database, timeout=10)
        database.execute("PRAGMA busy_timeout=10000")
        applied, failed = process(database, args.ledger_dir, max(1, min(args.limit, 100)))
        database.close()
    except (OSError, sqlite3.Error, json.JSONDecodeError, subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
        print(f"webhook worker failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    print(f"webhook worker applied={applied} failed={failed} at={utc_now()}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
