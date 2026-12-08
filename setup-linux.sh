#!/usr/bin/env bash
# Cyno Bot — one-time setup for Debian / Ubuntu / Mint Linux. Safe to re-run.
#   Run in Terminal:  bash setup-linux.sh
set -euo pipefail
cd "$(dirname "$0")"

step() { printf "\n\033[1;36m==> %s\033[0m\n" "$1"; }

step "1/6  System runtime libraries (Debian / Ubuntu)"
if command -v apt-get >/dev/null 2>&1; then
  SUDO=""
  if [ "$(id -u)" -ne 0 ]; then
    if command -v sudo >/dev/null 2>&1; then
      SUDO="sudo"
    else
      echo "[!!] 'sudo' is not installed. Run as root once ('su -') to install system libraries, or install sudo."
    fi
  fi
  if [ "$(id -u)" -eq 0 ] || [ -n "$SUDO" ]; then
    # Debian 13 / Ubuntu 24.04 renamed libasound2 -> libasound2t64; pick whichever exists.
    ASOUND_PKG="libasound2"
    if apt-cache show libasound2t64 >/dev/null 2>&1; then
      ASOUND_PKG="libasound2t64"
    fi
    $SUDO apt-get update -qq
    $SUDO apt-get install -y --no-install-recommends \
      ca-certificates curl zenity xdg-utils \
      libegl1 libgl1 libgbm1 libdrm2 \
      libxcb-cursor0 libxcb-icccm4 libxcb-image0 libxcb-keysyms1 \
      libxcb-randr0 libxcb-render-util0 libxcb-shape0 libxcb-xinerama0 libxcb-xkb1 \
      libxkbcommon-x11-0 libxkbcommon0 libxcomposite1 libxdamage1 libxrandr2 \
      libxtst6 libxss1 libxshmfence1 libnss3 libnspr4 libdbus-1-3 \
      libfontconfig1 libpulse0 "$ASOUND_PKG"
  fi
else
  echo "[i] Non-APT distro detected; skipping apt-get system library check."
fi

step "2/6  uv (Python manager)"
export PATH="$HOME/.local/bin:$PATH"
if ! command -v uv >/dev/null 2>&1; then
  curl -LsSf https://astral.sh/uv/install.sh | sh
  export PATH="$HOME/.local/bin:$PATH"
fi
uv --version

step "3/6  Python 3.12 environment (.venv)"
[ -d .venv ] || uv venv --python 3.12 .venv

step "4/6  Python packages + native wrapped window engine"
uv pip install --python .venv -r requirements.txt

step "5/6  Gemini API key (.env)"
.venv/bin/python -m cyno.setup_env

step "6/6  Download lightweight wake-word listener (~75 MB) & install launcher"
.venv/bin/python -c "from cyno import wake; wake.get_whisper(); wake.make_vad(); print('[ok] Wake-word listener ready')"
chmod +x "Cyno Control.sh" start-linux.sh update-linux.sh packaging/install-linux-appliance.sh 2>/dev/null || true
.venv/bin/python -m cyno.control.install_icons

printf "\n\033[1;32mSetup complete.\033[0m\n"
printf "  • Open Cyno Control from your Desktop / App Menu, or run:  ./\"Cyno Control.sh\"\n"
printf "  • Start brain + wrapped displays directly:                 bash start-linux.sh\n"
printf "  • Optional set-and-forget robot auto-start & zram setup:   bash packaging/install-linux-appliance.sh\n"
