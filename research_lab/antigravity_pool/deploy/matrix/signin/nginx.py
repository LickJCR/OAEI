"""Add only to the matrix's own mTLS server. No global authentication rules."""

MAPS = r"""
map $http_authorization $oaei_handle {
    default 0;
    "~^Bearer oa1_[A-Za-z0-9_-]{43}$" 1;
}
map "$oaei_port:$http_cookie" $oaei_relay {
    default 0;
    "~^185(?:04|13):(?:[^;]+; *)*__Host-oaei-relay=oa1_[A-Za-z0-9_-]{43}(?:;|$)" 1;
}
map "$oaei_handle:$oaei_relay" $oaei_check {
    "0:0" 0;
    default 1;
}
map "$oaei_port:$oaei_relay" $oaei_cookie {
    default $http_cookie;
    "18504:1" "";
    "18513:1" $oaei_cookie_result;
}
map $oaei_auth_result $oaei_auth {
    "" $http_authorization;
    default $oaei_auth_result;
}
map $oaei_key_result $oaei_key {
    "" $http_x_api_key;
    default $oaei_key_result;
}
"""
# Only the protected gateway can send the private transport header.
HEADERS = r"""
        proxy_pass_request_headers off;
        include /etc/nginx/tls/oaei/signin-private.conf;
        proxy_set_header Host $host;
        proxy_set_header X-OAEI-Device $ssl_client_fingerprint;
        proxy_set_header Origin $http_origin;
        proxy_set_header Cookie $http_cookie;
        proxy_set_header Sec-Fetch-Site $http_sec_fetch_site;
        proxy_set_header Sec-Fetch-Dest $http_sec_fetch_dest;
        proxy_set_header Sec-Fetch-Mode $http_sec_fetch_mode;
        proxy_connect_timeout 2s;
        proxy_read_timeout 25s;
"""
LOCATIONS = r"""
    location ^~ /_oaei/ {
        if ($host = oaei.it.sc.cn) { return 404; }
        client_max_body_size 96;
        proxy_pass http://127.0.0.1:18486;
        proxy_set_header Content-Type $content_type;
        gzip on;
        gzip_min_length 1200;
        gzip_comp_level 4;
        @HEADERS@
    }
    location = /_internal_oaei_auth {
        internal;
        if ($oaei_check = 0) { return 204; }
        proxy_pass http://127.0.0.1:18486/resolve;
        proxy_method GET;
        proxy_pass_request_body off;
        proxy_set_header Content-Length "";
        proxy_set_header Authorization $http_authorization;
        proxy_set_header X-Api-Key $http_x_api_key;
        proxy_set_header X-OAEI-Path $request_uri;
        @HEADERS@
    }
""".replace("        @HEADERS@", HEADERS.strip("\n"))
AUTH = r"""
        # Several consoles must download a multi-megabyte bundle before the
        # login form exists. Compress static scripts and styles at this edge.
        gzip on;
        gzip_min_length 1200;
        gzip_comp_level 4;
        gzip_types application/javascript text/javascript text/css image/svg+xml;
        gzip_vary on;
        auth_request /_internal_oaei_auth;
        auth_request_set $oaei_cookie_result $upstream_http_x_oaei_cookie;
        proxy_set_header Cookie $oaei_cookie;
        auth_request_set $oaei_auth_result $upstream_http_x_oaei_authorization;
        auth_request_set $oaei_key_result $upstream_http_x_oaei_api_key;
        proxy_set_header Authorization $oaei_auth;
        proxy_set_header X-Api-Key $oaei_key;
        proxy_set_header X-OAEI-Gate "";
        proxy_set_header X-OAEI-Device "";
"""


def attach(config):
    point = "    location / {\n        proxy_http_version 1.1;"
    if (config.count(point) != 1 or "ssl_verify_client on;" not in config
            or 'if ($ssl_client_verify != SUCCESS)' not in config
            or "if ($ssl_server_name != $host)" not in config
            or "signin-private" in config):
        raise ValueError("Unexpected mTLS server")
    return MAPS + config.replace(point, LOCATIONS + point + AUTH)
