from __future__ import annotations

import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from research_lab.antigravity_pool.scripts import automation_apply, run_collection, sync_oaei_repo as sync


ROOT = Path(__file__).resolve().parents[1]


class RuntimeCatalogTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.live = Path(directory.name) / "runtime"
        self.live.mkdir()
        for name in ("projects", "components", "branches", "families", "lineage", "combinations", "overlays"):
            source = ROOT / "ledger" / f"{name}.json"
            shutil.copy(source, self.live / source.name)
        runtime_patch = patch.object(sync, "RUNTIME_LEDGER_DIR", self.live)
        runtime_patch.start()
        self.addCleanup(runtime_patch.stop)

    def read(self, name):
        return json.loads((self.live / f"{name}.json").read_bytes())

    def write(self, name, doc):
        (self.live / f"{name}.json").write_text(json.dumps(doc), encoding="utf-8")

    def snapshot(self):
        return {path.name: path.read_bytes() for path in self.live.glob("*.json")}

    def test_upgrade_adds_missing_records_without_overwriting_live_evidence(self):
        projects = self.read("projects")
        removed = projects["projects"].pop()
        projects["projects"][0]["activity"]["stars"] = 987654321
        self.write("projects", projects)
        families = self.read("families")
        family = families["families"].pop()
        members = families["families"][0]["members"]
        member = members.pop()
        members.append("local/independent")
        self.write("families", families)
        self.write("lineage", {"families": [], "relationship_records": [{"id": "local-pending", "status": "pending"}]})
        before = self.snapshot()
        backups = sync.reconcile_runtime_taxonomy(ROOT.parents[1])
        live = self.read("projects")["projects"]
        self.assertIn(removed, live)
        self.assertEqual(live[0]["activity"]["stars"], 987654321)
        updated = self.read("families")["families"]
        self.assertIn(family, updated)
        self.assertIn(member, updated[0]["members"])
        self.assertIn("local/independent", updated[0]["members"])
        self.assertIn("local-pending", [r["id"] for r in self.read("lineage")["relationship_records"]])
        self.assertEqual((self.live / "lineage.json").stat().st_mode & 0o777, 0o600)
        dynamic = self.read("research-taxonomy")["dynamic_updates"]
        self.assertIn(removed["id"], {p["project_id"] for p in dynamic["projects"]})
        sync.restore_runtime(backups)
        self.assertEqual(before, self.snapshot())

    def test_identity_conflict_does_not_replace_any_input(self):
        projects = self.read("projects")
        projects["projects"][0]["repo"] = "other/project"
        self.write("projects", projects)
        before = self.snapshot()
        with self.assertRaisesRegex(sync.SyncError, "conflicting projects identity"):
            sync.reconcile_runtime_taxonomy(ROOT.parents[1])
        self.assertEqual(self.snapshot(), before)

    def test_later_receipt_survives_rollback(self):
        ledger = self.live / "projects.json"
        ledger.write_bytes(b"newer")
        sync.restore_runtime({ledger: (b"before", b"installed")})
        self.assertEqual(ledger.read_bytes(), b"newer")

    def test_service_account_owns_replaced_files(self):
        with patch.object(sync.os, "geteuid", return_value=0), patch.object(sync.os, "fchown") as chown:
            sync.write_runtime_bytes(self.live / "lineage.json", b"{}")
        self.assertEqual(chown.call_args.args[1:], (self.live.stat().st_uid, self.live.stat().st_gid))

    def test_revision_drift_is_blocked_before_candidate_validation(self):
        approved = {"from_revision": "a" * 40, "to_revision": "b" * 40}
        self.write("apply-target", approved)
        with patch.object(sync, "DEPLOY_STATE_DIR", self.live):
            sync.verify_apply_target("a" * 40, "b" * 40)
            for current, candidate in [("c", "b"), ("a", "c")]:
                with self.assertRaises(sync.SyncError):
                    sync.verify_apply_target(current * 40, candidate * 40)

    def test_apply_pins_target_during_service_and_cleans_up_after_failure(self):
        origin, target = "a" * 40, "b" * 40
        self.write("active", {"active_revision": origin})
        self.write("plan", {"status": "update_available", "update_plan": {
            "from_revision": origin, "to_revision": target, "requires_explicit_approval": True,
        }})
        state = self.live / "active.json"
        argv = ["apply", "--plan", str(self.live / "plan.json"), "--active-state", str(state),
                "--approve-revision", target, "--execute"]

        def start_service(*args, **kwargs):
            sync.verify_apply_target(origin, target)
            with self.assertRaises(sync.SyncError):
                sync.verify_apply_target(origin, "c" * 40)
            raise OSError("simulated failure")

        with patch.object(automation_apply, "DEFAULT_ACTIVE_STATE", state), \
                patch.object(automation_apply.sys, "argv", argv), \
                patch.object(sync, "DEPLOY_STATE_DIR", self.live), \
                patch.object(automation_apply.subprocess, "run", side_effect=start_service) as service:
            self.assertEqual(automation_apply.main(), 1)
            service.assert_called_once()
            self.assertFalse((self.live / "apply-target.json").exists())

    def test_successful_apply_refreshes_portal_after_removing_pin(self):
        origin, target = "a" * 40, "b" * 40
        self.write("active", {"active_revision": origin})
        self.write("plan", {"status": "update_available", "update_plan": {
            "from_revision": origin, "to_revision": target, "requires_explicit_approval": True,
        }})
        state = self.live / "active.json"
        argv = ["apply", "--plan", str(self.live / "plan.json"), "--active-state", str(state),
                "--approve-revision", target, "--execute"]
        services = []

        def start_service(command, **kwargs):
            services.append(command[-1])
            if len(services) == 1:
                self.assertEqual(self.read("apply-target")["to_revision"], target)
                self.write("active", {"active_revision": target})
            else:
                self.assertFalse((self.live / "apply-target.json").exists())

        with patch.object(automation_apply, "DEFAULT_ACTIVE_STATE", state), \
                patch.object(automation_apply.sys, "argv", argv), \
                patch.object(automation_apply.subprocess, "run", side_effect=start_service):
            self.assertEqual(automation_apply.main(), 0)
        self.assertEqual(services, ["oaei-agy-pool-sync.service", "oaei-agy-pool-source-watch.service"])

    def test_budget_checked_before_collector_starts(self):
        data = self.read("projects")
        for i in range(31):
            data["projects"].append({"id": str(i), "repo": f"example/repo{i}"})
        self.write("projects", data)
        with patch.object(run_collection, "require_token"), patch.object(run_collection, "run") as commands, \
                patch.object(run_collection.sys, "argv", ["run_collection.py", "--ledger-dir", str(self.live)]):
            self.assertEqual(run_collection.main(), 4)
        self.assertEqual(len(commands.call_args_list), 1)
        self.assertIn(str(run_collection.VALIDATOR), commands.call_args.args[0])
