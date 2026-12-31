#!/usr/bin/env python3
"""Reconcile the three-layer taxonomy with mutable collector ledgers.

The repository taxonomy is the manual classification baseline. This script
preserves that classification, adds observed component/project/branch/lineage
metadata, and publishes the resulting canonical JSON to the portal when a
publish path is provided. It never invents a confirmed layer for an unknown
project. Unknown components remain visible as pending nodes until reviewed.
"""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_LEDGER_DIR = ROOT / "ledger"
DEFAULT_TAXONOMY = "research-taxonomy.json"
DEFAULT_LOCK = ".research-taxonomy.lock"


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def read_json(path: Path, default: dict[str, Any] | None = None) -> dict[str, Any]:
    if not path.is_file():
        if default is not None:
            return json.loads(json.dumps(default))
        raise FileNotFoundError(path)
    return json.loads(path.read_text(encoding="utf-8"))


def write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.chmod(temporary, 0o664)
    os.replace(temporary, path)
    try:
        shutil.chown(path, user="oaei", group="oaei")
    except (LookupError, PermissionError):
        pass


def upsert(records: list[dict[str, Any]], key: str, value: dict[str, Any]) -> None:
    for index, record in enumerate(records):
        if record.get(key) == value.get(key):
            records[index] = value
            return
    records.append(value)


def taxonomy_nodes(taxonomy: dict[str, Any]) -> list[dict[str, Any]]:
    return [node for level in taxonomy.get("levels", []) for node in level.get("nodes", [])]


def merge_taxonomy_baseline(taxonomy: dict[str, Any], template: dict[str, Any]) -> None:
    """Add canonical manual nodes to an older mutable runtime snapshot.

    Runtime ledgers are intentionally mutable and may have been created from
    an earlier release. A new release must add its reviewed taxonomy baseline
    before dynamic collector fields are refreshed, while retaining any runtime
    observations already present.
    """
    levels_by_id = {level.get("id"): level for level in taxonomy.get("levels", []) if isinstance(level, dict)}
    for template_level in template.get("levels", []):
        level_id = template_level.get("id")
        if not level_id:
            continue
        level = levels_by_id.get(level_id)
        if level is None:
            level = {"id": level_id, "label": template_level.get("label", level_id), "nodes": []}
            taxonomy.setdefault("levels", []).append(level)
            levels_by_id[level_id] = level
        level.setdefault("nodes", [])
        node_ids = {node.get("id") for node in level["nodes"] if isinstance(node, dict)}
        for node in template_level.get("nodes", []):
            if isinstance(node, dict) and node.get("id") not in node_ids:
                level["nodes"].append(json.loads(json.dumps(node)))
                node_ids.add(node.get("id"))

    pending_by_id = {item.get("id"): item for item in taxonomy.get("pending_nodes", []) if isinstance(item, dict)}
    for item in template.get("pending_nodes", []):
        if isinstance(item, dict) and item.get("id") not in pending_by_id:
            pending_by_id[item.get("id")] = json.loads(json.dumps(item))
    taxonomy["pending_nodes"] = list(pending_by_id.values())
    for key in ("schema_version", "definition", "relationship_rule"):
        if key in template:
            taxonomy.setdefault(key, template[key])


def component_summary(component: dict[str, Any], observed_at: str) -> dict[str, Any]:
    activity = component.get("activity") or {}
    collection = component.get("collection") or {}
    return {
        "component_id": component.get("id"),
        "name": component.get("name"),
        "repo": component.get("repo"),
        "kind": component.get("kind"),
        "tracking_state": component.get("tracking_state"),
        "activity": {
            "stars": activity.get("stars"),
            "forks": activity.get("forks"),
            "head_commit": activity.get("head_commit"),
            "last_push_at": activity.get("last_push_at"),
            "metadata_score": activity.get("metadata_score"),
        },
        "collection_status": collection.get("status"),
        "observed_at": observed_at,
    }


def project_summary(project: dict[str, Any], observed_at: str) -> dict[str, Any]:
    activity = project.get("activity") or {}
    collection = project.get("collection") or {}
    branches = project.get("branch_snapshot") or []
    return {
        "project_id": project.get("id"),
        "name": project.get("name"),
        "repo": project.get("repo"),
        "family_id": project.get("family_id"),
        "artifact_kind": project.get("artifact_kind"),
        "default_branch": project.get("default_branch") or activity.get("observed_default_branch"),
        "head_commit": activity.get("head_commit"),
        "last_push_at": activity.get("last_push_at"),
        "branch_count": len(branches),
        "collection_status": collection.get("status"),
        "observed_at": observed_at,
    }


def branch_records(projects: list[dict[str, Any]], branch_doc: dict[str, Any], observed_at: str) -> list[dict[str, Any]]:
    project_by_id = {project.get("id"): project for project in projects}
    records: list[dict[str, Any]] = []
    for project in projects:
        for branch in project.get("branch_snapshot") or []:
            ref = branch.get("name") or ""
            if not ref:
                continue
            upsert(records, "branch_key", {
                "branch_key": f"{project.get('id')}:{ref}",
                "project_id": project.get("id"),
                "repo": project.get("repo"),
                "ref": ref,
                "revision": branch.get("sha"),
                "protected": branch.get("protected"),
                "status": "observed",
                "source": "projects.json.branch_snapshot",
                "observed_at": observed_at,
            })
    for branch in branch_doc.get("branches", []):
        project = project_by_id.get(branch.get("project_id"), {})
        ref = branch.get("ref") or ""
        if not ref:
            continue
        upsert(records, "branch_key", {
            "branch_key": str(branch.get("id") or f"{branch.get('project_id')}:{ref}"),
            "project_id": branch.get("project_id"),
            "repo": project.get("repo"),
            "ref": ref,
            "revision": branch.get("revision"),
            "protected": None,
            "status": branch.get("status"),
            "kind": branch.get("kind"),
            "source": "branches.json",
            "observed_at": observed_at,
        })
    return sorted(records, key=lambda item: (str(item.get("project_id")), str(item.get("ref"))) )


def lineage_records(lineage_doc: dict[str, Any], observed_at: str) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for family in lineage_doc.get("families", []):
        forks = family.get("top_forks") or []
        records.append({
            "family_id": family.get("family_id"),
            "root_repo": family.get("root_repo"),
            "fork_count_observed": family.get("fork_count_observed"),
            "fork_count_total_reported": family.get("fork_count_total_reported"),
            "top_forks": [item.get("full_name") for item in forks[:10] if item.get("full_name")],
            "errors": family.get("errors") or [],
            "observed_at": observed_at,
        })
    return records


def relationship_records(lineage_doc: dict[str, Any], observed_at: str) -> list[dict[str, Any]]:
    """Expose manually reviewed lineage relations in the dynamic readback."""
    records: list[dict[str, Any]] = []
    for record in lineage_doc.get("relationship_records", []):
        if not isinstance(record, dict) or not record.get("id"):
            continue
        records.append({
            "relationship_id": record.get("id"),
            "relation_type": record.get("relation_type"),
            "status": record.get("status"),
            "from_project_id": record.get("from_project_id"),
            "from_repo": record.get("from_repo"),
            "to_project_id": record.get("to_project_id"),
            "to_repo": record.get("to_repo"),
            "observed_at": record.get("observed_at") or observed_at,
            "notes": record.get("notes"),
        })
    return records


def pending_component_node(component: dict[str, Any], observed_at: str) -> dict[str, Any]:
    kind = str(component.get("kind") or "unknown")
    if kind in {"core", "core_fork"}:
        level = "L1"
        parent_id = None
    elif kind in {"manager", "home_backend", "home_frontend", "control_plane"}:
        level = "L2"
        parent_id = "core-cliproxyapi"
    else:
        level = "L3"
        parent_id = "manager-native"
    return {
        "id": f"pending-component-{component.get('id')}",
        "level": level,
        "parent_id": parent_id,
        "kind": "component_discovery",
        "name": component.get("name") or component.get("id"),
        "repo": component.get("repo"),
        "repo_url": component.get("repo_url"),
        "status": "discovered",
        "evidence": "component_ledger",
        "runtime_effect": "待人工归类，保留组件台账观察结果",
        "observed_at": observed_at,
    }


def _reconcile_taxonomy_unlocked(
    ledger_dir: Path,
    *,
    taxonomy_path: Path | None = None,
    template_path: Path | None = None,
    publish_path: Path | None = None,
    observed_at: str | None = None,
) -> dict[str, Any]:
    observed_at = observed_at or utc_now()
    ledger_dir = ledger_dir.resolve()
    taxonomy_path = (taxonomy_path or ledger_dir / DEFAULT_TAXONOMY).resolve()
    template_path = (template_path or ROOT / "ledger" / DEFAULT_TAXONOMY).resolve()
    template = read_json(template_path)
    taxonomy = read_json(taxonomy_path, template)
    merge_taxonomy_baseline(taxonomy, template)
    taxonomy.setdefault("levels", [])
    taxonomy.setdefault("pending_nodes", [])
    nodes = taxonomy_nodes(taxonomy)
    nodes_by_component: dict[str, dict[str, Any]] = {}
    for node in nodes:
        component_ids = list(node.get("component_ids") or [])
        if node.get("component_id"):
            component_ids.append(node["component_id"])
        for component_id in component_ids:
            nodes_by_component[component_id] = node
    components_doc = read_json(ledger_dir / "components.json", {"components": []})
    projects_doc = read_json(ledger_dir / "projects.json", {"projects": []})
    branches_doc = read_json(ledger_dir / "branches.json", {"branches": []})
    lineage_doc = read_json(ledger_dir / "lineage.json", {"families": []})

    dynamic = taxonomy.setdefault("dynamic_updates", {})
    dynamic["projects"] = list(dynamic.get("projects") or [])
    dynamic["components"] = list(dynamic.get("components") or [])
    dynamic["branches"] = list(dynamic.get("branches") or [])
    dynamic["lineage"] = list(dynamic.get("lineage") or [])
    dynamic["source_ledgers"] = ["projects.json", "components.json", "branches.json", "lineage.json"]
    dynamic["last_reconciled_at"] = observed_at

    pending = list(taxonomy.get("pending_nodes") or [])
    represented_component_ids = set(nodes_by_component)
    pending = [
        item for item in pending
        if not (str(item.get("id", "")).startswith("pending-component-") and str(item.get("id", "")).removeprefix("pending-component-") in represented_component_ids)
    ]
    for component in components_doc.get("components", []):
        component_id = component.get("id")
        if component_id in nodes_by_component:
            node = nodes_by_component[component_id]
            node["observed"] = component_summary(component, observed_at)
        elif component_id:
            candidate = pending_component_node(component, observed_at)
            upsert(pending, "id", candidate)
        if component_id:
            upsert(dynamic["components"], "component_id", component_summary(component, observed_at))

    known_repos = {str(node.get("repo")) for node in nodes if node.get("repo")}
    for project in projects_doc.get("projects", []):
        upsert(dynamic["projects"], "project_id", project_summary(project, observed_at))
        if project.get("repo") not in known_repos and project.get("family_id") == "cliproxyapi":
            candidate = {
                "id": f"pending-project-{project.get('id')}",
                "level": "DISCOVERY",
                "parent_id": "core-cliproxyapi",
                "kind": "project_discovery",
                "name": project.get("name") or project.get("repo"),
                "repo": project.get("repo"),
                "repo_url": project.get("repo_url"),
                "status": "discovered",
                "evidence": "projects.json",
                "runtime_effect": "CLIProxyAPI 家族新增项目，待人工确定核心、管理器或扩展层",
                "observed_at": observed_at,
            }
            upsert(pending, "id", candidate)

    dynamic["branches"] = branch_records(projects_doc.get("projects", []), branches_doc, observed_at)
    dynamic["lineage"] = lineage_records(lineage_doc, observed_at)
    dynamic["relationship_records"] = relationship_records(lineage_doc, observed_at)
    dynamic["relationship_summary"] = {
        "total": len(dynamic["relationship_records"]),
        "observed": sum(1 for item in dynamic["relationship_records"] if item.get("status") == "observed"),
        "pending": sum(1 for item in dynamic["relationship_records"] if item.get("status") == "pending"),
        "source": "lineage.json.relationship_records",
        "observed_at": observed_at,
    }
    taxonomy["pending_nodes"] = pending
    taxonomy["observed_at"] = observed_at
    taxonomy["dynamic_updates"] = dynamic

    write_json_atomic(taxonomy_path, taxonomy)
    if publish_path:
        write_json_atomic(publish_path.resolve(), taxonomy)
        # Only the live service account publishes the combination report.
        # Candidate validation and isolated taxonomy fixtures have no side effects.
        if (ledger_dir == Path("/var/lib/oaei-agy-pool/ledger")
                and publish_path.resolve() == Path("/data/oaei-agy-pool/first-wave/portal/site/research-taxonomy.json")):
            if __package__:
                from .combination_versions import Store
            else:
                from combination_versions import Store
            Store().publish()
    return taxonomy


def reconcile_taxonomy(
    ledger_dir: Path,
    *,
    taxonomy_path: Path | None = None,
    template_path: Path | None = None,
    publish_path: Path | None = None,
    observed_at: str | None = None,
) -> dict[str, Any]:
    """Reconcile one ledger snapshot while serialising concurrent writers."""
    ledger_dir = ledger_dir.resolve()
    lock_path = ledger_dir / DEFAULT_LOCK
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    if lock_path.exists():
        try:
            shutil.chown(lock_path, user="oaei", group="oaei")
        except (LookupError, PermissionError):
            pass
    with lock_path.open("a+", encoding="utf-8") as lock_handle:
        fcntl.flock(lock_handle.fileno(), fcntl.LOCK_EX)
        try:
            return _reconcile_taxonomy_unlocked(
                ledger_dir,
                taxonomy_path=taxonomy_path,
                template_path=template_path,
                publish_path=publish_path,
                observed_at=observed_at,
            )
        finally:
            fcntl.flock(lock_handle.fileno(), fcntl.LOCK_UN)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ledger-dir", type=Path, default=DEFAULT_LEDGER_DIR)
    parser.add_argument("--taxonomy", type=Path, default=None)
    parser.add_argument("--template", type=Path, default=None)
    parser.add_argument("--publish-path", type=Path, default=None)
    parser.add_argument("--observed-at", default=None)
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    if not args.write:
        print("dry-run requires --write for taxonomy reconciliation", flush=True)
        return 0
    taxonomy = reconcile_taxonomy(
        args.ledger_dir,
        taxonomy_path=args.taxonomy,
        template_path=args.template,
        publish_path=args.publish_path,
        observed_at=args.observed_at,
    )
    dynamic = taxonomy.get("dynamic_updates", {})
    print(
        f"taxonomy reconciled projects={len(dynamic.get('projects', []))} "
        f"components={len(dynamic.get('components', []))} "
        f"branches={len(dynamic.get('branches', []))} "
        f"lineage={len(dynamic.get('lineage', []))} "
        f"pending={len(taxonomy.get('pending_nodes', []))}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
