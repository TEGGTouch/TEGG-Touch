"""
TEGG Touch - engine/finger_learn.py
「自己录制」 finger actions: learn left-click / right-click / scroll from a guided recording of the
user's own hand — any finger, any motion, a hand that can not open fully — as long as it can be
recognised reliably. Pure logic (no Qt), unit-tested; the guided recording is views/finger_wizard.py.

Recording (takes, each a list of frames {t, sample, palm, size, w, h}):
  rest      hand gripping, still            ─┐ negatives: nothing may fire here
  move      hand gripping, moving normally   │
  open      opening the hand and gripping again (lifting the mouse), a few times ─┘
  left      the user's left-click motion, once per beep (6 beeps)
  right     the user's right-click motion, once per beep
  pose      the user's scroll hand shape, held still
  pose_move the scroll shape held while moving the hand forward / back

Features (19, rotation-free, palm units): the five finger lengths, the five tip-to-wrist reaches,
the four gaps between neighbouring tips, and each tip's depth against its own knuckle (half weight).

Clicks: a motion is a burst of feature change. Its *signature* is the typical change vector at the
burst's fastest moment (≈ 66 ms), learnt from the bursts in the take; at run time a frame whose
change points the same way (cosine) and is big enough (projection onto the signature) fires that
action. Threshold and cosine are searched on the recording itself: every motion found, nothing in
rest / move, no left↔right confusion.
Scroll: the held shape is told from the user's normal hand by nearest-neighbour distance to the
recorded shape vs to everything else; held SCROLL_HOLD_MS, then hand travel along the fingers
scrolls (same as the preset).
"""

from __future__ import annotations

import math

from engine.finger_actions import FingerResult, INDEX, MIDDLE, preset_open

MODEL_VERSION = 1
LAG_MS = 60                # change measured over this long
COOLDOWN_MS = 300
TAP_FREEZE_MS = 120
SCROLL_HOLD_MS = 250
REGRIP_MS = 300            # after the hand closes again (lifted mouse put down) no click for this long
MIN_BURSTS = 3
ACTIONS = {'left': INDEX, 'right': MIDDLE}     # recording take → the action slot it drives (tap_index / tap_middle)
_TIPS = (4, 8, 12, 16, 20)
_BASES = (1, 5, 9, 13, 17)


def _pt(s, i):
    return s[3 * i], s[3 * i + 1], s[3 * i + 2]


def features(sample) -> list:
    f = []
    for b, t in zip(_BASES, _TIPS):
        a, c = _pt(sample, b), _pt(sample, t)
        f.append(math.hypot(a[0] - c[0], a[1] - c[1]))
    for t in _TIPS:
        c = _pt(sample, t)
        f.append(math.hypot(c[0], c[1]))
    for t1, t2 in zip(_TIPS, _TIPS[1:]):
        a, c = _pt(sample, t1), _pt(sample, t2)
        f.append(math.hypot(a[0] - c[0], a[1] - c[1]))
    for b, t in zip(_BASES, _TIPS):
        f.append(0.5 * (_pt(sample, t)[2] - _pt(sample, b)[2]))
    return f


def _sub(a, b):
    return [x - y for x, y in zip(a, b)]


def _dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def _norm(a):
    return math.sqrt(_dot(a, a))


def _scaled(f, scale):
    return [x / s for x, s in zip(f, scale)]


def _segments(frames):
    """Frames the way the mapper sees them: open-hand frames (finger actions off) dropped, and the
    first REGRIP_MS after the hand closes again left out of click detection."""
    out, current, was_open, closed_at = [], [], False, None
    for fr in frames:
        was_open = preset_open(fr['sample'], was_open)
        if was_open:
            if current:
                out.append(current)
            current, closed_at = [], None
            continue
        if closed_at is None:
            closed_at = fr['t']
        current.append(fr)
    if current:
        out.append(current)
    return out


def _velocities(frames, scale):
    """[(t, change vector over ~LAG_MS)] for one take (scaled features), open-hand frames skipped."""
    out = []
    for i, seg in enumerate(_segments(frames)):
        start = seg[0]['t'] + (REGRIP_MS if i or seg is not frames else 0)
        out += [(t, v) for t, v in _velocities_run(seg, scale) if t >= start]
    return out


def _velocities_run(frames, scale):
    feats = [(fr['t'], _scaled(features(fr['sample']), scale)) for fr in frames]
    out = []
    j = 0
    for i, (t, f) in enumerate(feats):
        while j < i and t - feats[j + 1][0] >= LAG_MS:
            j += 1
        if j < i and t - feats[j][0] >= LAG_MS * 0.6:
            out.append((t, _sub(f, feats[j][1])))
    return out


def _bursts(vel, floor, gap_ms=250):
    """Local maxima of change speed above floor, at least gap_ms apart (strongest kept)."""
    speeds = [(_norm(v), t, v) for t, v in vel]
    peaks = []
    for i in range(1, len(speeds) - 1):
        s, t, v = speeds[i]
        if s > floor and s >= speeds[i - 1][0] and s >= speeds[i + 1][0]:
            peaks.append((s, t, v))
    peaks.sort(reverse=True)
    kept = []
    for s, t, v in peaks:
        if all(abs(t - k[1]) >= gap_ms for k in kept):
            kept.append((s, t, v))
    return sorted(kept, key=lambda k: k[1])


def _signature(bursts):
    """Typical direction of the bursts. A motion has two strokes (there and back) pointing opposite
    ways; keep the more frequent stroke (ties: the stronger)."""
    dim = len(bursts[0][2])
    u = [1.0] * dim
    for _ in range(30):                                   # power iteration on sum of outer products
        w = [0.0] * dim
        for _s, _t, v in bursts:
            p = _dot(v, u)
            w = [a + p * b for a, b in zip(w, v)]
        n = _norm(w) or 1.0
        u = [a / n for a in w]
    pos = [v for _s, _t, v in bursts if _dot(v, u) > 0]
    neg = [v for _s, _t, v in bursts if _dot(v, u) <= 0]
    group = pos if (len(pos), sum(_dot(v, u) for v in pos)) >= (len(neg), -sum(_dot(v, u) for v in neg)) else neg
    return [sum(c) / len(group) for c in zip(*group)], len(group)


def _detect(vel, sigs, theta, cos_min):
    """Replay: [(t, action)] with cooldown, picking the best-matching signature."""
    events, cool = [], -1e9
    for t, v in vel:
        if t < cool:
            continue
        nv = _norm(v)
        if nv == 0:
            continue
        best = None
        for name, sig in sigs.items():
            ss = _dot(sig, sig)
            score = _dot(v, sig) / ss
            cos = _dot(v, sig) / (nv * math.sqrt(ss))
            if score >= theta and cos >= cos_min and (best is None or cos > best[1]):
                best = (name, cos)
        if best:
            events.append((t, best[0]))
            cool = t + COOLDOWN_MS
    return events


def _pose_vec(sample, mu, scale):
    return [(x - m) / s for x, m, s in zip(features(sample), mu, scale)]


def _nearest(v, pool):
    return min(_norm(_sub(v, p)) for p in pool) if pool else 1e9


def _thin(seq, n):
    if len(seq) <= n:
        return list(seq)
    step = len(seq) / n
    return [seq[int(i * step)] for i in range(n)]


def train(takes: dict, beeps: int = 6, focus: str | None = None) -> tuple[dict | None, dict]:
    """takes: 'rest', 'move', 'open' (the normal hand, needed) plus any of 'left', 'right', 'pose' +
    'pose_move' — each motion is recorded on its own, in any order. focus: the item just recorded
    ('left' / 'right' / 'scroll'), blamed when two click motions turn out too alike.
    → (model with the items that passed, or None; report). report[item] = {..., 'ok': bool} for each
    recorded item, 'problems': [(item, text)], 'ok': every recorded item passed."""
    report = {'ok': False, 'problems': []}
    base = [fr for k in ('rest', 'move') for fr in takes.get(k, [])]
    if len(base) < 30:
        report['problems'].append(('base', '平时握着 / 移动的录制太短或没看到手，请重录这一步。'))
        return None, report
    everything = [fr for frames in takes.values() for fr in frames]
    allf = [features(fr['sample']) for fr in everything]
    mu = [sum(c) / len(allf) for c in zip(*allf)]
    scale = [max(0.02, math.sqrt(sum((x - m) ** 2 for x in c) / len(c))) for c, m in zip(zip(*allf), mu)]
    vel = {k: _velocities(frames, scale) for k, frames in takes.items() if frames}
    noise = sorted(_norm(v) for k in ('rest', 'move') for _t, v in vel.get(k, []))
    floor = max(0.5, 2.0 * noise[int(0.95 * (len(noise) - 1))]) if noise else 0.5

    # clicks: each recorded motion on its own
    sigs = {}
    for take in ('left', 'right'):
        if not takes.get(take):
            continue
        bursts = _bursts(vel.get(take, []), floor)
        report[take] = {'found': len(bursts), 'expected': beeps, 'hits': 0, 'ok': False}
        if len(bursts) < MIN_BURSTS:
            report['problems'].append((take, '没认出这个动作：幅度再大一点、快一点，或者换一根更好动的手指。'))
            continue
        sig, n = _signature(bursts)
        sigs[take] = sig
        report[take]['found'] = n

    best = None
    if sigs:
        need = max(MIN_BURSTS, math.ceil(0.7 * beeps))
        for theta in (0.3, 0.4, 0.5, 0.6, 0.7):
            for cos_min in (0.5, 0.6, 0.7, 0.8):
                hits = {t: 0 for t in sigs}
                false = {t: 0 for t in sigs}
                cross = {t: 0 for t in sigs}
                for take, frames_v in vel.items():
                    ev = _detect(frames_v, sigs, theta, cos_min)
                    for _t, action in ev:
                        if take == action:
                            hits[action] += 1
                        elif take in sigs:
                            cross[action] += 1
                        elif take in ('rest', 'move', 'open'):
                            false[action] += 1
                    if take in ('pose', 'pose_move'):         # a slip into the scroll shape is tolerated once
                        for action in sigs:
                            n = sum(1 for _t, a in ev if a == action)
                            false[action] += max(0, n - 1)
                passed = {t: min(beeps, hits[t]) >= need and false[t] == 0 and cross[t] <= 1 for t in sigs}
                score = (sum(passed.values()), sum(min(beeps, h) for h in hits.values())
                         - 4 * sum(false.values()) - 2 * sum(cross.values()), -theta)
                if best is None or score > best[0]:
                    best = (score, theta, cos_min, hits, false, cross, passed)
        _score, theta, cos_min, hits, false, cross, passed = best
        for take in sigs:
            report[take].update(hits=min(beeps, hits[take]), false=false[take], ok=passed[take])
            if false[take]:
                report['problems'].append((take, f'平时握着、移动或张开手时会误触（{false[take]} 次）：动作做得更明显一些再录。'))
            elif cross[take] > 1:
                report['problems'].append((take, '左右键会互相认错：换一根手指或换一种动作。'))
            elif not passed[take]:
                report['problems'].append((take, f'{min(beeps, hits[take])}/{beeps} 次被认出：每次做得一样一些、幅度大一点再录。'))
        if all(report[t]['ok'] for t in ('left', 'right') if t in sigs) and len(sigs) == 2:
            a, b = sigs['left'], sigs['right']
            similarity = _dot(a, b) / (_norm(a) * _norm(b))
            report['similarity'] = round(similarity, 2)
            if similarity > 0.8:
                blamed = focus if focus in sigs else 'right'
                report[blamed]['ok'] = False
                report['problems'].append((blamed, '和另一个键的动作太像，会互相认错：换一根手指或换一种动作再录。'))

    # scroll shape (only when recorded)
    pose_model = None
    if takes.get('pose') or takes.get('pose_move'):
        report['scroll'] = {'recall': 0.0, 'ok': False}
        pose_frames = takes.get('pose', [])[8:] + takes.get('pose_move', [])
        if len(pose_frames) >= 20:
            neg_frames = [fr for k in ('rest', 'move', 'open', 'left', 'right') for fr in takes.get(k, [])]
            pos = _thin([_pose_vec(fr['sample'], mu, scale) for fr in pose_frames], 60)
            neg = _thin([_pose_vec(fr['sample'], mu, scale) for fr in neg_frames], 300)
            hold = max(3, int(SCROLL_HOLD_MS / 33))
            chosen = None
            for margin in (0.9, 0.8, 0.7, 0.6, 0.5):
                longest = 0
                for k in ('rest', 'move', 'open', 'left', 'right'):
                    run = 0
                    for fr in takes.get(k, []):
                        v = _pose_vec(fr['sample'], mu, scale)
                        run = run + 1 if _nearest(v, pos) < margin * _nearest(v, neg) else 0
                        longest = max(longest, run)
                moving = takes.get('pose_move', [])
                recall = (sum(1 for fr in moving if _nearest(_pose_vec(fr['sample'], mu, scale), pos)
                              < margin * _nearest(_pose_vec(fr['sample'], mu, scale), neg)) / len(moving)) if moving else 0.0
                if longest < hold and recall >= 0.7:
                    chosen = (margin, recall)
                    break
            if chosen:
                pose_model = {'pos': [[round(x, 3) for x in v] for v in pos],
                              'neg': [[round(x, 3) for x in v] for v in neg], 'margin': chosen[0]}
                report['scroll'] = {'recall': round(chosen[1], 2), 'ok': True}
            else:
                report['problems'].append(('pose', '滚动手势和平时的手太像，或者移动时没认出来：换一个更明显的手势再录。'))
        else:
            report['problems'].append(('pose', '滚动手势没录到（没看到手），请重录这一步。'))

    # the click just recorded spoils one recorded earlier (they get confused): keep the earlier one, blame the new
    other = {'left': 'right', 'right': 'left'}.get(focus)
    if other in report and focus in report and not report[other]['ok']:
        alt_model, alt_report = train({k: v for k, v in takes.items() if k != focus}, beeps)
        if alt_report.get(other, {}).get('ok'):
            report[other] = alt_report[other]
            report[focus]['ok'] = False
            report['problems'] = [(k, t) for k, t in report['problems'] if k not in (other, focus)]
            report['problems'].append((focus, '和另一个键的动作太像，会互相认错：换一根手指或换一种动作再录。'))
            report['ok'] = False
            return alt_model, report

    good = {t: sigs[t] for t in sigs if report[t]['ok']}
    report['ok'] = not report['problems']
    if not good and pose_model is None:
        return None, report
    model = {'version': MODEL_VERSION, 'mu': [round(x, 4) for x in mu], 'scale': [round(x, 4) for x in scale],
             'taps': {ACTIONS[t]: [round(x, 4) for x in good[t]] for t in good},
             'theta': best[1] if best else 0.5, 'cos': best[2] if best else 0.7, 'pose': pose_model}
    return model, report


def model_items(model) -> set:
    """Which of 'left', 'right', 'scroll' a model can do."""
    if not model_ok(model):
        return set()
    items = {t for t, slot in ACTIONS.items() if slot in (model.get('taps') or {})}
    if model.get('pose'):
        items.add('scroll')
    return items


def model_ok(model) -> bool:
    return (isinstance(model, dict) and model.get('version') == MODEL_VERSION
            and isinstance(model.get('mu'), list) and len(model['mu']) == 19
            and isinstance(model.get('scale'), list) and len(model['scale']) == 19)


class LearnedFingers:
    """Same interface as finger_actions.FingerTracker, driven by a trained model."""

    def __init__(self, model: dict):
        self.model = model
        self.scale = model['scale']
        self.mu = model['mu']
        self.sigs = {k: v for k, v in (model.get('taps') or {}).items() if k in (INDEX, MIDDLE)}
        self.pose = model.get('pose')
        self.reset()

    def reset(self):
        self.hist = []
        self.cool_until = 0.0
        self.freeze_until = 0.0
        self.pose_since = None
        self.scrolling = False
        self.scroll_pos = None

    def _is_pose(self, sample, keep=False):
        if not self.pose:
            return False
        v = _pose_vec(sample, self.mu, self.scale)
        margin = self.pose['margin'] * (1.15 if keep else 1.0)
        return _nearest(v, self.pose['pos']) < margin * _nearest(v, self.pose['neg'])

    def update(self, t_ms, sample, palm=(0.0, 0.0), palm_size=0.0, aspect=4 / 3, scroll=True, step=0.12) -> FingerResult:
        out = FingerResult()
        if not sample or len(sample) < 63:
            return out
        f = _scaled(features(sample), self.scale)
        self.hist.append((t_ms, f))
        while len(self.hist) > 2 and t_ms - self.hist[1][0] >= LAG_MS:
            self.hist.pop(0)

        if self.scrolling:
            if not scroll or not self._is_pose(sample, keep=True):
                self.scrolling = False
                self.scroll_pos = None
                self.pose_since = None
                self.cool_until = t_ms + COOLDOWN_MS
        elif scroll and self._is_pose(sample):
            self.pose_since = self.pose_since if self.pose_since is not None else t_ms
            if t_ms - self.pose_since >= SCROLL_HOLD_MS:
                self.scrolling = True
        else:
            self.pose_since = None
        if self.scrolling:
            out.scrolling = out.freeze = True
            if palm_size > 0:
                hx, hy = sample[27], sample[28]                  # wrist → middle-finger root
                norm = math.hypot(hx, hy) or 1.0
                pos = (palm[0] * aspect * hx + palm[1] * hy) / norm / palm_size
                if self.scroll_pos is None:
                    self.scroll_pos = pos
                notches = int((pos - self.scroll_pos) / step)
                if notches:
                    out.wheel = notches
                    self.scroll_pos += notches * step
            return out
        if self.pose_since is not None:
            out.freeze = True
            return out

        old_t, old = self.hist[0]
        if self.sigs and t_ms >= self.cool_until and t_ms - old_t >= LAG_MS * 0.6:
            hit = _detect([(t_ms, _sub(f, old))], {('left' if k == INDEX else 'right'): s for k, s in self.sigs.items()},
                          self.model.get('theta', 0.5), self.model.get('cos', 0.7))
            if hit:
                out.taps.append(ACTIONS[hit[0][1]])
                self.cool_until = t_ms + COOLDOWN_MS
                self.freeze_until = t_ms + TAP_FREEZE_MS
        out.freeze = t_ms < self.freeze_until
        return out
