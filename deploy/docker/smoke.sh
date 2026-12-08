#!/usr/bin/env bash
# Read-only HTTP smoke; browser runtime checks live in browser-smoke.mjs.
set -euo pipefail
base="${1:-http://127.0.0.1:8090}"
smoke_tmp="$(mktemp -d)"
trap 'rm -rf "$smoke_tmp"' EXIT
check() {
  local path="$1" cache="${2:-}" mime="${3:-}"
  curl --fail --silent --show-error --head "$base$path" > "$smoke_tmp/headers"
  for header in 'Cross-Origin-Opener-Policy: same-origin' 'Cross-Origin-Embedder-Policy: require-corp' 'Cross-Origin-Resource-Policy: same-origin'; do
    grep -Fiq "$header" "$smoke_tmp/headers"
  done
  if [ -n "$cache" ]; then grep -Fiq "$cache" "$smoke_tmp/headers"; fi
  if [ -n "$mime" ]; then grep -Fiq "Content-Type: $mime" "$smoke_tmp/headers"; fi
}
[ "$(curl --fail --silent --show-error "$base/healthz")" = ok ]
curl --fail --silent --show-error "$base/api/health" > "$smoke_tmp/health.json"
python3 -c '
import json, os, sys
h = json.load(open(sys.argv[1]))
assert h["status"] == "ok", h
nw = h.get("native_worker") or {}
if nw.get("configured") and os.environ.get("WEBVSP_SMOKE_ALLOW_NO_WORKER") != "1":
    assert nw.get("healthy") is True, f"vsp-worker unhealthy: {nw}"
    assert nw.get("step_export") is True, f"vsp-worker missing STEP support: {nw}"
    assert nw.get("render_views") is True, f"vsp-worker missing render_views support: {nw}"
' "$smoke_tmp/health.json"
check / no-cache text/html
check /coi-sw.js no-cache
for program in vsp vsp_worker vspaero vsploads; do check "/wasm/$program.wasm" must-revalidate application/wasm; done
check /pyodide/pyodide.mjs must-revalidate application/javascript
curl --fail --silent --show-error "$base/" > "$smoke_tmp/index.html"
asset="$(python3 -c 'import re,sys; s=open(sys.argv[1]).read(); print(re.search(r"(?:src|href)=\"\.?(/assets/[^\"]+\.js)\"",s)[1])' "$smoke_tmp/index.html")"
check "$asset" immutable application/javascript
curl --fail --silent --show-error "$base$asset" > "$smoke_tmp/app.js"
worker="$(python3 -c 'import re,sys; s=open(sys.argv[1]).read(); m=re.search(r"(?:assets/)?(sandbox\.worker-[\w-]+\.js)",s); print(m[1] if m else "")' "$smoke_tmp/app.js")"
if [ -z "$worker" ]; then
  for chunk in $(grep -oE '\./[A-Za-z0-9_.-]+\.js' "$smoke_tmp/app.js" | sed 's#^\./##' | sort -u); do
    curl --fail --silent --show-error "$base/assets/$chunk" > "$smoke_tmp/chunk.js" 2>/dev/null || continue
    worker="$(python3 -c 'import re,sys; s=open(sys.argv[1]).read(); m=re.search(r"(?:assets/)?(sandbox\.worker-[\w-]+\.js)",s); print(m[1] if m else "")' "$smoke_tmp/chunk.js")"
    [ -n "$worker" ] && break
  done
fi
if [ -n "$worker" ]; then
  check "/assets/$worker" immutable application/javascript
  curl --fail --silent --show-error --head "$base/assets/$worker" > "$smoke_tmp/worker-headers"
  grep -Fiq "Content-Security-Policy:" "$smoke_tmp/worker-headers"
  grep -Fqi "connect-src" "$smoke_tmp/worker-headers"
  grep -Fqi "pyodide/" "$smoke_tmp/worker-headers"
  grep -Fqi "worker-src 'none'" "$smoke_tmp/worker-headers"
else
  echo "sandbox worker asset was not discoverable in the main bundle" >&2
  exit 1
fi
# A missing asset is still a non-200 response; the shared isolation headers must survive.
curl --silent --show-error --head "$base/assets/missing-sandbox-worker.js" > "$smoke_tmp/missing-headers"
grep -Fqi "HTTP/1.1 404" "$smoke_tmp/missing-headers"
for header in 'Cross-Origin-Opener-Policy: same-origin' 'Cross-Origin-Embedder-Policy: require-corp' 'Cross-Origin-Resource-Policy: same-origin'; do
  grep -Fiq "$header" "$smoke_tmp/missing-headers"
done
# health supports GET only; an expected 405 HEAD response still carries isolation headers.
curl --silent --show-error --head "$base/api/health" > "$smoke_tmp/headers"
for header in 'Cross-Origin-Opener-Policy: same-origin' 'Cross-Origin-Embedder-Policy: require-corp' 'Cross-Origin-Resource-Policy: same-origin'; do
  grep -Fiq "$header" "$smoke_tmp/headers"
done
# Check headers on the actual WebSocket upgrade, then close without registering a host.
python3 - "$base" <<'PYWS'
import base64, os, socket, ssl, sys
from urllib.parse import urlparse
url = urlparse(sys.argv[1])
connection = socket.create_connection((url.hostname, url.port or (443 if url.scheme == 'https' else 80)), timeout=5)
if url.scheme == 'https':
    connection = ssl.create_default_context().wrap_socket(connection, server_hostname=url.hostname)
with connection:
    key = base64.b64encode(os.urandom(16)).decode()
    request = f"GET {url.path.rstrip('/')}/ws/host HTTP/1.1\r\nHost: {url.netloc}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n"
    connection.sendall(request.encode())
    headers = b''
    while b'\r\n\r\n' not in headers:
        data = connection.recv(4096)
        if not data: raise RuntimeError('WebSocket handshake closed early')
        headers += data
    text = headers.decode('latin1').lower()
    assert text.startswith('http/1.1 101'), text
    for header in ('cross-origin-opener-policy: same-origin', 'cross-origin-embedder-policy: require-corp', 'cross-origin-resource-policy: same-origin'):
        assert header in text, header
PYWS
printf 'HTTP smoke passed: %s\n' "$base"
