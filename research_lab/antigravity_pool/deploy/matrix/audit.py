#!/usr/bin/env python3
"""Read back this matrix from Docker and local HTTP. Emit only public fields."""

import base64
import json
import re
import socket
import sys
from datetime import UTC, datetime
from http.client import HTTPConnection, HTTPException
from http.cookies import SimpleCookie
from urllib.parse import quote, urljoin, urlsplit

if __package__:
    from .matrix import HANDOFF, ROOT, check_revision, deployment_groups, read, run
else:
    from matrix import HANDOFF, ROOT, check_revision, deployment_groups, read, run


def verify(ok, what):
    if not ok:
        raise ValueError(what)


def fetch(a, path, headers=None):
    c = HTTPConnection("127.0.0.1", a["port"], timeout=10)
    try:
        c.request("GET", path, headers=headers or {})
        r = c.getresponse()
        body = r.read(12 << 20)
        verify(r.getheader("X-OAEI-Group") == a["code"], "wrong entry header")
        return r, body
    finally:
        c.close()


def page(n, a, private):
    root = "http://127.0.0.1:" + str(a["port"])
    path, headers, history = a["path"], {"Accept": "text/html"}, []
    for _ in range(6):
        r, body = fetch(a, path, headers)
        history.append(r.status)
        if r.status == 401 and len(history) == 1:
            if n == 4:
                user = ("admin:" + private["management"]).encode()
                headers["Authorization"] = "Basic " + base64.b64encode(user).decode()
                continue
            if n == 13:
                # Send the one-time local sign-in request only to this group.
                path = "/?k=" + quote(private["management"], safe="")
                continue
        if r.status in (301, 302, 303, 307, 308):
            redirect = urlsplit(urljoin(root + path, r.getheader("Location")))
            verify(
                redirect.scheme == "http" and redirect.netloc == urlsplit(root).netloc, "external redirect"
            )
            path = redirect.path + ("?" + redirect.query if redirect.query else "")
            if n == 13:
                jar = SimpleCookie(r.getheader("Set-Cookie", ""))
                verify(bool(jar), "no web session")
                headers["Cookie"] = "; ".join(k + "=" + v.value for k, v in jar.items())
            continue
        verify(
            r.status == 200 and "text/html" in r.getheader("Content-Type", "") and b"<html" in body.lower(),
            "invalid page",
        )
        verify((history[0] == 401) == (n in (4, 13)), "unexpected login gate")
        if n == 3:
            verify(r.getheader("X-CPAMP-Route-Owner") == "manager", "invalid CPAMP route")
        if n == 4:
            info, payload = fetch(a, "/api/accounts", headers)
            verify(info.status == 200 and json.loads(payload).get("mode") == "api", "CPA API not linked")
        return history
    raise ValueError("redirect loop")


def inspect_group(g, containers, networks, used, keys, images):
    a, n = g["access"], g["sequence"]
    folder = ROOT / "groups" / f"{n:02}"
    project = "oaei-" + a["code"].lower().replace(".", "-")
    record = read(folder / "reservation.json")
    verify(
        record == dict(a, group_id=g["group_id"], project=project, credential_slot=g["credential_slot"]),
        "reservation drift",
    )
    members = [c for c in containers if c["Config"]["Labels"]["io.oaei.group"] == g["group_id"]]
    if n in HANDOFF:
        verify(not members, "reserved group claimed")
        with socket.socket() as s:
            s.bind(("127.0.0.1", a["port"]))
        return {"state": "reserved", "reason": HANDOFF[n], "services": []}
    private = read(folder / "private.json")
    if n == 15:
        # AIClient2API issues its own console credential on first start.
        password_file = folder / "initial-admin.txt"
        verify(password_file.stat().st_mode & 0o077 == 0, "insecure mode")
        private["management"] = password_file.read_text().strip()
    verify((folder / "private.json").stat().st_mode & 0o077 == 0, "insecure mode")
    for field in ("management", "client"):
        verify(private[field] and private[field] not in keys, "reused secret")
        keys.add(private[field])
    services = read(folder / "compose.json")["services"]
    seen = set()
    for c in members:
        labels, state = c["Config"]["Labels"], c["State"]
        role = labels["com.docker.compose.service"]
        verify(
            labels["com.docker.compose.project"] == project
            and labels["io.oaei.code"] == a["code"]
            and labels["io.oaei.port"] == str(a["port"]),
            "mismatched group ownership",
        )
        verify(
            role not in seen and c["Image"] == images[services[role]["image"]],
            "duplicate role or wrong image",
        )
        seen.add(role)
        verify(
            state["Running"]
            and not state["Restarting"]
            and not state["Paused"]
            and state.get("Health", {}).get("Status", "healthy") == "healthy",
            "unhealthy service",
        )
        verify(
            not c["HostConfig"]["Privileged"]
            and "ALL" in c["HostConfig"]["CapDrop"]
            and any(v.startswith("no-new-privileges") for v in c["HostConfig"]["SecurityOpt"]),
            "unsafe privileges",
        )
        attached = c["NetworkSettings"]["Networks"]
        expected = {project + "_private"}
        if role == "entry":
            expected.add(project + "_front")
        verify(set(attached) == expected, "network membership")
        for name in expected:
            net = networks[name]
            verify(net["Internal"] == name.endswith("_private"), "network isolation")
            verify(set(net["Containers"]).issubset({m["Id"] for m in members}), "foreign member")
        ports = {p: v for p, v in c["NetworkSettings"]["Ports"].items() if v}
        desired = {"8080/tcp": [{"HostIp": "127.0.0.1", "HostPort": str(a["port"])}]}
        verify(ports == (desired if role == "entry" else {}), "port binding")
        for m in c["Mounts"]:
            if m["Type"] not in ("bind", "volume"):
                continue
            src = m["Source"]
            if m["Type"] == "bind":
                verify(
                    not m["RW"] and (src.startswith((str(folder) + "/", str(ROOT / "assets") + "/"))),
                    "unsafe bind",
                )
            else:
                verify(used.setdefault(src, project) == project, "shared volume")
    verify(seen == set(services) and {"entry", "app"} <= seen, "unexpected services")
    return {"state": "verified", "services": sorted(seen), "http": page(n, a, private)}


def main():
    groups = deployment_groups(read(ROOT / "test-groups.json"))
    verify(
        len(groups)
        == len({g["group_id"] for g in groups})
        == len({g["credential_slot"] for g in groups})
        == 17,
        "group identity",
    )
    lock = read(ROOT / "images.lock.json")
    check_revision(lock)
    images = {i["ref"]: i["id"] for i in lock.values()}
    for n in (10, 17):
        spec = read(ROOT / "groups" / str(n) / "compose.json")
        verify(spec["services"]["app"]["image"] == lock[str(n)]["ref"], "incorrect OmniRoute build")
    ids = run("docker", "ps", "-aq", "--filter", "label=io.oaei.group").splitlines()
    containers = json.loads(run("docker", "inspect", *ids)) if ids else []
    names = sorted({name for c in containers for name in c["NetworkSettings"]["Networks"]})
    networks = (
        {n["Name"]: n for n in json.loads(run("docker", "network", "inspect", *names))} if names else {}
    )
    verify(
        {c["Config"]["Labels"]["io.oaei.group"] for c in containers} <= {g["group_id"] for g in groups},
        "unexpected matrix container",
    )
    used, keys, rows = {}, set(), []
    for g in groups:
        a = g["access"]
        row = {
            "sequence": g["sequence"],
            "group_id": g["group_id"],
            "code": a["code"],
            "port": a["port"],
            "path": a["path"],
        }
        try:
            row.update(inspect_group(g, containers, networks, used, keys, images))
        except (ValueError, OSError, KeyError, TypeError, HTTPException) as exc:
            reason = (
                str(exc)
                if type(exc) is ValueError and re.fullmatch("[a-zA-Z ]{1,36}", str(exc))
                else type(exc).__name__
            )
            print(a["code"], reason, file=sys.stderr)
            row.update(state="failed", reason="检查未通过，入口暂停。")
        # The local app can be healthy before its separate HTTPS name is issued.
        if row["code"] == "AGY-04.02" and (ROOT / "https/hold-AGY-04.02").exists():
            row["https_pending"] = True
        rows.append(row)
    ok = not any(r["state"] == "failed" for r in rows)
    print(
        json.dumps(
            {
                "observed_at": datetime.now(UTC).isoformat(timespec="seconds"),
                "check_scope": "server_loopback",
                "server_name": socket.gethostname().split(".")[0].lower(),
                "isolation_passed": ok,
                "provider_tested": False,
                "containers": len(ids),
                "networks": len(names),
                "volumes": len(used),
                "groups": rows,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return not ok


if __name__ == "__main__":
    raise SystemExit(main())
