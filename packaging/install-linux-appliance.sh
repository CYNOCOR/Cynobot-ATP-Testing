#!/usr/bin/env bash
# Optional "set-and-forget" Debian XFCE robot appliance setup:
#   1. Enables zram compressed swap (ideal for 8 GB RAM laptops) + silent security updates
#   2. Disables XFCE screen blanking / sleep so Cynobot's displays stay awake all day
#   3. Installs an optional XDG autostart entry to boot Cynobot automatically on login
set -euo pipefail
cd "$(dirname "$0")/.."
ROOT="$(pwd)"

[ -x .venv/bin/python ] || { echo "Run 'bash setup-linux.sh' first."; exit 1; }

step() { printf "\n\033[1;36m==> %s\033[0m\n" "$1"; }

SUDO=""
if [ "$(id -u)" -ne 0 ] && command -v sudo >/dev/null 2>&1; then
  SUDO="sudo"
fi

step "1/3  8 GB RAM tuning (zram) & unattended security updates"
if command -v apt-get >/dev/null 2>&1 && { [ "$(id -u)" -eq 0 ] || [ -n "$SUDO" ]; }; then
  $SUDO apt-get update -qq
  $SUDO apt-get install -y --no-install-recommends zram-tools unattended-upgrades || true
  if [ -f /etc/default/zramswap ]; then
    $SUDO sed -i 's/^#*PERCENT=.*/PERCENT=50/' /etc/default/zramswap || true
    $SUDO systemctl restart zramswap 2>/dev/null || true
    echo "[ok] zram compressed RAM swap enabled (50%)"
  fi
fi

step "2/3  Disable XFCE screen blanking & display sleep"
if command -v xfconf-query >/dev/null 2>&1 && [ -n "${DISPLAY:-}" ]; then
  xfconf-query -c xfce4-power-manager -p /xfce4-power-manager/dpms-enabled -n -t bool -s false || true
  xfconf-query -c xfce4-power-manager -p /xfce4-power-manager/blank-on-ac -n -t int -s 0 || true
  xfconf-query -c xfce4-power-manager -p /xfce4-power-manager/inactivity-on-ac -n -t int -s 0 || true
  xfconf-query -c xfce4-power-manager -p /xfce4-power-manager/lid-action-on-ac -n -t uint -s 0 || true
  echo "[ok] XFCE power saving & lid-close sleep disabled on AC power"
fi

step "3/3  Install optional auto-start on desktop login"
AUTOSTART_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/autostart"
mkdir -p "$AUTOSTART_DIR"
cat > "$AUTOSTART_DIR/cynobot-appliance.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Cynobot Appliance
Comment=Start Cynobot brain and wrapped displays on login
Exec="$ROOT/start-linux.sh" --kiosk
Path=$ROOT
Icon=$ROOT/cyno/control/assets/cyno-control-icon.png
Terminal=false
X-GNOME-Autostart-enabled=true
EOF
chmod +x "$AUTOSTART_DIR/cynobot-appliance.desktop"
echo "[ok] Autostart entry installed: $AUTOSTART_DIR/cynobot-appliance.desktop"
echo "     (Remove that file anytime if you prefer starting manually from Cyno Control.)"
