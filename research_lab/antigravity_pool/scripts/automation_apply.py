#!/usr/bin/env python3
"""Apply one reviewed OAEI update plan through the existing atomic synchroniser."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any


DEFAULT_PLAN = Path("/var/lib/oaei-agy-pool/deploy/update-plan.json")
DEFAULT_ACTIVE_STATE = Path("/var/lib/oaei-agy-pool/deploy/active.json")


def read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def validate_approval(plan: dict[str, Any], active: dict[str, Any], approved_revision: str) -> list[str]:
    errors: list[str] = []
    if plan.get("status") != "update_available":
        errors.append(f"plan status is {plan.get('status')}, expected update_available")
    update = plan.get("update_plan") or {}
    if not re.fullmatch("[0-9a-f]{40}", approved_revision):
        errors.append("approval requires the complete Git revision")
    if update.get("to_revision") != approved_revision:
        errors.append("approved revision does not match the plan target")
    if update.get("from_revision") != active.get("active_revision"):
        errors.append("active revision changed since the plan was generated")
    if not update.get("from_revision") or update.get("from_revision") == approved_revision:
        errors.append("plan must start at a known, distinct revision")
    if update.get("requires_explicit_approval") is not True or update.get("auto_apply", False):
        errors.append("plan does not require explicit approval")
    return errors


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", type=Path, default=DEFAULT_PLAN)
    parser.add_argument("--active-state", type=Path, default=DEFAULT_ACTIVE_STATE)
    parser.add_argument("--approve-revision", required=True)
    parser.add_argument("--execute", action="store_true", help="start the validated synchroniser")
    parser.add_argument("--sync-unit", default="oaei-agy-pool-sync.service")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        plan = read_json(args.plan)
        active = read_json(args.active_state)
    except (OSError, json.JSONDecodeError) as exc:
        print(f"cannot read update state: {exc}", file=sys.stderr)
        return 2
    errors = validate_approval(plan, active, args.approve_revision)
    if errors:
        for error in errors:
            print(f"BLOCKED {error}", file=sys.stderr)
        return 2
    print(f"approved plan {args.approve_revision}")
    if not args.execute:
        print("dry-run only; add --execute to start the validated synchroniser")
        return 0
    try:
        target = DEFAULT_ACTIVE_STATE.with_name("apply-target.json")
        # Exclusive creation also rejects concurrent operator requests.
        with target.open("x", encoding="utf-8") as handle:
            json.dump({"from_revision": active["active_revision"], "to_revision": args.approve_revision}, handle)
        try:
            subprocess.run(["systemctl", "start", args.sync_unit], check=True, text=True)
            active_after = read_json(args.active_state)
        finally:
            target.unlink(missing_ok=True)
    except (OSError, subprocess.CalledProcessError, json.JSONDecodeError) as exc:
        print(f"apply failed and rollback remains under the sync service: {exc}", file=sys.stderr)
        return 1
    if active_after.get("active_revision") != args.approve_revision:
        print("apply completed without reaching the approved revision", file=sys.stderr)
        return 1
    print(f"applied {args.approve_revision}")
    # Refresh the read-only portal immediately. A watch failure must not
    # misreport a completed release as a failed deployment.
    try:
        subprocess.run(["systemctl", "start", "oaei-agy-pool-source-watch.service"], check=True, text=True)
    except (OSError, subprocess.CalledProcessError) as exc:
        print(f"release active, portal refresh pending: {exc}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
