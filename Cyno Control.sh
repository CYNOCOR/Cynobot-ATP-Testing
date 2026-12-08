#!/usr/bin/env bash
# Cyno Control for Debian / Linux: launch from the Desktop icon, App Menu, or Terminal.
set -euo pipefail
cd "$(dirname "$0")"

export PYTHONUTF8=1
export PYTHONUNBUFFERED=1

if [ ! -x .venv/bin/python ]; then
  msg="Python environment (.venv) not found. Run 'bash setup-linux.sh' in the cyno-brain folder first."
  if command -v zenity >/dev/null 2>&1 && [ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ]; then
    zenity --error --title="Cyno Control" --text="$msg" --no-markup || true
  else
    echo "$msg" >&2
  fi
  exit 1
fi

exec .venv/bin/python -m cyno.control "$@"
