from __future__ import annotations

import hashlib
import hmac
import json
import os
import sqlite3
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from research_lab.antigravity_pool.scripts.github_webhook_receiver import (
    WebhookHandler,
    WebhookServer,
    initialize_database,
)
from research_lab.antigravity_pool.scripts.github_webhook_worker import process, targeted_requests_used


class WebhookTests(unittest.TestCase):
    def test_receiver_validates_signature_and_deduplicates_delivery(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database_path = Path(directory) / "events.sqlite3"
            database = initialize_database(database_path)
            server = WebhookServer(
                ("127.0.0.1", 0),
                WebhookHandler,
                b"test-secret",
                database,
                {"example/root"},
                "/github/webhook",
            )
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                url = f"http://127.0.0.1:{server.server_port}/github/webhook"
                payload = {
                    "action": "opened",
                    "repository": {"full_name": "example/root"},
                    "issue": {"number": 7},
                }
                body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
                signature = "sha256=" + hmac.new(b"test-secret", body, hashlib.sha256).hexdigest()

                def send(value: str) -> tuple[int, str]:
                    request = urllib.request.Request(
                        url,
                        data=body,
                        method="POST",
                        headers={
                            "Content-Type": "application/json",
                            "X-GitHub-Event": "issues",
                            "X-GitHub-Delivery": "delivery-1",
                            "X-Hub-Signature-256": value,
                        },
                    )
                    try:
                        with urllib.request.urlopen(request, timeout=2) as response:
                            return response.status, response.read().decode("utf-8")
                    except urllib.error.HTTPError as error:
                        try:
                            return error.code, error.read().decode("utf-8")
                        finally:
                            error.close()

                self.assertEqual(send("sha256=" + "0" * 64)[0], 401)
                self.assertEqual(send(signature)[0], 202)
                duplicate_status, duplicate_body = send(signature)
                self.assertEqual(duplicate_status, 202)
                self.assertEqual(json.loads(duplicate_body)["duplicate"], True)
                row = database.execute(
                    "SELECT event_name, repo, status, issue_number FROM deliveries WHERE delivery_id=?",
                    ("delivery-1",),
                ).fetchone()
                self.assertEqual(row, ("issues", "example/root", "queued", 7))
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=2)
                database.close()

    def test_worker_records_non_collecting_event_and_targets_collecting_event(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            ledger_dir = root / "ledger"
            ledger_dir.mkdir()
            (ledger_dir / "projects.json").write_text(
                json.dumps({"projects": [{"repo": "example/root"}]}), encoding="utf-8"
            )
            database = initialize_database(root / "events.sqlite3")
            database.executemany(
                """INSERT INTO deliveries
                (delivery_id,event_name,repo,payload_sha256,received_at,status)
                VALUES (?,?,?,?,?,?)""",
                [
                    ("issues-1", "issues", "example/root", "sha-1", "2026-12-30T00:00:00Z", "queued"),
                    ("push-1", "push", "example/root", "sha-2", "2026-12-30T00:01:00Z", "queued"),
                ],
            )
            database.commit()
            with patch("research_lab.antigravity_pool.scripts.github_webhook_worker.subprocess.run") as run, patch.dict(os.environ, {"GITHUB_TOKEN": "test-token"}):
                applied, failed = process(database, ledger_dir, 20)
            self.assertEqual((applied, failed), (2, 0))
            statuses = dict(database.execute("SELECT delivery_id, status FROM deliveries"))
            self.assertEqual(statuses, {"issues-1": "recorded", "push-1": "applied"})
            commands = [call.args[0] for call in run.call_args_list]
            collector_command = next(command for command in commands if "collect_github.py" in " ".join(command))
            taxonomy_command = next(command for command in commands if "sync_taxonomy.py" in " ".join(command))
            self.assertIn("--repo", collector_command)
            self.assertIn("example/root", collector_command)
            self.assertIn("--write", taxonomy_command)
            database.close()

    def test_worker_blocks_targeted_collection_without_github_token(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            ledger_dir = root / "ledger"
            ledger_dir.mkdir()
            (ledger_dir / "projects.json").write_text(
                json.dumps({"projects": [{"repo": "example/root"}]}), encoding="utf-8"
            )
            database = initialize_database(root / "events.sqlite3")
            database.execute(
                """INSERT INTO deliveries
                (delivery_id,event_name,repo,payload_sha256,received_at,status)
                VALUES (?,?,?,?,?,?)""",
                ("push-auth-1", "push", "example/root", "sha-1", "2026-12-30T00:00:00Z", "queued"),
            )
            database.commit()
            with patch.dict(os.environ, {"GITHUB_TOKEN": ""}), patch("research_lab.antigravity_pool.scripts.github_webhook_worker.subprocess.run") as run:
                applied, failed = process(database, ledger_dir, 20)
            self.assertEqual((applied, failed), (0, 1))
            self.assertEqual(database.execute("SELECT status FROM deliveries WHERE delivery_id=?", ("push-auth-1",)).fetchone()[0], "blocked_auth")
            run.assert_not_called()
            database.close()

    def test_worker_preserves_queue_when_hourly_targeted_budget_is_full(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            ledger_dir = root / "ledger"
            ledger_dir.mkdir()
            (ledger_dir / "projects.json").write_text(
                json.dumps({"projects": [{"repo": "example/root"}]}), encoding="utf-8"
            )
            database = initialize_database(root / "events.sqlite3")
            now = datetime.now(timezone.utc).replace(microsecond=0)
            stamp = now.isoformat().replace("+00:00", "Z")
            rows = [
                (f"push-applied-{index}", "push", "example/root", f"sha-{index}", stamp, "applied")
                for index in range(20)
            ]
            database.executemany(
                """INSERT INTO deliveries
                (delivery_id,event_name,repo,payload_sha256,received_at,status)
                VALUES (?,?,?,?,?,?)""",
                rows + [("push-queued-budget", "push", "example/root", "sha-new", stamp, "queued")],
            )
            database.commit()
            self.assertEqual(targeted_requests_used(database, now), 100)
            with patch.dict(os.environ, {"GITHUB_TOKEN": "test-token"}), patch("research_lab.antigravity_pool.scripts.github_webhook_worker.subprocess.run") as run:
                applied, failed = process(database, ledger_dir, 20, max_targeted_requests_per_hour=100)
            self.assertEqual((applied, failed), (0, 0))
            self.assertEqual(
                database.execute("SELECT status FROM deliveries WHERE delivery_id=?", ("push-queued-budget",)).fetchone()[0],
                "queued",
            )
            run.assert_not_called()
            database.close()


if __name__ == "__main__":
    unittest.main()
