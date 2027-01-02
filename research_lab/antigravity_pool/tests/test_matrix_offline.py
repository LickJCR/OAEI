"""Check the published 4 × 13 observations without starting any services."""

import json
import shutil
import tempfile
import unittest
from collections import Counter
from pathlib import Path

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
