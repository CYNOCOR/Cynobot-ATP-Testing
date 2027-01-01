#!/usr/bin/env bash
# Cyno Bot — start server + native wrapped Chest & Face windows on Linux (no browser needed).
#   Normal mode:              bash start-linux.sh
#   Locked robot kiosk mode:  bash start-linux.sh --kiosk
#   Headless server only:     bash start-linux.sh --server-only
set -euo pipefail
cd "$(dirname "$0")"
PORT="${PORT:-7860}"

# Debian 13 / Linux CPU & RAM optimizations (ideal for i7 9th Gen 6c/12t, 16 GB RAM):
# - MALLOC_ARENA_MAX=2 prevents glibc multi-thread arena RAM bloat (saves ~200-500 MB)
# - Cap native thread pools to 4 so Whisper/ONNX never starve PyQt6 displays or hyperthreads
PHYS_CORES="$(lscpu -p=Core,Socket 2>/dev/null | grep -v '^#' | sort -u | wc -l || nproc || echo 4)"
CAP_THREADS=$(( PHYS_CORES > 4 ? 4 : (PHYS_CORES < 2 ? 2 : PHYS_CORES) ))
export MALLOC_ARENA_MAX="${MALLOC_ARENA_MAX:-2}"
export OMP_NUM_THREADS="${OMP_NUM_THREADS:-$CAP_THREADS}"
export OPENBLAS_NUM_THREADS="${OPENBLAS_NUM_THREADS:-$CAP_THREADS}"
export MKL_NUM_THREADS="${MKL_NUM_THREADS:-$CAP_THREADS}"
export NUMEXPR_NUM_THREADS="${NUMEXPR_NUM_THREADS:-$CAP_THREADS}"
export ORT_NUM_THREADS="${ORT_NUM_THREADS:-$CAP_THREADS}"
export CT2_VERBOSE="${CT2_VERBOSE:-0}"
export PYTHONUNBUFFERED=1

[ -x .venv/bin/python ] || { echo "Run 'bash setup-linux.sh' first."; exit 1; }

KIOSK=0
SERVER_ONLY=0
for arg in "$@"; do
  case "$arg" in
    --kiosk) KIOSK=1 ;;
    --server-only) SERVER_ONLY=1 ;;
  esac
done

if [ "$SERVER_ONLY" -eq 0 ] && [ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ]; then
  (
    for _ in $(seq 1 60); do
      curl -fsS "http://localhost:$PORT/api/state" >/dev/null 2>&1 && break
      sleep 1
    done
    sleep 0.4
    TOKEN="$(.venv/bin/python -c 'from cyno import kiosk; print(kiosk.read_token())' 2>/dev/null || true)"
    if [ -n "$TOKEN" ]; then
      if [ "$KIOSK" -eq 1 ]; then
        # Open locked Chest kiosk if a staff PIN is configured; otherwise normal wrapped Chest window.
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
