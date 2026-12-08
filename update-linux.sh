#!/usr/bin/env bash
# Cyno Bot: after pulling new code on Linux, install any new Python packages. Safe to run any time.
set -euo pipefail
cd "$(dirname "$0")"
export PATH="$HOME/.local/bin:$PATH"
if [ ! -x .venv/bin/python ]; then echo "Run 'bash setup-linux.sh' first."; exit 1; fi
uv pip install --python .venv -r requirements.txt
.venv/bin/python -m cyno.control.install_icons
echo "Done. Now open Cyno Control."
