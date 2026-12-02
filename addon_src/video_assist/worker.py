"""Recognition thread: camera frames in, per-hand snapshots out.

The host (TEGG Touch) submits RGB frames from its camera; only the newest frame is
kept, so a slow frame never builds a queue. Each result becomes an immutable
HandsSnapshot that the host polls from its own timer. Per hand slot ('left' /
'right') the snapshot carries the filtered palm position, palm size, openness, the
debounced hand shape and stillness. Nothing here touches Qt or the host's input
code; the host decides what each hand does.
"""

from __future__ import annotations

import logging
import threading
import time

from .geometry import palm_center
from .model import HandInfo, HandsSnapshot
from .processing import SlotProcessor
from .tracker import SLOTS, HandTracker

log = logging.getLogger(__name__)


class HandWorker:
    def __init__(self, model_path: str, split: str = 'position', open_on: float = 0.75,
                 open_off: float = 0.6, recognizer_factory=None):
        self._model_path = model_path
        self._factory = recognizer_factory
        self._tracker = HandTracker(split)
        self._slots = {s: SlotProcessor(s, open_on, open_off) for s in SLOTS}
        self._cond = threading.Condition()
        self._pending = None
        self._closing = False
        self._snapshot = HandsSnapshot(hands={s: HandInfo(s) for s in SLOTS})
        self._seq = 0
        self._fps = 0.0
        self._infer = 0.0
        self._last_frame_t = None
        self._thread = threading.Thread(target=self._run, name='tegg-camera-assist', daemon=True)
        self._thread.start()

    # ── host API ──
    def submit(self, rgb: bytes, width: int, height: int, stride: int, t_ms: float | None = None):
        if t_ms is None:
            t_ms = time.monotonic() * 1000.0
        with self._cond:
            self._pending = (rgb, width, height, stride, t_ms)
            self._cond.notify()

    def latest(self) -> HandsSnapshot:
        return self._snapshot

    @property
    def busy(self) -> bool:
        return self._pending is not None

    def configure(self, split: str | None = None, open_on: float | None = None,
                  open_off: float | None = None, label_map=None):
        """split: 'position' | 'label' | 'single:left' | 'single:right'."""
        with self._cond:
            if (split is not None and split != self._tracker.mode) or label_map is not None:
                self._tracker = HandTracker(split or self._tracker.mode, label_map or self._tracker.label_map)
            for proc in self._slots.values():
                proc.set_open_thresholds(open_on, open_off)

    def set_hand_options(self, slot: str, **options):
        """Per hand: disabled=[built-in names], gestures=[(id, samples)], negatives=[...],
        grip=[...], open_=[...] (see processing.SlotProcessor.set_options)."""
        proc = self._slots.get(slot)
        if proc is not None:
            proc.set_options(**options)

    def close(self):
        with self._cond:
            self._closing = True
            self._cond.notify()
        self._thread.join(2)

    # ── thread ──
    def _publish(self, **changes):
        base = self._snapshot
        values = {k: getattr(base, k) for k in base.__dataclass_fields__}
        values.update(changes)
        self._snapshot = HandsSnapshot(**values)

    def _new_recognizer(self, broken=None):
        if self._factory is not None:
            return self._factory(self._model_path)
        from . import recognizer as rec
        if broken is not None:
            rec.reset_shared(broken)
        return rec.shared(self._model_path)

    def _run(self):
        try:
            recognizer = self._new_recognizer()
        except Exception as e:
            log.exception('摄像头辅助: 识别模型加载失败')
            self._publish(status='error', error=f'{type(e).__name__}: {e}')
            return
        self._publish(status='ready', offline=bool(getattr(recognizer, 'offline', False)))
        failures = 0                     # in a row; reset by the next good frame
        while True:
            with self._cond:
                while self._pending is None and not self._closing:
                    self._cond.wait()
                if self._closing:
                    return
                frame, self._pending = self._pending, None
            try:
                self._process(recognizer, *frame)
                if failures:
                    log.info('摄像头辅助: 识别已恢复（之前连续失败 %d 次）', failures)
                    failures = 0
            except Exception as e:
                failures += 1
                if failures == 1:
                    log.exception('摄像头辅助: 处理画面失败，换一个新的识别器')
                elif failures in (10, 100) or failures % 1000 == 0:
                    log.warning('摄像头辅助: 处理画面仍然失败（连续 %d 次）: %s', failures, e)
                # MediaPipe's graph stays broken after an internal error: replace the recognizer
                try:
                    recognizer = self._new_recognizer(broken=recognizer)
                except Exception as rebuild:
                    log.debug('重建识别器失败: %s', rebuild)
                if failures >= 3:                 # keeps failing (camera gone, model broken): say so, slow down
                    self._publish(status='error', error=f'{type(e).__name__}: {e}')
                    with self._cond:
                        self._cond.wait(2.0 if failures >= 10 else 0.5)

    def _process(self, recognizer, rgb, width, height, stride, t_ms):
        started = time.perf_counter()
        hands = recognizer.recognize(rgb, width, height, stride, t_ms)
        infer = (time.perf_counter() - started) * 1000.0
        self._infer = infer if not self._infer else self._infer * 0.9 + infer * 0.1
        if self._last_frame_t is not None and t_ms > self._last_frame_t:
            fps = 1000.0 / (t_ms - self._last_frame_t)
            self._fps = fps if not self._fps else self._fps * 0.9 + fps * 0.1
        self._last_frame_t = t_ms
        out = self.step(hands, width, height, t_ms)
        self._seq += 1
        self._publish(seq=self._seq, t_ms=t_ms, width=width, height=height, status='ready',
                      error='', fps=self._fps, infer_ms=self._infer, hands=out)

    def step(self, hands, width: int, height: int, t_ms: float) -> dict:
        """Recognised hands of one frame -> {slot: HandInfo}. Public for replay tests."""
        aspect = width / height if height else 1.0
        observations = []
        for hand in hands:
            x, y = palm_center(hand.landmarks)
            observations.append(_Observation(x, y, hand.label, hand))
        assigned = self._tracker.assign(observations, t_ms)
        out = {}
        for slot, proc in self._slots.items():
            obs = assigned.get(slot)
            out[slot] = proc.update(obs.hand if obs else None, aspect, width, height, t_ms)
        return out


class _Observation:
    __slots__ = ('x', 'y', 'label', 'hand')

    def __init__(self, x, y, label, hand):
        self.x, self.y, self.label, self.hand = x, y, label, hand
