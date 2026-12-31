#!/usr/bin/env python3
"""Install the private OAEI operator for the signed-in macOS user."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import plistlib
import shutil
import subprocess
import sys
import tempfile
import time
from urllib.request import ProxyHandler, build_opener

LABEL = "org.lickjcr.oaei.panel"
REPO = Path(__file__).resolve().parents[3]
FILES = [REPO / "research_lab/antigravity_pool/scripts/panel_operator.py"]
FILES += [REPO / "site" / name for name in ("index.html", "taxonomy.html", "updates.css", "updates.js")]
ROOT = Path.home() / "Library/Application Support/OAEI/panel"
AGENT = Path.home() / "Library/LaunchAgents" / (LABEL + ".plist")
DOMAIN = f"gui/{os.getuid()}"
SERVICE = DOMAIN + "/" + LABEL


def ctl(*args, check=True):
    return subprocess.run(["/bin/launchctl", *args], check=check, stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL, timeout=20).returncode


def replace(data):
    with tempfile.NamedTemporaryFile(dir=AGENT.parent, delete=False) as f:
        f.write(data)
    os.replace(f.name, AGENT)


def main():
    if sys.platform != "darwin" or not os.getuid():
        sys.exit("Run as the signed-in Mac user.")
    os.umask(0o077)
    ROOT.mkdir(parents=True, exist_ok=True)
    AGENT.parent.mkdir(parents=True, exist_ok=True)
    previous = AGENT.read_bytes() if AGENT.is_file() else None
    if previous:
        props = plistlib.loads(previous)
        if props.get("Label") != LABEL or not any(s.startswith(str(ROOT) + "/") for s in props["ProgramArguments"]):
            sys.exit("Unknown launch agent, leaving it intact")
    live = ctl("print", SERVICE, check=False) == 0
    if live and not previous:
        sys.exit("A different job already owns the service label")
    if not live:
        import socket
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1",18401)) == 0:
                sys.exit("Port 18401 is already in use")
    release = ROOT / hashlib.sha256(b"".join(p.read_bytes() for p in FILES)).hexdigest()[:20]
    if not release.exists():
        build = Path(tempfile.mkdtemp(dir=ROOT))
        for src in FILES:
            shutil.copyfile(src, build / src.name)
        os.replace(build, release)
    for src in FILES:
        if (release / src.name).read_bytes() != src.read_bytes():
            sys.exit("Installed version does not match the checkout")
    python = "/opt/homebrew/bin/python3" if Path("/opt/homebrew/bin/python3").is_file() else sys.executable
    config = {"Label": LABEL, "ProgramArguments": [python, "-I", "-B", str(release / "panel_operator.py"),
              "--site", str(release)], "RunAtLoad": True, "KeepAlive": True, "ThrottleInterval": 10,
              "ProcessType": "Background", "WorkingDirectory": str(release), "Umask": 0o077}
    if live:
        ctl("bootout", SERVICE)
    try:
        replace(plistlib.dumps(config))
        ctl("bootstrap", DOMAIN, str(AGENT))
        opener = build_opener(ProxyHandler({}))
        for _ in range(24):
            try:
                with opener.open("http://127.0.0.1:18401/updates.js", timeout=5) as response:
                    if response.read() == (release / "updates.js").read_bytes():
                        print("Operator ready at http://127.0.0.1:18401/#updates")
                        return
            except OSError:
                time.sleep(.3)
        raise RuntimeError("Operator did not return the expected dashboard")
    except BaseException:
        ctl("bootout", SERVICE, check=False)
        if previous:
            replace(previous)
            if live:
                ctl("bootstrap", DOMAIN, str(AGENT))
        else:
            AGENT.unlink(missing_ok=True)
        raise


if __name__ == "__main__":
    main()
