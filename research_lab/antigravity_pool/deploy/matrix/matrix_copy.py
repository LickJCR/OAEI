"""Local, per-user Mac clipboard bridge for the SSH-served matrix."""

import json
import os
import plistlib
import re
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
if __package__:
    from .login import private_text, validate_request
else:
    # The LaunchAgent uses python -I. Only load our own private sibling.
    sys.path.insert(0, str(HERE))
    from login import private_text, validate_request

PORT = 18402
LOOPBACK = "127.0.0.1"
HTTPS_NAV = "https://oaei.it.sc.cn"
TUNNEL = Path.home() / "Library/LaunchAgents/org.lickjcr.oaei.matrix-ssh.plist"
PASTE = HERE / "matrix-paste"
REMOTE = "/usr/bin/python3 -I -B /data/oaei-agy-pool/matrix-v1/login.py"
LOCK = threading.Lock()


def ssh_command():
    # Reuse the operator's existing SSH identity, never a URL or a browser-supplied destination.
    agent = plistlib.loads(private_text(TUNNEL).encode())
    args = agent["ProgramArguments"]
    if (
        agent["Label"] != TUNNEL.stem
        or args[0] != "/usr/bin/ssh"
        or "127.0.0.1:18500:127.0.0.1:18500" not in args
        or not re.fullmatch(r"(?:[a-zA-Z0-9_][a-zA-Z0-9_-]*@)?[a-zA-Z0-9][a-zA-Z0-9.-]*", args[-1])
    ):
        raise ValueError("Unexpected SSH tunnel")
    cmd = [
        "/usr/bin/ssh",
        "-T",
        "-o",
        "BatchMode=yes",
        "-o",
        "StrictHostKeyChecking=yes",
        "-o",
        "ControlMaster=no",
        "-o",
        "ControlPath=none",
        "-o",
        "ClearAllForwardings=yes",
        "-o",
        "ForwardAgent=no",
        "-o",
        "ConnectTimeout=8",
    ]
    if "-i" in args:
        identity = args[args.index("-i") + 1]
        if not Path(identity).is_absolute():
            raise ValueError("Missing identity")
        cmd.extend(["-o", "IdentitiesOnly=yes", "-i", identity])
    if "-p" in args:
        port = int(args[args.index("-p") + 1])
        if not 1 <= port <= 65535:
            raise ValueError("Invalid port")
        cmd.extend(["-p", str(port)])
    return [*cmd, args[-1], REMOTE]


def same_user(peer):
    # A loopback address by itself does not authenticate the Mac login user.
    uid = str(os.getuid())
    lines = subprocess.run(
        [
            "/usr/sbin/lsof",
            "-nP",
            "-b",
            "-w",
            "-a",
            "-u",
            uid,
            f"-iTCP:{peer},18500",
            "-sTCP:ESTABLISHED,LISTEN",
            "-Fpcun",
        ],
        capture_output=True,
        text=True,
        timeout=8,
        check=True,
    ).stdout.splitlines()
    owner = command = None
    client = tunnel = False
    for line in lines:
        if line.startswith("p"):
            owner = command = None
        elif line.startswith("c"):
            command = line[1:]
        elif line.startswith("u"):
            owner = line[1:]
        elif owner == uid and line == f"n{LOOPBACK}:{peer}->{LOOPBACK}:{PORT}":
            client = True
        elif owner == uid and command == "ssh" and line == f"n{LOOPBACK}:18500":
            tunnel = True
    return client and tunnel


def fetch_one(request, node):
    validate_request(request, node)
    response = subprocess.run(
        ssh_command(),
        input=json.dumps(request).encode(),
        capture_output=True,
        timeout=15,
        check=True,
    )
    if len(response.stdout) > 4096:
        raise ValueError("Unexpected reply")
    result = json.loads(response.stdout)
    value = result.pop("value")
    if result != request or not isinstance(value, str) or not 1 <= len(value) <= 2048:
        raise ValueError("Unexpected reply")
    return value.encode("utf8")


def paste(*args, data=b""):
    return subprocess.run(
        [str(PASTE), *args],
        input=data,
        capture_output=True,
        timeout=4,
        check=True,
    ).stdout.strip()


def expire(stamp):
    try:
        paste("expire", stamp)
    except (OSError, subprocess.SubprocessError):
        pass


def landing_value(value, request, node, origin):
    if origin == HTTPS_NAV and request["code"] == "AGY-07.01":
        expected = f"http://agy-07-01.{node}.localhost:18513/?k=".encode()
        if not value.startswith(expected) or not re.fullmatch(rb"[A-Za-z0-9._~%-]+", value[len(expected) :]):
            raise ValueError("Invalid Web link")
        return b"https://agy-07-01.oaei.it.sc.cn/?k=" + value[len(expected) :]
    return value


def copy_login(request, node, origin):
    previous = paste("stamp")
    value = landing_value(fetch_one(request, node), request, node, origin)
    stamp = paste("put", previous, data=value)
    if not stamp.isdigit():
        raise ValueError("Clipboard failure")
    # The native helper checks changeCount before writing and again before clearing.
    timer = threading.Timer(60, expire, args=(stamp,))
    timer.daemon = True
    timer.start()


class ClipboardHandler(BaseHTTPRequestHandler):
    timeout = 5

    def log_message(self, *args):
        pass

    def trusted(self):
        return (
            self.client_address[0] == LOOPBACK
            and self.path == "/v1/copy"
            and self.headers.get_all("Host") == [f"{LOOPBACK}:{PORT}"]
            and self.headers.get_all("Origin") in ([self.server.origin], [HTTPS_NAV])
            and self.headers.get_all("Sec-Fetch-Mode") == ["cors"]
        )

    def finish_request(self, status, *, cors=False):
        body = b'{"ok":true}' if status == 200 else b'{"ok":false}' if status != 204 else b""
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if cors:
            self.send_header("Access-Control-Allow-Origin", self.headers["Origin"])
            self.send_header("Vary", "Origin")
            if status == 204:
                self.send_header("Access-Control-Allow-Methods", "POST")
                self.send_header("Access-Control-Allow-Headers", "Content-Type, X-OAEI-Copy")
                if self.headers.get("Access-Control-Request-Private-Network") == "true":
                    self.send_header("Access-Control-Allow-Private-Network", "true")
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        headers = self.headers.get("Access-Control-Request-Headers", "")
        if (
            not self.trusted()
            or self.headers.get("Access-Control-Request-Method") != "POST"
            or {v.lower().strip() for v in headers.split(",")} != {"content-type", "x-oaei-copy"}
        ):
            return self.finish_request(403)
        self.finish_request(204, cors=True)

    def do_POST(self):
        if (
            not self.trusted()
            or self.headers.get_all("X-OAEI-Copy") != ["1"]
            or self.headers.get_all("Content-Type") != ["application/json"]
            or "Transfer-Encoding" in self.headers
            or len(self.headers.get_all("Content-Length", [])) != 1
        ):
            return self.finish_request(403)
        try:
            size = int(self.headers["Content-Length"])
            if not 1 <= size <= 512:
                raise ValueError
            request = json.loads(self.rfile.read(size))
            validate_request(request, self.server.node)
        except (OSError, ValueError, RecursionError):
            return self.finish_request(400, cors=True)
        if not LOCK.acquire(blocking=False):
            return self.finish_request(409, cors=True)
        try:
            if same_user(self.client_address[1]):
                copy_login(request, self.server.node, self.headers["Origin"])
                status = 200
            else:
                status = 403
        except (OSError, ValueError, LookupError, TypeError, subprocess.SubprocessError, RuntimeError):
            status = 503
        finally:
            LOCK.release()
        self.finish_request(status, cors=True)


class ClipboardServer(ThreadingHTTPServer):
    def __init__(self, node):
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,62}", node):
            raise ValueError("Invalid node")
        self.node = node
        self.origin = f"http://{node}.localhost:18500"
        super().__init__((LOOPBACK, PORT), ClipboardHandler)

    def handle_error(self, *args):
        # No tracebacks or request logging in the LaunchAgent.
        pass


if __name__ == "__main__":
    if sys.platform != "darwin" or not os.getuid() or len(sys.argv) != 2:
        raise SystemExit(1)
    with ClipboardServer(sys.argv[1]) as server:
        server.serve_forever()
