#!/usr/bin/env python3
"""Collect public GitHub metadata for project and component ledgers.

The collector is metadata-only. It does not clone repositories, read secrets,
or write credentials. Manual source-audit fields remain intact. Component
records use the same public-repository metadata contract as project records so
manager, plugin and monitor activity can be refreshed without changing the
combination topology ledger.
"""

from __future__ import annotations

import argparse
import json
import math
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
DEFAULT_LEDGER = ROOT / "ledger" / "projects.json"
DEFAULT_COMPONENT_LEDGER = ROOT / "ledger" / "components.json"
DEFAULT_API = "https://api.github.com"


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def activity_score(activity: dict[str, Any], observed_at: str) -> tuple[float | None, dict[str, float]]:
    """Compute a transparent metadata proxy score from 0 to 100.

    Source depth, tests, maintainer response and license review stay manual
    fields. This score only summarizes the public activity signals collected by
    this script and must not be treated as a quality or provider score.
    """
    pushed = activity.get("last_push_at")
    try:
        observed = datetime.fromisoformat(observed_at.replace("Z", "+00:00"))
        pushed_at = datetime.fromisoformat(str(pushed).replace("Z", "+00:00"))
        age_days = max(0.0, (observed - pushed_at).total_seconds() / 86400.0)
        recency = max(0.0, min(100.0, 100.0 * math.exp(-age_days / 90.0)))
    except (TypeError, ValueError):
        recency = 0.0
    stars = max(0, int(activity.get("stars") or 0))
    forks = max(0, int(activity.get("forks") or 0))
    community = max(0.0, min(100.0, 18.0 * math.log10(stars + 1) + 8.0 * math.log10(forks + 1)))
    release = 100.0 if activity.get("latest_release") else 35.0
    issues = activity.get("open_issues")
    issue_signal = 70.0 if issues is None else max(0.0, min(100.0, 100.0 - math.log10(max(0, int(issues)) + 1) * 18.0))
    components = {"recency": round(recency, 2), "community": round(community, 2), "release": round(release, 2), "issue_signal": round(issue_signal, 2)}
    score = round(recency * 0.45 + community * 0.20 + release * 0.20 + issue_signal * 0.15, 2)
    return score, components


def fetch_json(url: str, token: str | None = None, timeout: float = 20.0) -> Any:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "OAEI-AGY-Pool-Collector/1.0",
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


def collect_project(
    project: dict[str, Any],
    api_base: str,
    token: str | None,
    timeout: float,
    observed_at: str,
    fetcher: Callable[..., Any] = fetch_json,
) -> dict[str, Any]:
    repo = project["repo"]
    encoded_repo = urllib.parse.quote(repo, safe="/")
    base = api_base.rstrip("/")
    meta, meta_error = safe_fetch(f"{base}/repos/{encoded_repo}", token, timeout, fetcher)
    commits, commits_error = safe_fetch(f"{base}/repos/{encoded_repo}/commits?per_page=1", token, timeout, fetcher)
    release, release_error = safe_fetch(f"{base}/repos/{encoded_repo}/releases/latest", token, timeout, fetcher)
    license_file, license_error = safe_fetch(f"{base}/repos/{encoded_repo}/license", token, timeout, fetcher)
    branches, branches_error = safe_fetch(f"{base}/repos/{encoded_repo}/branches?per_page=100", token, timeout, fetcher)

    activity = dict(project.get("activity") or {})
    activity["observed_at"] = observed_at
    activity["source"] = "GitHub REST API"
    errors: list[str] = []
    if meta is not None:
        activity.update({
            "stars": meta.get("stargazers_count"),
            "forks": meta.get("forks_count"),
            "open_issues": meta.get("open_issues_count"),
            "last_push_at": meta.get("pushed_at"),
            "observed_default_branch": meta.get("default_branch"),
        })
        detected_license = (meta.get("license") or {}).get("spdx_id")
        if detected_license and detected_license != "NOASSERTION":
            project["license_observed_spdx"] = detected_license
    elif meta_error:
        errors.append(f"metadata: {meta_error}")

    if isinstance(commits, list) and commits:
        head = commits[0]
        activity["head_commit"] = head.get("sha")
        activity["head_commit_at"] = ((head.get("commit") or {}).get("committer") or {}).get("date")
    elif commits_error:
        errors.append(f"commits: {commits_error}")

    if isinstance(release, dict) and release.get("tag_name"):
        activity["latest_release"] = release.get("tag_name")
        activity["latest_release_at"] = release.get("published_at") or release.get("created_at")
    elif release_error and release_error != "HTTP 404":
        errors.append(f"release: {release_error}")

    if isinstance(license_file, dict):
        project["license_observed"] = {
            "spdx": (license_file.get("license") or {}).get("spdx_id"),
            "path": license_file.get("path"),
            "sha": license_file.get("sha"),
            "source": "GitHub license endpoint",
        }
    elif license_error and license_error != "HTTP 404":
        errors.append(f"license: {license_error}")
    else:
        project["license_observed"] = {"status": "missing", "source": "GitHub license endpoint"}

    if isinstance(branches, list):
        project["branch_snapshot"] = [
            {"name": branch.get("name"), "sha": (branch.get("commit") or {}).get("sha"), "protected": branch.get("protected")}
            for branch in branches
        ]
    elif branches_error:
        errors.append(f"branches: {branches_error}")

    score, components = activity_score(activity, observed_at)
    if score is not None:
        activity["metadata_score"] = score
        activity["metadata_score_components"] = components
        activity["metadata_score_note"] = "public metadata proxy only; source depth and tests remain manual"

    project["activity"] = activity
    collection = dict(project.get("collection") or {})
    collection["last_attempt_at"] = observed_at
    collection["errors"] = errors
    collection["status"] = "ok" if not errors else "partial"
    project["collection"] = collection
    return project


def collect_component(
    component: dict[str, Any],
    api_base: str,
    token: str | None,
    timeout: float,
    observed_at: str,
    fetcher: Callable[..., Any] = fetch_json,
) -> dict[str, Any]:
    """Refresh a manager, plugin, monitor or utility component.

    The component schema intentionally keeps source-audit and compatibility
    fields separate. Reusing the project metadata collector here only updates
    public activity and license evidence.
    """
    return collect_project(component, api_base, token, timeout, observed_at, fetcher=fetcher)


def write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def cached_fetcher(fetcher: Callable[..., Any] = fetch_json) -> Callable[..., Any]:
    """Reuse identical REST responses across project and component records.

    Several records intentionally share a repository, such as CPA's bundled
    panel and the core project. Caching keeps one collection cycle within the
    same rate-limit budget and makes a missing PAT easier to diagnose.
    """
    values: dict[str, Any] = {}
    failures: dict[str, BaseException] = {}

    def fetch(url: str, **kwargs: Any) -> Any:
        if url in values:
            return values[url]
        if url in failures:
            raise failures[url]
        try:
            value = fetcher(url, **kwargs)
        except BaseException as error:
            failures[url] = error
            raise
        values[url] = value
        return value

    return fetch


def reconcile_taxonomy(ledger_dir: Path, observed_at: str) -> None:
    """Refresh the canonical three-layer taxonomy after a metadata write."""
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


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ledger", type=Path, default=DEFAULT_LEDGER)
    parser.add_argument("--components-ledger", type=Path, default=None)
    parser.add_argument("--api-base", default=DEFAULT_API)
    parser.add_argument("--timeout", type=float, default=20.0)
    parser.add_argument("--observed-at", default=None)
    parser.add_argument("--repo", default=None, help="collect one tracked repository only")
    parser.add_argument("--write", action="store_true", help="write collected metadata back to the ledger")
    parser.add_argument("--dry-run", action="store_true", help="print a summary without writing")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if args.write and args.dry_run:
        print("--write and --dry-run are mutually exclusive", file=sys.stderr)
        return 2
    with args.ledger.open("r", encoding="utf-8") as handle:
        ledger = json.load(handle)
    components_ledger_path = args.components_ledger or args.ledger.with_name("components.json")
    components_ledger: dict[str, Any] | None = None
    if components_ledger_path.is_file():
        with components_ledger_path.open("r", encoding="utf-8") as handle:
            components_ledger = json.load(handle)
    observed_at = args.observed_at or utc_now()
    try:
        token = require_token()
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        return 3
    fetcher = cached_fetcher()
    all_projects = ledger.get("projects", [])
    projects = [project for project in all_projects if not args.repo or project.get("repo") == args.repo]
    all_components = (components_ledger or {}).get("components", [])
    components = [component for component in all_components if not args.repo or component.get("repo") == args.repo]
    if not projects and not components:
        print(f"no tracked project or component matches --repo {args.repo}", file=sys.stderr)
        return 2
    for project in projects:
        collect_project(project, args.api_base, token, args.timeout, observed_at, fetcher=fetcher)
        activity = project.get("activity", {})
        collection = project.get("collection", {})
        line = f"{project['repo']} stars={activity.get('stars')} forks={activity.get('forks')} head={activity.get('head_commit')} status={collection.get('status')}"
        if collection.get("errors"):
            line += f" errors={collection['errors']}"
        print(line)
    for component in components:
        collect_component(component, args.api_base, token, args.timeout, observed_at, fetcher=fetcher)
        activity = component.get("activity", {})
        collection = component.get("collection", {})
        line = f"component {component['repo']} stars={activity.get('stars')} forks={activity.get('forks')} head={activity.get('head_commit')} status={collection.get('status')}"
        if collection.get("errors"):
            line += f" errors={collection['errors']}"
        print(line)
    failed_projects = [project for project in projects if (project.get("collection") or {}).get("status") != "ok"]
    failed_components = [component for component in components if (component.get("collection") or {}).get("status") != "ok"]
    failed = failed_projects + failed_components
    if failed and args.write:
        print(f"refusing partial metadata write: {len(failed_projects)} project and {len(failed_components)} component collections failed", file=sys.stderr)
        return 1
    ledger["observed_at"] = observed_at
    if args.write:
        write_json_atomic(args.ledger, ledger)
        if components_ledger is not None and components:
            components_ledger["observed_at"] = observed_at
            write_json_atomic(components_ledger_path, components_ledger)
        print(f"wrote {args.ledger}")
        if components_ledger is not None and components:
            print(f"wrote {components_ledger_path}")
        reconcile_taxonomy(args.ledger.parent, observed_at)
        print(f"reconciled {args.ledger.parent / 'research-taxonomy.json'}")
    else:
        print("dry-run completed, ledger was not written")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
