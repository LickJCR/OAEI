#!/usr/bin/env python3
"""macOS loopback operator for the OAEI home page. No remote TCP listener."""
from __future__ import annotations

import argparse
import json
import os
import secrets
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

PORT = 18401
PORTAL = "http://oaei.localhost:18400"
STATIC = {"index.html": "text/html", "taxonomy.html": "text/html",
          "updates.css": "text/css", "updates.js": "text/javascript"}
ASSETS = {"automation-policy.json", "automation-status.json", "github-auth-status.json", "research-taxonomy.json"}
API = "/api/versions"
REMOTE_COMMAND = ("runuser -u oaei -- /usr/bin/python3 -I "
                  "/opt/oaei-agy-pool/app/scripts/combination_versions.py panel")


class PanelError(Exception):
    def __init__(self, code, message):
        self.code, self.message = code, message
        super().__init__(message)


def same_user(peer, port):
    """A loopback socket alone does not identify a user on a shared Mac."""
    try:
        # A background LaunchAgent must not wait for mounted network volumes.
        lines = subprocess.run(["/usr/sbin/lsof", "-nP", "-b", "-w", "-a", "-u", str(os.getuid()),
                                "-iTCP:" + str(peer), "-sTCP:ESTABLISHED", "-Fpun"],
                               capture_output=True, text=True, timeout=18, check=True).stdout.splitlines()
    except (OSError, subprocess.SubprocessError):
        return False
    owner = None
    for line in lines:
        if line.startswith("p"):
            owner = None
        if line.startswith("u"):
            owner = line[1:]
        if line == f"n127.0.0.1:{peer}->127.0.0.1:{port}":
            return owner == str(os.getuid())
    return False


def exchange(request):
    # No user data in argv, SSH target, environment or shell command.
    command = ["/usr/bin/ssh", "-T", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
               "-o", "ConnectTimeout=10", "-o", "ClearAllForwardings=yes", "-o", "ForwardAgent=no",
               "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=3",
               "thinklog-claude-test", REMOTE_COMMAND]
    try:
        result = subprocess.run(command, input=json.dumps(request).encode(), capture_output=True,
                                timeout=35 if request["action"] == "status" else 1800)
        body = json.loads(result.stdout)
        if result.returncode == 2 and isinstance(body.get("error"), str):
            raise PanelError(409, body["error"][:180])
        if result.returncode or "report" not in body or "assets" not in body:
            raise ValueError
        return body
    except (ValueError, OSError, subprocess.SubprocessError, AttributeError) as exc:
        raise PanelError(502, "未收到服务器回执，请先刷新核对操作记录，避免重复提交。") from exc


class Operator(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 32

    def __init__(self, site, port=PORT, transport=exchange, verify=same_user):
        super().__init__(("127.0.0.1", port), Handler)
        self.site, self.transport, self.verify = site, transport, verify
        self.authority = "127.0.0.1:" + str(self.server_port)
        self.origins = {"http://" + self.authority, PORTAL}
        self.nonce = secrets.token_hex(32)
        self.guard = threading.Lock()
        self.apply = threading.Lock()
        self.expires = 0
        self.cache = None

    def read_through(self):
        for attempt in range(2):
            try:
                return self.transport({"action": "status"})
            except PanelError as exc:
                if exc.code != 502 or attempt:
                    raise

    def status(self, refresh=False):
        with self.guard:
            if refresh or time.monotonic() >= self.expires:
                self.cache = self.read_through()
                self.expires = time.monotonic() + 15
            return self.cache

    def execute(self, body):
        if not self.apply.acquire(blocking=False):
            raise PanelError(409, "已有操作正在执行，请稍后刷新")
        try:
            try:
                result = self.transport(body)
            except PanelError as exc:
                with self.guard:
                    self.expires = 0
                if exc.code != 502:
                    raise
                # A disconnected SSH client does not tell us whether the
                # atomic switch completed. Never retry a write, only reread.
                result = self.read_through()
                if result["report"].get("request") != body:
                    raise PanelError(502, "操作结果待确认，请刷新核对最近记录。未自动重复提交。") from exc
            if result["report"].get("request") != body:
                raise PanelError(502, "操作回执与请求不匹配，请核对记录")
            with self.guard:
                self.cache, self.expires = result, time.monotonic() + 15
            return result
        finally:
            self.apply.release()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def setup(self):
        super().setup()
        self.connection.settimeout(12)

    def reply(self, code, data=None, content_type="application/json", *, nonce=False):
        raw = data if isinstance(data, bytes) else (json.dumps(data).encode() if data is not None else b"")
        self.send_response(code)
        if self.headers.get("Origin") in self.server.origins and urlsplit(self.path).path == API:
            self.send_header("Access-Control-Allow-Origin", self.headers["Origin"])
            self.send_header("Vary", "Origin")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, X-OAEI-Intent")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Expose-Headers", "X-OAEI-Intent")
        if nonce:
            self.send_header("X-OAEI-Intent", self.server.nonce)
        self.send_header("Content-Type", content_type + "; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy", "default-src 'self'; object-src 'none'; frame-ancestors 'none'; "
                         "base-uri 'none'; form-action 'none'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'")
        self.end_headers()
        if raw:
            self.wfile.write(raw)

    def process(self):
        server = self.server
        target = urlsplit(self.path)
        route = target.path
        origin = self.headers.get("Origin")
        if (self.headers.get_all("Host") != [server.authority] or target.netloc or
                (origin and origin not in server.origins) or self.client_address[0] != "127.0.0.1"):
            raise PanelError(403, "来源未授权")
        if self.command == "OPTIONS":
            if route != API or origin not in server.origins:
                raise PanelError(403, "来源未授权")
            return self.reply(204)
        # Public static assets contain no session material. Protect every live
        # ledger, intent response and mutation with a fresh local owner check.
        if self.command == "GET":
            name = route.removeprefix("/") or "index.html"
            if name in STATIC:
                return self.reply(200, (server.site / name).read_bytes(), STATIC[name])
            if name == "favicon.ico":
                return self.reply(204)
        if not server.verify(self.client_address[1], server.server_port):
            raise PanelError(403, "请使用当前 Mac 登录用户打开面板")
        if self.command == "POST":
            if (route != API or origin not in server.origins or self.headers.get_all("Origin") != [origin]
                    or self.headers.get_content_type() != "application/json"
                    or self.headers.get("Transfer-Encoding") or
                    not secrets.compare_digest(self.headers.get("X-OAEI-Intent", "").encode(), server.nonce.encode())):
                raise PanelError(403, "操作会话已失效，请刷新页面")
            try:
                size = int(self.headers["Content-Length"])
                if not 1 <= size <= 65536 or len(self.headers.get_all("Content-Length")) != 1:
                    raise ValueError
                payload = json.loads(self.rfile.read(size))
                if (not isinstance(payload, dict) or set(payload) != {"id", "action", "version", "keys"} or
                        payload["action"] not in ("update", "rollback") or not isinstance(payload["keys"], list)):
                    raise ValueError
            except (ValueError, TypeError, RecursionError):
                raise PanelError(400, "请求格式错误")
            return self.reply(200, server.execute(payload)["report"], nonce=True)
        if route == API:
            return self.reply(200, server.status(target.query == "refresh=1")["report"], nonce=True)
        name = route.removeprefix("/") or "index.html"
        prefix = "research_lab/antigravity_pool/ledger/"
        if name.startswith(prefix):
            name = name[len(prefix):]
        if name in ASSETS:
            return self.reply(200, server.status()["assets"][name])
        if name == "combination-versions.json":
            return self.reply(200, server.status()["report"])
        raise PanelError(404, "找不到页面")

    def do_GET(self):
        try:
            self.process()
        except PanelError as exc:
            self.reply(exc.code, {"error": exc.message})
        except (KeyError, OSError, ValueError):
            self.reply(503, {"error": "暂时无法读取研究台账"})

    do_POST = do_GET
    do_OPTIONS = do_GET


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--site", required=True, type=Path)
    args = parser.parse_args()
    with Operator(args.site) as server:
        server.serve_forever()
