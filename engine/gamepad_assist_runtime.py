"""
TEGG Touch - engine/gamepad_assist_runtime.py
Run-mode glue for Gamepad Assist: read physical pads, map, drive the virtual pad.

Lifecycle (owned by RunController):
  start()  — only in run mode, only when the profile enables it and both drivers
             are ready: recognise our own virtual pad, hide the physical
             controllers with a crash-safe HidHide session, build the mapper;
  tick()   — every controller frame: read every controller (core.pads: SDL3, or
             XInput as fallback), map, apply, return action edges;
  stop()   — release everything we hold and undo the HidHide session.
Physical controllers are therefore hidden only while running (edit mode leaves
them visible), which keeps the failure window as small as possible.
"""

from __future__ import annotations

import logging
import sys
import time

from core import pads
from engine.gamepad_mapper import GamepadMapper, config_key, normalize_config

log = logging.getLogger(__name__)


class GamepadAssistRuntime:
    def __init__(self, config: dict, engine, hide=True):
        self.config = normalize_config(config)
        self.engine = engine
        self.mapper = GamepadMapper(self.config)
        self.virtual_key = None
        self.board = pads.SlotBoard()     # same card positions as the 手柄设置 dialog
        self._reader = None
        self._devices = {}                # config key -> device key (this frame)
        self._motion_on = set()           # device keys whose gyro we switched on
        self.hidden = False
        self.hidden_count = 0             # physical controllers hidden by this run
        self._hide = hide
        self._buttons = set()
        self._sticks = set()
        self._triggers = set()
        self._clock = time.monotonic
        self._last_tick = None
        self._mouse_rest = [0.0, 0.0]     # sub-pixel remainder, keeps slow movement smooth

    @staticmethod
    def wanted(config: dict) -> bool:
        return normalize_config(config)['enabled']

    def start(self) -> tuple[bool, str]:
        if self.engine is None:
            return False, 'virtual pad unavailable'
        self._reader = pads.reader()
        self.virtual_key = self.engine.probe_virtual_key()
        if self.virtual_key is None:
            # 认不出自己的虚拟手柄就不能读取: 否则会把自己的输出再读回来形成回环
            return False, 'virtual pad not found'
        if self._hide:
            from core import hidhide
            devices = [d['deviceInstancePath'] for d in hidhide.gaming_devices()]
            ok, message = hidhide.begin_session([sys.executable], devices)
            if not ok:
                return False, message
            self.hidden = True
            self.hidden_count = len(devices)
        log.info("Gamepad Assist running (%s, virtual pad %s, %d controller config(s))",
                 getattr(self._reader, 'backend', '?'), self.virtual_key, len(self.config['controllers']))
        return True, ''

    def read_states(self) -> dict:
        """{config key: PadState} for every physical controller (never our virtual pad)."""
        raw = (self._reader or pads.reader()).poll()
        raw.pop(self.virtual_key, None)
        self.board.update(list(raw))
        controllers = self.config['controllers']
        states = {}
        self._devices = {}
        for key, state in raw.items():
            cfg_key = config_key(controllers, key, self.board.position_of(key))
            states[cfg_key] = state
            self._devices[cfg_key] = key
        return states

    def read_motion(self) -> dict:
        """{config key: (gyro, accel)} for controllers whose config uses a motion assist."""
        reader = self._reader or pads.reader()
        motion = {}
        for cfg_key, device in self._devices.items():
            cfg = self.config['controllers'].get(cfg_key)
            from engine.gyro import gyro_active
            if not cfg or not gyro_active(cfg['gyro']):
                continue
            if device not in self._motion_on and reader.set_motion(device, True):
                self._motion_on.add(device)       # PS 手柄此时才切到增强报告
            data = reader.motion(device)
            if data is not None:
                motion[cfg_key] = data
        return motion

    def apply(self, out):
        engine = self.engine
        # 以 'assist' 来源写入: 与屏幕上鼠标驱动的手柄控件在引擎里合并, 互不覆盖
        src = 'assist'
        for label in out.buttons - self._buttons:
            engine.press_button(label, source=src)
        for label in self._buttons - out.buttons:
            engine.release_button(label, source=src)
        self._buttons = set(out.buttons)
        for side in self._sticks - set(out.sticks):
            engine.set_stick(side, 0.0, 0.0, source=src)
        for side, (x, y) in out.sticks.items():
            engine.set_stick(side, x, y, source=src)
        self._sticks = set(out.sticks)
        for side in self._triggers - set(out.triggers):
            engine.set_trigger(side, 0.0, source=src)
        for side, value in out.triggers.items():
            engine.set_trigger(side, value, source=src)
        self._triggers = set(out.triggers)
        engine.flush()

    def move_pointer(self, velocity):
        """Turn px/s into whole-pixel relative moves using the real time between ticks."""
        now = self._clock()
        dt = 0.0 if self._last_tick is None else min(0.05, max(0.0, now - self._last_tick))
        self._last_tick = now
        vx, vy = velocity
        if not vx and not vy:
            self._mouse_rest = [0.0, 0.0]
            return
        self._mouse_rest[0] += vx * dt
        self._mouse_rest[1] += vy * dt
        dx, dy = int(self._mouse_rest[0]), int(self._mouse_rest[1])
        self._mouse_rest[0] -= dx
        self._mouse_rest[1] -= dy
        if dx or dy:
            from core.input_engine import mouse_move
            mouse_move(dx, dy)

    def tick(self, states: dict | None = None, motion: dict | None = None) -> list:
        if states is None:
            states = self.read_states()
            motion = self.read_motion()
        out = self.mapper.update(states, motion)
        if self.engine is not None:
            self.apply(out)
        self.move_pointer(out.mouse)
        return out.actions

    def stop(self) -> list:
        edges = self.mapper.release_all()
        if self.engine is not None:
            from engine.gamepad_mapper import MapperOutput
            try:
                self.apply(MapperOutput())
            except Exception:
                log.exception("Releasing virtual pad state failed")
        if self.hidden:
            from core import hidhide
            hidhide.end_session()
            self.hidden = False
        return edges
