#!/usr/bin/env bash
# Run ONCE on the Debian robot laptop (testing phase, same Wi-Fi):
#   bash packaging/enable-remote-access.sh
#
# Sets up:
#   1. SSH server          -> terminal + file copy from your Mac
#   2. Avahi (mDNS)        -> reach the laptop as  <hostname>.local  (no IP hunting)
#   3. x11vnc (localhost)  -> see/control the real robot screen, ONLY through an SSH tunnel
#   4. Cyno server stays bound to 127.0.0.1 (reach it via SSH tunnel too) - nothing else is exposed.
set -euo pipefail

step() { printf "\n\033[1;36m==> %s\033[0m\n" "$1"; }

SUDO=""
if [ "$(id -u)" -ne 0 ]; then
  command -v sudo >/dev/null 2>&1 || { echo "Install sudo first (run 'su -' then 'apt install sudo')."; exit 1; }
  SUDO="sudo"
fi

step "1/4  Installing openssh-server, avahi-daemon, x11vnc"
$SUDO apt-get update -qq
$SUDO apt-get install -y --no-install-recommends openssh-server avahi-daemon x11vnc
$SUDO systemctl enable --now ssh avahi-daemon

step "2/4  Keeping the laptop awake & reachable on Wi-Fi (disable Wi-Fi power saving)"
if [ -d /etc/NetworkManager/conf.d ]; then
  printf "[connection]\nwifi.powersave = 2\n" | $SUDO tee /etc/NetworkManager/conf.d/99-cyno-wifi-powersave.conf >/dev/null
  $SUDO systemctl restart NetworkManager || true
fi

step "3/4  VNC password for the screen-sharing (only reachable through the SSH tunnel)"
mkdir -p "$HOME/.vnc"
if [ ! -f "$HOME/.vnc/passwd" ]; then
  echo "Choose a VNC password (you'll type it on your Mac when connecting):"
  x11vnc -storepasswd "$HOME/.vnc/passwd"
fi

AUTOSTART="${XDG_CONFIG_HOME:-$HOME/.config}/autostart"
mkdir -p "$AUTOSTART"
cat > "$AUTOSTART/cyno-x11vnc.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Cyno Remote Screen (x11vnc)
Exec=x11vnc -display :0 -auth guess -forever -loop -noxdamage -repeat -shared -localhost -rfbport 5900 -rfbauth $HOME/.vnc/passwd -o $HOME/.vnc/x11vnc.log
Terminal=false
X-GNOME-Autostart-enabled=true
EOF
# Start it now too, if we are inside the desktop session
if [ -n "${DISPLAY:-}" ] && ! pgrep -x x11vnc >/dev/null 2>&1; then
  nohup x11vnc -display "$DISPLAY" -auth guess -forever -loop -noxdamage -repeat -shared -localhost \
    -rfbport 5900 -rfbauth "$HOME/.vnc/passwd" -o "$HOME/.vnc/x11vnc.log" >/dev/null 2>&1 &
fi

step "4/4  Firewall (only if ufw is active): allow SSH from the local network"
if command -v ufw >/dev/null 2>&1 && $SUDO ufw status | grep -q "Status: active"; then
  $SUDO ufw allow ssh
fi

HOST="$(hostname)"
IP="$(hostname -I 2>/dev/null | awk '{print $1}')"
printf "\n\033[1;32mRemote access ready.\033[0m\n"
echo "  Laptop user : $USER"
echo "  Hostname    : $HOST.local"
echo "  IP address  : ${IP:-unknown}"
echo
echo "On your Mac, run:  bash packaging/remote-debian.sh $USER@$HOST.local"
echo "(if .local doesn't resolve, use the IP: $USER@${IP:-<ip>})"
