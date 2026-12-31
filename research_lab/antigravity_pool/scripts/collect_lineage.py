#!/usr/bin/env python3
"""Collect fork lineage and license review metadata for tracked families."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

try:
    from research_lab.antigravity_pool.scripts.github_auth import require_token
except ModuleNotFoundError:
    from github_auth import require_token


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_LEDGER_DIR = ROOT / "ledger"
DEFAULT_API = "https://api.github.com"


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def fetch_json(url: str, token: str | None = None, timeout: float = 20.0) -> Any:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "OAEI-AGY-Pool-Lineage/1.0",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, headers=headers, method="GET")
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.load(response)


def safe_fetch(url: str, token: str | None, timeout: float, fetcher: Callable[..., Any]) -> tuple[Any | None, str | None]:
    try:
        return fetcher(url, token=token, timeout=timeout), None
    except urllib.error.HTTPError as exc:
        return None, f"HTTP {exc.code}"
    except (urllib.error.URLError, TimeoutError, OSError, RuntimeError) as exc:
        return None, f"{type(exc).__name__}: {exc}"


def normalize_spdx(value: str | None) -> str | None:
    if not value:
        return None
    aliases = {
        "LGPL-3.0": "LGPL-3.0",
        "LGPL-3.0-only": "LGPL-3.0",
        "LGPL-3.0-or-later": "LGPL-3.0",
        "GPL-3.0": "GPL-3.0",
        "GPL-3.0-only": "GPL-3.0",
        "GPL-3.0-or-later": "GPL-3.0",
    }
    return aliases.get(value, value)


def compact_repo_metadata(meta: dict[str, Any], fallback_parent: str | None = None) -> dict[str, Any]:
    license_doc = meta.get("license") or {}
    parent = meta.get("parent") or {}
    source = meta.get("source") or {}
    parent_full_name = parent.get("full_name") or (fallback_parent if meta.get("fork") else None)
    source_full_name = source.get("full_name") or (fallback_parent if meta.get("fork") else None)
    return {
        "full_name": meta.get("full_name"),
        "html_url": meta.get("html_url"),
        "fork": bool(meta.get("fork")),
        "parent_full_name": parent_full_name,
        "source_full_name": source_full_name,
        "default_branch": meta.get("default_branch"),
        "license_spdx": license_doc.get("spdx_id"),
        "stars": meta.get("stargazers_count"),
        "forks": meta.get("forks_count"),
        "open_issues": meta.get("open_issues_count"),
        "archived": bool(meta.get("archived")),
        "disabled": bool(meta.get("disabled")),
        "pushed_at": meta.get("pushed_at"),
        "updated_at": meta.get("updated_at"),
    }


def review_license(manual_spdx: str | None, observed_spdx: str | None) -> dict[str, Any]:
    manual = normalize_spdx(manual_spdx)
    observed = normalize_spdx(observed_spdx)
    if manual and observed and manual == observed:
        status = "match"
    elif manual and observed:
        status = "mismatch"
    elif manual and not observed:
        status = "observed_missing"
    else:
        status = "manual_pending"
    return {"manual_spdx": manual_spdx, "observed_spdx": observed_spdx, "status": status}


def collect_lineage(
    ledger_dir: Path,
    api_base: str,
    token: str | None,
    timeout: float,
    observed_at: str,
    fetcher: Callable[..., Any] = fetch_json,
) -> dict[str, Any]:
    projects_doc = json.loads((ledger_dir / "projects.json").read_text(encoding="utf-8"))
    families_doc = json.loads((ledger_dir / "families.json").read_text(encoding="utf-8"))
    existing_lineage_path = ledger_dir / "lineage.json"
    existing_lineage = json.loads(existing_lineage_path.read_text(encoding="utf-8")) if existing_lineage_path.is_file() else {}
    projects = {project["id"]: project for project in projects_doc["projects"]}
    # relationship_records are manually reviewed research relations. They are
    # intentionally carried through every collector rewrite so a fresh GitHub
    # fork snapshot cannot erase source-lineage and pending identity evidence.
    relationship_records = existing_lineage.get("relationship_records", [])
    if not isinstance(relationship_records, list):
        relationship_records = []
    output: dict[str, Any] = {
        "schema_version": "1.0",
        "observed_at": observed_at,
        "families": [],
        "relationship_records": relationship_records,
    }
    base = api_base.rstrip("/")
    for family in families_doc["families"]:
        family_id = family["id"]
        root_project = projects[family["root_project_id"]]
        root_repo = root_project["repo"]
        manual_license = root_project.get("license", {}).get("spdx")
        encoded_root = urllib.parse.quote(root_repo, safe="/")
        root_meta, root_error = safe_fetch(f"{base}/repos/{encoded_root}", token, timeout, fetcher)
        forks, forks_error = safe_fetch(f"{base}/repos/{encoded_root}/forks?per_page=100&sort=stargazers", token, timeout, fetcher)
        family_output: dict[str, Any] = {
            "family_id": family_id,
            "root_repo": root_repo,
            "root": compact_repo_metadata(root_meta) if isinstance(root_meta, dict) else None,
            "root_error": root_error,
            "fork_count_observed": len(forks) if isinstance(forks, list) else None,
            "fork_count_total_reported": (root_meta.get("forks_count") if isinstance(root_meta, dict) else None),
            "fork_api_page_size": 100,
            "top_forks": [],
            "known_members": [],
            "errors": [],
        }
        if forks_error and forks_error != "HTTP 404":
            family_output["errors"].append(f"forks: {forks_error}")
        if isinstance(forks, list):
            for item in forks:
                compact = compact_repo_metadata(item, fallback_parent=root_repo)
                compact["license_review"] = review_license(manual_license, compact.get("license_spdx"))
                family_output["top_forks"].append(compact)
        for member in family.get("members", []):
            if "/" not in member:
                family_output["known_members"].append({"member": member, "status": "logical_alias"})
                continue
            encoded_member = urllib.parse.quote(member, safe="/")
            member_meta, member_error = safe_fetch(f"{base}/repos/{encoded_member}", token, timeout, fetcher)
            if isinstance(member_meta, dict):
                compact = compact_repo_metadata(member_meta)
                compact["member"] = member
                compact["license_review"] = review_license(manual_license, compact.get("license_spdx"))
                family_output["known_members"].append(compact)
            else:
                family_output["known_members"].append({"member": member, "status": "unresolved", "error": member_error})
        observed_license = family_output.get("root", {}).get("license_spdx") if family_output.get("root") else None
        family_output["root_license_review"] = review_license(manual_license, observed_license)
        output["families"].append(family_output)
    return output


def write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def reconcile_taxonomy(ledger_dir: Path, observed_at: str) -> None:
    """Refresh the canonical three-layer taxonomy after lineage write."""
    command = [
        sys.executable,
        str(Path(__file__).with_name("sync_taxonomy.py")),
        "--ledger-dir",
        str(ledger_dir),
        "--write",
        "--observed-at",
        observed_at,
    ]
    publish_path = os.environ.get("OAEI_TAXONOMY_PUBLISH_PATH")
    if publish_path:
        command.extend(["--publish-path", publish_path])
    subprocess.run(command, check=True, text=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ledger-dir", type=Path, default=DEFAULT_LEDGER_DIR)
    parser.add_argument("--api-base", default=DEFAULT_API)
    parser.add_argument("--timeout", type=float, default=20.0)
    parser.add_argument("--observed-at", default=None)
    parser.add_argument("--write", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    if args.write and args.dry_run:
        print("--write and --dry-run are mutually exclusive", file=sys.stderr)
        return 2
    try:
        token = require_token()
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        return 3
    observed_at = args.observed_at or utc_now()
    result = collect_lineage(args.ledger_dir, args.api_base, token, args.timeout, observed_at)
    for family in result["families"]:
        root = family.get("root") or {}
        print(f"{family['family_id']} root={family['root_repo']} fork={root.get('fork')} top_forks={len(family.get('top_forks', []))} license={family.get('root_license_review', {}).get('status')}")
    failed = [
        family for family in result["families"]
        if family.get("root_error") or family.get("errors") or family.get("fork_count_observed") is None
    ]
    if failed:
        print(f"refusing partial lineage write: {len(failed)} family queries failed", file=sys.stderr)
        for family in failed:
            print(f"  {family['family_id']}: root_error={family.get('root_error')} errors={family.get('errors')}", file=sys.stderr)
        return 1
    if args.write:
        output_path = args.ledger_dir / "lineage.json"
        write_json_atomic(output_path, result)
        print(f"wrote {output_path}")
        reconcile_taxonomy(args.ledger_dir, observed_at)
        print(f"reconciled {args.ledger_dir / 'research-taxonomy.json'}")
    else:
        print("dry-run completed, lineage ledger was not written")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
