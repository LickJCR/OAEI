from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from research_lab.antigravity_pool.deploy.matrix import matrix
from research_lab.antigravity_pool.deploy.matrix.install_tunnel_macos import (
    forwarding,
    ports_for,
)
from research_lab.antigravity_pool.deploy.matrix.render import render
from research_lab.antigravity_pool.scripts.validate_ledgers import validate

LEDGER = Path(__file__).resolve().parents[1] / "ledger"
ORDER = [
    "manager-native",
    "manager-legacy",
    "manager-cpamp-server",
    "manager-dashboard",
    "manager-home-hmc",
    "manager-antigravity-priority",
    "manager-cockpit-tools",
    "native-core-cpa-lts",
    "native-core-cliproxy-rs-watch",
    "native-core-omniroute",
    "native-core-9router",
    "native-core-sub2api",
    "native-core-magpie",
    "native-core-antigravity-manager",
    "native-core-aiclient2api",
    "native-core-claude-relay-service",
]


class MatrixTests(unittest.TestCase):
    def setUp(self):
        self.ledger = matrix.read(LEDGER / "test-groups.json")
        self.groups = self.ledger["groups"]
        self.report = {
            "observed_at": "2026-12-31T07:00:00+00:00",
            "check_scope": "server_loopback",
            "server_name": "matrix-example",
            "isolation_passed": True,
            "groups": [
                {
                    **g["access"],
                    "sequence": g["sequence"],
                    "group_id": g["group_id"],
                    "state": "reserved" if g["sequence"] == 7 else "verified",
                    "services": [] if g["sequence"] == 7 else ["entry", "app"],
                    "http": [] if g["sequence"] == 7 else [200],
                }
                for g in self.groups
            ],
        }

    def test_permanent_l2_assignments(self):
        for n, l2 in enumerate(ORDER, 1):
            g = self.groups[n - 1]
            code = f"AGY-01.{n:02}" if n <= 7 else f"AGY-{n - 6:02}.01"
            self.assertEqual(
                (g["sequence"], g["l2_id"], g["access"]["code"], g["access"]["port"]),
                (n, l2, code, 18500 + n),
            )
            self.assertEqual(g["credential_slot"], f"credential-slot-{n:03}")
        self.assertEqual(self.groups[2]["access"]["path"], "/console")

    def test_reject_duplicate_wrong_parent_code_or_credential_url(self):
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            for p in LEDGER.glob("*.json"):
                shutil.copyfile(p, tmp / p.name)
            self.groups[0]["access"]["port"] = 18502
            self.groups[1]["access"]["code"] = "AGY-01.01"
            self.groups[2]["access"]["path"] = "/?k=example"
            self.groups[7]["access"]["code"] = "AGY-01.08"
            (tmp / "test-groups.json").write_text(json.dumps(self.ledger))
            problems = "\n".join(validate(tmp))
            for phrase in ("duplicate port", "duplicate code", "local path", "mismatched L1 code"):
                self.assertIn(phrase, problems)

    def test_output_allowlist_and_reservations(self):
        self.report["groups"][0]["unexpected"] = "exclude-this"
        html = render(self.ledger, self.report)
        self.assertNotIn("exclude-this", html)
        self.assertIn("const server = 'matrix-example';", html)
        self.assertNotIn("@@SERVER@@", html)
        self.assertNotIn("{id}.oaei.localhost", html)
        self.assertNotIn("credential-slot-", html)
        data = json.loads(html.split('<script id="data" type="application/json">')[1].split("</script>")[0])
        self.assertEqual(len(data), 16)
        self.assertEqual([r["port"] for r in data if not r["active"]], [18507])

    def test_server_identity_cannot_be_empty_or_inject_urls(self):
        for invalid in ("", "https://another.test", "a.b", "</script>", "localhost:80", None):
            with (
                self.subTest(host=invalid),
                patch.dict(self.report, {"server_name": invalid}),
                self.assertRaises(ValueError),
            ):
                render(self.ledger, self.report)

    def test_tunnel_uses_verified_loopback_ports_only(self):
        ports = ports_for("matrix-example", self.report)
        self.assertEqual(ports, [n for n in range(18500, 18517) if n != 18507])
        arguments = forwarding(ports)
        self.assertEqual(arguments.count("-L"), 16)
        self.assertIn("ExitOnForwardFailure=yes", arguments)
        self.assertIn("GatewayPorts=no", arguments)
        self.assertNotIn("-R", arguments)
        for port in ports:
            self.assertIn(f"127.0.0.1:{port}:127.0.0.1:{port}", arguments)
        with self.assertRaises(ValueError):
            ports_for("different-host", self.report)
        with patch.dict(self.report["groups"][0], {"port": 22}), self.assertRaises(ValueError):
            ports_for("matrix-example", self.report)
        with patch.dict(self.report["groups"][0], {"state": "failed"}), self.assertRaises(ValueError):
            ports_for("matrix-example", self.report)

    def test_refuse_stale_snapshot_or_partial_success(self):
        row = self.report["groups"][0]
        for field, value in (
            ("port", 18502),
            ("http", [401]),
            ("code", "AGY-99.01"),
            ("path", "//other.test"),
            ("services", ["entry"]),
            ("state", "failed"),
        ):
            with self.subTest(field=field), patch.dict(row, {field: value}), self.assertRaises(ValueError):
                render(self.ledger, self.report)
        self.report["isolation_passed"] = False
        with self.assertRaises(ValueError):
            render(self.ledger, self.report)

    def test_reservation_mismatch_stops_before_docker_or_new_secrets(self):
        group = self.groups[6]
        with (
            tempfile.TemporaryDirectory() as temp,
            patch.object(matrix, "ROOT", Path(temp)),
            patch.object(matrix, "run") as docker,
        ):
            (Path(temp) / "groups").mkdir()
            self.assertEqual(matrix.provision(group, {}), "reserved")
            self.assertFalse((Path(temp) / "groups/07/private.json").exists())
            group["access"]["code"] = "AGY-11.07"
            with self.assertRaisesRegex(ValueError, "Reservation mismatch"):
                matrix.provision(group, {})
            docker.assert_not_called()
