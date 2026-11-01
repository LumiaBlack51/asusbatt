#!/bin/bash
set -euo pipefail
[[ $EUID == 0 ]] || { printf 'Run this installer with sudo or pkexec.\n' >&2; exit 1; }
SOURCE_DIR="$(cd -- "$(dirname -- "$0")" && pwd)"
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
/bin/bash -n "$SOURCE_DIR/asusbatt"
[[ "$(/bin/bash "$SOURCE_DIR/asusbatt" --version)" == 0.2.0 ]]
for name in asusbatt-apply.service asusbatt-guard.timer asusbatt-resume; do
  [[ -f "$SOURCE_DIR/$name" ]] || { printf 'Missing install file: %s\n' "$name" >&2; exit 1; }
done
install -d -m 700 /run/asusbatt
exec 8>>/run/asusbatt/install.lock
chmod 600 /run/asusbatt/install.lock
flock -w 30 8
backup="/var/backups/asusbatt/$(date +%Y%m%d-%H%M%S)-$$"
install -d -m 700 "$backup"
for path in /usr/local/bin/asusbatt /etc/systemd/system/asusbatt-apply.service \
    /etc/systemd/system/asusbatt-guard.timer /usr/lib/systemd/system-sleep/asusbatt-resume \
    /etc/asusbatt.conf /var/lib/asusbatt/state; do
  [[ ! -e "$path" ]] || cp -a --parents "$path" "$backup/"
done
timer_enabled=0
timer_active=0
systemctl is-enabled --quiet asusbatt-guard.timer && timer_enabled=1
systemctl is-active --quiet asusbatt-guard.timer && timer_active=1
printf 'Original timer enabled=%s active=%s\n' "$timer_enabled" "$timer_active" > "$backup/install-state"
systemctl stop asusbatt-guard.timer asusbatt-apply.service
rollback() {
  local code=$?
  trap - ERR
  printf 'Installation failed; restoring previous files from %s\n' "$backup" >&2
  for path in /usr/local/bin/asusbatt /etc/systemd/system/asusbatt-apply.service \
      /etc/systemd/system/asusbatt-guard.timer /usr/lib/systemd/system-sleep/asusbatt-resume; do
    if [[ -e "$backup$path" ]]; then cp -a "$backup$path" "$path"; fi
  done
  systemctl daemon-reload || true
  if (( timer_active )); then systemctl start asusbatt-guard.timer || true; fi
  exit "$code"
}
trap rollback ERR
install -m 755 -o root -g root "$SOURCE_DIR/asusbatt" /usr/local/bin/.asusbatt-new
mv -f /usr/local/bin/.asusbatt-new /usr/local/bin/asusbatt
install -m 644 -o root -g root "$SOURCE_DIR/asusbatt-apply.service" /etc/systemd/system/asusbatt-apply.service
install -m 644 -o root -g root "$SOURCE_DIR/asusbatt-guard.timer" /etc/systemd/system/asusbatt-guard.timer
install -m 755 -o root -g root "$SOURCE_DIR/asusbatt-resume" /usr/lib/systemd/system-sleep/asusbatt-resume
if [[ ! -f /etc/asusbatt.conf ]]; then printf 'DEFAULT_LIMIT=80\n' > /etc/asusbatt.conf; chmod 644 /etc/asusbatt.conf; fi
systemctl daemon-reload
/usr/local/bin/asusbatt reapply
if (( timer_enabled )); then systemctl enable asusbatt-guard.timer; fi
if (( timer_active )); then systemctl start asusbatt-guard.timer; fi
trap - ERR
printf 'Installed asusbatt %s. Backup: %s\n' "$(/usr/local/bin/asusbatt --version)" "$backup"
/usr/local/bin/asusbatt status
