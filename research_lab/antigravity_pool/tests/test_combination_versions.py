from __future__ import annotations

from http.client import HTTPConnection
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch
import uuid

from research_lab.antigravity_pool.scripts import combination_versions as versions, panel_operator as operator


def meta(name, repo):
    return {"id": name, "name": name, "repo": repo, "activity": {
        "observed_default_branch": "main", "head_commit": "a" * 40, "latest_release": "v1"},
        "collection": {"status": "ok"}}


class VersionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.ledger = self.root / "ledger"
        self.ledger.mkdir()
        self.site = self.root / "site"
        self.site.mkdir()
        self.components = [meta("core", "lab/gw"), meta("bundle", "lab/gw"), meta("panel", "lab/panel"),
                           meta("mode", "lab/panel"), meta("plugin", "lab/plugin")]
        self.save("projects", [meta("gw", "lab/gw"), meta("solo", "lab/solo")])
        self.save("components", self.components)
        self.save("combinations", [{"id": k, "name": k, "core": ["core"],
                                   "manager": ["bundle"] if k == "one" else ["panel", "mode"],
                                   "deployment_state": "hold" if k == "frozen" else "candidate"}
                                  for k in ("one", "two", "frozen")])
        self.save("overlays", [{"id": "overlay", "kind": "plugin", "component_id": "plugin", "applies_to": ["one","two"]}])
        self.fetches = []

        def fetch(path, repo, sha, _):
            self.fetches.append((repo, sha))
            path.write_bytes((repo + sha).encode())
            return versions.digest(path)
        self.store = versions.Store(self.root, self.site, fetch)
        self.report = self.store.publish()

    def save(self, key, rows):
        versions.write(self.ledger / (key + ".json"), {key: rows})

    def request(self, *keys, action="update"):
        return {"action": action, "keys": list(keys), "version": self.report["version"], "id": uuid.uuid4().hex}

    def apply(self, *keys, action="update"):
        self.report = self.store.mutate(self.request(*keys, action=action))

    def row(self, key):
        return next(r for g in self.report["groups"] for r in g["rows"] if r["key"] == key)

    def test_bundled_shared_modes_overlays_and_solo(self):
        self.assertEqual(self.report["repo_count"], 4)
        self.assertEqual(self.row("one:lab/gw")["members"], ["core", "bundle"])
        self.assertEqual(self.row("two:lab/panel")["members"], ["panel", "mode"])
        self.assertEqual(self.row("one:lab/plugin")["related"], ["one", "two"])
        self.assertTrue(self.row("one:lab/plugin")["optional"])
        self.assertEqual(self.row("projects-solo:lab/solo")["role"], "上游")
        self.assertEqual(self.row("one:lab/gw")["related"], ["one", "two", "frozen"])

    def test_update_and_single_rollback_do_not_move_another_combination(self):
        self.apply("one:lab/gw", "two:lab/gw", "two:lab/panel")
        self.assertEqual(len(self.fetches), 2)
        self.assertEqual(len(self.report["groups"][1]["undo"]), 2)
        self.apply("two:lab/panel", action="rollback")
        self.assertEqual(self.report["groups"][1]["undo"], ["two:lab/gw"])
        self.assertEqual(self.row("one:lab/gw")["current"], "a"*40)
        self.assertEqual(self.row("two:lab/gw")["current"], "a"*40)
        self.assertIsNone(self.row("two:lab/panel")["current"])
        self.assertFalse(self.row("two:lab/panel")["rollback"])
        self.assertEqual(len(self.fetches), 2)
        self.assertEqual(versions.read(self.site / "combination-versions.json"), self.report)

    def test_real_previous_pin_and_plugin_removal_in_single_batch(self):
        self.apply("two:lab/panel")
        old_target = (self.store.root / "current").resolve()
        self.revise_panel()
        self.assertTrue(self.row("two:lab/panel")["changed"])
        self.apply("two:lab/panel", "two:lab/plugin")
        self.assertNotEqual((self.store.root / "current").resolve(), old_target)
        self.assertEqual(self.row("two:lab/panel")["previous"], "a"*40)
        self.store.fetch = Mock(side_effect=AssertionError("offline rollback must not fetch"))
        self.apply(*self.report["groups"][1]["undo"], action="rollback")
        self.assertEqual(self.row("two:lab/panel")["current"], "a"*40)
        self.assertIsNone(self.row("two:lab/plugin")["current"])
        self.assertTrue((old_target / "manifest.json").is_file())
        self.assertEqual(len(list((self.store.root / "current/two").glob("*.tar.gz"))), 1)

    def revise_panel(self):
        for c in self.components:
            if c["repo"] == "lab/panel":
                c["activity"]["head_commit"] = "b"*40
                c["activity"]["latest_release"] = "v2"
        self.save("components", self.components)
        self.report = self.store.publish()

    def test_stale_and_duplicate_operations(self):
        stale = self.request("two:lab/panel")
        self.revise_panel()
        self.assertTrue(self.row("two:lab/panel")["release_changed"])
        self.assertTrue(self.row("two:lab/panel")["changed"])
        with self.assertRaises(versions.Rejected):
            self.store.mutate(stale)
        request = self.request("two:lab/panel")
        self.assertEqual(self.store.mutate(request), self.store.mutate(request))
        self.assertEqual(len(self.fetches), 1)

    def test_stale_during_fetch_and_failed_download_preserve_pointer(self):
        self.apply("one:lab/gw")
        before = self.store.state()
        original_fetch = self.store.fetch

        def fail(path, repo, sha, local):
            if repo == "lab/plugin":
                raise OSError("unavailable")
            return original_fetch(path, repo, sha, local)
        self.store.fetch = fail
        with self.assertRaises(versions.Rejected):
            self.apply("two:lab/panel", "one:lab/plugin")
        self.assertEqual(before, self.store.state())

        def drift(*args):
            checksum = original_fetch(*args)
            self.revise_panel()
            return checksum
        self.store.fetch = drift
        with self.assertRaises(versions.Rejected):
            self.apply("one:lab/plugin")
        self.assertEqual(before, self.store.state())

    def test_invalid_held_missing_and_unobserved_targets(self):
        for keys in ([], ["one:lab/gw"]*2, ["frozen:lab/gw"], ["one:../../etc"], ["one:lab/gw","unknown"]):
            with self.assertRaises(versions.Rejected):
                self.apply(*keys)
        with self.assertRaises(versions.Rejected):
            self.apply("one:lab/gw", action="rollback")
        self.components[0]["collection"]["status"] = "partial"
        self.save("components", self.components)
        self.report = self.store.publish()
        self.assertIsNone(self.row("one:lab/gw")["target"])
        with self.assertRaises(versions.Rejected):
            self.apply("one:lab/gw")
        self.assertEqual(self.fetches, [])

    def test_prevent_parallel_writer_and_corrupt_rollback(self):
        with self.store.lock("write"):
            with self.assertRaises(versions.Rejected):
                self.apply("two:lab/panel")
        self.apply("two:lab/panel")
        self.revise_panel()
        self.apply("two:lab/panel")
        before = self.store.state()
        self.store.object_path("lab/panel", "a"*40).write_bytes(b"damaged")
        with self.assertRaises(versions.Rejected):
            self.apply("two:lab/panel", action="rollback")
        self.assertEqual(before, self.store.state())

    def test_observation_time_alone_keeps_selection_valid(self):
        first = self.report["version"]
        self.components[-1]["activity"]["observed_at"] = "2026-12-31T00:00:00Z"
        self.save("components", self.components)
        self.assertEqual(first, self.store.publish()["version"])


class OperatorTests(unittest.TestCase):
    def setUp(self):
        self.transport = Mock(return_value={"report": {"generation": 1}, "assets": {}})
        self.app = operator.Operator(Path.cwd(), port=0, transport=self.transport, verify=lambda *args: True)
        thread = threading.Thread(target=self.app.serve_forever, kwargs={"poll_interval": .02}, daemon=True)
        thread.start()
        self.addCleanup(self.app.server_close)
        self.addCleanup(self.app.shutdown)
        self.origin = "http://" + self.app.authority

    def send(self, method, path, headers=None, payload=None):
        http = HTTPConnection("127.0.0.1", self.app.server_port, timeout=4)
        try:
            http.request(method, path, json.dumps(payload).encode() if payload else None, headers or {})
            response = http.getresponse()
            response.read()
            return response.status, dict(response.getheaders())
        finally:
            http.close()

    def test_origin_loopback_and_intent_required(self):
        body = {"action": "update", "keys": ["one:lab/gw"], "id": uuid.uuid4().hex,"version":"a"*64}
        self.assertEqual(self.send("GET", operator.API, {"Host":"bad.local"})[0], 403)
        self.assertEqual(self.send("GET", operator.API, {"Origin":"https://untrusted.invalid"})[0], 403)
        code, reply = self.send("GET", operator.API, {"Origin":operator.PORTAL})
        self.assertEqual(code, 200)
        self.assertEqual(reply["Access-Control-Allow-Origin"], operator.PORTAL)
        headers={"Content-Type":"application/json","Origin":self.origin, "X-OAEI-Intent":reply["X-OAEI-Intent"]}
        for bad in ({"X-OAEI-Intent":"wrong"}, {"Origin":"null"}, {"Content-Type":"text/plain"}):
            self.assertEqual(self.send("POST",operator.API,{**headers, **bad},body)[0],403)
        self.assertEqual(self.send("POST",operator.API,headers,{**body,"command":"x"})[0],400)
        self.assertEqual(self.send("POST",operator.API,headers,{**body,"action":"seed"})[0],400)
        self.assertEqual(self.transport.call_count,1)
        self.transport.return_value = {"report": {"generation": 2, "request": body}, "assets": {}}
        self.assertEqual(self.send("POST",operator.API,headers,body)[0],200)
        self.transport.assert_called_with(body)
        self.app.verify=lambda *args:False
        self.assertEqual(self.send("POST",operator.API,headers,body)[0],403)
        self.assertEqual(self.transport.call_count,2)

    def test_no_shared_session_or_arbitrary_paths(self):
        self.assertEqual(self.send("GET", "/../ledger/projects.json")[0], 404)
        self.assertEqual(self.send("GET", "/github.env")[0],404)
        self.assertEqual(self.send("GET", "/api/exec")[0],404)
        self.transport.assert_not_called()
        with patch.object(operator.subprocess, "run", return_value=Mock(returncode=0, stdout=b'{"report":{},"assets":{}}')) as run:
            operator.exchange({"action":"update", "keys":["shell text"]})
            self.assertNotIn("shell text", " ".join(run.call_args.args[0]))
            self.assertIn(b"shell text", run.call_args.kwargs["input"])

    def test_local_socket_matches_client_uid_and_direction(self):
        with patch.object(operator.os, "getuid", return_value=501), patch.object(operator.subprocess, "run") as run:
            run.return_value.stdout = "p1\nu501\nn127.0.0.1:18401->127.0.0.1:49155\np2\nu502\nn127.0.0.1:49155->127.0.0.1:18401"
            self.assertFalse(operator.same_user(49155, 18401))
            run.return_value.stdout = "p2\nu501\nn127.0.0.1:49155->127.0.0.1:18401"
            self.assertTrue(operator.same_user(49155, 18401))
            self.assertIn("-b", run.call_args.args[0])
            run.side_effect = OSError()
            self.assertFalse(operator.same_user(49155, 18401))

    def test_public_stylesheet_does_not_open_a_session(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.app.site = Path(tmp)
            (self.app.site / "updates.css").write_text("body {}")
            self.app.verify = Mock(return_value=False)
            status, headers = self.send("GET", "/updates.css")
            self.assertEqual(status, 200)
            self.assertNotIn("X-OAEI-Intent", headers)
            self.app.verify.assert_not_called()
            self.assertEqual(self.send("GET", "/combination-versions.json")[0], 403)
            self.assertEqual(self.send("GET", operator.API)[0], 403)
            self.transport.assert_not_called()

    def test_lost_response_reconciles_once_without_repeating_the_mutation(self):
        body = {"action": "update", "id": "d" * 32, "version": "a" * 64, "keys": ["stack:org/repo"]}
        self.transport.side_effect = [operator.PanelError(502, "lost"), {"report": {"request": body}, "assets": {}}]
        self.assertEqual(self.app.execute(body)["report"]["request"], body)
        self.assertEqual([call.args[0] for call in self.transport.call_args_list], [body, {"action": "status"}])

    def test_unconfirmed_write_and_mismatched_receipt_do_not_report_success(self):
        body = {"action": "rollback", "id": "f" * 32, "keys": ["stack:org/repo"], "version": "a" * 64}
        self.transport.side_effect = [operator.PanelError(502, "lost"),
                                      {"report": {"request": {**body, "keys": []}}, "assets": {}}]
        with self.assertRaises(operator.PanelError) as error:
            self.app.execute(body)
        self.assertEqual(error.exception.code, 502)
        self.assertEqual([c.args[0]["action"] for c in self.transport.call_args_list], ["rollback", "status"])
