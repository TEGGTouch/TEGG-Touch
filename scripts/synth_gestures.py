"""Built-in gesture poses for the 3D illustrations, made from one real open hand.

    python scripts/synth_gestures.py [--preview out.png]

Takes the recorded open hand in assets/hand3d/preset_hands.json (real bone proportions) and bends
the fingers joint by joint (curling towards the palm about each finger's own sideways axis) into the
7 MediaPipe gestures; thumb up / down are turned 90 degrees so the thumb points up / down on screen.
Writes the poses into preset_hands.json under 'gestures' (views/hand_icon.shape_pixmap uses them).
"""

from __future__ import annotations

import json
import math
import os
import sys

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
PATH = os.path.join(ROOT, 'assets', 'hand3d', 'preset_hands.json')
FINGERS = {'thumb': (1, 2, 3, 4), 'index': (5, 6, 7, 8), 'middle': (9, 10, 11, 12), 'ring': (13, 14, 15, 16),
           'pinky': (17, 18, 19, 20)}


def rot(axis, angle):
    axis = axis / np.linalg.norm(axis)
    k = np.array([[0, -axis[2], axis[1]], [axis[2], 0, -axis[0]], [-axis[1], axis[0], 0]])
    return np.eye(3) + math.sin(angle) * k + (1 - math.cos(angle)) * k @ k


class Pose:
    def __init__(self, sample):
        self.p = np.array(sample, dtype=float).reshape(21, 3)
        self.p -= self.p[0]
        a = self.p[9] - self.p[0]
        a /= np.linalg.norm(a)
        b = self.p[5] - self.p[17]
        b -= a * (a @ b)
        b /= np.linalg.norm(b)
        n = np.cross(a, b)
        self.palm = n if n[2] > 0 else -n          # the palm side faces away from the (overhead) camera
        self.forward, self.side = a, b

    def bend(self, finger, angles, toward=None):
        """Curl a finger: angles (degrees) at its 3 joints, towards the palm (or `toward`)."""
        chain = FINGERS[finger]
        target = toward if toward is not None else self.palm
        d = self.p[chain[1]] - self.p[chain[0]]
        axis = np.cross(d, target)
        if np.linalg.norm(axis) < 1e-9:
            return self
        for joint, deg in zip(chain[:3], angles):
            r = rot(axis, math.radians(deg))
            origin = self.p[joint]
            for k in chain[chain.index(joint) + 1:]:
                self.p[k] = origin + r @ (self.p[k] - origin)
        return self

    def spread(self, finger, deg):
        """Swing a finger sideways about its root: positive = towards the little finger, negative = towards
        the thumb side (for the thumb: negative opens it away from the hand)."""
        chain = FINGERS[finger]
        r = rot(self.palm, math.radians(deg))
        origin = self.p[chain[0]]
        for k in chain[1:]:
            self.p[k] = origin + r @ (self.p[k] - origin)
        return self

    def turn(self, deg):
        """Turn the whole hand in the picture plane (about the camera axis)."""
        r = rot(np.array([0.0, 0.0, 1.0]), math.radians(deg))
        self.p = (r @ self.p.T).T
        return self

    def point_thumb(self, up=True):
        """Turn the hand in the picture so the thumb points straight up (or down) on screen."""
        d = self.p[4] - self.p[1]
        angle = math.degrees(math.atan2(d[1], d[0]))      # screen: y grows downwards
        return self.turn((-90 if up else 90) - angle)

    def thumb_tuck(self):
        """Thumb folded over the curled index / middle fingers, as in a fist."""
        self.bend('thumb', (20, 35, 45), toward=self.palm * 0.6 + self.side * -0.8)
        return self

    def sample(self):
        return [round(float(v), 3) for v in self.p.reshape(-1)]


def make(open_sample) -> dict:
    curl = (82, 100, 65)

    def base():
        return Pose(open_sample)

    def fist(p, keep=()):
        for f in ('index', 'middle', 'ring', 'pinky'):
            if f not in keep:
                p.bend(f, curl)
        return p
    out = {}
    out['Open_Palm'] = base().sample()
    out['Closed_Fist'] = fist(base()).thumb_tuck().sample()
    out['Pointing_Up'] = fist(base(), keep=('index',)).thumb_tuck().sample()
    out['Victory'] = fist(base(), keep=('index', 'middle')).spread('index', -11).spread('middle', 9).thumb_tuck().sample()
    out['ILoveYou'] = fist(base(), keep=('index', 'pinky')).spread('thumb', -28).spread('pinky', 6).sample()
    out['Thumb_Up'] = fist(base()).spread('thumb', 10).point_thumb(up=True).sample()
    out['Thumb_Down'] = fist(base()).spread('thumb', 10).point_thumb(up=False).sample()
    return out


def main():
    data = json.load(open(PATH, encoding='utf-8'))
    data['gestures'] = make(data['poses']['open'])
    data['gestures_source'] = 'synthesised from the recorded open hand (scripts/synth_gestures.py)'
    with open(PATH, 'w', encoding='utf-8') as f:
        json.dump(data, f, separators=(',', ':'))
    print('wrote', list(data['gestures']))
    if '--preview' in sys.argv:
        out = sys.argv[sys.argv.index('--preview') + 1]
        from PyQt6.QtCore import QRectF, Qt
        from PyQt6.QtGui import QColor, QImage, QPainter
        from PyQt6.QtWidgets import QApplication
        app = QApplication([])  # noqa: F841
        from views import hand3d
        model = hand3d.hand()
        names = list(data['gestures'])
        cell = 170
        sheet = QImage(cell * len(names), cell + 24, QImage.Format.Format_ARGB32)
        sheet.fill(QColor('#262626'))
        p = QPainter(sheet)
        for i, name in enumerate(names):
            p.drawImage(i * cell + 5, 5, model.render(data['gestures'][name], cell - 10))
            p.setPen(QColor('#BBBBBB'))
            p.drawText(QRectF(i * cell, cell, cell, 22), Qt.AlignmentFlag.AlignCenter, name)
        p.end()
        sheet.save(out)
        print('preview', out)


if __name__ == '__main__':
    main()
