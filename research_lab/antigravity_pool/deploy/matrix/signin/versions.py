"""Fixed public release metadata and local bundle hints. No provider traffic."""

import http.client
import json
import os
import re
import tempfile
import time
from pathlib import Path

ROOT = Path("/data/oaei-agy-pool/matrix-v1/https")
RUNTIME = Path("/run/oaei-signin")
REPOS = {
    3: "router-for-me/CLIProxyAPI",
    5: "router-for-me/CLIProxyAPIHome",
    14: "lbjlaq/Antigravity-Manager",
}
NAMES = {3: "AGY-01.03", 14: "AGY-08.01"}


def atomic(folder, data, owner=None):
    with tempfile.NamedTemporaryFile(mode="w", dir=folder, delete=False) as f:
        json.dump(data, f, separators=(",", ":"))
        f.flush()
        os.fsync(f.fileno())
        if owner:
            os.fchown(f.fileno(), *owner)
    os.replace(f.name, folder / "versions.json")


def get_release(repo):
    c = http.client.HTTPSConnection("api.github.com", timeout=12)
    try:
        c.request(
            "GET",
            f"/repos/{repo}/releases/latest",
            headers={
                "User-Agent": "OAEI-release-monitor",
                "Accept": "application/vnd.github+json",
            },
        )
        r = c.getresponse()
        if r.status != 200:
            raise ValueError
        body = json.loads(r.read(2_000_000))
        tag = body["tag_name"]
        if (
            not re.fullmatch(r"v?\d{1,4}\.\d{1,4}\.\d{1,5}", tag)
            or body["html_url"] != f"https://github.com/{repo}/releases/tag/{tag}"
            or body["draft"]
            or body["prerelease"]
        ):
            raise ValueError
        return {"latest": tag, "checked": int(time.time())}
    finally:
        c.close()


def static(n, path):
    c = http.client.HTTPConnection("127.0.0.1", 18500 + n, timeout=8)
    try:
        c.request("GET", path, headers={"Accept": "text/html,*/*"})
        resp = c.getresponse()
        if resp.status != 200 or resp.getheader("X-OAEI-Group") != NAMES[n]:
            raise ValueError
        return resp.read(8_000_000).decode("utf-8")
    finally:
        c.close()


def asset_info(n):
    page = static(n, "/console" if n == 3 else "/")
    prefix = "/console/assets/" if n == 3 else "/assets/"
    js = re.search(
        r'(?:src|href)="\.?' + prefix + r'(index-[a-zA-Z0-9_-]+\.js)"', page
    )[1]
    result = {"bundle": prefix + js}
    index = static(n, prefix + js)
    if n == 3:
        fresh = re.search(r"FreshConsolePage-[A-Za-z0-9_-]+\.js", index)[0]
        nested = static(n, prefix + fresh)
        names = re.findall(
            r"\./((?:FreshConsolePage|LegacyConsolePage|FullWebLoginPage|localizedText|stores)-[a-zA-Z0-9_-]+\.(?:js|css))",
            index + nested,
        )
        result["assets"] = [prefix + x for x in dict.fromkeys(names)][:14]
    else:
        result["current"] = re.search(
            r'useState\("(\d+\.\d+\.\d+)"\),\w+=\w+\.useRef\("\d+\.\d+\.\d+-beta', index
        )[1]
    return result


def sync(runtime):
    st = runtime.stat()
    if runtime.is_symlink() or st.st_mode & 0o077 or st.st_uid == 0:
        raise ValueError
    cache = ROOT / "versions.json"
    if cache.is_file():
        atomic(runtime, json.loads(cache.read_text()), (st.st_uid, st.st_gid))


def refresh():
    old = ROOT / "versions.json"
    results = json.loads(old.read_text()) if old.is_file() else {}
    unavailable = []
    for n, repo in REPOS.items():
        entry = results.setdefault(str(n), {})
        if n in NAMES:
            try:
                entry.update(asset_info(n))
            except (
                OSError,
                ValueError,
                TypeError,
                IndexError,
                http.client.HTTPException,
            ):
                entry.pop("current", None)
                entry.pop("assets", None)
                unavailable.append(str(n) + " assets")
        try:
            entry.update(get_release(repo))
        except (OSError, ValueError, KeyError, TypeError, http.client.HTTPException):
            unavailable.append(str(n) + " release")
    atomic(ROOT, results)
    if RUNTIME.is_dir():
        sync(RUNTIME)
    if unavailable:
        raise SystemExit("Metadata unavailable for " + ", ".join(unavailable))


if __name__ == "__main__":
    os.umask(0o077)
    if os.geteuid() or os.uname().nodename.split(".")[0] != "ghelp-app-01":
        raise SystemExit("Wrong host")
    refresh()
