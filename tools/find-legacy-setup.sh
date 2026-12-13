#!/usr/bin/env bash
# Read-only: find the pieces of the old remote setup on this machine (the
# btmon@ services, the bt_remote_event.py script, udev rules, power button
# changes) so they can be moved or removed. Changes nothing. Tokens are
# masked in the output.
#
#   sudo ./tools/find-legacy-setup.sh | tee legacy-setup.txt

mask() {
  # Hide anything that looks like a token or API key.
  sed -E \
    -e 's/(API_KEY|HA_TOKEN|TOKEN|Bearer)([[:space:]]*[=:]?[[:space:]]*["'\'']?)[A-Za-z0-9._-]{12,}/\1\2<masked>/g' \
    -e 's/eyJ[A-Za-z0-9._-]{20,}/<masked-jwt>/g'
}

section() { printf '\n===== %s =====\n' "$1"; }

[[ $EUID -eq 0 ]] || echo "(not root: some things may be missing; rerun with sudo)"

section "Host"
uname -a
[[ -r /etc/os-release ]] && . /etc/os-release && echo "$PRETTY_NAME"
command -v pveversion >/dev/null && pveversion

section "systemd units mentioning remote / btmon / bt_remote"
for f in $(grep -rlsE 'btmon|bt_remote|remote_event|local_remote' \
             /etc/systemd/system /lib/systemd/system /usr/lib/systemd/system 2>/dev/null | sort -u); do
  echo "--- $f"; mask < "$f"
done
systemctl list-units --all --no-pager 'btmon*' 'local-remote*' 2>/dev/null
systemctl list-unit-files --no-pager 'btmon*' 'local-remote*' 2>/dev/null

section "Script(s) the services run"
scripts=$(grep -rhsoE '/[^ ]*\.py' /etc/systemd/system/btmon* /etc/systemd/system/*/btmon* 2>/dev/null | sort -u)
for s in $scripts; do
  echo "--- $s"; [[ -f $s ]] && mask < "$s" || echo "(missing)"
done

section "Other copies of the script"
find / -xdev \( -name 'bt_remote_event*.py' -o -name 'local_remote.py' \) \
  -not -path '*/proc/*' 2>/dev/null

section "Python modules"
python3 -c 'import evdev; print("evdev", evdev.__file__)' 2>&1
python3 -c 'import aiohttp; print("aiohttp", aiohttp.__version__)' 2>&1
dpkg -l 2>/dev/null | grep -E 'python3-(evdev|aiohttp)|evtest' || true

section "udev rules mentioning the remote"
for f in $(grep -rlsE 'LIBINPUT_IGNORE|remote_|2\.4G|power-switch' /etc/udev/rules.d 2>/dev/null); do
  echo "--- $f"; cat "$f"
done
ls -l /dev/remote_* 2>/dev/null

section "Power button / logind changes"
grep -nE '^[[:space:]]*Handle|^[[:space:]]*\[' /etc/systemd/logind.conf 2>/dev/null
for f in /etc/systemd/logind.conf.d/*.conf; do [[ -f $f ]] && { echo "--- $f"; cat "$f"; }; done
systemctl is-enabled acpid 2>/dev/null && ls -l /etc/acpi/events/ 2>/dev/null
grep -rlsE 'power' /etc/acpi/events 2>/dev/null | while read -r f; do echo "--- $f"; cat "$f"; done
journalctl -b -u systemd-logind --no-pager 2>/dev/null | grep -i 'watching system buttons' | tail -20

section "Masked or disabled targets that may have been used"
systemctl list-unit-files --no-pager --state=masked 2>/dev/null | grep -E 'sleep|suspend|hibernate|poweroff|ctrl-alt-del' || echo "(none)"

section "Input devices"
grep -E '^(N|P|H|S: Sysfs)' /proc/bus/input/devices 2>/dev/null
section "USB devices"
command -v lsusb >/dev/null && lsusb

section "Who has the input devices open (grabs)"
command -v fuser >/dev/null && fuser -v /dev/input/event* 2>&1 | grep -v '^$'

section "cron / rc.local mentions"
grep -rsE 'bt_remote|btmon|remote_event' /etc/cron* /var/spool/cron /etc/rc.local 2>/dev/null | mask || echo "(none)"

section "Recent log lines from the old services"
journalctl -u 'btmon@*' -n 20 --no-pager 2>/dev/null | mask
