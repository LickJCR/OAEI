#!/usr/bin/env python3
"""Check GitHub authentication and rate-limit state with at most two requests."""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

try:
    from research_lab.antigravity_pool.scripts.github_auth import configured_token
except ModuleNotFoundError:
    from github_auth import configured_token


DEFAULT_API = "https://api.github.com"
DEFAULT_OUTPUT = Path("/var/lib/oaei-agy-pool/deploy/github-auth-status.json")
DEFAULT_PORTAL_OUTPUT = Path("/data/oaei-agy-pool/first-wave/portal/site/github-auth-status.json")


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def fetch_json(url: str, token: str, timeout: float) -> tuple[int, Any | None, str | None]:
    request = urllib.request.Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "OAEI-AGY-Pool-Auth-Health/1.0",
            "Authorization": f"Bearer {token}",
        },
        method="GET",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, json.load(response), None
    except urllib.error.HTTPError as exc:
        return exc.code, None, f"HTTP {exc.code}"
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return 0, None, f"{type(exc).__name__}: {exc}"


def build_status(
    *,
    checked_at: str,
    token_configured: bool,
    user_http: int = 0,
    user: dict[str, Any] | None = None,
    rate_http: int = 0,
    rate: dict[str, Any] | None = None,
    error: str | None = None,
) -> dict[str, Any]:
    if not token_configured:
        status = "not_configured"
    elif user_http == 200 and rate_http == 200:
        status = "authenticated"
    elif user_http == 401 or rate_http == 401:
        status = "unauthorized"
    else:
        status = "unavailable"
    core = (rate or {}).get("resources", {}).get("core", {}) if isinstance(rate, dict) else {}
    return {
        "schema_version": "1.0",
        "status": status,
        "checked_at": checked_at,
        "token_configured": token_configured,
        "user_http": user_http,
        "login": user.get("login") if isinstance(user, dict) else None,
        "rate_limit": core.get("limit"),
        "rate_remaining": core.get("remaining"),
        "rate_used": core.get("used"),
        "rate_reset": core.get("reset"),
        "error": error,
        "requests_made": (1 if user_http else 0) + (1 if rate_http else 0),
    }


def write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.chmod(0o644)
    temporary.replace(path)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api-base", default=DEFAULT_API)
    parser.add_argument("--timeout", type=float, default=15.0)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--portal-output", type=Path, default=DEFAULT_PORTAL_OUTPUT)
    args = parser.parse_args()
    checked_at = utc_now()
    token = configured_token()
    if not token:
        status = build_status(checked_at=checked_at, token_configured=False)
    else:
        user_http, user, user_error = fetch_json(f"{args.api_base.rstrip('/')}/user", token, args.timeout)
        rate_http, rate, rate_error = fetch_json(f"{args.api_base.rstrip('/')}/rate_limit", token, args.timeout)
        status = build_status(
            checked_at=checked_at,
            token_configured=True,
            user_http=user_http,
            user=user if isinstance(user, dict) else None,
            rate_http=rate_http,
            rate=rate if isinstance(rate, dict) else None,
            error=user_error or rate_error,
        )
    write_json_atomic(args.output, status)
    if args.portal_output:
        write_json_atomic(args.portal_output, status)
    print(
        f"github-auth status={status['status']} login={status.get('login')} "
        f"remaining={status.get('rate_remaining')} requests={status['requests_made']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
