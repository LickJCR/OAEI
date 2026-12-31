#!/usr/bin/env bash
# Publish only a snapshot that has passed the audit on the named server.
set -euo pipefail
umask 077
cd /data/oaei-agy-pool/matrix-v1
export OAEI_NODE
OAEI_NODE="$(hostname -s)"
if [[ "$#" -ne 1 || "$OAEI_NODE" != "$1" ]]; then
    echo 'Supply the intended short hostname and run on that host.' >&2
    exit 1
fi
export NAV_IMAGE
NAV_IMAGE="$(python3 -c 'import matrix; image=matrix.read(matrix.ROOT/"images.lock.json")["entry"]; assert matrix.resolve(image["ref"])==image["id"]; print(image["ref"])')"
mkdir -p published staging
exec 9>staging/portal.lock
flock -n 9
stage="$(mktemp -d staging/publish.XXXXXX)"
trap 'rm -f "$stage/"{audit.json,index.html,readback.html,headers} && rmdir "$stage"' EXIT
python3 audit.py > "$stage/audit.json"
python3 render.py --ledger test-groups.json "$stage/audit.json" "$stage/index.html"
grep -Fq "const server = '$OAEI_NODE';" "$stage/index.html"
chmod 644 portal.Caddyfile "$stage/index.html"
docker compose -f portal.compose.yml up -d --no-build --pull never
mv "$stage/index.html" published/index.html
curl --noproxy '*' -fsS --retry 6 --retry-delay 1 --retry-connrefused --retry-all-errors --max-time 5 \
  --dump-header "$stage/headers" http://127.0.0.1:18500/ -o "$stage/readback.html"
grep -Fqi "X-OAEI-Node: $OAEI_NODE" "$stage/headers"
cmp "$stage/readback.html" published/index.html
mv "$stage/audit.json" audit.json
sha256sum published/index.html audit.json
