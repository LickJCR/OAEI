"""Require a portal or site session before proxying any matrix traffic."""

MAPS = r"""
map $oaei_auth_result $oaei_auth {
    "" $http_authorization;
    default $oaei_auth_result;
}
map $oaei_key_result $oaei_key {
    "" $http_x_api_key;
    default $oaei_key_result;
}
map "$oaei_port:$request_method:$uri" $oaei_patch {
    default 0;
    ~^18503:GET:/console/api/v2/cpamp/v8/management/(server/latest-version|config/api-keys)$ 1;
    ~^18505:GET:/v8/management/(server/latest-version|config/api-keys/(gemini|interactions|codex|xai|claude|meta|vertex|openai-compatibility))$ 1;
    18514:POST:/api/system/updates/check 1;
}
# These two apps omit a tab icon. Use the public portal emblem for
# precisely those browser requests and the login screen. No upstream.
map "$oaei_port:$request_method:$uri" $oaei_icon {
    default 0;
    18500:GET:/favicon.ico 1;
    18504:GET:/favicon.ico 1;
    18516:GET:/favicon.ico 1;
}
# The LTS iframe reuses the parent's assets and never receives an entry grant.
map "$oaei_port:$request_method:$uri:$http_sec_fetch_dest:$http_sec_fetch_site" $oaei_lts {
    default 0;
    "18508:GET:/management.html:iframe:same-origin" 1;
}
# Private static caching requires a successful, fingerprinted script, style or font,
# no Set-Cookie and an immutable upstream response. The browser still requests
# a fresh, authenticated document per login.
map "$upstream_http_set_cookie:$upstream_http_content_type:$upstream_http_cache_control" $oaei_static_cache {
    default "no-store";
    "~^:((application|text)/javascript|text/css|font/woff2?)(;[^:]*)?:(public, )?max-age=[0-9]+, immutable$" "private, max-age=604800, immutable";
}
map $args $oaei_magpie_cache {
    default "no-store";
    "~^v=[a-f0-9]{12}$" $oaei_static_cache;
}
# The localized bundle has its own content fingerprint. Only the matching
# language + version pair gets an immutable response from magpie.
map $args $oaei_dictionary {
    default $oaei_magpie_cache;
    "~^v=[0-9a-f]{12}&l=[a-zA-Z-]{2,12}$" $oaei_static_cache;
}
# Public AIClient2API app resources are not versioned. Keep reuse brief
# and respect any future upstream cache directives.
map "$request_method:$args:$upstream_http_set_cookie:$upstream_http_content_type:$upstream_http_cache_control" $oaei_client_assets {
    default "no-store";
    "~^GET:::((application|text)/javascript|text/css)(;[^:]*)?:$" "private, max-age=180, must-revalidate";
}
map "$oaei_port:$status:$uri" $oaei_cache {
    default "no-store";
    # The sign-in service sets this header itself for its pinned modules.
    "~^185(01|02|06|08):200:/_oaei/panel/[a-f0-9]{64}[.](js|css)$" "";
    "~^185(10|11|17):200:/_next/static/chunks/([a-zA-Z0-9_()-]+/)*[a-zA-Z0-9_~-]+-[a-f0-9]{16}[.]js$" $oaei_static_cache;
    "~^185(10|11|17):200:/_next/static/css/[a-f0-9]{16}[.]css$" $oaei_static_cache;
    "~^185(10|11|17):200:/_next/static/media/([a-z0-9-]+[.][a-f0-9]{8}|[a-f0-9]{16}-s([.]p)?)[.]woff2?$" $oaei_static_cache;
    "~^18505:200:/assets/(js|css)/[a-zA-Z0-9_.-]+[.][a-f0-9]{10}[.](js|css)$" $oaei_static_cache;
    "~^185(12:200:/|16:200:/admin-next/)assets/[a-zA-Z0-9._-]+-[a-zA-Z0-9_-]{8,}[.](js|css)$" $oaei_static_cache;
    "~^18515:200:/app/([a-z0-9-]+[.]js|(base|mobile)[.]css)$" $oaei_client_assets;
    "~^18513:200:/(plugins/[a-zA-Z0-9_-]+/)?i18n[.]js$" $oaei_dictionary;
    "~^18513:200:/(plugins/[a-zA-Z0-9_/-]+/)?[a-zA-Z0-9_-]+[.](js|css)$" $oaei_magpie_cache;
    "~^185(03|09|14):200:/(console/)?assets/[a-zA-Z0-9._-]+-[a-zA-Z0-9_-]{8,}[.](js|css)$" "private, max-age=604800, immutable";
}
"""

HEADERS = r"""
        proxy_pass_request_headers off;
        include /etc/nginx/tls/oaei/signin-private.conf;
        proxy_set_header Host $host;
        proxy_set_header X-OAEI-Address $remote_addr;
        proxy_set_header Origin $http_origin;
        proxy_set_header Cookie $http_cookie;
        proxy_set_header Sec-Fetch-Site $http_sec_fetch_site;
        proxy_set_header Sec-Fetch-Dest $http_sec_fetch_dest;
        proxy_set_header Sec-Fetch-Mode $http_sec_fetch_mode;
        proxy_connect_timeout 2s;
        proxy_read_timeout 25s;
"""
LOCATIONS = r"""
    location = /_internal_oaei_icon {
        internal;
        default_type image/svg+xml;
        return 200 '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 36 36"><rect width="36" height="36" rx="9" fill="#103f32"/><path d="m8 14 10-6 10 6-10 6zM8 19l10 6 10-6M8 24l10 6 10-6" fill="none" stroke="#fff" stroke-width="2"/><circle cx="26" cy="26" r="3" fill="#f0ae66"/></svg>';
    }
    location ^~ /_oaei/ {
        client_max_body_size 512;
        proxy_pass http://127.0.0.1:18486;
        proxy_set_header Content-Type $content_type;
        proxy_set_header Accept-Encoding $http_accept_encoding;
        proxy_set_header X-OAEI-Copy $http_x_oaei_copy;
        proxy_set_header X-OAEI-Page $http_x_oaei_page;
        @HEADERS@
    }
    location = /_internal_oaei_auth {
        internal;
        proxy_pass http://127.0.0.1:18486/resolve;
        proxy_method GET;
        proxy_pass_request_body off;
        proxy_set_header Content-Length "";
        proxy_set_header X-OAEI-Internal check;
        proxy_set_header Authorization $http_authorization;
        proxy_set_header X-Api-Key $http_x_api_key;
        proxy_set_header X-OAEI-Path $request_uri;
        @HEADERS@
    }
    location = /_internal_oaei_compat {
        internal;
        client_max_body_size 1024;
        proxy_pass http://127.0.0.1:18486/compat;
        proxy_set_header X-OAEI-Internal compat;
        proxy_set_header Authorization $http_authorization;
        proxy_set_header X-OAEI-Path $request_uri;
        @HEADERS@
    }
    location @oaei_signin {
        if ($request_method != GET) { return 401; }
        if ($http_sec_fetch_dest = document) { return 303 https://oaei.it.sc.cn/_oaei/auth; }
        if ($request_uri = /) { return 303 https://oaei.it.sc.cn/_oaei/auth; }
        return 401;
    }
""".replace("        @HEADERS@", HEADERS.strip("\n"))
AUTH = r"""
        if ($oaei_lts) { rewrite ^ /_oaei/lts-frame? last; }
        if ($oaei_icon) { rewrite ^ /_internal_oaei_icon last; }
        if ($oaei_patch) { rewrite ^ /_internal_oaei_compat last; }
        auth_request /_internal_oaei_auth;
        error_page 401 = @oaei_signin;
        auth_request_set $oaei_cookie_result $upstream_http_x_oaei_cookie;
        proxy_set_header Cookie $oaei_cookie_result;
        auth_request_set $oaei_auth_result $upstream_http_x_oaei_authorization;
        auth_request_set $oaei_key_result $upstream_http_x_oaei_api_key;
        proxy_set_header Authorization $oaei_auth;
        proxy_set_header X-Api-Key $oaei_key;
        proxy_set_header X-OAEI-Gate "";
        proxy_set_header X-OAEI-Internal "";
        proxy_set_header X-OAEI-Address "";
        proxy_hide_header Cache-Control;
        proxy_hide_header Expires;
        proxy_hide_header Set-Cookie2;
"""


def attach(config):
    point = "    location / {\n        proxy_http_version 1.1;"
    if (
        config.count(point) != 1
        or "ssl_certificate_key " not in config
        or "if ($ssl_server_name != $host)" not in config
        or 'if ($oaei_port = "")' not in config
        or "signin-private" in config
    ):
        raise ValueError("Unexpected HTTPS server")
    return MAPS + config.replace(point, LOCATIONS + point + AUTH)
