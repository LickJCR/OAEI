import json
import os
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from research_lab.antigravity_pool.deploy.matrix import login, matrix_copy
from research_lab.antigravity_pool.deploy.matrix.render import render

NODE = "example"
LEDGER = Path(__file__).resolve().parents[1] / "ledger/test-groups.json"


def request(code="AGY-01.01", field="login"):
    return {"node": NODE, "code": code, "field": field}


class LoginTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.ledger = json.loads(LEDGER.read_text())
        self.audit = {
            "server_name": NODE,
            "observed_at": "2026-12-31T07:00:00+00:00",
            "check_scope": "server_loopback",
            "isolation_passed": True,
            "groups": [],
        }
        for group in self.ledger["groups"] + self.ledger["deployment_variants"]:
            n = group["sequence"]
            record = {**group["access"], "group_id": group["group_id"]}
            self.audit["groups"].append(
                dict(
                    record,
                    sequence=n,
                    state="verified" if n != 7 else "reserved",
                    services=["app"],
                    http=[200],
                    management="never-render-this",
                )
            )
            if n == 7:
                continue
            folder = self.root / "groups" / f"{n:02}"
            folder.mkdir(parents=True)
            (folder / "reservation.json").write_text(json.dumps(record))
            self.write(
                folder / "private.json", json.dumps({"management": f"sample-{n}#&", "client": "excluded"})
            )
            if n == 15:
                self.write(folder / "initial-admin.txt", "own-first-login\n")
        (self.root / "audit.json").write_text(json.dumps(self.audit))

    @staticmethod
    def write(path, value):
        path.write_text(value)
        path.chmod(0o600)

    def read(self, info):
        return login.read_one(self.root, NODE, info)

    def test_all_login_contracts_and_direct_paths(self):
        html = render(self.ledger, self.audit)
        rows = json.loads(html.split('<script id="data" type="application/json">')[1].split("</script>")[0])
        for text in ("never-render-this", "own-first-login", "?k=", "sample-"):
            self.assertNotIn(text, html)
        self.assertEqual(len(login.NUMBERS), 16)
        self.assertEqual(rows[16]["login"], {"kind": "password", "account_source": "portal"})
        self.assertEqual(rows[16]["path"], "/dashboard")
        self.assertEqual(rows[16]["first"], rows[9]["first"])
        self.assertEqual(rows[4]["path"], "/management.html#/admin/connect")
        self.assertEqual(rows[11]["path"], "/login")
        self.assertEqual(rows[15]["path"], "/admin-next/login")
        for n, row in enumerate(rows, 1):
            code = row["code"]
            if n == 7:
                self.assertIsNone(row["login"])
                continue
            value = self.read(request(code))
            expected = f"sample-{n}#&"
            if n == 13:
                self.assertEqual(value, "http://agy-07-01.example.localhost:18513/?k=sample-13%23%26")
            elif n == 15:
                self.assertEqual(value, "own-first-login")
            elif n in {4, 12, 16}:
                account = "admin@agy12.test" if n == 12 else "admin"
                self.assertEqual(row["login"], {"kind": "pair", "account": account})
                self.assertEqual(value, f"账号：{account}\n密码：{expected}")
                self.assertEqual(self.read(request(code, "password")), expected)
            else:
                self.assertEqual(value, expected)

    def test_revision_pending_https_preserves_credentials(self):
        self.audit["groups"][-1]["https_pending"] = True
        html = render(self.ledger, self.audit)
        rows = json.loads(html.split('<script id="data" type="application/json">')[1].split("</script>")[0])
        self.assertTrue(rows[-1]["active"] and rows[-1]["https_pending"])
        self.assertNotIn("https_pending", rows[9])
        self.assertEqual(rows[-1]["login"]["account_source"], "portal")
        self.assertEqual(self.read(request("AGY-04.02")), "sample-17#&")

    def test_reserved_unknown_wrong_node_and_non_admin_fields(self):
        for bad in (
            request("AGY-01.07"),
            request("../15"),
            request(field="client"),
            request(field="password"),
            {**request(), "node": "other"},
            {**request(), "file": "private.json"},
            {**request(), "code": []},
            None,
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.read(bad)
        self.audit["groups"][0]["state"] = "reserved"
        (self.root / "audit.json").write_text(json.dumps(self.audit))
        with self.assertRaises(ValueError):
            self.read(request())

    def test_refuse_replaced_or_shared_material(self):
        f = self.root / "groups/01/private.json"
        f.chmod(0o644)
        with self.assertRaises(ValueError):
            self.read(request())
        f.unlink()
        f.symlink_to(self.root / "groups/02/private.json")
        with self.assertRaises(OSError):
            self.read(request())
        (self.root / "groups/15/initial-admin.txt").unlink()
        with self.assertRaises(OSError):
            self.read(request("AGY-09.01"))

    def test_ssh_response_must_match_request(self):
        with (
            patch.object(matrix_copy, "ssh_command", return_value=["ssh"]),
            patch.object(
                matrix_copy.subprocess,
                "run",
                return_value=SimpleNamespace(stdout=json.dumps({**request(), "value": "example"}).encode()),
            ),
        ):
            self.assertEqual(matrix_copy.fetch_one(request(), NODE), b"example")
            with self.assertRaises(ValueError):
                matrix_copy.fetch_one(request("AGY-01.02"), NODE)

    def test_same_uid_and_ssh_listener_both_required(self):
        uid = os.getuid()
        peer = f"p2\ncbrowser\nu{uid}\nn127.0.0.1:34999->127.0.0.1:18402\n"
        tunnel = f"p3\ncssh\nu{uid}\nn127.0.0.1:18500\n"
        for data, ok in (
            (peer + tunnel, True),
            (peer, False),
            (tunnel, False),
            (peer.replace(f"u{uid}", "u-1") + tunnel, False),
        ):
            with patch.object(matrix_copy.subprocess, "run", return_value=SimpleNamespace(stdout=data)):
                self.assertEqual(matrix_copy.same_user(34999), ok)


class ClipboardHTTPTests(unittest.TestCase):
    def test_exact_https_magpie_target(self):
        link = b"http://agy-07-01.example.localhost:18513/?k=sample%26link"
        info = request("AGY-07.01")
        self.assertEqual(
            matrix_copy.landing_value(link, info, NODE, matrix_copy.HTTPS_NAV),
            b"https://agy-07-01.oaei.it.sc.cn/?k=sample%26link",
        )
        self.assertEqual(matrix_copy.landing_value(link, info, NODE, "http://example.localhost:18500"), link)
        with self.assertRaises(ValueError):
            matrix_copy.landing_value(link + b"&next=x", info, NODE, matrix_copy.HTTPS_NAV)

    def test_only_allowed_page_and_no_secret_in_http(self):
        with patch.object(matrix_copy, "PORT", 0), matrix_copy.ClipboardServer(NODE) as server:
            threading.Thread(target=server.serve_forever, daemon=True).start()
            self.addCleanup(server.shutdown)
            with patch.object(matrix_copy, "PORT", server.server_port):
                self.check_access(server)
            server.shutdown()

    def check_access(self, server):
        def send(payload, **changes):
            client = HTTPConnection("127.0.0.1", server.server_port, timeout=3)
            headers = {
                "Origin": server.origin,
                "Content-Type": "application/json",
                "X-OAEI-Copy": "1",
                "Sec-Fetch-Mode": "cors",
                **changes,
            }
            try:
                client.request("POST", "/v1/copy", body=json.dumps(payload), headers=headers)
                r = client.getresponse()
                body = r.read()
                self.assertIn(body, (b'{"ok":true}', b'{"ok":false}'))
                self.assertEqual(r.getheader("Cache-Control"), "no-store")
                return r.status
            finally:
                client.close()

        with (
            patch.object(matrix_copy, "copy_login", return_value="secret") as copy,
            patch.object(matrix_copy, "same_user", return_value=False) as owner,
        ):
            self.assertEqual(send(request()), 403)
            owner.return_value = True
            for origin in (
                "null",
                "http://other.localhost:18500",
                "http://agy-01-01.example.localhost:18501",
            ):
                self.assertEqual(send(request(), Origin=origin), 403)
            self.assertEqual(send(request(), Host="other.test"), 403)
            self.assertEqual(send(request(), **{"X-OAEI-Copy": "0"}), 403)
            self.assertEqual(send(request("AGY-01.07")), 400)
            self.assertEqual(send(request(field="client")), 400)
            copy.assert_not_called()
            self.assertEqual(send(request()), 200)
            copy.assert_called_once_with(request(), NODE, server.origin)
            self.assertEqual(send(request(), Origin=matrix_copy.HTTPS_NAV), 200)
            self.assertEqual(send(request(), Origin="https://agy-01-01.oaei.it.sc.cn"), 403)
            copy.side_effect = ValueError("sensitive error")
            self.assertEqual(send(request()), 503)
