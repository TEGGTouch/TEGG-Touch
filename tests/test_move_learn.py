"""engine/move_learn.py — move mode's 「自己录制」 (grip / ready / reset) — and its use in CameraMapper."""

import dataclasses
import os
import random
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'addon_src'))

from core import camera_profile  # noqa: E402
from engine.camera_mapper import CameraMapper  # noqa: E402
from engine.move_learn import RESET_HOLD_MS, MovePoses, model_ok, train  # noqa: E402
from video_assist.model import HandInfo, HandsSnapshot  # noqa: E402


def pose(gap, thumb, tilt=0.0, rng=None, noise=0.01):
    """63 numbers: fingertips 8/12/16/20 in a row `gap` apart (tilt squeezes them), thumb tip `thumb`
    from the index knuckle, some jitter."""
    rng = rng or random.Random(1)
    pts = [(0.0, 0.0)] * 21
    pts[5], pts[9], pts[13], pts[17] = (0.0, -1.0), (0.3, -1.0), (0.6, -1.0), (0.9, -1.0)
    pts[1] = (-0.3, -0.4)
    pts[4] = (thumb, -1.0)
    for k, i in enumerate((8, 12, 16, 20)):
        pts[i] = (k * gap * (1.0 - tilt), -2.0)
    for k, i in enumerate((6, 10, 14, 18)):
        pts[i] = (k * 0.3, -1.5)
    return [v + rng.uniform(-noise, noise) for p in pts for v in (p[0], p[1], 0.0)]


def frames(make, n, t0=0.0, seed=1):
    rng = random.Random(seed)
    return [{'t': t0 + i * 33.0, 'sample': make(rng)} for i in range(n)]


def good_takes():
    return {'grip': frames(lambda r: pose(0.37, 0.45, rng=r), 100),
            'ready': frames(lambda r: pose(0.40, 0.77, tilt=r.uniform(0, 0.3), rng=r), 250, seed=2),
            'reset': frames(lambda r: pose(0.60, 0.80, rng=r), 120, seed=3)}


class TrainTests(unittest.TestCase):
    def test_three_clear_states_learn_and_classify(self):
        model, report = train(good_takes())
        self.assertTrue(report['ok'], report)
        self.assertTrue(model_ok(model))
        poses = MovePoses(model)
        rng = random.Random(9)
        self.assertEqual(poses.classify(pose(0.37, 0.45, rng=rng)), 'grip')
        self.assertEqual(poses.classify(pose(0.40, 0.77, tilt=0.2, rng=rng)), 'ready')
        self.assertEqual(poses.classify(pose(0.60, 0.80, rng=rng)), 'reset')

    def test_short_take_is_reported(self):
        takes = good_takes()
        takes['reset'] = takes['reset'][:5]
        model, report = train(takes)
        self.assertIsNone(model)
        self.assertIn(('reset', 'short'), report['problems'])

    def test_reset_like_the_ready_hand_fails(self):
        takes = good_takes()
        takes['reset'] = frames(lambda r: pose(0.40, 0.77, tilt=r.uniform(0, 0.3), rng=r), 120, seed=5)
        model, report = train(takes)
        self.assertIsNone(model)
        codes = {code for _item, code in report['problems']}
        self.assertTrue(codes & {'false_reset', 'reset_missed'}, report)

    def test_model_ok_rejects_junk(self):
        self.assertFalse(model_ok(None))
        self.assertFalse(model_ok({'version': 1, 'kind': 'move', 'scale': [1.0], 'pools': {}}))
        model, _ = train(good_takes())
        broken = dict(model, pools=dict(model['pools'], reset=[[1.0, 2.0]]))
        self.assertFalse(model_ok(broken))

    def test_calibration_keeps_the_model_and_follows_the_switch(self):
        model, _ = train(good_takes())
        cal = camera_profile.normalize_calibration({'move': {'right': {'use': 'own', 'model': model, 'recorded': 'x'},
                                                             'left': {'use': 'own', 'model': {'bad': 1}}}})
        self.assertEqual(camera_profile.move_models(cal), {'left': None, 'right': model})
        cal['move']['right']['use'] = 'default'
        self.assertIsNone(camera_profile.move_models(cal)['right'])
        self.assertEqual(camera_profile.default_calibration()['move']['left']['use'], 'default')


class MapperWithOwnPosesTests(unittest.TestCase):
    def setUp(self):
        model, report = train(good_takes())
        self.assertTrue(report['ok'])
        self.m = CameraMapper({'enabled': True, 'mode': 'always',
                               'hands': {'left': {'role': 'gestures', 'enabled': False}, 'right': {'role': 'move'}}},
                              move_models={'right': model})
        self.t, self.seq, self.edges = 10.0, 0, []
        self.rng = random.Random(4)

    def feed(self, sample_fn, n, y=0.5):
        out = None
        for _ in range(n):
            self.t += 0.033
            self.seq += 1
            h = HandInfo(slot='right', present=True, palm=(0.5, y), palm_size=0.2, t_ms=self.t * 1000,
                         sample=tuple(sample_fn()), own_pose=False)
            out = self.m.update(HandsSnapshot(seq=self.seq, t_ms=self.t * 1000, width=640, height=480, status='ready',
                                              hands={'left': HandInfo('left'), 'right': h}), self.t, 0)
            self.edges.extend(out.edges)
        return out

    def test_own_ready_moves_own_reset_recentres(self):
        ready = lambda: pose(0.40, 0.77, tilt=self.rng.uniform(0, 0.3), rng=self.rng)  # noqa: E731
        out = self.feed(ready, 10)
        self.assertEqual(out.status['right']['state'], 'active')
        self.feed(ready, 3, y=0.2)
        self.assertEqual(self.edges, [('w', 'p')])
        self.edges = []
        out = self.feed(lambda: pose(0.60, 0.80, rng=self.rng), int(RESET_HOLD_MS / 33) + 2, y=0.2)
        self.assertEqual(self.edges, [('w', 'r')])
        self.assertEqual(out.status['right']['state'], 'reset')

    def test_own_grip_then_lift_takes_a_new_centre(self):
        out = self.feed(lambda: pose(0.37, 0.45, rng=self.rng), 20)
        self.assertEqual(out.status['right']['state'], 'active')
        out = self.feed(lambda: pose(0.40, 0.77, rng=self.rng), 12, y=0.36)
        self.assertEqual(self.edges, [])
        self.assertEqual(out.status['right']['state'], 'active')


if __name__ == '__main__':
    unittest.main()
