"""
TEGG Touch - engine/gamepad_assist_runtime.py
Run-mode glue for Gamepad Assist: read physical pads, map, drive the virtual pad.

Lifecycle (owned by RunController, 2026-12-02: always on while the profile enables it):
  start()  — only in run mode, only when the profile enables it and both drivers
             are ready: hide the physical controllers with a crash-safe HidHide
             session FIRST, then plug / recognise our own virtual pad (a game sees it
             arrive after the real one is gone and pairs with it);
  tick()   — every controller frame: read every controller (core.pads: SDL3, or
             XInput as fallback), map, apply, return action edges. When a hidden
             controller comes back (Bluetooth pad switched off and on, re-plugged
             cable) the virtual pad is re-plugged too, so the game pairs with it again;
  stop()   — release everything we hold and undo the HidHide session.
Modes: 'map' in run mode (the profile's mapping), 'pass' in edit mode (forward every
input unchanged). Switching modes never hides, unhides or re-plugs anything: games
only re-pair controllers on real plug / unplug events, so toggling HidHide at every
run-mode switch left them paired to a pad that no longer answered (Neyasnoe, Xbox BLE,
2026-12-02). If TEGG dies while hiding, core.hidhide_watchdog restores the controllers.
"""

from __future__ import annotations

import logging
import sys
import time

from core import pads
from engine.gamepad_mapper import GamepadMapper, MapperOutput, config_key, normalize_config

log = logging.getLogger(__name__)

PASS_THROUGH = {'enabled': True, 'controllers': {}}     # every controller: forward everything


class GamepadAssistRuntime:
    def __init__(self, config: dict, engine, hide=True):
        """engine: the virtual pad engine, or a callable returning it (called in start()
        after hiding, so the virtual pad is plugged only once the real ones are hidden)."""
        self.config = normalize_config(config)
        self._engine_source = engine
        self.engine = None if callable(engine) else engine
        self.mapper = GamepadMapper(self.config)
        self.mode = 'map'
        self.hidden_at = None             # time.time() when hiding began (replug hint)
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
        self._known_pads = None           # physical device keys seen last frame (None = first frame)
        self._last_probe = 0.0
        self.virtual_replugs = 0

    @staticmethod
    def wanted(config: dict) -> bool:
        return normalize_config(config)['enabled']

    def start(self) -> tuple[bool, str]:
        if self._engine_source is None:
            return False, 'virtual pad unavailable'
        self._reader = pads.reader()
        # 先隐藏真手柄, 再插虚拟手柄: 游戏看到的是「真手柄没了, 来了个新手柄」, 会配对到
        # 虚拟手柄上; 反过来 (虚拟手柄先在) 游戏常常继续认着真手柄 (2026-12-02 实测)
        if self._hide:
            from core import hidhide
            # 连同此刻没连着的手柄一起隐藏: 常驻接管期间它开机 / 插上时游戏也看不到
            devices = [d['deviceInstancePath'] for d in hidhide.gaming_devices(include_absent=True)]
            ok, message = hidhide.begin_session([sys.executable], devices)
            if not ok:
                return False, message
            self.hidden = True
            self.hidden_count = len(devices)
            self.hidden_at = time.time()
        if callable(self._engine_source):
            self.engine = self._engine_source()
        if self.engine is None:
            self._unhide()
            return False, 'virtual pad unavailable'
        self.virtual_key = self.engine.probe_virtual_key()
        if self.virtual_key is None:
            # 认不出自己的虚拟手柄就不能读取: 否则会把自己的输出再读回来形成回环
            self._unhide()
            return False, 'virtual pad not found'
        log.info("Gamepad Assist running (%s, virtual pad %s, %d controller config(s))",
                 getattr(self._reader, 'backend', '?'), self.virtual_key, len(self.config['controllers']))
        return True, ''

    def read_states(self) -> dict:
        """{config key: PadState} for every physical controller (never our virtual pad)."""
        if self.virtual_key is None and not self._retry_probe():
            return {}              # own pad not recognised: reading would feed it back to itself
        raw = (self._reader or pads.reader()).poll()
        raw.pop(self.virtual_key, None)
        if self._pad_came_back(set(raw)):
            if self.virtual_key is None:
                return {}
            raw = (self._reader or pads.reader()).poll()
            raw.pop(self.virtual_key, None)
        self._known_pads = set(raw)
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

    # ── 模式 / 配置切换: 不碰隐藏, 不插拔 ──
    def _swap_mapper(self, mapper) -> list:
        """Release what the old mapper holds (returned as action edges for the caller to
        dispatch) and clear the virtual pad's assist share; the next tick sends fresh state."""
        edges = self.mapper.release_all()
        if self.engine is not None:
            try:
                self.apply(MapperOutput())
            except Exception:
                log.exception("Releasing virtual pad state failed")
        self.mapper = mapper
        return edges

    def set_mode(self, mode: str) -> list:
        """'map' (run mode: the profile's mapping) or 'pass' (edit mode: forward everything)."""
        mode = 'pass' if mode == 'pass' else 'map'
        if mode == self.mode:
            return []
        self.mode = mode
        return self._swap_mapper(GamepadMapper(normalize_config(PASS_THROUGH) if mode == 'pass' else self.config))

    def set_config(self, config: dict) -> list:
        """The profile's mapping changed (saved in the dialog, profile switched)."""
        self.config = normalize_config(config)
        return self._swap_mapper(GamepadMapper(normalize_config(PASS_THROUGH) if self.mode == 'pass' else self.config))

    def release(self) -> list:
        """Let go of everything held right now, keep running (profile switch in progress)."""
        return self.set_config(self.config)

    def tick(self, states: dict | None = None, motion: dict | None = None) -> list:
        if states is None:
            states = self.read_states()
            motion = self.read_motion() if self.mode == 'map' else None
        out = self.mapper.update(states, motion)
        if self.engine is not None:
            self.apply(out)
        self.move_pointer(out.mouse)
        return out.actions

    def _pad_came_back(self, keys: set) -> bool:
        """A controller appeared while we hide them (Bluetooth pad switched off and on,
        cable re-plugged): re-plug the virtual pad so the game pairs with it again — a game
        that lost its real pad keeps waiting for it instead of moving to a virtual pad that
        was already there. Blocks for the re-plug + probe (well under a second normally)."""
        if not self.hidden or self._known_pads is None or not (keys - self._known_pads):
            return False
        self._hide_newcomers()
        replug = getattr(self.engine, 'replug', None)
        if replug is None:
            return False
        log.info("Controller came back (%s): re-plugging the virtual pad", sorted(keys - self._known_pads))
        if not replug():
            return False
        self.virtual_replugs += 1
        self.virtual_key = self.engine.probe_virtual_key()
        self._last_probe = time.monotonic()
        if self.virtual_key is None:
            log.warning("Virtual pad not found after re-plug; reading paused until it is")
        return True

    def _hide_newcomers(self):
        """A controller Windows had never seen before hiding began is not on the list yet."""
        try:
            from core import hidhide
            added = hidhide.hide_more([d['deviceInstancePath'] for d in hidhide.gaming_devices()])
            self.hidden_count += added
        except Exception:
            log.exception("Hiding a newly connected controller failed")

    def _retry_probe(self) -> bool:
        """After a failed re-probe, look for our virtual pad again every few seconds."""
        now = time.monotonic()
        if now - self._last_probe < 3.0:
            return False
        self._last_probe = now
        self.virtual_key = self.engine.probe_virtual_key(timeout=0.5)
        if self.virtual_key is not None:
            self._known_pads = None        # start over: everything seen now is the baseline
        return self.virtual_key is not None

    def _unhide(self):
        if self.hidden:
            from core import hidhide
            hidhide.end_session()
            self.hidden = False

    def stop(self) -> list:
        edges = self.mapper.release_all()
        if self.engine is not None:
            try:
                self.apply(MapperOutput())
            except Exception:
                log.exception("Releasing virtual pad state failed")
        self._unhide()
        return edges
