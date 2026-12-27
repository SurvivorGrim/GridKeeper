#!/bin/bash
# Installs or updates Grid Keeper on a Raspberry Pi. Run it from the downloaded folder:  ./install.sh
# Your settings, keys and history are in ~/.power-hub and are never touched. Asks for your password when it needs sudo.
set -euo pipefail; cd "$(dirname "$0")"
say() { printf '\n\033[1m%s\033[0m\n' "$*"; }
[ "$(id -u)" != 0 ] || { echo "Run this as your normal user, not with sudo."; exit 1; }
command -v apt-get >/dev/null || { echo "This needs Raspberry Pi OS or another Debian-based system."; exit 1; }
python3 -c 'import sys; sys.exit(sys.version_info < (3, 13))' || { echo "This needs Python 3.13, which comes with Raspberry Pi OS (Debian 13, trixie) or newer. Put a fresh Raspberry Pi OS on the card first."; exit 1; }
[ -f lora/pi/lora_hub.py ] && [ -f firmware/node/firmware.bin ] || { echo "Files are missing. Download the whole project again."; exit 1; }
EFLIB=f5455a4a12d3686d3a4d0311920bbee97ecbf9d2   # the version of ha-ef-ble this was tried with

say "1 of 5: system packages"
sudo apt-get update -q; sudo apt-get install -y -q python3-venv git bluez openssl

say "2 of 5: Python packages (a few minutes)"
[ -x ~/pw/bin/python ] || python3 -m venv ~/pw
~/pw/bin/pip install -q -r requirements.txt

say "3 of 5: EcoFlow library"
if [ "$(cat ~/ef/version 2>/dev/null)" != "$EFLIB" ]; then
  T=$(mktemp -d); git init -q "$T"; git -C "$T" fetch -q --depth 1 https://github.com/rabits/ha-ef-ble "$EFLIB"; git -C "$T" checkout -q FETCH_HEAD
  S=$T/custom_components/ef_ble/eflib; [ -f "$S/packet.py" ] || { echo "The EcoFlow library wasn't where it was expected."; exit 1; }
  mkdir -p ~/ef; [ ! -d ~/ef/eflib ] || mv ~/ef/eflib ~/ef/eflib.old-$(date +%s); cp -r "$S" ~/ef/eflib; echo "$EFLIB" > ~/ef/version
fi

say "4 of 5: Grid Keeper"
if [ -f ~/lora/lora_hub.py ]; then B=~/lora/backup/$(date +%Y%m%d-%H%M%S); mkdir -p "$B"; cp -r ~/lora/*.py ~/lora/web "$B/"; echo "The version you had is kept in $B"; fi
mkdir -p ~/lora/fw; cp -r lora/pi/*.py lora/pi/web ~/lora/; cp -r firmware/* ~/lora/fw/

say "5 of 5: start on boot"
sudo usermod -aG dialout "$USER"
sudo tee /etc/udev/rules.d/60-power-lora.rules >/dev/null <<'R'
SUBSYSTEM=="tty", ATTRS{idVendor}=="10c4", ATTRS{idProduct}=="ea60", SYMLINK+="power-lora", GROUP="dialout", MODE="0660"
SUBSYSTEM=="tty", ATTRS{idVendor}=="1a86", ATTRS{idProduct}=="55d4", SYMLINK+="power-lora", GROUP="dialout", MODE="0660"
SUBSYSTEM=="tty", ATTRS{idVendor}=="1a86", ATTRS{idProduct}=="7523", SYMLINK+="power-lora", GROUP="dialout", MODE="0660"
R
unit() { printf '[Unit]\nDescription=%s\nAfter=network-online.target\n[Service]\nUser=%s\nExecStart=%s\nRestart=always\nRestartSec=3\nNoNewPrivileges=yes\nProtectSystem=full\nPrivateTmp=yes\n[Install]\nWantedBy=multi-user.target\n' "$2" "$USER" "$3" | sudo tee "/etc/systemd/system/$1.service" >/dev/null; }
unit power-lora "Grid Keeper radio" "$HOME/pw/bin/python -u $HOME/lora/lora_hub.py run"
unit power-dash "Grid Keeper page" "$HOME/pw/bin/python -u $HOME/lora/dash.py run"
sudo udevadm control --reload; sudo udevadm trigger --subsystem-match=tty
sudo systemctl daemon-reload; sudo systemctl enable -q power-lora power-dash; sudo systemctl restart power-lora power-dash

say "Installed. Now the guided setup."
if [ -t 0 ]; then sg dialout -c "'$HOME/pw/bin/python' '$HOME/lora/setup.py'"; fi
echo "To open the setup again later:  ~/pw/bin/python ~/lora/setup.py"
