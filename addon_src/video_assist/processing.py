"""Per-slot processing: one recognised hand (or none) per frame -> HandInfo."""

from __future__ import annotations

import math
from collections import deque

from .classifier import NONE, GestureClassifier, PoseClassifier
from .filters import PointFilter
from .geometry import normalize_hand, openness, palm_center, palm_size
from .gestures import ShapeGate
from .model import HandInfo

CUSTOM = 'custom:'     # 自定义手势在事件 / 配置里的名字前缀

LOST_MS = 150            # 手离开画面这么久才算跟丢（容忍偶尔掉一两帧）
STILL_SPEED = 1.0        # 掌心速度（手掌/秒）不超过它算静止（指挥蛋 staticMaxSpeed）
SPEED_WINDOW_MS = 100
SIZE_SMOOTHING = 0.3


class SlotProcessor:
    def __init__(self, slot: str, open_on: float = 0.75, open_off: float = 0.6):
        self.slot = slot
        self.open_on = open_on
        self.open_off = open_off
        self._filter = PointFilter()
        self._gate = ShapeGate()
        self._motion = deque()
        self._last = HandInfo(slot)
        self._size = 0.0
        self._open = False
        self.disabled = frozenset()     # 禁用的预置手势: 完全不认
        self.classifier = None          # GestureClassifier: 这只手的自定义手势
        self.pose = None                # PoseClassifier: 这只手自己的握姿 / 张开手

    def set_options(self, disabled=None, gestures=None, negatives=(), grip=None, open_=None):
        """Per-hand options. gestures: [(id, samples)]; grip / open_: calibration samples."""
        if disabled is not None:
            self.disabled = frozenset(disabled)
        if gestures is not None:
            self.classifier = GestureClassifier(gestures, negatives) if gestures else None
        if grip is not None or open_ is not None:
            pose = PoseClassifier(grip or (), open_ or ())
            self.pose = pose if pose.ready else None

    def set_open_thresholds(self, open_on=None, open_off=None):
        if open_on is not None:
            self.open_on = float(open_on)
        if open_off is not None:
            self.open_off = float(open_off)
        if self.open_off > self.open_on:
            self.open_off = self.open_on

    def _speed(self, x: float, y: float, size: float, t_ms: float) -> float:
        m = self._motion
        m.append((t_ms, x, y, size))
        while len(m) > 2 and t_ms - m[0][0] > SPEED_WINDOW_MS:
            m.popleft()
        if len(m) < 2:
            return 0.0
        a, b = m[0], m[-1]
        dt = (b[0] - a[0]) / 1000.0
        mean = (a[3] + b[3]) / 2
        return math.hypot(b[1] - a[1], b[2] - a[2]) / mean / dt if mean > 0 and dt > 0 else 0.0

    def _reset(self):
        self._filter.reset()
        self._motion.clear()
        self._size = 0.0
        self._open = False

    def update(self, hand, aspect: float, width: int, height: int, t_ms: float) -> HandInfo:
        if hand is None:
            last = self._last
            if last.present and t_ms - last.t_ms <= LOST_MS:
                return last                       # 短暂掉帧：沿用上一帧，不松开
            if last.present:
                self._gate.lost(t_ms)
                self._reset()
            self._last = HandInfo(self.slot)
            return self._last
        lm = hand.landmarks
        x, y = palm_center(lm)
        size = palm_size(lm, aspect)
        self._size = size if not self._size else self._size + SIZE_SMOOTHING * (size - self._size)
        fx, fy = self._filter.filter(x * width, y * height, t_ms)
        fx, fy = fx / width, fy / height
        speed = self._speed(x * aspect, y, size, t_ms)
        still = speed <= STILL_SPEED
        sample = normalize_hand(lm, self.slot, aspect)
        pose = self.pose
        if pose is not None:                       # 用户自己录的握姿 / 张开手
            value, self._open = pose.update(sample)
        else:
            value = openness(lm, aspect)
            self._open = value >= (self.open_off if self._open else self.open_on)
        label, score = NONE, 0.0
        classifier = self.classifier
        if classifier is not None:                 # 自定义手势优先于预置手势
            result = classifier.classify(sample)
            if result.label != NONE:
                label, score = CUSTOM + result.label, result.score
        if label == NONE and hand.gesture not in self.disabled:
            label, score = hand.gesture, hand.gesture_score
        shape = self._gate.step(t_ms, label, score, still)
        self._last = HandInfo(
            slot=self.slot, present=True, label=hand.label, label_score=hand.label_score,
            landmarks=tuple((p[0], p[1]) for p in lm), palm=(fx, fy), palm_raw=(x, y),
            palm_size=self._size, openness=value, open=self._open, shape=shape,
            shape_raw=label, shape_score=score, speed=speed, still=still,
            t_ms=t_ms, sample=tuple(sample), own_pose=pose is not None)
        return self._last
