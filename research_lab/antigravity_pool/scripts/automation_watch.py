#!/usr/bin/env python3
"""Watch the OAEI source revision and write a non-mutating update plan.

The watcher uses ``git ls-remote`` only. It never changes the checkout, the
active release, Docker containers or the Caddy configuration. An operator can
review the resulting plan before starting the existing atomic synchroniser.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


DEFAULT_SOURCE_DIR = Path("/opt/oaei-agy-pool/source/OAEI")
DEFAULT_ACTIVE_STATE = Path("/var/lib/oaei-agy-pool/deploy/active.json")
DEFAULT_OUTPUT = Path("/var/lib/oaei-agy-pool/deploy/update-plan.json")
DEFAULT_PORTAL_OUTPUT = Path("/data/oaei-agy-pool/first-wave/portal/site/automation-status.json")


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def run_git_remote_revision(source_dir: Path, remote: str, branch: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(source_dir), "ls-remote", remote, f"refs/heads/{branch}"],
        check=True,
        text=True,
        capture_output=True,
        timeout=30,
    )
    line = result.stdout.strip().splitlines()[0] if result.stdout.strip() else ""
    revision = line.split()[0] if line else ""
    if len(revision) != 40 or any(character not in "0123456789abcdef" for character in revision.lower()):
        raise RuntimeError("git ls-remote returned no usable branch revision")
    return revision


def read_active_revision(path: Path) -> str | None:
    if not path.is_file():
        return None
    try:
        value = json.loads(path.read_text(encoding="utf-8")).get("active_revision")
    except (OSError, json.JSONDecodeError):
        return None
    return value if isinstance(value, str) and value else None


def build_status(
    source_revision: str | None,
    active_revision: str | None,
    *,
    checked_at: str,
    repository: str,
    branch: str,
    error: str | None = None,
) -> dict[str, Any]:
    if error:
        state = "unavailable"
    elif not active_revision:
        state = "active_revision_unknown"
    elif source_revision != active_revision:
        state = "update_available"
    else:
        state = "unchanged"
    plan: dict[str, Any] = {
        "job_id": "apply_update",
        "from_revision": active_revision,
        "to_revision": source_revision,
        "auto_apply": False,
        "requires_explicit_approval": True,
        "steps": [
            "review source diff and automation plan",
            "run validated OAEI release synchroniser",
            "health-check the webhook receiver and portal",
            "restore the previous release on failure",
        ],
    }
    return {
        "schema_version": "1.0",
        "status": state,
        "checked_at": checked_at,
        "repository": repository,
        "branch": branch,
        "source_revision": source_revision,
        "active_revision": active_revision,
        "error": error,
        "update_plan": plan,
    }


def write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.chmod(0o644)
    temporary.replace(path)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-dir", type=Path, default=DEFAULT_SOURCE_DIR)
    parser.add_argument("--active-state", type=Path, default=DEFAULT_ACTIVE_STATE)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--portal-output", type=Path, default=DEFAULT_PORTAL_OUTPUT)
    parser.add_argument("--remote", default="origin")
    parser.add_argument("--branch", default="main")
    parser.add_argument("--repository", default="https://github.com/LickJCR/OAEI.git")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    checked_at = utc_now()
    active_revision = read_active_revision(args.active_state)
    try:
        source_revision = run_git_remote_revision(args.source_dir, args.remote, args.branch)
        status = build_status(
            source_revision,
            active_revision,
            checked_at=checked_at,
            repository=args.repository,
            branch=args.branch,
        )
    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
        status = build_status(
            None,
            active_revision,
            checked_at=checked_at,
            repository=args.repository,
            branch=args.branch,
            error=f"{type(exc).__name__}: {exc}",
        )
    write_json_atomic(args.output, status)
    if args.portal_output:
        write_json_atomic(args.portal_output, status)
    print(
        f"source-watch status={status['status']} active={status.get('active_revision')} "
        f"source={status.get('source_revision')} at={checked_at}"
    )
    return 0 if status["status"] in {"unchanged", "update_available", "active_revision_unknown"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
