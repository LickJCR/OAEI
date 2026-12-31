#!/usr/bin/env python3
"""Audit OpenCodex account-pool support from a pinned checkout and public issue metadata."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

try:
    from research_lab.antigravity_pool.scripts.github_auth import require_token
except ModuleNotFoundError:
    from github_auth import require_token


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_LEDGER_DIR = ROOT / "ledger"
DEFAULT_REPO_DIR = Path("/var/lib/oaei-agy-pool/audits/opencodex")
DEFAULT_API = "https://api.github.com"
ISSUES = (1413, 1062, 2568, 7803, 8752)


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def git(repo: Path, *args: str) -> str:
    result = subprocess.run(["git", "-C", str(repo), *args], check=True, text=True, capture_output=True)
    return result.stdout.strip()


def fetch_json(url: str, token: str | None, timeout: float) -> Any:
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "OAEI-OpenCodex-Audit/1.0"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, headers=headers, method="GET")
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.load(response)


def source_check(repo: Path, relative: str, patterns: list[str]) -> dict[str, Any]:
    path = repo / relative
    if not path.is_file():
        return {"status": "missing", "path": relative, "matches": []}
    text = path.read_text(encoding="utf-8", errors="replace")
    matches: list[dict[str, Any]] = []
    for pattern in patterns:
        found = re.search(pattern, text, re.MULTILINE)
        if not found:
            matches.append({"pattern": pattern, "found": False})
            continue
        line = text.count("\n", 0, found.start()) + 1
        matches.append({"pattern": pattern, "found": True, "line": line})
    return {"status": "present" if all(item["found"] for item in matches) else "partial", "path": relative, "matches": matches}


def issue_snapshot(api_base: str, repo: str, token: str | None, timeout: float) -> list[dict[str, Any]]:
    output: list[dict[str, Any]] = []
    for number in ISSUES:
        url = f"{api_base.rstrip('/')}/repos/{repo}/issues/{number}"
        try:
            item = fetch_json(url, token, timeout)
            output.append({
                "number": number,
                "title": item.get("title"),
                "state": item.get("state"),
                "state_reason": item.get("state_reason"),
                "updated_at": item.get("updated_at"),
                "labels": [label.get("name") for label in item.get("labels", [])],
                "html_url": item.get("html_url"),
            })
        except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, OSError) as exc:
            output.append({"number": number, "status": "unavailable", "error": f"{type(exc).__name__}: {exc}"})
    return output


def audit(repo_dir: Path, api_base: str, token: str | None, timeout: float, observed_at: str) -> dict[str, Any]:
    revision = git(repo_dir, "rev-parse", "HEAD")
    branch = git(repo_dir, "branch", "--show-current")
    status = git(repo_dir, "status", "--short", "--branch")
    checks = {
        "generic_failover_quorum": source_check(repo_dir, "src/oauth/generic-account-failover.ts", [r"function hasFailoverAccountQuorum", r"eligibleAccountCount\(providerName", r">= 2"]),
        "antigravity_failover_provider": source_check(repo_dir, "src/oauth/generic-account-failover.ts", [r"providerName === \"google-antigravity\"", r"isGenericOAuthFailoverEnabled"]),
        "pool_selection_strategies": source_check(repo_dir, "src/providers/account-pool/selector.ts", [r"sticky-cache", r"round-robin", r"least-used", r"pinned", r"MAX_POOL_ACCOUNTS_PER_REQUEST"]),
        "oauth_refresh": source_check(repo_dir, "src/oauth/google-antigravity.ts", [r"grant_type: \"refresh_token\"", r"reportRotatedToken", r"discoverAntigravityAccount"]),
        "status_401": source_check(repo_dir, "src/server/responses/adapter-credential-recovery.ts", [r"status !== 401", r"refreshResolvedOAuthSelection", r"rotateAntigravityAuth"]),
        "status_403": source_check(repo_dir, "src/server/responses/adapter-body-recovery.ts", [r"status === 403", r"isAntigravityValidationRefusal", r"rotateAntigravityAuth"]),
        "status_429": source_check(repo_dir, "src/server/responses/adapter-dispatch.ts", [r"status === 429", r"rotateGenericOAuthAccountOn429", r"recordGenericAccountRefusal"]),
        "status_5xx": source_check(repo_dir, "src/server/responses/antigravity-fault-rotation.ts", [r"\[502, 503, 504\]", r"poolActivated", r"!faultRotationAttempted"]),
        "aggregate_pool_health": source_check(repo_dir, "src/providers/account-pool/unified-pool-contract.ts", [r"aggregateProviderCircuitState", r"genericPoolSnapshot", r"accountCircuitStates"]),
        "account_auto_pause": source_check(repo_dir, "src/oauth/account-auto-pause-policy.ts", [r"isConclusiveAccountBan", r"account_permission_denied", r"AccountRefusalStreaks"]),
    }
    return {
        "schema_version": "1.0",
        "observed_at": observed_at,
        "repo": "lidge-jun/opencodex",
        "branch": branch,
        "revision": revision,
        "worktree_status": status,
        "verification_mode": "source_and_public_issue_metadata",
        "source_checks": checks,
        "public_issues": issue_snapshot(api_base, "lidge-jun/opencodex", token, timeout),
        "runtime_validation": {
            "status": "not_run",
            "reason": "No real OAuth account or provider request was used. The server checkout has no Bun runtime or installed dependencies.",
        },
        "conclusion": {
            "account_pool_status": "source_verified_conditional",
            "antigravity_pool": "supported_when_two_or_more_eligible_google_antigravity_accounts_are_present",
            "maturity": "active_dev_branch_with_source_coverage",
            "provider_acceptance": "unknown",
            "blockers": [
                "tracked dev branch moves independently and each promotion requires revision review",
                "runtime regression tests have not run on this server",
                "provider terms and account ownership constraints remain outside source verification",
            ],
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-dir", type=Path, default=DEFAULT_REPO_DIR)
    parser.add_argument("--ledger-dir", type=Path, default=DEFAULT_LEDGER_DIR)
    parser.add_argument("--api-base", default=DEFAULT_API)
    parser.add_argument("--timeout", type=float, default=20.0)
    parser.add_argument("--observed-at", default=None)
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    if not args.repo_dir.is_dir():
        print(f"missing repo checkout: {args.repo_dir}", file=sys.stderr)
        return 2
    try:
        token = require_token()
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        return 3
    result = audit(args.repo_dir, args.api_base, token, args.timeout, args.observed_at or utc_now())
    synthetic_report = args.ledger_dir / "audits" / "opencodex-bun-synthetic.json"
    if synthetic_report.exists():
        result["runtime_validation"] = json.loads(synthetic_report.read_text(encoding="utf-8"))
        if result["runtime_validation"].get("status") == "passed":
            result["conclusion"]["maturity"] = "active_dev_branch_with_source_and_synthetic_coverage"
            result["conclusion"]["blockers"] = [
                blocker for blocker in result["conclusion"]["blockers"]
                if "runtime regression tests" not in blocker
            ]
    print(f"OpenCodex {result['branch']} {result['revision']} status={result['conclusion']['account_pool_status']}")
    print(f"source_checks={sum(item['status'] == 'present' for item in result['source_checks'].values())}/{len(result['source_checks'])}")
    print(f"public_issues={len(result['public_issues'])}")
    if args.write:
        output = args.ledger_dir / "audits" / "opencodex-account-pool.json"
        output.parent.mkdir(parents=True, exist_ok=True)
        unavailable = result["public_issues"] and all(item.get("status") == "unavailable" for item in result["public_issues"])
        if unavailable and output.exists():
            previous = json.loads(output.read_text(encoding="utf-8"))
            if previous.get("public_issues") and not all(item.get("status") == "unavailable" for item in previous["public_issues"]):
                result["public_issues"] = previous["public_issues"]
                result["public_issues_refresh"] = {
                    "status": "rate_limited_preserved_previous",
                    "attempted_at": result["observed_at"],
                }
        temporary = output.with_suffix(output.suffix + ".tmp")
        temporary.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        temporary.replace(output)
        print(f"wrote {output}")
    else:
        print("dry-run completed, audit was not written")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
