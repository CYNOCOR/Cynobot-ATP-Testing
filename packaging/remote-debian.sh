#!/usr/bin/env bash
# Run on your Mac (same Wi-Fi as the Debian robot laptop).
#
#   bash packaging/remote-debian.sh user@hostname.local            # terminal
#   bash packaging/remote-debian.sh user@hostname.local screen     # see/control the robot's screen (VNC over SSH)
#   bash packaging/remote-debian.sh user@hostname.local tunnel     # open Cyno Control APIs & /admin in your Mac browser
#   bash packaging/remote-debian.sh user@hostname.local push       # copy this project to ~/cyno-brain on the laptop
#   bash packaging/remote-debian.sh user@hostname.local logs       # follow the server log
#   bash packaging/remote-debian.sh user@hostname.local start|stop # start/stop Cyno on the laptop
set -euo pipefail

TARGET="${1:-}"
MODE="${2:-shell}"
[ -n "$TARGET" ] || { sed -n '2,12p' "$0"; exit 1; }
cd "$(dirname "$0")/.."

SSH_OPTS=(-o ServerAliveInterval=30 -o ExitOnForwardFailure=yes)
REMOTE_DIR="cyno-brain"
PORT="${PORT:-7860}"

case "$MODE" in
  shell)
    exec ssh "${SSH_OPTS[@]}" "$TARGET"
    ;;
  screen)
    echo "Opening VNC tunnel... (VNC password = the one you set on the laptop)"
    ssh "${SSH_OPTS[@]}" -f -N -L 5901:localhost:5900 "$TARGET"
    open "vnc://localhost:5901"
    echo "Screen sharing opened. Close the tunnel later with:  pkill -f 'L 5901:localhost:5900'"
    ;;
  tunnel)
    echo "Cyno on the laptop -> http://localhost:$PORT on this Mac"
    echo "  Chest : http://localhost:$PORT/chest/    Admin : http://localhost:$PORT/admin/"
    echo "(Ctrl+C to close the tunnel)"
    exec ssh "${SSH_OPTS[@]}" -N -L "$PORT:localhost:$PORT" "$TARGET"
    ;;
  push)
    command -v rsync >/dev/null || { echo "rsync is required."; exit 1; }
    rsync -az --delete --info=progress2 \
      --exclude '.venv' --exclude '.git' --exclude '__pycache__' --exclude '.DS_Store' \
      --exclude 'data/display_profile' --exclude 'data/kiosk_profile' --exclude 'data/sync_state.json' \
      --exclude 'data/kiosk.json' --exclude 'android' --exclude '.env' --exclude 'node_modules' \
      --exclude 'data/learned_memory.db*' --exclude 'data/sync_outbox.json' --exclude 'data/voice_mode.json' \
      --exclude 'data/usage.json' --exclude 'data/game_scores.json' --exclude 'data/greeting_cache' \
      --exclude 'data/open_windows.json' --exclude 'data/questions.json' --exclude 'data/stats_daily.json' \
      --exclude 'data/events.json' --exclude 'data/rooms.json' --exclude 'data/media/places' --exclude 'data/wake_clips' --exclude 'data/voices' --exclude 'models' --exclude 'data/cyno-server.log' \
      ./ "$TARGET:$REMOTE_DIR/"
    echo "Pushed. (.env is NOT copied: create it once on the laptop with:  nano ~/$REMOTE_DIR/.env )"
    echo "Then on the laptop:  cd ~/$REMOTE_DIR && bash setup-linux.sh   (first time)  or  bash update-linux.sh"
    ;;
  logs)
    exec ssh "${SSH_OPTS[@]}" "$TARGET" "tail -f ~/$REMOTE_DIR/data/cyno-server.log"
    ;;
  start)
    ssh "${SSH_OPTS[@]}" "$TARGET" "cd ~/$REMOTE_DIR && DISPLAY=:0 nohup bash start-linux.sh > data/cyno-server.log 2>&1 &"
    echo "Started on the laptop. Watch it with:  bash packaging/remote-debian.sh $TARGET logs"
    ;;
  stop)
    ssh "${SSH_OPTS[@]}" "$TARGET" "pkill -f 'cyno.server' || true; pkill -f 'cyno.window' || true"
    echo "Stopped."
    ;;
  *)
    echo "Unknown mode: $MODE"; exit 1;;
esac
