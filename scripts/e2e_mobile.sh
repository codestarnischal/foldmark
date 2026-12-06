#!/usr/bin/env bash
# P1 end-to-end: the Foldmark web build, driven in headless Chromium, against a running Practice
# API on a fresh, disposable data directory. Offline once node_modules are installed.
# Usage: scripts/e2e_mobile.sh [screenshot_dir]
# Needs: uv, Node 22, `npm ci` in apps/mobile, and Playwright with Chromium on the machine.
set -euo pipefail
cd "$(dirname "$0")/.."
root="$(pwd)"
shots="${1:-$root/apps/mobile/e2e-shots}"
tmp="$(mktemp -d)"
api_port=8787 app_port=8081
cleanup() { kill "${api_pid:-}" "${web_pid:-}" 2>/dev/null || true; rm -rf "$tmp"; }
trap cleanup EXIT

for p in $api_port $app_port; do
  if curl -s "http://127.0.0.1:$p" >/dev/null 2>&1; then echo "port $p is in use" >&2; exit 2; fi
done

FOLDMARK_DATA_DIR="$tmp/data" uv run axiom serve --port $api_port >"$tmp/api.log" 2>&1 &
api_pid=$!
(cd apps/mobile && EXPO_OFFLINE=1 CI=1 npx expo export --platform web --output-dir "$tmp/web" >"$tmp/export.log" 2>&1)
python3 -m http.server $app_port --bind 127.0.0.1 --directory "$tmp/web" >"$tmp/web.log" 2>&1 &
web_pid=$!
for _ in $(seq 1 80); do
  curl -sf "http://127.0.0.1:$api_port/v1/health" >/dev/null && curl -sf "http://127.0.0.1:$app_port/" >/dev/null && break
  sleep 0.25
done
curl -sf "http://127.0.0.1:$api_port/v1/health" >/dev/null || { cat "$tmp/api.log"; exit 1; }
(cd apps/mobile && NODE_PATH="$(npm root -g)" node e2e/journey.cjs "http://127.0.0.1:$app_port" "$shots")
echo "e2e_mobile.sh: journey passed; screenshots in $shots"
