"""Hand geometry (ported from conducTEGG packages/core/src/geometry.ts).

Landmarks are MediaPipe's 21 points as (x, y, z) tuples, x / y normalised to the
image width / height. "Corrected" coordinates multiply x by the aspect ratio so
x and y share one unit (image height). "Palm units" divide a distance by the palm
size (wrist to middle-finger root), which makes it independent of how far the hand
is from the camera.
"""

from __future__ import annotations

import math

WRIST = 0
THUMB_TIP = 4
INDEX_MCP = 5
INDEX_TIP = 8
MIDDLE_MCP = 9
RING_MCP = 13
PINKY_MCP = 17
FINGER_TIPS = (8, 12, 16, 20)
PALM_POINTS = (WRIST, INDEX_MCP, MIDDLE_MCP, RING_MCP, PINKY_MCP)

# 四个指尖到手腕的平均距离（手掌单位）：握拳约 0.6~0.9，全张开约 1.7~2.0
DEFAULT_FIST_REACH = 0.9
DEFAULT_OPEN_REACH = 1.8


def dist2(a, b, aspect: float) -> float:
    """2D distance between two landmarks in corrected coordinates."""
    return math.hypot((a[0] - b[0]) * aspect, a[1] - b[1])


def palm_size(lm, aspect: float) -> float:
    """Wrist to middle-finger root, corrected units (image heights)."""
    return dist2(lm[WRIST], lm[MIDDLE_MCP], aspect)


def palm_center(lm) -> tuple[float, float]:
    """Mean of the wrist and the four finger roots, raw normalised coordinates.
    Barely moves when the fingers bend, so it suits an "air mouse" position."""
    x = sum(lm[i][0] for i in PALM_POINTS) / len(PALM_POINTS)
    y = sum(lm[i][1] for i in PALM_POINTS) / len(PALM_POINTS)
    return x, y


def mean_tip_reach(lm, aspect: float) -> float:
    size = palm_size(lm, aspect) or 1.0
    return sum(dist2(lm[i], lm[WRIST], aspect) for i in FINGER_TIPS) / len(FINGER_TIPS) / size


def openness(lm, aspect: float, fist_reach: float = DEFAULT_FIST_REACH,
             open_reach: float = DEFAULT_OPEN_REACH) -> float:
    """0 = fist, 1 = fully spread hand."""
    value = (mean_tip_reach(lm, aspect) - fist_reach) / (open_reach - fist_reach)
    return 0.0 if value < 0 else 1.0 if value > 1 else value


def normalize_hand(lm, hand: str, aspect: float) -> list:
    """63 numbers: wrist at the origin, divided by the palm size, the left hand mirrored
    into a right hand (conducTEGG normalizeHand). Independent of where the hand is, how
    far it is and which hand makes it. `hand` is our slot ('left' / 'right')."""
    s = palm_size(lm, aspect) or 1.0
    wx, wy, wz = lm[WRIST]
    mirror = -1.0 if hand == 'left' else 1.0
    out = []
    for x, y, z in lm:
        out.append(round(mirror * (x - wx) * aspect / s, 4))
        out.append(round((y - wy) / s, 4))
        out.append(round(mirror * (z - wz) * aspect / s, 4))
    return out
