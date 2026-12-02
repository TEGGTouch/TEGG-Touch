"""
TEGG Touch - views/hand_icon.py
Hand-shape icons in the mannequin style of the Esports Lab grip pictures: light grey
segments with round ends, a darker outline, round joints.

Drawn from 21 MediaPipe points (palm units, wrist at the origin, x right, y up is
negative) — the built-in gestures from the templates below, custom gestures from the
average of their recorded samples (the add-on's normalised samples use the same frame).
"""

from __future__ import annotations

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QPainter, QPainterPath, QPen, QPixmap

FILL = QColor('#C9C9CF')
OUTLINE = QColor('#6E6E78')
JOINT = QColor('#B4B4BC')
FINGERS = ((1, 2, 3, 4), (5, 6, 7, 8), (9, 10, 11, 12), (13, 14, 15, 16), (17, 18, 19, 20))
PALM = (0, 1, 5, 9, 13, 17)

# 右手、手背朝上看、手指朝上（俯拍画面里的样子），拇指在左边
OPEN = [(0, 0),
        (-0.25, -0.15), (-0.45, -0.35), (-0.6, -0.55), (-0.72, -0.72),
        (-0.3, -0.95), (-0.35, -1.35), (-0.38, -1.6), (-0.4, -1.8),
        (0, -1), (0, -1.45), (0, -1.72), (0, -1.95),
        (0.25, -0.92), (0.28, -1.3), (0.3, -1.55), (0.32, -1.75),
        (0.45, -0.8), (0.52, -1.1), (0.56, -1.3), (0.6, -1.45)]


def _patch(base, patch):
    return [patch.get(i, p) for i, p in enumerate(base)]


# 握起来的手指从上面只看得到指节：中节、末节缩到第一节末端
_CURLED = {6: (-0.33, -1.22), 7: (-0.33, -1.22), 8: (-0.33, -1.22),
           10: (0, -1.28), 11: (0, -1.28), 12: (0, -1.28),
           14: (0.26, -1.18), 15: (0.26, -1.18), 16: (0.26, -1.18),
           18: (0.48, -1.04), 19: (0.48, -1.04), 20: (0.48, -1.04)}
_THUMB_IN = {2: (-0.42, -0.4), 3: (-0.36, -0.66), 4: (-0.2, -0.82)}
FIST = _patch(OPEN, {**_CURLED, **_THUMB_IN})
POINTING_UP = _patch(FIST, {6: (-0.33, -1.38), 7: (-0.35, -1.66), 8: (-0.36, -1.9)})
THUMB_UP = _patch(FIST, {1: (-0.3, -0.2), 2: (-0.56, -0.5), 3: (-0.66, -0.92), 4: (-0.7, -1.36)})
THUMB_DOWN = [(x, -1.3 - y) for x, y in THUMB_UP]
VICTORY = _patch(FIST, {5: (-0.28, -0.95), 6: (-0.44, -1.36), 7: (-0.53, -1.62), 8: (-0.6, -1.86),
                        9: (0, -1), 10: (0.05, -1.46), 11: (0.08, -1.74), 12: (0.11, -1.98)})
ILOVEYOU = _patch(FIST, {2: (-0.5, -0.35), 3: (-0.74, -0.48), 4: (-0.96, -0.58),
                         6: (-0.33, -1.38), 7: (-0.35, -1.66), 8: (-0.36, -1.9),
                         18: (0.53, -1.12), 19: (0.57, -1.36), 20: (0.61, -1.56)})
# 握鼠标的样子：手指往前伸、指尖往下弯（从上面看，末两节变短）
GRIP = _patch(OPEN, {2: (-0.5, -0.42), 3: (-0.62, -0.64), 4: (-0.68, -0.82),
                     6: (-0.34, -1.28), 7: (-0.34, -1.37), 8: (-0.33, -1.41),
                     10: (0, -1.36), 11: (0, -1.45), 12: (0, -1.49),
                     14: (0.27, -1.24), 15: (0.28, -1.32), 16: (0.28, -1.36),
                     18: (0.5, -1.03), 19: (0.52, -1.09), 20: (0.52, -1.12)})
TEMPLATES = {'Closed_Fist': FIST, 'Open_Palm': OPEN, 'Pointing_Up': POINTING_UP, 'Thumb_Up': THUMB_UP,
             'Thumb_Down': THUMB_DOWN, 'Victory': VICTORY, 'ILoveYou': ILOVEYOU}


def pose_from_samples(samples):
    """Average of normalised samples (63 numbers each) -> 21 (x, y) points, or None."""
    if not samples:
        return None
    n = len(samples)
    return [(sum(s[i * 3] for s in samples) / n, sum(s[i * 3 + 1] for s in samples) / n) for i in range(21)]


def paint_hand(p: QPainter, rect: QRectF, points, mirror: bool = False):
    if not points or len(points) != 21:
        return
    pts = [(-x if mirror else x, y) for x, y in points]
    xs, ys = [x for x, _ in pts], [y for _, y in pts]
    w, h = max(xs) - min(xs), max(ys) - min(ys)
    span = max(w, h, 0.5) * 1.18
    scale = min(rect.width(), rect.height()) / span
    cx, cy = (max(xs) + min(xs)) / 2, (max(ys) + min(ys)) / 2
    at = [QPointF(rect.center().x() + (x - cx) * scale, rect.center().y() + (y - cy) * scale) for x, y in pts]
    width = 0.25 * scale
    outline = max(1.0, width * 0.11)
    palm = QPainterPath()
    palm.moveTo(at[PALM[0]])
    for i in PALM[1:]:
        palm.lineTo(at[i])
    palm.closeSubpath()
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing)

    def stroke(color, w):
        return QPen(color, w, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    # 手掌：深色描边 + 浅灰填充
    p.setPen(stroke(OUTLINE, width + outline * 2))
    p.setBrush(OUTLINE)
    p.drawPath(palm)
    p.setPen(stroke(FILL, width))
    p.setBrush(FILL)
    p.drawPath(palm)
    # 每根手指单独描边再填充，从小指画到拇指（拇指在最上层），手指之间分得清
    for finger in reversed(FINGERS):
        chain = [at[finger[0] - 1] if finger[0] != 1 else at[0]] + [at[i] for i in finger]
        if finger[0] == 1:
            chain = chain[1:]                       # 拇指从根部关节画起，不压在手掌中间
        path = QPainterPath()
        path.moveTo(chain[0])
        for point in chain[1:]:
            path.lineTo(point)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(stroke(OUTLINE, width + outline * 2))
        p.drawPath(path)
        p.setPen(stroke(FILL, width))
        p.drawPath(path)
        # 关节球：只画在两段都有长度的关节上
        p.setPen(QPen(OUTLINE, outline * 0.7))
        p.setBrush(JOINT)
        for a, b, c in zip(chain, chain[1:], chain[2:]):
            if (abs(a.x() - b.x()) + abs(a.y() - b.y()) > 1) and (abs(b.x() - c.x()) + abs(b.y() - c.y()) > 1):
                p.drawEllipse(b, width * 0.3, width * 0.3)
    p.restore()


def hand_pixmap(points, size: int = 40, mirror: bool = False, ratio: float = 2.0) -> QPixmap:
    pix = QPixmap(int(size * ratio), int(size * ratio))
    pix.setDevicePixelRatio(ratio)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    paint_hand(p, QRectF(1, 1, size - 2, size - 2), points, mirror)
    p.end()
    return pix


def shape_pixmap(shape: str, size: int = 40, slot: str = 'right') -> QPixmap:
    """Icon of a built-in gesture; the left hand is drawn mirrored. 3D from a recorded example when
    assets/hand3d/preset_hands.json has one (key 'gestures'), else the flat template."""
    from views import hand3d
    sample = (hand3d.preset().get('gestures') or {}).get(shape)
    pix = hand3d.pixmap(sample, size, mirror=slot == 'left', wait=False) if sample else None
    return pix or hand_pixmap(TEMPLATES.get(shape, OPEN), size, mirror=slot == 'left')


def samples_pixmap(samples, size: int = 40, slot: str = 'right') -> QPixmap:
    """Icon of a custom gesture / own pose from its recorded samples: the 3D hand in the most typical
    recorded frame (views/hand3d.py); left-hand samples are stored mirrored into a right hand, so
    they are drawn mirrored back. Falls back to the flat drawing."""
    from views import hand3d
    if not samples:                                  # 还没录: 这只手的 3D 张开手掌占位
        return preset_pixmap('open', size, slot)
    pix = hand3d.pixmap(hand3d.medoid(samples), size, mirror=slot == 'left', wait=False)
    return pix or hand_pixmap(pose_from_samples(samples) or OPEN, size, mirror=slot == 'left')


def preset_pixmap(kind: str, size: int = 44, slot: str = 'right') -> QPixmap:
    """The preset grip / open hand (the developer's recorded poses), 3D; flat drawing as fall-back."""
    from views import hand3d
    sample = (hand3d.preset().get('poses') or {}).get(kind)
    pix = hand3d.pixmap(sample, size, mirror=slot == 'left', wait=False) if sample else None
    return pix or hand_pixmap(GRIP if kind == 'grip' else OPEN, size, mirror=slot == 'left')
