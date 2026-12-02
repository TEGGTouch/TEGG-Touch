"""Hand-shape debouncing, one per hand (simplified from conducTEGG stateMachine.ts).

  waiting --same shape for confirm_ms, hand still--> active (press)
  active  --shape gone / changed for release_ms-------> waiting (release) + cooldown
  any     --hand lost----------------------------------> waiting (release now)

The hand's role is chosen by the user, so there is no "open palm to arm" step.
Starting a shape needs a still hand (poses passed through while moving do not
trigger); an active shape is not released by movement, so a held fist can travel.
Only frame capture times are used, never the system clock, so replaying the same
frames always gives the same result.
"""

from __future__ import annotations

NONE = 'None'
SHAPES = ('Closed_Fist', 'Open_Palm', 'Pointing_Up', 'Thumb_Up', 'Thumb_Down', 'Victory', 'ILoveYou')

CONFIRM_MS = 150
RELEASE_MS = 100
COOLDOWN_MS = 300
MIN_SCORE = 0.6


class ShapeGate:
    def __init__(self, confirm_ms: float = CONFIRM_MS, release_ms: float = RELEASE_MS,
                 cooldown_ms: float = COOLDOWN_MS, min_score: float = MIN_SCORE):
        self.confirm_ms = confirm_ms
        self.release_ms = release_ms
        self.cooldown_ms = cooldown_ms
        self.min_score = min_score
        self.reset()

    def reset(self):
        self.active = None
        self._candidate = None      # (label, since)
        self._absent_since = None
        self._cooldown_until = float('-inf')

    def _end(self, t_ms: float):
        self.active = None
        self._absent_since = None
        self._candidate = None
        self._cooldown_until = t_ms + self.cooldown_ms

    def lost(self, t_ms: float):
        if self.active is not None:
            self._end(t_ms)
        self._candidate = None
        return None

    def step(self, t_ms: float, label: str, score: float, still: bool = True):
        """Feed one frame; returns the active shape or None."""
        valid = bool(label) and label != NONE and score >= self.min_score
        if self.active is not None:
            if valid and label == self.active:
                self._absent_since = None
            else:
                if self._absent_since is None:
                    self._absent_since = t_ms
                if t_ms - self._absent_since >= self.release_ms:
                    self._end(t_ms)
            return self.active
        if t_ms < self._cooldown_until or not valid or not still:
            self._candidate = None
            return None
        if self._candidate is None or self._candidate[0] != label:
            self._candidate = (label, t_ms)
        if t_ms - self._candidate[1] >= self.confirm_ms:
            self.active = label
            self._candidate = None
            self._absent_since = None
        return self.active
