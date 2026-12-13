# Archive: the working setup on the Proxmox host

This is an exact copy of the remote receiver that runs on the Proxmox host
`adguard-pve-1`, captured in December 2026 with
`tools/find-legacy-setup.sh`. The only change: the Home Assistant token is
replaced with `YOUR_HA_LONG_LIVED_TOKEN`.

The folders mirror where each file lives on the host:

| File in this folder | Goes to |
|---|---|
| `root/MI-Bluetooth-Remote-for-Home-Assistant/bt_remote_event.py` | `/root/MI-Bluetooth-Remote-for-Home-Assistant/` |
| `root/MI-Bluetooth-Remote-for-Home-Assistant/bt_remote_mouse_event.py` | same |
| `etc/systemd/system/btmon@.service` | `/etc/systemd/system/` |
| `etc/systemd/system/btmon-mouse.service` | `/etc/systemd/system/` |
| `etc/udev/rules.d/99-ignore-my-device-*.rules` (4 files) | `/etc/udev/rules.d/` |
| `etc/systemd/logind.conf.d/ignore-power-key.conf` | `/etc/systemd/logind.conf.d/` (originally a line in `/etc/systemd/logind.conf`) |

## How it works

```
remote ))) USB dongle 4037:2804 ── Proxmox host ──────────────── HTTP ──> HA at 10.0.0.74:8123
                                    udev: /dev/microusb_{keyboard,consumer,system,mouse}
                                    btmon@keyboard / @consumer / @system  -> event rii_bt_remote
                                    btmon-mouse                           -> event rii_bt_mouse
```

- The dongle shows up as four input devices:

  | Name | Symlink | Service | Keys |
  |---|---|---|---|
  | `2.4G Composite Devic` | `/dev/microusb_keyboard` | `btmon@keyboard` | arrows, OK, letters |
  | `2.4G Composite Devic Consumer Control` | `/dev/microusb_consumer` | `btmon@consumer` | media, volume, home |
  | `2.4G Composite Devic System Control` | `/dev/microusb_system` | `btmon@system` | power |
  | `2.4G Composite Devic Mouse` | `/dev/microusb_mouse` | `btmon-mouse` | mouse buttons |

- The udev rules create those symlinks, so the services don't depend on
  `/dev/input/eventN` numbering. They also set `LIBINPUT_IGNORE_DEVICE`,
  which only matters on a machine with a desktop.
- Each service grabs its device (`GRAB_DEVICE = True`), so the host's console
  never sees the keys. It posts every key event to HA.
- `HandlePowerKey=ignore` stops logind from shutting the host down when the
  remote's power key is pressed while a script isn't running, for example
  during a restart. Side effect: the host's own power button does nothing.

## Events sent to Home Assistant

`rii_bt_remote` (keyboard, consumer, system):

```json
{"cmd": "KEY_RIGHT", "cmd_type": " down", "cmd_num": "106"}
```

Note the **leading space** in `cmd_type` (`" down"`, `" up"`, `" hold"`).
The HA automations depend on exactly this format.

`rii_bt_mouse` (mouse buttons): `{"cmd": "BTN_LEFT", "cmd_type": "down", "cmd_num": "272"}`
(no leading space).

## Known quirks (left as-is)

- Keys with two kernel names, such as Mute, arrive garbled. Mute arrives as
  `{"cmd": "", "cmd_type": " 'KEY_MUTE'))"}`. Any automation that uses
  Mute matches that string.
- Fixed Dec 2026: if HA was unreachable, `bt_remote_event.py` crashed, and
  systemd restarted it 3 seconds later. The press was lost, and the keys went
  to the host console until the restart. Both scripts now log the error and
  keep running.
- Removed Dec 2026: commented-out `ExecStartPost`/`ExecStop` lines in
  `btmon@.service` that held the HA token in a world-readable file.
- `btmon-mouse.service` kept failing. Fixed in this archive (Dec 2026);
  apply the same fixes to the host:
  - The udev rules didn't say `KERNEL=="event*"`. The mouse interface has two
    device nodes, `/dev/input/event2` and the legacy `/dev/input/mouse0`, and
    both matched, so `/dev/microusb_mouse` sometimes pointed to `mouse0`. The
    script can't open that one, so it crashed on every start. Whether it
    worked depended on which node udev handled last at boot. All four rules
    now include `KERNEL=="event*"`.
  - Newer evdev (1.9) gives button names as a tuple, so `cmd` arrived as
    `["BTN_LEFT", "BTN_MOUSE"]`. Now it sends `"BTN_LEFT"` again.
  - A failed POST to HA no longer crashes the mouse script.
- `bt_remote_event_no_block.py` was also in the folder but unused; deleted
  from the host Dec 2026.

## Rebuilding it on a fresh Debian / Proxmox host

Tested only as far as "these are the files that were running". Run as root.

1. **Packages**

   ```bash
   apt update && apt install -y git python3 python3-evdev python3-aiohttp evtest
   ```

2. **Get this repo**

   ```bash
   cd /root && git clone https://github.com/jon6fingrs/local-remote.git
   ```

   ```bash
   cd /root/local-remote/archive/proxmox-host
   ```

3. **Copy the files into place**

   ```bash
   mkdir -p /root/MI-Bluetooth-Remote-for-Home-Assistant /etc/systemd/logind.conf.d
   ```

   ```bash
   cp root/MI-Bluetooth-Remote-for-Home-Assistant/*.py /root/MI-Bluetooth-Remote-for-Home-Assistant/
   ```

   ```bash
   cp etc/systemd/system/btmon@.service etc/systemd/system/btmon-mouse.service /etc/systemd/system/
   ```

   ```bash
   cp etc/udev/rules.d/99-ignore-my-device-*.rules /etc/udev/rules.d/
   ```

   ```bash
   cp etc/systemd/logind.conf.d/ignore-power-key.conf /etc/systemd/logind.conf.d/
   ```

4. **Set the token and HA address.** Create a long-lived token in HA
   (Profile > Security > Long-lived access tokens). Then fill it into both
   scripts, replacing `PASTE_TOKEN_HERE`:

   ```bash
   sed -i 's/YOUR_HA_LONG_LIVED_TOKEN/PASTE_TOKEN_HERE/' /root/MI-Bluetooth-Remote-for-Home-Assistant/*.py
   ```

   If HA is no longer at `10.0.0.74`, also change `BASE_API` in both scripts.

5. **Apply udev and logind**, then plug in the dongle (or replug it):

   ```bash
   udevadm control --reload-rules && udevadm trigger
   ```

   ```bash
   systemctl kill -s HUP systemd-logind
   ```

   Check that the symlinks exist:

   ```bash
   ls -l /dev/microusb_*
   ```

   If they don't appear, the remote may name its devices differently. Find
   the real names with `evtest` (pick each device, read its name, Ctrl-C),
   then fix `ATTRS{name}` in the rules.

6. **Start the services**

   ```bash
   systemctl daemon-reload && systemctl enable --now btmon@keyboard btmon@consumer btmon@system
   ```

   Optional: `systemctl enable --now btmon-mouse` (see Known quirks).

7. **Check it.** Watch the log, then press buttons:

   ```bash
   journalctl -fu 'btmon@*'
   ```

   In HA: Developer tools > Events > listen to `rii_bt_remote`.

## The Home Assistant side

The automations that react to these events live in HA, not here. Put copies
in `homeassistant/automations/` in this repo, so the blueprint covers both
ends. See the README there for how to export them.
