"""
TEGG Touch - engine/camera_assist_runtime.py
Run-mode glue for Camera Assist (摄像头辅助): camera -> add-on worker -> mapper -> input.

Lifecycle (owned by RunController, GUI thread):
  start()        — only in run mode, only when the profile enables it and the add-on
                   is installed: load the add-on, open the camera, start recognition;
  tick()         — every input tick: map the newest hand snapshot, move the pointer
                   (spread over the ticks between camera frames, so it stays smooth at
                   15-30 fps), drive the virtual left stick, return key edges;
  reconfigure()  — profile switch: keep the camera running, swap the mapping;
  stop()         — release everything, close the camera and the worker.
The physical-mouse monitor is the Raw Input reader the cursor already runs
(core.cursor_input); when none is alive we start one for ourselves.
"""

from __future__ import annotations

import logging
import time

from engine.camera_mapper import CameraMapper, CameraOutput, normalize_config

log = logging.getLogger(__name__)

ADDON_ID = 'video-assist'
STICK_SOURCE = 'camera'


class CameraAssistRuntime:
    def __init__(self, config: dict, engine=None, screen_height: int = 1080, on_error=None,
                 calibration=None, library=None):
        from core import camera_profile
        self.config = normalize_config(config)
        self.calibration = calibration or camera_profile.load_calibration()
        self.library = library or camera_profile.load_library()
        self.engine = engine
        self.screen_height = screen_height
        self.on_error = on_error
        self.mapper = CameraMapper(self.config, screen_height, camera_profile.finger_models(self.calibration),
                                   camera_profile.move_models(self.calibration))
        self.worker = None
        self.camera = None
        self._own_reader = None
        self._stick_on = False
        self._pending = [0.0, 0.0]       # pointer movement still to spread over ticks
        self._rest = [0.0, 0.0]          # sub-pixel remainder
        self._last_tick = None
        self._clock = time.monotonic
        self.last_output = CameraOutput()
        self.snapshot = None

    @staticmethod
    def wanted(config) -> bool:
        return normalize_config(config)['enabled']

    # ── lifecycle ──
    def start(self) -> tuple[bool, str]:
        from core import addons
        state = addons.status(ADDON_ID)
        if state != 'ready':
            return False, f'addon-{state}'
        try:
            module = addons.load(ADDON_ID)
            self.worker = module.create_worker(addons.model_path(ADDON_ID))
            self._configure_worker()
        except Exception as e:
            log.exception('摄像头辅助: 加载识别组件失败')
            return False, f'addon-load: {e}'
        from core.camera_source import CameraSource
        self.camera = CameraSource()
        self.camera.preview = False
        self.camera.set_consumer(self.worker)
        self.camera.error.connect(self._camera_error)
        cam = self.calibration['camera']
        if not self.camera.start(cam['device'], cam['rotate'], cam['mirror']):
            return False, 'camera'
        self._ensure_mouse_monitor()
        log.info('摄像头辅助已启动: %s, 左手=%s, 右手=%s', self.camera.description,
                 self.config['hands']['left']['role'], self.config['hands']['right']['role'])
        return True, ''

    def _configure_worker(self):
        """Global calibration (hands, label map, own poses, custom gestures) + this
        profile's disabled gestures -> the add-on worker."""
        from core import camera_profile
        cal, lib = self.calibration, self.library
        threshold = cal['open_threshold'] / 100.0
        self.worker.configure(split=camera_profile.worker_split(cal, self.config), label_map=cal['label_map'] or None,
                              open_on=threshold, open_off=max(0.2, threshold - 0.15))
        for slot in camera_profile.SLOTS:
            self.worker.set_hand_options(slot, **camera_profile.worker_options(
                lib, cal, slot, self.config['hands'][slot]['disabled']))

    def _ensure_mouse_monitor(self):
        from core import cursor_input
        if cursor_input.physical_monitor_alive():
            return
        reader = cursor_input.RawMouseReader()
        if reader.start():
            self._own_reader = reader
        else:
            log.warning('摄像头辅助: 物理鼠标监听不可用，鼠标优先规则不生效')

    def _camera_error(self, message: str):
        if self.on_error:
            self.on_error(message)

    def reconfigure(self, config: dict) -> list:
        """Profile switch while running. Returns release edges for the old mapping."""
        edges = self.release()
        from core import camera_profile
        self.config = normalize_config(config)
        self.mapper = CameraMapper(self.config, self.screen_height, camera_profile.finger_models(self.calibration),
                                   camera_profile.move_models(self.calibration))
        if self.worker is not None:
            self._configure_worker()        # 禁用的手势是按方案的
        return edges

    def release(self) -> list:
        edges = self.mapper.release_all()
        self._set_stick(None)
        self._pending = [0.0, 0.0]
        self._rest = [0.0, 0.0]
        return edges

    def stop(self) -> list:
        edges = self.release()
        if self.camera is not None:
            self.camera.stop()
            self.camera = None
        if self.worker is not None:
            try:
                self.worker.close()
            except Exception:
                log.exception('摄像头辅助: 关闭识别线程失败')
            self.worker = None
        if self._own_reader is not None:
            self._own_reader.stop()
            self._own_reader = None
        return edges

    # ── frame ──
    def _set_stick(self, stick):
        if self.engine is None:
            return
        if stick is None:
            if self._stick_on:
                self.engine.set_stick('L', 0.0, 0.0, source=STICK_SOURCE)
                self.engine.flush()
                self._stick_on = False
            return
        self.engine.set_stick('L', stick[0], stick[1], source=STICK_SOURCE)
        self.engine.flush()
        self._stick_on = True

    def _move_pointer(self, delta, fps: float):
        now = self._clock()
        dt = 0.0 if self._last_tick is None else min(0.1, max(0.0, now - self._last_tick))
        self._last_tick = now
        self._pending[0] += delta[0]
        self._pending[1] += delta[1]
        if not self._pending[0] and not self._pending[1]:
            return
        frame = 1.0 / fps if fps and fps > 1 else 1.0 / 30
        share = 0.5 if dt <= 0 else min(1.0, dt / frame)
        step_x, step_y = self._pending[0] * share, self._pending[1] * share
        self._pending[0] -= step_x
        self._pending[1] -= step_y
        self._rest[0] += step_x
        self._rest[1] += step_y
        dx, dy = int(self._rest[0]), int(self._rest[1])
        self._rest[0] -= dx
        self._rest[1] -= dy
        if dx or dy:
            from core.input_engine import mouse_move
            mouse_move(dx, dy)

    def tick(self) -> list:
        from core.cursor_input import last_physical_mouse
        snapshot = self.worker.latest() if self.worker is not None else None
        self.snapshot = snapshot
        out = self.mapper.update(snapshot, self._clock(), last_physical_mouse())
        self.last_output = out
        if out.mouse == (0.0, 0.0) and any(s.get('state') in ('mouse', 'lifted', 'no-hand', 'scroll')
                                           for s in out.status.values() if s.get('role') == 'air_mouse'):
            self._pending = [0.0, 0.0]              # 拿起鼠标 / 真鼠标在动：剩下的移动作废
        self._move_pointer(out.mouse, getattr(snapshot, 'fps', 0.0))
        self._set_stick(out.stick)
        return out.edges
