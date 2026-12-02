"""Custom gestures: k-nearest-neighbour classification (ported from conducTEGG
packages/core/src/classifier.ts).

The recorded samples are the model, so a gesture works as soon as it is recorded.
A sample is one frame's 21 landmarks normalised by geometry.normalize_hand (63
numbers). Distance = RMS over the 21 points in palm units, z down-weighted.
Three guards against forcing every movement into some gesture:
  1. "random movement" negatives take part in the vote; if they win -> None;
  2. every gesture has its own radius (from its own spread); a frame further than
     that from the winner's nearest sample -> None;
  3. the winner's vote share must be high enough.
evaluate() runs leave-one-out cross-validation for an accuracy estimate and the
gesture it is most often confused with ("similar gesture" warning).

Also PoseClassifier: the user's own "grip" vs "open hand" for one hand (calibration),
nearest-neighbour with hysteresis.
"""

from __future__ import annotations

import math

NONE = 'None'
NONE_CLASS = '__none__'
POINTS = 21
DEFAULTS = dict(k=5, z_weight=0.5, radius_factor=2.5, min_radius=0.12, max_radius=0.6,
                default_radius=0.3, min_vote_share=0.6, neighbor_exclude=6)


def sample_distance(a, b, z_weight: float = DEFAULTS['z_weight']) -> float:
    total = 0.0
    for i in range(0, POINTS * 3, 3):
        dx = a[i] - b[i]
        dy = a[i + 1] - b[i + 1]
        dz = (a[i + 2] - b[i + 2]) * z_weight
        total += dx * dx + dy * dy + dz * dz
    return math.sqrt(total / POINTS)


def _quantile(xs, q):
    s = sorted(xs)
    return s[min(len(s) - 1, int(q * len(s)))]


class ClassifyResult:
    __slots__ = ('label', 'score', 'nearest', 'similarity')

    def __init__(self, label=NONE, score=0.0, nearest=math.inf, similarity=None):
        self.label, self.score, self.nearest = label, score, nearest
        self.similarity = similarity or {}


class GestureClassifier:
    """gestures: [(id, samples)], negatives: [sample]. Labels are the gesture ids."""

    def __init__(self, gestures, negatives=(), **params):
        self.p = dict(DEFAULTS, **params)
        self.names = [gid for gid, _ in gestures]
        self._entries = []          # (label, vec, index)
        for gid, samples in gestures:
            for index, s in enumerate(samples):
                self._entries.append((gid, tuple(s), index))
        for index, s in enumerate(negatives):
            self._entries.append((NONE_CLASS, tuple(s), index))
        self._radius = {name: self._compute_radius(name) for name in self.names}

    @property
    def empty(self) -> bool:
        return not self.names

    def radius_of(self, name) -> float:
        return self._radius.get(name, self.p['default_radius'])

    def classify(self, sample) -> ClassifyResult:
        return self._classify(sample, None)

    def evaluate(self) -> list:
        """[{id, samples, accuracy (None if too few), confused_with, confused_rate, radius}]"""
        out = []
        for name in self.names:
            own = [e for e in self._entries if e[0] == name]
            radius = self.radius_of(name)
            if len(own) < self.p['neighbor_exclude'] * 2 + 2:
                out.append({'id': name, 'samples': len(own), 'accuracy': None, 'confused_with': None,
                            'confused_rate': 0.0, 'radius': radius})
                continue
            correct, wrong = 0, {}
            for e in own:
                r = self._classify(e[1], e)
                if r.label == name:
                    correct += 1
                else:
                    wrong[r.label] = wrong.get(r.label, 0) + 1
            confused, worst = None, 0
            for label, n in wrong.items():
                if n > worst:
                    confused, worst = label, n
            out.append({'id': name, 'samples': len(own), 'accuracy': correct / len(own),
                        'confused_with': confused, 'confused_rate': worst / len(own), 'radius': radius})
        return out

    def _excluded(self, e, skip) -> bool:
        return skip is not None and e[0] == skip[0] and abs(e[2] - skip[2]) <= self.p['neighbor_exclude']

    def _classify(self, sample, skip) -> ClassifyResult:
        p = self.p
        if self.empty:
            return ClassifyResult(similarity={n: 0.0 for n in self.names})
        dists, nearest_of = [], {}
        for e in self._entries:
            if self._excluded(e, skip):
                continue
            d = sample_distance(sample, e[1], p['z_weight'])
            dists.append((d, e[0]))
            if d < nearest_of.get(e[0], math.inf):
                nearest_of[e[0]] = d
        if not dists:
            return ClassifyResult(similarity={n: 0.0 for n in self.names})
        dists.sort(key=lambda x: x[0])
        votes, total = {}, 0.0
        for d, label in dists[:p['k']]:
            w = 1.0 / (d + 0.02)
            votes[label] = votes.get(label, 0.0) + w
            total += w
        winner, best = NONE_CLASS, -1.0
        for label, w in votes.items():
            if w > best:
                winner, best = label, w
        similarity = {n: max(0.0, 1 - nearest_of.get(n, math.inf) / self.radius_of(n)) for n in self.names}
        nearest = dists[0][0]
        share = best / total
        if winner == NONE_CLASS or share < p['min_vote_share']:
            return ClassifyResult(NONE, 0.0, nearest, similarity)
        if nearest_of.get(winner, math.inf) > self.radius_of(winner):
            return ClassifyResult(NONE, 0.0, nearest, similarity)
        return ClassifyResult(winner, share, nearest, similarity)

    def _compute_radius(self, name) -> float:
        p = self.p
        own = [e for e in self._entries if e[0] == name]
        nn = []
        for a in own:
            best = math.inf
            for b in own:
                if a is b or self._excluded(b, a):
                    continue
                best = min(best, sample_distance(a[1], b[1], p['z_weight']))
            if best < math.inf:
                nn.append(best)
        if len(nn) < 5:
            return p['default_radius']
        return min(p['max_radius'], max(p['min_radius'], _quantile(nn, 0.9) * p['radius_factor']))


class PoseClassifier:
    """The user's own grip vs open hand (recorded in calibration).
    open when the nearest open sample is clearly nearer than the nearest grip sample;
    hysteresis keeps it from flickering in between."""

    def __init__(self, grip, open_, margin: float = 0.15):
        self.grip = [tuple(s) for s in grip]
        self.open = [tuple(s) for s in open_]
        self.margin = margin
        self.state = False

    @property
    def ready(self) -> bool:
        return bool(self.grip) and bool(self.open)

    def openness(self, sample) -> float:
        """0 = like the grip, 1 = like the open hand."""
        dg = min(sample_distance(sample, s) for s in self.grip)
        do = min(sample_distance(sample, s) for s in self.open)
        return dg / (dg + do) if dg + do > 0 else 0.5

    def update(self, sample) -> tuple[float, bool]:
        value = self.openness(sample)
        threshold = 0.5 - self.margin / 2 if self.state else 0.5 + self.margin / 2
        self.state = value >= threshold
        return value, self.state
