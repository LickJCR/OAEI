"""Check the actual edge generator and its allow list against the ledger."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from research_lab.antigravity_pool.deploy.matrix.signin.nginx import attach

POOL = Path(__file__).resolve().parents[1]
MATRIX = POOL / "deploy/matrix"


class MatrixSignInTests(unittest.TestCase):
    def setUp(self):
        ledger = json.loads((POOL / "ledger/test-groups.json").read_text())
        self.report = {
            "server_name": "ghelp-app-01",
            "check_scope": "server_loopback",
            "isolation_passed": True,
            "groups": [
                {
                    "sequence": g["sequence"],
                    "code": g["access"]["code"],
                    "port": g["access"]["port"],
                    "state": "reserved" if g["sequence"] == 7 else "verified",
                }
                for g in ledger["groups"]
            ],
        }

    def generate(self, mode):
        with tempfile.TemporaryDirectory() as tmp:
            filename = Path(tmp) / "audit.json"
            filename.write_text(json.dumps(self.report))
            return subprocess.run(
                [
                    sys.executable,
                    str(MATRIX / "route_plan.py"),
                    mode,
                    "--bind",
                    "1.1.1.1",
                    "--report",
                    str(filename),
                ],
                capture_output=True,
                text=True,
            )

    def test_live(self):
        result = self.generate("live")
        self.assertEqual(result.returncode, 0, result.stderr)
        conf = result.stdout
        for g in self.report["groups"]:
            name = g["code"].replace(".", "-").lower() + ".oaei.it.sc.cn"
            if g["state"] == "verified":
                self.assertIn(f'{name} {g["port"]};', conf)
            else:
                self.assertNotIn(name, conf)
        self.assertEqual(conf.count("location ^~ /_oaei/"), 1)
        self.assertIn("ssl_verify_client on;", conf)
        self.assertIn("if ($ssl_server_name != $host)", conf)
        self.assertIn("if ($ssl_client_verify != SUCCESS)", conf)
        self.assertIn("location = /_internal_oaei_auth {\n        internal;", conf)
        self.assertIn('if ($host = oaei.it.sc.cn) { return 404; }', conf)
        self.assertIn("proxy_set_header X-OAEI-Device $ssl_client_fingerprint;", conf)
        self.assertIn("proxy_pass_request_headers off;", conf)
        self.assertIn("proxy_pass http://127.0.0.1:18486/resolve;", conf)
        self.assertNotIn("login.py", conf)
        with self.assertRaises(ValueError):
            attach(conf)

    def test_rejects_unverified_gateway_and_mismatched_audit(self):
        with self.assertRaises(ValueError):
            attach("server {\n    location / {\n        proxy_http_version 1.1;\n    }\n}")
        self.report["groups"][6]["state"] = "verified"
        self.assertNotEqual(self.generate("live").returncode, 0)
        self.report["groups"][6]["state"] = "reserved"
        self.report["groups"][0]["port"] = 18516
        self.assertNotEqual(self.generate("test").returncode, 0)

    def test_challenge_excludes_login(self):
        result = self.generate("challenge")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("18486", result.stdout)
        self.assertNotIn("signin-private.conf", result.stdout)
        self.assertIn("ssl_reject_handshake on;", result.stdout)


if __name__ == "__main__":
    unittest.main()
