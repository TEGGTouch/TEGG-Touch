"""Which detected hand is the user's "left" and which is "right".

With an overhead camera MediaPipe's own Left/Right label is unproven, so the default
splits by position: with two hands the one further left in the (rotated / mirrored)
picture is "left". A single hand keeps the slot it had a moment ago when it is still
near where that slot was last seen, so it does not swap identity when it crosses the
middle of the picture; otherwise it takes the half it is in.

The "label" mode trusts MediaPipe's label instead (through the label map learned in
calibration, e.g. {"Left": "right"} for a camera that sees the backs of the hands),
falling back to the position rule when both hands carry the same label.
"single:left" / "single:right": the user calibrated one hand only; whatever hand is
seen is that hand (the one nearest to where it was last seen when two show up).
"""

from __future__ import annotations

SLOTS = ('left', 'right')
KEEP_MS = 400          # a slot is remembered this long after its hand disappears
KEEP_DISTANCE = 0.25   # ... and claims a single hand within this distance (image widths)


class HandTracker:
    def __init__(self, mode: str = 'position', label_map=None):
        valid = ('position', 'label', 'single:left', 'single:right')
        self.mode = mode if mode in valid else 'position'
        self.label_map = dict(label_map or {'Left': 'left', 'Right': 'right'})
        self._last = {}    # slot -> (t_ms, x, y)

    def _slot_of(self, label):
        return self.label_map.get(label)

    def reset(self):
        self._last.clear()

    def _nearest_recent(self, x: float, y: float, t_ms: float):
        """The slot this single hand most likely is: among slots seen recently and close
        enough, the most recently seen one wins (continuity), then the nearest."""
        best, best_key = None, None
        for slot, (seen, lx, ly) in self._last.items():
            if t_ms - seen > KEEP_MS:
                continue
            d = ((x - lx) ** 2 + (y - ly) ** 2) ** 0.5
            if d >= KEEP_DISTANCE:
                continue
            key = (-seen, d)
            if best_key is None or key < best_key:
                best, best_key = slot, key
        return best

    def assign(self, hands: list, t_ms: float) -> dict:
        """hands: objects with .x, .y (palm, 0..1 of the picture) and .label ('Left'/'Right').
        Returns {slot: hand}."""
        hands = list(hands)[:2]
        result = {}
        if self.mode.startswith('single:') and hands:
            slot = self.mode.split(':', 1)[1]
            last = self._last.get(slot)
            if last is not None and len(hands) > 1:
                hands.sort(key=lambda h: (h.x - last[1]) ** 2 + (h.y - last[2]) ** 2)
            result = {slot: hands[0]}
        elif len(hands) == 2:
            a, b = hands
            slots = {self._slot_of(a.label), self._slot_of(b.label)}
            if self.mode == 'label' and slots == {'left', 'right'}:
                result = {self._slot_of(h.label): h for h in hands}
            else:
                a, b = sorted(hands, key=lambda h: h.x)
                result = {'left': a, 'right': b}
        elif len(hands) == 1:
            hand = hands[0]
            slot = self._nearest_recent(hand.x, hand.y, t_ms)
            if slot is None:
                if self.mode == 'label' and self._slot_of(hand.label):
                    slot = self._slot_of(hand.label)
                else:
                    slot = 'left' if hand.x < 0.5 else 'right'
            result = {slot: hand}
        for slot, hand in result.items():
            self._last[slot] = (t_ms, hand.x, hand.y)
        return result
