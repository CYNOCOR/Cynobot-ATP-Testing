#!/usr/bin/env bash
# Cyno Bot — start server + native wrapped Chest & Face windows on macOS (no browser needed):
#   Normal mode:              bash start-mac.sh
#   Locked robot kiosk mode:  bash start-mac.sh --kiosk
#   Headless server only:     bash start-mac.sh --server-only
set -euo pipefail
cd "$(dirname "$0")"
PORT="${PORT:-7860}"

[ -x .venv/bin/python ] || { echo "Run 'bash setup-mac.sh' first."; exit 1; }

KIOSK=0
SERVER_ONLY=0
for arg in "$@"; do
  case "$arg" in
    --kiosk) KIOSK=1 ;;
    --server-only) SERVER_ONLY=1 ;;
  esac
done

if [ "$SERVER_ONLY" -eq 0 ]; then
  (
    for _ in $(seq 1 60); do
      curl -fsS "http://localhost:$PORT/api/state" >/dev/null 2>&1 && break
      sleep 1
    done
    sleep 0.4
    TOKEN="$(.venv/bin/python -c 'from cyno import kiosk; print(kiosk.read_token())' 2>/dev/null || true)"
    if [ -n "$TOKEN" ]; then
      if [ "$KIOSK" -eq 1 ]; then
        curl -fsS -X POST "http://localhost:$PORT/api/kiosk/open" \
          -H "Content-Type: application/json" \
          -d "{\"token\":\"$TOKEN\"}" >/dev/null 2>&1 || \
        curl -fsS -X POST "http://localhost:$PORT/api/displays/open" \
          -H "Content-Type: application/json" \
          -d "{\"token\":\"$TOKEN\",\"page\":\"chest\",\"fullscreen\":true}" >/dev/null 2>&1 || true
        curl -fsS -X POST "http://localhost:$PORT/api/displays/open" \
          -H "Content-Type: application/json" \
          -d "{\"token\":\"$TOKEN\",\"page\":\"face\",\"fullscreen\":true}" >/dev/null 2>&1 || true
      else
        curl -fsS -X POST "http://localhost:$PORT/api/displays/open" \
          -H "Content-Type: application/json" \
          -d "{\"token\":\"$TOKEN\",\"page\":\"chest\"}" >/dev/null 2>&1 || true
        curl -fsS -X POST "http://localhost:$PORT/api/displays/open" \
          -H "Content-Type: application/json" \
          -d "{\"token\":\"$TOKEN\",\"page\":\"face\"}" >/dev/null 2>&1 || true
      fi
    fi
  ) &
fi

echo "Starting Cyno on http://localhost:$PORT  (Ctrl+C to stop)"
exec .venv/bin/python -m cyno.supervise   # starts the server, and starts it again if it crashes
