#!/usr/bin/env bash
# End-to-end: the Foldmark web build, driven in headless Chromium, against the Practice API and its
# background engine on a fresh, disposable data directory. The API serves the web build itself, so
# the app runs on one local origin, as `scripts/foldmark.sh start` runs it. Offline once
# node_modules are installed.
# Usage: scripts/e2e_mobile.sh [screenshot_dir]
# Needs: uv, Node 22, `npm ci` in apps/mobile, and Playwright with Chromium on the machine.
set -euo pipefail
cd "$(dirname "$0")/.."
root="$(pwd)"
shots="${1:-$root/apps/mobile/e2e-shots}"
tmp="$(mktemp -d)"
port=8797
cleanup() { kill "${api_pid:-}" 2>/dev/null || true; rm -rf "$tmp"; }
trap cleanup EXIT

if curl -s "http://127.0.0.1:$port" >/dev/null 2>&1; then echo "port $port is in use" >&2; exit 2; fi
# Screenshots: <shots>/<width>/NN-view.png for widths 390, 768 and 1440 (old captures are replaced).
mkdir -p "$shots" && rm -f "$shots"/*.png "$shots"/390/*.png "$shots"/768/*.png "$shots"/1440/*.png
(cd apps/mobile && EXPO_PUBLIC_API_URL="" EXPO_OFFLINE=1 CI=1 npx expo export --platform web --output-dir "$tmp/web" \
  >"$tmp/export.log" 2>&1) || { cat "$tmp/export.log"; exit 1; }
FOLDMARK_DATA_DIR="$tmp/data" FOLDMARK_WEB_DIR="$tmp/web" uv run axiom serve --port $port >"$tmp/api.log" 2>&1 &
api_pid=$!
for _ in $(seq 1 120); do curl -sf "http://127.0.0.1:$port/v1/health" >/dev/null && break; sleep 0.25; done
curl -sf "http://127.0.0.1:$port/v1/health" >/dev/null || { cat "$tmp/api.log"; exit 1; }
(cd apps/mobile && NODE_PATH="$(npm root -g)" node e2e/journey.cjs "http://127.0.0.1:$port" "$shots")
echo "e2e_mobile.sh: journey passed; screenshots in $shots"
