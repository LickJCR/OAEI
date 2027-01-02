"""Check the published 4 × 13 observations without starting any services."""

import json
import shutil
import tempfile
import unittest
from collections import Counter
from pathlib import Path

from research_lab.antigravity_pool.deploy.matrix import matrix
from research_lab.antigravity_pool.deploy.matrix.offline import report, run

SOURCE = report.HERE / "receipts"


class OfflineReportTests(unittest.TestCase):
    def test_complete_locked_run(self):
        page = report.build(SOURCE)
        self.assertEqual(
            [p["id"] for p in page["projects"]], ["AGY-01.01", "AGY-08.01", "AGY-04.01", "AGY-01.06"]
        )
        self.assertEqual([r["code"] for r in page["rows"]], [f"S{i}" for i in range(13)])
        self.assertTrue(all(len(r["cells"]) == 4 for r in page["rows"]))
        cells = [c for row in page["rows"] for c in row["cells"]]
        self.assertEqual(
            Counter(c["status"] for c in cells), {"pass": 25, "issue": 8, "partial": 8, "blocked": 11}
        )
        self.assertTrue(all(c["observed"] and c["brief"] and c["detail"] for c in cells))

    def test_no_false_pass_for_empty_pool_or_retries(self):
        rows = report.build(SOURCE)["rows"]
        self.assertFalse(any(r["cells"][1]["status"] == "pass" for r in rows))
        self.assertEqual(rows[9]["cells"][1]["status"], "blocked")
        self.assertEqual(rows[9]["cells"][2]["observed"]["limited"]["up"], 12)
        self.assertEqual(rows[9]["cells"][2]["status"], "issue")
        self.assertEqual(rows[2]["cells"][2]["observed"]["roles"], ["system", "system", "user"])
        self.assertIn("proxy_logs.db-wal", rows[3]["cells"][1]["detail"])
        self.assertIn("call_logs/*.json", rows[3]["cells"][2]["detail"])
        for k in (0, 2, 3):
            case = rows[12]["cells"][k]["observed"]
            self.assertEqual([case[level]["correct"] for level in ("1", "2", "4")], [8, 8, 8])
        self.assertEqual(rows[12]["cells"][2]["observed"]["4"]["peak"], 1)

    def test_no_partial_publication(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory) / "snapshot"
            shutil.copytree(SOURCE, folder)
            f = folder / "01.06-full.json"
            for field in ("missing", "guard", "network", "credential", "wrong_image", "plugin_error"):
                rec = json.loads((SOURCE / f.name).read_bytes())
                if field == "missing":
                    del rec["cases"]["S4"]
                elif field == "guard":
                    rec["setup"]["guard"] = True
                elif field == "network":
                    rec["network"] = "host"
                elif field == "credential":
                    rec["cases"]["S3"]["access_token"] = "example"
                elif field == "wrong_image":
                    rec["image"] = "other"
                else:
                    rec["plugin"]["registration_errors"] = 1
                f.write_text(json.dumps(rec))
                with self.subTest(field=field), self.assertRaises(ValueError):
                    report.render(folder)

    def test_plugin_control(self):
        keys = dict.fromkeys(("admin", "a", "b", "mock"), "example")
        base = run.cpa_config(False, keys, False)
        with_plugin = run.cpa_config(True, keys, False)
        self.assertTrue(with_plugin.startswith(base))
        self.assertIn("antigravity-priority:\n      enabled: true", with_plugin)
        self.assertIn('antigravity-priority: {"enabled":true}', run.cpa_config(True, keys, True))
        self.assertIn("127.0.0.1:19400", base)
        self.assertNotIn("plugins:", base)

    def test_standalone_navigation(self):
        html = report.render(SOURCE)
        self.assertNotIn("@@DATA@@", html)
        self.assertNotIn("TEST-PRIVATE-", html)
        self.assertNotIn("<script src=", html)
        self.assertIn('href="#accounts"', html)
        self.assertIn('href="/offline.html"', (report.HERE.parent / "navigation.html").read_text())
        self.assertIn("导出 CSV", html)
        self.assertIn("其他 11 个已部署入口", html)

    def test_priority_and_group_policies(self):
        config = matrix.priority_config(
            {
                "plugins": {"configs": {"antigravity-priority": {"enabled": True}}},
                "management": {"secret-key": 'demo: # "example"'},
                "access": {"api-keys": ["key-one", "key-two"]},
            }
        )
        self.assertIn("    antigravity-priority:\n      enabled: true\n", config)
        self.assertIn('api-keys: ["key-one", "key-two"]', config)
        self.assertIn("secret-key: " + json.dumps('demo: # "example"'), config)
        with self.assertRaises(ValueError):
            matrix.priority_config({"bad\nkey": {}})
        upstream = matrix.omni_upstream(20128)
        self.assertIn("header_up X-OmniRoute-No-Log true", upstream)
        self.assertIn("health_uri /api/health/ping", upstream)
        self.assertIn("method GET HEAD OPTIONS", upstream)
        self.assertNotIn("POST", upstream)
        with self.assertRaises(ValueError):
            matrix.apply_policy(1, "unused")

    def test_runtime_management_stays_local(self):
        from unittest.mock import patch

        with patch.object(matrix, "HTTPConnection") as connect, patch.object(matrix.time, "sleep"):
            request = connect.return_value
            response = request.getresponse.return_value
            response.status = 200
            response.read.return_value = b'{"ok": true}'
            matrix.apply_policy(6, "test-only")
            matrix.apply_policy(14, "test-only")
            calls = request.request.call_args_list
            self.assertEqual(
                [c.args[1].split("/")[-1] for c in calls],
                ["runtime-config", "diagnostics", "health", "toggle"],
            )
            self.assertEqual(json.loads(calls[-1].args[2]), {"enabled": False})
            policy = json.loads((report.HERE / "policy.json").read_text())
            previous = {"requestQueue": {"requestsPerMinute": 60}}
            current = json.loads(json.dumps(policy))
            current["requestQueue"]["requestsPerMinute"] = 60
            response.getheader.return_value = "auth_token=test-only; Secure"
            response.read.side_effect = [
                json.dumps(data).encode()
                for data in (
                    {"status": "ok"},
                    {},
                    {},
                    previous,
                    {"enabled": False},
                    {},
                    current,
                    {},
                    {"status": "ok"},
                )
            ]
            matrix.apply_policy(10, "test-only")
            writes = [c.args for c in request.request.call_args_list if c.args[0] == "PATCH"]
            self.assertEqual(len(writes), 1)
            self.assertEqual(writes[0][1], "/api/resilience")
            self.assertEqual(json.loads(writes[0][2]), policy)
            self.assertNotIn("requestsPerMinute", policy["requestQueue"])
            for c in connect.call_args_list:
                self.assertEqual(c.args[0], "127.0.0.1")
                self.assertIn(c.args[1], [18506, 18510, 18514])
            self.assertFalse(
                any(
                    c.args[0] == "POST" and c.args[1].startswith("/v1/")
                    for c in request.request.call_args_list
                )
            )

    def test_before_after_ledger(self):
        page = report.compare(SOURCE, report.HERE / "optimized")
        self.assertEqual(page["baseline"], report.build(SOURCE))
        self.assertEqual(
            Counter(c["status"] for row in page["rows"] for c in row["cells"]),
            {"pass": 28, "issue": 4, "partial": 9, "blocked": 11},
        )
        for a, b in zip(page["baseline"]["projects"], page["projects"]):
            self.assertEqual((a["id"], a["digest"]), (b["id"], b["digest"]))
            self.assertNotEqual(a["receipt"], b["receipt"])
        rows = page["rows"]
        self.assertEqual(rows[3]["cells"][1]["status"], "partial")
        self.assertEqual(rows[3]["cells"][2]["status"], "pass")
        for k in (1, 2):
            observed = rows[3]["cells"][k]["observed"]
            self.assertFalse(observed["console_marker"])
            self.assertGreater(observed["stored"]["files"], 0)
            self.assertFalse(observed["stored"]["hits"])
        self.assertEqual(rows[4]["cells"][2]["observed"]["denied"]["up"], 1)
        self.assertEqual(rows[9]["cells"][2]["observed"]["limited"]["up"], 3)
        self.assertEqual(rows[9]["cells"][2]["observed"]["limited"]["wait"], "2")
        self.assertEqual(rows[10]["cells"][2]["status"], "issue")
        recovery = rows[10]["cells"][2]["observed"]
        self.assertEqual(recovery["unavailable"]["up"], 2)
        self.assertEqual(recovery["after_503"]["status"], 429)
        self.assertEqual(recovery["after_503"]["after_cooldown"]["status"], 200)
        self.assertEqual(rows[12]["cells"][2]["observed"]["4"]["peak"], 4)
        self.assertEqual(page["evidence"]["priority"]["after"]["registration_errors"], 0)
        self.assertEqual(sum(s["status"] == 502 for s in page["evidence"]["cold"]["cold1"]), 2)
        self.assertTrue(all(x["echo"] for x in page["evidence"]["cold"]["coldfinal"]))

    def test_failed_first_echo_stays_visible_and_drift_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "latest"
            shutil.copytree(report.HERE / "optimized", folder)
            f = folder / "04.01-full.json"
            doc = json.loads(f.read_bytes())
            first = doc["warmup"]["S9"]
            first.update(status=502, echo=False, followup={"status": 200, "ok": True, "up": 1})
            f.write_text(json.dumps(doc))
            self.assertEqual(report.compare(SOURCE, folder)["rows"][0]["cells"][2]["status"], "issue")
            del first["followup"]
            f.write_text(json.dumps(doc))
            with self.assertRaises(ValueError):
                report.render(SOURCE, folder)
            first.update(status=200, echo=True)
            doc["setup"]["no_log_header"] = False
            f.write_text(json.dumps(doc))
            with self.assertRaises(ValueError):
                report.render(SOURCE, folder)
