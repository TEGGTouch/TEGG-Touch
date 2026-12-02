"""One Euro filter (Casiez 2012), ported from conducTEGG packages/core/src/oneEuro.ts.

Strong smoothing while slow (removes jitter), opens up while fast (follows the hand).
cutoff = min_cutoff + beta * |speed|. Units follow the input; we feed pixels so the
paper's starting values apply regardless of the camera resolution.
"""

from __future__ import annotations

import math

DEFAULT_MIN_CUTOFF = 1.0
DEFAULT_BETA = 0.007
DEFAULT_D_CUTOFF = 1.0


def _alpha(cutoff_hz: float, dt_s: float) -> float:
    tau = 1.0 / (2 * math.pi * cutoff_hz)
    return 1.0 / (1.0 + tau / dt_s)


class OneEuroFilter:
    def __init__(self, min_cutoff: float = DEFAULT_MIN_CUTOFF, beta: float = DEFAULT_BETA,
                 d_cutoff: float = DEFAULT_D_CUTOFF):
        self.min_cutoff = min_cutoff
        self.beta = beta
        self.d_cutoff = d_cutoff
        self.reset()

    def reset(self):
        self._x = None
        self._dx = 0.0
        self._t = None

    def filter(self, value: float, t_ms: float) -> float:
        if self._x is None or self._t is None:
            self._x, self._t = value, t_ms
            return value
        dt = (t_ms - self._t) / 1000.0
        if dt <= 0:
            return self._x
        self._t = t_ms
        raw_dx = (value - self._x) / dt
        self._dx += _alpha(self.d_cutoff, dt) * (raw_dx - self._dx)
        cutoff = self.min_cutoff + self.beta * abs(self._dx)
        self._x += _alpha(cutoff, dt) * (value - self._x)
        return self._x


class PointFilter:
    """Filters a 2D point given in pixels."""

    def __init__(self, **params):
        self.x = OneEuroFilter(**params)
        self.y = OneEuroFilter(**params)

    def reset(self):
        self.x.reset()
        self.y.reset()

    def filter(self, px: float, py: float, t_ms: float) -> tuple[float, float]:
        return self.x.filter(px, t_ms), self.y.filter(py, t_ms)
