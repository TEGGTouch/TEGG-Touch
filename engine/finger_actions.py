"""
TEGG Touch - engine/finger_actions.py
Air mouse finger actions (摄像头辅助 → 空气鼠标 → 手指动作), from the hand's 21 landmarks.
Pure logic, no Qt / camera, so every rule is unit-tested and replayed against recordings
(scripts/record_finger_motion.py).

Measured with an overhead camera (2026-11-29 recording, 30 fps):
  - A finger's length in the picture (MCP → tip, palm units) is ~0.91 resting on the desk and
    ~1.17 lifted. A tap = the finger lifted, then dropped back fast (2-3 frames, 60-90 ms).
  - When the middle finger taps, the index drops with it — but it was lifted much less
    beforehand (0.08 vs 0.22 above its rest). So the tapping finger is the one lifted higher.
  - Holding a finger down looks exactly like resting on the desk, so there is no drag (v1).
  - Scrolling (second recording, same day): asked to "lift index and middle together", the hand
    makes a clear pose — index and middle straight (0.87-1.16), ring and pinky curled right in
    (0.02-0.17; resting on a mouse they are 0.84-0.92). Seen from above a lifted finger does not get
    longer, so the pose, not a lift, starts scrolling. Held SCROLL_HOLD_MS, then moving the hand
    forward / back along the fingers scrolls; each notch = a fixed travel in palm units (a normal
    stroke ~1 palm, a small one ~0.3). The pointer stays still. A loosely closed hand can curl ring
    and pinky too, but its index / middle stay shorter (<= 0.87 / 0.92), hence the length minimum.
  - Open hand (lifting the mouse), preset rule: fingers spread AND the thumb out. Lying flat on a
    mouse the overhead view shows straight fingers, so finger reach alone can not tell grip from
    open; spread 0.56-0.74 vs 1.13-1.36 and thumb 0.36 vs 0.66 do. Needing the thumb too keeps a
    lifted index (which moves away from the pinky) from counting as open.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

INDEX, MIDDLE = 'index', 'middle'
FINGERS = {INDEX: (5, 8), MIDDLE: (9, 12)}
LIFT_ON = 0.09            # a finger this far above its rest counts as lifted
FALL = 0.08               # drop needed for a tap ...
FALL_MS = 140             # ... within this long
WINDOW_MS = 400           # how far back a lift may be
COOLDOWN_MS = 250         # after a tap
AMBIGUOUS = 0.7           # the other finger scoring > this share of the tapping one: unclear, no tap
RESHAPE = 0.15            # ring + pinky changing this much in 200 ms: the hand is reshaping
SCROLL_INDEX, SCROLL_MIDDLE = 0.86, 0.93   # scroll pose: index / middle at least this long ...
SCROLL_CURL = 0.35        # ... ring and pinky at most this long (curled in)
SCROLL_HOLD_MS = 250      # pose held this long → scrolling
KEEP_LONG, KEEP_CURL = 0.78, 0.45          # looser while scrolling, so one scroll does not break up
TAP_FREEZE_MS = 120       # pointer holds still around a tap
SPREAD_ON, SPREAD_OFF = 0.95, 0.85
THUMB_ON, THUMB_OFF = 0.55, 0.45
FAN_ON, FAN_OFF = 1.50, 1.35   # move mode's reset: the three fingertip gaps added up (palm units)


def _pt(s, i):
    return s[3 * i], s[3 * i + 1]


def _dist(a, b):
    return math.hypot(a[0] - b[0], a[1] - b[1])


def finger_length(sample, finger: str) -> float:
    mcp, tip = FINGERS[finger]
    return _dist(_pt(sample, mcp), _pt(sample, tip))


def preset_open(sample, was_open: bool) -> bool:
    """Open hand by the preset rule (fingers spread and thumb out), with hysteresis."""
    spread = _dist(_pt(sample, 8), _pt(sample, 20))
    thumb = _dist(_pt(sample, 4), _pt(sample, 5))
    if was_open:
        return spread > SPREAD_OFF and thumb > THUMB_OFF
    return spread >= SPREAD_ON and thumb >= THUMB_ON


def fanned_open(sample, was_open: bool) -> bool:
    """Open hand with the fingers spread apart (move mode's reset gesture), with hysteresis.
    Stricter than preset_open: a hand lifted off the mouse into a ready posture (fingers straight but
    together, thumb out, often tilted) is not open. Tuned on the user's recording
    20261130-000007-right.json: ready posture at most 1.40, open hand 1.55-1.86."""
    gaps = sum(_dist(_pt(sample, a), _pt(sample, b)) for a, b in ((8, 12), (12, 16), (16, 20)))
    return gaps > FAN_OFF if was_open else gaps >= FAN_ON


def scroll_step(speed: int) -> float:
    """Hand travel per wheel notch, palm units: speed 1 → 0.47, 25 → 0.24, 50 → 0.12, 100 → 0.03.
    At 50 a small stroke (~0.2 palm) is 1-2 notches, a normal one (~0.85 palm) about 7."""
    return 0.24 * 0.5 ** ((max(1, min(100, int(speed))) - 25) / 25)


def scroll_pose(sample, keep: bool = False) -> bool:
    """Index and middle straight, ring and pinky curled in (looser when already scrolling)."""
    index, middle = finger_length(sample, INDEX), finger_length(sample, MIDDLE)
    ring = _dist(_pt(sample, 13), _pt(sample, 16))
    pinky = _dist(_pt(sample, 17), _pt(sample, 20))
    if keep:
        return min(index, middle) >= KEEP_LONG and max(ring, pinky) <= KEEP_CURL
    return index >= SCROLL_INDEX and middle >= SCROLL_MIDDLE and max(ring, pinky) <= SCROLL_CURL


@dataclass
class FingerResult:
    taps: list = field(default_factory=list)       # 'index' / 'middle'
    wheel: int = 0                                  # notches, + = forward (up)
    scrolling: bool = False
    freeze: bool = False                            # keep the pointer still this frame


class FingerTracker:
    """Feed one hand's frames (new frames only); get taps and wheel notches."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.base = {}
        self.hist = {f: [] for f in FINGERS}
        self.shape = []
        self.cool_until = 0.0
        self.freeze_until = 0.0
        self.both_since = None
        self.scrolling = False
        self.scroll_pos = None

    def update(self, t_ms: float, sample, palm=(0.0, 0.0), palm_size: float = 0.0, aspect: float = 4 / 3,
               scroll: bool = True, step: float = 0.35) -> FingerResult:
        out = FingerResult()
        if not sample or len(sample) < 63:
            return out
        for finger in FINGERS:
            length = finger_length(sample, finger)
            base = self.base.get(finger, length)
            # rest level = lower envelope: follows down quickly, up very slowly
            self.base[finger] = base + (length - base) * (0.3 if length < base else 0.01)
            h = self.hist[finger]
            h.append((t_ms, length))
            while t_ms - h[0][0] > WINDOW_MS:
                h.pop(0)
        ring_pinky = (_dist(_pt(sample, 13), _pt(sample, 16)) + _dist(_pt(sample, 17), _pt(sample, 20)))
        self.shape.append((t_ms, ring_pinky))
        while t_ms - self.shape[0][0] > 200:
            self.shape.pop(0)
        values = [v for _, v in self.shape]
        reshaping = max(values) - min(values) > RESHAPE

        # scrolling: the two-finger pose (index + middle straight, ring + pinky curled), held
        if self.scrolling:
            if not scroll or not scroll_pose(sample, keep=True):
                self.scrolling = False
                self.scroll_pos = None
                self.both_since = None
                self.cool_until = t_ms + COOLDOWN_MS          # leaving the pose is not a tap
                for f in FINGERS:
                    self.hist[f] = self.hist[f][-1:]
        elif scroll and scroll_pose(sample):
            self.both_since = self.both_since if self.both_since is not None else t_ms
            if t_ms - self.both_since >= SCROLL_HOLD_MS:
                self.scrolling = True
                self.scroll_pos = None
        else:
            self.both_since = None
        if self.both_since is not None and not self.scrolling:
            out.freeze = True                               # about to scroll: the pointer already holds
            return out
        if self.scrolling:
            out.scrolling = out.freeze = True
            if palm_size > 0:
                # hand travel along the fingers (wrist → middle-finger root), palm units
                hx, hy = _pt(sample, 9)
                norm = math.hypot(hx, hy) or 1.0
                pos = -(palm[0] * aspect * hx + palm[1] * hy) / norm / palm_size
                if self.scroll_pos is None:
                    self.scroll_pos = pos
                travel = self.scroll_pos - pos              # forward (towards the finger tips) = +
                notches = int(travel / step)
                if notches:
                    out.wheel = notches
                    self.scroll_pos -= notches * step
            return out

        # taps: a finger lifted, then dropped fast. Which finger: the clear winner on
        # (how high it was lifted + how far it just fell); the neighbour moves along with it.
        if t_ms >= self.cool_until and not reshaping:
            score, fell = {}, {}
            for finger in FINGERS:
                h = self.hist[finger]
                now = h[-1][1]
                fell[finger] = max(v for t, v in h if t_ms - t <= FALL_MS) - now
                raised = max(v for _, v in h) - self.base[finger]
                score[finger] = max(0.0, fell[finger]) + max(0.0, raised)
            best = max(score, key=score.get)
            other = MIDDLE if best == INDEX else INDEX
            raised_best = score[best] - max(0.0, fell[best])
            if (fell[best] >= FALL and raised_best >= LIFT_ON
                    and score[other] <= AMBIGUOUS * score[best]):
                out.taps.append(best)
                self.cool_until = t_ms + COOLDOWN_MS
                self.freeze_until = t_ms + TAP_FREEZE_MS
                for f in FINGERS:
                    self.hist[f] = self.hist[f][-1:]
        out.freeze = t_ms < self.freeze_until
        return out
