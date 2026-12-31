"""Small helpers for fail-closed GitHub credential handling."""

from __future__ import annotations

import os


PLACEHOLDER_TOKENS = {
    "",
    "REPLACE_WITH_FINE_GRAINED_PAT",
    "YOUR_FINE_GRAINED_PAT",
}


def configured_token(value: str | None = None) -> str | None:
    token = os.environ.get("GITHUB_TOKEN") if value is None else value
    if token is None:
        return None
    token = token.strip()
    return token if token not in PLACEHOLDER_TOKENS else None


def require_token() -> str:
    token = configured_token()
    if not token:
        raise RuntimeError("GITHUB_TOKEN is not configured; network job paused before the first request")
    return token
