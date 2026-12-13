# Moving the receiver off the Proxmox host

> Not planned: the receiver stays on the Proxmox host. Kept for reference.

The old setup runs directly on the Proxmox host. That works, but it puts
custom udev rules, Python packages and power-button changes on the
hypervisor, and ties the remote to wherever that box sits. Steps:

1. Record what the old setup changed.
2. Pick a new receiver.
3. Install there and test.
4. Remove the old setup from the host.

## 1. Record what is on the host now

On the Proxmox host (read-only, tokens masked):

```bash
sudo ./tools/find-legacy-setup.sh | tee legacy-setup.txt
```

It lists the `btmon@` services and the script they run, udev rules,
`logind.conf` / power-button changes, masked sleep targets, the remote's
input devices and USB IDs, and who has them grabbed. Keep the output (it is
git-ignored); step 4 removes exactly what it found.

Note the dongle's USB ID from the `lsusb` section (`ID xxxx:yyyy`). You need
it for passthrough.

## 2. Pick a new receiver

The dongle must stay in radio range of the couch, so the receiver has to be
near the TV or reached by a USB extension cable.

| Option | Notes |
|---|---|
| **VM on the same Proxmox host** with the dongle passed through | No new hardware. Most reliable passthrough: the guest sees a normal USB device, hotplug works, and the host no longer receives the keys at all. A tiny Debian VM (512 MB) is plenty. |
| **Raspberry Pi** (any model with USB) near the TV | Independent of the server. Move the setup by moving the Pi. |
| **The Kodi / media box** | What the blog post did. On a desktop, also set the DE power button to "Nothing". |
| LXC container on Proxmox | Possible, but `/dev/input/eventN` numbers change on replug and need cgroup device rules plus bind mounts. The udev rule and logind still live on the host, so it doesn't really get things off the host. Not recommended. |

### VM passthrough on Proxmox

Using the USB ID from step 1 (`xxxx:yyyy`) and your VM's ID:

```bash
qm set <vmid> -usb0 host=xxxx:yyyy
```

Or use the web UI: VM > Hardware > Add > USB Device > "Use USB Vendor/Device ID".
Start (or restart) the VM. Inside it, `lsusb` should show the dongle.

## 3. Install on the new receiver

Follow "Install on the receiver" in the README. Before removing anything
from the host, check in HA's Developer tools > Events that presses arrive
from the new receiver.

If the dongle is still on the Proxmox host while you test (no passthrough
yet), stop the old services first so the two don't fight over the grab:

```bash
sudo systemctl stop 'btmon@*'
```

## 4. Clean up the Proxmox host

Remove exactly what step 1 found. Typically:

```bash
sudo systemctl disable --now btmon@keyboard btmon@consumer btmon@system
```

```bash
sudo rm /etc/systemd/system/btmon@.service && sudo systemctl daemon-reload
```

```bash
sudo rm /etc/udev/rules.d/99-ignore-*.rules && sudo udevadm control --reload-rules
```

Then:

- Delete the `bt_remote_event.py` script found in step 1. It holds your old
  HA token. Revoke that token in HA (Profile > Security), since the new
  receiver uses its own.
- If step 1 showed `HandlePowerKey=ignore` (in `/etc/systemd/logind.conf` or a
  drop-in) or masked sleep/poweroff targets, decide whether to undo them.
  With the dongle gone from the host, the host's own power button can go back
  to doing a clean shutdown. That is usually what you want on a hypervisor.
  Set it back and apply with `sudo systemctl kill -s HUP systemd-logind`.
- `python3-evdev` / `aiohttp` and `evtest` can be removed if nothing else
  uses them.

## What the scan found on adguard-pve-1 (Dec 2026)

- Services: `btmon@keyboard`, `btmon@consumer`, `btmon@system` (running), and
  `btmon-mouse.service`, which was stuck in a restart loop. Units:
  `/etc/systemd/system/btmon@.service` and `/etc/systemd/system/btmon-mouse.service`.
  The `btmon@` unit has the old HA token in commented-out `curl` lines.
- Scripts: `/root/MI-Bluetooth-Remote-for-Home-Assistant/`
  (`bt_remote_event.py`, `bt_remote_mouse_event.py`, `bt_remote_event_no_block.py`),
  each with the HA token in plain text. Events: `rii_bt_remote` and
  `rii_bt_mouse`, with `cmd_type` sent as `" down"` / `" up"` (leading space).
- udev: `/etc/udev/rules.d/99-ignore-my-device-{keyboard,consumer,system,mouse}.rules`,
  which create `/dev/microusb_*`.
- Power: `HandlePowerKey=ignore` on line 22 of `/etc/systemd/logind.conf`.
  This disables the host's own power button too. logind was still watching
  the remote's devices; only the grab stopped it from acting on them.
- Dongle: USB ID `4037:2804`, on port 1-3.2 (behind a hub).
- Packages: `python3-evdev`, `python3-aiohttp` (apt).
