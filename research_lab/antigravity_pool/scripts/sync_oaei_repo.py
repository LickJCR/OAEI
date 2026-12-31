#!/usr/bin/env python3
"""Synchronise the AGY-Pool runtime with the pinned OAEI GitHub revision.

The updater deliberately separates source checkout, immutable releases, and
mutable ledger state.  It validates a candidate before switching the atomic
``/opt/oaei-agy-pool/app`` link.  A webhook restart failure restores the
previous target and leaves the failed release available for inspection.
"""

from __future__ import annotations

import argparse
import datetime as dt
import fcntl
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time


REPOSITORY_URL = "https://github.com/LickJCR/OAEI.git"
BRANCH = "main"
INSTALL_ROOT = Path("/opt/oaei-agy-pool")
SOURCE_DIR = INSTALL_ROOT / "source" / "OAEI"
RELEASES_DIR = INSTALL_ROOT / "releases"
ACTIVE_LINK = INSTALL_ROOT / "app"
STABLE_UPDATER = INSTALL_ROOT / "sync_oaei_repo.py"
DEPLOY_STATE_DIR = Path("/var/lib/oaei-agy-pool/deploy")
RUNTIME_LEDGER_DIR = Path("/var/lib/oaei-agy-pool/ledger")
RUNTIME_TAXONOMY = RUNTIME_LEDGER_DIR / "research-taxonomy.json"
ACTIVE_STATE = DEPLOY_STATE_DIR / "active.json"
LAST_FAILURE = DEPLOY_STATE_DIR / "last_failure.json"
LOCK_FILE = DEPLOY_STATE_DIR / "sync.lock"
WEBHOOK_UNIT = "oaei-agy-pool-webhook.service"
PORTAL_SITE_DIR = Path(os.environ.get("OAEI_PORTAL_SITE_DIR", "/data/oaei-agy-pool/first-wave/portal/site"))
PORTAL_ASSETS = {
    "index.html": Path("site/index.html"),
    "taxonomy.html": Path("site/taxonomy.html"),
    "research-taxonomy.json": Path("research_lab/antigravity_pool/ledger/research-taxonomy.json"),
    "automation-policy.json": Path("research_lab/antigravity_pool/ledger/automation-policy.json"),
}
KEEP_RELEASES = 5


class SyncError(RuntimeError):
    """A safe, operator-visible synchronisation failure."""


def utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def run(command: list[str], *, cwd: Path | None = None, check: bool = True) -> str:
    process = subprocess.run(command, cwd=cwd, text=True, capture_output=True)
    if check and process.returncode != 0:
        detail = (process.stderr or process.stdout or "command failed").strip().splitlines()
        tail = " | ".join(detail[-3:])
        raise SyncError(f"{' '.join(command)} failed: {tail}")
    return (process.stdout or "").strip()


def write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.chmod(temporary, 0o600)
    os.replace(temporary, path)


def remove_path(path: Path) -> None:
    if path.is_symlink() or path.is_file():
        path.unlink()
    elif path.exists():
        shutil.rmtree(path)


def canonical_repository(url: str) -> str:
    return url.rstrip("/").removesuffix(".git").lower()


def ensure_checkout() -> str:
    SOURCE_DIR.parent.mkdir(parents=True, exist_ok=True)
    if not (SOURCE_DIR / ".git").exists():
        if SOURCE_DIR.exists():
            raise SyncError(f"source path exists but is not a Git checkout: {SOURCE_DIR}")
        run(["git", "clone", "--filter=blob:none", "--single-branch", "--branch", BRANCH, REPOSITORY_URL, str(SOURCE_DIR)])
    origin = run(["git", "remote", "get-url", "origin"], cwd=SOURCE_DIR)
    if canonical_repository(origin) != canonical_repository(REPOSITORY_URL):
        raise SyncError(f"unexpected OAEI origin: {origin}")
    run(["git", "fetch", "--prune", "origin", BRANCH], cwd=SOURCE_DIR)
    status = run(["git", "status", "--porcelain"], cwd=SOURCE_DIR)
    if status:
        raise SyncError("OAEI checkout has local changes, refusing to deploy")
    run(["git", "checkout", "--detach", "--force", f"origin/{BRANCH}"], cwd=SOURCE_DIR)
    return run(["git", "rev-parse", f"origin/{BRANCH}^{{commit}}"], cwd=SOURCE_DIR)


def validate_candidate(commit: str) -> Path:
    agy_root = SOURCE_DIR / "research_lab" / "antigravity_pool"
    scripts = agy_root / "scripts"
    expected = [
        scripts / "run_collection.py",
        scripts / "collect_lineage.py",
        scripts / "audit_opencodex.py",
        scripts / "github_webhook_receiver.py",
        scripts / "github_webhook_worker.py",
        scripts / "sync_taxonomy.py",
        scripts / "validate_ledgers.py",
        scripts / "sync_oaei_repo.py",
        scripts / "automation_plan.py",
        scripts / "automation_watch.py",
        scripts / "github_auth.py",
        scripts / "github_auth_health.py",
        scripts / "automation_apply.py",
    ]
    missing = [str(path.relative_to(SOURCE_DIR)) for path in expected if not path.is_file()]
    if missing:
        raise SyncError("candidate is missing required files: " + ", ".join(missing))
    py_files = [path for path in agy_root.rglob("*.py") if path.is_file()]
    run([sys.executable, "-m", "py_compile", *[str(path) for path in py_files]], cwd=SOURCE_DIR)
    run([sys.executable, str(scripts / "validate_ledgers.py")], cwd=agy_root)
    run([sys.executable, "-m", "unittest", "discover", "-s", "research_lab/antigravity_pool/tests"], cwd=SOURCE_DIR)
    resolved = run(["git", "rev-parse", f"origin/{BRANCH}^{{commit}}"], cwd=SOURCE_DIR)
    if resolved != commit:
        raise SyncError(f"candidate revision changed during validation: {resolved}")
    return agy_root


def materialise_release(commit: str) -> Path:
    release_dir = RELEASES_DIR / commit
    marker = release_dir / ".oaei-release.json"
    if release_dir.exists():
        if not marker.is_file():
            raise SyncError(f"release directory exists without marker: {release_dir}")
        recorded = json.loads(marker.read_text(encoding="utf-8")).get("revision")
        if recorded != commit:
            raise SyncError(f"release marker mismatch in {release_dir}")
        return release_dir

    RELEASES_DIR.mkdir(parents=True, exist_ok=True)
    temporary = RELEASES_DIR / f".{commit}.{os.getpid()}.staging"
    remove_path(temporary)
    temporary.mkdir(mode=0o755)
    temporary.chmod(0o755)
    archive = subprocess.Popen(["git", "archive", "--format=tar", commit], cwd=SOURCE_DIR, stdout=subprocess.PIPE)
    assert archive.stdout is not None
    extracted = subprocess.run(["tar", "-x", "-C", str(temporary)], stdin=archive.stdout, text=False, capture_output=True)
    archive.stdout.close()
    archive_return = archive.wait()
    if archive_return != 0 or extracted.returncode != 0:
        remove_path(temporary)
        detail = (extracted.stderr or b"tar extraction failed").decode(errors="replace").strip()
        raise SyncError(f"failed to materialise release {commit}: {detail}")
    for path in temporary.rglob("*"):
        if path.is_dir():
            path.chmod(0o755)
        else:
            mode = path.stat().st_mode
            path.chmod(0o755 if mode & 0o111 else 0o644)
    write_json(temporary / ".oaei-release.json", {"revision": commit, "repository": REPOSITORY_URL, "created_at": utc_now()})
    os.replace(temporary, release_dir)
    return release_dir


def _write_portal_bytes(path: Path, content: bytes) -> None:
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temporary.write_bytes(content)
    os.chmod(temporary, 0o664 if path.name == "research-taxonomy.json" else 0o644)
    os.replace(temporary, path)
    if path.name == "research-taxonomy.json":
        try:
            shutil.chown(path, group="oaei")
        except (LookupError, PermissionError):
            pass


def reconcile_runtime_taxonomy(release_dir: Path) -> None:
    """Rebuild mutable taxonomy state from the validated release template."""
    script = release_dir / "research_lab" / "antigravity_pool" / "scripts" / "sync_taxonomy.py"
    template = release_dir / "research_lab" / "antigravity_pool" / "ledger" / "research-taxonomy.json"
    template_lineage = release_dir / "research_lab" / "antigravity_pool" / "ledger" / "lineage.json"
    if not script.is_file() or not template.is_file():
        raise SyncError("release is missing taxonomy reconciliation inputs")
    if template_lineage.is_file():
        runtime_lineage = RUNTIME_LEDGER_DIR / "lineage.json"
        template_doc = json.loads(template_lineage.read_text(encoding="utf-8"))
        runtime_doc = json.loads(runtime_lineage.read_text(encoding="utf-8")) if runtime_lineage.is_file() else {}
        records = {
            record.get("id"): record
            for record in runtime_doc.get("relationship_records", [])
            if isinstance(record, dict) and record.get("id")
        }
        for record in template_doc.get("relationship_records", []):
            if isinstance(record, dict) and record.get("id"):
                records[record["id"]] = record
        if records:
            runtime_doc["relationship_records"] = list(records.values())
            write_json(runtime_lineage, runtime_doc)
    run([
        sys.executable,
        str(script),
        "--ledger-dir",
        str(RUNTIME_LEDGER_DIR),
        "--template",
        str(template),
        "--write",
    ])


def sync_portal_assets(release_dir: Path) -> dict[Path, bytes | None]:
    """Copy the page, canonical taxonomy and automation policy into the existing Caddy root.

    Caddy keeps its current configuration and root. The assets are replaced
    atomically and the previous bytes are returned for release rollback.
    """
    PORTAL_SITE_DIR.mkdir(parents=True, exist_ok=True)
    backups: dict[Path, bytes | None] = {}
    try:
        for target_name, source_relative in PORTAL_ASSETS.items():
            source = RUNTIME_TAXONOMY if target_name == "research-taxonomy.json" and RUNTIME_TAXONOMY.is_file() else release_dir / source_relative
            if not source.is_file():
                raise SyncError(f"portal asset missing from release: {source_relative}")
            target = PORTAL_SITE_DIR / target_name
            backups[target] = target.read_bytes() if target.exists() else None
            _write_portal_bytes(target, source.read_bytes())
    except Exception:
        restore_portal_assets(backups)
        raise
    return backups


def restore_portal_assets(backups: dict[Path, bytes | None]) -> None:
    """Restore portal assets captured by sync_portal_assets."""
    for target, content in backups.items():
        if content is None:
            if target.exists():
                target.unlink()
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            _write_portal_bytes(target, content)


def active_target() -> tuple[str | None, Path | None]:
    if not ACTIVE_LINK.is_symlink():
        return None, None
    raw = os.readlink(ACTIVE_LINK)
    target = (ACTIVE_LINK.parent / raw).resolve() if not os.path.isabs(raw) else Path(raw).resolve()
    marker = target.parent.parent / ".oaei-release.json"
    if not marker.is_file():
        return None, target
    try:
        revision = json.loads(marker.read_text(encoding="utf-8")).get("revision")
    except json.JSONDecodeError:
        revision = None
    return revision if isinstance(revision, str) else None, target


def move_legacy_app() -> Path | None:
    if not ACTIVE_LINK.exists() or ACTIVE_LINK.is_symlink():
        return None
    legacy = RELEASES_DIR / f"legacy-{dt.datetime.now(dt.timezone.utc).strftime('%Y%m%dT%H%M%SZ')}"
    legacy_target = legacy / "research_lab" / "antigravity_pool"
    legacy_target.parent.mkdir(parents=True, exist_ok=True)
    os.rename(ACTIVE_LINK, legacy_target)
    write_json(legacy / ".oaei-release.json", {"revision": None, "legacy": True, "created_at": utc_now()})
    return legacy_target


def atomic_link(target: Path) -> None:
    temporary = ACTIVE_LINK.with_name(f".{ACTIVE_LINK.name}.{os.getpid()}.new")
    remove_path(temporary)
    temporary.symlink_to(target, target_is_directory=True)
    os.replace(temporary, ACTIVE_LINK)


def service_active(unit: str) -> bool:
    return subprocess.run(["systemctl", "is-active", "--quiet", unit]).returncode == 0


def restart_webhook_if_needed(was_active: bool) -> None:
    if not was_active:
        return
    result = subprocess.run(["systemctl", "try-restart", WEBHOOK_UNIT], text=True, capture_output=True)
    if result.returncode != 0:
        raise SyncError(f"{WEBHOOK_UNIT} restart failed")
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if service_active(WEBHOOK_UNIT):
            return
        time.sleep(0.25)
    raise SyncError(f"{WEBHOOK_UNIT} did not become active after restart")


def install_stable_updater(release_dir: Path) -> None:
    source = release_dir / "research_lab" / "antigravity_pool" / "scripts" / "sync_oaei_repo.py"
    temporary = STABLE_UPDATER.with_name(f".{STABLE_UPDATER.name}.{os.getpid()}.tmp")
    STABLE_UPDATER.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, temporary)
    os.chmod(temporary, 0o755)
    os.replace(temporary, STABLE_UPDATER)


def rollback_app(old_target: Path | None, legacy_target: Path | None, was_active: bool) -> None:
    if ACTIVE_LINK.is_symlink():
        ACTIVE_LINK.unlink()
    elif ACTIVE_LINK.exists():
        remove_path(ACTIVE_LINK)
    if legacy_target is not None and legacy_target.exists():
        os.rename(legacy_target, ACTIVE_LINK)
    elif old_target is not None:
        atomic_link(old_target)
    if was_active:
        subprocess.run(["systemctl", "restart", WEBHOOK_UNIT], check=False, capture_output=True, text=True)


def prune_releases(active: str, previous: str | None) -> None:
    candidates = []
    for path in RELEASES_DIR.iterdir() if RELEASES_DIR.exists() else []:
        if not path.is_dir() or path.name.startswith("legacy-") or path.name.startswith("."):
            continue
        if not (path / ".oaei-release.json").is_file():
            continue
        candidates.append(path)
    candidates.sort(key=lambda path: path.stat().st_mtime, reverse=True)
    protected = {active}
    if previous:
        protected.add(previous)
    kept = 0
    for path in candidates:
        if path.name in protected or kept < KEEP_RELEASES:
            kept += 1
            continue
        remove_path(path)


def sync() -> int:
    DEPLOY_STATE_DIR.mkdir(parents=True, exist_ok=True)
    with LOCK_FILE.open("a+", encoding="utf-8") as lock_handle:
        fcntl.flock(lock_handle.fileno(), fcntl.LOCK_EX)
        commit = ensure_checkout()
        agy_root = validate_candidate(commit)
        release_dir = materialise_release(commit)
        current_revision, old_target = active_target()
        if current_revision == commit and ACTIVE_LINK.is_symlink():
            reconcile_runtime_taxonomy(release_dir)
            sync_portal_assets(release_dir)
            install_stable_updater(release_dir)
            write_json(ACTIVE_STATE, {
                "repository": REPOSITORY_URL,
                "branch": BRANCH,
                "active_revision": commit,
                "previous_revision": read_previous_revision(),
                "active_path": str(release_dir / "research_lab" / "antigravity_pool"),
                "updated_at": utc_now(),
                "validation": "passed",
                "source_checkout": str(SOURCE_DIR),
                "candidate_root": str(agy_root),
            })
            print(f"OAEI already active at {commit}")
            return 0

        previous_revision = current_revision
        legacy_target = None
        was_active = service_active(WEBHOOK_UNIT)
        portal_backups: dict[Path, bytes | None] | None = None
        try:
            reconcile_runtime_taxonomy(release_dir)
            portal_backups = sync_portal_assets(release_dir)
            legacy_target = move_legacy_app()
            atomic_link(release_dir / "research_lab" / "antigravity_pool")
            restart_webhook_if_needed(was_active)
            install_stable_updater(release_dir)
            write_json(ACTIVE_STATE, {
                "repository": REPOSITORY_URL,
                "branch": BRANCH,
                "active_revision": commit,
                "previous_revision": previous_revision,
                "active_path": str(release_dir / "research_lab" / "antigravity_pool"),
                "updated_at": utc_now(),
                "validation": "passed",
                "source_checkout": str(SOURCE_DIR),
                "candidate_root": str(agy_root),
            })
        except Exception as error:
            if portal_backups is not None:
                restore_portal_assets(portal_backups)
            rollback_app(old_target, legacy_target, was_active)
            write_json(LAST_FAILURE, {
                "repository": REPOSITORY_URL,
                "candidate_revision": commit,
                "active_revision": previous_revision,
                "failed_at": utc_now(),
                "error": str(error),
                "rollback": "completed",
            })
            raise

        try:
            prune_releases(commit, previous_revision)
        except OSError as error:
            print(f"WARNING release retention cleanup failed: {error}", file=sys.stderr)
        print(f"OAEI active revision {commit}")
        return 0


def read_previous_revision() -> str | None:
    if not ACTIVE_STATE.is_file():
        return None
    try:
        value = json.loads(ACTIVE_STATE.read_text(encoding="utf-8")).get("previous_revision")
    except (OSError, json.JSONDecodeError):
        return None
    return value if isinstance(value, str) else None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="fetch and validate without switching the active release")
    args = parser.parse_args()
    if args.check:
        commit = ensure_checkout()
        validate_candidate(commit)
        print(f"OAEI candidate {commit} validated")
        return 0
    try:
        return sync()
    except (OSError, SyncError, subprocess.SubprocessError) as error:
        print(f"ERROR {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
