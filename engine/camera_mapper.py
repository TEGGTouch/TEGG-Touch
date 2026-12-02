"""
TEGG Touch - engine/camera_mapper.py
Camera Assist (摄像头辅助) mapping: per-hand snapshots from the add-on -> key edges,
pointer movement and a virtual left stick.

Pure logic (no Qt, no drivers, no camera) so every rule is unit-testable.

Per-profile config (profile key ``camera_assist``)::

    {
      "enabled": false,
      "mode": "combo" | "always",       # 复合操作 (default) / 一直响应
      "hands": {
        "left":  {"enabled": true, "role": "gestures",
                  "gestures": {"Closed_Fist": "space", "custom:<id>": "e", ...},
                  "disabled": ["Open_Palm", "custom:<id>", ...]},      # not recognised at all
        "right": {"role": "move", "output": "dir8" | "dir4" | "stick",
                  "actions": {"up": "w", "up_right": "w+d", ...},
                  "deadzone": 35, "range": 15,          # range: tenths of a palm size
                  "trigger": "stable", "mouse_idle_ms": 300}
      }
    }
    air_mouse hands also have "lift_center": true — opening the hand (lifting the mouse) for
    LIFT_CENTER_MS puts the pointer at the screen centre (action recenter:screen), once per lift —
    and finger actions (engine/finger_actions.py): "fingers": true, "tap_index": "mouse:left",
    "tap_middle": "mouse:right", "scroll": true, "scroll_speed": 50, "scroll_reverse": false.
    Open hand: the user's own recorded grip / open hand when chosen, otherwise the preset rule
    (fingers spread and thumb out, finger_actions.preset_open) — the add-on's reach-based flag
    can not tell a flat mouse grip from an open hand in an overhead view.

Camera, rotation, mirror, how the hands are told apart, the user's own grip / open
hand and the custom gesture library are global (core/camera_profile.py), set up once in
the calibration wizard (design doc §12).

Each hand can be switched off (enabled = false); a switched-off hand does nothing.
Mode (toolbar switch, per profile):
  - combo (复合操作, default): the real mouse comes first. While it moves, every role pauses
    and releases what it holds (gestures too); once it has been idle for mouse_idle_ms the
    camera takes over — the mouse for the interface, the hand when the mouse is let go.
  - always (一直响应): the camera ignores the real mouse (for people who do not use one).
Roles (agreed 2026-11-27, design doc §11 / §12.5):
  - gestures: a debounced hand shape holds its target while it lasts
    (start = press, end = release); in combo mode paused while the real mouse moves;
  - air_mouse: the hand gripping moves the pointer (relative, like a mouse); an open
    hand = mouse lifted, the pointer stays; paused while a real mouse moves. Grip /
    open use a default rule, or the user's own recorded grip and open hand when they
    choose to (every hand is different — design doc §12.5);
  - move: while the real mouse is idle, the hand's offset from a centre becomes
    8 / 4 directions (keys, default WASD) or the virtual left stick. The centre is
    taken once the mouse has been idle for mouse_idle_ms and the hand has settled: its palm stayed
    within SETTLE_RADIUS palms for SETTLE_MS (a shaking hand settles too); the centre is the mean
    position over that time. While the hand is inside the dead zone's inner part the centre slowly
    follows it (DRIFT_TAU_S), so a drifting hand never turns into a held key. A hand lost for less
    than LOST_KEEP_MS keeps its centre (keys released meanwhile). Every other hand pose and tilt
    counts as movement.
    Lifting the hand off the mouse (centre taken in the grip, grip held GRIP_MS, then the preset
    open rule) takes a new centre where the hand settles, once, so the lift itself is not a step;
    a tilted ready hand that briefly looks like the grip does not.
    The reset gesture, held RESET_HOLD_MS — fingers spread apart (finger_actions.fanned_open, so a
    flat ready hand is not a reset) — lets go of everything and forgets the centre; resting the
    hand again takes a new one. 自己录制 (engine/move_learn.py): the user's own grip / ready /
    reset recordings decide both the lift and the reset instead (move_models).
    Any real-mouse input releases everything and waits for a new centre.
Targets use the normal action syntax and are diffed per "+" part, so going from
"up" (w) to "up_right" (w+d) only presses d.
A snapshot older than STALE_MS (camera stalled) counts as no hand: everything is
released.
"""

from __future__ import annotations

import logging
import math
from collections import deque
from dataclasses import dataclass, field

from engine.finger_actions import FingerTracker, fanned_open, preset_open, scroll_step
from engine.finger_learn import REGRIP_MS, LearnedFingers, model_ok
from engine.gamepad_mapper import DIRECTIONS_8, GamepadMapper
from engine.move_learn import RESET_HOLD_MS, MovePoses
from engine.move_learn import model_ok as move_model_ok

log = logging.getLogger(__name__)

SLOTS = ('left', 'right')
ROLES = ('gestures', 'air_mouse', 'move')
OUTPUTS = ('dir8', 'dir4', 'stick')
TRIGGERS = ('stable',)     # 'stable_open' (output only while open) was dropped: open hand now resets the centre
SHAPES = ('Closed_Fist', 'Open_Palm', 'Pointing_Up', 'Thumb_Up', 'Thumb_Down', 'Victory', 'ILoveYou')
DEFAULT_MOVE_ACTIONS = {'up': 'w', 'up_right': 'w+d', 'right': 'd', 'down_right': 's+d',
                        'down': 's', 'down_left': 's+a', 'left': 'a', 'up_left': 'w+a'}
DEFAULT_GESTURES = {'Closed_Fist': 'space', 'Victory': 'e', 'Thumb_Up': 'f', 'Pointing_Up': 'r'}
STALE_MS = 500           # 识别画面这么久没更新（摄像头卡住 / 断开）就当作手不见了
SETTLE_MS = 200          # 移动：掌心在一个小圈里待这么久就记中心（手抖也算停稳）
SETTLE_RADIUS = 0.15     # ... 小圈半径（手掌宽）。录制里手静止时最多晃 0.08；匀速 1.5 手掌/秒以上的手不算停稳
STABLE_MS = SETTLE_MS    # (old name, tests)
DRIFT_TAU_S = 1.2        # 移动：手在死区内圈时，中心向手靠拢的时间常数（约 2-3 秒追上）
DRIFT_ZONE = 0.6         # ... 内圈 = 死区的这一部分（再往外是在推方向，中心不动）
LOST_KEEP_MS = 1000      # 移动：手短暂丢失这么久以内，中心保留
GRIP_MS = 400            # 移动：握鼠标姿势保持这么久后抬手，才在抬起后重新记中心
STICK_DEADZONE = 0.15    # stick 输出：中心附近这一段不动
AIR_DEADBAND = 0.0008    # 空气鼠标：每帧小于这个位移（画面高度）当作抖动
LIFT_CENTER_MS = 300     # 空气鼠标：张开手这么久才回中（握姿识别抖一下不算）
RECENTER = 'recenter:screen'


CUSTOM = 'custom:'


def gesture_key_ok(key) -> bool:
    return key in SHAPES or (isinstance(key, str) and key.startswith(CUSTOM) and 7 < len(key) <= 71)


def default_hand(slot: str) -> dict:
    hand = {'enabled': True, 'role': 'move', 'gestures': {}, 'disabled': [], 'output': 'dir8',
            'actions': dict(DEFAULT_MOVE_ACTIONS),
            'deadzone': 35, 'range': 15, 'trigger': 'stable', 'mouse_idle_ms': 300,
            'sensitivity': 50, 'accel': 40, 'lift_center': False,
            'fingers': True, 'tap_index': 'mouse:left', 'tap_middle': 'mouse:right',
            'scroll': True, 'scroll_speed': 50, 'scroll_reverse': False}
    if slot == 'left':
        hand.update(role='gestures', gestures=dict(DEFAULT_GESTURES))
    else:
        hand.update(role='move')
    return hand


MODES = ('combo', 'always')


def default_config() -> dict:
    return {'enabled': False, 'mode': 'combo', 'hands': {s: default_hand(s) for s in SLOTS}}


def _int(value, default, low, high):
    try:
        return max(low, min(high, int(value)))
    except (TypeError, ValueError):
        return default


def normalize_hand(raw, slot: str) -> dict:
    hand = default_hand(slot)
    if not isinstance(raw, dict):
        return hand
    if raw.get('role') in ROLES:
        hand['role'] = raw['role']
    elif raw.get('role') == 'off':                 # 旧配置: 「不用」改成关掉这只手
        hand['enabled'] = False
    if 'enabled' in raw:
        hand['enabled'] = bool(raw['enabled'])
    gestures = raw.get('gestures')
    if isinstance(gestures, dict):
        hand['gestures'] = {k: v.strip() for k, v in gestures.items()
                            if gesture_key_ok(k) and isinstance(v, str) and v.strip()}
    disabled = raw.get('disabled')
    if isinstance(disabled, list):
        hand['disabled'] = sorted({k for k in disabled if gesture_key_ok(k)})
    if raw.get('output') in OUTPUTS:
        hand['output'] = raw['output']
    actions = raw.get('actions')
    if isinstance(actions, dict):
        hand['actions'] = {d: a.strip() for d, a in actions.items()
                           if d in DIRECTIONS_8 and isinstance(a, str) and a.strip()}
    hand['deadzone'] = _int(raw.get('deadzone'), 35, 10, 90)
    hand['range'] = _int(raw.get('range'), 15, 5, 40)
    hand['trigger'] = 'stable'                       # older configs may still say 'stable_open'
    hand['mouse_idle_ms'] = _int(raw.get('mouse_idle_ms'), 300, 100, 2000)
    hand['sensitivity'] = _int(raw.get('sensitivity'), 50, 1, 100)
    hand['accel'] = _int(raw.get('accel'), 40, 0, 100)
    hand['lift_center'] = bool(raw.get('lift_center', False))
    hand['fingers'] = bool(raw.get('fingers', True))           # 启用点击和滚动: on by default
    for key in ('tap_index', 'tap_middle'):
        if isinstance(raw.get(key), str):
            hand[key] = raw[key].strip()
    hand['scroll'] = bool(raw.get('scroll', True))
    hand['scroll_speed'] = _int(raw.get('scroll_speed'), 50, 1, 100)
    hand['scroll_reverse'] = bool(raw.get('scroll_reverse', False))
    return hand


def normalize_config(raw) -> dict:
    cfg = default_config()
    if not isinstance(raw, dict):
        return cfg
    cfg['enabled'] = bool(raw.get('enabled', False))
    cfg['mode'] = raw.get('mode') if raw.get('mode') in MODES else 'combo'
    hands = raw.get('hands')
    if isinstance(hands, dict):
        cfg['hands'] = {s: normalize_hand(hands.get(s), s) for s in SLOTS}
    return cfg


def uses_gamepad(raw) -> bool:
    """True when an enabled config drives the virtual pad (stick output or gp: targets)."""
    cfg = normalize_config(raw)
    if not cfg['enabled']:
        return False
    for hand in cfg['hands'].values():
        if not hand['enabled']:
            continue
        if hand['role'] == 'move':
            if hand['output'] == 'stick':
                return True
            targets = hand['actions'].values()
        elif hand['role'] == 'gestures':
            targets = [v for k, v in hand['gestures'].items() if k not in hand['disabled']]
        else:
            continue
        if any(p.strip().startswith('gp:') for t in targets for p in t.split('+')):
            return True
    return False


def air_mouse_gain(sensitivity: int, screen_height: int) -> float:
    """Pointer pixels per image height of hand travel. 1 → 0.55 x, 50 → 1.75 x the screen (as before);
    above 50 it grows geometrically to 9 x at 100 (75 ≈ 4 x) — hands move little under the camera."""
    s = max(1, min(100, sensitivity))
    if s <= 50:
        return screen_height * (0.5 + 2.5 * s / 100.0)
    return screen_height * 1.75 * (9.0 / 1.75) ** ((s - 50) / 50.0)


@dataclass
class CameraOutput:
    edges: list = field(default_factory=list)       # [(action part, 'p'|'r')]
    mouse: tuple = (0.0, 0.0)                       # pointer movement this update, px
    stick: tuple | None = None                      # virtual left stick (x, y), y up; None = not driven
    events: list = field(default_factory=list)      # finger actions this update, for previews: 'tap:index', 'wheel:+2'
    status: dict = field(default_factory=dict)      # slot -> {'role', 'state', 'direction', 'action', 'vector'}


class _MoveState:
    def __init__(self):
        self.reset()

    def reset(self):
        self.state = 'paused'
        self.center = None
        self.size = 0.0
        self.stable_since = None
        self.vector = None          # hand offset from the centre, unit circle (for previews)
        self.grip_since = None      # mouse grip (not lifted) since (ms)
        self.center_on_mouse = False  # the centre was taken with the hand on the mouse (grip)
        self.fanned = False         # fingers spread apart (preset reset rule), with hysteresis
        self.pose = 'ready'         # 自己录制: the last frame's grip / ready / reset
        self.reset_since = None     # reset gesture seen since (ms)
        self.recent = deque()       # (t_ms, x, y) while settling
        self.lost_since = None      # hand not seen since (ms), centre kept meanwhile
        self.last_t = None          # last frame used (ms)


class CameraMapper:
    def __init__(self, config: dict, screen_height: int = 1080, finger_models: dict | None = None,
                 move_models: dict | None = None):
        """finger_models: slot -> the user's own recorded finger-action model (core.camera_profile
        finger_model), or None / missing for the preset. move_models: slot -> the user's own move
        poses model (engine/move_learn.py), or None / missing for the preset rules."""
        self.config = normalize_config(config)
        self.screen_height = screen_height
        self._held = {}                        # action part -> count of sources holding it
        self._sources = {}                     # source -> set of parts
        self._move = {s: _MoveState() for s in SLOTS}
        self._air_last = {s: None for s in SLOTS}     # (t_ms, x, y) last palm, height units
        self._lift = {s: [None, False] for s in SLOTS}  # [open since (ms), already recentred this lift]
        self._recenter_now = {s: False for s in SLOTS}
        self._open = {s: False for s in SLOTS}        # open hand (lifted mouse), with hysteresis
        # per hand: a model (自己录制), None (预设) or False (自己录制 chosen but nothing recorded: off)
        models = finger_models or {}
        self._fingers = {s: (LearnedFingers(models[s]) if model_ok(models.get(s))
                             else None if models.get(s) is False else FingerTracker()) for s in SLOTS}
        moves = move_models or {}
        self._move_poses = {s: MovePoses(moves[s]) if move_model_ok(moves.get(s)) else None for s in SLOTS}
        self._was_open = {s: False for s in SLOTS}
        self._still = {s: False for s in SLOTS}       # finger actions hold the pointer still
        self._last_seq = None
        self._directions = GamepadMapper({})   # reuse the stick sector / hysteresis rules

    # ── helpers ──
    @staticmethod
    def _present(hand, now_ms: float) -> bool:
        return bool(hand is not None and hand.present and now_ms - hand.t_ms <= STALE_MS)

    def is_open(self, slot) -> bool:
        return self._open[slot]

    def _judge_open(self, slot, hand, present, new_frame):
        if not present:
            self._open[slot] = False
        elif hand.own_pose or len(hand.sample or ()) < 63:
            self._open[slot] = bool(hand.open)          # the user's own grip / open hand (or no landmarks)
        elif new_frame:
            self._open[slot] = preset_open(hand.sample, self._open[slot])
        return self._open[slot]

    def _finger_step(self, slot, cfg, hand, usable, new_frame, aspect, clicks, out):
        """Taps → clicks, two lifted fingers + hand travel → wheel notches (air mouse only)."""
        tracker = self._fingers[slot]
        if tracker is None:                              # 自己录制 but not recorded yet
            self._still[slot] = False
            return False
        if not usable:
            tracker.reset()
            self._still[slot] = False
            self._was_open[slot] = self._open[slot]
            return False
        if self._was_open[slot]:                         # the lifted mouse was just put down: not a click
            self._was_open[slot] = False
            tracker.reset()
            tracker.cool_until = hand.t_ms + REGRIP_MS
        if new_frame:
            result = tracker.update(hand.t_ms, hand.sample, hand.palm, hand.palm_size, aspect,
                                    cfg['scroll'], scroll_step(cfg['scroll_speed']))
            self._still[slot] = result.freeze
            for finger in result.taps:
                action = cfg['tap_' + finger]
                if action:
                    clicks.append((action, 'c'))
                out.events.append(f'tap:{finger}')
            if result.wheel:
                notches = -result.wheel if cfg['scroll_reverse'] else result.wheel
                part = 'mouse:wheelup' if notches > 0 else 'mouse:wheeldown'
                clicks.extend([(part, 'c')] * min(5, abs(notches)))
                out.events.append(f'wheel:{notches:+d}')
        return tracker.scrolling

    def _set_source(self, source, action: str):
        parts = {p.strip() for p in action.split('+') if p.strip()} if action else set()
        self._sources[source] = parts

    def _diff(self, out: CameraOutput):
        wanted = {}
        for parts in self._sources.values():
            for part in parts:
                wanted[part] = wanted.get(part, 0) + 1
        for part in [p for p in self._held if p not in wanted]:
            out.edges.append((part, 'r'))
            del self._held[part]
        for part in wanted:
            if part not in self._held:
                out.edges.append((part, 'p'))
            self._held[part] = wanted[part]

    # ── frame ──
    def update(self, snapshot, now: float, last_physical: float, aspect: float = 4 / 3) -> CameraOutput:
        """snapshot: add-on HandsSnapshot (or None); now / last_physical: time.monotonic() seconds."""
        out = CameraOutput()
        now_ms = now * 1000.0
        hands = getattr(snapshot, 'hands', None) or {}
        if snapshot is not None and snapshot.width and snapshot.height:
            aspect = snapshot.width / snapshot.height
        new_frame = snapshot is not None and snapshot.seq != self._last_seq
        if snapshot is not None:
            self._last_seq = snapshot.seq
        mx = my = 0.0
        clicks = []                                     # finger actions: one-shot clicks / wheel notches
        for slot in SLOTS:
            cfg = self.config['hands'][slot]
            hand = hands.get(slot)
            present = self._present(hand, now_ms)
            role = cfg['role'] if cfg['enabled'] else 'off'
            status = {'role': role, 'state': 'off' if role == 'off' else ('ready' if present else 'no-hand'),
                      'direction': None, 'action': '', 'vector': None}
            combo = self.config.get('mode', 'combo') == 'combo'
            mouse_busy = combo and now - last_physical < cfg['mouse_idle_ms'] / 1000.0
            opened = self._judge_open(slot, hand, present, new_frame)
            if role == 'gestures':
                action = (cfg['gestures'].get(hand.shape, '')
                          if present and hand.shape and hand.shape not in cfg['disabled'] else '')
                if mouse_busy:
                    action = ''                     # 复合操作: 真鼠标在用, 手势不出键
                self._set_source((slot, 'gesture'), action)
                if present and mouse_busy:
                    status.update(state='mouse')
                elif present and hand.shape:
                    status.update(state='active', direction=hand.shape, action=action)
            else:
                self._set_source((slot, 'gesture'), '')
            if role == 'air_mouse':
                usable = cfg['fingers'] and present and not mouse_busy and not opened
                scrolling = self._finger_step(slot, cfg, hand, usable, new_frame, aspect, clicks, out)
                dx, dy, state = self._air_mouse(slot, cfg, hand, present, mouse_busy, new_frame, aspect, opened)
                if scrolling or self._still[slot]:
                    dx = dy = 0.0
                    self._air_last[slot] = None             # 不攒位移, 停下后从新位置继续
                    state = 'scroll' if scrolling else state
                mx, my = mx + dx, my + dy
                status['state'] = state
                self._lift_step(slot, cfg, state, now_ms)
            else:
                self._air_last[slot] = None
                self._lift[slot] = [None, False]
                if self._fingers[slot] is not None:
                    self._fingers[slot].reset()
                self._still[slot] = False
            # one update with recenter:screen held, released the next: a single press / release pair
            self._set_source((slot, 'lift'), RECENTER if self._recenter_now[slot] else '')
            self._recenter_now[slot] = False
            if role == 'move':
                reset, lifted = self._move_pose(slot, hand, present, new_frame, opened)
                state, direction, action, stick = self._move_step(slot, cfg, hand, present, mouse_busy, aspect,
                                                                  reset, lifted=lifted, now_ms=now_ms)
                status.update(state=state, direction=direction, action=action, vector=self._move[slot].vector)
                if stick is not None:
                    old = out.stick or (0.0, 0.0)
                    if math.hypot(*stick) >= math.hypot(*old):
                        out.stick = stick
            else:
                self._move[slot].reset()
                self._set_source((slot, 'move'), '')
            out.status[slot] = status
        self._diff(out)
        out.edges.extend(clicks)
        out.mouse = (mx, my)
        return out

    def _lift_step(self, slot, cfg, state, now_ms):
        """张开手时回中: open for LIFT_CENTER_MS → pointer to the screen centre, once per lift."""
        lift = self._lift[slot]
        if state != 'lifted' or not cfg['lift_center']:
            self._lift[slot] = [None, False]
            return
        if lift[0] is None:
            lift[0] = now_ms
        if not lift[1] and now_ms - lift[0] >= LIFT_CENTER_MS:
            lift[1] = True
            self._recenter_now[slot] = True

    def _air_mouse(self, slot, cfg, hand, present, mouse_busy, new_frame, aspect, opened=None):
        if not present:
            self._air_last[slot] = None
            return 0.0, 0.0, 'no-hand'
        if mouse_busy:
            self._air_last[slot] = None
            return 0.0, 0.0, 'mouse'
        if hand.open if opened is None else opened:
            self._air_last[slot] = None            # 张开手 = 拿起鼠标
            return 0.0, 0.0, 'lifted'
        x, y = hand.palm[0] * aspect, hand.palm[1]
        last = self._air_last[slot]
        if not new_frame and last is not None:
            return 0.0, 0.0, 'active'
        self._air_last[slot] = (hand.t_ms, x, y)
        if last is None or hand.t_ms <= last[0]:
            return 0.0, 0.0, 'active'
        dx, dy = x - last[1], y - last[2]
        distance = math.hypot(dx, dy)
        if distance < AIR_DEADBAND:
            self._air_last[slot] = last            # 抖动：不动，也不挪参考点
            return 0.0, 0.0, 'active'
        speed = distance / ((hand.t_ms - last[0]) / 1000.0)     # 画面高度 / 秒
        gain = air_mouse_gain(cfg['sensitivity'], self.screen_height)
        gain *= 1.0 + cfg['accel'] / 100.0 * min(2.0, speed / 0.5)
        return dx * gain, dy * gain, 'active'

    def _move_pose(self, slot, hand, present, new_frame, opened) -> tuple[bool, bool]:
        """(reset, lifted) for move mode. reset = the reset gesture held RESET_HOLD_MS; lifted = the
        hand is off the mouse. 自己录制: the user's own model says grip / ready / reset; preset: fingers
        spread apart (fanned_open) for the reset, the open-hand rule (opened) for lifted."""
        st = self._move[slot]
        if not present:
            st.fanned, st.reset_since, st.pose = False, None, 'ready'
            return False, False
        poses = self._move_poses[slot]
        has_sample = len(hand.sample or ()) >= 63
        if poses is not None and has_sample:
            if new_frame:
                st.pose = poses.classify(hand.sample)
            raw, lifted = st.pose == 'reset', st.pose != 'grip'
        elif has_sample:
            if new_frame:
                st.fanned = fanned_open(hand.sample, st.fanned)
            raw, lifted = st.fanned, bool(opened)
        else:
            raw, lifted = bool(hand.open), bool(opened)
        if not raw:
            st.reset_since = None
            return False, lifted
        if st.reset_since is None:
            st.reset_since = hand.t_ms
        return hand.t_ms - st.reset_since >= RESET_HOLD_MS, lifted

    def _drop_centre(self, slot, reason, state='paused'):
        """Forget the centre (keys let go); the reset gesture's own timer goes on. Logged with the reason
        (diagnostics: why a centre was lost)."""
        st = self._move[slot]
        if st.center is not None:
            log.info('摄像头辅助 移动[%s]: 中心清掉 (%s)', slot, reason)
        keep = st.fanned, st.reset_since, st.pose
        st.reset()
        st.state = state
        st.fanned, st.reset_since, st.pose = keep
        self._set_source((slot, 'move'), '')
        self._directions._sector.pop((slot, 'move'), None)

    def _move_step(self, slot, cfg, hand, present, mouse_busy, aspect, reset=None, lifted=False, now_ms=None):
        st = self._move[slot]
        source = (slot, 'move')
        if mouse_busy:
            self._drop_centre(slot, '真鼠标在动' if present else '真鼠标在动, 没看到手')
            return ('mouse' if present else 'no-hand'), None, '', None
        if not present:
            now_ms = hand.t_ms if now_ms is None and hand is not None else (now_ms or 0.0)
            if st.center is not None:                    # briefly lost: keep the centre, let go of the keys
                if st.lost_since is None:
                    st.lost_since = now_ms
                if now_ms - st.lost_since < LOST_KEEP_MS:
                    self._set_source(source, '')
                    self._directions._sector.pop((slot, 'move'), None)
                    st.recent.clear()
                    return 'no-hand', None, '', None
            self._drop_centre(slot, f'没看到手超过 {LOST_KEEP_MS / 1000:.0f} 秒')
            return 'no-hand', None, '', None
        st.lost_since = None
        if hand.open if reset is None else reset:
            # 重置手势 (preset: fingers spread; or the user's own recorded one): let go of everything and forget
            # the centre; the next rest takes a new one where the hand is put down again
            self._drop_centre(slot, '重置手势', 'reset')
            return 'reset', None, '', None
        # lifted off the mouse (grip held GRIP_MS, then the preset open rule): the hand rises and shifts,
        # so that is not a step — drop the centre and take a new one where the hand settles
        if not lifted:
            if st.grip_since is None:
                st.grip_since = hand.t_ms
        elif st.grip_since is not None:
            if hand.t_ms - st.grip_since >= GRIP_MS and st.state == 'active' and st.center_on_mouse:
                log.info('摄像头辅助 移动[%s]: 抬手, 重新记中心', slot)
                st.state, st.center, st.stable_since = 'arming', None, None
                st.center_on_mouse = False
                st.recent.clear()
                self._directions._sector.pop((slot, 'move'), None)
            st.grip_since = None
        x, y = hand.palm[0] * aspect, hand.palm[1]
        fresh = hand.t_ms != st.last_t
        dt = (hand.t_ms - st.last_t) / 1000.0 if fresh and st.last_t is not None else 0.0
        st.last_t = hand.t_ms
        if st.state != 'active':
            # settled = the palm stayed in a small circle for SETTLE_MS (a shaking hand too); centre = its mean
            if fresh:
                st.recent.append((hand.t_ms, x, y))
                while st.recent and hand.t_ms - st.recent[0][0] > SETTLE_MS:
                    st.recent.popleft()
            size = hand.palm_size or 0.1
            if st.recent and hand.t_ms - st.recent[0][0] >= SETTLE_MS * 0.75:
                cx = sum(p[1] for p in st.recent) / len(st.recent)
                cy = sum(p[2] for p in st.recent) / len(st.recent)
                if all(math.hypot(p[1] - cx, p[2] - cy) <= SETTLE_RADIUS * size for p in st.recent):
                    st.state, st.center, st.size = 'active', (cx, cy), size
                    st.center_on_mouse = not lifted
                    st.recent.clear()
            if st.state != 'active':
                st.state = 'arming'
                self._set_source(source, '')
                return 'arming', None, '', None
        span = st.size * cfg['range'] / 10.0
        sx = (x - st.center[0]) / span
        sy = -(y - st.center[1]) / span                 # 画面向上 = 向前 = 摇杆 y 正
        magnitude = math.hypot(sx, sy)
        inner = (STICK_DEADZONE if cfg['output'] == 'stick' else cfg['deadzone'] / 100.0) * DRIFT_ZONE
        if dt > 0 and magnitude < inner:                # near the centre: it slowly follows the hand
            k = 1.0 - math.exp(-min(dt, 0.2) / DRIFT_TAU_S)
            st.center = (st.center[0] + (x - st.center[0]) * k, st.center[1] + (y - st.center[1]) * k)
        if magnitude > 1.0:
            sx, sy = sx / magnitude, sy / magnitude
        st.vector = (sx, sy)
        if cfg['output'] == 'stick':
            self._set_source(source, '')
            m = math.hypot(sx, sy)
            if m < STICK_DEADZONE:
                return 'active', None, '', (0.0, 0.0)
            scale = (m - STICK_DEADZONE) / (1.0 - STICK_DEADZONE) / m
            return 'active', None, '', (sx * scale, sy * scale)
        direction = self._directions.stick_direction(
            (slot, 'move'), sx, sy, {'mode': cfg['output'], 'deadzone': cfg['deadzone']})
        action = cfg['actions'].get(direction, '') if direction else ''
        self._set_source(source, action)
        return 'active', direction, action, None

    def release_all(self) -> list:
        edges = [(part, 'r') for part in self._held]
        self._held.clear()
        self._sources.clear()
        for st in self._move.values():
            st.reset()
        self._air_last = {s: None for s in SLOTS}
        self._directions = GamepadMapper({})
        return edges
