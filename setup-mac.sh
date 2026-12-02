#!/usr/bin/env bash
# Cyno Bot — one-time setup for macOS. Safe to re-run.
#   Double-click is not supported on .sh; run in Terminal:  bash setup-mac.sh
set -euo pipefail
cd "$(dirname "$0")"

step() { printf "\n\033[1;36m==> %s\033[0m\n" "$1"; }

step "1/5  uv (Python manager)"
if ! command -v uv >/dev/null 2>&1; then
  curl -LsSf https://astral.sh/uv/install.sh | sh
  export PATH="$HOME/.local/bin:$PATH"
fi
uv --version

step "2/5  Python 3.12 environment (.venv)"
[ -d .venv ] || uv venv --python 3.12 .venv

step "3/5  Python packages"
uv pip install --python .venv -r requirements.txt

step "4/5  Gemini API key (.env)"
.venv/bin/python -m cyno.setup_env

step "5/5  Download lightweight wake-word listener (~75 MB)"
.venv/bin/python -c "from cyno import wake; wake.get_whisper(); wake.make_vad(); print('[ok] Wake-word listener ready')"

.venv/bin/python -m cyno.control.install_icons

printf "\n\033[1;32mSetup complete.\033[0m Open the control app: double-click 'Cyno Control.command'  (or run: bash start-mac.sh)\n"
