#!/usr/bin/env python3
"""Install a user SSH tunnel for a verified AGY server. No local HTTP server."""

import argparse
import json
import os
import plistlib
import re
import socket
import subprocess
import sys
import time
from http.client import HTTPConnection, HTTPException
from pathlib import Path

LABEL = "org.lickjcr.oaei.matrix-ssh"
PLIST = Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"
VIEW = "http://{node}.localhost:18500/"
BASE = [
    "-o",
    "BatchMode=yes",
    "-o",
    "StrictHostKeyChecking=yes",
    "-o",
    "ForwardAgent=no",
    "-o",
    "ConnectTimeout=10",
    "-o",
    "ControlMaster=no",
    "-o",
    "ControlPath=none",
]


def ports_for(node, audit):
    if (
        audit.get("server_name") != node
        or not audit.get("isolation_passed")
        or audit.get("check_scope") != "server_loopback"
    ):
        raise ValueError("Host or audit mismatch")
    rows = audit["groups"]
    if len(rows) != 16 or {r["port"] for r in rows} != set(range(18501, 18517)):
        raise ValueError("Unexpected port reservations")
    if any(r["state"] not in ("verified", "reserved") for r in rows):
        raise ValueError("Unverified entry")
    return [18500] + sorted(r["port"] for r in rows if r["state"] == "verified")


def forwarding(ports):
    args = [
        "-N",
        "-T",
        "-o",
        "ExitOnForwardFailure=yes",
        "-o",
        "GatewayPorts=no",
        "-o",
        "ServerAliveInterval=25",
        "-o",
        "ServerAliveCountMax=3",
    ]
    for port in ports:
        args.extend(["-L", f"127.0.0.1:{port}:127.0.0.1:{port}"])
    return args


def online(node):
    client = HTTPConnection("127.0.0.1", 18500, timeout=3)
    try:
        client.request("GET", "/", headers={"Host": node + ".localhost:18500"})
        r = client.getresponse()
        return r.status == 200 and r.getheader("X-OAEI-Node") == node and node.encode() in r.read()
    except (OSError, HTTPException):
        return False
    finally:
        client.close()


def main():
    if sys.platform != "darwin" or os.getuid() == 0:
        raise SystemExit("Run as the Mac login user")
    parser = argparse.ArgumentParser()
    parser.add_argument("node", help="Expected server short hostname")
    parser.add_argument("destination", help="Existing SSH alias or user@host")
    parser.add_argument("--identity", type=Path)
    parser.add_argument("--port", type=int, default=None)
    conf = parser.parse_args()
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,62}", conf.node) or not re.fullmatch(
        r"(?:[a-zA-Z0-9_][a-zA-Z0-9_-]*@)?[a-zA-Z0-9][a-zA-Z0-9.-]*", conf.destination
    ):
        parser.error("Invalid hostname or SSH destination")
    cmd = ["/usr/bin/ssh", *BASE]
    if conf.identity:
        cmd.extend(["-o", "IdentitiesOnly=yes", "-i", str(conf.identity.expanduser().resolve(strict=True))])
    if conf.port is not None:
        if not 1 <= conf.port <= 65535:
            parser.error("Invalid SSH port")
        cmd.extend(["-p", str(conf.port)])
    check = [
        "-o",
        "ClearAllForwardings=yes",
        "-T",
        conf.destination,
        'test "$(hostname -s)" = ' + conf.node + " && cat /data/oaei-agy-pool/matrix-v1/audit.json",
    ]
    audit = json.loads(subprocess.check_output([*cmd, *check], timeout=25))
    ports = ports_for(conf.node, audit)
    effective = subprocess.check_output([*cmd, "-G", conf.destination], text=True, timeout=12)
    if any(
        line.startswith(("localforward ", "remoteforward ", "dynamicforward "))
        for line in effective.splitlines()
    ):
        raise SystemExit("SSH profile has additional forwards. Use a dedicated profile.")
    job = {
        "Label": LABEL,
        "ProgramArguments": [*cmd, *forwarding(ports), conf.destination],
        "RunAtLoad": True,
        "KeepAlive": True,
        "ThrottleInterval": 30,
    }
    if PLIST.is_symlink():
        raise SystemExit("Unexpected LaunchAgent symlink")
    if PLIST.exists():
        if plistlib.loads(PLIST.read_bytes()) != job:
            raise SystemExit("Different LaunchAgent already exists")
        if online(conf.node):
            print(VIEW.format(node=conf.node))
            return
    for port in ports:
        with socket.socket() as s:
            s.bind(("127.0.0.1", port))
    PLIST.parent.mkdir(parents=True, exist_ok=True)
    new = not PLIST.exists()
    if new:
        with PLIST.open("xb") as f:
            os.fchmod(f.fileno(), 0o600)
            plistlib.dump(job, f)
    domain = f"gui/{os.getuid()}"
    loaded = False
    try:
        subprocess.run(["/bin/launchctl", "bootstrap", domain, str(PLIST)], check=True)
        loaded = True
        for _ in range(20):
            if online(conf.node):
                print(VIEW.format(node=conf.node), len(ports) - 1, "application forwards")
                return
            time.sleep(1)
        raise SystemExit("SSH tunnel did not return the expected navigation host")
    except (SystemExit, KeyboardInterrupt, subprocess.SubprocessError, OSError):
        if loaded:
            subprocess.run(["/bin/launchctl", "bootout", domain + "/" + LABEL], check=False)
        if new:
            PLIST.unlink(missing_ok=True)
        raise


if __name__ == "__main__":
    main()
