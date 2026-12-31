"""Manage OAEI portal accounts on the server. No public enrollment."""

import argparse
import fcntl
import getpass
import json
import os
import re
import sys
import tempfile
from pathlib import Path

import bcrypt

DB = Path("/data/oaei-agy-pool/matrix-v1/https/portal-users.json")


def update(path, operation, name):
    os.umask(0o077)
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{2,47}", name):
        raise ValueError("Invalid account name")
    with path.with_suffix(".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        users = json.loads(path.read_text()) if path.exists() else {}
        if (name in users) == (operation == "add"):
            raise ValueError("Check account and operation")
        if operation == "remove":
            if len(users) < 2:
                raise ValueError("Keep at least one account")
            del users[name]
        else:
            if sys.stdin.isatty():
                value = getpass.getpass("New OAEI password: ")
                if value != getpass.getpass("Confirm password: "):
                    raise ValueError("Mismatch")
            else:
                value = sys.stdin.buffer.read(100).decode().rstrip("\r\n")
            if not (
                16 <= len(value.encode()) <= 72
                and value.isprintable()
                and value.strip() == value
            ):
                raise ValueError("Use 16-72 printable bytes")
            users[name] = bcrypt.hashpw(
                value.encode(), bcrypt.gensalt(rounds=12)
            ).decode()
        with tempfile.NamedTemporaryFile(
            dir=path.parent, mode="w", delete=False
        ) as tmp:
            json.dump(users, tmp)
            tmp.flush()
            os.fsync(tmp.fileno())
        os.replace(tmp.name, path)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("operation", choices=["add", "reset", "remove"])
    parser.add_argument("user")
    args = parser.parse_args()
    if os.geteuid() or os.uname().nodename.split(".")[0] != "ghelp-app-01":
        sys.exit("Run on the matrix host as root")
    update(DB, args.operation, args.user)
    print(
        "Account database updated. Restart oaei-signin to apply and revoke prior sessions."
    )
