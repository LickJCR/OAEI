#!/usr/bin/env python3
"""Manage isolated research source archives. No build, checkout or container access."""
from __future__ import annotations

import argparse
import collections
import contextlib
import datetime as dt
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import uuid

BASE = Path("/var/lib/oaei-agy-pool")
SITE = Path("/data/oaei-agy-pool/first-wave/portal/site")
SEEDS = SITE.parent.parent / "sources"
INITIAL = {
    "router-for-me/CLIProxyAPI": ("cliproxyapi", "ca3da71e2d62c4a08c41539b24cbb854a0c85db5"),
    "badrisnarayanan/antigravity-claude-proxy": ("antigravity-claude-proxy", "d208770fa1ab67869506ddfcd10c3f9f2e34fe44"),
    "lidge-jun/opencodex": ("opencodex", "f6d25d1c56fa7a0d53c8cff2de36871c5be891d0"),
    "ebibibi/ebi-agent-chat-relay": ("ebi", "bd3e56db7585a2b3d2703ca9d5ebfc69ff444831"),
}
SHA = re.compile("[0-9a-f]{40}")
REPO = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9-]*/[a-zA-Z0-9_][a-zA-Z0-9_.-]*")
IDENT = re.compile("[a-zA-Z0-9][a-zA-Z0-9_-]*")
ASSETS = ("automation-policy.json", "github-auth-status.json", "automation-status.json", "research-taxonomy.json")


class Rejected(Exception):
    pass


def now():
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def fingerprint(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def write(path, data, public=False):
    fd, tmp = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(json.dumps(data, ensure_ascii=False, sort_keys=True, indent=2).encode() + b"\n")
            os.fchmod(fd, 0o644 if public else 0o600)
            f.flush()
            os.fsync(fd)
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for part in iter(lambda: f.read(1024 * 1024), b""):
            h.update(part)
    return h.hexdigest()


def git(cwd, *args):
    cmd = ["git", "-c", "core.hooksPath=/dev/null", "-c", "credential.helper=",
           "-c", "http.followRedirects=false", "-c", "fetch.fsckObjects=true",
           "-c", "protocol.allow=never", "-c", "protocol.https.allow=always",
           "-c", "safe.directory=" + str(cwd), *args]
    result = subprocess.run(cmd, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, check=True, timeout=120,
                            env={"PATH": "/usr/bin:/bin:/opt/homebrew/bin", "HOME": "/nonexistent",
                                 "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null",
                                 "GIT_TERMINAL_PROMPT": "0", "GIT_NO_REPLACE_OBJECTS": "1"})
    return result.stdout.decode().strip()


def materialize(dest, repo, sha, local=None):
    """Use git objects directly. Untrusted files are never extracted or run."""
    if not REPO.fullmatch(repo) or not SHA.fullmatch(sha):
        raise Rejected("仓库或提交格式无效")
    with tempfile.TemporaryDirectory(dir=dest.parent) as temp:
        scratch = Path(temp)
        tree = local or scratch
        if not local:
            git(tree, "init", "--bare", "--quiet")
            git(tree, "fetch", "--quiet", "--no-tags", "--depth=1", "--no-recurse-submodules",
                "https://github.com/" + repo + ".git", sha)
        ref = "HEAD" if local else "FETCH_HEAD"
        if git(tree, "rev-parse", "--verify", ref + "^{commit}") != sha:
            raise Rejected("源码提交与选定版本不一致")
        archive = scratch / "source.tar.gz"
        git(tree, "archive", "--format=tar.gz", "--output=" + str(archive), sha)
        if archive.stat().st_size < 32:
            raise Rejected("源码包为空")
        checksum = digest(archive)
        archive.chmod(0o400)
        os.replace(archive, dest)
        return checksum


def inventory(ledger):
    """Collapse bundled panels and multiple operating modes from the same repo."""
    docs = {k: read(ledger / (k + ".json"))[k] for k in ("components", "projects", "combinations", "overlays")}
    components = {c["id"]: c for c in docs["components"]}
    sources = {}
    for c in docs["projects"] + docs["components"]:
        repo = c["repo"]
        if not REPO.fullmatch(repo):
            raise Rejected("台账含未知仓库格式")
        a = c.get("activity", {})
        sha = a.get("head_commit") or ""
        observation = {"target": sha if SHA.fullmatch(sha) and c.get("collection", {}).get("status") == "ok" else None,
                       "release": a.get("latest_release"), "branch": a.get("observed_default_branch"),
                       "time": a.get("observed_at"), "repo": repo}
        if repo in sources and any(sources[repo][key] != observation[key]
                                   for key in ("target", "branch", "release")):
            observation["target"] = None
        sources[repo] = observation
    groups = []
    mapped = set()
    for g in docs["combinations"]:
        slots = {}
        def add(cid, role, optional=False):
            c = components[cid]
            repo = c["repo"]
            mapped.add(repo)
            slot = slots.setdefault(repo, {"names": [], "members": [], "role": role, "repo": repo, "optional": optional})
            slot["names"].append(c["name"])
            slot["members"].append(cid)
        for cid in g["core"]:
            add(cid, "核心")
        for cid in g["manager"]:
            add(cid, "管理器")
        for overlay in docs["overlays"]:
            if g["id"] in overlay["applies_to"]:
                add(overlay["component_id"], {"desktop_companion": "桌面工具", "credential_utility": "工具"}.get(
                    overlay["kind"], "插件"), True)
        groups.append({"id": g["id"], "name": g["name"], "kind": "组合", "status": g["deployment_state"],
                       "rows": list(slots.values())})
    for k in ("projects", "components"):
        for c in docs[k]:
            repo = c["repo"]
            if repo in mapped:
                continue
            mapped.add(repo)
            groups.append({"id": k + "-" + c["id"], "name": c["name"], "kind": "独立上游",
                           "status": "hold" if c.get("tracking_state") == "maintenance_hold" else "tracked",
                           "rows": [{"names": [c["name"]], "members": [c["id"]], "role": "上游",
                                     "repo": repo, "optional": False}]})
    ids = [g["id"] for g in groups]
    if len(set(ids)) != len(ids) or not all(IDENT.fullmatch(gid) for gid in ids):
        raise Rejected("组合标识不合法或重复")
    return groups, sources


class Store:
    def __init__(self, base=BASE, site=SITE, fetch=materialize):
        self.root = base / "versions"
        self.ledger = base / "ledger"
        self.site, self.fetch = site, fetch
        self.objects = self.root / "objects"
        self.releases = self.root / "releases"
        for p in (self.root, self.objects, self.releases):
            p.mkdir(exist_ok=True, mode=0o700)

    @contextlib.contextmanager
    def lock(self, name, *, wait=True):
        with (self.root / (name + ".lock")).open("a") as f:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
            except BlockingIOError:
                raise Rejected("已有更新正在执行，请稍后刷新")
            yield

    def state(self):
        link = self.root / "current"
        if link.is_symlink():
            return read(link / "manifest.json")
        if link.exists():
            raise Rejected("当前版本指针异常")
        return {"generation": 0, "history": {}, "events": [], "request": None}

    def object_path(self, repo, sha):
        if not REPO.fullmatch(repo) or not SHA.fullmatch(sha):
            raise Rejected("版本标识异常")
        return self.objects / (fingerprint(repo)[:24] + "-" + sha + ".tar.gz")

    def pin(self, row, sha, local=None):
        path = self.object_path(row["repo"], sha)
        meta = path.with_suffix(".json")
        if path.is_file() and meta.is_file():
            checksum = read(meta)["sha256"]
            if digest(path) != checksum:
                raise Rejected("缓存源码校验失败，保留原版本")
        else:
            try:
                checksum = self.fetch(path, row["repo"], sha, local)
            except (OSError, subprocess.SubprocessError) as exc:
                raise Rejected(row["repo"] + " 获取失败，本批次未切换") from exc
            write(meta, {"repo": row["repo"], "sha": sha, "sha256": checksum})
        return {"repo": row["repo"], "sha": sha, "sha256": checksum,
                "release": row["release"] if row["target"] == sha else None}

    def snapshot(self):
        state = self.state()
        groups, sources = inventory(self.ledger)
        watch_file = self.root / "first-seen.json"
        watch = read(watch_file) if watch_file.exists() else {}
        added = {r: {"target": x["target"], "release": x["release"]} for r, x in sources.items()
                 if x["target"] and r not in watch}
        if added:
            watch.update(added)
            write(watch_file, watch)
        refs = collections.defaultdict(list)
        for g in groups:
            for row in g["rows"]:
                refs[row["repo"]].append(g["id"])
        for g in groups:
            latest = 0
            for row in g["rows"]:
                repo = row["repo"]
                key = g["id"] + ":" + repo
                row.update(sources[repo], key=key, related=refs[repo])
                history = state["history"].get(key, [])
                last = history[-1] if history else {}
                active = last.get("pin")
                prev = history[-2]["pin"] if len(history) >= 2 else None
                last_change = last.get("generation", 0)
                latest = max(latest, last_change)
                old = watch.get(repo, {})
                base = active["sha"] if active else old.get("target")
                tag = (active or old).get("release")
                changed = bool(row["target"] and base and row["target"] != base)
                rel = bool(row["release"] and tag != row["release"])
                row.update(current=active["sha"] if active else None, previous=prev["sha"] if prev else None,
                           baseline=base, changed=changed, release_changed=rel, generation=last_change,
                           selectable=g["status"] != "hold" and bool(row["target"]) and
                                      (not active or changed),
                           rollback=last_change > 0)
            g["undo"] = [r["key"] for r in g["rows"] if latest and r["generation"] == latest]
        ver = fingerprint([state["generation"], [{**g, "rows": [
            {k: v for k, v in row.items() if k != "time"} for row in g["rows"]]} for g in groups]])
        return {"version": ver, "generation": state["generation"], "groups": groups,
                "events": state["events"][-12:][::-1], "repo_count": len(sources), "request": state["request"]}

    def publish(self):
        with self.lock("report"):
            report = self.snapshot()
            write(self.site / "combination-versions.json", report, True)
            return report

    def commit(self, state, request, changes):
        directory = self.releases / uuid.uuid4().hex
        directory.mkdir(mode=0o700)
        link = self.root / (".current-" + directory.name)
        try:
            state["request"] = request
            state["events"] = (state["events"] + [{"at": now(), "action": request["action"],
                                "id": request["id"], "changes": changes}])[-50:]
            for key, items in state["history"].items():
                if not items:
                    continue
                pin = items[-1]["pin"]
                archive = self.object_path(pin["repo"], pin["sha"])
                if not archive.is_file() or (key in changes and digest(archive) != pin["sha256"]):
                    raise Rejected("源码包缺失或校验失败，保留原版本")
                group, repo = key.split(":", 1)
                if not IDENT.fullmatch(group) or repo != pin["repo"]:
                    raise Rejected("版本归属校验失败")
                folder = directory / group
                folder.mkdir(exist_ok=True)
                filename = repo.replace("/", "--") + "-" + fingerprint(repo)[:8] + ".tar.gz"
                os.symlink(os.path.relpath(archive, folder), folder / filename)
            write(directory / "manifest.json", state)
            link.symlink_to(Path("releases") / directory.name)
            os.replace(link, self.root / "current")
        except BaseException:
            link.unlink(missing_ok=True)
            shutil.rmtree(directory)
            raise

    def mutate(self, request, seed=False):
        with self.lock("write", wait=False):
            state = self.state()
            with self.lock("report"):
                report = self.snapshot()
            rows = {r["key"]: r for g in report["groups"] for r in g["rows"]}
            if seed:
                if state["events"]:
                    raise Rejected("已初始化")
                keys = [k for k, r in rows.items() if r["repo"] in INITIAL
                        and (k.startswith("stack-cpa-native:") or k.startswith("projects-"))]
                request = {"action": "seed", "id": uuid.uuid4().hex, "keys": keys}
            else:
                if not isinstance(request, dict) or set(request) != {"action", "version", "keys", "id"}:
                    raise Rejected("请求格式错误")
                if not isinstance(request["id"], str) or not re.fullmatch("[0-9a-f]{32}", request["id"]):
                    raise Rejected("请求标识错误")
                if state["request"] == request:
                    return self.publish()
                if request["version"] != report["version"]:
                    raise Rejected("组合或上游版本已变化，请刷新后重新勾选")
                keys = request["keys"]
                if request["action"] not in ("update", "rollback") or not isinstance(keys, list):
                    raise Rejected("不支持的操作")
            if (not keys or not all(isinstance(k, str) and k in rows for k in keys)
                    or len(set(keys)) != len(keys)):
                raise Rejected("选择为空、重复或不在当前台账中")
            action = request["action"]
            flag = "rollback" if action == "rollback" else "selectable"
            if not seed and not all(rows[k][flag] for k in keys):
                raise Rejected("包含冻结、无更新或没有回滚点的组件")
            changes = {}
            if not seed:
                state["generation"] += 1
            for key in keys:
                row = rows[key]
                history = state["history"].setdefault(key, [])
                old = history[-1]["pin"]["sha"] if history else None
                if action == "rollback":
                    history.pop()
                else:
                    path, sha = (None, row["target"])
                    if seed:
                        source, sha = INITIAL[row["repo"]]
                        path = SEEDS / source
                    pin = self.pin(row, sha, path)
                    history.append({"generation": state["generation"], "pin": pin})
                changes[key] = {"before": old, "after": history[-1]["pin"]["sha"] if history else None}
            with self.lock("report"):
                if self.snapshot()["version"] != report["version"]:
                    raise Rejected("下载期间上游或组合已变化，本批次未切换")
                self.commit(state, request, changes)
            return self.publish()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("seed", "report", "panel"))
    cmd = parser.parse_args().mode
    os.umask(0o077)
    try:
        store = Store()
        if cmd == "seed":
            report = store.mutate(None, seed=True)
        elif cmd == "report":
            report = store.publish()
        else:
            request = json.loads(sys.stdin.buffer.read(65537))
            if request == {"action": "status"}:
                with store.lock("report"):
                    report = store.snapshot()
            else:
                report = store.mutate(request)
            assets = {key: read(SITE / key) for key in ASSETS if (SITE / key).is_file()}
            print(json.dumps({"report": report, "assets": assets}, separators=(",", ":")))
            return
        print("combinations:", len(report["groups"]), "repositories:", report["repo_count"])
    except Rejected as exc:
        print(json.dumps({"error": str(exc)}))
        return 2
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        print(json.dumps({"error": "服务器未能完成校验，请刷新核对版本和记录"}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
