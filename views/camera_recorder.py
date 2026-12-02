"""
TEGG Touch - views/camera_recorder.py
Sample recorder for Camera Assist: countdown, then collect one hand's normalised samples
for a set time. Used for the user's own grip / open hand (air mouse) and custom gestures.
"""

from __future__ import annotations

import math
import time

from views.ui_components import ui_text


class Recorder:
    """Countdown then collect samples of one hand. feed() once per poll."""

    def __init__(self):
        self.phase = 'idle'          # idle | countdown | recording
        self.slot = None
        self.samples = []
        self._start = self._end = 0.0
        self._last_t = None
        self._done = None

    @property
    def busy(self) -> bool:
        return self.phase != 'idle'

    def start(self, slot, duration_ms, done, countdown_ms=1500):
        now = time.monotonic()
        self.phase, self.slot, self.samples, self._last_t, self._done = 'countdown', slot, [], None, done
        self._start = now + countdown_ms / 1000.0
        self._end = self._start + duration_ms / 1000.0

    def cancel(self):
        self.phase = 'idle'
        self._done = None

    def feed(self, snapshot):
        if self.phase == 'idle':
            return
        now = time.monotonic()
        if self.phase == 'countdown' and now >= self._start:
            self.phase = 'recording'
        if self.phase == 'recording':
            hand = snapshot.hands.get(self.slot) if snapshot is not None else None
            if hand is not None and hand.present and hand.sample and hand.t_ms != self._last_t:
                self._last_t = hand.t_ms
                self.samples.append(list(hand.sample))
            if now >= self._end:
                done, self._done = self._done, None
                self.phase = 'idle'
                if done:
                    done(self.samples)

    def overlay(self):
        """(big text, small text, progress 0..1) for the camera picture, or None."""
        now = time.monotonic()
        if self.phase == 'countdown':
            return f'{max(1, math.ceil(self._start - now))}', ui_text('摆好手型', 'Get ready'), 0.0
        if self.phase == 'recording':
            total = self._end - self._start
            return (ui_text('录制中', 'Recording'), ui_text(f'保持不动 · 已录 {len(self.samples)} 帧',
                                                          f'Hold still · {len(self.samples)} frames'),
                    min(1.0, (now - self._start) / total if total else 1.0))
        return None
