"""Launch only new networkless copies of locked images. No production data or ports."""

import argparse
import hashlib
import json
import os
import secrets
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
GROUPS = {"01.01": "01", "08.01": "14", "04.01": "10", "01.06": "01"}
PLUGIN = "b0c15614d9d18468238dab34f368feb836cf7da0a0aab84750ccbe7e29c8a59a"


def docker(*args):
    return subprocess.check_output(["docker", *args], timeout=40).decode().strip()


def cpa_config(plug, keys, flow):
    # Deliberately use block YAML for the plugin reader. No provider accounts.
    text = f"""config-version: 8
server:
  port: 8317
  host: "127.0.0.1"
management:
  secret-key: "{keys["admin"]}"
  allow-remote: false
  disable-control-panel: true
  disable-auto-update-panel: true
access:
  api-keys: ["{keys["a"]}", "{keys["b"]}"]
oauth:
  auth-dir: /tmp/fake-auth
routing:
  retry:
    request-retry: 0
  cooldown:
    disable-cooling: true
api-keys:
  openai-compatibility:
    - name: "lab"
      base-url: "http://127.0.0.1:19400/v1"
      keys:
        - api-key: "{keys["mock"]}"
      models:
        - name: "oaei-demo"
"""
    if plug:
        text += """plugins:
  enabled: true
  dir: plugins
  configs:
    antigravity-priority:
      enabled: true
"""
    if flow:
        text = text.replace(
            "    antigravity-priority:\n      enabled: true\n",
            '    antigravity-priority: {"enabled":true}\n',
        )
    return text


@contextmanager
def isolated(root, group, image, flow=False):
    keys = {k: secrets.token_hex(24) for k in ("admin", "a", "b", "mock")}
    with tempfile.TemporaryDirectory() as td:
        p = Path(td)
        env = {}
        args = [
            "--network",
            "none",
            "--pull",
            "never",
            "--cap-drop",
            "ALL",
            "--security-opt",
            "no-new-privileges",
            "--cpus",
            "0.8",
            "--memory",
            "850m",
            "--pids-limit",
            "192",
            "--log-opt",
            "max-size=5m",
            "--log-opt",
            "max-file=2",
            "--label",
            "io.oaei.offline=true",
            "--no-healthcheck",
        ]
        plugin = group == "01.06"
        if group.startswith("01"):
            cfg = p / "config.yaml"
            cfg.write_text(cpa_config(plugin, keys, flow))
            args += ["-v", f"{cfg}:/CLIProxyAPI/config.yaml:ro"]
            if plugin:
                path = root / "assets/antigravity-priority.so"
                if hashlib.sha256(path.read_bytes()).hexdigest() != PLUGIN:
                    raise RuntimeError("unknown plugin digest")
                args += ["-v", f"{path}:/CLIProxyAPI/plugins/{path.name}:ro"]
            env.update(GOMAXPROCS="2")
        elif group == "04.01":
            env.update(
                DATA_DIR="/app/data",
                REQUIRE_API_KEY="true",
                JWT_SECRET=secrets.token_hex(32),
                API_KEY_SECRET=secrets.token_hex(32),
                STORAGE_ENCRYPTION_KEY=secrets.token_hex(32),
                INITIAL_PASSWORD=keys["admin"],
                HOSTNAME="0.0.0.0",
                PORT="20128",
                APP_BIND_HOST="0.0.0.0",
                DASHBOARD_PORT="20128",
                API_PORT="20129",
                LIVE_WS_PORT="20132",
                NODE_OPTIONS="--max-old-space-size=420",
                NEXT_TELEMETRY_DISABLED="1",
                OMNIROUTE_MEMORY_MB="512",
            )
        else:
            env.update(
                API_KEY=keys["a"],
                WEB_PASSWORD=keys["admin"],
                ABV_BIND_LOCAL_ONLY="false",
                ABV_DATA_DIR="/root/.antigravity_tools",
            )
        envfile = p / "offline.env"
        envfile.write_text("".join(f"{k}={v}\n" for k, v in env.items()))
        cid = docker("run", "-d", *args, "--env-file", str(envfile), image)
        try:
            info = json.loads(docker("inspect", cid))[0]
            if (
                info["Image"] != image
                or info["HostConfig"]["NetworkMode"] != "none"
                or info["HostConfig"]["PortBindings"]
            ):
                raise RuntimeError("isolation check failed")
            pid = info["State"]["Pid"]
            if (
                pid < 2
                or os.stat(f"/proc/{pid}/ns/net").st_ino == os.stat("/proc/self/ns/net").st_ino
            ):
                raise RuntimeError("no private loopback")
            yield cid, pid, keys
        finally:
            docker("rm", "-fv", cid)


def probe(root, group, image, mode):
    with isolated(root, group, image, mode == "flow") as (cid, pid, keys):
        cmd = [
            "nsenter",
            "--target",
            str(pid),
            "--net",
            sys.executable,
            "-I",
            "-B",
            str(HERE / "probe.py"),
            group,
            mode,
        ]
        result = subprocess.run(
            cmd,
            check=False,
            input=json.dumps(keys),
            text=True,
            capture_output=True,
            timeout=305,
        )
        logs = subprocess.run(
            ["docker", "logs", cid],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=7,
            check=True,
        ).stdout
        if result.returncode:
            print(result.stderr[-1100:], file=sys.stderr)
            raise RuntimeError(f"{group} probe failed")
        res = json.loads(result.stdout)
        if group == "01.06":
            res["plugin"] = {
                "loaded": b"plugin loaded plugin_id=antigravity-priority" in logs,
                "registration_errors": logs.count(b"plugin.register failed"),
                "config_parse_error": b"load register config: parse config" in logs,
                "sha256": PLUGIN,
            }
        res.update(image=image, network="none", group=group)
        if mode == "full" and res.get("privacy_tag"):
            marker = res.pop("privacy_tag").encode()
            res["console_marker"] = marker in logs
            res["store_scan"] = scan(cid, group, marker)
        return res


def scan(cid, group, marker):
    # Inspect only the temporary app's own log/state files. Do not export raw files.
    roots = {
        "01.01": ["/CLIProxyAPI/logs", "/CLIProxyAPI/data"],
        "08.01": ["/root/.antigravity_tools"],
        "04.01": ["/app/data"],
        "01.06": ["/CLIProxyAPI/logs", "/CLIProxyAPI/data"],
    }
    code = 'for d in "$@"; do if test -d "$d"; then find "$d" -type f -size -33554432c -print; fi; done'
    names = docker("exec", cid, "sh", "-c", code, "sh", *roots[group]).splitlines()
    hits = []
    for name in names:
        if not name.startswith(tuple(x + "/" for x in roots[group])):
            raise RuntimeError("invalid probe path")
        data = subprocess.check_output(["docker", "exec", cid, "cat", name], timeout=8)
        if marker in data:
            path = Path(name)
            if path.name in {
                "proxy_logs.db",
                "proxy_logs.db-wal",
                "storage.sqlite",
                "storage.sqlite-wal",
                "data.db",
                "data.db-wal",
                "omniroute.db",
                "omniroute.db-wal",
            }:
                hits.append(path.name)
            elif "call_logs" in path.parts and path.suffix == ".json":
                hits.append("call_logs/*.json")
            else:
                hits.append("database" if ".db" in name or "sqlite" in name else "log/data")
    return {"files": len(names), "hits": hits}


def check_variant(parent, manifest):
    from omni.build import PARENT, recipe

    record = json.loads(manifest.read_text())
    image = record["image"]
    if parent != PARENT or record["parent"] != parent or record["recipe"] != recipe():
        raise ValueError("unexpected variant parent or recipe")
    info = json.loads(docker("image", "inspect", image))[0]
    if (
        info["Id"] != image
        or info["Parent"] != parent
        or info["Config"]["Labels"].get("io.oaei.recipe") != record["recipe"]
    ):
        raise ValueError("unexpected derived image")
    return image


def main():
    os.umask(0o077)
    arg = argparse.ArgumentParser(description=__doc__)
    arg.add_argument("--root", type=Path, required=True)
    arg.add_argument("--out", type=Path, required=True)
    arg.add_argument("--mode", choices=("flow", "smoke", "full"), default="full")
    arg.add_argument("--variant", type=Path, help="offline OmniRoute build manifest")
    arg.add_argument("groups", nargs="*")
    opts = arg.parse_args()
    if opts.variant and opts.groups != ["04.01"]:
        raise ValueError("variant applies only to OmniRoute")
    root = opts.root.resolve()
    lock = json.loads((root / "images.lock.json").read_text())
    opts.out.mkdir(exist_ok=True, parents=True)
    for group in opts.groups or (["01.06"] if opts.mode == "flow" else list(GROUPS)):
        if opts.mode == "flow" and group != "01.06":
            raise ValueError("flow control only applies to Priority")
        image = lock[GROUPS[group]]["id"]
        if opts.variant:
            image = check_variant(image, opts.variant)
        if docker("image", "inspect", image, "--format", "{{.Id}}") != image:
            raise ValueError("locked image missing")
        t = time.monotonic()
        res = probe(root, group, image, opts.mode)
        if group == "04.01" and opts.mode == "full":
            # Remove cooldown and retry state between unrelated faults, retaining it within each.
            for scenario in ("S9", "S10", "S4", "S8-auth", "S8-deny"):
                item = probe(root, group, image, scenario)
                first = item["cases"]["S0"]
                if first["up"] != 1 or not (first["echo"] or first.get("followup", {}).get("ok")):
                    raise RuntimeError("no mock for " + scenario)
                res.setdefault("warmup", {})[scenario] = item["cases"]["S0"]
                res["cases"].setdefault(scenario.split("-")[0], {}).update(
                    item["cases"][scenario.split("-")[0]]
                )
                print("isolated", scenario, flush=True)
        res["time"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        res["mode"] = opts.mode
        suffix = "-revised" if opts.variant else ""
        file = opts.out / (group + "-" + opts.mode + suffix + ".json")
        file.write_text(json.dumps(res, ensure_ascii=False, indent=2) + "\n")
        print(
            file.name,
            round(time.monotonic() - t, 1),
            "s",
            res.get("setup"),
            res.get("plugin", ""),
            flush=True,
        )


if __name__ == "__main__":
    main()
