"""
TEGG Touch - core/xinput.py
Read physical Xbox (XInput) controllers with ctypes; no extra dependency.

State labels match engine/gamepad_engine.py and core.constants.GP_BUTTONS, so a
physical input can be forwarded to the virtual pad under the same name.
"""

from __future__ import annotations

import ctypes
import logging
import sys
from ctypes import wintypes
from dataclasses import dataclass, field

log = logging.getLogger(__name__)

SLOTS = 4
ERROR_SUCCESS = 0
ERROR_DEVICE_NOT_CONNECTED = 1167

# wButtons bit → label (Guide is not reported by the public XInputGetState)
BUTTON_BITS = (
    (0x0001, 'D-Up'), (0x0002, 'D-Down'), (0x0004, 'D-Left'), (0x0008, 'D-Right'),
    (0x0010, 'Start'), (0x0020, 'Back'), (0x0040, 'L3'), (0x0080, 'R3'),
    (0x0100, 'LB'), (0x0200, 'RB'),
    (0x1000, 'A'), (0x2000, 'B'), (0x4000, 'X'), (0x8000, 'Y'),
)
BUTTON_LABELS = tuple(label for _, label in BUTTON_BITS)


class _GAMEPAD(ctypes.Structure):
    _fields_ = [('wButtons', wintypes.WORD), ('bLeftTrigger', ctypes.c_ubyte),
                ('bRightTrigger', ctypes.c_ubyte), ('sThumbLX', ctypes.c_short),
                ('sThumbLY', ctypes.c_short), ('sThumbRX', ctypes.c_short),
                ('sThumbRY', ctypes.c_short)]


class _STATE(ctypes.Structure):
    _fields_ = [('dwPacketNumber', wintypes.DWORD), ('Gamepad', _GAMEPAD)]


@dataclass
class PadState:
    """One controller frame. Sticks are -1..1 (y up), triggers 0..1."""
    connected: bool = False
    packet: int = 0
    buttons: frozenset = field(default_factory=frozenset)
    lx: float = 0.0
    ly: float = 0.0
    rx: float = 0.0
    ry: float = 0.0
    lt: float = 0.0
    rt: float = 0.0

    @classmethod
    def from_raw(cls, packet, w_buttons, lt, rt, lx, ly, rx, ry) -> 'PadState':
        def axis(v):
            return max(-1.0, min(1.0, v / (32767.0 if v >= 0 else 32768.0)))
        return cls(True, packet,
                   frozenset(label for bit, label in BUTTON_BITS if w_buttons & bit),
                   axis(lx), axis(ly), axis(rx), axis(ry), lt / 255.0, rt / 255.0)


_dll = None


def _load():
    global _dll
    if _dll is not None:
        return _dll or None
    if sys.platform != 'win32':
        _dll = False
        return None
    for name in ('xinput1_4', 'xinput1_3', 'xinput9_1_0'):
        try:
            dll = ctypes.WinDLL(name)
            dll.XInputGetState.argtypes = [wintypes.DWORD, ctypes.POINTER(_STATE)]
            dll.XInputGetState.restype = wintypes.DWORD
            _dll = dll
            log.info("XInput loaded: %s", name)
            return dll
        except OSError:
            continue
    _dll = False
    log.warning("XInput unavailable")
    return None


def available() -> bool:
    return _load() is not None


def read(slot: int) -> PadState:
    """Read one slot (0..3); a disconnected or unavailable slot returns PadState()."""
    dll = _load()
    if dll is None or not isinstance(slot, int) or not 0 <= slot < SLOTS:
        return PadState()
    state = _STATE()
    if dll.XInputGetState(slot, ctypes.byref(state)) != ERROR_SUCCESS:
        return PadState()
    g = state.Gamepad
    return PadState.from_raw(state.dwPacketNumber, g.wButtons, g.bLeftTrigger, g.bRightTrigger,
                             g.sThumbLX, g.sThumbLY, g.sThumbRX, g.sThumbRY)


def read_all() -> list[PadState]:
    return [read(slot) for slot in range(SLOTS)]


# ── device info (shown on the controller cards) ─────────────────────────

class _VIBRATION(ctypes.Structure):
    _fields_ = [('wLeftMotorSpeed', wintypes.WORD), ('wRightMotorSpeed', wintypes.WORD)]


class _CAPS(ctypes.Structure):
    _fields_ = [('Type', ctypes.c_ubyte), ('SubType', ctypes.c_ubyte), ('Flags', wintypes.WORD),
                ('Gamepad', _GAMEPAD), ('Vibration', _VIBRATION)]


class _CAPS_EX(ctypes.Structure):
    _fields_ = [('Capabilities', _CAPS), ('VendorId', wintypes.WORD), ('ProductId', wintypes.WORD),
                ('ProductVersion', wintypes.WORD), ('unk1', wintypes.WORD), ('unk2', wintypes.DWORD)]


class _BATTERY(ctypes.Structure):
    _fields_ = [('BatteryType', ctypes.c_ubyte), ('BatteryLevel', ctypes.c_ubyte)]


CAPS_WIRELESS = 0x0002
# Microsoft (045E) product ids → model; other vendors fall back to the XInput subtype.
_MS_MODELS = {
    0x028E: ('Xbox 360 手柄', 'Xbox 360 Controller'),
    0x0719: ('Xbox 360 无线手柄', 'Xbox 360 Wireless Controller'),
    0x02D1: ('Xbox One 手柄', 'Xbox One Controller'),
    0x02DD: ('Xbox One 手柄', 'Xbox One Controller'),
    0x02E3: ('Xbox Elite 手柄', 'Xbox Elite Controller'),
    0x02EA: ('Xbox One S 手柄', 'Xbox One S Controller'),
    0x02FD: ('Xbox One S 手柄', 'Xbox One S Controller'),
    0x0B00: ('Xbox Elite 2 代手柄', 'Xbox Elite Series 2'),
    0x0B05: ('Xbox Elite 2 代手柄', 'Xbox Elite Series 2'),
    0x0B12: ('Xbox Series 手柄', 'Xbox Series Controller'),
    0x0B13: ('Xbox Series 手柄', 'Xbox Series Controller'),
    0x0B20: ('Xbox Series 手柄', 'Xbox Series Controller'),
    0x0B21: ('Xbox Series 手柄', 'Xbox Series Controller'),
    0x0B22: ('Xbox Elite 2 代手柄', 'Xbox Elite Series 2'),
}
_SUBTYPES = {
    0x01: ('手柄', 'Gamepad'), 0x02: ('方向盘', 'Wheel'), 0x03: ('街机摇杆', 'Arcade stick'),
    0x04: ('飞行摇杆', 'Flight stick'), 0x05: ('跳舞毯', 'Dance pad'), 0x06: ('吉他', 'Guitar'),
    0x07: ('吉他', 'Guitar'), 0x08: ('鼓', 'Drum kit'), 0x0B: ('贝斯', 'Bass guitar'),
    0x13: ('街机手柄', 'Arcade pad'),
}


def device_info(slot: int) -> dict | None:
    """{'vid', 'pid', 'subtype', 'wireless', 'battery_type', 'battery_level'} or None.

    Uses the undocumented XInputGetCapabilitiesEx (ordinal 108 of xinput1_4) for the
    vendor / product id; call it only when a controller (re)connects, not per frame.
    """
    dll = _load()
    if dll is None or not isinstance(slot, int) or not 0 <= slot < SLOTS:
        return None
    info = {'vid': 0, 'pid': 0, 'subtype': 0, 'wireless': False, 'battery_type': None, 'battery_level': None}
    try:
        ex = dll[108]
        ex.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(_CAPS_EX)]
        ex.restype = wintypes.DWORD
        caps = _CAPS_EX()
        if ex(1, slot, 0, ctypes.byref(caps)) != ERROR_SUCCESS:
            return None
        info.update(vid=caps.VendorId, pid=caps.ProductId, subtype=caps.Capabilities.SubType,
                    wireless=bool(caps.Capabilities.Flags & CAPS_WIRELESS))
    except (AttributeError, OSError):
        try:
            dll.XInputGetCapabilities.argtypes = [wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(_CAPS)]
            dll.XInputGetCapabilities.restype = wintypes.DWORD
            caps = _CAPS()
            if dll.XInputGetCapabilities(slot, 0, ctypes.byref(caps)) != ERROR_SUCCESS:
                return None
            info.update(subtype=caps.SubType, wireless=bool(caps.Flags & CAPS_WIRELESS))
        except (AttributeError, OSError):
            return None
    try:
        dll.XInputGetBatteryInformation.argtypes = [wintypes.DWORD, ctypes.c_ubyte, ctypes.POINTER(_BATTERY)]
        dll.XInputGetBatteryInformation.restype = wintypes.DWORD
        battery = _BATTERY()
        if dll.XInputGetBatteryInformation(slot, 0, ctypes.byref(battery)) == ERROR_SUCCESS:
            info.update(battery_type=battery.BatteryType, battery_level=battery.BatteryLevel)
    except (AttributeError, OSError):
        pass
    return info


def model_name(info: dict | None, chinese: bool = True) -> str:
    """Readable model, e.g. 'Xbox Series 手柄'; unknown vendors show the controller kind."""
    pick = 0 if chinese else 1
    if not info:
        return ('XInput 兼容手柄', 'XInput controller')[pick]
    if info.get('vid') == 0x045E and info.get('pid') in _MS_MODELS:
        return _MS_MODELS[info['pid']][pick]
    kind = _SUBTYPES.get(info.get('subtype'), ('手柄', 'Controller'))[pick]
    if info.get('vid'):
        return f"{('兼容' if chinese else 'Compatible ')}{kind} ({info['vid']:04X}:{info['pid']:04X})"
    return ('XInput 兼容' if chinese else 'XInput ') + kind
