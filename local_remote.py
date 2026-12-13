#!/usr/bin/env python3
"""
local-remote: forward key presses from a USB / 2.4 GHz remote to Home Assistant.

Every key press on the remote is posted to Home Assistant's REST API as an
event (default event type ``bt_remote``) with this data:

    cmd       key name,           e.g. "KEY_HOMEPAGE"
    cmd_type  "down" | "up" | "hold"
    cmd_num   key code as string, e.g. "172"
    device    name of the input device the key came from
    ts        time of the key press on the receiver (unix seconds, float)

``cmd``/``cmd_type``/``cmd_num`` are identical to the original
bt_remote_event.py, so existing automations keep working.

Unlike the original (one process per input device, devices given by path),
this runs as a single process that finds every matching input device by
name, grabs it so the host never sees its keys, and picks devices up again
when the receiver dongle is unplugged and plugged back in.

Based on bt_remote_event.py by Tomas Jansson (https://github.com/tjntomas),
GPL-3.0.
"""

from __future__ import annotations

import argparse
import asyncio
import fnmatch
import json
import logging
import os
import signal
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field

try:
    import evdev
    from evdev import ecodes
except ImportError:  # pragma: no cover - reported at runtime
    evdev = None
    ecodes = None

log = logging.getLogger("local-remote")

KEY_STATES = {0: "up", 1: "down", 2: "hold"}

# Some key codes have several names in the kernel headers. Never report these
# aliases; prefer the real key name (e.g. KEY_MUTE over KEY_MIN_INTERESTING).
_IGNORED_ALIASES = {"KEY_MIN_INTERESTING"}

DEFAULT_MATCH = "2.4G Composite Devic*"
DEFAULT_EXCLUDE = "*Mouse"


# --------------------------------------------------------------------------
# Configuration
# --------------------------------------------------------------------------

def _split_list(value: str) -> list[str]:
    """Split a comma separated config value, ignoring blanks."""
    return [part.strip() for part in value.split(",") if part.strip()]


def _bool(value: str) -> bool:
    return value.strip().lower() in ("1", "true", "yes", "on")


@dataclass
class Config:
    ha_url: str = ""
    ha_token: str = ""
    ha_event: str = "bt_remote"
    match: list[str] = field(default_factory=lambda: [DEFAULT_MATCH])
    exclude: list[str] = field(default_factory=lambda: [DEFAULT_EXCLUDE])
    grab: bool = True
    send_hold: bool = True
    legacy_cmd_type: bool = False
    rescan_seconds: float = 5.0
    http_timeout: float = 3.0
    max_event_age: float = 5.0
    verify_tls: bool = True

    @classmethod
    def from_env(cls, env: dict[str, str]) -> "Config":
        c = cls()
        c.ha_url = env.get("HA_URL", c.ha_url).rstrip("/")
        c.ha_token = env.get("HA_TOKEN", c.ha_token)
        c.ha_event = env.get("HA_EVENT", c.ha_event)
        if "REMOTE_MATCH" in env:
            c.match = _split_list(env["REMOTE_MATCH"])
        if "REMOTE_EXCLUDE" in env:
            c.exclude = _split_list(env["REMOTE_EXCLUDE"])
        if "GRAB_DEVICE" in env:
            c.grab = _bool(env["GRAB_DEVICE"])
        if "SEND_HOLD" in env:
            c.send_hold = _bool(env["SEND_HOLD"])
        if "LEGACY_CMD_TYPE" in env:
            c.legacy_cmd_type = _bool(env["LEGACY_CMD_TYPE"])
        if "RESCAN_SECONDS" in env:
            c.rescan_seconds = float(env["RESCAN_SECONDS"])
        if "HTTP_TIMEOUT" in env:
            c.http_timeout = float(env["HTTP_TIMEOUT"])
        if "MAX_EVENT_AGE" in env:
            c.max_event_age = float(env["MAX_EVENT_AGE"])
        if "VERIFY_TLS" in env:
            c.verify_tls = _bool(env["VERIFY_TLS"])
        return c

    @property
    def event_url(self) -> str:
        return f"{self.ha_url}/api/events/{self.ha_event}"


def load_env_file(path: str) -> dict[str, str]:
    """Read a systemd-style KEY=VALUE file (comments, blank lines, quotes)."""
    values: dict[str, str] = {}
    with open(path, encoding="utf-8") as fh:
        for raw in fh:
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            key = key.strip()
            if key.startswith("export "):
                key = key[len("export "):].strip()
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                value = value[1:-1]
            values[key] = value
    return values


# --------------------------------------------------------------------------
# Key events
# --------------------------------------------------------------------------

def key_name(code: int) -> str:
    """Return the kernel name for a key code, e.g. 113 -> KEY_MUTE."""
    name = ecodes.KEY.get(code) or ecodes.BTN.get(code)
    if isinstance(name, (list, tuple)):
        preferred = [n for n in name if n not in _IGNORED_ALIASES]
        name = (preferred or list(name))[0]
    return name or f"KEY_{code}"


def build_payload(code: int, value: int, timestamp: float, device_name: str,
                  legacy_cmd_type: bool = False) -> dict | None:
    """Turn a raw EV_KEY event into the event data sent to Home Assistant.

    legacy_cmd_type reproduces the old script's cmd_type, which had a leading
    space (" down", " up", " hold").
    """
    cmd_type = KEY_STATES.get(value)
    if cmd_type is None:
        return None
    if legacy_cmd_type:
        cmd_type = " " + cmd_type
    return {
        "cmd": key_name(code),
        "cmd_type": cmd_type,
        "cmd_num": str(code),
        "device": device_name,
        "ts": round(timestamp, 6),
    }


def name_matches(name: str, match: list[str], exclude: list[str]) -> bool:
    if not any(fnmatch.fnmatchcase(name, pattern) for pattern in match):
        return False
    return not any(fnmatch.fnmatchcase(name, pattern) for pattern in exclude)


# --------------------------------------------------------------------------
# Home Assistant
# --------------------------------------------------------------------------

def _request(cfg: Config, method: str, url: str, body: dict | None = None) -> tuple[int, str]:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Authorization", f"Bearer {cfg.ha_token}")
    req.add_header("Content-Type", "application/json")
    ctx = None
    if url.startswith("https") and not cfg.verify_tls:
        import ssl
        ctx = ssl._create_unverified_context()  # noqa: S323 - opt-in only
    with urllib.request.urlopen(req, timeout=cfg.http_timeout, context=ctx) as resp:
        return resp.status, resp.read().decode(errors="replace")


def check_home_assistant(cfg: Config) -> bool:
    """Log whether HA is reachable and the token works. Never fatal."""
    try:
        status, body = _request(cfg, "GET", f"{cfg.ha_url}/api/")
        log.info("Home Assistant reachable at %s (%s %s)", cfg.ha_url, status, body.strip())
        return True
    except urllib.error.HTTPError as err:
        if err.code == 401:
            log.error("Home Assistant rejected the token (401). Check HA_TOKEN.")
        else:
            log.error("Home Assistant returned HTTP %s for %s/api/", err.code, cfg.ha_url)
    except (urllib.error.URLError, OSError) as err:
        log.warning("Home Assistant not reachable at %s yet: %s", cfg.ha_url, err)
    return False


async def sender(cfg: Config, queue: asyncio.Queue, dry_run: bool) -> None:
    """Send events to HA one at a time, in order. Never raises on HTTP errors."""
    while True:
        payload = await queue.get()
        try:
            age = time.time() - payload["ts"]
            if cfg.max_event_age > 0 and age > cfg.max_event_age:
                # Don't replay a backlog of stale presses (e.g. after HA was down).
                log.warning("Dropping %s %s: %.1fs old", payload["cmd"], payload["cmd_type"], age)
                continue
            if dry_run:
                log.info("[dry-run] %s %s", cfg.ha_event, payload)
                continue
            try:
                await asyncio.to_thread(_request, cfg, "POST", cfg.event_url, payload)
                log.info("Fired %s %s", cfg.ha_event, payload)
            except urllib.error.HTTPError as err:
                log.error("HA rejected %s: HTTP %s", payload["cmd"], err.code)
            except (urllib.error.URLError, OSError) as err:
                log.error("Could not send %s to HA: %s", payload["cmd"], err)
        finally:
            queue.task_done()


# --------------------------------------------------------------------------
# Input devices
# --------------------------------------------------------------------------

def find_devices(cfg: Config, skip_paths: set[str] = frozenset()) -> list:
    """Open every input device whose name matches the config."""
    found = []
    for path in evdev.list_devices():
        if path in skip_paths:
            continue
        try:
            dev = evdev.InputDevice(path)
        except OSError:
            continue
        if name_matches(dev.name, cfg.match, cfg.exclude) and ecodes.EV_KEY in dev.capabilities():
            found.append(dev)
        else:
            dev.close()
    return found


async def read_device(dev, cfg: Config, queue: asyncio.Queue) -> None:
    """Read key events from one device until it disappears."""
    desc = f"{dev.path} ({dev.name})"
    try:
        if cfg.grab:
            dev.grab()
        log.info("Listening on %s%s", desc, " [grabbed]" if cfg.grab else "")
        async for event in dev.async_read_loop():
            if event.type != ecodes.EV_KEY:
                continue
            if event.value == 2 and not cfg.send_hold:
                continue
            payload = build_payload(event.code, event.value, event.timestamp(), dev.name,
                                    cfg.legacy_cmd_type)
            if payload:
                log.debug("Key %s", payload)
                queue.put_nowait(payload)
    except OSError as err:
        log.warning("Lost %s: %s", desc, err)
    finally:
        try:
            dev.close()
        except OSError:
            pass


async def run(cfg: Config, dry_run: bool) -> None:
    queue: asyncio.Queue = asyncio.Queue()
    tasks: dict[str, asyncio.Task] = {}
    sender_task = asyncio.create_task(sender(cfg, queue, dry_run))

    if not dry_run:
        await asyncio.to_thread(check_home_assistant, cfg)

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:  # pragma: no cover
            pass

    warned = False
    while not stop.is_set():
        # Forget readers whose device went away.
        for path in [p for p, t in tasks.items() if t.done()]:
            del tasks[path]

        for dev in find_devices(cfg, set(tasks)):
            tasks[dev.path] = asyncio.create_task(read_device(dev, cfg, queue))

        if not tasks and not warned:
            log.warning(
                "No input device matches %s (excluding %s). Waiting for the receiver; "
                "run with --list to see device names.", cfg.match, cfg.exclude)
            warned = True
        elif tasks:
            warned = False

        try:
            await asyncio.wait_for(stop.wait(), timeout=cfg.rescan_seconds)
        except asyncio.TimeoutError:
            pass

    log.info("Shutting down")
    for task in tasks.values():
        task.cancel()
    sender_task.cancel()
    await asyncio.gather(*tasks.values(), sender_task, return_exceptions=True)


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

def list_devices(cfg: Config) -> None:
    print(f"{'PATH':<20} {'MATCH':<6} {'KEYS':<5} NAME / PHYS")
    for path in sorted(evdev.list_devices(), key=lambda p: int(p.rsplit("event", 1)[-1])):
        try:
            dev = evdev.InputDevice(path)
        except OSError as err:
            print(f"{path:<20} {'?':<6} {'?':<5} (cannot open: {err})")
            continue
        has_keys = ecodes.EV_KEY in dev.capabilities()
        matched = name_matches(dev.name, cfg.match, cfg.exclude) and has_keys
        print(f"{path:<20} {'yes' if matched else '-':<6} {'yes' if has_keys else '-':<5} "
              f"{dev.name!r}  {dev.phys}")
        dev.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0].strip())
    parser.add_argument("--env-file", help="read settings from a KEY=VALUE file "
                        "(e.g. /etc/local-remote/local-remote.env)")
    parser.add_argument("--list", action="store_true",
                        help="list input devices and whether they match, then exit")
    parser.add_argument("--dry-run", action="store_true",
                        help="log key presses instead of sending them to Home Assistant")
    parser.add_argument("-v", "--verbose", action="store_true", help="debug logging")
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else os.environ.get("LOGLEVEL", "INFO").upper(),
        format="%(levelname)s %(message)s" if os.environ.get("INVOCATION_ID")  # under systemd
        else "%(asctime)s %(levelname)s %(message)s",
    )

    if evdev is None:
        log.error("The python evdev module is missing: apt install python3-evdev "
                  "(or pip install evdev)")
        return 2

    env = dict(os.environ)
    if args.env_file:
        env.update(load_env_file(args.env_file))
    cfg = Config.from_env(env)

    if args.list:
        list_devices(cfg)
        return 0

    if not args.dry_run and (not cfg.ha_url or not cfg.ha_token):
        log.error("HA_URL and HA_TOKEN must be set (or use --dry-run)")
        return 2

    asyncio.run(run(cfg, args.dry_run))
    return 0


if __name__ == "__main__":
    sys.exit(main())
