"""Generate a dedicated nginx include for the verified OAEI HTTPS matrix."""

import argparse
import ipaddress
import json
from pathlib import Path

HOST = "oaei.it.sc.cn"
PREFIX = "/etc/nginx/tls/oaei"
ROOT = Path("/data/oaei-agy-pool/matrix-v1")


def routes(report):
    if (
        report.get("server_name") != "ghelp-app-01"
        or report.get("isolation_passed") is not True
        or report.get("check_scope") != "server_loopback"
    ):
        raise ValueError("Wrong node")
    paths = {HOST: 18500}
    groups = sorted(report["groups"], key=lambda x: x["sequence"])
    if len(groups) != 17:
        raise ValueError("Wrong count")
    for n, g in enumerate(groups, 1):
        expected = f"AGY-01.{n:02}" if n <= 7 else f"AGY-{n - 6:02}.01"
        if n == 17:
            expected = "AGY-04.02"
        if (
            g["sequence"] != n
            or g["code"] != expected
            or g["port"] != 18500 + n
            or g["state"] != ("reserved" if n == 7 else "verified")
        ):
            raise ValueError("Drift")
        if g.get("https_pending") is True:
            if n != 17:
                raise ValueError("Cannot drop an existing HTTPS name")
            continue
        if n != 7:
            paths[expected.lower().replace(".", "-") + "." + HOST] = 18500 + n
    return paths


def nginx(endpoints, address, stage):
    if not ipaddress.IPv4Address(address).is_global:
        raise ValueError("Unexpected bind address")
    names = " ".join(endpoints)
    challenge = f"""
server {{
    listen {address}:80;
    server_name {names};
    access_log off;
    error_log /dev/null crit;
    location ^~ /.well-known/acme-challenge/ {{
        limit_except GET {{ deny all; }}
        proxy_set_header Host $host;
        proxy_set_header Authorization "";
        proxy_set_header Cookie "";
        proxy_pass http://127.0.0.1:18500;
        proxy_connect_timeout 4s;
    }}
    location / {{ {"return 308 https://$host$request_uri;" if stage == "live" else "return 404;"} }}
}}
"""
    if stage == "challenge":
        return challenge + f"""
server {{
    listen {address}:443 ssl;
    server_name {names};
    ssl_reject_handshake on;
    return 421;
}}
"""
    if stage not in ("live", "test"):
        raise ValueError
    listen = f"{address}:443" if stage == "live" else "127.0.0.1:18485"
    hosts = "\n".join(f"    {name} {port};" for name, port in endpoints.items())
    from signin.nginx import attach
    return attach(
        challenge
        + f"""
map $host $oaei_port {{
    default "";
{hosts}
}}
map $http_upgrade $oaei_upgrade {{
    default upgrade;
    "" close;
}}
server {{
    listen {listen} ssl;
    server_name {names};
    access_log off;
    error_log /dev/null crit;
    ssl_certificate {PREFIX}/public/fullchain.pem;
    ssl_certificate_key {PREFIX}/public/privkey.pem;
    http2 on;
    gzip on;
    gzip_min_length 1200;
    gzip_comp_level 5;
    gzip_types application/javascript text/javascript text/css image/svg+xml;
    gzip_vary on;
    ssl_protocols TLSv1.2 TLSv1.3;
    ssl_session_tickets off;
    ssl_session_cache shared:OAEISessions:4m;
    ssl_session_timeout 30m;
    if ($ssl_server_name != $host) {{ return 421; }}
    if ($oaei_port = "") {{ return 404; }}
    client_max_body_size 64m;
    add_header Referrer-Policy strict-origin always;
    add_header X-Content-Type-Options nosniff always;
    add_header X-Frame-Options SAMEORIGIN always;
    add_header Cache-Control $oaei_cache always;
    location / {{
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-Proto https;
        proxy_set_header X-Forwarded-Host $host;
        proxy_set_header X-Forwarded-Port 443;
        proxy_set_header X-Forwarded-For $remote_addr;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header Forwarded "";
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection $oaei_upgrade;
        proxy_pass http://127.0.0.1:$oaei_port;
        proxy_buffering off;
        proxy_request_buffering off;
        proxy_read_timeout 3600s;
        proxy_send_timeout 3600s;
        proxy_connect_timeout 6s;
        proxy_redirect ~^http://(?:[a-z0-9-]+[.])?oaei[.]it[.]sc[.]cn(?::[0-9]+)?(/.*)$ https://$host$1;
        proxy_cookie_flags ~ secure;
    }}
}}
"""
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("mode", choices=["names", "challenge", "test", "live"])
    p.add_argument("--bind")
    p.add_argument("--report", type=Path, default=ROOT / "audit.json")
    args = p.parse_args()
    endpoints = routes(json.loads(args.report.read_text()))
    if args.mode == "names":
        print("\n".join(endpoints))
    else:
        print(nginx(endpoints, args.bind, args.mode))
