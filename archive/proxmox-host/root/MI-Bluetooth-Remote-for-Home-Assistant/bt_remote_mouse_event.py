#!/usr/bin/env python3
"""
Script to listen to events from the 2.4GHz USB remote's mouse device
and send the events to Home Assistant.
"""

import json
import evdev
import asyncio
import aiohttp
import logging
import os
import sys
from evdev import ecodes, categorize, KeyEvent

logging.basicConfig(level=os.environ.get("LOGLEVEL", "INFO"))
logging.getLogger('asyncio').setLevel(logging.CRITICAL)

BASE_API      = "http://10.0.0.74:8123/api/"
DEV_INPUT     = "/dev/microusb_"   # We'll append an argument (like "mouse").
API_KEY       = "YOUR_HA_LONG_LIVED_TOKEN"
HA_EVENT_NAME = "rii_bt_mouse"
GRAB_DEVICE   = True

EVENT_PATH    = "events/" + HA_EVENT_NAME
BASE_API_URL  = BASE_API + EVENT_PATH
HEADERS       = {
    'content-type': 'application/json',
    'Authorization': f'Bearer {API_KEY}'
}

CMD       = "cmd"
CMD_TYPE  = "cmd_type"
CMD_NUM   = "cmd_num"

async def run():
    device_path = DEV_INPUT + sys.argv[1]  # e.g. "mouse"
    device = evdev.InputDevice(device_path)
    print(f"Using mouse device: {device}")

    if GRAB_DEVICE:
        device.grab()

    for event in device.read_loop():
        if event.type == ecodes.EV_KEY:
            key_event = categorize(event)
            if isinstance(key_event, KeyEvent):
                # This may be a string or a list of strings (e.g. ['BTN_LEFT','BTN_MOUSE'])
                button_code = key_event.keycode

                # If it's a list or tuple (newer evdev), take the first element
                if isinstance(button_code, (list, tuple)) and len(button_code) > 0:
                    button_code = button_code[0]

                # Determine if it's a press or release
                if key_event.keystate == KeyEvent.key_down:
                    button_type = "down"
                elif key_event.keystate == KeyEvent.key_up:
                    button_type = "up"
                else:
                    button_type = "hold"

                button_num = str(event.code)

                payload = {
                    CMD: button_code,     # single string now, e.g. "BTN_LEFT"
                    CMD_TYPE: button_type,
                    CMD_NUM: button_num
                }

                # Don't crash (and drop the grab) if HA is briefly unreachable.
                try:
                    async with aiohttp.ClientSession() as session:
                        await session.post(BASE_API_URL, data=json.dumps(payload), headers=HEADERS,
                                           timeout=aiohttp.ClientTimeout(total=5))
                        logging.info(f"Fired event {HA_EVENT_NAME} with event data {payload}")
                except Exception as err:
                    logging.error(f"Could not send {payload} to HA: {err}")


if __name__ == '__main__':
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        loop.run_until_complete(run())
    finally:
        loop.run_until_complete(loop.shutdown_asyncgens())
        loop.close()
