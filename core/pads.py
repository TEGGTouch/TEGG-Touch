"""
TEGG Touch - core/pads.py
One place to read physical controllers, whatever the backend.

    reader()            shared reader: SDL3 when the bundled DLL loads, XInput otherwise
    reader().poll()     {device_key: PadState} for every connected controller
    reader().info(key)  DeviceInfo (model, connection, battery, has_gyro)
    SlotBoard           gives each connected controller a card position 1..6

Device keys are stable strings ('054c:0ce6:<serial hash>', '045e:0b13#1', or 'xinput-2'
on the fallback). Profiles store settings by position (手柄 1..6); a controller the
user set up on a card is bound to it on this PC (core.pad_bindings), so it lands on
the same card after being re-plugged into another port.
"""

from __future__ import annotations

import logging

from core.xinput import PadState

log = logging.getLogger(__name__)

MAX_SLOTS = 6        # UI shows at least MIN_SLOTS cards and at most MAX_SLOTS
MIN_SLOTS = 4


class _XInputReader:
    """Fallback when SDL3 is unavailable: Xbox pads only, four slots, no motion."""

    backend = 'xinput'

    def __init__(self):
        from core import xinput
        self._x = xinput
        self._infos = {}

    def available(self) -> bool:
        return self._x.available()

    def poll(self) -> dict:
        states = {}
        for slot, state in enumerate(self._x.read_all()):
            key = f'xinput-{slot + 1}'
            if state.connected:
                states[key] = state
                if key not in self._infos:
                    self._infos[key] = self._make_info(key, slot)
            else:
                self._infos.pop(key, None)
        return states

    def _make_info(self, key, slot):
        from core.sdl_gamepad import DeviceInfo
        raw = self._x.device_info(slot) or {}
        level = raw.get('battery_level')
        battery = None if raw.get('battery_type') in (None, 0, 1) or level is None else \
            {0: 5, 1: 30, 2: 70, 3: 100}.get(level)
        return DeviceInfo(key=key, name='', type=3, vid=raw.get('vid', 0), pid=raw.get('pid', 0),
                          wireless=raw.get('wireless'), battery=battery)

    def info(self, key):
        return self._infos.get(key)

    def infos(self) -> dict:
        return dict(self._infos)

    def refresh_power(self):
        self._infos.clear()

    def set_motion(self, key, enabled) -> bool:
        return False

    def motion(self, key):
        return None

    def close(self):
        pass


_reader = None


def reader():
    """Shared reader (SDL3 initialises process-wide state, so there is only one)."""
    global _reader
    if _reader is None:
        from core.sdl_gamepad import SdlGamepads
        sdl = SdlGamepads()
        if sdl.available():
            sdl.backend = 'sdl3'
            _reader = sdl
        else:
            log.info("Using the XInput fallback for controllers")
            _reader = _XInputReader()
    return _reader


def set_reader(value):
    """Tests: swap in a fake reader (None resets)."""
    global _reader
    _reader = value


class SlotBoard:
    """Card positions for connected controllers.

    A controller keeps its position while it stays connected. A newly connected one
    goes to the card it is bound to (core.pad_bindings) when that card is free; others
    take the lowest free card, skipping cards kept for bound controllers that are not
    connected while another card is free. Positions above MAX_SLOTS are not shown.
    Our own virtual pad (exclude) never gets a position.
    """

    def __init__(self):
        self.slots = {}            # position (1..) -> device key
        self.overflow = 0          # controllers that did not fit

    def update(self, keys, exclude=None) -> dict:
        keys = [k for k in keys if k != exclude]
        present = set(keys)
        self.slots = {pos: key for pos, key in self.slots.items() if key in present}
        placed = set(self.slots.values())
        self.overflow = 0
        new = [k for k in keys if k not in placed]
        if not new:
            return dict(self.slots)
        from core import pad_bindings
        reserved = pad_bindings.reserved()
        rest = []
        for key in new:
            pos = pad_bindings.position(key)
            if pos is not None and pos <= MAX_SLOTS and pos not in self.slots:
                self.slots[pos] = key
            else:
                rest.append(key)
        for key in rest:
            free = [p for p in range(1, MAX_SLOTS + 1) if p not in self.slots]
            if not free:
                self.overflow += 1
                continue
            open_ = [p for p in free if reserved.get(p, key) in present]
            self.slots[(open_ or free)[0]] = key
        return dict(self.slots)

    def position_of(self, key):
        return next((pos for pos, k in self.slots.items() if k == key), None)

    def key_at(self, position):
        return self.slots.get(position)

    def visible_count(self) -> int:
        return max(MIN_SLOTS, min(MAX_SLOTS, max(self.slots, default=0)))
