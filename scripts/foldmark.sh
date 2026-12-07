#!/usr/bin/env bash
# Foldmark on localhost: the Practice API, the background engine and the web app, served together
# at http://127.0.0.1:8787 by one background process. SYNTHETIC fixture, simulated money; no broker.
#
#   scripts/foldmark.sh start [--rebuild]   build the web app if missing or stale, start in background
#   scripts/foldmark.sh stop                stop it (the engine finishes its current step first)
#   scripts/foldmark.sh restart [--rebuild]
#   scripts/foldmark.sh status              process, engine heartbeat, integrity, job counts
#   scripts/foldmark.sh logs [-f]           server log (follow with -f)
#   scripts/foldmark.sh build               rebuild the web app only
#
# Needs: uv; Node 22 with npm, only to build the web app. Loopback only: `axiom serve` refuses any
# other address. Demo data lives in var/foldmark-demo (FOLDMARK_DATA_DIR); it is git-ignored and
# survives restarts. To start over, stop the server and delete that directory yourself.
set -euo pipefail
cd "$(dirname "$0")/.."
root="$(pwd)"
host=127.0.0.1
port="${FOLDMARK_PORT:-8787}"
run_dir="$root/var/foldmark"
data_dir="${FOLDMARK_DATA_DIR:-$root/var/foldmark-demo}"
web_dir="$root/apps/mobile/dist"
pid_file="$run_dir/serve.pid"
log_file="$run_dir/serve.log"
url="http://$host:$port"

running() { [[ -f "$pid_file" ]] && kill -0 "$(cat "$pid_file")" 2>/dev/null; }

build() {
  command -v npm >/dev/null || { echo "Building the web app needs Node 22 and npm." >&2; exit 2; }
  echo "Building the web app (apps/mobile -> dist)…"
  (
    cd apps/mobile
    [[ -d node_modules ]] || npm ci --no-audit --no-fund
    # Empty API URL: the app calls the origin that served it, i.e. this server.
    EXPO_PUBLIC_API_URL="" EXPO_OFFLINE=1 CI=1 npx expo export --platform web --output-dir dist >/dev/null
  )
}

health() { curl -sf "$url/v1/health" 2>/dev/null; }

# The build is stale if any app source file is newer than it.
stale() {
  [[ ! -f "$web_dir/index.html" ]] && return 0
  [[ -n "$(find apps/mobile/src apps/mobile/App.tsx apps/mobile/index.ts apps/mobile/app.json \
    apps/mobile/package.json apps/mobile/assets -newer "$web_dir/index.html" -print -quit 2>/dev/null)" ]]
}

start() {
  if running; then echo "Foldmark is already running (pid $(cat "$pid_file")): $url"; return 0; fi
  if curl -s -o /dev/null "$url" 2>/dev/null; then
    echo "Port $port is in use by another process. Stop it or set FOLDMARK_PORT." >&2; exit 2
  fi
  if [[ "${1:-}" == "--rebuild" ]] || stale; then build; fi
  mkdir -p "$run_dir"
  uv sync --frozen --quiet
  echo "=== start $(date -u +%FT%TZ) ===" >>"$log_file"
  FOLDMARK_DATA_DIR="$data_dir" FOLDMARK_WEB_DIR="$web_dir" \
    nohup "$root/.venv/bin/axiom" serve --host "$host" --port "$port" >>"$log_file" 2>&1 &
  echo $! >"$pid_file"
  for _ in $(seq 1 120); do
    health >/dev/null && break
    running || { echo "The server exited during start-up. Last log lines:" >&2; tail -n 20 "$log_file" >&2; exit 1; }
    sleep 0.25
  done
  health >/dev/null || { echo "No answer from $url after 30 s; see scripts/foldmark.sh logs" >&2; exit 1; }
  echo "Foldmark is running at $url (pid $(cat "$pid_file"))"
  echo "  data: $data_dir   log: $log_file"
  status_line
}

stop() {
  if ! running; then echo "Foldmark is not running."; rm -f "$pid_file"; return 0; fi
  local pid; pid="$(cat "$pid_file")"
  kill -TERM "$pid"
  for _ in $(seq 1 40); do kill -0 "$pid" 2>/dev/null || break; sleep 0.25; done
  if kill -0 "$pid" 2>/dev/null; then echo "Still running after 10 s; sending KILL." >&2; kill -KILL "$pid"; fi
  rm -f "$pid_file"
  echo "Foldmark stopped."
}

status_line() {
  health | python3 -c "$(cat <<'EOF'
import json, sys
h = json.load(sys.stdin)
e = h["engine"]
w, i = e["worker"], e["integrity"]
print("  status: %s   mode: %s on %s data   live trading: %s"
      % (h["status"], h["mode"], h["evidence"], h["live_trading"]))
print("  engine: worker %s, %s ticks, last %s s ago"
      % ("running" if w["running"] else "stopped", w["ticks"], w["tick_age_seconds"]))
print("  integrity: %s (%s)" % ("ok" if i["ok"] else i["ok"], i["detail"]))
print("  jobs: %s   forecasts stored: %s" % (e["jobs"]["counts"], e["forecast_store"]))
print("  web app: %s" % ("served at /" if h["web_client"] else "not built"))
EOF
)"
}

status() {
  if running; then
    echo "Foldmark is running at $url (pid $(cat "$pid_file"))"
    status_line || echo "  (no health answer yet)"
  else
    echo "Foldmark is not running. Start it with: scripts/foldmark.sh start"
    return 3
  fi
}

case "${1:-}" in
  start) start "${2:-}" ;;
  stop) stop ;;
  restart) stop; start "${2:-}" ;;
  status) status ;;
  logs) if [[ "${2:-}" == "-f" ]]; then tail -n 50 -f "$log_file"; else tail -n 80 "$log_file"; fi ;;
  build) build; echo "Built $web_dir" ;;
  *) sed -n '2,13p' "$0"; exit 2 ;;
esac
