#!/usr/bin/env python3
"""Build a standalone navigation page from the ledger and a redacted server audit."""

import argparse
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

if __package__:
    from .login import ADMIN_PATHS, public_login
    from .matrix import deployment_groups
else:
    from login import ADMIN_PATHS, public_login
    from matrix import deployment_groups

HERE = Path(__file__).resolve().parent


def render(ledger, audit):
    server = audit.get("server_name", "")
    if not isinstance(server, str) or not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", server):
        raise ValueError("Missing or invalid server name")
    groups = deployment_groups(ledger)
    observed = {r["sequence"]: r for r in audit["groups"]}
    if (
        not audit["isolation_passed"]
        or audit["check_scope"] != "server_loopback"
        or len(observed) != len(audit["groups"])
        or len(groups) != 17
        or set(observed) != set(range(1, 18))
    ):
        raise ValueError("Require a complete server audit")
    rows = []
    seen_codes = set()
    for n, group in enumerate(groups, 1):
        a = group["access"]
        result = observed[n]
        if (
            a["code"] in seen_codes
            or n != group["sequence"]
            or result["group_id"] != group["group_id"]
            or any(a[k] != result[k] for k in ("port", "path", "code"))
            or a["port"] != 18500 + n
            or not re.fullmatch(r"AGY-\d{2}\.\d{2}", a["code"])
            or not re.fullmatch(r"/(?:[a-zA-Z0-9_-]+(?:\.html)?/?)?", a["path"])
        ):
            raise ValueError("Audit and access ledger disagree")
        seen_codes.add(a["code"])
        stem, sep, title = a["full_name"].partition(" · ")
        first, slash, second = title.partition(" / ")
        if stem != a["code"] or not sep or not slash or not first or not second:
            raise ValueError("Incomplete name")
        verified = result["state"] == "verified"
        if verified and n == 7:
            raise ValueError("Reserved entry unexpectedly active")
        if verified:
            if result["http"][-1] != 200 or "app" not in result["services"]:
                raise ValueError("No application readback")
        elif n != 7 or result["state"] != "reserved":
            raise ValueError("Check unavailable group before publishing")
        rows.append(
            {
                "code": stem,
                "first": first,
                "second": second,
                "port": a["port"],
                "path": ADMIN_PATHS.get(n, a["path"]),
                "login": public_login(stem, a["port"]) if verified else None,
                "active": verified,
                **({"https_pending": True} if n == 17 and result.get("https_pending") is True else {}),
                "reason": result.get("reason", ""),
            }
        )
    when = datetime.fromisoformat(audit["observed_at"]).astimezone(timezone(timedelta(hours=8)))
    data = json.dumps(rows, ensure_ascii=False, separators=(",", ":")).replace("<", r"\u003c")
    return (
        (HERE / "navigation.html")
        .read_text(encoding="utf-8")
        .replace("@@SERVER@@", server)
        .replace("@@ROWS@@", data)
        .replace("@@TIME@@", when.strftime("%Y-%m-%d %H:%M"))
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("audit", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--ledger", type=Path, default=HERE.parents[1] / "ledger" / "test-groups.json")
    args = parser.parse_args()
    args.output.write_text(
        render(
            json.loads(args.ledger.read_text(encoding="utf-8")),
            json.loads(args.audit.read_text(encoding="utf-8")),
        ),
        encoding="utf-8",
    )
