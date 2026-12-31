#!/usr/bin/env python3
"""Create a quota-aware, read-only maintenance plan for AGY-Pool.

The planner never calls GitHub and never mutates a ledger. It uses the current
ledgers plus ``automation-policy.json`` to produce an auditable plan. A later
operator-controlled apply step can consume that plan after explicit approval.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_LEDGER_DIR = ROOT / "ledger"
DEFAULT_POLICY = DEFAULT_LEDGER_DIR / "automation-policy.json"


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def current_inventory(ledger_dir: Path) -> dict[str, Any]:
    projects_doc = read_json(ledger_dir / "projects.json")
    components_doc = read_json(ledger_dir / "components.json")
    families_doc = read_json(ledger_dir / "families.json")
    projects = projects_doc.get("projects", [])
    components = components_doc.get("components", [])
    families = families_doc.get("families", [])
    unique_repos = {item.get("repo") for item in [*projects, *components] if item.get("repo")}
    member_repos = [
        member
        for family in families
        for member in family.get("members", [])
        if isinstance(member, str) and "/" in member
    ]
    return {
        "projects": len(projects),
        "components": len(components),
        "families": len(families),
        "unique_metadata_repositories": len(unique_repos),
        "known_lineage_members": len(member_repos),
    }


def estimate_requests(job_id: str, inventory: dict[str, Any]) -> int | None:
    if job_id == "github_auth_health":
        return 2
    if job_id in {"github_metadata_6h", "github_webhook_targeted_collector"}:
        return 5 if job_id.endswith("collector") else inventory["unique_metadata_repositories"] * 5
    if job_id == "lineage_weekly":
        return inventory["families"] * 2 + inventory["known_lineage_members"]
    if job_id == "opencodex_source_audit_weekly":
        return 5
    return 0


def build_plan(policy: dict[str, Any], inventory: dict[str, Any], job_id: str | None = None) -> dict[str, Any]:
    jobs = policy.get("jobs", [])
    selected = [job for job in jobs if job_id is None or job.get("id") == job_id]
    if job_id and not selected:
        raise ValueError(f"unknown automation job: {job_id}")
    rows: list[dict[str, Any]] = []
    for job in selected:
        requests = estimate_requests(job["id"], inventory)
        configured = job.get("estimated_api_requests")
        if configured is not None and requests is not None and configured != requests:
            estimate_status = "policy_estimate_stale"
        else:
            estimate_status = "matches_policy" if requests is not None else "unbounded"
        if job.get("default_mode") == "automatic" and job.get("enabled") and requests is not None:
            budget = policy.get("quota_guard", {}).get("internal_automatic_request_budget_per_run", 0)
            decision = "allow" if requests <= budget else "needs_approval"
        elif job.get("default_mode") == "automatic" and job.get("enabled"):
            decision = "needs_approval"
        elif job.get("default_mode") == "prepare_only":
            decision = "prepare_only"
        elif job.get("default_mode") == "manual":
            decision = "manual_approval"
        else:
            decision = "disabled"
        rows.append({
            "id": job["id"],
            "name": job["name"],
            "category": job.get("category"),
            "enabled": bool(job.get("enabled")),
            "default_mode": job.get("default_mode"),
            "quota_class": job.get("quota_class"),
            "approval_required": bool(job.get("approval_required")),
            "estimated_api_requests": requests,
            "policy_estimated_api_requests": configured,
            "estimate_status": estimate_status,
            "decision": decision,
            "trigger": job.get("trigger"),
            "action": job.get("action"),
            "failure_action": job.get("failure_action"),
        })
    return {
        "schema_version": "1.0",
        "plan_type": "read_only_maintenance_plan",
        "created_at": utc_now(),
        "policy_id": policy.get("policy_id"),
        "selected_job": job_id,
        "inventory": inventory,
        "quota_guard": policy.get("quota_guard", {}),
        "jobs": rows,
        "apply": {
            "allowed": False,
            "requires_explicit_operator_approval": True,
            "rollback_required": True,
            "note": "This artifact describes work. It does not execute network calls or change the running release.",
        },
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ledger-dir", type=Path, default=DEFAULT_LEDGER_DIR)
    parser.add_argument("--policy", type=Path, default=DEFAULT_POLICY)
    parser.add_argument("--job", default=None, help="plan one policy job instead of the full catalog")
    parser.add_argument("--output", type=Path, default=None, help="write JSON to this path")
    parser.add_argument("--json", action="store_true", help="print the full JSON plan")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        policy = read_json(args.policy)
        inventory = current_inventory(args.ledger_dir)
        plan = build_plan(policy, inventory, args.job)
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    serialized = json.dumps(plan, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(serialized, encoding="utf-8")
        print(f"wrote {args.output}")
    if args.json or not args.output:
        print(serialized, end="")
    else:
        print(f"planned {len(plan['jobs'])} jobs")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
