#!/usr/bin/env bash
# Install (or remove) local-remote on the machine the receiver dongle is
# plugged into. Debian, Ubuntu, Raspberry Pi OS, Proxmox and similar.
#
#   sudo ./install.sh                     install / upgrade
#   sudo ./install.sh --ignore-power-key  also make logind ignore power keys
#   sudo ./install.sh --uninstall         remove everything except the config
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_DIR=/opt/local-remote
CONF_DIR=/etc/local-remote
CONF_FILE=$CONF_DIR/local-remote.env
UDEV_RULE=/etc/udev/rules.d/99-local-remote.rules
UNIT=/etc/systemd/system/local-remote.service
LOGIND_DROPIN=/etc/systemd/logind.conf.d/local-remote.conf

IGNORE_POWER_KEY=0
UNINSTALL=0
for arg in "$@"; do
  case "$arg" in
    --ignore-power-key) IGNORE_POWER_KEY=1 ;;
    --uninstall) UNINSTALL=1 ;;
    -h|--help) sed -n '2,9p' "$0"; exit 0 ;;
    *) echo "Unknown option: $arg" >&2; exit 1 ;;
  esac
done

if [[ $EUID -ne 0 ]]; then
  echo "Run as root (sudo $0 $*)" >&2
  exit 1
fi

reload_udev() {
  udevadm control --reload-rules
  udevadm trigger --subsystem-match=input --action=change
}

if [[ $UNINSTALL -eq 1 ]]; then
  systemctl disable --now local-remote.service 2>/dev/null || true
  rm -f "$UNIT" "$UDEV_RULE" "$LOGIND_DROPIN"
  rm -rf "$APP_DIR"
  systemctl daemon-reload
  reload_udev
  echo "Removed. Your settings are still in $CONF_DIR (delete them by hand if you want)."
  exit 0
fi

echo "==> Installing dependencies"
if command -v apt-get >/dev/null; then
  apt-get update -qq
  apt-get install -y -qq python3 python3-evdev evtest
elif ! python3 -c 'import evdev' 2>/dev/null; then
  echo "Install python3 and the python evdev module with your package manager, then rerun." >&2
  exit 1
fi

echo "==> Installing $APP_DIR/local_remote.py"
install -d -m 755 "$APP_DIR"
install -m 755 "$REPO_DIR/local_remote.py" "$APP_DIR/local_remote.py"

echo "==> Config"
install -d -m 755 "$CONF_DIR"
if [[ -f $CONF_FILE ]]; then
  echo "    keeping existing $CONF_FILE"
else
  install -m 600 "$REPO_DIR/config/local-remote.env.example" "$CONF_FILE"
  echo "    created $CONF_FILE: set HA_URL and HA_TOKEN in it"
fi

echo "==> udev rule $UDEV_RULE"
install -m 644 "$REPO_DIR/udev/99-local-remote.rules" "$UDEV_RULE"
reload_udev

if [[ $IGNORE_POWER_KEY -eq 1 ]]; then
  echo "==> logind: ignoring power/suspend keys from all devices"
  install -d -m 755 "$(dirname "$LOGIND_DROPIN")"
  install -m 644 "$REPO_DIR/systemd/logind-ignore-power-key.conf" "$LOGIND_DROPIN"
  # Reloading logind is safe; it does not end sessions.
  systemctl kill -s HUP systemd-logind 2>/dev/null || true
fi

echo "==> systemd unit $UNIT"
install -m 644 "$REPO_DIR/systemd/local-remote.service" "$UNIT"
systemctl daemon-reload
systemctl enable local-remote.service >/dev/null

if grep -qE '^HA_TOKEN=.+' "$CONF_FILE"; then
  systemctl restart local-remote.service
  echo
  echo "Started. Follow it with:  journalctl -fu local-remote"
else
  echo
  echo "Next steps:"
  echo "  1. Edit $CONF_FILE and set HA_URL and HA_TOKEN"
  echo "  2. Check the remote is detected:  python3 $APP_DIR/local_remote.py --list"
  echo "  3. sudo systemctl restart local-remote && journalctl -fu local-remote"
fi
echo
echo "Unplug and replug the receiver (or reboot) once, so the udev rule"
echo "fully applies (logind only drops a device it already watches on removal)."
