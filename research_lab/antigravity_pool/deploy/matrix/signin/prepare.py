"""Privileged, one-shot export to the service's private tmpfs directory."""
import json
import os
import re
import socket
import sys
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

ROOT = Path("/data/oaei-agy-pool/matrix-v1")
RUNTIME = Path("/run/oaei-signin")
EDGE = Path("/opt/ghelp-beszel/tls/oaei/signin-private.conf")


def main():
    if os.geteuid() or socket.gethostname().split(".")[0] != "ghelp-app-01":
        raise ValueError
    sys.path.insert(0, str(ROOT))
    import login
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import versions

    match = re.fullmatch(r'proxy_set_header X-OAEI-Gate "([a-f0-9]{64})";\n', login.private_text(EDGE))
    if not match or RUNTIME.is_symlink() or RUNTIME.stat().st_mode & 0o077:
        raise ValueError
    users = json.loads(login.private_text(ROOT / "https/portal-users.json"))
    if not users or not isinstance(users, dict):
        raise ValueError
    items = {}
    for code, n in login.NUMBERS.items():
        request = {"node": "ghelp-app-01", "code": code,
                   "field": "password" if n in login.ACCOUNTS else "login"}
        secret = login.read_one(ROOT, request["node"], request)
        if n == 13:
            secret = parse_qs(urlsplit(secret).query, strict_parsing=True)["k"][0]
        items[n] = {"User": login.ACCOUNTS.get(n, ""), "Secret": secret}
    if set(items) != set(range(1, 18)) - {7}:
        raise ValueError
    audit = json.loads((ROOT / "audit.json").read_bytes())
    pending = [g["sequence"] for g in audit["groups"] if g.get("https_pending") is True]
    if pending not in ([], [17]):
        raise ValueError
    versions.sync(RUNTIME)
    st = RUNTIME.stat()
    if st.st_uid == 0:
        raise ValueError
    os.umask(0o077)
    path = RUNTIME / "input.json"
    path.unlink(missing_ok=True)
    with path.open("x") as stream:
        json.dump({"Gate": match[1], "Groups": items, "Users": users, "PendingHTTPS": pending}, stream)
        stream.flush()
        os.fchown(stream.fileno(), st.st_uid, st.st_gid)


if __name__ == "__main__":
    try:
        main()
    except Exception:  # noqa: BLE001 - never print privileged input on startup failure
        sys.exit("Unable to validate the sign-in inventory")
