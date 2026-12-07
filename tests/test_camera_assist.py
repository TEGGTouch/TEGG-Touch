"""Camera Assist (摄像头辅助): add-on recognition logic, mapping rules, add-on install
and profile config. No camera, MediaPipe or network is needed (the privacy patch test
runs only when the development add-on is present)."""

import dataclasses
import io
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
import zipfile
from types import SimpleNamespace
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'addon_src'))

from video_assist import geometry  # noqa: E402
from video_assist.gestures import ShapeGate  # noqa: E402
from video_assist.model import HandInfo, HandsSnapshot  # noqa: E402
from video_assist.processing import LOST_MS, SlotProcessor  # noqa: E402
from video_assist.recognizer import RecognizedHand  # noqa: E402
from video_assist.tracker import HandTracker  # noqa: E402
from video_assist.worker import HandWorker  # noqa: E402

from PyQt6.QtWidgets import QApplication  # noqa: E402

from core import addons  # noqa: E402
from engine.camera_mapper import (CameraMapper, GRIP_MS, LOST_KEEP_MS, RESET_HOLD_MS, STABLE_MS, air_mouse_gain, normalize_config,  # noqa: E402
                                  uses_gamepad)

app = QApplication.instance() or QApplication([])   # 必须保存引用, 否则立即被回收、后续建窗口崩溃


# ── helpers ──────────────────────────────────────────────────────────────

def flat_hand(cx=0.5, cy=0.5, size=0.2, spread=1.9):
    """21 landmarks of a flat hand pointing up; spread = fingertip reach in palm sizes."""
    lm = [(cx, cy, 0.0)] * 21
    wrist = (cx, cy + size * 0.5, 0.0)
    lm = list(lm)
    lm[0] = wrist
    for i, dx in zip((5, 9, 13, 17), (-0.06, -0.02, 0.02, 0.06)):
        lm[i] = (cx + dx, wrist[1] - size, 0.0)
    for i, dx in zip((8, 12, 16, 20), (-0.06, -0.02, 0.02, 0.06)):
        lm[i] = (cx + dx, wrist[1] - size * spread, 0.0)
    return lm


def recognized(cx=0.5, cy=0.5, label='Right', gesture='None', score=0.9, spread=1.9):
    return RecognizedHand(flat_hand(cx, cy, spread=spread), label, 0.95, gesture, score)


def hand(slot='right', x=0.5, y=0.5, t=0.0, shape=None, open_=False, speed=0.0, size=0.2, own_pose=True):
    return HandInfo(slot=slot, present=True, palm=(x, y), palm_raw=(x, y), palm_size=size,
                    openness=1.0 if open_ else 0.0, open=open_, shape=shape, speed=speed,
                    still=speed <= 1.0, t_ms=t, own_pose=own_pose)


def snap(seq, t, **hands):
    full = {'left': HandInfo('left'), 'right': HandInfo('right')}
    full.update(hands)
    return HandsSnapshot(seq=seq, t_ms=t, width=640, height=480, status='ready', hands=full)


def cfg(**hands):
    raw = {'enabled': True, 'hands': {'left': {'role': 'off'}, 'right': {'role': 'off'}}}
    raw['hands'].update(hands)
    return raw


# ── add-on: recognition logic ────────────────────────────────────────────

class GeometryTests(unittest.TestCase):
    def test_palm_size_centre_and_openness(self):
        lm = flat_hand(0.5, 0.5, size=0.2, spread=1.9)
        self.assertAlmostEqual(geometry.palm_size(lm, 1.0), (0.02 ** 2 + 0.2 ** 2) ** 0.5, places=6)
        x, y = geometry.palm_center(lm)
        self.assertAlmostEqual(x, 0.5, places=6)
        self.assertGreater(geometry.openness(lm, 1.0), 0.9)
        self.assertLess(geometry.openness(flat_hand(spread=0.8), 1.0), 0.05)


class ShapeGateTests(unittest.TestCase):
    def test_confirm_release_cooldown(self):
        g = ShapeGate()
        self.assertIsNone(g.step(0, 'Victory', 0.9))
        self.assertIsNone(g.step(100, 'Victory', 0.9))
        self.assertEqual(g.step(160, 'Victory', 0.9), 'Victory')
        # 一两帧识别跳掉不松开
        self.assertEqual(g.step(200, 'None', 0.9), 'Victory')
        self.assertEqual(g.step(230, 'Victory', 0.9), 'Victory')
        self.assertEqual(g.step(260, 'None', 0.9), 'Victory')
        self.assertIsNone(g.step(370, 'None', 0.9))
        # 冷却期内不触发新手势
        self.assertIsNone(g.step(400, 'Thumb_Up', 0.9))
        self.assertIsNone(g.step(600, 'Thumb_Up', 0.9))
        self.assertIsNone(g.step(680, 'Thumb_Up', 0.9))
        self.assertEqual(g.step(840, 'Thumb_Up', 0.9), 'Thumb_Up')

    def test_low_score_moving_hand_and_lost(self):
        g = ShapeGate()
        g.step(0, 'Victory', 0.3)
        self.assertIsNone(g.step(300, 'Victory', 0.3))
        g.step(400, 'Victory', 0.9, still=False)
        self.assertIsNone(g.step(700, 'Victory', 0.9, still=False))
        g.step(800, 'Closed_Fist', 0.9)
        self.assertEqual(g.step(1000, 'Closed_Fist', 0.9), 'Closed_Fist')
        # 已经触发的手势不因移动而松开
        self.assertEqual(g.step(1100, 'Closed_Fist', 0.9, still=False), 'Closed_Fist')
        self.assertIsNone(g.lost(1150))
        self.assertIsNone(g.active)


class TrackerTests(unittest.TestCase):
    def obs(self, x, label='Right', y=0.5):
        return SimpleNamespace(x=x, y=y, label=label)

    def test_position_split_two_hands_and_single_hand_keeps_slot(self):
        t = HandTracker('position')
        a, b = self.obs(0.7, 'Left'), self.obs(0.3, 'Left')
        self.assertEqual(t.assign([a, b], 0), {'left': b, 'right': a})
        # 右手单独留下，慢慢挪过中线：仍然是右手
        for i, x in enumerate((0.6, 0.5, 0.42, 0.35)):
            self.assertEqual(list(t.assign([self.obs(x)], 33 * (i + 1))), ['right'])
        # 很久没见、出现在左半边：按位置算左手
        self.assertEqual(list(t.assign([self.obs(0.2)], 5000)), ['left'])

    def test_label_mode_and_duplicate_labels(self):
        t = HandTracker('label')
        a, b = self.obs(0.2, 'Right'), self.obs(0.8, 'Left')
        self.assertEqual(t.assign([a, b], 0), {'right': a, 'left': b})
        c, d = self.obs(0.2, 'Right'), self.obs(0.8, 'Right')
        self.assertEqual(t.assign([c, d], 33), {'left': c, 'right': d})
        self.assertEqual(list(HandTracker('label').assign([self.obs(0.2, 'Right')], 0)), ['right'])


class SlotProcessorTests(unittest.TestCase):
    def test_short_dropout_is_bridged_then_lost_releases_shape(self):
        p = SlotProcessor('right')
        for t in range(0, 250, 33):
            info = p.update(recognized(gesture='Victory'), 4 / 3, 640, 480, t)
        self.assertEqual(info.shape, 'Victory')
        self.assertTrue(info.present and info.still and info.open)
        self.assertTrue(p.update(None, 4 / 3, 640, 480, 231 + LOST_MS - 10).present)
        gone = p.update(None, 4 / 3, 640, 480, 231 + LOST_MS + 10)
        self.assertFalse(gone.present)
        self.assertIsNone(gone.shape)

    def test_open_hysteresis(self):
        p = SlotProcessor('right', open_on=0.75, open_off=0.6)
        self.assertTrue(p.update(recognized(spread=1.75), 1.0, 480, 480, 0).open)    # 0.94
        self.assertTrue(p.update(recognized(spread=1.5), 1.0, 480, 480, 33).open)    # 0.67 > off
        self.assertFalse(p.update(recognized(spread=1.3), 1.0, 480, 480, 66).open)   # 0.44


class WorkerTests(unittest.TestCase):
    def test_thread_turns_frames_into_snapshots(self):
        class Fake:
            offline = True

            def recognize(self, rgb, w, h, stride, t):
                return [recognized(0.25, label='Left', gesture='Thumb_Up'),
                        recognized(0.75, label='Right')]
        worker = HandWorker('model', recognizer_factory=lambda path: Fake())
        try:
            for i in range(12):
                worker.submit(b'\0' * (8 * 6 * 3), 8, 6, 24, i * 33.0)
                time.sleep(0.01)
            deadline = time.time() + 2
            while worker.latest().seq == 0 and time.time() < deadline:
                time.sleep(0.01)
            s = worker.latest()
            self.assertEqual(s.status, 'ready')
            self.assertTrue(s.offline)
            self.assertTrue(s.hands['left'].present and s.hands['right'].present)
            self.assertLess(s.hands['left'].palm[0], s.hands['right'].palm[0])
        finally:
            worker.close()

    def test_a_broken_recognizer_is_replaced_and_recognition_comes_back(self):
        # MediaPipe: one internal failure, then "Graph has errors" on every call until replaced
        made = []

        class Breaks:
            offline = True

            def __init__(self):
                self.calls = 0
                made.append(self)

            def recognize(self, rgb, w, h, stride, t):
                self.calls += 1
                if len(made) == 1 and self.calls >= 3:
                    raise RuntimeError("Graph has errors: Packet is not the sole owner of the holder.")
                return [recognized(0.5, label='Right')]
        worker = HandWorker('model', recognizer_factory=lambda path: Breaks())
        try:
            with self.assertLogs('video_assist.worker', level='INFO') as logs:
                for i in range(40):
                    worker.submit(b'\0' * (8 * 6 * 3), 8, 6, 24, i * 33.0)
                    time.sleep(0.01)
                time.sleep(0.2)
            self.assertEqual(len(made), 2)                       # replaced once
            self.assertEqual(worker.latest().status, 'ready')
            self.assertGreater(made[1].calls, 0)
            self.assertEqual(sum('处理画面失败' in m for m in logs.output), 1)   # one traceback, not one per frame
            self.assertTrue(any('识别已恢复' in m for m in logs.output))
        finally:
            worker.close()

    def test_load_failure_is_reported(self):
        def boom(path):
            raise RuntimeError('no model')
        with self.assertLogs('video_assist.worker', level='ERROR'):
            worker = HandWorker('model', recognizer_factory=boom)
            worker.close()
        self.assertEqual(worker.latest().status, 'error')
        self.assertIn('no model', worker.latest().error)


@unittest.skipUnless(addons.status('video-assist') == 'ready' and sys.platform == 'win32',
                     'development add-on not present')
class PrivacyPatchTests(unittest.TestCase):
    def test_wininet_imports_of_libmediapipe_are_found(self):
        import ctypes
        site = os.path.join(addons.active_dir('video-assist'), 'site')
        dll = os.path.join(site, 'mediapipe', 'tasks', 'c', 'libmediapipe.dll')
        from video_assist import privacy
        handle = ctypes.WinDLL(dll)
        base = privacy._kernel32.GetModuleHandleW('libmediapipe.dll')
        slots = privacy._iat_slots(base, 'WININET.dll', privacy.PATCHED)
        self.assertEqual(set(slots), set(privacy.PATCHED))
        del handle


# ── mapping ──────────────────────────────────────────────────────────────

class GestureRoleTests(unittest.TestCase):
    def test_always_mode_shape_holds_target_and_ignores_physical_mouse(self):
        raw = cfg(left={'role': 'gestures', 'gestures': {'Victory': 'e', 'Closed_Fist': 'ctrl+c'}})
        raw['mode'] = 'always'
        m = CameraMapper(raw)
        now = 10.0
        out = m.update(snap(1, 9990, left=hand('left', shape='Victory', t=9990)), now, last_physical=now)
        self.assertEqual(out.edges, [('e', 'p')])
        out = m.update(snap(2, 10020, left=hand('left', shape='Closed_Fist', t=10020)), now + 0.03, now)
        self.assertEqual(sorted(out.edges), [('c', 'p'), ('ctrl', 'p'), ('e', 'r')])
        out = m.update(snap(3, 10050, left=hand('left', t=10050)), now + 0.06, now)
        self.assertEqual(sorted(out.edges), [('c', 'r'), ('ctrl', 'r')])

    def test_combo_mode_real_mouse_pauses_gestures(self):
        """复合操作 (default): while the real mouse moves, gestures release; once idle they work."""
        m = CameraMapper(cfg(left={'role': 'gestures', 'gestures': {'Victory': 'e'}}))
        self.assertEqual(m.config['mode'], 'combo')
        out = m.update(snap(1, 9990, left=hand('left', shape='Victory', t=9990)), 10.0, last_physical=10.0)
        self.assertEqual(out.edges, [])
        self.assertEqual(out.status['left']['state'], 'mouse')
        out = m.update(snap(2, 10400, left=hand('left', shape='Victory', t=10400)), 10.4, last_physical=10.0)
        self.assertEqual(out.edges, [('e', 'p')])                 # mouse idle 400 ms > 300 ms
        out = m.update(snap(3, 10450, left=hand('left', shape='Victory', t=10450)), 10.45, last_physical=10.44)
        self.assertEqual(out.edges, [('e', 'r')])                 # touched the mouse again → released

    def test_mode_is_normalized(self):
        from engine.camera_mapper import normalize_config
        self.assertEqual(normalize_config({'mode': 'always'})['mode'], 'always')
        self.assertEqual(normalize_config({'mode': 'bogus'})['mode'], 'combo')
        self.assertEqual(normalize_config(None)['mode'], 'combo')

    def test_always_mode_air_mouse_ignores_real_mouse(self):
        raw = cfg(right={'role': 'air_mouse'})
        raw['mode'] = 'always'
        m = CameraMapper(raw, 1000)
        m.update(snap(1, 1000, right=hand('right', x=0.5, t=1000)), 1.0, last_physical=1.0)
        out = m.update(snap(2, 1050, right=hand('right', x=0.6, t=1050)), 1.05, last_physical=1.05)
        self.assertNotEqual(out.mouse, (0.0, 0.0))
        self.assertEqual(out.status['right']['state'], 'active')

    def test_stale_snapshot_releases(self):
        m = CameraMapper(cfg(left={'role': 'gestures', 'gestures': {'Victory': 'e'}}))
        m.update(snap(1, 1000, left=hand('left', shape='Victory', t=1000)), 1.0, 0)
        out = m.update(snap(1, 1000, left=hand('left', shape='Victory', t=1000)), 1.6, 0)
        self.assertEqual(out.edges, [('e', 'r')])


class MoveRoleTests(unittest.TestCase):
    def arm(self, m, start=10.0, x=0.5, y=0.5):
        """Hand still long enough to set the centre; returns the time afterwards."""
        t = start
        for i in range(int(STABLE_MS / 33) + 3):
            t = start + i * 0.033
            out = m.update(snap(i + 1, t * 1000, right=hand(x=x, y=y, t=t * 1000)), t, last_physical=0)
        self.assertEqual(out.status['right']['state'], 'active')
        return t

    def test_centre_then_wasd_with_part_diffing(self):
        m = CameraMapper(cfg(right={'role': 'move'}))
        t = self.arm(m)
        size = 0.2 * 1.5    # range 15 = 1.5 palm sizes for full deflection
        # 手往画面上方（远离自己）推 → W
        t += 0.033
        out = m.update(snap(50, t * 1000, right=hand(y=0.5 - size * 0.8, t=t * 1000)), t, 0)
        self.assertEqual(out.edges, [('w', 'p')])
        self.assertEqual(out.status['right']['direction'], 'up')
        # 往右上 → 只多按 D
        t += 0.033
        out = m.update(snap(51, t * 1000, right=hand(x=0.5 + size * 0.6 * 0.75, y=0.5 - size * 0.6,
                                                     t=t * 1000)), t, 0)
        self.assertEqual(out.edges, [('d', 'p')])
        # 回到中心 → 全松开
        t += 0.033
        out = m.update(snap(52, t * 1000, right=hand(t=t * 1000)), t, 0)
        self.assertEqual(sorted(out.edges), [('d', 'r'), ('w', 'r')])

    def test_physical_mouse_pauses_and_needs_new_centre(self):
        m = CameraMapper(cfg(right={'role': 'move'}))
        t = self.arm(m)
        t += 0.033
        m.update(snap(60, t * 1000, right=hand(y=0.2, t=t * 1000)), t, 0)
        out = m.update(snap(61, t * 1000 + 33, right=hand(y=0.2, t=t * 1000 + 33)), t + 0.033, t + 0.03)
        self.assertEqual(out.edges, [('w', 'r')])
        self.assertEqual(out.status['right']['state'], 'mouse')
        # 鼠标停了但手还在动（拎鼠标挪位置）：不出键
        for i in range(10):
            tt = t + 0.4 + i * 0.033
            out = m.update(snap(70 + i, tt * 1000, right=hand(y=0.2 + i * 0.02, speed=3.0, t=tt * 1000)),
                           tt, t + 0.03)
            self.assertEqual(out.edges, [])
            self.assertEqual(out.status['right']['state'], 'arming')

    def test_reset_gesture_takes_a_new_centre_and_stick_output(self):
        m = CameraMapper(cfg(right={'role': 'move', 'trigger': 'stable_open'}))      # old value: plain 'stable' now
        self.assertEqual(m.config['hands']['right']['trigger'], 'stable')
        t = self.arm(m) + 0.033
        out = m.update(snap(80, t * 1000, right=hand(y=0.2, t=t * 1000)), t, 0)
        self.assertEqual(out.edges, [('w', 'p')])                                       # forward of the centre
        t += 0.033
        out = m.update(snap(81, t * 1000, right=hand(y=0.2, open_=True, t=t * 1000)), t, 0)
        self.assertEqual(out.edges, [])                                                 # a flicker is not a reset
        for i in range(int(RESET_HOLD_MS / 33) + 1):
            t += 0.033
            out = m.update(snap(200 + i, t * 1000, right=hand(y=0.2, open_=True, t=t * 1000)), t, 0)
            if out.edges:
                break
        self.assertEqual(out.edges, [('w', 'r')])                                       # held: let go, reset
        self.assertEqual(out.status['right']['state'], 'reset')
        for i in range(10):                                                             # put down and rest at y=0.2
            t += 0.033
            out = m.update(snap(82 + i, t * 1000, right=hand(y=0.2, t=t * 1000)), t, 0)
        self.assertEqual(out.status['right']['state'], 'active')
        self.assertEqual(out.edges, [])                                                 # the new centre: no key
        t += 0.033
        out = m.update(snap(95, t * 1000, right=hand(y=0.0, t=t * 1000)), t, 0)
        self.assertEqual(out.edges, [('w', 'p')])                                       # forward of the NEW centre

        s = CameraMapper(cfg(right={'role': 'move', 'output': 'stick'}))
        t = self.arm(s)
        t += 0.033
        out = s.update(snap(90, t * 1000, right=hand(x=0.5 + 0.6 * (4 / 3) ** -1, t=t * 1000)), t, 0)
        self.assertEqual(out.edges, [])
        self.assertAlmostEqual(out.stick[0], 1.0, places=3)
        self.assertAlmostEqual(out.stick[1], 0.0, places=3)

    @staticmethod
    def pose(gap, thumb):
        """A 63-number sample: fingertips 8/12/16/20 in a row `gap` apart, thumb tip `thumb` from the
        index knuckle. gap 0.37 + thumb 0.45 = a mouse grip; 0.40 + 0.77 = the flat, lifted ready hand
        (preset open rule: lifted); 0.55 = fingers spread apart (the reset)."""
        pts = [(0.0, 0.0)] * 21
        pts[5] = (0.0, -1.0)
        pts[4] = (thumb, -1.0)
        for k, i in enumerate((8, 12, 16, 20)):
            pts[i] = (k * gap, -2.0)
        return tuple(v for p in pts for v in (p[0], p[1], 0.0))

    def feed(self, m, t, n, seq, sample, x=0.5, y=0.5):
        out = None
        for i in range(n):
            t += 0.033
            h = dataclasses.replace(hand(x=x, y=y, t=t * 1000, own_pose=False), sample=sample)
            out = m.update(snap(seq + i, t * 1000, right=h), t, 0)
            self.edges.extend(out.edges)
        return t, out

    def test_flat_ready_hand_moves_spread_fingers_reset(self):
        m = CameraMapper(cfg(right={'role': 'move'}))
        self.edges = []
        ready, spread = self.pose(0.40, 0.77), self.pose(0.55, 0.77)
        t, out = self.feed(m, 10.0, 10, 1, ready)
        self.assertEqual(out.status['right']['state'], 'active')          # lifted ready hand: not a reset
        t, out = self.feed(m, t, 3, 20, ready, y=0.2)
        self.assertEqual(self.edges, [('w', 'p')])
        self.edges = []
        t, out = self.feed(m, t, int(RESET_HOLD_MS / 33) + 2, 30, spread, y=0.2)
        self.assertEqual(self.edges, [('w', 'r')])
        self.assertEqual(out.status['right']['state'], 'reset')

    def test_lifting_off_the_mouse_takes_a_new_centre(self):
        m = CameraMapper(cfg(right={'role': 'move'}))
        self.edges = []
        grip, ready = self.pose(0.37, 0.45), self.pose(0.40, 0.77)
        t, out = self.feed(m, 10.0, int(GRIP_MS / 33) + 10, 1, grip)       # centre taken on the mouse
        self.assertEqual(out.status['right']['state'], 'active')
        t, out = self.feed(m, t, 10, 100, ready, y=0.36)                  # lifted: the hand shifted forward
        self.assertEqual(self.edges, [])                                  # ... but that is not a step
        self.assertEqual(out.status['right']['state'], 'active')          # new centre where it settled
        t, out = self.feed(m, t, 3, 200, ready, y=0.1)
        self.assertEqual(self.edges, [('w', 'p')])

    def test_shaking_hand_still_takes_a_centre_at_its_mean(self):
        m = CameraMapper(cfg(right={'role': 'move'}))
        t, out = 10.0, None
        for i in range(12):                     # palm 0.2: shaking +-0.02 (0.1 palm), speed reads high
            t += 0.033
            out = m.update(snap(i + 1, t * 1000, right=hand(y=0.5 + (0.02 if i % 2 else -0.02), speed=2.5,
                                                            t=t * 1000)), t, 0)
        self.assertEqual(out.status['right']['state'], 'active')
        self.assertAlmostEqual(m._move['right'].center[1], 0.5, delta=0.01)
        self.assertEqual(out.edges, [])

    def test_brief_loss_keeps_the_centre_long_loss_drops_it(self):
        m = CameraMapper(cfg(right={'role': 'move'}))
        t = self.arm(m) + 0.033
        out = m.update(snap(50, t * 1000, right=hand(y=0.2, t=t * 1000)), t, 0)
        self.assertEqual(out.edges, [('w', 'p')])
        centre = m._move['right'].center
        t += 0.033
        out = m.update(snap(51, t * 1000), t, 0)                                   # lost: keys let go ...
        self.assertEqual(out.edges, [('w', 'r')])
        self.assertEqual(m._move['right'].center, centre)                          # ... centre kept
        t += 0.5
        out = m.update(snap(52, t * 1000, right=hand(y=0.2, t=t * 1000)), t, 0)    # back within 1 s
        self.assertEqual(out.edges, [('w', 'p')])
        t += 0.033
        m.update(snap(53, t * 1000), t, 0)
        t += LOST_KEEP_MS / 1000 + 0.1
        out = m.update(snap(54, t * 1000), t, 0)
        self.assertIsNone(m._move['right'].center)                                 # lost too long

    def test_centre_follows_a_slowly_drifting_hand(self):
        m = CameraMapper(cfg(right={'role': 'move'}))
        t = self.arm(m)
        y = 0.5
        for i in range(150):                    # 5 s drifting forward 0.18 palm/s: 0.9 palm, past the dead zone
            t += 0.033
            y -= 0.2 * 0.03 * 0.033 * 6
            out = m.update(snap(100 + i, t * 1000, right=hand(y=y, t=t * 1000)), t, 0)
            self.assertEqual(out.edges, [])     # never turns into W
        self.assertLess(abs(m._move['right'].center[1] - y), 0.2 * 0.25)     # lags ~ speed x DRIFT_TAU_S only

    def test_release_all(self):
        m = CameraMapper(cfg(right={'role': 'move'}))
        t = self.arm(m) + 0.033
        m.update(snap(99, t * 1000, right=hand(y=0.2, t=t * 1000)), t, 0)
        self.assertEqual(m.release_all(), [('w', 'r')])


class AirMouseTests(unittest.TestCase):
    def test_closed_hand_moves_open_hand_lifts_and_mouse_pauses(self):
        m = CameraMapper(cfg(right={'role': 'air_mouse', 'sensitivity': 50, 'accel': 0}), screen_height=1000)
        out = m.update(snap(1, 1000, right=hand(x=0.5, t=1000)), 1.0, 0)
        self.assertEqual(out.mouse, (0.0, 0.0))
        out = m.update(snap(2, 1033, right=hand(x=0.53, t=1033)), 1.033, 0)
        self.assertAlmostEqual(out.mouse[0], 0.03 * (4 / 3) * 1750, places=3)
        # 同一帧不重复计算
        self.assertEqual(m.update(snap(2, 1033, right=hand(x=0.53, t=1033)), 1.04, 0).mouse, (0.0, 0.0))
        # 张开手 = 拿起鼠标：挪回去不动指针，合上后从新位置继续
        out = m.update(snap(3, 1066, right=hand(x=0.40, open_=True, t=1066)), 1.066, 0)
        self.assertEqual(out.mouse, (0.0, 0.0))
        self.assertEqual(out.status['right']['state'], 'lifted')
        m.update(snap(4, 1100, right=hand(x=0.40, t=1100)), 1.1, 0)
        out = m.update(snap(5, 1133, right=hand(x=0.41, t=1133)), 1.133, 0)
        self.assertGreater(out.mouse[0], 0)
        # 真鼠标在动：暂停
        out = m.update(snap(6, 1166, right=hand(x=0.45, t=1166)), 1.166, last_physical=1.16)
        self.assertEqual(out.mouse, (0.0, 0.0))
        self.assertEqual(out.status['right']['state'], 'mouse')

    def test_open_hand_recenters_once_when_chosen(self):
        def run(lift_center):
            m = CameraMapper(cfg(right={'role': 'air_mouse', 'lift_center': lift_center}))
            m.update(snap(1, 1000, right=hand(x=0.5, t=1000)), 1.0, 0)
            edges = []
            # open briefly (a flicker, 0.2 s): nothing; then open for longer: one recenter press + release
            for i, (t, open_) in enumerate([(1033, True), (1100, True), (1200, True), (1233, False),
                                            (1266, True), (1400, True), (1600, True), (1633, True), (1700, True)]):
                out = m.update(snap(2 + i, t, right=hand(x=0.5, open_=open_, t=t)), t / 1000, 0)
                edges += out.edges
            return edges
        self.assertEqual(run(True), [('recenter:screen', 'p'), ('recenter:screen', 'r')])
        self.assertEqual(run(False), [])
        self.assertFalse(normalize_config({})['hands']['right']['lift_center'])

    def test_no_recenter_while_the_real_mouse_moves(self):
        m = CameraMapper(cfg(right={'role': 'air_mouse', 'lift_center': True}))
        edges = []
        for i, t in enumerate(range(1000, 1700, 33)):
            edges += m.update(snap(1 + i, t, right=hand(open_=True, t=t)), t / 1000, last_physical=t / 1000 - 0.05).edges
        self.assertEqual(edges, [])



def finger_sample(index=0.91, middle=0.98, open_=False, ring=0.85, pinky=0.7):
    """A normalised right-hand sample (wrist at 0, palm size 1, fingers pointing up the picture)
    with given finger lengths; open_ spreads the fingers and the thumb."""
    mcp = {5: (-0.25, -0.95), 9: (0.0, -1.0), 13: (0.22, -0.95), 17: (0.42, -0.85)}
    pts = [(0.0, 0.0)] * 21
    pts[0] = (0.0, 0.0)
    for base in (5, 9, 13, 17):
        pts[base] = mcp[base]
    lengths = {5: index, 9: middle, 13: ring, 17: pinky}
    fan = {5: -0.45, 9: -0.1, 13: 0.2, 17: 0.55} if open_ else {5: 0.0, 9: 0.0, 13: 0.0, 17: 0.0}
    for base in (5, 9, 13, 17):
        x, y = mcp[base]
        for k, part in enumerate((0.4, 0.7, 1.0), 1):
            pts[base + k] = (x + fan[base] * part * lengths[base], y - part * lengths[base])
    pts[4] = (-0.9, -0.45) if open_ else (-0.45, -0.7)
    pts[1], pts[2], pts[3] = (-0.15, -0.2), (-0.3, -0.4), (-0.4, -0.55)
    out = []
    for x, y in pts:
        out += [x, y, 0.0]
    return tuple(out)


def finger_frames(steps, t0=1000, dt=33):
    """steps: (index, middle, palm_y, open_[, ring, pinky]) per frame → [(t, sample, palm_y, open_)]"""
    out = []
    for i, step in enumerate(steps):
        i_, m_, py, o_ = step[:4]
        ring, pinky = step[4:6] if len(step) > 4 else (0.85, 0.7)
        out.append((t0 + i * dt, finger_sample(i_, m_, o_, ring, pinky), py, o_))
    return out


def tap(finger, rest=(0.91, 0.98), lift=0.26, drop_frames=2):
    """Lift one finger over 6 frames, hold 8, drop fast, then back up; the other moves a little."""
    i0, m0 = rest
    seq = []
    for k in range(6):
        up = lift * (k + 1) / 6
        seq.append((i0 + up, m0 + up * 0.25) if finger == 'index' else (i0 + up * 0.3, m0 + up))
    seq += [seq[-1]] * 8
    hi_i, hi_m = seq[-1]
    for k in range(drop_frames):
        f = (k + 1) / drop_frames
        seq.append((hi_i - (hi_i - i0) * f, hi_m - (hi_m - m0) * f * 0.6) if finger == 'index'
                   else (hi_i - (hi_i - i0 + 0.03) * f, hi_m - (hi_m - m0) * f))
    seq += [seq[-1]] * 10
    return [(i_, m_, 0.5, False) for i_, m_ in seq]


class FingerActionTests(unittest.TestCase):
    def setUp(self):
        from engine import finger_actions
        self.fa = finger_actions

    def run_tracker(self, steps, scroll=True):
        tracker = self.fa.FingerTracker()
        taps, wheel, scrolling = [], 0, 0
        for t, sample, palm_y, _open in finger_frames(steps):
            r = tracker.update(t, sample, (0.5, palm_y), 0.2, 4 / 3, scroll, self.fa.scroll_step(50))
            taps += r.taps
            wheel += r.wheel
            scrolling += r.scrolling
        return taps, wheel, scrolling

    def rest(self, n=20):
        return [(0.91, 0.98, 0.5, False)] * n

    def test_index_and_middle_taps(self):
        taps, wheel, _ = self.run_tracker(self.rest() + tap('index') + tap('middle') + tap('index'))
        self.assertEqual(taps, ['index', 'middle', 'index'])
        self.assertEqual(wheel, 0)

    def test_no_tap_for_slow_lowering_or_resting(self):
        slow = [(0.91 + 0.26 * min(k, 6) / 6, 0.98, 0.5, False) for k in range(14)]
        slow += [(1.17 - 0.26 * (k + 1) / 15, 0.98, 0.5, False) for k in range(15)]   # half a second down
        taps, _, _ = self.run_tracker(self.rest(60) + slow + self.rest())
        self.assertEqual(taps, [])

    def test_two_finger_pose_and_hand_travel_scroll(self):
        # index + middle straight, ring + pinky curled in (as recorded), held, then the hand moves
        curl = [(0.95, 1.02, 0.5, False, 0.85 - 0.75 * (k + 1) / 4, 0.7 - 0.6 * (k + 1) / 4) for k in range(4)]
        hold = [(0.95, 1.02, 0.5, False, 0.1, 0.1)] * 10
        # forward = towards the finger tips = up the picture: palm y falls by 1 palm (palm size 0.2)
        forward = [(0.95, 1.02, 0.5 - 0.2 * (k + 1) / 10, False, 0.1, 0.1) for k in range(10)]
        back = [(0.95, 1.02, 0.5 + 0.1 * (k + 1) / 5, False, 0.1, 0.1) for k in range(5)]
        release = [(0.91, 0.98, 0.4, False)] * 15
        taps, wheel, scrolling = self.run_tracker(self.rest() + curl + hold + forward + release)
        self.assertGreater(scrolling, 0)
        self.assertEqual(wheel, 8)                 # 1 palm / 0.12 per notch (speed 50)
        self.assertEqual(taps, [])                 # leaving the pose is not a tap
        _, wheel, _ = self.run_tracker(self.rest() + curl + hold + back + release)
        self.assertEqual(wheel, -4)                # half a palm back
        _, wheel_off, scrolling_off = self.run_tracker(self.rest() + curl + hold + forward + release, scroll=False)
        self.assertEqual((wheel_off, scrolling_off), (0, 0))

    def test_a_loosely_closed_hand_does_not_scroll(self):
        # ring and pinky curl too, but index / middle stay short (recorded: <= 0.87 / 0.92)
        loose = [(0.84, 0.89, 0.5 - 0.01 * k, False, 0.05, 0.08) for k in range(30)]
        _, wheel, scrolling = self.run_tracker(self.rest() + loose)
        self.assertEqual((wheel, scrolling), (0, 0))

    def test_preset_open_needs_spread_fingers_and_thumb(self):
        self.assertFalse(self.fa.preset_open(finger_sample(), False))
        self.assertTrue(self.fa.preset_open(finger_sample(open_=True), False))
        self.assertFalse(self.fa.preset_open(finger_sample(index=1.25), False))       # a lifted index is not open
        self.assertEqual(self.fa.scroll_step(50), 0.12)

    def test_mapper_clicks_scrolls_and_holds_the_pointer(self):
        m = CameraMapper(cfg(right={'role': 'air_mouse', 'fingers': True, 'tap_middle': 'mouse:middle',
                                    'scroll_reverse': True}))
        steps = self.rest() + tap('index') + tap('middle')
        edges, moved_during_tap = [], 0.0
        for i, (t, sample, palm_y, _o) in enumerate(finger_frames(steps)):
            h = HandInfo(slot='right', present=True, palm=(0.5, palm_y), palm_raw=(0.5, palm_y), palm_size=0.2,
                         t_ms=t, sample=sample, own_pose=False)
            out = m.update(snap(i + 1, t, right=h), t / 1000, 0)
            edges += out.edges
        self.assertEqual(edges, [('mouse:left', 'c'), ('mouse:middle', 'c')])
        self.assertTrue(normalize_config({})['hands']['right']['fingers'])    # 启用点击和滚动: on by default
        off = CameraMapper(cfg(right={'role': 'air_mouse', 'fingers': False}))   # switched off: nothing
        for i, (t, sample, palm_y, _o) in enumerate(finger_frames(steps)):
            h = HandInfo(slot='right', present=True, palm=(0.5, palm_y), palm_size=0.2, t_ms=t, sample=sample, own_pose=False)
            self.assertEqual(off.update(snap(i + 1, t, right=h), t / 1000, 0).edges, [])

    def test_mapper_uses_preset_open_unless_own_pose(self):
        m = CameraMapper(cfg(right={'role': 'air_mouse'}))
        h = HandInfo(slot='right', present=True, palm=(0.5, 0.5), palm_size=0.2, t_ms=1000,
                     sample=finger_sample(open_=True), open=False, own_pose=False)
        self.assertEqual(m.update(snap(1, 1000, right=h), 1.0, 0).status['right']['state'], 'lifted')
        own = HandInfo(slot='right', present=True, palm=(0.5, 0.5), palm_size=0.2, t_ms=1033,
                       sample=finger_sample(open_=True), open=False, own_pose=True)
        self.assertEqual(m.update(snap(2, 1033, right=own), 1.033, 0).status['right']['state'], 'active')



def learn_takes():
    """Synthetic guided recording: a hand whose 'left click' is a RING-finger tap and whose 'right
    click' is an index tap (any finger is fine), and whose scroll shape curls ring and pinky."""
    import math as _m

    def frames(steps, t0, palm=lambda i: (0.5, 0.5)):
        out = []
        for i, step in enumerate(steps):
            i_, m_, ring, pinky, open_ = step
            sample = list(finger_sample(i_, m_, open_, ring, pinky))
            sample = [v + 0.004 * _m.sin(i * 0.7 + k) for k, v in enumerate(sample)]     # a little jitter
            px, py = palm(i)
            out.append({'t': t0 + i * 33, 'sample': sample, 'palm': [px, py], 'size': 0.2, 'w': 640, 'h': 480})
        return out

    rest = [(0.91, 0.98, 0.85, 0.7, False)]
    takes = {
        'rest': frames(rest * 150, 0),
        'move': frames(rest * 180, 10000, lambda i: (0.4 + 0.15 * _m.sin(i / 9), 0.5 + 0.1 * _m.cos(i / 7))),
        'open': frames(([(0.91, 0.98, 0.85, 0.7, True)] * 20 + rest * 25) * 4, 20000),
    }

    def tap_ring():
        seq = [(0.91, 0.98, 0.85 + 0.3 * (k + 1) / 6, 0.7 + 0.05 * (k + 1) / 6, False) for k in range(6)]
        seq += [seq[-1]] * 8 + [(0.91, 0.98, 0.95, 0.72, False), (0.91, 0.98, 0.85, 0.7, False)] + rest * 10
        return seq

    def tap_index():
        return [(i_, m_, 0.85, 0.7, False) for i_, m_, _py, _o in tap('index')]

    takes['left'] = frames(rest * 20 + tap_ring() * 6, 30000)
    takes['right'] = frames(rest * 20 + tap_index() * 6, 40000)
    curled = [(0.95, 1.02, 0.1, 0.1, False)]
    takes['pose'] = frames(curled * 120, 50000)
    takes['pose_move'] = frames(curled * 150, 60000, lambda i: (0.5, 0.5 + 0.12 * _m.sin(i / 10)))
    return takes


class FingerLearnTests(unittest.TestCase):
    def test_learns_any_finger_and_a_scroll_shape_and_checks_itself(self):
        from engine import finger_learn as fl
        from engine.finger_actions import scroll_step
        takes = learn_takes()
        model, report = fl.train(takes, beeps=6)
        self.assertTrue(report['ok'], report)
        self.assertTrue(fl.model_ok(model))
        self.assertGreaterEqual(report['left']['hits'], 5)
        self.assertGreaterEqual(report['right']['hits'], 5)
        self.assertEqual((report['left']['false'], report['right']['false']), (0, 0))
        self.assertEqual(fl.model_items(model), {'left', 'right', 'scroll'})

        def replay(take):
            tr = fl.LearnedFingers(model)
            taps, wheel = [], 0
            for f in takes[take]:
                r = tr.update(f['t'], f['sample'], f['palm'], f['size'], 4 / 3, True, scroll_step(50))
                taps += r.taps
                wheel += abs(r.wheel)
            return taps, wheel
        taps, _ = replay('left')
        self.assertGreaterEqual(taps.count('index'), 5)        # the 'left' action drives tap_index
        self.assertEqual(taps.count('middle'), 0)
        taps, _ = replay('right')
        self.assertGreaterEqual(taps.count('middle'), 5)
        self.assertEqual(replay('move'), ([], 0))
        _taps, wheel = replay('pose_move')
        self.assertGreater(wheel, 0)

    def test_each_motion_is_recorded_on_its_own(self):
        from engine import finger_learn as fl
        takes = learn_takes()
        normal = {k: takes[k] for k in ('rest', 'move', 'open')}
        for item, extra in (('left', {'left': takes['left']}), ('right', {'right': takes['right']}),
                            ('scroll', {'pose': takes['pose'], 'pose_move': takes['pose_move']})):
            model, report = fl.train({**normal, **extra}, beeps=6, focus=item)
            self.assertTrue(report['ok'], (item, report))
            self.assertEqual(fl.model_items(model), {item})
        # recording the right key with the same motion as the left: the left key keeps working
        model, report = fl.train({**normal, 'left': takes['left'], 'right': takes['left']}, beeps=6, focus='right')
        self.assertEqual(fl.model_items(model), {'left'})
        self.assertFalse(report['right']['ok'])
        self.assertEqual([k for k, _t in report['problems']], ['right'])

    def test_too_similar_left_and_right_are_refused_with_a_reason(self):
        from engine import finger_learn as fl
        takes = learn_takes()
        takes['right'] = takes['left']                          # the same motion twice
        model, report = fl.train(takes, beeps=6)
        self.assertFalse(report['ok'])
        self.assertTrue(any(key == 'right' for key, _text in report['problems']))

    def test_no_motion_found_says_so(self):
        from engine import finger_learn as fl
        takes = learn_takes()
        takes['left'] = takes['rest']
        _model, report = fl.train(takes, beeps=6)
        self.assertFalse(report['ok'])
        self.assertIn('left', [key for key, _text in report['problems']])

    def test_calibration_keeps_a_valid_model_and_falls_back_to_preset(self):
        from core import camera_profile
        from engine import finger_learn as fl
        model, _report = fl.train(learn_takes(), beeps=6)
        # the air mouse page's 预设 | 自己录制 (poses use) picks the finger actions too
        cal = camera_profile.normalize_calibration({'poses': {'right': {'use': 'own'}, 'left': {'use': 'own'}},
                                                    'fingers': {'right': {'model': model, 'recorded': '11-29'}}})
        models = camera_profile.finger_models(cal)
        self.assertIs(models['right'], cal['fingers']['right']['model'])
        self.assertIs(models['left'], False)                          # 自己录制 but nothing recorded: off
        preset = camera_profile.normalize_calibration({'fingers': {'right': {'model': model}}})
        self.assertIsNone(camera_profile.finger_models(preset)['right'])     # 预设 even with a model saved
        broken = camera_profile.normalize_calibration({'poses': {'right': {'use': 'own'}},
                                                       'fingers': {'right': {'model': {'version': 99}}}})
        self.assertIs(camera_profile.finger_models(broken)['right'], False)
        m = CameraMapper(cfg(right={'role': 'air_mouse', 'fingers': True}, left={'role': 'air_mouse', 'fingers': True}),
                         finger_models=models)
        self.assertEqual(type(m._fingers['right']).__name__, 'LearnedFingers')
        self.assertIsNone(m._fingers['left'])
        h = HandInfo(slot='left', present=True, palm=(0.5, 0.5), palm_size=0.2, t_ms=1000, sample=finger_sample(), own_pose=False)
        self.assertEqual(m.update(snap(1, 1000, left=h), 1.0, 0).edges, [])           # no crash, nothing fires
        self.assertEqual(round(air_mouse_gain(50, 1000)), 1750)
        self.assertEqual(round(air_mouse_gain(100, 1000)), 9000)                      # 3x the old top
        self.assertEqual(round(air_mouse_gain(75, 1000) / 1000, 1), 4.0)


class Hand3DTests(unittest.TestCase):
    def test_renders_a_hand_mirrors_it_and_picks_a_real_frame(self):
        from views import hand3d
        model = hand3d.hand()
        self.assertIsNotNone(model)
        sample = finger_sample(open_=True)
        img = model.render(sample, 88)
        opaque = [(x, y) for x in range(0, 88, 2) for y in range(0, 88, 2) if img.pixelColor(x, y).alpha() > 128]
        self.assertGreater(len(opaque), 200)                       # a hand-sized grey shape
        grey = img.pixelColor(*opaque[len(opaque) // 2])
        self.assertLess(abs(grey.red() - grey.blue()), 20)         # grey, not skin coloured
        mirrored = model.render(sample, 88, mirror=True)
        self.assertEqual(img.pixelColor(20, 44).alpha() > 128, mirrored.pixelColor(67, 44).alpha() > 128)
        samples = [finger_sample()] * 5 + [finger_sample(open_=True)]
        self.assertEqual(hand3d.medoid(samples), finger_sample())  # a real, typical frame, not an average
        self.assertIsNotNone(hand3d.pixmap(sample, 44))

    def test_own_clip_is_cut_around_the_motion(self):
        from views.finger_wizard import own_clip
        takes = learn_takes()
        clip = own_clip(takes, 'left')
        self.assertTrue(5 <= len(clip) <= 25)
        self.assertTrue(own_clip(takes, 'scroll'))
        self.assertIn('dy', own_clip(takes, 'scroll')[0])
        self.assertEqual(own_clip({}, 'right'), [])


class HandSwitchTests(unittest.TestCase):
    def test_air_mouse_works_with_the_default_rule(self):
        m = CameraMapper(cfg(right={'role': 'air_mouse'}))
        m.update(snap(1, 1000, right=hand(x=0.5, t=1000, own_pose=False)), 1.0, 0)
        out = m.update(snap(2, 1033, right=hand(x=0.6, t=1033, own_pose=False)), 1.033, 0)
        self.assertGreater(out.mouse[0], 0)

    def test_switched_off_hand_does_nothing(self):
        m = CameraMapper(cfg(left={'role': 'gestures', 'enabled': False, 'gestures': {'Victory': 'e'}}))
        out = m.update(snap(1, 1000, left=hand('left', shape='Victory', t=1000)), 1.0, 0)
        self.assertEqual(out.edges, [])
        self.assertEqual(out.status['left']['state'], 'off')
        legacy = normalize_config({'hands': {'right': {'role': 'off'}}})
        self.assertFalse(legacy['hands']['right']['enabled'])


class ConfigTests(unittest.TestCase):
    def test_normalize_defaults_and_bounds(self):
        c = normalize_config({'enabled': 1, 'camera': {'rotate': 90},
                              'hands': {'right': {'role': 'move', 'deadzone': 500, 'output': 'nope',
                                                  'actions': {'up': ' w ', 'bogus': 'x'}},
                                        'left': {'gestures': {'custom:abc123': 'e', 'Nope': 'x'},
                                                 'disabled': ['Open_Palm', 'custom:abc123', 'junk']}}})
        self.assertTrue(c['enabled'])
        self.assertNotIn('camera', c)                     # 摄像头设置是全局的 (core.camera_profile)
        self.assertEqual(c['hands']['right']['deadzone'], 90)
        self.assertEqual(c['hands']['right']['output'], 'dir8')
        self.assertEqual(c['hands']['right']['actions'], {'up': 'w'})
        self.assertEqual(c['hands']['left']['gestures'], {'custom:abc123': 'e'})
        self.assertEqual(c['hands']['left']['disabled'], ['Open_Palm', 'custom:abc123'])
        self.assertFalse(normalize_config(None)['enabled'])

    def test_disabled_gesture_never_triggers(self):
        m = CameraMapper(cfg(left={'role': 'gestures', 'gestures': {'Victory': 'e'}, 'disabled': ['Victory']}))
        out = m.update(snap(1, 1000, left=hand('left', shape='Victory', t=1000)), 1.0, 0)
        self.assertEqual(out.edges, [])

    def test_uses_gamepad(self):
        self.assertFalse(uses_gamepad(cfg(right={'role': 'move'})))
        self.assertTrue(uses_gamepad(cfg(right={'role': 'move', 'output': 'stick'})))
        self.assertTrue(uses_gamepad(cfg(left={'role': 'gestures', 'gestures': {'Victory': 'gp:A'}})))
        off = cfg(right={'role': 'move', 'output': 'stick'})
        off['enabled'] = False
        self.assertFalse(uses_gamepad(off))

    def test_profile_round_trip(self):
        from core import config_manager
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, 'p.json')
            raw = cfg(right={'role': 'air_mouse', 'sensitivity': 70})
            config_manager.save_config_to_file(path, geometry='800x600+0+0', transparency=80,
                                               buttons=[], camera_assist=raw)
            loaded = config_manager.load_config_from_file(path)
            self.assertTrue(loaded['camera_assist']['enabled'])
            self.assertEqual(loaded['camera_assist']['hands']['right']['sensitivity'], 70)


# ── add-on install ───────────────────────────────────────────────────────

def addon_zip(path, info=None, extra=None):
    info = info or {'id': 'video-assist', 'version': '1.0.0', 'addonApi': 1, 'python': addons.PYTHON_TAG,
                    'module': 'video_assist', 'site': 'site', 'model': 'models/m.task'}
    with zipfile.ZipFile(path, 'w') as z:
        z.writestr('addon.json', json.dumps(info))
        z.writestr('site/video_assist/__init__.py', 'ADDON_API = 1\n')
        z.writestr('models/m.task', b'model')
        for name, data in (extra or {}).items():
            z.writestr(name, data)
    return path


class AddonTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self._patch = patch.object(addons, '_app_dir', lambda: self.tmp)
        self._patch.start()
        self._env = patch.dict(os.environ, {'TEGG_ADDON_DIR_VIDEO_ASSIST': ''})
        self._env.start()
        self._dev = patch.object(addons, '_dev_dir', lambda addon_id: None)
        self._dev.start()

    def tearDown(self):
        self._dev.stop()
        self._env.stop()
        self._patch.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def manifest(self, **over):
        data = {'product': 'TEGGTouch-addon', 'schema': 1, 'id': 'video-assist', 'version': '1.0.0',
                'addonApi': 1, 'python': addons.PYTHON_TAG, 'minAppVersion': '0.5.4',
                'package': {'name': f'video-assist-1.0.0-{addons.PYTHON_TAG}.zip',
                            'url': addons.package_url('video-assist', '1.0.0'),
                            'size': 10, 'sha256': 'a' * 64}}
        data.update(over)
        return data

    def test_manifest_validation(self):
        release = addons.parse_manifest('video-assist', self.manifest())
        self.assertEqual(release.version, '1.0.0')
        self.assertTrue(addons.manifest_url('video-assist').endswith(f'latest-{addons.PYTHON_TAG}.json'))
        for bad in ({'python': 'cp39'}, {'addonApi': 2}, {'product': 'x'},
                    {'package': {**self.manifest()['package'], 'url': 'https://evil.example/a.zip'}}):
            with self.assertRaises(addons.AddonError):
                addons.parse_manifest('video-assist', self.manifest(**bad))

    def test_install_status_and_uninstall(self):
        self.assertEqual(addons.status('video-assist'), 'missing')
        archive = addon_zip(os.path.join(self.tmp, 'a.zip'))
        addons.install_archive('video-assist', archive)
        self.assertEqual(addons.status('video-assist'), 'ready')
        self.assertEqual(addons.installed_version('video-assist'), '1.0.0')
        self.assertTrue(addons.model_path('video-assist').endswith(os.path.join('models', 'm.task')))
        # 已加载时只能标记，下次启动再删
        with patch.dict(addons._loaded, {'video-assist': object()}):
            self.assertEqual(addons.uninstall('video-assist'), 'pending')
            self.assertEqual(addons.status('video-assist'), 'missing')
        addons.cleanup_pending()
        self.assertFalse(os.path.exists(addons.install_dir('video-assist')))

    def test_unsafe_or_incompatible_archives_are_rejected(self):
        bad = addon_zip(os.path.join(self.tmp, 'bad.zip'), extra={'../evil.txt': 'x'})
        with self.assertRaises(addons.AddonError):
            addons.install_archive('video-assist', bad)
        info = {'id': 'video-assist', 'version': '1.0.0', 'addonApi': 1, 'python': 'cp27',
                'module': 'video_assist', 'site': 'site', 'model': 'models/m.task'}
        old = addon_zip(os.path.join(self.tmp, 'old.zip'), info=info)
        with self.assertRaises(addons.AddonError):
            addons.install_archive('video-assist', old)
        self.assertEqual(addons.status('video-assist'), 'missing')
        root = addons.addons_root()
        self.assertFalse(os.path.isdir(root) and [n for n in os.listdir(root) if n.startswith('.staging')])

    def test_download_checks_size_and_hash(self):
        import hashlib
        payload = b'x' * 1000
        release = addons.AddonRelease('video-assist', '1.0.0', addons.package_url('video-assist', '1.0.0'),
                                      1000, hashlib.sha256(payload).hexdigest())

        class Resp(io.BytesIO):
            headers = {'Content-Length': '1000'}

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False
        dest = os.path.join(self.tmp, 'd.zip')
        seen = []
        addons.download(release, dest, lambda d, t: seen.append(d), opener=lambda url: Resp(payload))
        self.assertTrue(os.path.isfile(dest))
        self.assertEqual(seen[-1], 1000)
        wrong = addons.AddonRelease('video-assist', '1.0.0', release.url, 1000, 'b' * 64)
        with self.assertRaises(addons.AddonError):
            addons.download(wrong, dest + '2', opener=lambda url: Resp(payload))
        self.assertFalse(os.path.exists(dest + '2.part'))


# ── run mode / UI ────────────────────────────────────────────────────────

class RunControllerIntegrationTests(unittest.TestCase):
    def controller(self, settings):
        from engine.run_controller import RunController
        self.cfg = {'camera_assist': settings, 'buttons': []}
        scene = SimpleNamespace(get_config=lambda: self.cfg)
        ctrl = RunController(scene, None)
        self.messages = []
        ctrl.camera_assist_message.connect(self.messages.append)
        return ctrl

    def test_disabled_or_missing_addon_does_not_start(self):
        ctrl = self.controller({'enabled': False})
        ctrl._start_camera_assist()
        self.assertIsNone(ctrl._cam_assist)
        ctrl = self.controller(cfg(right={'role': 'move'}))
        with patch('core.addons.status', return_value='missing'):
            ctrl._start_camera_assist()
        self.assertIsNone(ctrl._cam_assist)
        self.assertEqual(self.messages, ['addon'])

    def test_gamepad_needed_only_for_enabled_stick_or_gp_targets(self):
        self.assertFalse(self.controller(cfg(right={'role': 'move'}))._profile_uses_gamepad())
        self.assertTrue(self.controller(cfg(right={'role': 'move', 'output': 'stick'}))._profile_uses_gamepad())
        off = cfg(left={'role': 'gestures', 'gestures': {'Victory': 'gp:A'}})
        off['enabled'] = False
        self.assertFalse(self.controller(off)._profile_uses_gamepad())

    def test_running_routes_edges_keeps_camera_on_profile_switch_and_releases(self):
        from engine.camera_assist_runtime import CameraAssistRuntime
        ctrl = self.controller(cfg(left={'role': 'gestures'}))
        with patch.object(CameraAssistRuntime, 'start', return_value=(True, '')),                 patch.object(CameraAssistRuntime, 'tick', return_value=[('e', 'p')]),                 patch.object(CameraAssistRuntime, 'stop', return_value=[('e', 'r')]) as stop,                 patch.object(type(ctrl), '_smart_trigger') as smart:
            ctrl._start_camera_assist()
            runtime = ctrl._cam_assist
            self.assertIsNotNone(runtime)
            self.assertTrue(ctrl.camera_assist_active)
            ctrl._poll_camera_assist()
            smart.assert_called_with('e', 'p')
            # 切换方案: 同一个运行时, 摄像头不重开, 只换映射
            self.cfg['camera_assist'] = cfg(right={'role': 'air_mouse'})
            ctrl._release_camera_assist()
            ctrl._start_camera_assist()
            self.assertIs(ctrl._cam_assist, runtime)
            self.assertEqual(runtime.config['hands']['right']['role'], 'air_mouse')
            ctrl._stop_camera_assist()
            stop.assert_called_once()
            smart.assert_called_with('e', 'r')
            self.assertIsNone(ctrl._cam_assist)


class ToolbarTests(unittest.TestCase):
    def test_camera_tab_states(self):
        from core.i18n import load_locale
        load_locale('zh-CN')
        from views.edit_toolbar import EditToolbar
        bar = EditToolbar()
        try:
            bar.set_input_tab('camera')
            from views.edit_toolbar import INPUT_TABS
            self.assertEqual(bar._input_stack.currentIndex(), INPUT_TABS.index('camera'))
            bar.set_camera_assist_state('missing')
            self.assertEqual(bar._cam_btn._text_lbl.text(), '下载组件')
            self.assertIn('需要先下载组件', bar._cam_status_lbl.text())
            bar.set_camera_assist_state('ready', enabled=True)
            self.assertEqual(bar._cam_btn._text_lbl.text(), '摄像头设置')
            self.assertIn('本方案已启用', bar._cam_status_lbl.text())
        finally:
            bar.close()


# ── round 2: custom gestures, own poses, calibration data ───────────────

from video_assist.classifier import GestureClassifier, PoseClassifier  # noqa: E402
from video_assist.geometry import normalize_hand  # noqa: E402


def norm(**kw):
    return normalize_hand(flat_hand(**kw), 'right', 1.0)


class ClassifierTests(unittest.TestCase):
    def test_knn_recognises_rejects_and_evaluates(self):
        import random
        r = random.Random(3)

        def jitter(sample):
            return [v + r.gauss(0, 0.01) for v in sample]
        fist = [jitter(norm(spread=0.8)) for _ in range(30)]
        spread = [jitter(norm(spread=1.9)) for _ in range(30)]
        c = GestureClassifier([('fist', fist), ('spread', spread)])
        self.assertEqual(c.classify(jitter(norm(spread=0.8))).label, 'fist')
        self.assertEqual(c.classify(jitter(norm(spread=1.9))).label, 'spread')
        weird = [v + 3.0 for v in norm(spread=1.3)]
        self.assertEqual(c.classify(weird).label, 'None')          # 超出半径: 不硬分
        ev = {e['id']: e for e in c.evaluate()}
        self.assertGreater(ev['fist']['accuracy'], 0.9)
        # 「乱动」负样本赢了就是 None
        c2 = GestureClassifier([('fist', fist)], negatives=[jitter(norm(spread=1.9)) for _ in range(30)])
        self.assertEqual(c2.classify(jitter(norm(spread=1.9))).label, 'None')

    def test_own_grip_and_open_with_hysteresis(self):
        pose = PoseClassifier([norm(spread=1.1)] * 5, [norm(spread=1.6)] * 5)
        self.assertFalse(pose.update(norm(spread=1.15))[1])
        self.assertTrue(pose.update(norm(spread=1.58))[1])
        self.assertTrue(pose.update(norm(spread=1.33))[1])         # 中间: 保持张开
        self.assertFalse(pose.update(norm(spread=1.12))[1])


class SlotOptionTests(unittest.TestCase):
    def test_custom_beats_builtin_and_disabled_builtin_is_ignored(self):
        p = SlotProcessor('right')
        sample = normalize_hand(flat_hand(spread=0.8), 'right', 4 / 3)
        p.set_options(gestures=[('abc', [sample] * 20)])
        info = None
        for t in range(0, 300, 33):
            info = p.update(recognized(gesture='Victory', spread=0.8), 4 / 3, 640, 480, t)
        self.assertEqual(info.shape, 'custom:abc')
        q = SlotProcessor('right')
        q.set_options(disabled=['Victory'])
        for t in range(0, 300, 33):
            info = q.update(recognized(gesture='Victory'), 4 / 3, 640, 480, t)
        self.assertIsNone(info.shape)
        self.assertEqual(len(info.sample), 63)


class TrackerModeTests(unittest.TestCase):
    def test_single_hand_and_learned_label_map(self):
        obs = lambda x, label: SimpleNamespace(x=x, y=0.5, label=label)  # noqa: E731
        t = HandTracker('single:left')
        self.assertEqual(list(t.assign([obs(0.9, 'Right')], 0)), ['left'])
        t = HandTracker('label', {'Left': 'right', 'Right': 'left'})   # 俯拍看手背: 标签反过来
        a, b = obs(0.2, 'Right'), obs(0.8, 'Left')
        self.assertEqual(t.assign([a, b], 0), {'left': a, 'right': b})


class CameraProfileTests(unittest.TestCase):
    def setUp(self):
        from core import camera_profile
        self.cp = camera_profile
        self.tmp = tempfile.mkdtemp()
        self._patch = patch.object(camera_profile, '_settings_dir', lambda: self.tmp)
        self._patch.start()

    def tearDown(self):
        self._patch.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_calibration_and_library_round_trip(self):
        cp = self.cp
        cal = cp.load_calibration()
        self.assertFalse(cp.is_calibrated(cal))
        cal.update(camera={'device': '', 'rotate': 90, 'mirror': True})
        cal['poses']['left'] = {'grip': [norm(spread=1.1)], 'open': [norm(spread=1.8)], 'junk': 1}
        cp.save_calibration(cal)
        again = cp.load_calibration()
        self.assertTrue(cp.hand_ready(again, 'left'))
        self.assertFalse(cp.uses_own_pose(again, 'left'))          # 录了但还在用默认
        self.assertEqual(cp.worker_options(cp.default_library(), again, 'left')['grip'], [])
        again['poses']['left']['use'] = 'own'
        self.assertEqual(len(cp.worker_options(cp.default_library(), again, 'left')['grip']), 1)
        self.assertEqual(cp.worker_split(again, {'hands': {'right': {'enabled': False}}}), 'single:left')
        self.assertEqual(cp.worker_split(again, {'hands': {}}), 'position')
        lib = cp.load_library()
        g = cp.new_gesture('OK 手势')
        g['samples'] = [norm(spread=1.2)] * 3
        lib['hands']['right']['gestures'].append(g)
        cp.save_library(lib)
        lib2 = cp.load_library()
        self.assertEqual(cp.find_gesture(lib2, 'right', g['id'])['name'], 'OK 手势')
        opts = cp.worker_options(lib2, again, 'right', ['Victory', 'custom:' + g['id']])
        self.assertEqual(opts['disabled'], ['Victory'])
        self.assertEqual(opts['gestures'], [])                       # 本方案禁用了这个自定义手势
        self.assertEqual(len(cp.worker_options(lib2, again, 'right')['gestures']), 1)


class RecorderTests(unittest.TestCase):
    def test_recorder_counts_down_then_collects_one_hand(self):
        from views.camera_recorder import Recorder
        r = Recorder()
        got = []
        r.start('left', 0, got.append, countdown_ms=0)
        frame = lambda t: snap(t, t, left=HandInfo('left', present=True, t_ms=t, sample=tuple([0.1] * 63)))  # noqa: E731
        r.feed(frame(1))
        self.assertEqual(got, [[[0.1] * 63]])
        self.assertFalse(r.busy)


class ComponentsTests(unittest.TestCase):
    def test_version_compare_and_driver_states(self):
        from core import components
        self.assertEqual(components._cmp('1.22.0', '1.22.0'), 0)
        self.assertLess(components._cmp('1.5.9', '1.5.230'), 0)
        self.assertLess(components._cmp(None, '1.0.0'), 0)
        with patch('core.gamepad_assist.driver_status', return_value={'vigem': 'ok', 'hidhide': 'missing'}),                 patch('core.gamepad_install._installed_version', return_value='1.21.0'),                 patch('core.hidhide.installed_version', return_value=None),                 patch('core.components.uninstall_version', return_value=None):
            info = components.gamepad_info()
        self.assertEqual(info['state'], 'missing')
        self.assertEqual(info['drivers'][0]['state'], 'update')      # 1.21.0 < 内置 1.22.0
        self.assertEqual(sorted(info['needs']), ['hidhide', 'vigem'])

    def test_addon_update_detection(self):
        from core import components
        with patch('core.addons.status', return_value='ready'),                 patch('core.addons.installed_version', return_value='1.0.0'),                 patch('core.addons.is_dev', return_value=False),                 patch('core.addons.is_loaded', return_value=False):
            self.assertEqual(components.addon_info('1.1.0')['state'], 'update')
            self.assertEqual(components.addon_info('1.0.0')['state'], 'installed')


class PhysicalMouseTests(unittest.TestCase):
    def test_stray_counts_are_not_mouse_use(self):
        from core import cursor_input as ci
        with patch.object(ci, '_physical_at', 0.0), patch.object(ci, '_physical_acc', [0.0, 0]):
            ci.note_physical(1, 0, 0, now=10.0)
            ci.note_physical(0, -2, 0, now=10.05)
            self.assertEqual(ci.last_physical_mouse(), 0.0)              # a hand resting on the mouse
            ci.note_physical(3, 0, 0, now=10.4)
            self.assertEqual(ci.last_physical_mouse(), 0.0)              # new window
            ci.note_physical(4, 3, 0, now=10.45)
            self.assertEqual(ci.last_physical_mouse(), 10.45)            # really moving
            ci.note_physical(0, 0, 0x0001, now=11.0)
            self.assertEqual(ci.last_physical_mouse(), 11.0)             # a button always counts


if __name__ == '__main__':
    unittest.main()
