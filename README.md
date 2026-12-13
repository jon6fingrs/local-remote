# local-remote

A fully local universal remote: a cheap 2.4 GHz "air mouse" remote plugged
into any Linux box, with every button press sent to Home Assistant as an
event (`rii_bt_remote`). HA then does the real work (IR via Broadlink, Kodi, Roku, Apple TV,
and so on).

Background and the original build:
[Fully local universal remote control with Home Assistant](https://thehelpfulidiot.com/fully-local-universal-remote-control-with-home-assistant/).

## Two things in this repo

1. **`archive/proxmox-host/`: the setup that actually runs today.** These are
   exact copies of the scripts, systemd units, udev rules and power-button
   setting from the Proxmox host, with step-by-step rebuild instructions. To
   bring the remote back exactly as it was, **start here**:
   [archive/proxmox-host/README.md](archive/proxmox-host/README.md).
2. **Everything else: an optional, untested rewrite** of the same thing. It
   is one service instead of four, runs without root, doesn't crash when HA is
   down, fixes the garbled Mute key, and only ignores the *remote's* power
   key. It sends the same `rii_bt_remote` events (including the leading space
   in `cmd_type`), so the HA automations should work unchanged. It has unit
   tests but has never run against the real remote. Use it only if you want
   to, and expect some debugging.

```
 remote ))) 2.4 GHz USB dongle ── receiver (any Linux box) ── HTTP ──> Home Assistant
                                  local_remote.py                      event "rii_bt_remote"
                                  udev rule (keys never hit the host)  template sensor + automations
```

## What's here

| Path | What it is |
|---|---|
| `archive/proxmox-host/` | **The working setup, archived as-is, with rebuild steps.** |
| `homeassistant/automations/` | Put your real remote automations here so the HA side is archived too. |
| `tools/find-legacy-setup.sh` | Read-only scan of a machine for the setup's pieces. Rerun it after changing the host, to refresh the archive. |
| `local_remote.py` | Rewrite: the bridge. Finds the remote's input devices, grabs them, and posts each key press to HA. |
| `config/local-remote.env.example` | Rewrite: settings (HA URL, token, device names). Installed to `/etc/local-remote/local-remote.env`. |
| `udev/99-local-remote.rules` | Rewrite: libinput ignores the remote, logind ignores its power key, and `/dev/remote_*` symlinks are created. |
| `systemd/local-remote.service` | Rewrite: runs the bridge at boot, unprivileged (`input` group). |
| `systemd/logind-ignore-power-key.conf` | Rewrite: optional fallback that turns off power-key handling for every device. |
| `install.sh` | Rewrite: installs or uninstalls the above on Debian, Ubuntu, Raspberry Pi OS or Proxmox. |
| `homeassistant/packages/local_remote.yaml` | Rewrite: a `remote_button_press` template sensor (short vs long press) plus example automations. |
| `docs/migrating.md` | Notes if you ever want to move the receiver off the Proxmox host (not planned). |

## Hardware

- **Remote:** "Air Mouse Remote MX3 Pro" (backlit), one of the many white-label
  2.4 GHz air mouse remotes. It is not Bluetooth: it ships with a paired USB
  dongle. The dongle shows up as four input devices:

  | Device name | Kind | Used for |
  |---|---|---|
  | `2.4G Composite Devic` | keyboard | arrows, OK, letters, etc. |
  | `2.4G Composite Devic Mouse` | mouse | gyro pointer (left alone) |
  | `2.4G Composite Devic Consumer Control` | keyboard | media keys, volume, home |
  | `2.4G Composite Devic System Control` | keyboard | power |

  Other remotes work too: change `REMOTE_MATCH`/`REMOTE_EXCLUDE` in the config
  and the names in the udev rule.
- **Receiver:** anything running Linux with systemd that is in radio range
  of the couch: a Raspberry Pi, a VM or LXC with the dongle passed through,
  the Kodi box, and so on.
- **Home Assistant:** anywhere on the network.

## Install the rewrite (optional, untested)

```bash
git clone https://github.com/jon6fingrs/local-remote.git
```

```bash
cd local-remote && sudo ./install.sh
```

Then:

1. Create a long-lived token in HA (Profile > Security > Long-lived access
   tokens), and put it with your HA URL in `/etc/local-remote/local-remote.env`.
2. Plug in the dongle and check that the remote's devices show `MATCH yes`:

   ```bash
   sudo python3 /opt/local-remote/local_remote.py --list
   ```

   If the names differ, fix `REMOTE_MATCH` in the config and the names in
   `/etc/udev/rules.d/99-local-remote.rules`, then rerun `sudo ./install.sh`.
3. Start it and watch the presses arrive:

   ```bash
   sudo systemctl restart local-remote && journalctl -fu local-remote
   ```

4. Unplug and replug the dongle once (or reboot) so the udev rule fully
   applies. Then confirm logind no longer watches the remote. This command
   should list only the machine's real power button, not
   `2.4G Composite Devic System Control`:

   ```bash
   journalctl -b -u systemd-logind | grep "Watching system buttons"
   ```

To try it without HA, stop the service and run
`sudo python3 /opt/local-remote/local_remote.py --dry-run --env-file /etc/local-remote/local-remote.env`.

Upgrade: `git pull && sudo ./install.sh`. Your config is kept.
Remove: `sudo ./install.sh --uninstall`.

## Home Assistant side

1. Make sure `configuration.yaml` loads packages:

   ```yaml
   homeassistant:
     packages: !include_dir_named packages
   ```

2. Copy `homeassistant/packages/local_remote.yaml` to `<config>/packages/`
   and restart HA.
3. Developer tools > Events > listen to `rii_bt_remote`, then press a button.

Event data:

| Field | Example | Notes |
|---|---|---|
| `cmd` | `KEY_HOMEPAGE` | key name |
| `cmd_type` | `down` / `up` / `hold` (`" down"` etc. with `LEGACY_CMD_TYPE=true`) | `hold` repeats about 30 times a second while held (`SEND_HOLD=false` turns it off) |
| `cmd_num` | `"172"` | key code, as a string as before |
| `device` | `2.4G Composite Devic Consumer Control` | new |
| `ts` | `1765650000.123` | new: press time on the receiver, used for accurate press durations |

`cmd`, `cmd_type` and `cmd_num` match the original script, so existing
automations keep working, with one exception that is a fix: keys with two
kernel names (notably **Mute**) used to arrive garbled (`cmd: ""`,
`cmd_type: "'KEY_MUTE'))"`). They now arrive as `cmd: KEY_MUTE`,
`cmd_type: down`. If an automation matched the garbled value, update it.

`binary_sensor.remote_button_press` is `on` while a button is down. When it
turns `off`, its `pressed_duration` attribute gives the press length; the
example automation treats under 0.5 s as a short press. For "repeat while
held" (volume), trigger directly on `hold` events, as in the second
example, instead of looping with delays.

## How the keys are kept away from the receiver

Three layers, from most to least specific:

1. **Grab** (`GRAB_DEVICE=true`): the bridge opens each remote device
   exclusively, so the console, X/Wayland and Kodi never see its keys. Unlike
   the old script, the bridge does not crash when HA is unreachable or when a
   key like Mute is pressed. With the old script, every crash left a few
   seconds with no grab, and a power press in that gap went to the host.
2. **udev rule:** `LIBINPUT_IGNORE_DEVICE=1` hides the devices from desktops,
   and removing the `power-switch` tag stops systemd-logind from watching the
   remote for power/suspend keys at all. Only the remote is affected; the
   machine's own power button still works.
3. **Optional:** `sudo ./install.sh --ignore-power-key` makes logind ignore
   power/suspend keys from every device. Use it only if the remote can still
   power off the receiver after steps 1 and 2. On a desktop (GNOME, KDE), also
   set the power button action to "Nothing" in its settings, because those
   handle the key themselves.

## Credits

Based on [MI-Bluetooth-Remote-for-Home-Assistant](https://github.com/tjntomas/MI-Bluetooth-Remote-for-Home-Assistant)
by Tomas Jansson, via the [jon6fingrs fork](https://github.com/jon6fingrs/Bluetooth-Remote-for-Home-Assistant). GPL-3.0.
