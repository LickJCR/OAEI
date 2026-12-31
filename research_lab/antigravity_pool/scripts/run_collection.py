#!/usr/bin/env python3
"""Run one validated GitHub metadata collection cycle."""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

try:
    from research_lab.antigravity_pool.scripts.automation_plan import DEFAULT_POLICY, build_plan, current_inventory, read_json
    from research_lab.antigravity_pool.scripts.github_auth import require_token
except ModuleNotFoundError:
    from automation_plan import DEFAULT_POLICY, build_plan, current_inventory, read_json
    from github_auth import require_token


SCRIPT_DIR = Path(__file__).resolve().parent
VALIDATOR = SCRIPT_DIR / "validate_ledgers.py"
COLLECTOR = SCRIPT_DIR / "collect_github.py"


def run(command: list[str]) -> None:
    subprocess.run(command, check=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ledger-dir", type=Path, default=SCRIPT_DIR.parents[1] / "ledger")
    parser.add_argument("--observed-at", default=None)
    args = parser.parse_args()
    try:
        require_token()
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        return 3
    ledger_dir = args.ledger_dir.resolve()
    project_ledger = ledger_dir / "projects.json"
    run([sys.executable, str(VALIDATOR), "--ledger-dir", str(ledger_dir)])
    plan = build_plan(read_json(DEFAULT_POLICY), current_inventory(ledger_dir), "github_metadata_6h")
    job = plan["jobs"][0]
    if job["decision"] != "allow":
        print(f"collector paused before network: {job['estimated_api_requests']} estimated requests, "
              f"decision={job['decision']}", file=sys.stderr)
        return 4
    components_ledger = ledger_dir / "components.json"
    collect_command = [
        sys.executable,
        str(COLLECTOR),
        "--ledger",
        str(project_ledger),
        "--components-ledger",
        str(components_ledger),
        "--write",
    ]
    if args.observed_at:
        collect_command.extend(["--observed-at", args.observed_at])
    run(collect_command)
    run([sys.executable, str(VALIDATOR), "--ledger-dir", str(ledger_dir)])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
