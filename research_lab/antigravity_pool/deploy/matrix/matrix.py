#!/usr/bin/env python3
"""Provision and read back isolated, loopback-only AGY-Pool comparison stacks."""

import argparse
import hashlib
import json
import os
import re
import secrets
import socket
import subprocess
import time
from http.client import HTTPConnection, HTTPException
from pathlib import Path

PORTS = range(18501, 18518)
OMNI = (10, 17)
ROOT = Path("/data/oaei-agy-pool/matrix-v1")
HANDOFF = {7: "管理界面依赖 Tauri 桌面端，尚未确认可独立部署的 Web 管理页。"}
ASSETS = {
    "panel-01.html": "63930daf9177d0796772922d5192db6db75cada7b6415b529a4a21c0fb5e675a",
    "panel-08.html": "4cbea3ba9404586a39e1e7483ef5318c1741e61796ac34c4a445bc10017f7b29",
    "antigravity-priority.so": "b0c15614d9d18468238dab34f368feb836cf7da0a0aab84750ccbe7e29c8a59a",
}


def read(path):
    return json.loads(path.read_text())


def priority_config(settings):
    # The plugin host re-encodes flow mappings as YAML, while Priority
    # interprets a leading "{" as strict JSON. Keep nested maps in block form.
    def block(mapping, indent=""):
        for key, value in mapping.items():
            if not re.fullmatch(r"[a-z][a-z0-9-]*", key):
                raise ValueError("Unexpected CPA configuration key")
            field = f"{indent}{key}:"
            if isinstance(value, dict) and value:
                yield field
                yield from block(value, indent + "  ")
            else:
                yield field + " " + json.dumps(value, ensure_ascii=False)

    return "\n".join(block(settings)) + "\n"


def omni_upstream(target):
    # Apply to every route through each OmniRoute entry, including newly issued client keys.
    # Never replay a POST (an upstream may already have accepted it).
    return (
        f"reverse_proxy app:{target} {{\n"
        "    header_up X-OmniRoute-No-Log true\n"
        "    health_uri /api/health/ping\n"
        "    health_interval 10s\n"
        "    health_timeout 4s\n"
        "    health_fails 2\n"
        "    lb_try_duration 5s\n"
        "    lb_try_interval 250ms\n"
        "    lb_retry_match {\n"
        "      method GET HEAD OPTIONS\n"
        "    }\n"
        "  }"
    )


def apply_policy(number, admin):
    """Publish the group settings via local management APIs, never through a redirect."""
    if number not in (6, 10, 14, 17):
        raise ValueError("No runtime policy for this group")
    port = 18500 + number
    headers = {"Content-Type": "application/json", "Origin": f"http://127.0.0.1:{port}"}
    if number in (6, 14):
        headers["Authorization"] = "Bearer " + admin

    def request(path, body=None, method=None):
        conn = HTTPConnection("127.0.0.1", port, timeout=15)
        try:
            conn.request(
                method or ("GET" if body is None else "POST"),
                path,
                None if body is None else json.dumps(body),
                headers,
            )
            res = conn.getresponse()
            data = res.read()
            if res.status not in (200, 204):
                raise ValueError(f"Group {number} {path} returned {res.status}")
            if path == "/api/auth/login":
                headers["Cookie"] = res.getheader("Set-Cookie", "").split(";")[0]
                if not headers["Cookie"]:
                    raise ValueError("Missing OmniRoute session")
            return json.loads(data) if data and path != "/health" else {}
        finally:
            conn.close()

    # Allow slow starts, but never retry a management login or mutation.
    deadline = time.monotonic() + 60
    while time.monotonic() <= deadline:
        try:
            if number == 6:
                prefix = "/v0/management/plugins/antigravity-priority/"
                for name in ("runtime-config", "diagnostics"):
                    data = request(prefix + name)
                    if not data or not isinstance(data, dict):
                        raise ValueError("Invalid Priority management response")
                return
            if number == 14:
                request("/health")
                break
            if request("/api/health/ping").get("status") == "ok":
                request("/v1/chat/completions", method="OPTIONS")
                break
        except (OSError, HTTPException, ValueError):
            pass
        time.sleep(1)
    else:
        raise ValueError(f"Group {number} not ready")

    if number == 14:
        request("/api/proxy/monitor/toggle", {"enabled": False})
        return

    policy = read(Path(__file__).resolve().parent / "offline" / "policy.json")
    request("/api/auth/login", {"password": admin})
    try:
        previous = request("/api/resilience")
        if request("/api/logs/detail", {"enabled": False}).get("enabled") is not False:
            raise ValueError("OmniRoute detail capture not disabled")
        request("/api/resilience", policy, "PATCH")
        actual = request("/api/resilience")

        def includes(state, wanted):
            if isinstance(wanted, dict):
                return all(includes(state[k], v) for k, v in wanted.items())
            return state == wanted

        if not includes(actual, policy) or (
            previous["requestQueue"]["requestsPerMinute"] != actual["requestQueue"]["requestsPerMinute"]
        ):
            raise ValueError("Unexpected OmniRoute settings")

    finally:
        request("/api/auth/logout", {})
    # A startup check, never a delay or a replay on a user's generation request.
    time.sleep(2.5)
    if request("/api/health/ping").get("status") != "ok":
        raise ValueError("OmniRoute did not stay ready")


def save(path, data, mode=0o600):
    if isinstance(data, dict):
        data = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    if path.exists() and path.read_text() == data:
        return
    temp = path.with_name(f".{path.name}.{os.getpid()}")
    temp.write_text(data)
    temp.chmod(mode)
    temp.replace(path)


def run(*args, cwd=ROOT, timeout=100):
    # Process output may include setup secrets, so return only to the caller.
    return subprocess.run(
        args, cwd=cwd, capture_output=True, text=True, check=True, timeout=timeout
    ).stdout.strip()


def verify_asset(filename):
    item = ROOT / "assets" / filename
    if hashlib.sha256(item.read_bytes()).hexdigest() != ASSETS[filename]:
        raise ValueError("Unexpected release file: " + filename)
    return item


def compose(path, *args):
    return run("docker", "compose", "-f", "compose.json", *args, cwd=path, timeout=170)


def resolve(ref):
    return run("docker", "image", "inspect", ref, "--format", "{{.Id}}")


def deployment_groups(ledger):
    """Keep the 16 research groups intact. A deployed build has its own identity."""
    base = ledger["groups"]
    variants = ledger["deployment_variants"]
    if len(base) != 16 or len(variants) != 1:
        raise ValueError("Incomplete deployment ledger")
    groups = [*base, *variants]
    for key in ("group_id", "credential_slot"):
        if len({g[key] for g in groups}) != len(groups):
            raise ValueError("Duplicate group identity")
    if len({g["l2_id"] for g in base}) != len(base):
        raise ValueError("Duplicate research group")
    for n, g in enumerate(groups, 1):
        code = f"AGY-01.{n:02}" if n <= 7 else f"AGY-{n - 6:02}.01"
        if n == 17:
            code = "AGY-04.02"
        a = g["access"]
        if g["sequence"] != n or a["code"] != code or a["port"] != 18500 + n:
            raise ValueError("Unexpected deployment reservation")
    original, revised = base[9], variants[0]
    if (
        revised["parent_group_id"] != original["group_id"]
        or revised["group_id"] != "test-omniroute-r3"
        or revised["credential_slot"] != "credential-slot-017"
        or revised["access"]["path"] != "/dashboard"
        or any(revised[key] != original[key] for key in ("l1_id", "l2_id"))
    ):
        raise ValueError("Unexpected OmniRoute variant")
    return groups


def check_revision(lock):
    candidate = lock["17"]
    image = json.loads(run("docker", "image", "inspect", candidate["ref"]))[0]
    if (
        image["Id"] != candidate["id"]
        or image["Parent"] != lock["10"]["id"]
        or candidate["id"] == lock["10"]["id"]
        or image["Config"]["Labels"].get("io.oaei.recipe") != candidate["revision"]
    ):
        raise ValueError("Expected the tested OmniRoute R3 image")


def provision(group, lock):
    access = group["access"]
    number, code, port = group["sequence"], access["code"], access["port"]
    if port not in PORTS or port != 18500 + number or not re.fullmatch(r"AGY-\d\d\.\d\d", code):
        raise ValueError("Unexpected reservation")
    if number == 17:
        check_revision(lock)
    project = "oaei-" + code.lower().replace(".", "-")
    folder = ROOT / "groups" / f"{number:02}"
    folder.mkdir(mode=0o700, exist_ok=True)
    record = {
        **access,
        "group_id": group["group_id"],
        "project": project,
        "credential_slot": group["credential_slot"],
    }
    if (folder / "reservation.json").exists() and read(folder / "reservation.json") != record:
        raise ValueError("Reservation mismatch")
    save(folder / "reservation.json", record)
    if number in HANDOFF:
        return "reserved"
    owner = run(
        "docker",
        "ps",
        "-a",
        "--filter",
        f"label=com.docker.compose.project={project}",
        "--format",
        '{{.Label "io.oaei.group"}}',
    )
    if owner and any(v != group["group_id"] for v in owner.splitlines()):
        raise ValueError("Compose project belongs to another group")
    if not owner:
        for resource in ("network", "volume"):
            if (
                run("docker", resource, "ls", "-q", "--filter", f"label=com.docker.compose.project={project}")
                and not (folder / "private.json").is_file()
            ):
                raise ValueError("Unclaimed project resources")
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", port))
    config = folder / "private.json"
    if not config.exists():
        if owner or (folder / "compose.json").exists():
            raise ValueError("Existing project lacks its local secrets")
        save(
            config,
            {
                k: secrets.token_hex(32)
                for k in ("management", "client", "jwt", "database", "encryption", "storage")
            },
        )
    passwords = read(config)
    admin, client = passwords["management"], passwords["client"]
    services, volumes = {}, {}

    def add(name, key, mem=256, env=None, mounts=(), init_caps=False, **opts):
        image = lock[key]
        if resolve(image["ref"]) != image["id"]:
            raise ValueError("Image ID mismatch: " + key)
        spec = {
            "image": image["ref"],
            "pull_policy": "never",
            "restart": "unless-stopped",
            "labels": {"io.oaei.group": group["group_id"], "io.oaei.code": code, "io.oaei.port": str(port)},
            "security_opt": ["no-new-privileges:true"],
            "cap_drop": ["ALL"],
            "networks": ["private"],
            "mem_limit": f"{mem}m",
            "pids_limit": 192,
            "cpus": 0.75,
            "logging": {"driver": "local", "options": {"max-size": "5m", "max-file": "2"}},
        }
        if init_caps:
            spec["cap_add"] = ["SETUID", "SETGID", "CHOWN", "FOWNER", "DAC_OVERRIDE"]
        if env:
            save(folder / (name + ".env"), "".join(f"{k}={v}\n" for k, v in env.items()))
            spec["env_file"] = ["./" + name + ".env"]
        if mounts:
            spec["volumes"] = list(mounts)
            for value in mounts:
                src = value.split(":")[0]
                if "/" not in src:
                    volumes[src] = {}
        spec.update(opts)
        services[name] = spec

    def redis():
        add(
            "redis",
            "redis",
            112,
            mounts=["redisdata:/data"],
            init_caps=True,
            command=[
                "redis-server",
                "--appendonly",
                "yes",
                "--maxmemory",
                "64mb",
                "--maxmemory-policy",
                "noeviction",
            ],
            healthcheck={
                "test": ["CMD", "redis-cli", "ping"],
                "interval": "5s",
                "timeout": "3s",
                "retries": 10,
            },
        )

    def cpa_config(panel=True):
        return {
            "config-version": 8,
            "server": {"host": "0.0.0.0", "port": 8317},
            "management": {
                "secret-key": admin,
                "allow-remote": True,
                "disable-control-panel": not panel,
                "disable-auto-update-panel": True,
            },
            "access": {"api-keys": [client]},
            "oauth": {"auth-dir": "/root/.cli-proxy-api"},
        }

    restart_priority = False
    if number in (1, 2, 4, 6, 8):
        panel = number in (1, 6, 8)
        settings = cpa_config(panel)
        if number == 4:
            # The dashboard reads the native log API of this group only.
            # Do not enable detailed request/response logging.
            settings["observability"] = {
                "logs": {"logging-to-file": True, "logs-max-total-size-mb": 32, "request-log": False}
            }
        mounts = [
            "./config.yaml:/CLIProxyAPI/config.yaml:ro",
            "auth:/root/.cli-proxy-api",
            "logs:/CLIProxyAPI/logs",
            "appdata:/CLIProxyAPI/data",
        ]
        if panel:
            asset = verify_asset("panel-08.html" if number == 8 else "panel-01.html")
            mounts.append(f"{asset}:/CLIProxyAPI/static/management.html:ro")
        if number == 6:
            plugin = verify_asset("antigravity-priority.so")
            mounts.append(f"{plugin}:/CLIProxyAPI/plugins/antigravity-priority.so:ro")
            settings["plugins"] = {
                "enabled": True,
                "dir": "plugins",
                "configs": {"antigravity-priority": {"enabled": True}},
            }
        config_path = folder / "config.yaml"
        config_data = priority_config(settings) if number == 6 else settings
        restart_priority = number == 6 and config_path.exists() and config_path.read_text() != config_data
        save(config_path, config_data)
        add(
            "app" if panel else "cpa",
            "08" if number == 8 else "01",
            224,
            env={"MANAGEMENT_STATIC_PATH": "/CLIProxyAPI/static/management.html", "GOMAXPROCS": "2"},
            mounts=mounts,
        )
        target = 8317
    if number == 2:
        add(
            "app",
            "02",
            192,
            env={
                "HTTP_ADDR": "0.0.0.0:18317",
                "USAGE_DB_PATH": "/data/usage.sqlite",
                "USAGE_COLLECTOR_MODE": "auto",
                "CPA_UPSTREAM_URL": "http://cpa:8317",
                "CPA_MANAGEMENT_KEY": admin,
            },
            mounts=["usage:/data"],
            depends_on=["cpa"],
        )
        target = 18317
    elif number == 3:
        add(
            "app",
            "03",
            512,
            env={"CPAMP_PUBLIC_ORIGIN": "http://entry:8080", "USAGE_COLLECTOR_MODE": "auto"},
            mounts=["cpamp:/data"],
            init_caps=True,
            stop_grace_period="150s",
        )
        target = 18317
    elif number == 4:
        save(folder / "dashboard_logs.py", (ROOT / "dashboard_logs.py").read_text(), 0o644)
        add(
            "app",
            "04",
            192,
            env={
                "WEBUI_HOST": "0.0.0.0",
                "WEBUI_PORT": "5000",
                "WEBUI_DEBUG": "false",
                "CPA_MANAGEMENT_URL": "http://cpa:8317",
                "CPA_MANAGEMENT_KEY": admin,
                "CPA_AUTH_DIR": "/tmp/empty-auth",
            },
            depends_on=["cpa"],
            mounts=["quota:/var/cache/agy", "./dashboard_logs.py:/srv/dashboard/dashboard_logs.py:ro"],
            command=["gunicorn", "--workers", "1", "--threads", "3", "--bind", "0.0.0.0:5000",
                     "dashboard_logs:app"],
            tmpfs=["/tmp:size=16m"],
        )
        target = 5000
    elif number == 5:
        save(
            folder / "cluster.yaml",
            {
                "sqlite": {"path": "/CLIProxyAPIHome/data/home.db"},
                "node": {"port": 8327, "external-ip": "10.210.5.4"},
            },
        )
        save(folder / "config.yaml", cpa_config())
        add(
            "app",
            "05",
            256,
            networks={"private": {"ipv4_address": "10.210.5.4"}},
            env={"GOMAXPROCS": "2", "MANAGEMENT_PASSWORD": admin},
            mounts=[
                "./cluster.yaml:/CLIProxyAPIHome/cluster.yaml:ro",
                "./config.yaml:/CLIProxyAPIHome/config.yaml:ro",
                "homedata:/CLIProxyAPIHome/data",
                "logs:/CLIProxyAPIHome/logs",
                "plugins:/CLIProxyAPIHome/plugins",
            ],
        )
        target = 8327
    elif number == 9:
        settings = cpa_config()
        settings["oauth"]["auth-dir"] = "/data/auth"
        save(folder / "config.yaml", settings, 0o600)
        os.chown(folder / "config.yaml", 10001, 10001)
        add("app", "09", 256, mounts=["rustdata:/data", "./config.yaml:/data/config.yaml:ro"])
        target = 8317
    elif number in (10, 11, 17):
        params = {
            "DATA_DIR": "/app/data",
            "REQUIRE_API_KEY": "true",
            "JWT_SECRET": passwords["jwt"],
            "API_KEY_SECRET": client,
            "STORAGE_ENCRYPTION_KEY": passwords["storage"],
            "INITIAL_PASSWORD": admin,
            "HOSTNAME": "0.0.0.0",
            "PORT": "20128",
            "NODE_OPTIONS": "--max-old-space-size=420",
            "NEXT_TELEMETRY_DISABLED": "1",
        }
        if number in OMNI:
            redis()
            params.update(
                APP_BIND_HOST="0.0.0.0",
                DASHBOARD_PORT="20128",
                API_PORT="20129",
                LIVE_WS_PORT="20132",
                OMNIROUTE_MEMORY_MB="512",
                REDIS_URL="redis://redis:6379",
            )
        add(
            "app",
            str(number),
            704,
            env=params,
            mounts=["appdata:/app/data"],
            init_caps=True,
            depends_on=["redis"] if number in OMNI else [],
        )
        target = 20128
    elif number == 12:
        redis()
        add(
            "postgres",
            "postgres",
            320,
            init_caps=True,
            env={
                "POSTGRES_USER": "sub2api",
                "POSTGRES_DB": "sub2api",
                "POSTGRES_PASSWORD": passwords["database"],
                "PGDATA": "/var/lib/postgresql/data",
            },
            mounts=["pgdata:/var/lib/postgresql"],
            command=["postgres", "-c", "shared_buffers=48MB", "-c", "max_connections=40"],
            healthcheck={
                "test": ["CMD", "pg_isready", "-U", "sub2api"],
                "interval": "5s",
                "timeout": "3s",
                "retries": 20,
            },
        )
        add(
            "app",
            "12",
            384,
            init_caps=True,
            env={
                "AUTO_SETUP": "true",
                "SERVER_HOST": "0.0.0.0",
                "SERVER_PORT": "8080",
                "DATABASE_HOST": "postgres",
                "DATABASE_PORT": "5432",
                "DATABASE_USER": "sub2api",
                "DATABASE_DBNAME": "sub2api",
                "DATABASE_PASSWORD": passwords["database"],
                "DATABASE_SSLMODE": "disable",
                "DATABASE_MAX_OPEN_CONNS": "16",
                "DATABASE_MAX_IDLE_CONNS": "4",
                "REDIS_HOST": "redis",
                "REDIS_PORT": "6379",
                "REDIS_POOL_SIZE": "32",
                "REDIS_MIN_IDLE_CONNS": "2",
                "ADMIN_EMAIL": "admin@agy12.test",
                "ADMIN_PASSWORD": admin,
                "JWT_SECRET": passwords["jwt"],
                "TOTP_ENCRYPTION_KEY": passwords["encryption"],
                "GOMAXPROCS": "2",
            },
            mounts=["appdata:/app/data"],
            depends_on={i: {"condition": "service_healthy"} for i in ("redis", "postgres")},
        )
        target = 8080
    elif number == 13:
        add(
            "app",
            "13",
            320,
            env={
                "MAGPIE_NO_ACCOUNTS": "1",
                "MAGPIE_NO_KEYCHAIN": "1",
                "MAGPIE_WEB_KEY": admin,
                "MAGPIE_NAME": code,
                "GOMAXPROCS": "2",
            },
            mounts=["magpie:/config"],
            command=["web", "--addr", "0.0.0.0:3430", "--no-open"],
        )
        target = 3430
    elif number == 14:
        add(
            "app",
            "14",
            384,
            env={
                "API_KEY": client,
                "WEB_PASSWORD": admin,
                "ABV_BIND_LOCAL_ONLY": "false",
                "ABV_DATA_DIR": "/root/.antigravity_tools",
            },
            mounts=["antigravity:/root/.antigravity_tools"],
            init=True,
        )
        target = 8045
    elif number == 15:
        add(
            "app",
            "15",
            448,
            env={"REQUIRED_API_KEY": client, "NODE_OPTIONS": "--max-old-space-size=300"},
            mounts=["configs:/app/configs", "privatefiles:/app/.private", "plugins:/app/src/plugins-user"],
            init_caps=True,
        )
        target = 3000
    elif number == 16:
        redis()
        add(
            "app",
            "16",
            480,
            env={
                "PORT": "3000",
                "HOST": "0.0.0.0",
                "JWT_SECRET": passwords["jwt"],
                "ENCRYPTION_KEY": passwords["encryption"][:32],
                "ADMIN_USERNAME": "admin",
                "ADMIN_PASSWORD": admin,
                "REDIS_HOST": "redis",
                "REDIS_PORT": "6379",
                "NODE_OPTIONS": "--max-old-space-size=320",
            },
            mounts=["data:/app/data", "logs:/app/logs"],
            init_caps=True,
            depends_on={"redis": {"condition": "service_healthy"}},
        )
        target = 3000

    # Only the front end can publish a port. No application joins another
    # group's network or the host network, and all upstreams remain offline.
    gate = ""
    if number == 4:
        import bcrypt

        if not (folder / "gate.hash").exists():
            save(folder / "gate.hash", bcrypt.hashpw(admin.encode(), bcrypt.gensalt()).decode())
        gate = "basic_auth {\n    admin " + (folder / "gate.hash").read_text() + "\n  }"
    upstream = omni_upstream(target) if number in OMNI else f"reverse_proxy app:{target}"
    caddy = (
        "{\n  admin off\n  auto_https off\n  persist_config off\n}\n:8080 {\n"
        f"  header X-OAEI-Group {code}\n  {gate}\n  {upstream}\n}}\n"
    )
    entry_path = folder / "entry.Caddyfile"
    replaced = number in OMNI and entry_path.is_file() and entry_path.read_text() != caddy
    save(entry_path, caddy, 0o644)
    add(
        "entry",
        "entry",
        64,
        env={"GOMAXPROCS": "1"},
        mounts=["./entry.Caddyfile:/etc/caddy/Caddyfile:ro"],
        ports=[f"127.0.0.1:{port}:8080"],
        networks=["front", "private"],
        depends_on=["app"],
        read_only=True,
        tmpfs=["/data:size=4m", "/config:size=4m", "/tmp:size=4m"],
    )
    doc = {
        "name": project,
        "services": services,
        "volumes": volumes,
        "networks": {
            "private": {"internal": True, "ipam": {"config": [{"subnet": f"10.210.{number}.0/28"}]}},
            "front": {"ipam": {"config": [{"subnet": f"10.210.{number}.16/28"}]}},
        },
    }
    save(folder / "compose.json", doc)
    compose(folder, "config", "--quiet")
    if number == 5 and not (folder / "home-imported").exists():
        compose(
            folder,
            "run",
            "--rm",
            "--no-deps",
            "-T",
            "app",
            "./CLIProxyAPIHome",
            "-config",
            "config.yaml",
            "-import",
        )
        save(folder / "home-imported", "done\n")
    compose(folder, "up", "-d", "--no-build", "--pull", "never")
    # Restart an existing file bind after atomic replacement so it sees the new inode.
    if restart_priority:
        compose(folder, "restart", "app")
    if replaced:
        compose(folder, "restart", "entry")
    if number in (6, 10, 14, 17):
        apply_policy(number, admin)
    return "started"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("numbers", nargs="+", type=int, choices=range(1, 18))
    args = parser.parse_args()
    os.umask(0o077)
    (ROOT / "logs").mkdir(exist_ok=True, mode=0o700)
    (ROOT / "groups").mkdir(exist_ok=True, mode=0o700)
    rows = deployment_groups(read(ROOT / "test-groups.json"))
    groups = {g["sequence"]: g for g in rows}
    lock = read(ROOT / "images.lock.json")
    failures = []
    for n in args.numbers:
        try:
            print(n, provision(groups[n], lock), flush=True)
        except (
            ValueError,
            OSError,
            KeyError,
            ImportError,
            HTTPException,
            subprocess.SubprocessError,
        ) as e:
            failures.append(n)
            message = str(e) if type(e) is ValueError else type(e).__name__
            if isinstance(e, subprocess.CalledProcessError):
                save(ROOT / "logs" / f"failure-{n:02}.log", (e.stderr or "") + "\n" + (e.stdout or ""))
            print(n, "failed", message, flush=True)
    return bool(failures)


if __name__ == "__main__":
    raise SystemExit(main())
