#!/usr/bin/env python3
"""Validate the AGY-Pool research ledgers without external dependencies."""

from __future__ import annotations

import json
import argparse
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
}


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
    print(f"OK projects={projects} families={families} branches={branches}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
