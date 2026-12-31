from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from research_lab.antigravity_pool.scripts.collect_github import cached_fetcher, collect_component, collect_project
from research_lab.antigravity_pool.scripts.collect_lineage import collect_lineage
from research_lab.antigravity_pool.scripts import sync_oaei_repo
from research_lab.antigravity_pool.scripts.sync_taxonomy import reconcile_taxonomy
from research_lab.antigravity_pool.scripts.automation_plan import build_plan, current_inventory
from research_lab.antigravity_pool.scripts.automation_watch import build_status as build_watch_status
from research_lab.antigravity_pool.scripts.github_auth import configured_token
from research_lab.antigravity_pool.scripts.github_auth_health import build_status as build_auth_status
from research_lab.antigravity_pool.scripts.automation_apply import validate_approval
from research_lab.antigravity_pool.scripts.validate_ledgers import validate


ROOT = Path(__file__).resolve().parents[1]


class LedgerTests(unittest.TestCase):
    def test_seed_ledgers_are_valid(self) -> None:
        self.assertEqual(validate(), [])

    def test_automation_policy_is_quota_aware_and_fail_closed(self) -> None:
        policy = json.loads((ROOT / "ledger" / "automation-policy.json").read_text(encoding="utf-8"))
        jobs = {job["id"]: job for job in policy["jobs"]}
        self.assertTrue(jobs["github_metadata_6h"]["enabled"])
        self.assertEqual(jobs["github_metadata_6h"]["default_mode"], "automatic")
        self.assertFalse(jobs["lineage_weekly"]["enabled"])
        self.assertEqual(jobs["lineage_weekly"]["default_mode"], "prepare_only")
        self.assertFalse(jobs["opencodex_source_audit_weekly"]["enabled"])
        self.assertEqual(jobs["apply_update"]["default_mode"], "manual")
        self.assertFalse(jobs["recursive_fork_sweep"]["enabled"])

    def test_automation_plan_uses_current_inventory_without_network(self) -> None:
        policy = json.loads((ROOT / "ledger" / "automation-policy.json").read_text(encoding="utf-8"))
        inventory = current_inventory(ROOT / "ledger")
        plan = build_plan(policy, inventory, "github_metadata_6h")
        job = plan["jobs"][0]
        self.assertEqual(inventory["unique_metadata_repositories"], 25)
        self.assertEqual(job["estimated_api_requests"], 125)
        self.assertEqual(job["decision"], "allow")
        self.assertFalse(plan["apply"]["allowed"])

    def test_automation_watch_only_prepares_update_and_never_auto_applies(self) -> None:
        unchanged = build_watch_status(
            "a" * 40,
            "a" * 40,
            checked_at="2026-12-31T00:00:00Z",
            repository="https://github.com/LickJCR/OAEI.git",
            branch="main",
        )
        self.assertEqual(unchanged["status"], "unchanged")
        self.assertFalse(unchanged["update_plan"]["auto_apply"])
        changed = build_watch_status(
            "b" * 40,
            "a" * 40,
            checked_at="2026-12-31T00:00:00Z",
            repository="https://github.com/LickJCR/OAEI.git",
            branch="main",
        )
        self.assertEqual(changed["status"], "update_available")
        self.assertTrue(changed["update_plan"]["requires_explicit_approval"])

    def test_github_auth_rejects_template_values(self) -> None:
        self.assertIsNone(configured_token("REPLACE_WITH_FINE_GRAINED_PAT"))
        self.assertIsNone(configured_token("  "))
        self.assertEqual(configured_token("ghp_example_value"), "ghp_example_value")

    def test_github_auth_health_is_zero_request_when_token_is_missing(self) -> None:
        status = build_auth_status(checked_at="2026-12-31T00:00:00Z", token_configured=False)
        self.assertEqual(status["status"], "not_configured")
        self.assertEqual(status["requests_made"], 0)

    def test_github_auth_health_keeps_only_non_secret_rate_fields(self) -> None:
        status = build_auth_status(
            checked_at="2026-12-31T00:00:00Z",
            token_configured=True,
            user_http=200,
            user={"login": "LickJCR", "token": "must-not-copy"},
            rate_http=200,
            rate={"resources": {"core": {"limit": 5000, "remaining": 4998, "used": 2, "reset": 123}}},
        )
        self.assertEqual(status["status"], "authenticated")
        self.assertEqual(status["rate_remaining"], 4998)
        self.assertNotIn("must-not-copy", json.dumps(status))

    def test_automation_apply_requires_matching_revision_and_explicit_approval(self) -> None:
        plan = {
            "status": "update_available",
            "update_plan": {
                "from_revision": "a" * 40,
                "to_revision": "b" * 40,
                "requires_explicit_approval": True,
            },
        }
        active = {"active_revision": "a" * 40}
        self.assertEqual(validate_approval(plan, active, "b" * 40), [])
        self.assertTrue(validate_approval(plan, {"active_revision": "c" * 40}, "b" * 40))

    def test_priority_projects_and_research_candidates_are_recorded(self) -> None:
        projects = json.loads((ROOT / "ledger" / "projects.json").read_text(encoding="utf-8"))["projects"]
        project_ids = {project["id"] for project in projects}
        self.assertTrue(
            {"cliproxyapi", "sub2api", "antigravity_claude_proxy", "opencodex", "omniroute", "ebi_agent_chat_relay"}
            <= project_ids
        )
        self.assertTrue(
            {"router9", "magpie", "antigravity_manager", "cockpit_tools", "claude_relay_service", "opencode_antigravity_auth", "aiclient2api"}
            <= project_ids
        )

    def test_normalized_combination_batch_contains_six_distinct_stacks(self) -> None:
        ledger = json.loads((ROOT / "ledger" / "combinations.json").read_text(encoding="utf-8"))
        combinations = ledger["combinations"]
        self.assertEqual(len(combinations), 6)
        self.assertEqual([item["sequence"] for item in combinations], list(range(1, 7)))
        self.assertEqual(combinations[0]["deployment_state"], "deployed")
        self.assertEqual(combinations[-1]["manager"], ["home-management-center"])
        self.assertTrue(any(item["id"] == "stack-cpamp" and len(item["variants"]) == 2 for item in combinations))
        self.assertTrue(any(item["id"] == "stack-cpa-home-hmc" and len(item["variants"]) == 4 for item in combinations))

    def test_plugins_and_companions_are_overlays(self) -> None:
        overlays = json.loads((ROOT / "ledger" / "overlays.json").read_text(encoding="utf-8"))["overlays"]
        self.assertEqual(len(overlays), 5)
        self.assertTrue(any(item["id"] == "overlay-antigravity-priority" for item in overlays))
        self.assertTrue(any(item["id"] == "companion-quotio" for item in overlays))

    def test_research_taxonomy_keeps_parent_levels_explicit(self) -> None:
        taxonomy = json.loads((ROOT / "ledger" / "research-taxonomy.json").read_text(encoding="utf-8"))
        levels = {level["id"]: level["nodes"] for level in taxonomy["levels"]}
        nodes = {node["id"]: (level_id, node) for level_id, items in levels.items() for node in items}
        self.assertTrue(levels["L1"])
        self.assertTrue(levels["L2"])
        self.assertTrue(levels["L3"])
        l1_ids = {node["id"] for node in levels["L1"]}
        l2_parent_ids = {node["parent_id"] for node in levels["L2"]}
        self.assertTrue(l1_ids <= l2_parent_ids)
        for node_id, (level_id, node) in nodes.items():
            if level_id == "L1":
                self.assertNotIn("parent_id", node)
            elif level_id == "L2":
                self.assertEqual(nodes[node["parent_id"]][0], "L1", node_id)
            else:
                self.assertEqual(nodes[node["parent_id"]][0], "L2", node_id)

    def test_l2_test_groups_matrix_covers_each_second_layer_once(self) -> None:
        taxonomy = json.loads((ROOT / "ledger" / "research-taxonomy.json").read_text(encoding="utf-8"))
        matrix = json.loads((ROOT / "ledger" / "test-groups.json").read_text(encoding="utf-8"))
        levels = {level["id"]: level["nodes"] for level in taxonomy["levels"]}
        l1_ids = {node["id"] for node in levels["L1"]}
        l2_by_id = {node["id"]: node for node in levels["L2"]}
        l3_by_id = {node["id"]: node for node in levels["L3"]}
        groups = matrix["groups"]
        self.assertEqual(len(groups), 16)
        self.assertEqual({group["l2_id"] for group in groups}, set(l2_by_id))
        self.assertEqual(len({group["group_id"] for group in groups}), 16)
        self.assertEqual(len({group["credential_slot"] for group in groups}), 16)
        for group in groups:
            self.assertIn(group["l1_id"], l1_ids)
            self.assertEqual(l2_by_id[group["l2_id"]]["parent_id"], group["l1_id"])
            self.assertTrue(group["test_metrics"])
            for variant in group["l3_variants"]:
                self.assertIn(variant["id"], l3_by_id)
                self.assertEqual(l3_by_id[variant["id"]]["parent_id"], group["l2_id"])

    def test_portal_assets_follow_validated_release_and_restore(self) -> None:
        original_portal_dir = sync_oaei_repo.PORTAL_SITE_DIR
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            release = root / "release"
            portal = root / "portal-site"
            (release / "site").mkdir(parents=True)
            (release / "research_lab" / "antigravity_pool" / "ledger").mkdir(parents=True)
            (release / "site" / "index.html").write_text("new page", encoding="utf-8")
            for filename in ("updates.css", "updates.js"):
                (release / "site" / filename).write_text("new asset", encoding="utf-8")
            (release / "site" / "taxonomy.html").write_text("new taxonomy page", encoding="utf-8")
            (release / "research_lab" / "antigravity_pool" / "ledger" / "research-taxonomy.json").write_text("{\"schema_version\": \"1.0\"}", encoding="utf-8")
            (release / "research_lab" / "antigravity_pool" / "ledger" / "automation-policy.json").write_text("{\"schema_version\": \"1.0\"}", encoding="utf-8")
            portal.mkdir(parents=True)
            (portal / "index.html").write_text("old page", encoding="utf-8")
            sync_oaei_repo.PORTAL_SITE_DIR = portal
            try:
                backups = sync_oaei_repo.sync_portal_assets(release)
                for filename in ("updates.css", "updates.js"):
                    self.assertEqual((portal / filename).read_text(encoding="utf-8"), "new asset")
                self.assertEqual((portal / "index.html").read_text(encoding="utf-8"), "new page")
                self.assertEqual((portal / "taxonomy.html").read_text(encoding="utf-8"), "new taxonomy page")
                self.assertEqual(json.loads((portal / "research-taxonomy.json").read_text(encoding="utf-8"))["schema_version"], "1.0")
                sync_oaei_repo.restore_portal_assets(backups)
                self.assertFalse((portal / "updates.css").exists())
                self.assertFalse((portal / "updates.js").exists())
                self.assertEqual((portal / "index.html").read_text(encoding="utf-8"), "old page")
                self.assertFalse((portal / "taxonomy.html").exists())
                self.assertFalse((portal / "research-taxonomy.json").exists())
            finally:
                sync_oaei_repo.PORTAL_SITE_DIR = original_portal_dir

    def test_taxonomy_reconciler_records_projects_branches_lineage_and_pending_components(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            ledger = Path(directory)
            template = ROOT / "ledger" / "research-taxonomy.json"
            taxonomy_path = ledger / "research-taxonomy.json"
            taxonomy_path.write_text(template.read_text(encoding="utf-8"), encoding="utf-8")
            (ledger / "projects.json").write_text(json.dumps({"projects": [{
                "id": "new-cpa", "name": "New CPA", "repo": "example/new-cpa", "repo_url": "https://github.com/example/new-cpa",
                "family_id": "cliproxyapi", "artifact_kind": "hot_fork", "branch_snapshot": [{"name": "main", "sha": "abc123", "protected": True}],
                "activity": {"head_commit": "abc123"}, "collection": {"status": "ok"}
            }]}), encoding="utf-8")
            (ledger / "components.json").write_text(json.dumps({"components": [{
                "id": "new-plugin", "name": "New Plugin", "repo": "example/new-plugin", "kind": "plugin", "tracking_state": "source_found"
            }]}), encoding="utf-8")
            (ledger / "branches.json").write_text(json.dumps({"branches": []}), encoding="utf-8")
            (ledger / "lineage.json").write_text(json.dumps({"families": [{
                "family_id": "cliproxyapi", "root_repo": "router-for-me/CLIProxyAPI", "fork_count_observed": 2,
                "fork_count_total_reported": 5, "top_forks": [{"full_name": "example/fork"}], "errors": []
            }], "relationship_records": [{
                "id": "rel-test", "relation_type": "derived_from", "status": "observed",
                "from_repo": "example/new-cpa", "to_repo": "router-for-me/CLIProxyAPI", "notes": "test relation"
            }]}), encoding="utf-8")
            output = reconcile_taxonomy(ledger, taxonomy_path=taxonomy_path, template_path=template, observed_at="2026-12-31T00:00:00Z")
            self.assertTrue(any(item["project_id"] == "new-cpa" for item in output["dynamic_updates"]["projects"]))
            self.assertTrue(any(item["project_id"] == "new-cpa" and item["ref"] == "main" for item in output["dynamic_updates"]["branches"]))
            self.assertTrue(any(item["family_id"] == "cliproxyapi" for item in output["dynamic_updates"]["lineage"]))
            self.assertEqual(output["dynamic_updates"]["relationship_summary"]["total"], 1)
            self.assertEqual(output["dynamic_updates"]["relationship_records"][0]["relationship_id"], "rel-test")
            self.assertTrue(any(item["id"] == "pending-component-new-plugin" for item in output["pending_nodes"]))

    def test_taxonomy_reconciler_merges_new_template_nodes_into_old_runtime_snapshot(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            ledger = Path(directory)
            template = json.loads((ROOT / "ledger" / "research-taxonomy.json").read_text(encoding="utf-8"))
            old_runtime = json.loads(json.dumps(template))
            old_runtime["levels"] = [
                {"id": level["id"], "nodes": level["nodes"][:count]}
                for level, count in zip(old_runtime["levels"], (3, 6, 12))
            ]
            old_runtime["pending_nodes"] = old_runtime["pending_nodes"][:1]
            (ledger / "research-taxonomy.json").write_text(json.dumps(old_runtime), encoding="utf-8")
            (ledger / "projects.json").write_text(json.dumps({"projects": []}), encoding="utf-8")
            (ledger / "components.json").write_text(json.dumps({"components": []}), encoding="utf-8")
            (ledger / "branches.json").write_text(json.dumps({"branches": []}), encoding="utf-8")
            (ledger / "lineage.json").write_text(json.dumps({"families": [], "relationship_records": []}), encoding="utf-8")
            output = reconcile_taxonomy(ledger, taxonomy_path=ledger / "research-taxonomy.json", template_path=ROOT / "ledger" / "research-taxonomy.json", observed_at="2026-12-31T00:00:00Z")
            self.assertEqual([(level["id"], len(level["nodes"])) for level in output["levels"]], [("L1", 10), ("L2", 16), ("L3", 12)])
            self.assertEqual(len(output["pending_nodes"]), 2)

    def test_collector_updates_observed_metadata_without_credentials(self) -> None:
        project = {"repo": "example/project", "activity": {"grade": "B"}}
        responses = {
            "https://api.test/repos/example/project": {
                "stargazers_count": 12,
                "forks_count": 3,
                "open_issues_count": 4,
                "pushed_at": "2026-12-30T00:00:00Z",
                "default_branch": "main",
                "license": {"spdx_id": "MIT"},
            },
            "https://api.test/repos/example/project/commits?per_page=1": [
                {"sha": "abc123", "commit": {"committer": {"date": "2026-12-30T00:00:00Z"}}}
            ],
            "https://api.test/repos/example/project/releases/latest": {"tag_name": "v1.0.0", "published_at": "2026-12-29T00:00:00Z"},
            "https://api.test/repos/example/project/license": {"license": {"spdx_id": "MIT"}, "path": "LICENSE", "sha": "license-sha"},
            "https://api.test/repos/example/project/branches?per_page=100": [{"name": "main", "commit": {"sha": "abc123"}, "protected": True}],
        }

        def fake_fetch(url: str, **_: object):
            return responses[url]

        updated = collect_project(project, "https://api.test", None, 1.0, "2026-12-30T01:00:00Z", fetcher=fake_fetch)
        self.assertEqual(updated["activity"]["stars"], 12)
        self.assertEqual(updated["activity"]["head_commit"], "abc123")
        self.assertEqual(updated["activity"]["latest_release"], "v1.0.0")
        self.assertGreaterEqual(updated["activity"]["metadata_score"], 0)
        self.assertLessEqual(updated["activity"]["metadata_score"], 100)
        self.assertEqual(updated["license_observed_spdx"], "MIT")
        self.assertEqual(updated["license_observed"]["sha"], "license-sha")
        self.assertEqual(updated["branch_snapshot"][0]["name"], "main")
        self.assertNotIn("Authorization", json.dumps(updated))

    def test_collector_records_partial_failures(self) -> None:
        project = {"repo": "example/project", "activity": {"grade": "B"}}
        calls = Mock(side_effect=RuntimeError("network unavailable"))
        updated = collect_project(project, "https://api.test", None, 1.0, "2026-12-30T01:00:00Z", fetcher=calls)
        self.assertEqual(updated["collection"]["status"], "partial")
        self.assertEqual(len(updated["collection"]["errors"]), 5)

    def test_component_collector_uses_the_same_public_metadata_contract(self) -> None:
        component = {
            "id": "manager",
            "name": "Manager",
            "repo": "example/manager",
            "license": {"spdx": "MIT", "status": "pending"},
            "tracking_state": "source_found",
        }
        responses = {
            "https://api.test/repos/example/manager": {
                "stargazers_count": 8,
                "forks_count": 2,
                "open_issues_count": 1,
                "pushed_at": "2026-12-30T00:00:00Z",
                "default_branch": "main",
                "license": {"spdx_id": "MIT"},
            },
            "https://api.test/repos/example/manager/commits?per_page=1": [
                {"sha": "def456", "commit": {"committer": {"date": "2026-12-30T00:00:00Z"}}}
            ],
            "https://api.test/repos/example/manager/releases/latest": {"tag_name": "v2.0.0", "published_at": "2026-12-29T00:00:00Z"},
            "https://api.test/repos/example/manager/license": {"license": {"spdx_id": "MIT"}, "path": "LICENSE", "sha": "manager-license"},
            "https://api.test/repos/example/manager/branches?per_page=100": [{"name": "main", "commit": {"sha": "def456"}, "protected": False}],
        }

        def fake_fetch(url: str, **_: object):
            return responses[url]

        updated = collect_component(component, "https://api.test", None, 1.0, "2026-12-30T01:00:00Z", fetcher=fake_fetch)
        self.assertEqual(updated["activity"]["head_commit"], "def456")
        self.assertEqual(updated["license_observed"]["sha"], "manager-license")
        self.assertEqual(updated["collection"]["status"], "ok")
        self.assertNotIn("refresh_token", json.dumps(updated))

    def test_collector_caches_shared_repository_requests(self) -> None:
        calls = []

        def fake_fetch(url: str, **_: object):
            calls.append(url)
            return {"url": url}

        fetch = cached_fetcher(fake_fetch)
        self.assertEqual(fetch("https://api.test/repos/example/shared"), fetch("https://api.test/repos/example/shared"))
        self.assertEqual(calls, ["https://api.test/repos/example/shared"])

    def test_lineage_fills_fork_parent_and_reviews_member_license(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            ledger = Path(directory)
            (ledger / "projects.json").write_text(json.dumps({"projects": [{
                "id": "root", "repo": "example/root", "license": {"spdx": "MIT"}
            }]}), encoding="utf-8")
            (ledger / "families.json").write_text(json.dumps({"families": [{
                "id": "root", "root_project_id": "root", "members": ["example/member"]
            }]}), encoding="utf-8")

            responses = {
                "https://api.test/repos/example/root": {
                    "full_name": "example/root", "fork": False, "forks_count": 1,
                    "license": {"spdx_id": "MIT"}
                },
                "https://api.test/repos/example/root/forks?per_page=100&sort=stargazers": [{
                    "full_name": "someone/root", "fork": True, "license": {"spdx_id": "MIT"}
                }],
                "https://api.test/repos/example/member": {
                    "full_name": "example/member", "fork": False, "license": {"spdx_id": "AGPL-3.0"}
                },
            }

            def fake_fetch(url: str, **_: object):
                return responses[url]

            output = collect_lineage(ledger, "https://api.test", None, 1.0, "2026-12-30T01:00:00Z", fetcher=fake_fetch)
            fork = output["families"][0]["top_forks"][0]
            member = output["families"][0]["known_members"][0]
            self.assertEqual(fork["parent_full_name"], "example/root")
            self.assertEqual(fork["source_full_name"], "example/root")
            self.assertEqual(fork["license_review"]["status"], "match")
            self.assertEqual(member["license_review"]["status"], "mismatch")

    def test_lineage_preserves_manual_relationship_records(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            ledger = Path(directory)
            (ledger / "projects.json").write_text(json.dumps({"projects": [{
                "id": "root", "repo": "example/root", "license": {"spdx": "MIT"}
            }]}), encoding="utf-8")
            (ledger / "families.json").write_text(json.dumps({"families": [{
                "id": "root", "root_project_id": "root", "members": []
            }]}), encoding="utf-8")
            manual = [{
                "id": "rel-manual", "relation_type": "references", "status": "pending",
                "from_repo": "example/root", "to_repo": "example/other", "notes": "retain me"
            }]
            (ledger / "lineage.json").write_text(json.dumps({"relationship_records": manual}), encoding="utf-8")

            responses = {
                "https://api.test/repos/example/root": {
                    "full_name": "example/root", "fork": False, "forks_count": 0,
                    "license": {"spdx_id": "MIT"}
                },
                "https://api.test/repos/example/root/forks?per_page=100&sort=stargazers": [],
            }

            def fake_fetch(url: str, **_: object):
                return responses[url]

            output = collect_lineage(ledger, "https://api.test", None, 1.0, "2026-12-31T00:00:00Z", fetcher=fake_fetch)
            self.assertEqual(output["relationship_records"], manual)

    def test_lineage_surfaces_fetch_failure_for_fail_closed_write(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            ledger = Path(directory)
            (ledger / "projects.json").write_text(json.dumps({"projects": [{
                "id": "root", "repo": "example/root", "license": {"spdx": "MIT"}
            }]}), encoding="utf-8")
            (ledger / "families.json").write_text(json.dumps({"families": [{
                "id": "root", "root_project_id": "root", "members": []
            }]}), encoding="utf-8")

            def failed_fetch(url: str, **_: object):
                raise RuntimeError("rate limited")

            output = collect_lineage(ledger, "https://api.test", None, 1.0, "2026-12-30T01:00:00Z", fetcher=failed_fetch)
            family = output["families"][0]
            self.assertEqual(family["root_error"], "RuntimeError: rate limited")
            self.assertIn("forks: RuntimeError: rate limited", family["errors"])


if __name__ == "__main__":
    unittest.main()
