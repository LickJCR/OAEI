#!/usr/bin/env python3
"""Run OpenCodex's local Bun account-pool regression suite without provider credentials."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_LEDGER_DIR = ROOT / "ledger"
DEFAULT_REPO_DIR = Path("/var/lib/oaei-agy-pool/audits/opencodex")
DEFAULT_BUN = Path("/opt/oaei-agy-pool/runtime/bun/bin/bun")
TEST_FILES = [
    "tests/providers/provider-account-pool-selector.test.ts",
    "tests/oauth/generic-oauth-failover.test.ts",
    "tests/adapters/google/google-antigravity-oauth.test.ts",
    "tests/adapters/google/antigravity-refusal.test.ts",
    "tests/server/server-google-antigravity-oauth-401-replay.test.ts",
    "tests/server/server-google-antigravity-oauth-429-budget.test.ts",
]


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def command_output(command: list[str], cwd: Path, env: dict[str, str]) -> str:
    return subprocess.run(command, cwd=cwd, env=env, check=True, text=True, capture_output=True).stdout.strip()


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, text=True, capture_output=True).stdout.strip()


def parse_summary(output: str) -> dict[str, int | None]:
    passed = re.search(r"^\s*(\d+) pass\s*$", output, re.MULTILINE)
    failed = re.search(r"^\s*(\d+) fail\s*$", output, re.MULTILINE)
    ran = re.search(r"Ran (\d+) tests across (\d+) files\.", output)
    return {
        "pass_count": int(passed.group(1)) if passed else None,
        "fail_count": int(failed.group(1)) if failed else None,
        "test_count": int(ran.group(1)) if ran else None,
        "file_count": int(ran.group(2)) if ran else None,
    }


def run_suite(repo_dir: Path, bun: Path, observed_at: str) -> dict[str, Any]:
    env = os.environ.copy()
    env["HOME"] = env.get("HOME", "/var/lib/oaei-agy-pool/home")
    env["NO_COLOR"] = "1"
    env["OAEI_SYNTHETIC_MODE"] = "1"
    for key in ("GITHUB_TOKEN", "GOOGLE_ANTIGRAVITY_CLIENT_ID", "GOOGLE_ANTIGRAVITY_CLIENT_SECRET", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
        env.pop(key, None)
    version = command_output([str(bun), "--version"], repo_dir, env)
    command = [str(bun), "test", *TEST_FILES]
    started = time.monotonic()
    completed = subprocess.run(command, cwd=repo_dir, env=env, text=True, capture_output=True)
    duration_ms = round((time.monotonic() - started) * 1000)
    output = (completed.stdout or "") + (completed.stderr or "")
    summary = parse_summary(output)
    return {
        "schema_version": "1.0",
        "observed_at": observed_at,
        "repo": "lidge-jun/opencodex",
        "revision": git(repo_dir, "rev-parse", "HEAD"),
        "bun_version": version,
        "status": "passed" if completed.returncode == 0 else "failed",
        "test_files": TEST_FILES,
        "network_policy": "mock_only_no_provider_credentials_no_proxy_environment",
        "duration_ms": duration_ms,
        **summary,
        "log_sha256": hashlib.sha256(output.encode("utf-8", errors="replace")).hexdigest(),
        "exit_code": completed.returncode,
    }


def write_atomic(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-dir", type=Path, default=DEFAULT_REPO_DIR)
    parser.add_argument("--bun", type=Path, default=DEFAULT_BUN)
    parser.add_argument("--ledger-dir", type=Path, default=DEFAULT_LEDGER_DIR)
    parser.add_argument("--observed-at", default=None)
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    if not args.repo_dir.is_dir() or not args.bun.is_file():
        print(f"missing repo or Bun runtime repo={args.repo_dir} bun={args.bun}", file=sys.stderr)
        return 2
    result = run_suite(args.repo_dir, args.bun, args.observed_at or utc_now())
    print(f"OpenCodex Bun {result['bun_version']} revision={result['revision']} status={result['status']}")
    print(f"tests={result.get('test_count')} pass={result.get('pass_count')} fail={result.get('fail_count')} files={result.get('file_count')}")
    if args.write:
        output = args.ledger_dir / "audits" / "opencodex-bun-synthetic.json"
        write_atomic(output, result)
        print(f"wrote {output}")
    else:
        print("dry-run completed, synthetic report was not written")
    return 0 if result["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
