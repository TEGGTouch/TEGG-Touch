"""TEGG Touch camera-assist add-on: hand recognition for 摄像头辅助.

Shipped in the downloadable add-on together with MediaPipe, numpy and the model.
The host talks to it only through this module (ADDON_API):

    worker = video_assist.create_worker(model_path, split='position')
    worker.submit(rgb_bytes, width, height, bytes_per_line, t_ms)   # newest frame wins
    snapshot = worker.latest()       # HandsSnapshot (model.py), poll from a timer
    worker.configure(split=..., open_on=..., open_off=...)
    worker.set_hand_options('left', disabled=[...], gestures=[(id, samples)], negatives=[...],
                            grip=[...], open_=[...])     # custom gestures, own grip / open hand
    worker.close()

Recognition logic follows conducTEGG (packages/core): palm centre, palm size,
openness, One Euro filtering and debounced hand shapes.
"""

from __future__ import annotations

ADDON_API = 1
VERSION = '1.0.1'

from .classifier import GestureClassifier, PoseClassifier, sample_distance  # noqa: E402
from .gestures import SHAPES  # noqa: E402
from .model import HandInfo, HandsSnapshot  # noqa: E402
from .tracker import SLOTS  # noqa: E402


def create_worker(model_path: str, split: str = 'position', open_on: float = 0.75,
                  open_off: float = 0.6):
    from .worker import HandWorker
    return HandWorker(model_path, split=split, open_on=open_on, open_off=open_off)


__all__ = ['ADDON_API', 'VERSION', 'SHAPES', 'SLOTS', 'HandInfo', 'HandsSnapshot', 'create_worker',
           'GestureClassifier', 'PoseClassifier', 'sample_distance']
