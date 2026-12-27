#!/bin/bash
# Run on the hub:  sudo bash set-admin-password.sh
# You type a password; admin commands then need it. Puts everything back if the new password doesn't work.
set -u; U=${1:-pi}; OLD=${2:-/etc/sudoers.d/90-cloud-init-users}; NEW=/etc/sudoers.d/90-gridkeeper-$U
[ "$(id -u)" = 0 ] || { echo "Run it with sudo"; exit 1; }
[ -e "$OLD" ] || { echo "Already done, nothing changed"; exit 1; }
KEEP=/root/$(basename "$OLD").orig; T=$(mktemp)
S=$(command -v systemctl)
printf '%s ALL=(root) NOPASSWD: %s restart power-lora, %s restart power-dash\n' "$U" "$S" "$S" > "$T"
visudo -cqf "$T" || { echo "Rule check failed, nothing changed"; exit 1; }
echo "Choose the hub's admin password for '$U'. Nothing shows while you type."
until passwd "$U"; do echo "Try again, or press Ctrl-C to stop (nothing has changed)."; sleep 1; done
back() { cp -p "$KEEP" "$OLD"; rm -f "$NEW"; echo "PUT BACK: admin commands work as before."; exit 1; }
cp -p "$OLD" "$KEEP"; chmod 600 "$KEEP"; trap back INT TERM HUP
install -m 440 -o root -g root "$T" "$NEW" && rm -f "$OLD" "$T" && visudo -cq || back
chmod 440 "$NEW"
echo; echo "Checking it: type the same password once more."
runuser -u "$U" -- sudo -k true || back
runuser -u "$U" -- sudo -K
trap - INT TERM HUP
runuser -u "$U" -- sudo -n true 2>/dev/null && { echo "Still works without a password"; back; }
echo "DONE: admin commands on the hub now need your password."
