"""
TEGG Touch - views/finger_wizard.py
Guided recording for 「手指动作 · 自己录制」 (摄像头设置 → 空气鼠标 → 手指动作): step by step on the
dialog's own camera picture — countdown, what to do now, a beep once a second for the click motions.
Steps come in groups so one failing part can be recorded again on its own. The frames go to
engine/finger_learn.train(); the takes are also kept in settings/camera_motion/ (landmarks only, no
pictures) so a later re-record of one group can retrain with the rest.
The same recorder runs move mode's 「自己录制」 (MOVE_STEPS → engine/move_learn.train(), kind 'move').
"""

from __future__ import annotations

import json
import math
import os
import threading
import time

from views.ui_components import ui_text

STEPS = {
    'rest': (5.0, False, ('像平时一样握着，手不动', 'Grip as usual, hand still')),
    'move': (6.0, False, ('握着，像平时一样在桌上移动手', 'Grip and move the hand around as usual')),
    'open': (6.0, False, ('张开手、再握上，来回几次（像拿起鼠标再放下）', 'Open the hand and grip again a few times')),
    'left': (8.5, True, ('做你的「左键」动作：每响一声做一次。用哪根手指、怎么动都可以，每次做得一样',
                         'Your LEFT-click motion, once per beep. Any finger, any motion — the same each time')),
    'right': (8.5, True, ('做你的「右键」动作：每响一声做一次。要和左键不一样',
                          'Your RIGHT-click motion, once per beep. Different from the left one')),
    'pose': (4.0, False, ('摆出你的「滚动」手势并保持不动：要和平时握着明显不同',
                          'Make your SCROLL hand shape and hold it — clearly unlike your normal grip')),
    'pose_move': (7.0, False, ('保持滚动手势，前后移动手几次', 'Keep the scroll shape and move the hand forward / back')),
}
GROUPS = {'base': ('rest', 'move', 'open'), 'left': ('left',), 'right': ('right',), 'scroll': ('pose', 'pose_move')}
GROUP_NAMES = {'base': ('平时的手', 'Normal hand'), 'left': ('左键动作', 'Left-click motion'),
               'right': ('右键动作', 'Right-click motion'), 'scroll': ('滚动手势', 'Scroll shape')}
PROBLEM_GROUP = {'base': 'base', 'move': 'base', 'left': 'left', 'right': 'right', 'pose': 'scroll'}
# move mode (移动 → 自己录制): one step per row, each recorded on its own
MOVE_STEPS = {
    'grip': (4.0, False, ('手放在鼠标上，像平时一样握着（不用鼠标就放在桌上）',
                          'Hand on the mouse as usual (or resting on the desk)')),
    'ready': (10.0, False, ('抬起手，摆成准备去拿鼠标的姿势：前后左右移动，也左右倾斜',
                            'Lift the hand into your ready posture: move it around, tilt it left and right')),
    'reset': (5.0, False, ('做你的重置手势并保持（张开手、竖大拇指都行，要和准备姿势明显不同）',
                           'Your reset gesture, held (open hand, thumb up… clearly unlike the ready posture)')),
}
MOVE_GROUPS = {k: (k,) for k in MOVE_STEPS}
COUNTDOWN_S = 3.0
BEEPS = 6


def takes_path(slot: str, kind: str = 'fingers') -> str:
    from core.camera_profile import _settings_dir
    return os.path.join(_settings_dir(), 'camera_motion', f'{kind}-{slot}.json')


_takes_cache = {}


def load_takes(slot: str, kind: str = 'fingers') -> dict:
    """The saved recording of this hand (read again only when the file changed)."""
    path = takes_path(slot, kind)
    try:
        stamp = os.stat(path).st_mtime_ns
    except OSError:
        return {}
    hit = _takes_cache.get(path)
    if hit and hit[0] == stamp:
        return dict(hit[1])
    try:
        with open(path, encoding='utf-8') as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    data = data if isinstance(data, dict) else {}
    _takes_cache[path] = (stamp, data)
    return dict(data)


def save_takes(slot: str, takes: dict, kind: str = 'fingers'):
    path = takes_path(slot, kind)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(takes, f, ensure_ascii=False)


def own_clip(takes: dict, item: str, step: int = 2) -> list:
    """A short clip of the user's own recorded motion for the illustration: around the strongest
    burst of change for a click ('left' / 'right'), the moving part for 'scroll'. [] when missing."""
    if item == 'scroll':
        frames = takes.get('pose_move') or []
        if len(frames) < 10:
            return []
        mid = len(frames) // 2
        seq = frames[max(0, mid - 45): mid + 45][::step]
        px = sum(f['palm'][0] for f in seq) / len(seq)
        py = sum(f['palm'][1] for f in seq) / len(seq)
        return [{'s': f['sample'], 'dx': (f['palm'][0] - px) * (f['w'] / f['h']) / (f['size'] or 1),
                 'dy': (f['palm'][1] - py) / (f['size'] or 1)} for f in seq]
    frames = takes.get(item) or []
    if len(frames) < 10:
        return []
    from engine.finger_learn import features
    feats = [features(f['sample']) for f in frames]
    change = [0.0] + [sum((a - b) ** 2 for a, b in zip(feats[i], feats[i - 2 if i >= 2 else 0])) for i in range(1, len(feats))]
    peak = max(range(len(frames)), key=lambda i: change[i])
    t_peak = frames[peak]['t']
    seq = [f for f in frames if -700 <= f['t'] - t_peak <= 500][::step]
    return [{'s': f['sample']} for f in seq]


def _beep():
    try:
        import winsound
        threading.Thread(target=winsound.Beep, args=(880, 80), daemon=True).start()
    except Exception:
        pass


class FingerWizard:
    """feed(snapshot) once per poll while busy; overlay() for the camera picture."""

    def __init__(self):
        self.phase = 'idle'          # idle | countdown | recording
        self.slot = None
        self.queue = []
        self.step = None
        self.frames = []
        self.takes = {}
        self._until = 0.0
        self._next_beep = 0.0
        self._beeps = 0
        self._last_t = None
        self._done = None
        self.kind = 'fingers'        # 'fingers' (空气鼠标) or 'move' (移动)
        self.steps = STEPS

    @property
    def busy(self) -> bool:
        return self.phase != 'idle'

    def start(self, slot, groups, done, kind: str = 'fingers'):
        """Record these groups (all of them when empty); done(takes) with every recorded take."""
        self.slot, self._done, self.kind = slot, done, kind
        self.steps, group_map = (MOVE_STEPS, MOVE_GROUPS) if kind == 'move' else (STEPS, GROUPS)
        self.takes = {}
        self.queue = [s for g in (groups or group_map) for s in group_map[g]]
        self._next()

    def cancel(self):
        self.phase, self.queue, self._done = 'idle', [], None

    def steps_left(self):
        return ([self.step] if self.step else []) + list(self.queue)

    def _next(self):
        if self.step is not None:
            self.takes[self.step] = self.frames
        if not self.queue:
            self.phase, self.step = 'idle', None
            done, self._done = self._done, None
            if done:
                done(self.takes)
            return
        self.step = self.queue.pop(0)
        self.frames, self._beeps, self._last_t = [], 0, None
        self.phase, self._until = 'countdown', time.monotonic() + COUNTDOWN_S

    def feed(self, snapshot):
        if self.phase == 'idle':
            return
        now = time.monotonic()
        seconds, beeps, _text = self.steps[self.step]
        if self.phase == 'countdown' and now >= self._until:
            self.phase, self._until, self._next_beep = 'recording', now + seconds, now + 0.8
        if self.phase != 'recording':
            return
        if beeps and now >= self._next_beep and self._beeps < BEEPS:
            _beep()
            self._beeps += 1
            self._next_beep += 1.2
        hand = snapshot.hands.get(self.slot) if snapshot is not None and snapshot.hands else None
        if hand is not None and hand.present and len(hand.sample or ()) >= 63 and hand.t_ms != self._last_t:
            self._last_t = hand.t_ms
            self.frames.append({'t': hand.t_ms, 'sample': [round(x, 4) for x in hand.sample],
                                'palm': [round(hand.palm[0], 4), round(hand.palm[1], 4)],
                                'size': round(hand.palm_size, 4), 'w': snapshot.width, 'h': snapshot.height})
        if now >= self._until:
            self._next()

    def overlay(self):
        """(big text, small text, progress 0..1) for the camera picture, or None."""
        if self.phase == 'idle':
            return None
        now = time.monotonic()
        seconds, _beeps, text = self.steps[self.step]
        if self.phase == 'countdown':
            return f'{max(1, math.ceil(self._until - now))}', ui_text(*text), 0.0
        return ('● ' + ui_text('录制中', 'Recording'), ui_text(*text),
                min(1.0, 1.0 - (self._until - now) / seconds))
