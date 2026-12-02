"""
TEGG Touch - engine/gamepad_mapper.py
Gamepad Assist mapping logic: physical controller frames -> one virtual pad + actions.

Pure logic (no Qt, no drivers) so every rule is unit-testable.

Per-profile config (profile key ``gamepad_mapping``)::

    {
      "enabled": true,
      "controllers": {
        "1": {                                  # card position "1".."6" (手柄 1..6); never a device id
          "unmapped": "forward" | "block",      # inputs without a mapping
          "left_stick":  {"mode": "pass" | "dir8" | "dir4" | "mouse" | "off",
                          "to": "L" | "R",      # pass: which virtual stick
                          "deadzone": 35,       # percent of full deflection (dir modes)
                          "sensitivity": 50,    # 1-100 (mouse mode: pointer speed)
                          "actions": {"up": "gp:A", "up_right": "gp:RB", ...}},
          "right_stick": {...},
          "buttons": {"A": "", "LB": "gp:RB", "LT": "space", ...},
          "gyro": {...}                         # motion assist, see engine/gyro.py
        }
      }
    }

Rules (v1, agreed 2026-11-26):
  - a stick direction is held while the stick stays in that sector and released
    when it returns to the centre (or moves to another sector);
  - targets use the normal action syntax: ``gp:A`` presses a virtual-pad button,
    anything else (keys, mouse:, xmacro:, ...) goes through RunController._smart_trigger;
  - inputs without a mapping are forwarded to the virtual pad under the same name,
    or dropped when the controller's policy is "block";
  - "mouse" mode moves the system pointer: speed grows with deflection (squared
    curve for fine control near the centre), top speed set by sensitivity;
  - several physical controllers merge into the one virtual pad (buttons OR-ed,
    sticks and triggers take the largest value);
  - every physical controller is hidden from the game while running, so a connected
    controller without its own entry is forwarded unchanged (default_controller()).
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field, replace

from core.xinput import BUTTON_LABELS, PadState
from engine.gyro import GyroProcessor, default_gyro, gyro_active, normalize_gyro

DIRECTIONS_8 = ('right', 'up_right', 'up', 'up_left', 'left', 'down_left', 'down', 'down_right')
DIRECTIONS_4 = ('right', 'up', 'left', 'down')
STICKS = ('left_stick', 'right_stick')
INPUT_LABELS = BUTTON_LABELS + ('LT', 'RT')
DEFAULT_DEADZONE = 35          # percent
STICK_EXIT_MARGIN = 0.05       # leave a direction only below deadzone - 5 %
SECTOR_HYSTERESIS = 8.0        # degrees of extra tolerance around the held sector
TRIGGER_ON, TRIGGER_OFF = 0.12, 0.08   # ~30/255 (XInput threshold) with hysteresis
DEFAULT_SENSITIVITY = 50
MOUSE_DEADZONE = 0.12                  # ignore stick drift in mouse mode


def mouse_top_speed(sensitivity: int) -> float:
    """Pointer speed in px/s at full deflection: 1 → 180, 50 → 1650, 100 → 3150."""
    return 150.0 + max(1, min(100, int(sensitivity))) * 30.0
GP_PREFIX = 'gp:'


def default_controller() -> dict:
    return {
        'unmapped': 'forward',
        'left_stick': {'mode': 'pass', 'to': 'L', 'deadzone': DEFAULT_DEADZONE,
                       'sensitivity': DEFAULT_SENSITIVITY, 'actions': {}},
        'right_stick': {'mode': 'pass', 'to': 'R', 'deadzone': DEFAULT_DEADZONE,
                        'sensitivity': DEFAULT_SENSITIVITY, 'actions': {}},
        'buttons': {},
        'gyro': default_gyro(),
    }


def normalize_controller(raw) -> dict:
    cfg = default_controller()
    if not isinstance(raw, dict):
        return cfg
    if raw.get('unmapped') in ('forward', 'block'):
        cfg['unmapped'] = raw['unmapped']
    for stick in STICKS:
        src = raw.get(stick)
        if not isinstance(src, dict):
            continue
        dst = cfg[stick]
        if src.get('mode') in ('pass', 'dir8', 'dir4', 'mouse', 'off'):
            dst['mode'] = src['mode']
        if src.get('to') in ('L', 'R'):
            dst['to'] = src['to']
        try:
            dst['deadzone'] = max(10, min(90, int(src.get('deadzone', DEFAULT_DEADZONE))))
        except (TypeError, ValueError):
            pass
        try:
            dst['sensitivity'] = max(1, min(100, int(src.get('sensitivity', DEFAULT_SENSITIVITY))))
        except (TypeError, ValueError):
            pass
        actions = src.get('actions')
        if isinstance(actions, dict):
            dst['actions'] = {d: str(a) for d, a in actions.items()
                              if d in DIRECTIONS_8 and isinstance(a, str) and a.strip()}
    buttons = raw.get('buttons')
    if isinstance(buttons, dict):
        cfg['buttons'] = {k: str(v) for k, v in buttons.items()
                          if k in INPUT_LABELS and isinstance(v, str) and v.strip()}
    cfg['gyro'] = normalize_gyro(raw.get('gyro'))
    return cfg


def normalize_config(raw) -> dict:
    """Validated copy of a profile's gamepad_mapping value. Controllers are keyed by card
    position only: device keys from older builds (which carried the controller's serial /
    Bluetooth address) are moved onto positions (core.pad_bindings.to_positions)."""
    result = {'enabled': False, 'controllers': {}}
    if not isinstance(raw, dict):
        return result
    result['enabled'] = bool(raw.get('enabled', False))
    controllers = raw.get('controllers')
    if isinstance(controllers, dict):
        from core.pad_bindings import to_positions
        valid = {str(k): v for k, v in controllers.items() if valid_controller_key(k)}
        result['controllers'] = {k: normalize_controller(v) for k, v in to_positions(valid).items()}
    return result


def valid_controller_key(key) -> bool:
    """'1'..'6' (card position), or a device key from older builds ('054c:0ce6:<serial>',
    '045e:0b13#1', 'xinput-2') that normalize_config moves onto a position."""
    key = str(key)
    if key in ('1', '2', '3', '4', '5', '6'):
        return True
    return 0 < len(key) <= 96 and (':' in key or key.startswith('xinput-'))


def config_key(controllers: dict, device_key: str, position=None) -> str:
    """Which saved config drives a connected controller: the card it sits on; a controller
    without a card (more than MAX_SLOTS connected) keeps its device key (= defaults, forward all)."""
    return str(position) if position is not None else device_key


_DEFAULT = default_controller()   # unconfigured controllers: forward everything


def directions_for(mode: str) -> tuple:
    return DIRECTIONS_4 if mode == 'dir4' else DIRECTIONS_8


def split_target(action: str) -> tuple[set, set, str]:
    """'gp:A+gp:LT+space' -> ({'A'}, {'L'}, 'space')."""
    buttons, triggers, rest = set(), set(), []
    for part in (p.strip() for p in action.split('+')):
        if not part:
            continue
        if part.startswith(GP_PREFIX):
            label = part[len(GP_PREFIX):]
            if label in ('LT', 'RT'):
                triggers.add(label[0])
            else:
                buttons.add(label)
        else:
            rest.append(part)
    return buttons, triggers, '+'.join(rest)


@dataclass
class MapperOutput:
    buttons: set = field(default_factory=set)       # virtual-pad buttons held
    sticks: dict = field(default_factory=dict)      # {'L'|'R': (x, y)} owned sticks
    triggers: dict = field(default_factory=dict)    # {'L'|'R': 0..1} owned triggers
    actions: list = field(default_factory=list)     # [(action, 'p'|'r')] non-pad actions
    mouse: tuple = (0.0, 0.0)                       # pointer velocity px/s (screen: +x right, +y down)
    active: dict = field(default_factory=dict)      # {(slot, source): direction/label} for UI
    gyro: dict = field(default_factory=dict)        # {slot: engine.gyro.GyroOutput} for UI


class GamepadMapper:
    def __init__(self, config: dict):
        self.config = normalize_config(config)
        self._sector = {}         # (slot, stick) -> direction currently held
        self._trigger_down = {}   # (slot, 'LT'|'RT') -> bool
        self._held = {}           # source key -> non-pad action string being held
        self._gyro = {}           # slot -> GyroProcessor
        self._clock = time.monotonic
        self._last = None

    # ── geometry ──
    def stick_direction(self, key, x: float, y: float, stick_cfg: dict) -> str | None:
        """Direction held for a stick, with deadzone and sector hysteresis."""
        names = directions_for(stick_cfg['mode'])
        dead = stick_cfg['deadzone'] / 100.0
        magnitude = math.hypot(x, y)
        current = self._sector.get(key)
        if magnitude < (dead - STICK_EXIT_MARGIN if current else dead):
            self._sector.pop(key, None)
            return None
        angle = math.degrees(math.atan2(y, x)) % 360
        width = 360.0 / len(names)
        if current in names:
            centre = names.index(current) * width
            distance = abs((angle - centre + 180) % 360 - 180)
            if distance <= width / 2 + SECTOR_HYSTERESIS:
                return current
        direction = names[int(round(angle / width)) % len(names)]
        self._sector[key] = direction
        return direction

    def _trigger_pressed(self, key, value: float) -> bool:
        down = value >= (TRIGGER_OFF if self._trigger_down.get(key) else TRIGGER_ON)
        self._trigger_down[key] = down
        return down

    # ── frame ──
    def gyro_processor(self, slot) -> GyroProcessor:
        if slot not in self._gyro:
            self._gyro[slot] = GyroProcessor()
        return self._gyro[slot]

    def update(self, states: dict, motion: dict | None = None) -> MapperOutput:
        """states: {config key: PadState}; motion: {config key: (gyro, accel)} for controllers
        with a motion assist. Returns this frame's virtual state and action edges."""
        out = MapperOutput()
        sources = {}    # source key -> action string active this frame
        configured = self.config['controllers']
        now = self._clock()
        dt = 1 / 60 if self._last is None else min(0.05, max(0.0, now - self._last))
        self._last = now
        for slot in sorted(set(configured) | {k for k, s in states.items() if s and s.connected}):
            cfg = configured.get(slot) or _DEFAULT
            state = states.get(slot) or PadState()
            if not state.connected:
                continue
            gyro_cfg = cfg.get('gyro') or default_gyro()
            if gyro_active(gyro_cfg):
                processor = self.gyro_processor(slot)
                g = processor.step(gyro_cfg, (motion or {}).get(slot), state.buttons,
                                   {'LT': state.lt, 'RT': state.rt}, dt)
                out.gyro[slot] = g
                if g.consumed in ('LT', 'RT'):      # 生效键只管体感, 不再转发 / 映射
                    state = replace(state, **{g.consumed.lower(): 0.0})
                elif g.consumed:
                    state = replace(state, buttons=state.buttons - {g.consumed})
                if g.mouse != (0.0, 0.0):
                    vx, vy = out.mouse
                    out.mouse = (vx + g.mouse[0], vy + g.mouse[1])
                if g.stick is not None:
                    side, (x, y) = g.stick
                    old = out.sticks.get(side, (0.0, 0.0))
                    if math.hypot(x, y) >= math.hypot(*old):
                        out.sticks[side] = (x, y)
                for direction in g.directions:
                    action = gyro_cfg['actions'].get(direction, '')
                    if action:
                        sources[(slot, 'gyro', direction)] = action
            forward = cfg['unmapped'] == 'forward'
            for stick, (x, y) in (('left_stick', (state.lx, state.ly)),
                                  ('right_stick', (state.rx, state.ry))):
                stick_cfg = cfg[stick]
                mode = stick_cfg['mode']
                if mode == 'pass':
                    side = stick_cfg['to']
                    old = out.sticks.get(side, (0.0, 0.0))
                    if math.hypot(x, y) >= math.hypot(*old):
                        out.sticks[side] = (x, y)
                elif mode == 'mouse':
                    magnitude = math.hypot(x, y)
                    if magnitude > MOUSE_DEADZONE:
                        n = min(1.0, (magnitude - MOUSE_DEADZONE) / (1.0 - MOUSE_DEADZONE))
                        speed = mouse_top_speed(stick_cfg['sensitivity']) * n * n
                        vx, vy = out.mouse
                        out.mouse = (vx + speed * x / magnitude, vy - speed * y / magnitude)
                elif mode in ('dir8', 'dir4'):
                    direction = self.stick_direction((slot, stick), x, y, stick_cfg)
                    if direction:
                        out.active[(slot, stick)] = direction
                        action = stick_cfg['actions'].get(direction, '')
                        if action:
                            sources[(slot, stick, direction)] = action
            for label in INPUT_LABELS:
                if label in ('LT', 'RT'):
                    value = state.lt if label == 'LT' else state.rt
                    pressed = self._trigger_pressed((slot, label), value)
                else:
                    value = 1.0
                    pressed = label in state.buttons
                action = cfg['buttons'].get(label, '')
                if action:
                    if pressed:
                        sources[(slot, 'button', label)] = action
                        out.active[(slot, label)] = label
                elif forward:
                    if label in ('LT', 'RT'):
                        side = label[0]
                        out.triggers[side] = max(out.triggers.get(side, 0.0), value)
                    elif pressed:
                        out.buttons.add(label)
                if pressed and not action:
                    out.active[(slot, label)] = label
        for source, action in sources.items():
            buttons, triggers, rest = split_target(action)
            out.buttons |= buttons
            for side in triggers:
                out.triggers[side] = 1.0
            sources[source] = rest
        for source, rest in list(self._held.items()):
            if sources.get(source) != rest:
                out.actions.append((rest, 'r'))
                del self._held[source]
        for source, rest in sources.items():
            if rest and source not in self._held:
                out.actions.append((rest, 'p'))
                self._held[source] = rest
        return out

    def release_all(self) -> list:
        """Release edges for every held non-pad action (leaving run mode / switching)."""
        edges = [(rest, 'r') for rest in self._held.values()]
        self._held.clear()
        self._sector.clear()
        self._trigger_down.clear()
        return edges
