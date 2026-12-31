#!/usr/bin/env python3
"""Receive signed GitHub webhook deliveries into a durable, deduplicated local queue."""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import sqlite3
import sys
import threading
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_LEDGER_DIR = ROOT / "ledger"
DEFAULT_DB = Path("/var/lib/oaei-agy-pool/webhook/events.sqlite3")
EVENTS = {"push", "release", "issues", "discussion", "fork", "create", "delete", "ping"}
MAX_BODY_BYTES = 2 * 1024 * 1024


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def read_secret(path: Path) -> bytes:
    value = os.environ.get("OAEI_GITHUB_WEBHOOK_SECRET")
    if value is None and path.is_file():
        value = path.read_text(encoding="utf-8").strip()
    if not value:
        raise RuntimeError("webhook secret is not configured")
    return value.encode("utf-8")


def tracked_repositories(ledger_dir: Path) -> set[str]:
    """Use the same allowlist for admission and for the worker's second check."""
    repos: set[str] = set()
    for key in ("projects", "components"):
        path = ledger_dir / f"{key}.json"
        if key == "components" and not path.exists():
            continue  # Older installations can have a project-only ledger.
        data = json.loads(path.read_text(encoding="utf-8"))
        repos.update(str(item["repo"]) for item in data[key] if item.get("repo"))
    return repos


def initialize_database(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path, timeout=10, check_same_thread=False)
    connection.execute("PRAGMA busy_timeout=10000")
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute(
        """CREATE TABLE IF NOT EXISTS deliveries (
            delivery_id TEXT PRIMARY KEY,
            event_name TEXT NOT NULL,
            action TEXT,
            repo TEXT,
            ref TEXT,
            after_sha TEXT,
            release_tag TEXT,
            issue_number INTEGER,
            payload_sha256 TEXT NOT NULL,
            received_at TEXT NOT NULL,
            status TEXT NOT NULL,
            attempts INTEGER NOT NULL DEFAULT 0,
            last_error TEXT
        )"""
    )
    connection.commit()
    return connection


def compact_payload(event_name: str, body: dict[str, Any]) -> dict[str, Any]:
    repository = body.get("repository") if isinstance(body.get("repository"), dict) else {}
    release = body.get("release") if isinstance(body.get("release"), dict) else {}
    issue = body.get("issue") if isinstance(body.get("issue"), dict) else {}
    discussion = body.get("discussion") if isinstance(body.get("discussion"), dict) else {}
    number = issue.get("number") or discussion.get("number")
    return {
        "repo": repository.get("full_name"),
        "ref": body.get("ref"),
        "after_sha": body.get("after"),
        "release_tag": release.get("tag_name"),
        "issue_number": number if isinstance(number, int) else None,
    }


class WebhookHandler(BaseHTTPRequestHandler):
    server_version = "OAEI-GitHub-Webhook/1.0"

    def log_message(self, format: str, *args: object) -> None:
        print(f"webhook {format % args}", flush=True)

    def send_json(self, status: int, payload: dict[str, Any]) -> None:
        encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def do_POST(self) -> None:
        state: "WebhookServer" = self.server  # type: ignore[assignment]
        if self.path != state.path:
            self.send_json(404, {"error": "not_found"})
            return
        try:
            length = int(self.headers.get("Content-Length", "-1"))
        except ValueError:
            length = -1
        if length < 0 or length > MAX_BODY_BYTES:
            self.send_json(413, {"error": "payload_too_large"})
            return
        body_bytes = self.rfile.read(length)
        signature = self.headers.get("X-Hub-Signature-256", "")
        expected = "sha256=" + hmac.new(state.secret, body_bytes, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(signature, expected):
            self.send_json(401, {"error": "invalid_signature"})
            return
        event_name = self.headers.get("X-GitHub-Event", "").strip().lower()
        delivery_id = self.headers.get("X-GitHub-Delivery", "").strip()
        if event_name not in EVENTS or not delivery_id:
            self.send_json(400, {"error": "missing_event_or_delivery"})
            return
        try:
            body = json.loads(body_bytes.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self.send_json(400, {"error": "invalid_json"})
            return
        if not isinstance(body, dict):
            self.send_json(400, {"error": "object_payload_required"})
            return
        compact = compact_payload(event_name, body)
        repo = compact.get("repo")
        if repo and repo not in state.tracked_repositories:
            self.send_json(202, {"accepted": True, "ignored": "untracked_repository", "delivery_id": delivery_id})
            return
        payload_sha256 = hashlib.sha256(body_bytes).hexdigest()
        action = body.get("action") if isinstance(body.get("action"), str) else None
        try:
            with state.database_lock:
                state.database.execute(
                    """INSERT INTO deliveries
                    (delivery_id,event_name,action,repo,ref,after_sha,release_tag,issue_number,payload_sha256,received_at,status)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                    (delivery_id, event_name, action, compact.get("repo"), compact.get("ref"), compact.get("after_sha"),
                     compact.get("release_tag"), compact.get("issue_number"), payload_sha256, utc_now(), "queued"),
                )
                state.database.commit()
        except sqlite3.IntegrityError:
            state.database.rollback()
            self.send_json(202, {"accepted": True, "duplicate": True, "delivery_id": delivery_id})
            return
        self.send_json(202, {"accepted": True, "queued": True, "delivery_id": delivery_id})


class WebhookServer(ThreadingHTTPServer):
    allow_reuse_address = True

    def __init__(self, address: tuple[str, int], handler: type[WebhookHandler], secret: bytes,
                 database: sqlite3.Connection, tracked: set[str], path: str):
        super().__init__(address, handler)
        self.secret = secret
        self.database = database
        self.database_lock = threading.Lock()
        self.tracked_repositories = tracked
        self.path = path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ledger-dir", type=Path, default=DEFAULT_LEDGER_DIR)
    parser.add_argument("--database", type=Path, default=DEFAULT_DB)
    parser.add_argument("--secret-file", type=Path, default=Path("/etc/oaei-agy-pool/webhook.secret"))
    parser.add_argument("--bind", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=9010)
    parser.add_argument("--path", default="/github/webhook")
    args = parser.parse_args()
    try:
        secret = read_secret(args.secret_file)
        database = initialize_database(args.database)
        tracked = tracked_repositories(args.ledger_dir)
    except (OSError, RuntimeError, json.JSONDecodeError, sqlite3.Error) as exc:
        print(f"webhook startup failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    print(f"webhook receiver listening on http://{args.bind}:{args.port}{args.path} tracked={len(tracked)}", flush=True)
    try:
        WebhookServer((args.bind, args.port), WebhookHandler, secret, database, tracked, args.path).serve_forever()
    except KeyboardInterrupt:
        return 0
    finally:
        database.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
