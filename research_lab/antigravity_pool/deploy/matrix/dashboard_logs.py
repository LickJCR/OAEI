"""Serve this group's CPA log through its native read-only management endpoint."""
import re

import requests
from flask import jsonify, request

from app import MANAGEMENT_API_KEY, MANAGEMENT_API_URL, app, format_file_size

SOURCE = "/v8/management/observability/logs"
SENSITIVE = re.compile(
    r"(?i)(?:authorization|bearer\s|api[-_]?key[=:]|password[=:]|"
    r"access_token|refresh_token|(?:\?|&)(?:token|k|code)=|cookie:)"
)


def read_log():
    limit = min(1000, max(1, request.args.get("lines", 200, type=int)))
    offset = min(1000, max(0, request.args.get("offset", 0, type=int)))
    try:
        response = requests.get(
            MANAGEMENT_API_URL + SOURCE,
            params={"limit": min(1000, limit + offset)},
            headers={"Authorization": "Bearer " + MANAGEMENT_API_KEY},
            allow_redirects=False,
            timeout=(2, 6),
        )
        if response.status_code != 200:
            raise ValueError
        result = response.json()
        records = result["lines"]
        if not isinstance(records, list) or not all(isinstance(x, str) for x in records):
            raise ValueError
        selected = records[offset:offset + limit] if offset else records[-limit:]
        content = "".join(
            ("[敏感日志已隐藏]" if SENSITIVE.search(line) or MANAGEMENT_API_KEY in line
             else line.rstrip("\r\n")) + "\n" for line in selected
        )
        size = len(content.encode("utf-8"))
        return jsonify(content=content, lines=len(selected), exists=True, size=size,
                       size_human=format_file_size(size), path=SOURCE,
                       total_lines=result.get("line-count", len(records)))
    except (requests.RequestException, ValueError, KeyError, TypeError):
        return jsonify(error="本组 CPA 日志接口暂不可用"), 503


def readonly():
    return jsonify(success=False, message="管理面板只读显示 CPA 日志，由 CPA 负责轮转。"), 403


for name in ("api_logs", "api_logs_tail", "api_logs_clear"):
    if name not in app.view_functions:
        raise RuntimeError("Unknown dashboard log API")
    app.view_functions[name] = readonly if name == "api_logs_clear" else read_log
