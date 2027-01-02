"""Exercise real timing records, cross-checks and the public report boundary."""

import json
import re
import unittest
from copy import deepcopy

from research_lab.antigravity_pool.deploy.matrix.timing import report


class SignInTimingsTest(unittest.TestCase):
    def setUp(self):
        self.ledger = json.loads(report.LEDGER.read_bytes())
        self.samples = json.loads((report.HERE / "samples.json").read_bytes())

    def test_all_observations(self):
        rows = report.validated(self.ledger, self.samples)
        self.assertEqual(len(rows), 16)
        self.assertEqual(len(self.samples), 134)
        self.assertNotIn("AGY-01.07", [row["code"] for row in rows])
        for phase, size in zip(report.PHASES, (14, 15, 2, 15, 15, 1)):
            pairs = [row["visits"][phase] for row in rows if phase in row["visits"]]
            self.assertEqual(len(pairs), {"spot": 2, "rotation": 1}.get(phase, 16))
            self.assertEqual(
                sum(all(p["outcome"] == "dashboard" for p in pair) for pair in pairs),
                size,
            )
        by_code = {row["code"]: row["visits"] for row in rows}
        self.assertEqual(
            [p["outcome"] for p in by_code["AGY-02.01"]["baseline"]],
            ["disconnected"] * 2,
        )
        self.assertEqual([p["ms"] for p in by_code["AGY-02.01"]["font"]], [4372, 4594])
        self.assertEqual([p["ms"] for p in by_code["AGY-04.02"]["font"]], [4424, 13358])
        self.assertEqual(
            [p["ms"] for p in by_code["AGY-07.01"]["rotation"]], [5934, 4272]
        )
        self.assertTrue(
            all(
                p["outcome"] == "consent"
                for pair in by_code["AGY-06.01"].values()
                for p in pair
            )
        )

    def test_reject_partial_duplicate_or_injected_records(self):
        for patch in (
            {"elapsed_ms": True},
            {"elapsed_ms": -5},
            {"code": "AGY-01.07"},
            {"visit": 2},
            {"ticket": "blocked"},
            {"outcome": "consent"},
        ):
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                report.validated(
                    self.ledger, [dict(self.samples[0], **patch), *self.samples[1:]]
                )
        with self.assertRaises(ValueError):
            report.validated(self.ledger, self.samples[:-1])
        with self.assertRaises(ValueError):
            report.validated(self.ledger, [self.samples[1], *self.samples[1:]])
        edited = deepcopy(self.samples)
        next(p for p in edited if p["outcome"] == "consent")["outcome"] = "dashboard"
        with self.assertRaises(ValueError):
            report.validated(self.ledger, edited)

    def test_page_and_navigation(self):
        group = self.ledger["groups"][0]
        group["extra"] = "unselected-field"
        group["access"]["full_name"] += "</script><script>unused</script>"
        page = report.render(self.ledger, self.samples)
        for bad in (
            "@@DATA@@",
            "unselected-field",
            "credential_slot",
            "localhost",
            "</script><script>unused",
        ):
            self.assertNotIn(bad, page)
        raw = re.search(r'id="samples">(.*?)</script>', page)[1]
        self.assertEqual(len(json.loads(raw)), 16)
        self.assertIn(
            'href="/signin-timings.html"',
            (report.HERE.parent / "navigation.html").read_text(),
        )
