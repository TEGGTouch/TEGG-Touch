"""MediaPipe GestureRecognizer wrapper (VIDEO mode, two hands, CPU).

One recognizer per process: loading the model takes 40-190 ms and VIDEO mode needs
strictly increasing timestamps, so every worker shares it behind a lock. The
privacy patch (privacy.py) is applied before it is created.
"""

from __future__ import annotations

import atexit
import importlib.abc
import importlib.machinery
import logging
import sys
import threading

log = logging.getLogger(__name__)

# MediaPipe 的画图辅助模块会拉上 OpenCV 和 matplotlib（约 200 MB），识别用不到，换成空模块
_DRAWING = {'mediapipe.tasks.python.vision.drawing_utils',
            'mediapipe.tasks.python.vision.drawing_styles'}


class _EmptyModules(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    def find_spec(self, name, path, target=None):
        return importlib.machinery.ModuleSpec(name, self) if name in _DRAWING else None

    def create_module(self, spec):
        return None

    def exec_module(self, module):
        pass


def install_import_stubs():
    if not any(isinstance(f, _EmptyModules) for f in sys.meta_path):
        sys.meta_path.insert(0, _EmptyModules())


class RecognizedHand:
    __slots__ = ('landmarks', 'label', 'label_score', 'gesture', 'gesture_score')

    def __init__(self, landmarks, label, label_score, gesture, gesture_score):
        self.landmarks = landmarks
        self.label = label
        self.label_score = label_score
        self.gesture = gesture
        self.gesture_score = gesture_score


class Recognizer:
    def __init__(self, model_path: str, num_hands: int = 2):
        install_import_stubs()
        import numpy as np
        from mediapipe.tasks.python.core import mediapipe_c_bindings
        from mediapipe.tasks.python import BaseOptions
        from mediapipe.tasks.python.vision import (GestureRecognizer, GestureRecognizerOptions,
                                                   RunningMode)
        import mediapipe as mp
        from . import privacy
        mediapipe_c_bindings.load_raw_library()
        self.offline = privacy.block_usage_upload()
        self._np = np
        self._mp = mp
        options = GestureRecognizerOptions(
            base_options=BaseOptions(model_asset_path=model_path),
            running_mode=RunningMode.VIDEO,
            num_hands=num_hands,
            min_hand_detection_confidence=0.5,
            min_hand_presence_confidence=0.5,
            min_tracking_confidence=0.5)
        self._inner = GestureRecognizer.create_from_options(options)
        self._lock = threading.Lock()
        self._last_ts = -1

    def recognize(self, rgb: bytes, width: int, height: int, stride: int, t_ms: float) -> list:
        np = self._np
        frame = np.frombuffer(rgb, dtype=np.uint8, count=stride * height).reshape(height, stride)
        frame = np.ascontiguousarray(frame[:, :width * 3].reshape(height, width, 3))
        image = self._mp.Image(image_format=self._mp.ImageFormat.SRGB, data=frame)
        with self._lock:
            ts = max(self._last_ts + 1, int(t_ms))
            self._last_ts = ts
            result = self._inner.recognize_for_video(image, ts)
        hands = []
        for i, points in enumerate(result.hand_landmarks or []):
            handed = result.handedness[i][0] if i < len(result.handedness) and result.handedness[i] else None
            gesture = result.gestures[i][0] if i < len(result.gestures) and result.gestures[i] else None
            hands.append(RecognizedHand(
                [(p.x, p.y, p.z) for p in points],
                handed.category_name if handed else '',
                float(handed.score) if handed else 0.0,
                gesture.category_name if gesture else 'None',
                float(gesture.score) if gesture else 0.0))
        return hands


_shared = None
_shared_lock = threading.Lock()


def shared(model_path: str) -> Recognizer:
    global _shared
    with _shared_lock:
        if _shared is None:
            _shared = Recognizer(model_path)
            # MediaPipe 的调用线程池在线程收尾阶段就关闭（早于 atexit）。挂在同一阶段、
            # 并且在它之后注册（后注册先执行），才能赶在线程池关闭前关掉识别器
            register = getattr(threading, '_register_atexit', None)
            try:
                register(close_shared) if register else atexit.register(close_shared)
            except RuntimeError:
                atexit.register(close_shared)
        return _shared


def reset_shared(broken=None):
    """Drop the shared recognizer (if it is still `broken`, or any when None) so the next shared()
    builds a fresh one. MediaPipe can fail inside its graph after a long run ("Packet isn't the sole
    owner of the holder" in ConcatenateTensorVectorCalculator); from then on every call fails with
    "Graph has errors" until the recognizer is replaced."""
    global _shared
    with _shared_lock:
        if broken is not None and _shared is not broken:
            return                                    # another worker already replaced it
        recognizer, _shared = _shared, None
    if recognizer is not None:
        try:
            recognizer._inner.close()
        except Exception:
            log.debug('关闭坏掉的识别器失败', exc_info=True)


def close_shared():
    """Close before the interpreter tears modules down (its __del__ would fail then).
    Safe offline: the usage upload on close is blocked by privacy.py."""
    global _shared
    with _shared_lock:
        recognizer, _shared = _shared, None
    if recognizer is not None:
        try:
            recognizer._inner.close()
        except Exception:
            log.debug('关闭识别器失败', exc_info=True)
