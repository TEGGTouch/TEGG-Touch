"""
TEGG Touch - engine/gyro.py
Motion assist (陀螺仪设置): turn a controller's gyro / accelerometer into pointer
movement, a virtual stick, held keys or a one-shot "shake" action.

Pure logic, no Qt / SDL, so every rule is unit-testable. Fed once per frame by
GamepadMapper with SDL's sensor data (core.sdl_gamepad.SdlGamepads.motion):
gyro in rad/s (x pitch, y yaw, z roll; counter-clockwise positive) and the
accelerometer in m/s² (≈ +9.8 on Y when the controller lies flat, face up).

Per-controller config (``gamepad_mapping.controllers.<key>.gyro``)::

    {"mode": "off" | "aim" | "stick" | "tilt_keys" | "shake",
     # aim = 模拟鼠标指针; stick = 推虚拟摇杆 (stick_by "tilt" 按倾斜角度 / "turn" 按转动速度)
     "activation": "always" | "hold" | "toggle",   # hold / toggle use "button"
     "button": "LB",                                # consumed: not forwarded / mapped
     "sensitivity": 50,     # aim: pointer speed; shake: how easily it fires (1-100)
     "deadzone": 3,         # aim: °/s ignored as hand tremor; tilt: ° around neutral
     "smoothing": 30,       # aim: 0 = raw … 100 = very smooth
     "axis": "yaw",         # aim: horizontal from turning (yaw) or tilting (roll)
     "invert_y": false,
     "stick": "R",          # stick: which virtual stick
     "stick_by": "tilt",    # stick: tilt angle (like a wheel) or turning speed (like looking around)
     "angle": 30,           # tilt: ° for full deflection / to press a key (10-60)
     "actions": {"left": "a", "right": "d", "up": "", "down": "", "shake": "r"}}

Drift: the gyro bias is learned automatically whenever the controller is held
still for a moment; calibrate() sets it at once (the dialog's 校准 button).
Tilt is measured from a neutral pose captured when the assist becomes active
(start of a hold, toggle on, calibration, or the first frame for "always").
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

MODES = ('off', 'aim', 'stick', 'tilt_keys', 'shake')
ACTIVATIONS = ('always', 'hold', 'toggle')
ACTIVATION_BUTTONS = ('LB', 'RB', 'LT', 'RT', 'L3', 'R3', 'A', 'B', 'X', 'Y')
TILT_DIRECTIONS = ('left', 'right', 'up', 'down')
ACTION_KEYS = TILT_DIRECTIONS + ('shake',)
G = 9.80665

STILL_RATE = math.radians(3.0)     # below this the controller counts as held still
STILL_TIME = 0.6                   # s of stillness before the bias is updated
BIAS_ALPHA = 0.02                  # per frame, while still
TILT_HYSTERESIS = 3.0              # ° below the key angle before releasing
SHAKE_HOLD = 0.12                  # s the shake action stays pressed
SHAKE_COOLDOWN = 0.5               # s before another shake can fire


def default_gyro() -> dict:
    # 默认用法 = 陀螺仪→鼠标 (界面第一个); 但 configured=False 的手柄体感不生效 ——
    # 只有在「陀螺仪设置」里看过 / 改过并保存的手柄才会动, 不会让没设置过的 PS 手柄一转就动鼠标
    return {'configured': False, 'mode': 'aim', 'activation': 'always', 'button': 'LB', 'sensitivity': 50,
            'deadzone': 3, 'smoothing': 30, 'axis': 'yaw', 'invert_y': False,
            'stick': 'R', 'stick_by': 'tilt', 'angle': 30, 'actions': {}}


def normalize_gyro(raw) -> dict:
    cfg = default_gyro()
    if not isinstance(raw, dict):
        return cfg
    cfg['configured'] = bool(raw.get('configured', True))
    if raw.get('mode') in MODES:
        cfg['mode'] = raw['mode']
    elif raw.get('mode') == 'tilt_stick':               # early name of stick + tilt
        cfg['mode'], cfg['stick_by'] = 'stick', 'tilt'
    if raw.get('stick_by') in ('tilt', 'turn'):
        cfg['stick_by'] = raw['stick_by']
    if raw.get('activation') in ACTIVATIONS:
        cfg['activation'] = raw['activation']
    if raw.get('button') in ACTIVATION_BUTTONS:
        cfg['button'] = raw['button']
    for key, low, high in (('sensitivity', 1, 100), ('deadzone', 0, 30), ('smoothing', 0, 100),
                           ('angle', 10, 60)):
        try:
            cfg[key] = max(low, min(high, int(raw.get(key, cfg[key]))))
        except (TypeError, ValueError):
            pass
    if raw.get('axis') in ('yaw', 'roll'):
        cfg['axis'] = raw['axis']
    cfg['invert_y'] = bool(raw.get('invert_y', False))
    if raw.get('stick') in ('L', 'R'):
        cfg['stick'] = raw['stick']
    actions = raw.get('actions')
    if isinstance(actions, dict):
        cfg['actions'] = {k: str(v) for k, v in actions.items()
                          if k in ACTION_KEYS and isinstance(v, str) and v.strip()}
    return cfg


def gyro_active(cfg: dict) -> bool:
    """Motion assist runs only for controllers set up in 陀螺仪设置 and not switched off."""
    return bool(cfg.get('configured')) and cfg.get('mode', 'off') != 'off'


def aim_scale(sensitivity: int) -> float:
    """Pointer px per degree turned: 1 → 3.4, 50 → 21, 100 → 40."""
    return 3.0 + max(1, min(100, int(sensitivity))) * 0.37


def turn_full_rate(sensitivity: int) -> float:
    """°/s of turning for full stick deflection: 1 → 397, 50 → 225, 100 → 50."""
    return 400.0 - max(1, min(100, int(sensitivity))) * 3.5


def shake_threshold(sensitivity: int) -> float:
    """Extra acceleration (m/s², beyond gravity) that counts as a shake: 1 → 2.9 g, 100 → 0.9 g."""
    return (3.0 - max(1, min(100, int(sensitivity))) * 0.021) * G


def tilt_angles(accel) -> tuple[float, float]:
    """(roll, pitch) in degrees from the gravity vector: right side down = +roll,
    front edge up = +pitch."""
    ax, ay, az = accel
    return math.degrees(math.atan2(-ax, ay)), math.degrees(math.atan2(-az, ay))


@dataclass
class GyroOutput:
    active: bool = False
    mouse: tuple = (0.0, 0.0)          # px/s
    stick: tuple | None = None         # (side, (x, y))
    directions: set = field(default_factory=set)   # 'left' / 'right' / 'up' / 'down' / 'shake'
    consumed: str = ''                 # activation button removed from the frame
    rate: tuple = (0.0, 0.0, 0.0)      # bias-corrected °/s (pitch, yaw, roll) — for the preview
    tilt: tuple = (0.0, 0.0)           # (roll, pitch) ° from neutral — for the preview


class GyroProcessor:
    """State for one controller."""

    def __init__(self):
        self.bias = [0.0, 0.0, 0.0]
        self.neutral = None            # (roll, pitch) captured on activation
        self._smooth = [0.0, 0.0]
        self._still = 0.0
        self._toggled = False
        self._button_was = False
        self._was_active = False
        self._keys = set()
        self._shake_until = 0.0
        self._cooldown = 0.0
        self._time = 0.0

    def calibrate(self, gyro_samples, accel=None):
        """Bias = mean of samples taken while the controller lies still; tilt neutral = now."""
        samples = [g for g in gyro_samples if g]
        if samples:
            self.bias = [sum(s[i] for s in samples) / len(samples) for i in range(3)]
        if accel:
            self.neutral = tilt_angles(accel)

    def reset_neutral(self):
        self.neutral = None

    def _activation(self, cfg, buttons, triggers) -> bool:
        if cfg['activation'] == 'always':
            return True
        label = cfg['button']
        pressed = triggers.get(label, 0.0) > 0.12 if label in ('LT', 'RT') else label in buttons
        if cfg['activation'] == 'hold':
            active = pressed
        else:
            if pressed and not self._button_was:
                self._toggled = not self._toggled
            active = self._toggled
        self._button_was = pressed
        return active

    def step(self, cfg: dict, motion, buttons=frozenset(), triggers=None, dt: float = 1 / 60) -> GyroOutput:
        out = GyroOutput()
        if not gyro_active(cfg):
            self._release()
            return out
        if cfg['activation'] != 'always':
            out.consumed = cfg['button']
        active = self._activation(cfg, buttons, triggers or {})
        self._time += dt
        if motion is None:
            self._release()
            return out
        gyro, accel = motion
        # 自动校准漂移: 静止一会儿就慢慢把当前读数当成零点
        rate = [gyro[i] - self.bias[i] for i in range(3)]
        if math.sqrt(sum(r * r for r in rate)) < STILL_RATE:
            self._still += dt
            if self._still >= STILL_TIME:
                self.bias = [self.bias[i] + BIAS_ALPHA * (gyro[i] - self.bias[i]) for i in range(3)]
        else:
            self._still = 0.0
        out.rate = tuple(math.degrees(r) for r in rate)
        roll, pitch = tilt_angles(accel) if accel else (0.0, 0.0)
        if active and (not self._was_active or self.neutral is None):
            self.neutral = (roll, pitch)          # tilt is measured from where you started
        self._was_active = active
        n_roll, n_pitch = self.neutral or (roll, pitch)
        out.tilt = (roll - n_roll, pitch - n_pitch)
        out.active = active
        if not active:
            self._release()
            return out
        mode = cfg['mode']
        if mode == 'aim':
            out.mouse = self._aim(cfg, out.rate, dt)
        elif mode == 'stick':
            value = self._tilt_stick(cfg, out.tilt) if cfg['stick_by'] == 'tilt' \
                else self._turn_stick(cfg, out.rate)
            out.stick = (cfg['stick'], value)
        elif mode == 'tilt_keys':
            out.directions = self._tilt_keys(cfg, out.tilt)
        elif mode == 'shake':
            out.directions = self._shake(cfg, accel)
        return out

    def _release(self):
        self._smooth = [0.0, 0.0]
        self._keys = set()
        self._was_active = False

    def _turning(self, cfg, rate):
        """Smoothed turning speed (°/s) after the tremor deadzone: (+right, +up)."""
        pitch, yaw, roll = rate
        horizontal = yaw if cfg['axis'] == 'yaw' else roll
        wx, wy = -horizontal, pitch          # turn left → left; front up → up
        magnitude = math.hypot(wx, wy)
        dz = float(cfg['deadzone'])
        if magnitude <= dz or magnitude == 0:
            wx = wy = 0.0
        else:
            scale = (magnitude - dz) / magnitude   # 平滑过渡, 不在死区边缘跳变
            wx, wy = wx * scale, wy * scale
        alpha = 1.0 - min(0.95, cfg['smoothing'] / 100.0 * 0.9)
        self._smooth[0] += alpha * (wx - self._smooth[0])
        self._smooth[1] += alpha * (wy - self._smooth[1])
        return self._smooth[0], self._smooth[1]

    def _turn_stick(self, cfg, rate):
        sx, sy = self._turning(cfg, rate)
        full = turn_full_rate(cfg['sensitivity'])
        x = max(-1.0, min(1.0, sx / full))
        y = max(-1.0, min(1.0, sy / full))
        return x, (-y if cfg['invert_y'] else y)

    def _aim(self, cfg, rate, dt):
        self._turning(cfg, rate)
        k = aim_scale(cfg['sensitivity'])
        vy = -self._smooth[1] * k
        if cfg['invert_y']:
            vy = -vy
        return self._smooth[0] * k, vy

    @staticmethod
    def _axis(value, dz, full):
        if abs(value) <= dz:
            return 0.0
        return max(-1.0, min(1.0, (abs(value) - dz) / max(1.0, full - dz))) * (1 if value > 0 else -1)

    def _tilt_stick(self, cfg, tilt):
        roll, pitch = tilt
        dz, full = float(cfg['deadzone']), float(cfg['angle'])
        y = self._axis(pitch, dz, full)
        return self._axis(roll, dz, full), (-y if cfg['invert_y'] else y)

    def _tilt_keys(self, cfg, tilt):
        roll, pitch = tilt
        if cfg['invert_y']:
            pitch = -pitch
        on, off = float(cfg['angle']), float(cfg['angle']) - TILT_HYSTERESIS
        values = {'right': roll, 'left': -roll, 'up': pitch, 'down': -pitch}
        keys = set()
        for direction, value in values.items():
            if value >= on or (direction in self._keys and value >= off):
                keys.add(direction)
        self._keys = keys
        return set(keys)

    def _shake(self, cfg, accel):
        if accel is None:
            return set()
        extra = abs(math.sqrt(sum(a * a for a in accel)) - G)
        if self._time >= self._cooldown and extra >= shake_threshold(cfg['sensitivity']):
            self._shake_until = self._time + SHAKE_HOLD
            self._cooldown = self._time + SHAKE_COOLDOWN
        return {'shake'} if self._time < self._shake_until else set()
