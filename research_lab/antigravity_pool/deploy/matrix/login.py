"""Public matrix login types and a single-field, SSH-only credential reader."""

import json
import os
import re
import socket
import stat
import sys
from pathlib import Path
from urllib.parse import quote

ROOT = Path("/data/oaei-agy-pool/matrix-v1")
ACCOUNTS = {4: "admin", 12: "admin@agy12.test", 16: "admin"}
ADMIN_PATHS = {5: "/management.html#/admin/connect", 12: "/login", 16: "/admin-next/login"}
KEYS = {1, 2, 3, 5, 6, 8, 9}
PASSWORDS = {10, 11, 14, 15}
NUMBERS = {
    (f"AGY-01.{n:02}" if n <= 7 else f"AGY-{n - 6:02}.01"): n
    for n in KEYS | PASSWORDS | ACCOUNTS.keys() | {13}
}
NUMBERS["AGY-04.02"] = 17


def public_login(code, port):
    """Only these public fields may reach the static navigation."""
    n = NUMBERS[code]
    if port != 18500 + n:
        raise ValueError("Unexpected login port")
    if n == 17:
        return {"kind": "password", "account_source": "portal"}
    if n in ACCOUNTS:
        return {"kind": "pair", "account": ACCOUNTS[n]}
    return {"kind": "link" if n == 13 else "key" if n in KEYS else "password"}


def validate_request(request, node):
    if (
        not isinstance(request, dict)
        or set(request) != {"node", "code", "field"}
        or not all(type(v) is str for v in request.values())
        or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,62}", node)
        or request["node"] != node
        or request["code"] not in NUMBERS
    ):
        raise ValueError("Invalid request")
    n = NUMBERS[request["code"]]
    if request["field"] != "login" and not (n in ACCOUNTS and request["field"] == "password"):
        raise ValueError("Unexpected field")
    return n


def private_text(path):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "r", encoding="utf8") as f:
        info = os.fstat(f.fileno())
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.geteuid()
            or info.st_mode & 0o077
            or info.st_nlink != 1
            or info.st_size > 16384
        ):
            raise ValueError("Unsafe file")
        return f.read()


def read_one(root, node, request):
    n = validate_request(request, node)
    code = request["code"]
    folder = root / "groups" / f"{n:02}"
    if folder.resolve(strict=True) != folder:
        raise ValueError("Unexpected folder")
    audit = json.loads((root / "audit.json").read_text())
    matches = [g for g in audit["groups"] if g["code"] == code]
    reservation = json.loads((folder / "reservation.json").read_text())
    if (
        audit["server_name"] != node
        or audit["check_scope"] != "server_loopback"
        or audit["isolation_passed"] is not True
        or len(matches) != 1
        or matches[0]["state"] != "verified"
        or matches[0]["sequence"] != n
        or matches[0]["port"] != 18500 + n
        or any(matches[0][k] != reservation[k] for k in ("code", "port", "group_id", "path"))
    ):
        raise ValueError("Unverified group")
    if n == 15:
        secret = private_text(folder / "initial-admin.txt").rstrip("\r\n")
    else:
        secret = json.loads(private_text(folder / "private.json"))["management"]
    if not isinstance(secret, str) or not re.fullmatch(r"[!-~]{8,512}", secret):
        raise ValueError("Missing login material")
    if n == 13:
        host = code.lower().replace(".", "-") + "." + node + ".localhost"
        return f"http://{host}:18513/?k=" + quote(secret, safe="")
    if n in ACCOUNTS and request["field"] == "login":
        return f"账号：{ACCOUNTS[n]}\n密码：{secret}"
    return secret


def main():
    # Never take a secret, file name or command from argv. SSH stdout is a pipe
    # to the Mac clipboard process. No HTTP handler runs on the server.
    if (
        not os.environ.get("SSH_CONNECTION")
        or sys.stdin.isatty()
        or sys.stdout.isatty()
        or len(sys.argv) != 1
    ):
        return 1
    try:
        raw = sys.stdin.buffer.read(513)
        if len(raw) > 512:
            return 1
        request = json.loads(raw)
        value = read_one(ROOT, socket.gethostname().split(".")[0], request)
        sys.stdout.buffer.write(json.dumps({**request, "value": value}).encode("ascii"))
    except (OSError, LookupError, ValueError, TypeError, RecursionError):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
