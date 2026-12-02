"""
TEGG Touch - engine/move_learn.py
「自己录制」 for move mode (摄像头设置 → 移动): learn the user's own three hand states from a guided
recording (views/finger_wizard.py, MOVE_STEPS) instead of the preset rules:
  grip   the hand on the mouse (or resting on the desk)        → lifting off it takes a new centre
  ready  the hand lifted, as when about to take the mouse, moved around and tilted → all of it moves
  reset  the user's reset gesture (open hand, thumb up, anything clearly different) → recentre
Nearest neighbours (K votes) on finger_learn.features (rotation-free, palm units), each feature
scaled by its spread over the whole recording. Pure logic (no Qt), unit-tested.

Self-check on the recording itself, each frame judged without the frames of its own take that are
close in time (so it can not just find itself):
- ready: never judged reset for RESET_HOLD_MS in a row (that would recentre while moving);
- reset: recognised in at least MIN_RECALL of its frames;
- grip: recognised in at least MIN_GRIP of its frames (only used to notice the hand lifting).
Problems are codes; the dialog words them: [(item, code)] with code 'short' (too few frames),
'false_reset' (ready looks like the reset), 'reset_missed', 'grip_missed'.
"""

from __future__ import annotations

import heapq

from engine.finger_learn import features

CLASSES = ('grip', 'ready', 'reset')
MODEL_VERSION = 1
RESET_HOLD_MS = 250       # the reset gesture has to be held this long (camera_mapper uses it too)
K = 5
POOL = 90                 # frames kept per state
MIN_FRAMES = 20
MIN_RECALL = 0.7
MIN_GRIP = 0.6
EXCLUDE_MS = 400          # self-check: frames of the same take this close in time are left out
_SCALE_FLOOR = 0.02


def _thin(seq, n):
    if len(seq) <= n:
        return list(seq)
    step = len(seq) / n
    return [seq[int(i * step)] for i in range(n)]


def _vec(sample, scale):
    return [x / s for x, s in zip(features(sample), scale)]


def _vote(v, pools, skip=None):
    """The state most of the K nearest recorded frames are in (ties: the nearest one decides)."""
    near = []
    for cls, pool in pools.items():
        for i, p in enumerate(pool):
            if skip is not None and skip(cls, i):
                continue
            near.append((sum((a - b) * (a - b) for a, b in zip(v, p)), cls))
    best = heapq.nsmallest(K, near)
    if not best:
        return 'ready'
    votes = {}
    for _d, cls in best:
        votes[cls] = votes.get(cls, 0) + 1
    top = max(votes.values())
    return next(cls for _d, cls in best if votes[cls] == top)


def _usable(frames):
    return [f for f in frames or () if len(f.get('sample') or ()) >= 63]


def train(takes: dict) -> tuple[dict | None, dict]:
    """takes: {'grip': frames, 'ready': frames, 'reset': frames}, frames [{t, sample, ...}].
    Returns (model or None, report): report[state] has the measured numbers, 'problems' the failed
    states as (state, code), 'ok' every state passed. A model only when all three passed."""
    report = {'ok': False, 'problems': []}
    frames = {cls: _usable(takes.get(cls)) for cls in CLASSES}
    short = [cls for cls in CLASSES if len(frames[cls]) < MIN_FRAMES]
    for cls in short:
        report['problems'].append((cls, 'short'))
    if short:
        return None, report
    feats = {cls: [features(f['sample']) for f in fr] for cls, fr in frames.items()}
    every = [x for fs in feats.values() for x in fs]
    n = len(every[0])
    scale = []
    for i in range(n):
        col = [x[i] for x in every]
        mean = sum(col) / len(col)
        scale.append(max(_SCALE_FLOOR, (sum((c - mean) ** 2 for c in col) / len(col)) ** 0.5))
    keep = {cls: _thin(list(range(len(frames[cls]))), POOL) for cls in CLASSES}
    pools = {cls: [[x / s for x, s in zip(feats[cls][i], scale)] for i in keep[cls]] for cls in CLASSES}
    times = {cls: [frames[cls][i]['t'] for i in keep[cls]] for cls in CLASSES}

    judged = {}
    for cls in CLASSES:
        out = []
        for f, x in zip(frames[cls], feats[cls]):
            t = f['t']
            v = [a / s for a, s in zip(x, scale)]
            out.append((t, _vote(v, pools, lambda c, i, t=t, own=cls: c == own and abs(times[c][i] - t) < EXCLUDE_MS)))
        judged[cls] = out

    def recall(cls):
        return sum(1 for _t, got in judged[cls] if got == cls) / len(judged[cls])

    longest, start = 0.0, None                       # ready judged reset, longest run in ms
    for t, got in judged['ready']:
        if got == 'reset':
            start = t if start is None else start
            longest = max(longest, t - start)
        else:
            start = None
    as_reset = sum(1 for _t, got in judged['ready'] if got == 'reset') / len(judged['ready'])
    report['grip'] = {'recall': round(recall('grip'), 3), 'frames': len(frames['grip'])}
    report['ready'] = {'reset_ms': round(longest), 'as_reset': round(as_reset, 3), 'frames': len(frames['ready'])}
    report['reset'] = {'recall': round(recall('reset'), 3), 'frames': len(frames['reset'])}
    if longest >= RESET_HOLD_MS * 0.8:              # a little margin: real use is never quite the recording
        report['problems'].append(('ready', 'false_reset'))
    if report['reset']['recall'] < MIN_RECALL:
        report['problems'].append(('reset', 'reset_missed'))
    if report['grip']['recall'] < MIN_GRIP:
        report['problems'].append(('grip', 'grip_missed'))
    if report['problems']:
        return None, report
    report['ok'] = True
    model = {'version': MODEL_VERSION, 'kind': 'move', 'scale': [round(s, 5) for s in scale],
             'pools': {cls: [[round(a, 4) for a in v] for v in pool] for cls, pool in pools.items()}}
    return model, report


def model_ok(model) -> bool:
    if not isinstance(model, dict) or model.get('version') != MODEL_VERSION or model.get('kind') != 'move':
        return False
    scale, pools = model.get('scale'), model.get('pools')
    if not isinstance(scale, list) or not scale or not isinstance(pools, dict):
        return False
    try:
        return all(isinstance(pools.get(c), list) and pools[c] and all(len(v) == len(scale) for v in pools[c])
                   for c in CLASSES) and all(float(s) > 0 for s in scale)
    except (TypeError, ValueError):
        return False


class MovePoses:
    """The user's own grip / ready / reset, judged per frame."""

    def __init__(self, model: dict):
        self.scale = [float(s) for s in model['scale']]
        self.pools = {c: [[float(a) for a in v] for v in model['pools'][c]] for c in CLASSES}

    def classify(self, sample) -> str:
        return _vote(_vec(sample, self.scale), self.pools)
