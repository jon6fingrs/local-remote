import asyncio
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

import local_remote as lr


def test_key_names_match_old_script():
    assert lr.key_name(172) == "KEY_HOMEPAGE"
    assert lr.key_name(116) == "KEY_POWER"
    assert lr.key_name(28) == "KEY_ENTER"


def test_aliased_key_codes_get_a_real_name():
    # The old script sent cmd="" for mute because the kernel has two names for 113.
    assert lr.key_name(113) == "KEY_MUTE"
    assert lr.key_name(152) == "KEY_COFFEE"


def test_unknown_code():
    assert lr.key_name(266) == "KEY_266"


def test_payload_is_compatible():
    p = lr.build_payload(172, 1, 1700000000.5, "2.4G Composite Devic Consumer Control")
    assert p == {
        "cmd": "KEY_HOMEPAGE",
        "cmd_type": "down",
        "cmd_num": "172",
        "device": "2.4G Composite Devic Consumer Control",
        "ts": 1700000000.5,
    }
    assert lr.build_payload(172, 0, 0, "x")["cmd_type"] == "up"
    assert lr.build_payload(172, 2, 0, "x")["cmd_type"] == "hold"
    assert lr.build_payload(172, 7, 0, "x") is None


@pytest.mark.parametrize("name,expected", [
    ("2.4G Composite Devic", True),
    ("2.4G Composite Devic Consumer Control", True),
    ("2.4G Composite Devic System Control", True),
    ("2.4G Composite Devic Mouse", False),
    ("AT Translated Set 2 keyboard", False),
])
def test_default_matching(name, expected):
    assert lr.name_matches(name, [lr.DEFAULT_MATCH], [lr.DEFAULT_EXCLUDE]) is expected


def test_env_file(tmp_path):
    f = tmp_path / "x.env"
    f.write_text(
        "# comment\n\nHA_URL=http://ha:8123/\nHA_TOKEN='abc'\n"
        "export REMOTE_MATCH=A*, B* \nGRAB_DEVICE=no\nSEND_HOLD=0\n"
    )
    cfg = lr.Config.from_env(lr.load_env_file(str(f)))
    assert cfg.ha_url == "http://ha:8123"
    assert cfg.ha_token == "abc"
    assert cfg.match == ["A*", "B*"]
    assert cfg.grab is False and cfg.send_hold is False
    assert cfg.event_url == "http://ha:8123/api/events/bt_remote"


class _Handler(BaseHTTPRequestHandler):
    received: list = []

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        self.received.append((self.path, self.headers["Authorization"], json.loads(body)))
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'{"message": "Event bt_remote fired."}')

    def log_message(self, *a):
        pass


def test_sender_posts_in_order_and_drops_stale():
    server = HTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    cfg = lr.Config(ha_url=f"http://127.0.0.1:{server.server_port}", ha_token="tok")

    async def go():
        q = asyncio.Queue()
        task = asyncio.create_task(lr.sender(cfg, q, dry_run=False))
        now = time.time()
        q.put_nowait(lr.build_payload(172, 1, now, "d"))
        q.put_nowait(lr.build_payload(172, 1, now - 60, "d"))  # stale
        q.put_nowait(lr.build_payload(172, 0, now, "d"))
        await q.join()
        task.cancel()

    asyncio.run(go())
    server.shutdown()
    assert [(p, a, b["cmd_type"]) for p, a, b in _Handler.received] == [
        ("/api/events/bt_remote", "Bearer tok", "down"),
        ("/api/events/bt_remote", "Bearer tok", "up"),
    ]


def test_sender_survives_ha_being_down():
    cfg = lr.Config(ha_url="http://127.0.0.1:9", ha_token="tok", http_timeout=0.5)

    async def go():
        q = asyncio.Queue()
        task = asyncio.create_task(lr.sender(cfg, q, dry_run=False))
        q.put_nowait(lr.build_payload(172, 1, time.time(), "d"))
        q.put_nowait(lr.build_payload(172, 0, time.time(), "d"))
        await q.join()
        assert not task.done()
        task.cancel()

    asyncio.run(go())


class _FakeDevice:
    path = "/dev/input/event99"
    name = "2.4G Composite Devic System Control"

    def __init__(self, events):
        self._events = events
        self.grabbed = self.closed = False

    def grab(self):
        self.grabbed = True

    def close(self):
        self.closed = True

    async def async_read_loop(self):
        for e in self._events:
            yield e
        raise OSError(19, "No such device")  # receiver unplugged


def test_read_device_grabs_filters_and_survives_unplug():
    from evdev import InputEvent, ecodes
    events = [
        InputEvent(1, 0, ecodes.EV_MSC, 4, 0),          # scan code: ignored
        InputEvent(1, 0, ecodes.EV_KEY, 116, 1),        # power down
        InputEvent(1, 0, ecodes.EV_SYN, 0, 0),
        InputEvent(1, 1000, ecodes.EV_KEY, 116, 2),     # hold
        InputEvent(1, 2000, ecodes.EV_KEY, 116, 0),     # up
    ]
    dev = _FakeDevice(events)
    cfg = lr.Config(send_hold=False)
    q = asyncio.Queue()
    asyncio.run(lr.read_device(dev, cfg, q))
    got = [q.get_nowait() for _ in range(q.qsize())]
    assert [(p["cmd"], p["cmd_type"]) for p in got] == [("KEY_POWER", "down"), ("KEY_POWER", "up")]
    assert dev.grabbed and dev.closed


def test_legacy_cmd_type_has_leading_space():
    assert lr.build_payload(28, 1, 0, "x", legacy_cmd_type=True)["cmd_type"] == " down"
    assert lr.Config.from_env({"LEGACY_CMD_TYPE": "true"}).legacy_cmd_type is True
