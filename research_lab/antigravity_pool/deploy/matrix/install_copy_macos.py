#!/usr/bin/env python3
"""Install the clipboard bridge alongside the existing matrix SSH tunnel."""

import argparse
import os
import plistlib
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from install_tunnel_macos import online
from matrix_copy import HERE, LOOPBACK, PORT, ssh_command, validate_request

LABEL = "org.lickjcr.oaei.matrix-copy"
PLIST = Path.home() / "Library/LaunchAgents" / f"{LABEL}.plist"
TARGET = Path.home() / "Library/Application Support/OAEI/matrix-copy"


def ready():
    try:
        with socket.create_connection((LOOPBACK, PORT), timeout=1):
            return True
    except OSError:
        return False


def main():
    if sys.platform != "darwin" or not os.getuid():
        raise SystemExit("Run as the Mac login user")
    parser = argparse.ArgumentParser()
    parser.add_argument("node")
    node = parser.parse_args().node
    validate_request({"node": node, "code": "AGY-01.01", "field": "login"}, node)
    os.umask(0o077)
    ssh_command()
    if not online(node):
        raise SystemExit("Check the authorized matrix SSH tunnel first")
    if PLIST.is_symlink() or PLIST.exists() or TARGET.exists() or TARGET.is_symlink() or ready():
        raise SystemExit("Existing bridge, LaunchAgent or listener. Nothing changed.")
    python = shutil.which("python3") or sys.executable
    job = {
        "Label": LABEL,
        "ProgramArguments": [python, "-I", "-B", str(TARGET / "matrix_copy.py"), node],
        "RunAtLoad": True,
        "KeepAlive": True,
        "ThrottleInterval": 15,
        "Umask": 0o077,
    }
    TARGET.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=TARGET.parent) as folder:
        stage = Path(folder) / "bridge"
        stage.mkdir()
        for name in ("matrix_copy.py", "login.py"):
            shutil.copyfile(HERE / name, stage / name)
        helper = stage / "matrix-paste"
        subprocess.run(
            [
                "/usr/bin/clang",
                "-fobjc-arc",
                "-framework",
                "AppKit",
                str(HERE / "matrix_paste.m"),
                "-o",
                str(helper),
            ],
            check=True,
        )
        subprocess.run([str(helper), "self-test"], check=True)
        stage.rename(TARGET)
    domain = f"gui/{os.getuid()}"
    created = loaded = False
    try:
        with PLIST.open("xb") as f:
            created = True
            plistlib.dump(job, f)
        subprocess.run(["/bin/launchctl", "bootstrap", domain, str(PLIST)], check=True)
        loaded = True
        for _ in range(20):
            time.sleep(0.5)
            if ready():
                print("Clipboard bridge is listening on loopback")
                return
        raise SystemExit("Bridge did not start")
    except (SystemExit, KeyboardInterrupt, subprocess.SubprocessError, OSError):
        if loaded:
            subprocess.run(["/bin/launchctl", "bootout", domain + "/" + LABEL], check=False)
        if created:
            PLIST.unlink(missing_ok=True)
        shutil.rmtree(TARGET)
        raise


if __name__ == "__main__":
    main()
