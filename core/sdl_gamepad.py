"""
TEGG Touch - core/sdl_gamepad.py
Read physical controllers through the bundled SDL3 (assets/sdl3/SDL3.dll, zlib licence).

Why SDL3 instead of XInput: XInput only sees Xbox-protocol pads, at most four, and has
no motion sensors. SDL3 reads Xbox, PlayStation, Switch and most generic controllers
through one API (it picks XInput / RawInput / HIDAPI internally) and exposes the gyro
and accelerometer. Nothing is installed: PS / Switch / generic pads are plain HID
devices that use the drivers Windows already has.

Only a thin ctypes layer over the functions we need — no Python package dependency.
SDL's positional buttons (south/east/west/north) are reported with Xbox names (A/B/X/Y),
so a configuration means the same physical button on every controller type.

Events are switched off; poll() calls SDL_UpdateGamepads(), which also runs hot-plug
detection, so the caller only has to poll from its own timer (Qt main thread).
"""

from __future__ import annotations

import ctypes
import logging
import os
import sys
from dataclasses import dataclass

from core.xinput import PadState

log = logging.getLogger(__name__)

SDL_INIT_GAMEPAD = 0x00002000
SENSOR_ACCEL, SENSOR_GYRO = 1, 2
CONNECTION_WIRED, CONNECTION_WIRELESS = 1, 2
POWER_ON_BATTERY, POWER_NO_BATTERY, POWER_CHARGING, POWER_CHARGED = 1, 2, 3, 4

# SDL_GamepadButton index → our label (same names as core.xinput / the virtual pad)
BUTTONS = (
    (0, 'A'), (1, 'B'), (2, 'X'), (3, 'Y'), (4, 'Back'), (6, 'Start'),
    (7, 'L3'), (8, 'R3'), (9, 'LB'), (10, 'RB'),
    (11, 'D-Up'), (12, 'D-Down'), (13, 'D-Left'), (14, 'D-Right'),
)
AXIS_LX, AXIS_LY, AXIS_RX, AXIS_RY, AXIS_LT, AXIS_RT = range(6)

# SDL_GamepadType → family (decides button names / diagram later)
KINDS = {2: 'xbox', 3: 'xbox', 4: 'ps', 5: 'ps', 6: 'ps', 7: 'switch', 8: 'switch',
         9: 'switch', 10: 'switch', 11: 'switch', 12: 'steam'}
_TYPE_NAMES = {
    2: ('Xbox 360 手柄', 'Xbox 360 Controller'), 3: ('Xbox 手柄', 'Xbox Controller'),
    4: ('PS3 手柄', 'PS3 Controller'), 5: ('DualShock 4', 'DualShock 4'),
    6: ('DualSense', 'DualSense'), 7: ('Switch Pro 手柄', 'Switch Pro Controller'),
    8: ('Joy-Con (左)', 'Joy-Con (L)'), 9: ('Joy-Con (右)', 'Joy-Con (R)'),
    10: ('Joy-Con 一对', 'Joy-Con pair'), 11: ('GameCube 手柄', 'GameCube Controller'),
    12: ('Steam 手柄', 'Steam Controller'),
}


@dataclass
class DeviceInfo:
    key: str                  # stable id: 'vid:pid:<salted serial hash>' or 'vid:pid#n'
    name: str                 # SDL's product name
    type: int                 # SDL_GamepadType
    vid: int = 0
    pid: int = 0
    wireless: bool | None = None
    battery: int | None = None      # percent, None = unknown / no battery
    charging: bool = False
    has_gyro: bool = False
    has_accel: bool = False

    @property
    def kind(self) -> str:
        return KINDS.get(self.type, 'generic')

    def model(self, chinese: bool = True) -> str:
        names = _TYPE_NAMES.get(self.type)
        if names and self.type not in (2, 3):
            return names[0 if chinese else 1]
        if self.vid == 0x045E:          # Microsoft: use the shared XInput model table
            from core.xinput import model_name
            return model_name({'vid': self.vid, 'pid': self.pid, 'subtype': 1}, chinese)
        return self.name or (names[0 if chinese else 1] if names else ('手柄' if chinese else 'Controller'))


def dll_path() -> str:
    from core.constants import APP_DIR
    return os.path.join(APP_DIR, 'assets', 'sdl3', 'SDL3.dll')


class _Api:
    """ctypes prototypes for the SDL3 functions we call."""

    def __init__(self, path: str):
        dll = ctypes.CDLL(path)
        u16, u32, i16, cbool = ctypes.c_uint16, ctypes.c_uint32, ctypes.c_int16, ctypes.c_bool
        vp, cp, ip = ctypes.c_void_p, ctypes.c_char_p, ctypes.POINTER(ctypes.c_int)

        def fn(name, restype, *argtypes):
            f = getattr(dll, name)
            f.restype = restype
            f.argtypes = list(argtypes)
            setattr(self, name, f)

        fn('SDL_SetHint', cbool, cp, cp)
        fn('SDL_Init', cbool, u32)
        fn('SDL_QuitSubSystem', None, u32)
        fn('SDL_GetError', cp)
        fn('SDL_free', None, vp)
        fn('SDL_SetGamepadEventsEnabled', None, cbool)
        fn('SDL_SetJoystickEventsEnabled', None, cbool)
        fn('SDL_UpdateGamepads', None)
        fn('SDL_GetGamepads', ctypes.POINTER(u32), ip)
        fn('SDL_OpenGamepad', vp, u32)
        fn('SDL_CloseGamepad', None, vp)
        fn('SDL_GamepadConnected', cbool, vp)
        fn('SDL_GetGamepadName', cp, vp)
        fn('SDL_GetGamepadSerial', cp, vp)
        fn('SDL_GetGamepadTypeForID', ctypes.c_int, u32)
        fn('SDL_GetGamepadVendorForID', u16, u32)
        fn('SDL_GetGamepadProductForID', u16, u32)
        fn('SDL_GetGamepadConnectionState', ctypes.c_int, vp)
        fn('SDL_GetGamepadPowerInfo', ctypes.c_int, vp, ip)
        fn('SDL_GetGamepadButton', cbool, vp, ctypes.c_int)
        fn('SDL_GetGamepadAxis', i16, vp, ctypes.c_int)
        fn('SDL_GamepadHasSensor', cbool, vp, ctypes.c_int)
        fn('SDL_SetGamepadSensorEnabled', cbool, vp, ctypes.c_int, cbool)
        fn('SDL_GetGamepadSensorData', cbool, vp, ctypes.c_int, ctypes.POINTER(ctypes.c_float), ctypes.c_int)


class SdlGamepads:
    """All connected controllers, keyed by a stable device key."""

    def __init__(self, path: str | None = None):
        self._api = None
        self._open = {}            # instance id -> handle
        self._keys = {}            # instance id -> key
        self._infos = {}           # key -> DeviceInfo
        self._ids = {}             # key -> instance id
        self._sensors = set()      # keys whose sensors we switched on
        path = path or dll_path()
        if sys.platform != 'win32' or not os.path.exists(path):
            log.info("SDL3 not available (%s)", path)
            return
        try:
            api = _Api(path)
            # 程序没有窗口焦点也要收手柄输入; PS 手柄只有真用到陀螺仪时才切到增强报告
            # (切过去后要重新开机手柄才能回到普通模式, 别的程序可能认不出)
            api.SDL_SetHint(b'SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS', b'1')
            api.SDL_SetHint(b'SDL_JOYSTICK_ENHANCED_REPORTS', b'auto')
            if not api.SDL_Init(SDL_INIT_GAMEPAD):
                log.warning("SDL_Init failed: %s", (api.SDL_GetError() or b'').decode('utf-8', 'replace'))
                return
            api.SDL_SetGamepadEventsEnabled(False)
            api.SDL_SetJoystickEventsEnabled(False)
            self._api = api
            log.info("SDL3 gamepad reader ready")
        except (OSError, AttributeError) as e:
            log.warning("SDL3 unavailable: %s", e)
            self._api = None

    def available(self) -> bool:
        return self._api is not None

    # ── device list ──

    def _sync(self):
        api = self._api
        count = ctypes.c_int(0)
        ptr = api.SDL_GetGamepads(ctypes.byref(count))
        ids = [ptr[i] for i in range(count.value)] if ptr else []
        if ptr:
            api.SDL_free(ptr)
        for gone in [i for i in self._open if i not in ids]:
            self._close(gone)
        for instance in ids:
            if instance not in self._open:
                handle = api.SDL_OpenGamepad(instance)
                if handle:
                    self._open[instance] = handle
                    self._register(instance, handle)

    def _register(self, instance, handle):
        api = self._api
        vid = api.SDL_GetGamepadVendorForID(instance)
        pid = api.SDL_GetGamepadProductForID(instance)
        serial = (api.SDL_GetGamepadSerial(handle) or b'').decode('utf-8', 'replace').strip()
        base = f'{vid:04x}:{pid:04x}'
        if serial:
            # 序列号 (蓝牙手柄就是蓝牙地址) 只用来算加盐哈希, 不进 key / 日志 / 方案
            from core.pad_bindings import device_key
            key = device_key(vid, pid, serial)
        else:
            # 同型号又没有序列号 (多数 Xbox / 杂牌): 按接入先后编号
            n = 1
            while f'{base}#{n}' in self._ids:
                n += 1
            key = f'{base}#{n}'
        if key in self._ids:                  # same serial seen twice (USB + BT): keep both
            key = f'{key}#{instance}'
        info = DeviceInfo(key=key, name=(api.SDL_GetGamepadName(handle) or b'').decode('utf-8', 'replace'),
                          type=api.SDL_GetGamepadTypeForID(instance), vid=vid, pid=pid,
                          has_gyro=bool(api.SDL_GamepadHasSensor(handle, SENSOR_GYRO)),
                          has_accel=bool(api.SDL_GamepadHasSensor(handle, SENSOR_ACCEL)))
        self._keys[instance] = key
        self._ids[key] = instance
        self._infos[key] = info
        self._refresh_power(key)
        log.info("Controller connected: %s (%s)", info.name, key)

    def _close(self, instance):
        handle = self._open.pop(instance, None)
        key = self._keys.pop(instance, None)
        if key is not None:
            self._ids.pop(key, None)
            self._infos.pop(key, None)
            self._sensors.discard(key)
            log.info("Controller disconnected: %s", key)
        if handle:
            self._api.SDL_CloseGamepad(handle)

    def _refresh_power(self, key):
        api, instance = self._api, self._ids.get(key)
        handle = self._open.get(instance)
        info = self._infos.get(key)
        if not handle or info is None:
            return
        conn = api.SDL_GetGamepadConnectionState(handle)
        info.wireless = True if conn == CONNECTION_WIRELESS else False if conn == CONNECTION_WIRED else None
        percent = ctypes.c_int(-1)
        state = api.SDL_GetGamepadPowerInfo(handle, ctypes.byref(percent))
        info.charging = state in (POWER_CHARGING, POWER_CHARGED)
        info.battery = percent.value if state in (POWER_ON_BATTERY, POWER_CHARGING, POWER_CHARGED) \
            and percent.value >= 0 else None

    # ── per frame ──

    def poll(self) -> dict:
        """Update SDL and return {key: PadState} for every connected controller."""
        if self._api is None:
            return {}
        api = self._api
        api.SDL_UpdateGamepads()
        self._sync()
        states = {}
        for instance, handle in self._open.items():
            buttons = frozenset(label for index, label in BUTTONS if api.SDL_GetGamepadButton(handle, index))

            def axis(i):
                v = api.SDL_GetGamepadAxis(handle, i)
                return max(-1.0, min(1.0, v / (32767.0 if v >= 0 else 32768.0)))

            # SDL 的 Y 轴向下为正; PadState 与 XInput 一致 (向上为正)
            states[self._keys[instance]] = PadState(
                True, 0, buttons, axis(AXIS_LX), -axis(AXIS_LY), axis(AXIS_RX), -axis(AXIS_RY),
                max(0.0, axis(AXIS_LT)), max(0.0, axis(AXIS_RT)))
        return states

    def info(self, key) -> DeviceInfo | None:
        return self._infos.get(key)

    def infos(self) -> dict:
        return dict(self._infos)

    def refresh_power(self):
        for key in list(self._infos):
            self._refresh_power(key)

    # ── motion ──

    def set_motion(self, key, enabled: bool) -> bool:
        """Switch the gyro + accelerometer of one controller on/off (PS pads enter enhanced mode)."""
        handle = self._open.get(self._ids.get(key))
        info = self._infos.get(key)
        if not handle or info is None or not info.has_gyro:
            return False
        ok = bool(self._api.SDL_SetGamepadSensorEnabled(handle, SENSOR_GYRO, enabled))
        if info.has_accel:
            self._api.SDL_SetGamepadSensorEnabled(handle, SENSOR_ACCEL, enabled)
        (self._sensors.add if enabled and ok else self._sensors.discard)(key)
        return ok

    def motion(self, key):
        """((gx, gy, gz) rad/s, (ax, ay, az) m/s²) or None. Gyro: x pitch, y yaw, z roll."""
        if key not in self._sensors:
            return None
        handle = self._open.get(self._ids.get(key))
        if not handle:
            return None
        gyro = (ctypes.c_float * 3)()
        accel = (ctypes.c_float * 3)()
        if not self._api.SDL_GetGamepadSensorData(handle, SENSOR_GYRO, gyro, 3):
            return None
        self._api.SDL_GetGamepadSensorData(handle, SENSOR_ACCEL, accel, 3)
        return tuple(gyro), tuple(accel)

    def close(self):
        if self._api is None:
            return
        for instance in list(self._open):
            self._close(instance)
        self._api.SDL_QuitSubSystem(SDL_INIT_GAMEPAD)
        self._api = None
