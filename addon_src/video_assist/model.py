"""Immutable results handed from the recognition thread to the host."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class HandInfo:
    slot: str
    present: bool = False
    label: str = ''
    label_score: float = 0.0
    landmarks: tuple = ()           # ((x, y), ...) 0..1 of the picture, for drawing
    palm: tuple = (0.0, 0.0)        # filtered palm centre, 0..1 of the picture
    palm_raw: tuple = (0.0, 0.0)
    palm_size: float = 0.0          # image heights
    openness: float = 0.0           # 0 fist .. 1 spread
    open: bool = False              # openness with hysteresis
    shape: str | None = None        # debounced hand shape (gesture name) or None
    shape_raw: str = 'None'
    shape_score: float = 0.0
    speed: float = 0.0              # palm sizes per second
    still: bool = False
    t_ms: float = 0.0               # capture time of the frame this hand was last seen in
    sample: tuple = ()              # normalised landmarks (63 numbers) for recording gestures / poses
    own_pose: bool = False          # open / grip judged from the user's own recorded grip and open hand


@dataclass(frozen=True)
class HandsSnapshot:
    seq: int = 0
    t_ms: float = 0.0
    width: int = 0
    height: int = 0
    status: str = 'loading'         # loading | ready | error
    error: str = ''
    fps: float = 0.0
    infer_ms: float = 0.0
    offline: bool = False           # MediaPipe usage upload blocked
    hands: dict = field(default_factory=dict)    # slot -> HandInfo (always both slots)
