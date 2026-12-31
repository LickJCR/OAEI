#!/usr/bin/env bash
set -euo pipefail

ROOT="${OAEI_FIRST_WAVE_ROOT:-/data/oaei-agy-pool/first-wave}"
REPO="${OAEI_REPO_URL:-https://github.com/LickJCR/OAEI.git}"
SITE_SOURCE="${OAEI_SITE_PATH:-}"
DEPLOY_DIR="$(cd "$(dirname "$0")" && pwd)"
COMPOSE_FILE="$ROOT/compose.yml"
TAXONOMY_SOURCE="${OAEI_TAXONOMY_PATH:-$DEPLOY_DIR/../../ledger/research-taxonomy.json}"

mkdir -p "$ROOT"/{sources,state,secrets,portal/site}
chmod 0755 "$ROOT" "$ROOT/sources" "$ROOT/state" "$ROOT/portal" "$ROOT/portal/site"
chmod 0700 "$ROOT/secrets"
if getent group oaei >/dev/null 2>&1; then
  chown root:oaei "$ROOT/portal/site"
  chmod 0775 "$ROOT/portal/site"
fi

# Keep the runtime self-contained. The script is shipped from the OAEI checkout,
# while sources and mutable state live below /data on GHELP.
cp "$DEPLOY_DIR/compose.yml" "$ROOT/compose.yml"
cp "$DEPLOY_DIR/Dockerfile.antigravity" "$ROOT/Dockerfile.antigravity"
cp "$DEPLOY_DIR/Dockerfile.ebi" "$ROOT/Dockerfile.ebi"
cp "$DEPLOY_DIR/portal/Caddyfile" "$ROOT/portal/Caddyfile"

clone_at() {
  local name="$1" url="$2" ref="$3" branch="$4"
  local target="$ROOT/sources/$name"
  if [ ! -d "$target/.git" ]; then
    git clone --filter=blob:none --no-checkout "$url" "$target"
  fi
  git -C "$target" fetch --prune origin "$branch"
  git -C "$target" checkout --detach --force "$ref"
  if [ "$(git -C "$target" rev-parse HEAD)" != "$ref" ]; then
    echo "source revision mismatch for $name" >&2
    exit 1
  fi
}

clone_at cliproxyapi https://github.com/router-for-me/CLIProxyAPI.git ca3da71e2d62c4a08c41539b24cbb854a0c85db5 main
clone_at antigravity-claude-proxy https://github.com/badrisnarayanan/antigravity-claude-proxy.git d208770fa1ab67869506ddfcd10c3f9f2e34fe44 main
clone_at opencodex https://github.com/lidge-jun/opencodex.git f6d25d1c56fa7a0d53c8cff2de36871c5be891d0 dev
clone_at ebi https://github.com/ebibibi/ebi-agent-chat-relay.git bd3e56db7585a2b3d2703ca9d5ebfc69ff444831 main

mkdir -p "$ROOT/state/cliproxy"/{auths,logs,plugins} "$ROOT/state/antigravity" "$ROOT/state/opencodex" "$ROOT/state/codex" "$ROOT/state/omniroute" "$ROOT/state/omniroute-redis" "$ROOT/state/ebi"
chmod 0700 "$ROOT/state/cliproxy/auths" "$ROOT/state/antigravity" "$ROOT/state/opencodex" "$ROOT/state/codex" "$ROOT/state/omniroute" "$ROOT/state/ebi"
chown -R 1000:1000 "$ROOT/state/opencodex" "$ROOT/state/codex" "$ROOT/state/omniroute"
chown -R 999:1000 "$ROOT/state/omniroute-redis"

random_hex() { openssl rand -hex 32; }
write_secret() {
  local file="$1"; shift
  if [ ! -s "$file" ]; then
    umask 077
    printf '%s\n' "$@" >"$file"
  fi
  chmod 0600 "$file"
}

if [ ! -s "$ROOT/state/cliproxy/config.yaml" ]; then
  cliproxy_management_key="$(random_hex)"
  cliproxy_api_key="$(random_hex)"
  umask 077
  cat >"$ROOT/state/cliproxy/config.yaml" <<EOF
config-version: 8
server:
  host: 127.0.0.1
  port: 8317
management:
  allow-remote: false
  secret-key: "$cliproxy_management_key"
  disable-control-panel: false
access:
  api-keys:
    - "$cliproxy_api_key"
routing:
  strategy: round-robin
EOF
  chmod 0600 "$ROOT/state/cliproxy/config.yaml"
  printf 'management_key=%s\napi_key=%s\n' "$cliproxy_management_key" "$cliproxy_api_key" >"$ROOT/secrets/cliproxy.initial.txt"
  chmod 0600 "$ROOT/secrets/cliproxy.initial.txt"
fi
# Docker publishes the host port on loopback. The process inside the
# container must listen on its container interface so Docker can forward to it.
sed -i 's/^  host: 127\.0\.0\.1$/  host: 0.0.0.0/' "$ROOT/state/cliproxy/config.yaml"

if [ ! -s "$ROOT/secrets/antigravity.env" ]; then
  write_secret "$ROOT/secrets/antigravity.env" \
    "PORT=8080" \
    "WEBUI_PASSWORD=$(random_hex)" \
    "API_KEY=$(random_hex)"
fi

if [ ! -s "$ROOT/secrets/omniroute.env" ]; then
  write_secret "$ROOT/secrets/omniroute.env" \
    "DASHBOARD_PORT=20128" \
    "API_PORT=20129" \
    "LIVE_WS_PORT=20132" \
    "APP_BIND_HOST=127.0.0.1" \
    "REQUIRE_API_KEY=true" \
    "JWT_SECRET=$(random_hex)" \
    "API_KEY_SECRET=$(random_hex)" \
    "STORAGE_ENCRYPTION_KEY=$(random_hex)" \
    "INITIAL_PASSWORD=$(random_hex)" \
    "OMNIROUTE_MEMORY_MB=2048"
fi

if [ ! -s "$ROOT/secrets/ebi.env" ]; then
  write_secret "$ROOT/secrets/ebi.env" \
    "CCDB_FRONTENDS=console" \
    "API_PORT=8099" \
    "CCDB_CONSOLE_PORT=8100" \
    "CCDB_CONSOLE_HOST=0.0.0.0" \
    "CCDB_EXECUTION_MODE=native"
fi
if ! grep -q '^CCDB_CONSOLE_HOST=' "$ROOT/secrets/ebi.env"; then
  printf '%s\n' 'CCDB_CONSOLE_HOST=0.0.0.0' >>"$ROOT/secrets/ebi.env"
  chmod 0600 "$ROOT/secrets/ebi.env"
fi

if [ ! -s "$ROOT/state/opencodex/config.json" ]; then
  cp "$ROOT/sources/opencodex/docker/config.json" "$ROOT/state/opencodex/config.json"
  chown 1000:1000 "$ROOT/state/opencodex/config.json"
  chmod 0600 "$ROOT/state/opencodex/config.json"
fi

if [ -z "$SITE_SOURCE" ]; then
  SITE_SOURCE="$ROOT/portal/site/index.html"
fi
if [ -f "$SITE_SOURCE" ] && [ "$SITE_SOURCE" != "$ROOT/portal/site/index.html" ]; then
  cp "$SITE_SOURCE" "$ROOT/portal/site/index.html"
fi
if [ -f "$TAXONOMY_SOURCE" ]; then
  cp "$TAXONOMY_SOURCE" "$ROOT/portal/site/research-taxonomy.json"
fi

if [ ! -s "$ROOT/state/opencodex/service-api-token" ]; then
  openssl rand -hex 32 | docker compose -f "$COMPOSE_FILE" run --rm -T opencodex bun run docker/bootstrap-token.ts
fi

docker compose -f "$COMPOSE_FILE" build cliproxyapi antigravity_proxy opencodex ebi_relay
docker compose -f "$COMPOSE_FILE" pull omniroute omniroute_redis portal
docker compose -f "$COMPOSE_FILE" up -d
docker compose -f "$COMPOSE_FILE" ps
