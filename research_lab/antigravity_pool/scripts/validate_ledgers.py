#!/usr/bin/env python3
"""Validate the AGY-Pool research ledgers without external dependencies."""

from __future__ import annotations

import json
import argparse
import re
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
LEDGER = ROOT / "ledger"
PROJECTS = LEDGER / "projects.json"
FAMILIES = LEDGER / "families.json"
BRANCHES = LEDGER / "branches.json"

ALLOWED_ARTIFACT_KINDS = {
    "upstream_root", "hot_fork", "derived_reimplementation", "plugin", "control_plane",
    "frontend", "profile_manager", "official_cli_relay", "historical", "excluded",
}
ALLOWED_PROVIDER_STATES = {"unknown", "technically_passed", "provider_accepted", "rejected"}
ALLOWED_TRACKING_STATES = {
    "discovered", "source_audited", "source_and_synthetic_audited", "branch_audit_pending_pin", "source_audit_pending_deeper_pin",
    "sandbox_passed", "capability_adopted", "production_candidate", "provider_accepted", "business_complete",
    "source_found", "runtime_verified", "compatibility_pending", "lineage_pending", "maintenance_hold",
}
ALLOWED_COMBINATION_DEPLOYMENT_STATES = {"deployed", "candidate", "hold", "deferred"}
ALLOWED_COMBINATION_RISK_TIERS = {"R1", "R2", "R3", "R4", "R5"}
ALLOWED_AUTOMATION_MODES = {"automatic", "prepare_only", "manual", "disabled"}
ALLOWED_AUTOMATION_QUOTA_CLASSES = {"none", "low", "event_scoped", "guarded", "manual", "blocked"}


def read_json(path: Path) -> dict:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def credential_field_paths(value: object, path: str = "$") -> list[str]:
    """Return paths whose field names would hold credential material."""
    forbidden_names = {"access_token", "refresh_token", "client_secret", "cookie_value", "password_value"}
    found: list[str] = []
    if isinstance(value, dict):
        for key, child in value.items():
            child_path = f"{path}.{key}"
            if str(key).lower() in forbidden_names:
                found.append(child_path)
            found.extend(credential_field_paths(child, child_path))
    elif isinstance(value, list):
        for index, child in enumerate(value):
            found.extend(credential_field_paths(child, f"{path}[{index}]"))
    return found


def validate(ledger_dir: Path = LEDGER) -> list[str]:
    errors: list[str] = []
    projects_path = ledger_dir / "projects.json"
    families_path = ledger_dir / "families.json"
    branches_path = ledger_dir / "branches.json"
    projects = read_json(projects_path).get("projects")
    families = read_json(families_path).get("families")
    branches = read_json(branches_path).get("branches")
    if not isinstance(projects, list) or not projects:
        errors.append("projects.json must contain a non-empty projects list")
        return errors
    if not isinstance(families, list) or not families:
        errors.append("families.json must contain a non-empty families list")
    if not isinstance(branches, list) or not branches:
        errors.append("branches.json must contain a non-empty branches list")

    project_ids: set[str] = set()
    family_ids = {family.get("id") for family in families if isinstance(family, dict)}
    for project in projects:
        if not isinstance(project, dict):
            errors.append("each project must be an object")
            continue
        project_id = project.get("id") or "<unknown>"
        if project_id in project_ids:
            errors.append(f"duplicate project id: {project_id}")
        project_ids.add(project_id)
        for field in ("name", "repo", "repo_url", "family_id", "artifact_kind", "license", "activity", "risk", "maturity"):
            if field not in project:
                errors.append(f"{project_id} missing {field}")
        if project.get("family_id") not in family_ids:
            errors.append(f"{project_id} references unknown family {project.get('family_id')}")
        if project.get("artifact_kind") not in ALLOWED_ARTIFACT_KINDS:
            errors.append(f"{project_id} has invalid artifact_kind")
        license_doc = project.get("license", {})
        if license_doc.get("status") not in {"confirmed", "pending", "source_available", "unknown"}:
            errors.append(f"{project_id} has invalid license status")
        maturity = project.get("maturity", {})
        if maturity.get("provider_acceptance") not in ALLOWED_PROVIDER_STATES:
            errors.append(f"{project_id} has invalid provider_acceptance")
        if maturity.get("tracking_state") not in ALLOWED_TRACKING_STATES:
            errors.append(f"{project_id} has invalid tracking_state")
        if project.get("activity", {}).get("grade") not in {"S", "A+", "A", "A-", "B+", "B", "B-", "C+", "C"}:
            errors.append(f"{project_id} has invalid activity grade")
        if project.get("risk", {}).get("tier") not in {"R1", "R2", "R3", "R4", "R5"}:
            errors.append(f"{project_id} has invalid risk tier")
        for forbidden_path in credential_field_paths(project):
            errors.append(f"{project_id} contains forbidden credential material field {forbidden_path}")

    for family in families:
        family_id = family.get("id")
        if family.get("root_project_id") not in project_ids:
            errors.append(f"family {family_id} references unknown root project")
        if not family.get("members"):
            errors.append(f"family {family_id} must contain members")

    branch_ids: set[str] = set()
    for branch in branches:
        branch_id = branch.get("id")
        if branch_id in branch_ids:
            errors.append(f"duplicate branch id: {branch_id}")
        branch_ids.add(branch_id)
        if branch.get("project_id") not in project_ids:
            errors.append(f"branch {branch_id} references unknown project")

    components_path = ledger_dir / "components.json"
    combinations_path = ledger_dir / "combinations.json"
    overlays_path = ledger_dir / "overlays.json"
    if components_path.exists() or combinations_path.exists() or overlays_path.exists():
        if not components_path.exists():
            errors.append("components.json is required when combinations.json exists")
        if not combinations_path.exists():
            errors.append("combinations.json is required when components.json exists")
        if components_path.exists() and combinations_path.exists():
            components = read_json(components_path).get("components")
            combinations = read_json(combinations_path).get("combinations")
            if not isinstance(components, list) or not components:
                errors.append("components.json must contain a non-empty components list")
                components = []
            if not isinstance(combinations, list) or not combinations:
                errors.append("combinations.json must contain a non-empty combinations list")
                combinations = []

            component_ids: set[str] = set()
            for component in components:
                if not isinstance(component, dict):
                    errors.append("each component must be an object")
                    continue
                component_id = component.get("id") or "<unknown>"
                if component_id in component_ids:
                    errors.append(f"duplicate component id: {component_id}")
                component_ids.add(component_id)
                for field in ("name", "repo", "repo_url", "kind", "role", "license", "tracking_state"):
                    if field not in component:
                        errors.append(f"{component_id} missing {field}")
                if component.get("license", {}).get("status") not in {"confirmed", "pending", "source_available", "unknown"}:
                    errors.append(f"{component_id} has invalid license status")
                if component.get("tracking_state") not in ALLOWED_TRACKING_STATES:
                    errors.append(f"{component_id} has invalid tracking_state")
                for forbidden_path in credential_field_paths(component):
                    errors.append(f"{component_id} contains forbidden credential material field {forbidden_path}")

            combination_ids: set[str] = set()
            sequences: list[int] = []
            for combination in combinations:
                if not isinstance(combination, dict):
                    errors.append("each combination must be an object")
                    continue
                combination_id = combination.get("id") or "<unknown>"
                if combination_id in combination_ids:
                    errors.append(f"duplicate combination id: {combination_id}")
                combination_ids.add(combination_id)
                for field in ("sequence", "name", "core", "manager", "variants", "deployment_state", "tracking_state", "risk_tier"):
                    if field not in combination:
                        errors.append(f"{combination_id} missing {field}")
                sequence = combination.get("sequence")
                if not isinstance(sequence, int) or sequence < 1:
                    errors.append(f"{combination_id} has invalid sequence")
                else:
                    sequences.append(sequence)
                if combination.get("deployment_state") not in ALLOWED_COMBINATION_DEPLOYMENT_STATES:
                    errors.append(f"{combination_id} has invalid deployment_state")
                if combination.get("risk_tier") not in ALLOWED_COMBINATION_RISK_TIERS:
                    errors.append(f"{combination_id} has invalid risk_tier")
                if not isinstance(combination.get("core"), list) or not combination.get("core"):
                    errors.append(f"{combination_id} must have at least one core component")
                if not isinstance(combination.get("manager"), list) or not combination.get("manager"):
                    errors.append(f"{combination_id} must have at least one manager component")
                if not isinstance(combination.get("variants"), list) or not combination.get("variants"):
                    errors.append(f"{combination_id} must have at least one deployment variant")
                for field in ("core", "manager"):
                    for component_id in combination.get(field, []):
                        if component_id not in component_ids:
                            errors.append(f"{combination_id} references unknown component {component_id}")
                for variant in combination.get("variants", []):
                    if not isinstance(variant, dict) or not variant.get("id") or not variant.get("label"):
                        errors.append(f"{combination_id} has invalid deployment variant")
                    elif variant.get("status") not in ALLOWED_COMBINATION_DEPLOYMENT_STATES:
                        errors.append(f"{combination_id} variant {variant.get('id')} has invalid status")
                for forbidden_path in credential_field_paths(combination):
                    errors.append(f"{combination_id} contains forbidden credential material field {forbidden_path}")
            if len(combinations) != 6:
                errors.append(f"normalized combination batch must contain 6 records, found {len(combinations)}")
            if sorted(sequences) != list(range(1, len(sequences) + 1)):
                errors.append("combination sequence values must be contiguous and start at 1")

            if overlays_path.exists():
                overlays = read_json(overlays_path).get("overlays")
                if not isinstance(overlays, list) or not overlays:
                    errors.append("overlays.json must contain a non-empty overlays list")
                else:
                    combination_id_set = {item.get("id") for item in combinations if isinstance(item, dict)}
                    for overlay in overlays:
                        if not isinstance(overlay, dict):
                            errors.append("each overlay must be an object")
                            continue
                        overlay_id = overlay.get("id") or "<unknown>"
                        for field in ("id", "name", "component_id", "kind", "applies_to", "status"):
                            if field not in overlay:
                                errors.append(f"{overlay_id} missing {field}")
                        if overlay.get("component_id") not in component_ids:
                            errors.append(f"{overlay_id} references unknown component {overlay.get('component_id')}")
                        if overlay.get("status") not in ALLOWED_COMBINATION_DEPLOYMENT_STATES:
                            errors.append(f"{overlay_id} has invalid status")
                        for combination_id in overlay.get("applies_to", []):
                            if combination_id not in combination_id_set:
                                errors.append(f"{overlay_id} references unknown combination {combination_id}")
                        for forbidden_path in credential_field_paths(overlay):
                            errors.append(f"{overlay_id} contains forbidden credential material field {forbidden_path}")

    taxonomy_path = ledger_dir / "research-taxonomy.json"
    if taxonomy_path.exists():
        taxonomy = read_json(taxonomy_path)
        levels = taxonomy.get("levels")
        if not isinstance(levels, list) or not levels:
            errors.append("research-taxonomy.json must contain a non-empty levels list")
        else:
            level_ids = {level.get("id") for level in levels if isinstance(level, dict)}
            nodes_by_id: dict[str, dict] = {}
            node_level: dict[str, str] = {}
            for level in levels:
                if not isinstance(level, dict):
                    errors.append("each taxonomy level must be an object")
                    continue
                level_id = level.get("id")
                if level_id not in {"L1", "L2", "L3"}:
                    errors.append(f"invalid taxonomy level id: {level_id}")
                nodes = level.get("nodes")
                if not isinstance(nodes, list) or not nodes:
                    errors.append(f"taxonomy level {level_id} must contain a non-empty nodes list")
                    continue
                for node in nodes:
                    if not isinstance(node, dict):
                        errors.append(f"taxonomy level {level_id} contains a non-object node")
                        continue
                    node_id = node.get("id") or "<unknown>"
                    if node_id in nodes_by_id:
                        errors.append(f"duplicate taxonomy node id: {node_id}")
                    nodes_by_id[node_id] = node
                    node_level[node_id] = level_id
                    for field in ("id", "name", "status", "evidence", "runtime_effect"):
                        if field not in node:
                            errors.append(f"taxonomy node {node_id} missing {field}")
                    if level_id == "L1" and node.get("parent_id"):
                        errors.append(f"taxonomy L1 node {node_id} must not have parent_id")
                    if level_id in {"L2", "L3"} and not node.get("parent_id"):
                        errors.append(f"taxonomy {level_id} node {node_id} must have parent_id")
                    for forbidden_path in credential_field_paths(node):
                        errors.append(f"taxonomy node {node_id} contains forbidden credential material field {forbidden_path}")
            for node_id, node in nodes_by_id.items():
                level_id = node_level[node_id]
                parent_id = node.get("parent_id")
                if not parent_id:
                    continue
                if parent_id not in nodes_by_id:
                    errors.append(f"taxonomy node {node_id} references unknown parent {parent_id}")
                    continue
                expected_parent_level = {"L2": "L1", "L3": "L2"}.get(level_id)
                if expected_parent_level and node_level[parent_id] != expected_parent_level:
                    errors.append(f"taxonomy node {node_id} must point to {expected_parent_level}, found {node_level[parent_id]}")
            l1_ids = {node_id for node_id, level_id in node_level.items() if level_id == "L1"}
            l2_parent_ids = {
                node.get("parent_id")
                for node_id, node in nodes_by_id.items()
                if node_level[node_id] == "L2" and node.get("parent_id")
            }
            for l1_id in sorted(l1_ids - l2_parent_ids):
                errors.append(f"taxonomy L1 node {l1_id} must have an explicit native or managed L2 node")
            for pending in taxonomy.get("pending_nodes", []):
                if not isinstance(pending, dict):
                    errors.append("each pending taxonomy node must be an object")
                    continue
                pending_id = pending.get("id") or "<unknown>"
                parent_id = pending.get("parent_id")
                if parent_id not in nodes_by_id:
                    errors.append(f"pending taxonomy node {pending_id} references unknown parent {parent_id}")
                if pending.get("level") not in {"L1", "L2", "L3", "DISCOVERY"}:
                    errors.append(f"pending taxonomy node {pending_id} has invalid level")
        dynamic = taxonomy.get("dynamic_updates")
        if dynamic is not None:
            if not isinstance(dynamic, dict):
                errors.append("taxonomy dynamic_updates must be an object")
            else:
                for field in ("projects", "components", "branches", "lineage"):
                    if field in dynamic and not isinstance(dynamic[field], list):
                        errors.append(f"taxonomy dynamic_updates.{field} must be a list")

    test_groups_path = ledger_dir / "test-groups.json"
    if test_groups_path.exists():
        try:
            test_groups = read_json(test_groups_path)
        except (OSError, json.JSONDecodeError) as exc:
            errors.append(f"test-groups.json cannot be read: {exc}")
        else:
            groups = test_groups.get("groups")
            if test_groups.get("schema_version") != "1.0":
                errors.append("test-groups.json must use schema_version 1.0")
            if not isinstance(groups, list) or len(groups) != 16:
                errors.append("test-groups.json must contain exactly 16 groups")
                groups = groups if isinstance(groups, list) else []
            group_ids: set[str] = set()
            credential_slots: set[str] = set()
            ports: set[int] = set()
            codes: set[str] = set()
            core_codes: dict[str, str] = {}
            taxonomy_nodes: dict[str, dict] = {}
            taxonomy_levels: dict[str, str] = {}
            if taxonomy_path.exists():
                taxonomy = read_json(taxonomy_path)
                for level in taxonomy.get("levels", []):
                    if not isinstance(level, dict):
                        continue
                    for node in level.get("nodes", []):
                        if isinstance(node, dict) and node.get("id"):
                            taxonomy_nodes[node["id"]] = node
                            taxonomy_levels[node["id"]] = level.get("id")
            for group in groups:
                if not isinstance(group, dict):
                    errors.append("each test group must be an object")
                    continue
                group_id = group.get("group_id") or "<unknown>"
                if group_id in group_ids:
                    errors.append(f"duplicate test group id: {group_id}")
                group_ids.add(group_id)
                for field in ("group_id", "l1_id", "l1_name", "l2_id", "l2_name", "l3_variants", "credential_slot", "test_metrics", "readiness"):
                    if field not in group:
                        errors.append(f"test group {group_id} missing {field}")
                credential_slot = group.get("credential_slot")
                if credential_slot in credential_slots:
                    errors.append(f"duplicate credential slot: {credential_slot}")
                credential_slots.add(credential_slot)
                l1_id = group.get("l1_id")
                l2_id = group.get("l2_id")
                access = group.get("access")
                if not isinstance(access, dict):
                    errors.append(f"test group {group_id} missing access reservation")
                    access = {}
                seq, port = group.get("sequence"), access.get("port")
                if (type(seq) is not int or seq not in range(1, 17) or type(port) is not int
                        or port != 18500 + seq or port in ports):
                    errors.append(f"test group {group_id} has invalid or duplicate port")
                else:
                    ports.add(port)
                code = access.get("code")
                name = access.get("full_name")
                if not isinstance(code, str) or not re.fullmatch(r"AGY-(?!00)[0-9]{2}\.(?!00)[0-9]{2}", code) or code in codes:
                    errors.append(f"test group {group_id} has invalid or duplicate code")
                else:
                    codes.add(code)
                    core_code = code.split(".")[0]
                    if core_codes.setdefault(core_code, l1_id) != l1_id or list(core_codes.values()).count(l1_id) > 1:
                        errors.append(f"test group {group_id} has mismatched L1 code")
                if not isinstance(name, str) or not name.startswith(f"{code} · ") or " / " not in name:
                    errors.append(f"test group {group_id} missing L1/L2 display name")
                path = access.get("path")
                if not isinstance(path, str) or not re.fullmatch(r"/(?:[a-zA-Z0-9_-]+(?:\.html)?/?)?", path):
                    errors.append(f"test group {group_id} must use a local path without credentials")
                if taxonomy_levels.get(l1_id) != "L1":
                    errors.append(f"test group {group_id} references non-L1 node {l1_id}")
                if taxonomy_levels.get(l2_id) != "L2":
                    errors.append(f"test group {group_id} references non-L2 node {l2_id}")
                elif taxonomy_nodes[l2_id].get("parent_id") != l1_id:
                    errors.append(f"test group {group_id} has mismatched L1/L2 parent")
                metrics = group.get("test_metrics")
                if not isinstance(metrics, list) or not metrics:
                    errors.append(f"test group {group_id} must contain test_metrics")
                for variant in group.get("l3_variants", []):
                    if not isinstance(variant, dict):
                        errors.append(f"test group {group_id} contains a non-object L3 variant")
                        continue
                    variant_id = variant.get("id") or "<unknown>"
                    if taxonomy_levels.get(variant_id) != "L3":
                        errors.append(f"test group {group_id} references non-L3 variant {variant_id}")
                    elif taxonomy_nodes[variant_id].get("parent_id") != l2_id:
                        errors.append(f"test group {group_id} has mismatched L2/L3 parent for {variant_id}")
                for forbidden_path in credential_field_paths(group):
                    errors.append(f"test group {group_id} contains forbidden credential material field {forbidden_path}")
            variants = test_groups.get("deployment_variants")
            if not isinstance(variants, list) or len(variants) != 1 or not isinstance(variants[0], dict):
                errors.append("test-groups.json must declare the separate R3 deployment")
            else:
                variant = variants[0]
                parent = next((g for g in groups if isinstance(g, dict) and g.get("sequence") == 10), {})
                endpoint = variant.get("access")
                if (not parent or variant.get("parent_group_id") != parent.get("group_id")
                        or variant.get("l1_id") != parent.get("l1_id")
                        or variant.get("l2_id") != parent.get("l2_id")
                        or variant.get("sequence") != 17
                        or variant.get("group_id") != "test-omniroute-r3"
                        or variant["group_id"] in group_ids
                        or variant.get("credential_slot") != "credential-slot-017"
                        or variant["credential_slot"] in credential_slots
                        or not isinstance(endpoint, dict)
                        or endpoint.get("port") != 18517 or endpoint["port"] in ports
                        or endpoint.get("code") != "AGY-04.02" or endpoint["code"] in codes
                        or endpoint.get("path") != "/dashboard"
                        or endpoint.get("full_name") != "AGY-04.02 · OmniRoute / R3 修订版"):
                    errors.append("invalid OmniRoute revision reservation or parent")
                for forbidden_path in credential_field_paths(variant):
                    errors.append(f"deployment variant contains credential material field {forbidden_path}")
            l2_ids = {node_id for node_id, level in taxonomy_levels.items() if level == "L2"}
            group_l2_ids = {group.get("l2_id") for group in groups if isinstance(group, dict)}
            if l2_ids != group_l2_ids:
                errors.append("test-groups.json must cover every taxonomy L2 node exactly once")

    automation_path = ledger_dir / "automation-policy.json"
    if automation_path.exists():
        try:
            automation = read_json(automation_path)
        except (OSError, json.JSONDecodeError) as exc:
            errors.append(f"automation-policy.json cannot be read: {exc}")
        else:
            if automation.get("schema_version") != "1.0":
                errors.append("automation-policy.json must use schema_version 1.0")
            if not automation.get("policy_id"):
                errors.append("automation-policy.json must contain policy_id")
            jobs = automation.get("jobs")
            if not isinstance(jobs, list) or not jobs:
                errors.append("automation-policy.json must contain a non-empty jobs list")
            else:
                job_ids: set[str] = set()
                for job in jobs:
                    if not isinstance(job, dict):
                        errors.append("each automation job must be an object")
                        continue
                    job_id = job.get("id") or "<unknown>"
                    if job_id in job_ids:
                        errors.append(f"duplicate automation job id: {job_id}")
                    job_ids.add(job_id)
                    for field in ("id", "name", "category", "trigger", "network_required", "quota_class", "default_mode", "enabled", "approval_required", "action", "failure_action"):
                        if field not in job:
                            errors.append(f"automation job {job_id} missing {field}")
                    if job.get("default_mode") not in ALLOWED_AUTOMATION_MODES:
                        errors.append(f"automation job {job_id} has invalid default_mode")
                    if job.get("quota_class") not in ALLOWED_AUTOMATION_QUOTA_CLASSES:
                        errors.append(f"automation job {job_id} has invalid quota_class")
                    estimate = job.get("estimated_api_requests")
                    if estimate is not None and (not isinstance(estimate, int) or estimate < 0):
                        errors.append(f"automation job {job_id} has invalid estimated_api_requests")
                    if job.get("default_mode") == "disabled" and job.get("enabled"):
                        errors.append(f"automation job {job_id} cannot be enabled while default_mode is disabled")
                    for forbidden_path in credential_field_paths(job):
                        errors.append(f"automation job {job_id} contains forbidden credential material field {forbidden_path}")
    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ledger-dir", type=Path, default=LEDGER)
    args = parser.parse_args()
    errors = validate(args.ledger_dir)
    if errors:
        for error in errors:
            print(f"ERROR {error}", file=sys.stderr)
        return 1
    projects = len(read_json(args.ledger_dir / "projects.json")["projects"])
    families = len(read_json(args.ledger_dir / "families.json")["families"])
    branches = len(read_json(args.ledger_dir / "branches.json")["branches"])
    combinations_path = args.ledger_dir / "combinations.json"
    combinations = None
    if combinations_path.exists():
        combinations = len(read_json(combinations_path)["combinations"])
    suffix = f" combinations={combinations}" if combinations is not None else ""
    print(f"OK projects={projects} families={families} branches={branches}{suffix}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
