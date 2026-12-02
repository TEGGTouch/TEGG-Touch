"""
TEGG Touch - views/camera_assist_dialog.py
「摄像头设置」: Camera Assist settings (engine/camera_mapper.py, core/camera_profile.py).

Layout (agreed 2026-11-28, v4):
  left    left-hand column      | centre  camera (always visible) | right   right-hand column
  centre  live picture with both hands drawn (left blue, right amber; MediaPipe's own
          left / right guess and confidence under each hand; the move hand also shows its
          centre and dead zone; countdown / recording progress on top), frame rate /
          recognition time / offline, then the camera settings: camera, rotation, which
          hands are used, how two hands are told apart, mirror.
  hand    name + live state, role (off / gestures → keys / air mouse / move), then that
          role's settings directly:
            gestures → keys   list: icon, name, on/off, key — the 7 built-ins, then this
                              hand's own custom gestures, then 「＋ 自定义手势」
            air mouse         record this hand's own grip and own open hand (required:
                              every hand is different), a small live window, sliders
            move              direction wheel (8 / 4 sectors with their keys, lit by the
                              hand; click a sector to change its key) + options
          Level 2 inside the column (the camera stays visible), with 「‹ 返回」:
            key picker        click a key (gesture or direction)
            custom gesture    click a custom gesture's name or 「＋ 自定义手势」: name,
                              record 2 s / record more, accuracy and look-alike warning,
                              this hand's "random movement" samples, delete
Global (all profiles): camera settings, the user's own grip / open hand, custom
gestures — recordings are saved at once, camera settings on Save. Per profile: enabled, each hand's role, keys, disabled gestures — on Save.
The window is frameless; drag it by any empty area.
"""

from __future__ import annotations

import copy
import logging
import math
import threading
import time

from PyQt6.QtCore import QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QImage, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import (QComboBox, QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
                             QPushButton, QScrollArea, QSlider, QStackedWidget, QVBoxLayout, QWidget)

from core import camera_profile
from core.constants import WHEEL_GAP_PX
from core.i18n import get_font
from engine.camera_mapper import (default_hand, CUSTOM, DEFAULT_MOVE_ACTIONS, SHAPES, SLOTS, CameraMapper,
                                  normalize_config)
from views.button_editor_dialog import C_PM_BG
from views.camera_recorder import Recorder
from engine.finger_learn import model_items
from views.finger_wizard import GROUP_NAMES, GROUPS, PROBLEM_GROUP, FingerWizard, load_takes, own_clip, save_takes
from engine.move_learn import CLASSES as MOVE_ITEMS
from engine.move_learn import MIN_FRAMES as MOVE_MIN_FRAMES
from views.gamepad_mapping_dialog import (DIRECTION_NAMES, PRIMARY_BTN, SECONDARY_BTN, SLIDER_STYLE,
                                          GamepadMappingDialog, short_label)
from views.hand3d import AnimatedHand
from views.hand3d import preset as hand3d_preset
from views.hand_icon import GRIP, OPEN, hand_pixmap, preset_pixmap, samples_pixmap, shape_pixmap
from views.keyboard_overview_dialog import action_text
from views.key_remap_dialog import KeyRemapDialog, _CheckToggle, _make_font
from views.ui_components import AMBER_BG, RECESSED_BG, segmented_row, ui_text

ADDON_ID = 'video-assist'
SLOT_NAMES = {'left': ('左手', 'Left hand'), 'right': ('右手', 'Right hand')}
SLOT_COLORS = {'left': '#38BDF8', 'right': '#F43F5E'}     # 左手蓝、右手玫红
ROLES = (('gestures', ('手势→按键', 'Gestures')),
         ('air_mouse', ('空气鼠标', 'Air Mouse')), ('move', ('移动', 'Move')))
log = logging.getLogger(__name__)

ROLE_HINTS = {
    'off': ('这只手不参与。', 'This hand is not used.'),
    'gestures': ('做出手势就按下对应按键，手势结束就松开。', 'A gesture holds its key until it ends.'),
    'air_mouse': ('用手势模拟鼠标的移动、点击和滚动。', 'Hand gestures as a mouse: move, click and scroll.'),
    'move': ('手离开停稳的位置，就出方向键或左摇杆。', 'Moving the hand away from where it rested gives WASD or the stick.'),
}
SHAPE_NAMES = {
    'Closed_Fist': ('握拳', 'Fist'), 'Open_Palm': ('张开手掌', 'Open palm'),
    'Pointing_Up': ('竖食指', 'Point up'), 'Thumb_Up': ('竖大拇指', 'Thumb up'),
    'Thumb_Down': ('大拇指朝下', 'Thumb down'), 'Victory': ('比 V', 'Victory'),
    'ILoveYou': ('我爱你手势', 'I love you'),
}
OUTPUTS = (('dir8', ('8 方向', '8-way')), ('dir4', ('4 方向', '4-way')), ('stick', ('左摇杆', 'Stick')))
STATE_TEXT = {
    'off': ('不用', 'Off'), 'no-hand': ('没看到手', 'No hand'), 'ready': ('看到手', 'Hand seen'),
    'active': ('工作中', 'Active'), 'arming': ('等手停稳', 'Waiting for rest'),
    'mouse': ('真鼠标在动', 'Real mouse moving'), 'lifted': ('已拿起（张开手）', 'Lifted (open hand)'),
    'need-pose': ('先录你的握姿和张开手', 'Record your grip and open hand first'),
    'scroll': ('滚动中（两指手势）', 'Scrolling (two-finger pose)'),
    'reset': ('重置中心：手放回去停稳', 'Recentering: rest your hand'),
}
FINGER_NAMES = {'tap_index': ('食指点一下', 'Index tap'), 'tap_middle': ('中指点一下', 'Middle tap')}
ON_OFF = ((True, ('启用', 'On')), (False, ('禁用', 'Off')))
SECTOR_ANGLES = {'right': 0, 'up_right': 45, 'up': 90, 'up_left': 135, 'left': 180,
                 'down_left': 225, 'down': 270, 'down_right': 315}
MODEL_LABELS = {'Left': ('左手', 'left'), 'Right': ('右手', 'right')}
HAND_CONNECTIONS = ((0, 1), (1, 2), (2, 3), (3, 4), (0, 5), (5, 6), (6, 7), (7, 8), (5, 9), (9, 10),
                    (10, 11), (11, 12), (9, 13), (13, 14), (14, 15), (15, 16), (13, 17), (17, 18),
                    (18, 19), (19, 20), (0, 17))
CELL_BTN = SECONDARY_BTN.replace('padding: 0 16px', 'padding: 0 8px')
ACTIVE_BTN = ("QPushButton { background: #14532D; color: #F0F0F0; border: 2px solid #4ADE80; "
              "border-radius: 6px; padding: 0 8px; }")
LINK_BTN = ("QPushButton { background: transparent; color: #DDD; border: none; text-align: left; padding: 0; } "
            "QPushButton:hover { color: #FFF; text-decoration: underline; }")
CENTER_W = 580
COMBO_STYLE = (f"QComboBox {{ background: {RECESSED_BG}; color: #E0E0E0; border: 1px solid #444; border-radius: 6px; "
               f"padding: 2px 28px 2px 10px; }} "
               f"QComboBox:hover {{ border-color: #666; }} "
               f"QComboBox::drop-down {{ border: none; width: 24px; subcontrol-origin: padding; "
               f"subcontrol-position: center right; }} "
               f"QComboBox QAbstractItemView {{ background: #2A2A2A; color: #E0E0E0; border: 1px solid #555; "
               f"selection-background-color: {AMBER_BG}; selection-color: #1A1A1A; outline: none; padding: 4px; }}")
HAND_W = 310
PAGE_RIGHT = 8           # scroll pages: room between the content and the scroll bar
ROW_BTN_W = 92           # record buttons on the hand pages
ROW_TEXT_W = 120         # one-line status under a row title (elided; wider would widen the page)
LABEL_W = 44             # left labels 使用 / 输出: same width, so the controls after them line up


def shape_name(shape, library=None, slot=None) -> str:
    if isinstance(shape, str) and shape.startswith(CUSTOM):
        g = camera_profile.find_gesture(library, slot, shape[len(CUSTOM):]) if library and slot else None
        return g['name'] if g else ui_text('自定义手势', 'Custom gesture')
    return ui_text(*SHAPE_NAMES.get(shape, (shape, shape)))


def target_label(action: str, limit: int = 14) -> str:
    """'w+d' -> 'W+D', 'gp:A' -> 'A', 'xmacro:Combo' -> 'Combo'; long ones end with '…'."""
    parts = [short_label(p.strip()) for p in action.split('+') if p.strip()]
    text = '+'.join(p.upper() if len(p) == 1 else p for p in parts)
    return text if len(text) <= limit else text[:limit - 1] + '…'


class _CameraPreview(QWidget):
    """Camera picture with both hands drawn on it, plus the recorder's countdown."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.image = None
        self.snapshot = None
        self.status = {}
        self.roles = {}
        self.centers = {}           # slot -> ((x, y) 0..1 of the picture, radius 0..1 of height)
        self.names = {}             # slot -> function(shape) -> display name
        self.overlay = None         # (big, small, progress)
        self.message = ui_text('正在打开摄像头…', 'Opening the camera…')

    def set_frame(self, image: QImage):
        self.image = image
        self.update()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        height = self.width() * 3 // 4
        if self.height() != height:
            self.setFixedHeight(height)

    def set_state(self, snapshot, status, roles, centers, overlay=None):
        self.snapshot, self.status, self.roles, self.centers = snapshot, status, roles, centers
        self.overlay = overlay
        self.update()

    def set_message(self, text):
        self.message = text
        self.image = None
        self.update()

    def _picture_rect(self) -> QRectF:
        area = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        if self.image is None or self.image.isNull():
            return area
        w, h = self.image.width(), self.image.height()
        scale = min(area.width() / w, area.height() / h)
        pw, ph = w * scale, h * scale
        return QRectF(area.x() + (area.width() - pw) / 2, area.y() + (area.height() - ph) / 2, pw, ph)

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(RECESSED_BG))
        p.drawRoundedRect(QRectF(self.rect()), 6, 6)
        fn = get_font()
        if self.image is None or self.image.isNull():
            p.setPen(QColor('#AAA'))
            p.setFont(_make_font(fn, 13))
            p.drawText(QRectF(self.rect()).adjusted(16, 0, -16, 0),
                       Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, self.message)
            return
        rect = self._picture_rect()
        p.drawImage(rect, self.image)
        snapshot = self.snapshot
        if snapshot is not None:
            for slot in SLOTS:
                hand = snapshot.hands.get(slot)
                if hand is not None and hand.present:
                    self._paint_hand(p, rect, slot, hand, fn)
            if snapshot.status == 'error':
                p.fillRect(QRectF(rect.x(), rect.bottom() - 26, rect.width(), 26), QColor(127, 29, 29, 210))
                p.setPen(QColor('#EEE'))
                p.setFont(_make_font(fn, 11))
                p.drawText(QRectF(rect.x() + 8, rect.bottom() - 26, rect.width() - 16, 26),
                           Qt.AlignmentFlag.AlignVCenter, ui_text('识别出错：', 'Recognition error: ') + snapshot.error)
        if self.overlay is not None:
            big, small, progress = self.overlay
            p.fillRect(rect, QColor(0, 0, 0, 90))
            p.setPen(QColor(AMBER_BG))
            p.setFont(_make_font(fn, 44, bold=True))
            p.drawText(QRectF(rect.x(), rect.center().y() - 60, rect.width(), 70), Qt.AlignmentFlag.AlignCenter, big)
            # 提示可能很长, 画面旋转成竖的时也很窄: 在画面以内换行 (两边留边距), 窄画面字小一号
            p.setPen(QColor('#F0F0F0'))
            p.setFont(_make_font(fn, 15 if rect.width() >= 420 else 13, bold=True))
            margin = 20
            top = rect.center().y() + 12
            p.drawText(QRectF(rect.x() + margin, top, rect.width() - 2 * margin, rect.bottom() - 40 - top),
                       Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap, small)
            if progress > 0:
                bar = QRectF(rect.x() + 40, rect.bottom() - 26, rect.width() - 80, 8)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(255, 255, 255, 60))
                p.drawRoundedRect(bar, 4, 4)
                p.setBrush(QColor(AMBER_BG))
                p.drawRoundedRect(QRectF(bar.x(), bar.y(), bar.width() * progress, bar.height()), 4, 4)

    def _paint_hand(self, p, rect, slot, hand, fn):
        color = QColor(SLOT_COLORS[slot])

        def at(x, y):
            return QPointF(rect.x() + x * rect.width(), rect.y() + y * rect.height())
        points = [at(x, y) for x, y in hand.landmarks]
        if len(points) == 21:
            p.setPen(QPen(color, 2))
            for a, b in HAND_CONNECTIONS:
                p.drawLine(points[a], points[b])
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(color)
            for point in points:
                p.drawEllipse(point, 2.5, 2.5)
        palm = at(*hand.palm)
        center = self.centers.get(slot)
        if center is not None:
            (cx, cy), radius = center
            c = at(cx, cy)
            r = radius * rect.height()
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(QColor(255, 255, 255, 170), 1.5, Qt.PenStyle.DashLine))
            p.drawEllipse(c, r, r)
            p.setPen(QPen(color, 2))
            p.drawLine(c, palm)
            p.drawEllipse(c, 4, 4)
        role = dict(ROLES).get(self.roles.get(slot, 'off'), ('', ''))
        text = ui_text(*SLOT_NAMES[slot]) + ' · ' + ui_text(*role)
        direction = self.status.get(slot, {}).get('direction')
        if direction:
            name = self.names.get(slot)
            text += ' · ' + (name(direction) if name and direction not in DIRECTION_NAMES
                             else ui_text(*DIRECTION_NAMES.get(direction, (direction, direction))))
        model = MODEL_LABELS.get(hand.label)
        sub = (ui_text(f'模型判断：{model[0]} {hand.label_score * 100:.0f}%',
                       f'Model says: {model[1]} {hand.label_score * 100:.0f}%') if model else '')
        p.setFont(_make_font(fn, 11, bold=True))
        width = max(p.fontMetrics().horizontalAdvance(text), p.fontMetrics().horizontalAdvance(sub)) + 14
        height = 40 if sub else 22
        box = QRectF(palm.x() - width / 2, palm.y() + 16, width, height)
        box.moveLeft(max(rect.x(), min(box.left(), rect.right() - width)))
        box.moveTop(min(box.top(), rect.bottom() - height))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(0, 0, 0, 170))
        p.drawRoundedRect(box, 4, 4)
        p.setPen(color)
        p.drawText(QRectF(box.x(), box.y() + 1, box.width(), 20), Qt.AlignmentFlag.AlignCenter, text)
        if sub:
            p.setPen(QColor('#BBB'))
            p.setFont(_make_font(fn, 10))
            p.drawText(QRectF(box.x(), box.y() + 19, box.width(), 20), Qt.AlignmentFlag.AlignCenter, sub)

class _DirectionWheel(QWidget):
    """8 / 4 direction wheel: each sector shows its key and lights up with the hand;
    click a sector to change its key. Stick output: a plain circle with the stick dot."""

    sector_clicked = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(230)
        self.setMouseTracking(True)
        self.output = 'dir8'
        self.labels = {}
        self.deadzone = 0.35
        self.status = {}
        self._hover = None

    def set_config(self, output, labels, deadzone):
        self.output, self.labels, self.deadzone = output, labels, deadzone
        self.update()

    def set_status(self, status):
        self.status = status or {}
        self.update()

    def _names(self):
        if self.output == 'dir4':
            return ('right', 'up', 'left', 'down')
        return () if self.output == 'stick' else tuple(SECTOR_ANGLES)

    def _circle(self):
        r = min(self.width(), self.height()) / 2 - 4
        return QPointF(self.width() / 2, self.height() / 2), r

    def _inner(self, r):
        """Sectors start at the dead zone (where a direction begins), not at a fixed radius."""
        return max(6.0, min(r - 18.0, self.deadzone * r))

    @staticmethod
    def _sector(c, r_in, r_out, centre, span, gap=WHEEL_GAP_PX):
        """One sector with a gap of constant width (in pixels) to its neighbours at every radius, like
        the centre wheel (scene/wheel_sector_item.py): the gap angle is worked out per radius."""
        def half(radius):
            return math.degrees(math.atan2(gap / 2, radius)) if radius > 0 else 0.0
        ho, hi = half(r_out), half(r_in)
        outer = QRectF(c.x() - r_out, c.y() - r_out, r_out * 2, r_out * 2)
        inner = QRectF(c.x() - r_in, c.y() - r_in, r_in * 2, r_in * 2)
        start_o, span_o = centre - span / 2 + ho, span - 2 * ho
        start_i, span_i = centre - span / 2 + hi, span - 2 * hi
        path = QPainterPath()
        path.arcMoveTo(outer, start_o)
        path.arcTo(outer, start_o, span_o)
        if span_i > 0:
            path.arcTo(inner, start_i + span_i, -span_i)
        else:
            path.lineTo(c)
        path.closeSubpath()
        return path

    def sector_at(self, pos):
        names = self._names()
        if not names:
            return None
        c, r = self._circle()
        dx, dy = pos.x() - c.x(), pos.y() - c.y()
        dist = math.hypot(dx, dy)
        if dist > r or dist < self._inner(r):
            return None
        angle = math.degrees(math.atan2(-dy, dx)) % 360
        return min(names, key=lambda d: abs((angle - SECTOR_ANGLES[d] + 180) % 360 - 180))

    def mouseMoveEvent(self, event):
        target = self.sector_at(event.position())
        if target != self._hover:
            self._hover = target
            self.setCursor(Qt.CursorShape.PointingHandCursor if target else Qt.CursorShape.ArrowCursor)
            self.update()

    def leaveEvent(self, _event):
        self._hover = None
        self.update()

    def mousePressEvent(self, event):
        target = self.sector_at(event.position())
        if target and event.button() == Qt.MouseButton.LeftButton:
            self.sector_clicked.emit(target)
            return
        super().mousePressEvent(event)

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        fn = get_font()
        c, r = self._circle()
        names = self._names()
        lit = self.status.get('direction')
        if names:
            span = 360.0 / len(names)
            inner = self._inner(r)
            for direction in names:
                centre = SECTOR_ANGLES[direction]
                path = self._sector(c, inner, r, centre, span, gap=6)
                on = direction == lit
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor('#16A34A') if on else QColor('#4A4A4A' if direction == self._hover else '#383838'))
                p.drawPath(path)
                mid = (r + inner) / 2
                a = math.radians(centre)
                tx, ty = c.x() + math.cos(a) * mid, c.y() - math.sin(a) * mid
                label = self.labels.get(direction, '')
                p.setPen(QColor('#FFFFFF') if on else (QColor('#EEE') if label else QColor('#777')))
                p.setFont(_make_font(fn, (13 if len(names) == 8 else 15) - (2 if r - inner < 50 else 0), bold=bool(label)))
                p.drawText(QRectF(tx - 40, ty - 12, 80, 24), Qt.AlignmentFlag.AlignCenter,
                           target_label(label, 7) if label else '—')
            if inner >= 22:                                 # 死区太小时放不下「中心」两个字
                p.setPen(QColor('#777'))
                p.setFont(_make_font(fn, 11))
                p.drawText(QRectF(c.x() - inner, c.y() - 10, inner * 2, 20), Qt.AlignmentFlag.AlignCenter,
                           ui_text('中心', 'Centre'))
        else:
            p.setPen(QPen(QColor('#555'), 2))
            p.setBrush(QColor(RECESSED_BG))
            p.drawEllipse(c, r, r)
            p.setPen(QColor('#888'))
            p.setFont(_make_font(fn, 12))
            p.drawText(QRectF(c.x() - r, c.y() + r * 0.45, r * 2, 20), Qt.AlignmentFlag.AlignCenter,
                       ui_text('虚拟左摇杆', 'Virtual left stick'))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(255, 255, 255, 110), 1.2, Qt.PenStyle.DashLine))
        dz = (self.deadzone if names else 0.15) * r
        p.drawEllipse(c, dz, dz)
        vector = self.status.get('vector')
        if vector is not None:
            x, y = vector
            p.setPen(QPen(QColor('#FFFFFF'), 2))
            p.setBrush(QColor(AMBER_BG))
            p.drawEllipse(QPointF(c.x() + x * r, c.y() - y * r), 7, 7)


class _AirPreview(QWidget):
    """Small live window: how the pointer would move (a dot pushed by the hand)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(round(HAND_W * 9 / 16) + 26)      # 画面 16:9, 下面一行状态字
        self.state = 'no-hand'
        self._dot = [0.0, 0.0]
        self._trail = []

    def feed(self, delta, state):
        self.state = state
        dx, dy = delta
        if state == 'active' and (dx or dy):
            self._dot[0] = max(-1.0, min(1.0, self._dot[0] + dx / 260.0))
            self._dot[1] = max(-1.0, min(1.0, self._dot[1] + dy / 260.0))
        else:
            self._dot = [v * 0.94 for v in self._dot]          # 慢慢回到中间, 方便看下一次移动
        self._trail.append(tuple(self._dot))
        self._trail = self._trail[-24:]
        self.update()

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        fn = get_font()
        box = QRectF(self.rect())
        area = box.adjusted(0, 0, 0, -26)
        p.setPen(QPen(QColor('#444'), 1, Qt.PenStyle.DashLine))
        p.setBrush(QColor(RECESSED_BG))
        p.drawRoundedRect(area, 6, 6)
        c = area.center()
        rx, ry = area.width() / 2 - 14, area.height() / 2 - 14
        for i, (x, y) in enumerate(self._trail[:-1]):
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(245, 158, 11, 20 + i * 6))
            p.drawEllipse(QPointF(c.x() + x * rx, c.y() + y * ry), 4, 4)
        lifted = self.state in ('lifted', 'mouse', 'no-hand', 'need-pose')
        p.setBrush(QColor('#777') if lifted else QColor(AMBER_BG))
        p.drawEllipse(QPointF(c.x() + self._dot[0] * rx, c.y() + self._dot[1] * ry), 8, 8)
        text = {
            'need-pose': ui_text('先录你的握姿和张开手', 'Record your grip and open hand first'),
            'active': ui_text('握着手移动 → 指针跟着动', 'Gripping → pointer moves'),
            'lifted': ui_text('已拿起（张开手）：指针不动', 'Lifted (open hand): pointer stays'),
            'mouse': ui_text('真鼠标在动：暂停', 'Real mouse moving: paused'),
        }.get(self.state, ui_text('没看到这只手', 'This hand is not in view'))
        p.setPen(QColor('#AAA'))
        p.setFont(_make_font(fn, 12))
        p.drawText(QRectF(box.left(), box.bottom() - 22, box.width(), 22), Qt.AlignmentFlag.AlignCenter, text)


class _CoveredStack(QStackedWidget):
    """A hand column with a cover that greys it out when the hand is switched off."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.cover = QWidget(self)
        self.cover.setStyleSheet(f'background: rgba(40, 40, 40, 190); border-radius: 6px;')
        self.cover.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.cover.hide()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.cover.setGeometry(self.rect())


class _IconLabel(QLabel):
    def __init__(self, size=36, parent=None):
        super().__init__(parent)
        self.setFixedSize(size, size)
        self._size = size

    def set_pixmap(self, pix):
        self.setPixmap(pix)


class CameraAssistDialog(QDialog):
    saved = pyqtSignal(dict)
    manage_requested = pyqtSignal()      # 「管理」→ 设置 → 驱动和组件

    TITLE = ('摄像头设置', 'Camera Setup')
    GUIDANCE = ('① 摆好摄像头 → ② 选左右手的用途 → ③ 点按键修改 → ④ 保存',
                '1 Place the camera → 2 Choose each hand\'s role → 3 Click a key to change it → 4 Save')
    WIN_W, WIN_H = 1310, 900

    # Key picker (level 2) shared with 手柄设置 / 键盘映射.
    _scroll_area = KeyRemapDialog._scroll_area
    _build_key_palette = KeyRemapDialog._build_key_palette
    _build_gp_palette = KeyRemapDialog._build_gp_palette
    _on_gp_clicked = KeyRemapDialog._on_gp_clicked
    _build_mouse_palette = KeyRemapDialog._build_mouse_palette
    _on_mouse_clicked = KeyRemapDialog._on_mouse_clicked
    _build_right = GamepadMappingDialog._build_right
    _build_macro_palette = GamepadMappingDialog._build_macro_palette
    _switch_tab = GamepadMappingDialog._switch_tab
    _on_key_clicked = GamepadMappingDialog._on_key_clicked
    _clear_target = GamepadMappingDialog._clear_target
    keyPressEvent = GamepadMappingDialog.keyPressEvent

    def __init__(self, settings=None, parent=None, xmacros=None, live=True, calibration=None, library=None):
        super().__init__(parent)
        self._cfg = copy.deepcopy(normalize_config(settings))
        self._cal = copy.deepcopy(calibration) if calibration is not None else camera_profile.load_calibration()
        self._lib = copy.deepcopy(library) if library is not None else camera_profile.load_library()
        self._macros = list(xmacros or [])
        self._camera = None
        self._worker = None
        self._addon = None
        self._mapper = CameraMapper(self._cfg, finger_models=camera_profile.finger_models(self._cal),
                                    move_models=camera_profile.move_models(self._cal))
        self._hand_ui = {}
        self._source = None            # (slot, 'gesture' | 'move', key) on the key picker
        self._editing = None           # (slot, gesture id) on the custom gesture page
        self._evaluation = {}          # slot -> {gesture id: evaluation}
        self._eval_pending = {}
        self._drag_pos = None
        self.recorder = Recorder()
        self.wizard = FingerWizard()
        self._params_slot = None         # hand whose 空气鼠标参数 page is open
        self._training = None            # (slot, thread result holder, groups) while checking a recording
        self._move_training = None       # (slot, thread result holder, item) while checking a move recording
        self._move_icons = {}            # (slot, item, frames, first t) -> pixmap of the recorded pose
        self._rec_msgs = {s: {} for s in SLOTS}   # slot -> {motion row: (text, colour, tooltip)} of the last recording
        self._trigger_text, self._trigger_until = '', 0.0
        self.font_name = get_font()
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
                            | Qt.WindowType.Tool)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFixedSize(self.WIN_W, self.WIN_H)
        self._init_ui()
        from views.ui_components import finish_dialog
        finish_dialog(self, (self.WIN_W, self.WIN_H), actions=[self._save_btn],
                      columns=True, guidance=self.GUIDANCE)
        footer = getattr(self, '_ui_footer', None)
        if footer is not None and footer.layout() is not None:
            index = footer.layout().indexOf(self._save_btn)
            footer.layout().insertWidget(index, self._enable_box)
            footer.layout().insertSpacing(index + 1, 12)
        for slot in SLOTS:
            self._rebuild_gestures(slot)
        self._refresh()
        self._timer = QTimer(self)
        self._timer.setInterval(33)
        self._timer.timeout.connect(self._poll)
        if live:
            QTimer.singleShot(0, self._start_preview)
        # 3D 手的图标在后台画: 先显示平面图, 画好一批就换上
        from views import hand3d as _hand3d
        _hand3d.notifier().updated.connect(self._on_icons_ready)
        self._icons_pending = False

    @property
    def camera(self):
        return self._camera

    # ── building blocks ──
    def _label(self, text, fn, size=13, bold=True, color='#CCC'):
        label = QLabel(text)
        label.setFont(_make_font(fn, size, bold=bold))
        label.setStyleSheet(f'color: {color}; background: transparent;')
        return label

    def _seg(self, options, on_pick, height=32):
        row = QHBoxLayout()
        buttons = {}
        for key, (zh, en) in options:
            button = QPushButton(ui_text(zh, en))
            button.setFixedHeight(height)
            button.clicked.connect(lambda _, k=key: on_pick(k))
            row.addWidget(button)
            buttons[key] = button
        return row, segmented_row(row, buttons)

    def _slider(self, low, high, on_change):
        slider = QSlider(Qt.Orientation.Horizontal)
        slider.setRange(low, high)
        slider.setPageStep(5)
        slider.setStyleSheet(SLIDER_STYLE)
        slider.valueChanged.connect(on_change)
        return slider

    def _button(self, text, slot, primary=False, height=36):
        button = QPushButton(text)
        button.setFixedHeight(height)
        button.setStyleSheet(PRIMARY_BTN if primary else SECONDARY_BTN)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.clicked.connect(slot)
        return button

    @staticmethod
    def _divider(vertical=True):
        return GamepadMappingDialog._divider(vertical)

    # ── layout ──
    def _init_ui(self):
        fn = self.font_name
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        container = QFrame()
        container.setObjectName('camset_container')
        container.setStyleSheet(f"QFrame#camset_container {{ background: {C_PM_BG}; border-radius: 6px; border: 1px solid #444; }}")
        outer.addWidget(container)
        root = QVBoxLayout(container)
        root.setContentsMargins(20, 20, 20, 20)
        root.setSpacing(12)
        title_row = QHBoxLayout()
        title = QLabel(ui_text(*self.TITLE))
        title.setFont(_make_font(fn, 18, bold=True))
        title.setStyleSheet('color: white; background: transparent;')
        title_row.addWidget(title)
        title_row.addStretch()
        close = QPushButton('✕')
        close.setFixedSize(40, 40)
        close.clicked.connect(self.reject)
        title_row.addWidget(close)
        root.addLayout(title_row)

        self._enable_box = QWidget()
        enable_col = QVBoxLayout(self._enable_box)
        enable_col.setContentsMargins(0, 0, 0, 0)
        enable_col.setSpacing(0)
        self._enable = _CheckToggle(ui_text('本方案启用摄像头辅助', 'Use Camera Assist in this profile'),
                                    fn, self._cfg['enabled'])
        self._enable.toggled = self._on_enable_toggled
        self._enable._box.setFixedSize(18, 18)
        self._enable._lbl.setFont(_make_font(fn, 14, bold=True))
        self._enable._update_style()
        enable_col.addWidget(self._enable)
        note = QLabel(ui_text('运行时摄像头一直开着；识别全部在本机完成，画面不上传。',
                              'The camera stays on while running; recognition stays on this computer.'))
        note.setFont(_make_font(fn, 11))
        note.setStyleSheet('color: #999; background: transparent;')
        note.setContentsMargins(26, 0, 0, 0)
        enable_col.addWidget(note)

        # one key picker and one custom-gesture page, moved into whichever hand column needs them
        self._picker = None                       # key picker: built the first time it is needed (~0.3 s)
        self._editor = self._build_editor(fn)
        self._params_page = self._build_params(fn)

        columns = QHBoxLayout()
        columns.setSpacing(0)
        columns.addWidget(self._build_hand('left', fn))
        columns.addSpacing(16)
        columns.addWidget(self._divider())
        columns.addSpacing(16)
        center = self._build_center(fn)
        center.setFixedWidth(CENTER_W)
        columns.addWidget(center)
        columns.addSpacing(16)
        columns.addWidget(self._divider())
        columns.addSpacing(16)
        columns.addWidget(self._build_hand('right', fn))
        root.addLayout(columns, 1)
        self._hand_ui['left']['sub_body'].addWidget(self._editor)
        self._hand_ui['left']['sub_body'].addWidget(self._params_page)
        self._editor.hide()           # 隐藏的页面不参与最小高度, 否则窗口会被撑高
        self._params_page.hide()

        self._save_btn = QPushButton(ui_text('保存', 'Save'))
        self._save_btn.clicked.connect(self._on_save)
        self._save_btn.setStyleSheet(PRIMARY_BTN)
        self._save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        root.addWidget(self._save_btn)

    def _build_center(self, fn):
        panel = QWidget()
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)
        self._preview = _CameraPreview()
        self._preview.setFixedHeight(CENTER_W * 3 // 4)      # 4:3，其他比例的画面留边
        lay.addWidget(self._preview)
        self._trigger_live = self._label(ui_text('现在触发：—', 'Triggering: —'), fn, 13, color='#777')   # 预览, 不真的按
        lay.addWidget(self._trigger_live)
        info_row = QHBoxLayout()
        info_row.setSpacing(8)
        self._info = self._label('', fn, 12, bold=False, color='#AAA')
        info_row.addWidget(self._info, 1)
        self._addon_btn = QPushButton(ui_text('管理', 'Manage'))
        self._addon_btn.setFixedHeight(26)
        self._addon_btn.setStyleSheet(SECONDARY_BTN)
        self._addon_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._addon_btn.clicked.connect(self._on_manage)
        info_row.addWidget(self._addon_btn)
        lay.addLayout(info_row)
        col = lay

        form = QGridLayout()
        form.setHorizontalSpacing(10)
        form.setVerticalSpacing(8)
        form.addWidget(self._label(ui_text('摄像头', 'Camera'), fn), 0, 0)
        self._camera_combo = QComboBox()
        self._camera_combo.setFixedHeight(32)
        self._camera_combo.setStyleSheet(COMBO_STYLE)
        self._camera_combo.currentIndexChanged.connect(self._on_camera_picked)
        form.addWidget(self._camera_combo, 0, 1)
        form.addWidget(self._label(ui_text('旋转', 'Rotate'), fn), 1, 0)
        rot_row, self._rotate_seg = self._seg([(r, (f'{r}°', f'{r}°')) for r in (0, 90, 180, 270)],
                                              lambda r: self._set_camera('rotate', r))
        form.addLayout(rot_row, 1, 1)
        form.addWidget(self._label(ui_text('用手', 'Hands'), fn), 2, 0)
        hands_line = QHBoxLayout()
        hands_line.setSpacing(10)
        self._hand_switch = {}
        for i, slot in enumerate(SLOTS):
            if i:
                hands_line.addSpacing(12)
            hands_line.addWidget(self._label(ui_text(*SLOT_NAMES[slot]), fn, 13, color=SLOT_COLORS[slot]))
            row, seg = self._seg(ON_OFF, lambda on, s=slot: self._set_hand_enabled(s, on))
            seg.setFixedWidth(150)
            hands_line.addLayout(row)
            self._hand_switch[slot] = seg
        hands_line.addStretch()
        form.addLayout(hands_line, 2, 1)
        form.addWidget(self._label(ui_text('左右手', 'Hands by'), fn), 3, 0)
        split_line = QHBoxLayout()
        split_line.setSpacing(12)
        split_row, self._split_seg = self._seg((('position', ('按位置', 'Position')), ('label', ('按模型', 'Model'))),
                                               self._set_split)
        self._split_seg.setToolTip(ui_text('按位置：画面左边的是左手（默认，俯拍更稳）；按模型：用识别模型自己判断的左右手（画面里每只手下面的小字）',
                                           'Position: the hand on the left of the picture is the left hand (default). '
                                           'Model: trust the model (its guess is shown under each hand)'))
        split_line.addLayout(split_row, 1)
        self._mirror = _CheckToggle(ui_text('镜像', 'Mirror'), fn, self._cal['camera']['mirror'])
        self._mirror._lbl.setFont(_make_font(fn, 13, bold=True))
        self._mirror.toggled = lambda: self._set_camera('mirror', self._mirror.isChecked())
        split_line.addWidget(self._mirror)
        form.addLayout(split_line, 3, 1)
        form.setColumnStretch(1, 1)
        col.addLayout(form)
        self._open_live = self._label('', fn, 12, bold=False, color='#AAA')
        col.addWidget(self._open_live)
        hint = self._label(ui_text('俯拍桌面，调「旋转 / 镜像」让画面像从上往下看自己的手。手下面的小字是模型自己判断的左右手。',
                                   'Place the camera above the desk; use Rotate / Mirror until the picture looks like '
                                   'looking down at your own hands. The small text under each hand is the model\'s own '
                                   'left / right guess, to check how reliable it is with your camera.'),
                           fn, 12, bold=False, color='#888')
        hint.setWordWrap(True)
        col.addWidget(hint)
        col.addStretch()
        return panel

    def _build_hand(self, slot, fn):
        levels = _CoveredStack()
        levels.setFixedWidth(HAND_W)
        ui = {'levels': levels, 'cover': levels.cover}

        main = QWidget()
        col = QVBoxLayout(main)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(14)
        head = QHBoxLayout()
        head.addWidget(self._label(ui_text(*SLOT_NAMES[slot]), fn, 16, color=SLOT_COLORS[slot]))
        head.addStretch()
        ui['live'] = self._label('', fn, 12, bold=False, color='#AAA')
        head.addWidget(ui['live'])
        col.addLayout(head)
        role_row, ui['role_seg'] = self._seg(ROLES, lambda r, s=slot: self._set_hand(s, 'role', r), height=34)
        col.addLayout(role_row)
        ui['hint'] = self._label('', fn, 12, bold=False, color='#999')
        ui['hint'].setFixedHeight(20)                      # 一行说明
        col.addWidget(ui['hint'])
        stack = QStackedWidget()
        ui['stack'] = stack
        col.addWidget(stack, 1)

        scroll = self._scroll_area()                       # gestures: icon, name, on/off, key
        holder = QWidget()
        holder.setStyleSheet('background: transparent;')
        ui['gesture_lay'] = QVBoxLayout(holder)
        ui['gesture_lay'].setContentsMargins(0, 0, 6, 0)
        ui['gesture_lay'].setSpacing(10)
        scroll.setWidget(holder)
        ui['gesture_rows'] = {}
        stack.addWidget(scroll)

        page = QWidget()                                   # air mouse
        a = QVBoxLayout(page)
        a.setContentsMargins(0, 0, PAGE_RIGHT, 0)
        a.setSpacing(12)
        use_line = QHBoxLayout()
        use_line.setSpacing(10)
        use_lbl = self._label(ui_text('使用', 'Use'), fn, 13)
        use_lbl.setFixedWidth(LABEL_W)
        use_line.addWidget(use_lbl)
        use_row, ui['use_seg'] = self._seg((('default', ('预设', 'Preset')), ('own', ('自己录制', 'My own'))),
                                           lambda v, s=slot: self._set_pose_use(s, v))
        use_line.addLayout(use_row, 1)
        a.addLayout(use_line)

        def make_row(lay, icon, title, button=None):
            """One row like 移动 / 停止: icon, title, a one-line status, optional button (no wrapped text:
            word-wrapped labels in this scroll page made Qt's layout recurse)."""
            line = QHBoxLayout()
            line.setSpacing(10)
            line.addWidget(icon)
            col = QVBoxLayout()
            col.setSpacing(2)
            col.addWidget(self._label(title, fn, 13))
            status = self._label('', fn, 12, bold=False, color='#999')
            col.addWidget(status)
            line.addLayout(col, 1)
            if button is not None:
                line.addWidget(button)
            lay.addLayout(line)
            return status

        def still(kind):
            icon = _IconLabel(44)
            icon.set_pixmap(preset_pixmap(kind, 44, slot))
            return icon

        poses = QStackedWidget()
        ui['pose_stack'] = poses
        preset = QWidget()                                 # 预设
        pv = QVBoxLayout(preset)
        pv.setContentsMargins(0, 0, 0, 0)
        pv.setSpacing(10)
        make_row(pv, still('grip'), ui_text('移动 = 握姿', 'Move = grip')).setText(
            ui_text('像握着鼠标一样移动手', 'Move the hand as if holding a mouse'))
        make_row(pv, still('open'), ui_text('停止 = 张开手', 'Stop = open hand')).setText(
            ui_text('五指和拇指张开，指针停止', 'Fingers and thumb spread: the pointer stops'))
        pv.addWidget(self._divider_h())
        ui['preset_check'] = _CheckToggle(ui_text('启用点击和滚动', 'Click and scroll'), fn, True)
        ui['preset_check'].toggled = lambda s=slot: self._set_fingers_enabled(s, self._hand_ui[s]['preset_check'].isChecked())
        pv.addWidget(ui['preset_check'])
        ui['preset_anim'] = {}
        for key, title, sub in (('left', ('左键 = 食指点击', 'Left = index tap'), ('食指抬起，再快速落下', 'Lift the index finger, drop it quickly')),
                                ('right', ('右键 = 中指点击', 'Right = middle tap'), ('中指抬起，再快速落下', 'Lift the middle finger, drop it quickly')),
                                ('scroll', ('滚轮 = 双指前后移动', 'Wheel = two fingers'), ('食指中指伸直，前后移动手', 'Index and middle straight, move forward / back'))):
            icon = AnimatedHand(44)
            make_row(pv, icon, ui_text(*title)).setText(ui_text(*sub))
            ui['preset_anim'][key] = icon
        pv.addStretch()
        poses.addWidget(preset)

        own = QWidget()                                    # 自己录制
        ov = QVBoxLayout(own)
        ov.setContentsMargins(0, 0, 0, 0)
        ov.setSpacing(10)
        ui['pose_rows'] = {}
        for kind, title in (('grip', ('移动 · 自录姿势', 'Move · my pose')), ('open', ('停止 · 自录姿势', 'Stop · my pose'))):
            icon = _IconLabel(44)
            button = self._button('', lambda _=False, s=slot, k=kind: self._record_pose(s, k), height=38)
            button.setFixedWidth(ROW_BTN_W)
            status = make_row(ov, icon, ui_text(*title), button)
            ui['pose_rows'][kind] = (status, button, icon)
        ov.addWidget(self._divider_h())
        ui['own_check'] = _CheckToggle(ui_text('启用点击和滚动', 'Click and scroll'), fn, False)
        ui['own_check'].toggled = lambda s=slot: self._set_fingers_enabled(s, self._hand_ui[s]['own_check'].isChecked())
        ov.addWidget(ui['own_check'])
        ui['dyn_rows'] = {}
        for key, title in (('base', ('常规姿态（防误触）', 'Normal hand (no false clicks)')),
                           ('left', ('左键 · 自录动态', 'Left · my motion')), ('right', ('右键 · 自录动态', 'Right · my motion')),
                           ('scroll', ('滚轮 · 自录动态', 'Wheel · my motion'))):
            icon = still('grip') if key == 'base' else AnimatedHand(44)
            button = self._button('', lambda _=False, s=slot, k=key: self._record_motion(s, k), height=38)
            button.setFixedWidth(ROW_BTN_W)
            status = make_row(ov, icon, ui_text(*title), button)
            ui['dyn_rows'][key] = (status, button, icon)
        ov.addStretch()
        poses.addWidget(own)
        a.addWidget(poses)
        a.addWidget(self._divider_h())
        ui['air_preview'] = _AirPreview()
        a.addWidget(ui['air_preview'])
        a.addWidget(self._button(ui_text('参数设置 ›', 'Settings ›'), lambda _=False, s=slot: self._open_params(s), height=38))
        a.addStretch()
        page.setStyleSheet('background: transparent;')
        air_scroll = self._scroll_area()
        air_scroll.setWidget(page)
        stack.addWidget(air_scroll)

        page = QWidget()                                   # move: 8 directions + options
        m = QVBoxLayout(page)
        m.setContentsMargins(0, 0, PAGE_RIGHT, 0)
        m.setSpacing(14)
        ui['wheel'] = _DirectionWheel()
        ui['wheel'].sector_clicked.connect(lambda d, s=slot: self._open_picker((s, 'move', d)))
        m.addWidget(ui['wheel'])
        line = QHBoxLayout()
        line.setSpacing(10)
        lbl = self._label(ui_text('输出', 'Output'), fn, 13)
        lbl.setFixedWidth(LABEL_W)
        line.addWidget(lbl)
        seg_row, ui['output_seg'] = self._seg(OUTPUTS, lambda v, s=slot: self._set_hand(s, 'output', v))
        line.addLayout(seg_row, 1)
        m.addLayout(line)
        # 重置手势: like the air mouse's 停止 — preset open hand, or the user's own (same recordings and switch)
        m.addWidget(self._divider_h())
        use_line = QHBoxLayout()
        use_line.setSpacing(10)
        use_lbl = self._label(ui_text('使用', 'Use'), fn, 13)
        use_lbl.setFixedWidth(LABEL_W)
        use_line.addWidget(use_lbl)
        use_row, ui['move_use_seg'] = self._seg((('default', ('预设', 'Preset')), ('own', ('自己录制', 'My own'))),
                                                lambda v, s=slot: self._set_move_use(s, v))
        ui['move_use_seg'].setToolTip(ui_text('自己录制：录下你的握鼠标、移动姿态和重置手势，按你的手来认。和空气鼠标的录制分开。',
                                              'My own: record your hand on the mouse, your moving hand and your reset gesture. '
                                              'Separate from the air mouse.'))
        use_line.addLayout(use_row, 1)
        m.addLayout(use_line)

        def pose_row(lay, icon, title, button=None):
            row = QHBoxLayout()
            row.setSpacing(10)
            row.addWidget(icon)
            col = QVBoxLayout()
            col.setSpacing(2)
            col.addWidget(self._label(title, fn, 13))
            status = self._label('', fn, 12, bold=False, color='#999')
            col.addWidget(status)
            row.addLayout(col, 1)
            if button is not None:
                row.addWidget(button)
            lay.addLayout(row)
            return status
        reset_stack = QStackedWidget()
        ui['move_pose_stack'] = reset_stack
        preset_box = QWidget()
        pb = QVBoxLayout(preset_box)
        pb.setContentsMargins(0, 0, 0, 0)
        icon = _IconLabel(44)
        icon.set_pixmap(preset_pixmap('open', 44, slot))
        preset_status = pose_row(pb, icon, ui_text('重置中心 = 张开手', 'Recenter = open hand'))
        preset_status.setText(ui_text('五指张开分开，保持一下', 'Fingers spread apart, a moment'))
        preset_status.setToolTip(ui_text('其余姿势、倾斜都算移动。', 'Any other hand pose or tilt moves.'))
        pb.addStretch()
        reset_stack.addWidget(preset_box)
        own_box = QWidget()
        ob = QVBoxLayout(own_box)
        ob.setContentsMargins(0, 0, 0, 0)
        ob.setSpacing(10)
        ui['move_rows'] = {}
        for item, title in (('grip', ('握鼠标 · 自录姿势', 'On the mouse · my pose')),
                            ('ready', ('移动姿态 · 自录', 'Moving hand · my pose')),
                            ('reset', ('重置中心 · 自录手势', 'Recenter · my gesture'))):
            icon = _IconLabel(44)
            button = self._button('', lambda _=False, s=slot, k=item: self._record_move(s, k), height=38)
            button.setFixedWidth(ROW_BTN_W)
            status = pose_row(ob, icon, ui_text(*title), button)
            ui['move_rows'][item] = (status, button, icon)
        ui['move_note'] = self._label('', fn, 12, bold=False, color='#999')
        ui['move_note'].setFixedHeight(20)                 # one line (no wrapped text in this scroll page)
        ob.addWidget(ui['move_note'])
        ob.addStretch()
        reset_stack.addWidget(own_box)
        m.addWidget(reset_stack)
        m.addWidget(self._divider_h())
        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(16)
        ui['move_sliders'] = {}
        for i, (key, low, high) in enumerate((('deadzone', 10, 90), ('range', 5, 40), ('mouse_idle_ms', 1, 20))):
            lbl = self._label('', fn, 12, bold=False, color='#BBB')
            lbl.setFixedWidth(118)
            slider = self._slider(low, high, lambda v, s=slot, k=key: self._set_hand(
                s, k, v * 100 if k == 'mouse_idle_ms' else v))
            grid.addWidget(lbl, i, 0)
            grid.addWidget(slider, i, 1)
            ui['move_sliders'][key] = (lbl, slider)
        m.addLayout(grid)
        m.addWidget(self._button(ui_text('重置为默认值', 'Reset to defaults'),
                                 lambda _=False, s=slot: self._reset_params(s, ('deadzone', 'range', 'mouse_idle_ms')), height=34))
        m.addStretch()
        page.setStyleSheet('background: transparent;')
        move_scroll = self._scroll_area()
        move_scroll.setWidget(page)
        stack.addWidget(move_scroll)
        levels.addWidget(main)

        sub = QWidget()                                    # level 2: key picker or custom gesture page
        sub_lay = QVBoxLayout(sub)
        sub_lay.setContentsMargins(0, 0, 0, 0)
        sub_lay.setSpacing(10)
        head = QHBoxLayout()
        back = QPushButton(ui_text('‹ 返回', '‹ Back'))
        back.setFixedHeight(36)
        back.setStyleSheet(SECONDARY_BTN)
        back.setCursor(Qt.CursorShape.PointingHandCursor)
        back.clicked.connect(self._close_level2)
        ui['back'] = back
        head.addWidget(back)
        head.addSpacing(8)
        ui['sub_title'] = self._label('', fn, 15, color=SLOT_COLORS[slot])
        head.addWidget(ui['sub_title'])
        head.addStretch()
        sub_lay.addLayout(head)
        ui['sub_body'] = QVBoxLayout()
        sub_lay.addLayout(ui['sub_body'], 1)
        levels.addWidget(sub)
        self._hand_ui[slot] = ui
        return levels

    def _build_editor(self, fn):
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)
        lay.addWidget(self._label(ui_text('名字', 'Name'), fn, 12, bold=False, color='#AAA'))
        self._ed_name = QLineEdit()
        self._ed_name.setFixedHeight(36)
        self._ed_name.setMaxLength(40)
        self._ed_name.setStyleSheet(f'QLineEdit {{ background: {RECESSED_BG}; color: #EEE; border: 1px solid #555; '
                                    f'border-radius: 6px; padding: 0 10px; font-size: 14px; }}')
        self._ed_name.editingFinished.connect(self._on_editor_name)
        lay.addWidget(self._ed_name)
        top = QHBoxLayout()
        self._ed_icon = _IconLabel(96)
        top.addWidget(self._ed_icon)
        self._ed_stats = self._label('', fn, 12, bold=False, color='#CCC')
        self._ed_stats.setWordWrap(True)
        top.addWidget(self._ed_stats, 1)
        lay.addLayout(top)
        self._ed_hint = self._label(ui_text('点「录制」后倒数 1.5 秒，然后摆着手型保持 2 秒（可以稍微转一转、前后挪一挪）。'
                                            '再补录 1~2 次，换个角度、远一点近一点，认得更稳。',
                                            'Click Record: 1.5 s countdown, then hold the pose for 2 s (turn it a little). '
                                            'Record 1–2 more takes from other angles for a steadier result.'),
                                    fn, 12, bold=False, color='#999')
        self._ed_hint.setWordWrap(True)
        lay.addWidget(self._ed_hint)
        self._ed_record = self._button(ui_text('录制 2 秒', 'Record 2 s'), self._record_gesture, primary=True, height=40)
        lay.addWidget(self._ed_record)
        lay.addWidget(self._divider(vertical=False))
        lay.addWidget(self._label(ui_text('乱动样本（这只手）', 'Random movement (this hand)'), fn, 13))
        self._ed_neg = self._label('', fn, 12, bold=False, color='#999')
        self._ed_neg.setWordWrap(True)
        lay.addWidget(self._ed_neg)
        neg_row = QHBoxLayout()
        neg_row.addWidget(self._button(ui_text('录 8 秒乱动', 'Record 8 s'), self._record_negatives))
        neg_row.addWidget(self._button(ui_text('清空', 'Clear'), self._clear_negatives))
        lay.addLayout(neg_row)
        lay.addStretch()
        lay.addWidget(self._button(ui_text('删除这个手势', 'Delete this gesture'), self._delete_gesture))
        return page

    # ── gesture list ──
    def _rebuild_gestures(self, slot):
        ui = self._hand_ui[slot]
        lay = ui['gesture_lay']
        while lay.count():
            item = lay.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        ui['gesture_rows'] = {}
        fn = self.font_name
        entries = [(shape, shape_pixmap(shape, 36, slot), False) for shape in SHAPES]
        for g in self._lib['hands'][slot]['gestures']:
            entries.append((CUSTOM + g['id'], samples_pixmap(g['samples'], 36, slot), True))
        for key, pix, custom in entries:
            row = QWidget()
            row.setFixedHeight(50)
            line = QHBoxLayout(row)
            line.setContentsMargins(0, 0, 0, 0)
            line.setSpacing(8)
            icon = _IconLabel(36)
            icon.set_pixmap(pix)
            line.addWidget(icon)
            toggle = _CheckToggle('', fn, True)
            toggle.toggled = lambda s=slot, k=key, t=toggle: self._set_enabled(s, k, t.isChecked())
            toggle.setFixedWidth(22)
            line.addWidget(toggle)
            if custom:
                name = QPushButton(shape_name(key, self._lib, slot))
                name.setStyleSheet(LINK_BTN)
                name.setCursor(Qt.CursorShape.PointingHandCursor)
                name.setToolTip(ui_text('点这里重录、改名或删除', 'Click to record again, rename or delete'))
                name.clicked.connect(lambda _, s=slot, k=key: self._open_editor(s, k[len(CUSTOM):]))
            else:
                name = QLabel(shape_name(key))
                name.setStyleSheet('color: #DDD; background: transparent;')
            name.setFont(_make_font(fn, 13))
            name.setFixedWidth(92)
            line.addWidget(name)
            button = QPushButton('')
            button.setFixedHeight(36)
            button.setFont(_make_font(fn, 12, bold=True))
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.clicked.connect(lambda _, s=slot, k=key: self._open_picker((s, 'gesture', k)))
            line.addWidget(button, 1)
            lay.addWidget(row)
            ui['gesture_rows'][key] = (toggle, button, row)
        add = self._button(ui_text('＋ 自定义手势', '＋ Custom gesture'), lambda _=False, s=slot: self._new_gesture(s))
        lay.addWidget(add)
        lay.addStretch()

    # ── model ──
    def _hand(self, slot) -> dict:
        return self._cfg['hands'][slot]

    def _get_action(self, source) -> str:
        slot, kind, key = source
        hand = self._hand(slot)
        if kind == 'finger':
            return hand.get(key, '')
        return (hand['gestures'] if kind == 'gesture' else hand['actions']).get(key, '')

    def _set_action(self, source, action):
        if source is None:
            return
        slot, kind, key = source
        if kind == 'finger':
            self._hand(slot)[key] = action or ''
            self._config_changed()
            return
        table = self._hand(slot)['gestures' if kind == 'gesture' else 'actions']
        if action:
            table[key] = action
        else:
            table.pop(key, None)
        self._config_changed()

    def _config_changed(self):
        self._mapper = CameraMapper(self._cfg, finger_models=camera_profile.finger_models(self._cal),
                                    move_models=camera_profile.move_models(self._cal))
        self._refresh()

    def _on_enable_toggled(self):
        self._cfg['enabled'] = self._enable.isChecked()

    def _set_enabled(self, slot, key, enabled):
        disabled = set(self._hand(slot)['disabled'])
        (disabled.discard if enabled else disabled.add)(key)
        self._hand(slot)['disabled'] = sorted(disabled)
        self.configure_worker()
        self._config_changed()

    def _set_camera(self, key, value):
        self._cal['camera'][key] = value
        if self._camera is not None:
            if key == 'device':
                cam = self._cal['camera']
                self._camera.start(cam['device'], cam['rotate'], cam['mirror'])
            else:
                self._camera.set_transform(self._cal['camera']['rotate'], self._cal['camera']['mirror'])
        self._refresh()

    def _on_camera_picked(self, index):
        if index < 0 or getattr(self, '_filling_cameras', False):
            return
        self._set_camera('device', self._camera_combo.itemData(index) or '')

    def _set_split(self, split):
        self._cal['split'] = split
        self.configure_worker()
        self._refresh()

    def _set_hand(self, slot, key, value):
        hand = self._hand(slot)
        if hand.get(key) == value:
            return
        hand[key] = value
        if key == 'role' and value == 'move' and not hand['actions']:
            hand['actions'] = dict(DEFAULT_MOVE_ACTIONS)
        self._config_changed()

    def configure_worker(self, cal=None):
        """Push calibration (hands, label map, own poses), custom gestures and this
        profile's disabled gestures to the add-on worker."""
        if self._worker is None:
            return
        cal = cal or self._cal
        threshold = cal['open_threshold'] / 100.0
        self._worker.configure(split=camera_profile.worker_split(cal, self._cfg), label_map=cal['label_map'] or None,
                               open_on=threshold, open_off=max(0.2, threshold - 0.15))
        for slot in SLOTS:
            self._worker.set_hand_options(slot, **camera_profile.worker_options(
                self._lib, cal, slot, self._hand(slot)['disabled']))

    # ── which hands / own poses ──
    def _set_hand_enabled(self, slot, on):
        self._hand(slot)['enabled'] = bool(on)
        if not on and self._hand_ui[slot]['levels'].currentIndex() == 1:
            self._close_level2()
        self.configure_worker()
        self._config_changed()

    def _set_pose_use(self, slot, use):
        self._cal['poses'][slot]['use'] = use
        camera_profile.save_calibration(self._cal)
        self.configure_worker()
        self._config_changed()                            # 手指动作也跟着切换
        self._refresh()

    def _record_pose(self, slot, kind):
        """Record this hand's own grip / open hand (2 s); saved at once (global)."""
        if self.recorder.busy or self._worker is None:
            return

        def done(samples):
            status, _button, _icon = self._hand_ui[slot]['pose_rows'][kind]
            if len(samples) < 10:
                status.setText(ui_text(f'没怎么看到这只手（{len(samples)} 帧），再录一次', 'Hand hardly seen; try again'))
                status.setStyleSheet('color: #F87171; background: transparent;')
                return
            self._cal['poses'][slot][kind] = samples
            camera_profile.save_calibration(self._cal)
            self.configure_worker()
            self._refresh()
        self.recorder.start(slot, 2000, done)

    # ── level 2 ──
    def _show_level2(self, slot, widget, title, back=None):
        for s, ui in self._hand_ui.items():
            if s != slot and ui['levels'].currentIndex() == 1:
                ui['levels'].setCurrentIndex(0)
        ui = self._hand_ui[slot]
        if widget is not self._params_page:
            self._params_slot = None
        for w in (self._picker, self._editor, self._params_page):
            if w is None:
                continue
            ui['sub_body'].addWidget(w)
            w.setVisible(w is widget)
        ui['sub_title'].setText(title)
        ui['back'].setText(back or ui_text('‹ 返回', '‹ Back'))
        ui['levels'].setCurrentIndex(1)

    def _close_level2(self):
        if self.recorder.busy and self._editing is not None:
            self.recorder.cancel()
        self._params_slot = None
        editing, self._editing = self._editing, None
        if editing is not None:                          # 没录过样本的新手势不保留
            slot, gid = editing
            g = camera_profile.find_gesture(self._lib, slot, gid)
            if g is not None and not g['samples']:
                self._lib['hands'][slot]['gestures'].remove(g)
                camera_profile.save_library(self._lib)
                self._rebuild_gestures(slot)
        self._source = None
        for ui in self._hand_ui.values():
            ui['levels'].setCurrentIndex(0)
        self._refresh()

    # ── 空气鼠标: 参数 (二级页面) 和原地录制 ──
    def _build_params(self, fn):
        page = QWidget()
        page.setStyleSheet('background: transparent;')
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(14)
        p = self._pui = {}

        def line(title_widget, control):
            row = QHBoxLayout()
            row.setSpacing(10)
            title_widget.setFixedWidth(118)
            row.addWidget(title_widget)
            row.addLayout(control, 1) if isinstance(control, QHBoxLayout) else row.addWidget(control, 1)
            lay.addLayout(row)

        def plain(text):
            return self._label(text, fn, 12, bold=False, color='#BBB')

        seg_row, p['lift'] = self._seg((('stay', ('停止', 'Stop')), ('center', ('回中', 'Recenter'))),
                                       lambda v: self._set_param('lift_center', v == 'center'))
        p['lift'].setToolTip(ui_text('停止 = 张开手（把鼠标拿起来）。选「回中」：停止 0.3 秒后指针回到屏幕中心，每次停止只回一次。'
                                     '第一人称游戏锁住鼠标时，指针位置由游戏决定。',
                                     'Stop = open hand. "Recenter": after 0.3 s the pointer jumps to the screen centre, once per stop.'))
        line(plain(ui_text('指针停止时', 'When stopped')), seg_row)
        p['sliders'] = {}
        for key, low, high in (('sensitivity', 1, 100), ('accel', 0, 100), ('mouse_idle_ms', 1, 20), ('scroll_speed', 1, 100)):
            lbl = plain('')
            slider = self._slider(low, high, lambda v, k=key: self._set_param(k, v * 100 if k == 'mouse_idle_ms' else v))
            line(lbl, slider)
            p['sliders'][key] = (lbl, slider)
        seg_row, p['reverse'] = self._seg(((False, ('正向', 'Normal')), (True, ('反向', 'Reversed'))),
                                          lambda v: self._set_param('scroll_reverse', v))
        line(plain(ui_text('滚轮方向', 'Wheel direction')), seg_row)
        lay.addWidget(self._button(ui_text('重置为默认值', 'Reset to defaults'), lambda _=False: self._reset_params(
            self._params_slot, ('lift_center', 'sensitivity', 'accel', 'mouse_idle_ms', 'scroll_speed', 'scroll_reverse')), height=34))
        lay.addStretch()
        return page

    def _reset_params(self, slot, keys):
        """重置为默认值: only these parameters (key bindings and recordings stay)."""
        if slot is None:
            return
        defaults = default_hand(slot)
        hand = self._hand(slot)
        for key in keys:
            hand[key] = defaults[key]
        self._config_changed()
        self._refresh()
        self._refresh_params()

    def _divider_h(self):
        line = QFrame()
        line.setFixedHeight(1)
        line.setStyleSheet('background: #3A3A3A; border: none;')
        return line

    def _open_params(self, slot):
        self._source = None
        self._editing = None
        self._show_level2(slot, self._params_page, ui_text(*SLOT_NAMES[slot]) + ' · ' + ui_text('空气鼠标参数', 'Air mouse settings'),
                          back=ui_text('‹ 返回设置', '‹ Back to settings'))
        self._params_slot = slot
        self._refresh_params()

    def _set_param(self, key, value):
        if self._params_slot is None:
            return
        self._set_hand(self._params_slot, key, value)
        self._refresh_params()

    def _refresh_params(self):
        slot = self._params_slot
        if slot is None:
            return
        p, hand = self._pui, self._hand(slot)
        p['lift'].set_selected('center' if hand.get('lift_center') else 'stay')
        p['reverse'].set_selected(bool(hand.get('scroll_reverse')))
        for key, (lbl, slider) in p['sliders'].items():
            value = hand.get(key, 50)
            slider.blockSignals(True)
            slider.setValue(value // 100 if key == 'mouse_idle_ms' else value)
            slider.blockSignals(False)
            lbl.setText({'sensitivity': ui_text(f'灵敏度 {value}', f'Speed {value}'),
                         'accel': ui_text(f'加速 {value}', f'Acceleration {value}'),
                         'mouse_idle_ms': ui_text(f'真鼠标停 {value / 1000:.1f} 秒', f'Mouse rests {value / 1000:.1f} s'),
                         'scroll_speed': ui_text(f'滚轮幅度 {value}', f'Wheel amount {value}')}[key])

    def _set_fingers_enabled(self, slot, on):
        """「启用点击和滚动」: left, right and wheel together (fixed to the mouse buttons and the wheel)."""
        self._hand(slot).update(fingers=bool(on), scroll=bool(on), tap_index='mouse:left', tap_middle='mouse:right')
        self._config_changed()
        self._refresh()

    def _set_motion_icon(self, icon, slot, item, own):
        """Animated illustration of a finger action: the user's own recorded motion, else the preset clip."""
        clip = own_clip(load_takes(slot), item) if own else []
        source = 'own' if clip else 'preset'
        if not clip:
            clip = (hand3d_preset().get('clips') or {}).get(item, [])
        key = (slot, item, source, len(clip), self._cal['fingers'][slot].get('recorded'))
        if getattr(icon, '_clip_key', None) == key:
            return
        icon._clip_key = key
        if clip:
            icon.set_clip(clip, mirror=slot == 'left')

    def _record_motion(self, slot, item):
        """录制 / 重录 / 停止 on a 常规姿态 / 左键 / 右键 / 滚轮 row: recorded right there (prompts on the camera)."""
        if self.wizard.busy and self.wizard.slot == slot and self._motion_group(self.wizard.step) == item:
            self.wizard.cancel()
            self._rec_msgs[slot][item] = (ui_text('已停止', 'Stopped'), '#999', '')
            self._show_motion_rows(slot)
            return
        self._start_wizard(slot, (item,))

    @staticmethod
    def _motion_group(step):
        return {'rest': 'base', 'move': 'base', 'open': 'base', 'left': 'left', 'right': 'right',
                'pose': 'scroll', 'pose_move': 'scroll'}.get(step)

    def _start_wizard(self, slot, groups):
        if self._busy_slot() is not None or self.recorder.busy:
            return
        if self._worker is None:
            self._rec_msgs[slot][groups[0]] = (ui_text('摄像头还没打开', 'The camera is off'), '#F87171', '')
            self._show_motion_rows(slot)
            return
        if not load_takes(slot).get('rest') and 'base' not in groups:
            groups = ('base',) + tuple(groups)            # 第一次: 先录常规姿态 (防误触)
        for g in groups:
            self._rec_msgs[slot].pop(g, None)
        self.wizard.start(slot, groups, lambda takes, s=slot, g=groups: self._learn(s, g, takes))
        self._show_motion_rows(slot)

    def _learn(self, slot, groups, takes):
        """Merge with the earlier takes, train in the background."""
        merged = load_takes(slot)
        merged.update(takes)
        save_takes(slot, merged)
        holder = {}
        focus = next((g for g in groups if g in ('left', 'right', 'scroll')), None)

        def work():
            from engine.finger_learn import train
            from views.finger_wizard import BEEPS
            try:
                holder['result'] = train(merged, beeps=BEEPS, focus=focus)
            except Exception as e:                    # never take the dialog down
                holder['error'] = str(e)
        self._training = (slot, holder, groups)
        threading.Thread(target=work, daemon=True).start()
        self._show_motion_rows(slot)

    def _finish_learning(self):
        slot, holder, groups = self._training
        self._training = None
        msgs = self._rec_msgs[slot]
        if 'error' in holder:
            for g in groups:
                msgs[g] = (ui_text('检查失败', 'Check failed'), '#F87171', holder['error'])
            self._refresh()
            return
        model, report = holder['result']
        entry = self._cal['fingers'][slot]
        entry.update(model=model, report=report, recorded=time.strftime('%m-%d %H:%M'))
        camera_profile.save_calibration(self._cal)
        self._config_changed()
        problems = {}
        for key, text in report.get('problems', []):
            problems.setdefault({'pose': 'scroll', 'move': 'base'}.get(key, key), text)
        for g in groups:
            if g in problems:
                msgs[g] = ('⚠ ' + problems[g].split('：')[0], '#F87171', problems[g])
            elif g == 'base':
                msgs[g] = (ui_text('✓ 已录', '✓ Recorded'), '#9CCFB0', '')
        self._refresh()

    def _motion_status(self, slot, key):
        """Default status of a motion row from what is saved."""
        if key == 'base':
            return (ui_text('✓ 已录', '✓ Recorded'), '#9CCFB0') if load_takes(slot).get('rest') else (
                ui_text('还没录 · 录其他动作时会先录它', 'Not recorded · comes first'), AMBER_BG)
        items = model_items(self._cal['fingers'][slot].get('model'))
        r = (self._cal['fingers'][slot].get('report') or {}).get(key) or {}
        if key in items:
            if key == 'scroll':
                return ui_text(f'✓ 移动时认出 {r.get("recall", 0) * 100:.0f}%', f'✓ {r.get("recall", 0) * 100:.0f}%'), '#9CCFB0'
            return ui_text(f'✓ 认出 {r.get("hits", 0)}/{r.get("expected", 0)} 次', f'✓ {r.get("hits", 0)}/{r.get("expected", 0)}'), '#9CCFB0'
        if r:
            return ui_text('没通过，请重录', 'Not passed, record again'), AMBER_BG
        return ui_text('还没录', 'Not recorded'), AMBER_BG

    def _show_motion_rows(self, slot):
        """Status and buttons of the motion rows: recording progress, checking, results."""
        ui = self._hand_ui[slot]
        rows = ui.get('dyn_rows') or {}
        busy_slot = self._busy_slot()
        active = self._motion_group(self.wizard.step) if self.wizard.busy and self.wizard.kind == 'fingers' else None
        checking = set(self._training[2]) if self._training else set()
        for key, (status, button, _icon) in rows.items():
            tip = ''
            if busy_slot == slot and key == active:
                text = (ui_text('准备…看摄像头画面', 'Get ready… watch the camera') if self.wizard.phase == 'countdown'
                        else ui_text('● 录制中 · 跟着画面提示做', '● Recording · follow the prompts'))
                color = AMBER_BG
            elif (busy_slot == slot and self.wizard.busy and self.wizard.kind == 'fingers'
                  and key in [self._motion_group(st) for st in self.wizard.queue]):
                text, color = ui_text('排队中', 'Next'), '#999'
            elif busy_slot == slot and key in checking and not self.wizard.busy:
                text, color = ui_text('检查中…', 'Checking…'), AMBER_BG
            elif key in self._rec_msgs[slot]:
                text, color, tip = self._rec_msgs[slot][key]
            else:
                text, color = self._motion_status(slot, key)
            metrics = status.fontMetrics()
            status.setText(metrics.elidedText(text, Qt.TextElideMode.ElideRight, ROW_TEXT_W))
            status.setToolTip(tip or (text if metrics.horizontalAdvance(text) > ROW_TEXT_W else ''))
            status.setStyleSheet(f'color: {color}; background: transparent;')
            recording_this = busy_slot == slot and key == active
            done = self._motion_status(slot, key)[1] == '#9CCFB0'
            button.setText(ui_text('停止', 'Stop') if recording_this else ui_text('重录', 'Redo') if done else ui_text('录制', 'Record'))
            button.setEnabled(recording_this or busy_slot is None)
            button.setStyleSheet(SECONDARY_BTN)
        for _status, button, _icon in (ui.get('pose_rows') or {}).values():
            button.setEnabled(busy_slot is None)

    def _update_recording(self):
        """Once per poll: finish a background check, keep the rows' progress current."""
        if self._training is not None and ('result' in self._training[1] or 'error' in self._training[1]):
            self._finish_learning()
        if self._move_training is not None and ('result' in self._move_training[1] or 'error' in self._move_training[1]):
            self._finish_move_learning()
        slot = self._busy_slot()
        for s in {slot, getattr(self, '_was_recording', None)} - {None}:
            self._show_motion_rows(s)
            self._show_move_rows(s)
        self._was_recording = slot

    def _busy_slot(self):
        """The hand being recorded or checked (either recorder), or None."""
        if self.wizard.busy:
            return self.wizard.slot
        if self._training is not None:
            return self._training[0]
        if self._move_training is not None:
            return self._move_training[0]
        return None

    # ── 移动: 自己录制 (握鼠标 / 移动姿态 / 重置手势, engine/move_learn.py) ──
    def _set_move_use(self, slot, use):
        self._cal['move'][slot]['use'] = use
        camera_profile.save_calibration(self._cal)
        self._config_changed()

    def _record_move(self, slot, item):
        """录制 / 重录 / 停止 on a move row: recorded right there (prompts on the camera)."""
        if self.wizard.busy and self.wizard.kind == 'move' and self.wizard.slot == slot and self.wizard.step == item:
            self.wizard.cancel()
            self._rec_msgs[slot]['move:' + item] = (ui_text('已停止', 'Stopped'), '#999', '')
            self._show_move_rows(slot)
            return
        if self._busy_slot() is not None or self.recorder.busy:
            return
        if self._worker is None:
            self._rec_msgs[slot]['move:' + item] = (ui_text('摄像头还没打开', 'The camera is off'), '#F87171', '')
            self._show_move_rows(slot)
            return
        self._rec_msgs[slot].pop('move:' + item, None)
        self.wizard.start(slot, (item,), lambda takes, s=slot, k=item: self._learn_move(s, k, takes), kind='move')
        self._show_move_rows(slot)

    def _learn_move(self, slot, item, takes):
        """Keep the new take with the earlier ones; once all three are there, check and learn (background)."""
        frames = takes.get(item) or []
        if len(frames) < MOVE_MIN_FRAMES:
            self._rec_msgs[slot]['move:' + item] = (ui_text(f'没怎么看到这只手（{len(frames)} 帧），再录一次',
                                                            'Hand hardly seen; record again'), '#F87171', '')
            self._show_move_rows(slot)
            return
        self._rec_msgs[slot].pop('move:' + item, None)
        merged = load_takes(slot, 'move')
        merged[item] = frames
        save_takes(slot, merged, 'move')
        if any(len(merged.get(k) or ()) < MOVE_MIN_FRAMES for k in MOVE_ITEMS):
            self._refresh()                                 # wait for the rest
            return
        holder = {}

        def work():
            from engine.move_learn import train
            try:
                holder['result'] = train(merged)
            except Exception as e:                    # never take the dialog down
                holder['error'] = str(e)
        self._move_training = (slot, holder, item)
        threading.Thread(target=work, name='tegg-move-learn', daemon=True).start()
        self._show_move_rows(slot)

    _MOVE_PROBLEMS = {
        'short': ('录得太短或没看到手，请重录', 'Too short or hand not seen; record again'),
        'false_reset': ('有时像重置手势，会误重置：重置手势换个更明显的', 'Sometimes looks like the reset; make the reset clearer'),
        'reset_missed': ('认不太出来：换个更明显的手势再录', 'Hardly recognised; use a clearer gesture'),
        'grip_missed': ('和移动姿态分不清：像平时一样握着鼠标再录', 'Unclear from the moving hand; grip as usual and record again'),
    }

    def _finish_move_learning(self):
        slot, holder, item = self._move_training
        self._move_training = None
        if 'error' in holder:
            self._rec_msgs[slot]['move:' + item] = (ui_text('检查失败', 'Check failed'), '#F87171', holder['error'])
            self._refresh()
            return
        model, report = holder['result']
        self._cal['move'][slot].update(model=model, report=report, recorded=time.strftime('%m-%d %H:%M'))
        camera_profile.save_calibration(self._cal)
        for k in MOVE_ITEMS:
            self._rec_msgs[slot].pop('move:' + k, None)
        self._config_changed()

    def _move_status(self, slot, item):
        """(text, colour, tooltip) of a move row from what is saved."""
        entry = self._cal['move'][slot]
        report = entry.get('report') or {}
        frames = load_takes(slot, 'move').get(item) or []
        problem = next((code for k, code in report.get('problems', []) if k == item), None)
        if not frames:
            return ui_text('还没录', 'Not recorded'), AMBER_BG, ''
        if problem and not entry.get('model'):
            text = ui_text(*self._MOVE_PROBLEMS.get(problem, ('没通过，请重录', 'Not passed, record again')))
            return '⚠ ' + text, '#F87171', text
        r = report.get(item) or {}
        if entry.get('model') and r:
            if item == 'ready':
                return ui_text('✓ 不会误重置', '✓ Never mistaken for the reset'), '#9CCFB0', ''
            return (ui_text(f'✓ 认出 {r.get("recall", 0) * 100:.0f}%', f'✓ Recognised {r.get("recall", 0) * 100:.0f}%'),
                    '#9CCFB0', '')
        return ui_text(f'✓ 已录 {len(frames)} 帧', f'✓ {len(frames)} frames'), '#9CCFB0', ''

    def _move_icon(self, slot, item, frames):
        """The recorded pose (most typical frame) or the preset look while not recorded."""
        if not frames:
            return shape_pixmap('Open_Palm', 44, slot) if item == 'reset' else preset_pixmap(
                'grip' if item == 'grip' else 'open', 44, slot)
        key = (slot, item, len(frames), frames[0].get('t'))
        pix = self._move_icons.get(key)
        if pix is None:
            step = max(1, len(frames) // 60)
            pix = samples_pixmap([f['sample'] for f in frames[::step]], 44, slot)
            self._move_icons[key] = pix
        return pix

    def _show_move_rows(self, slot, icons=False):
        """Status, buttons (and icons) of the three move rows: recording progress, checking, results."""
        ui = self._hand_ui.get(slot) or {}
        rows = ui.get('move_rows')
        if not rows:
            return
        busy_slot = self._busy_slot()
        moving = self.wizard.busy and self.wizard.kind == 'move'
        takes = load_takes(slot, 'move')
        for item, (status, button, icon) in rows.items():
            tip = ''
            if busy_slot == slot and moving and self.wizard.step == item:
                text = (ui_text('准备…看摄像头画面', 'Get ready… watch the camera') if self.wizard.phase == 'countdown'
                        else ui_text('● 录制中 · 跟着画面提示做', '● Recording · follow the prompts'))
                color = AMBER_BG
            elif self._move_training is not None and self._move_training[0] == slot:
                text, color = ui_text('检查中…', 'Checking…'), AMBER_BG
            elif 'move:' + item in self._rec_msgs[slot]:
                text, color, tip = self._rec_msgs[slot]['move:' + item]
            else:
                text, color, tip = self._move_status(slot, item)
            metrics = status.fontMetrics()
            status.setText(metrics.elidedText(text, Qt.TextElideMode.ElideRight, ROW_TEXT_W))
            status.setToolTip(tip or (text if metrics.horizontalAdvance(text) > ROW_TEXT_W else ''))
            status.setStyleSheet(f'color: {color}; background: transparent;')
            recording_this = busy_slot == slot and moving and self.wizard.step == item
            button.setText(ui_text('停止', 'Stop') if recording_this else ui_text('重录', 'Redo') if takes.get(item)
                           else ui_text('录制', 'Record'))
            button.setEnabled(recording_this or busy_slot is None)
            button.setStyleSheet(SECONDARY_BTN)
            if icons:
                icon.set_pixmap(self._move_icon(slot, item, takes.get(item) or []))
        entry = self._cal['move'][slot]
        if entry.get('model'):
            note, color = ui_text('✓ 正在用你录的姿势', '✓ Using your own poses'), '#9CCFB0'
        else:
            note, color = ui_text('三项都录好并通过检查后生效，现在先用预设', 'Takes effect once all three pass; preset until then'), AMBER_BG
        metrics = ui['move_note'].fontMetrics()
        ui['move_note'].setText(metrics.elidedText(note, Qt.TextElideMode.ElideRight, HAND_W - PAGE_RIGHT - 30))
        ui['move_note'].setToolTip(note if metrics.horizontalAdvance(note) > HAND_W - PAGE_RIGHT - 30 else '')
        ui['move_note'].setStyleSheet(f'color: {color}; background: transparent;')

    def _show_trigger(self, out):
        """Camera bottom: which command is being triggered now (preview only, nothing is pressed)."""
        now = time.monotonic()
        clicks = [a for a, e in out.edges if e == 'c']
        held = list(self._mapper._held)
        if clicks:
            self._trigger_text = '，'.join(action_text(a) for a in clicks)
            self._trigger_until = now + 1.2
        if held:
            text = '，'.join(action_text(a) for a in held) + ui_text('（按住）', ' (held)')
        elif now < self._trigger_until:
            text = self._trigger_text
        else:
            text = ''
        self._trigger_live.setText(ui_text('现在触发：', 'Triggering: ') + (text or '—'))
        self._trigger_live.setStyleSheet(f'color: {AMBER_BG if text else "#777"}; background: transparent;')

    def _open_picker(self, source):
        if self._picker is None:
            self._picker = self._build_right(get_font())
            self._picker.hide()
        slot, kind, key = source
        self._source = source
        self._editing = None
        what = (shape_name(key, self._lib, slot) if kind == 'gesture'
                else ui_text(*FINGER_NAMES[key]) if kind == 'finger' else ui_text(*DIRECTION_NAMES[key]))
        self._show_level2(slot, self._picker, ui_text(*SLOT_NAMES[slot]) + ' · ' + what)
        self._source_lbl.setText(ui_text('按键', 'Key') + ' · ' + what)
        current = self._get_action(source)
        self._target.set_value(current)
        self._target.setEnabled(True)
        self._switch_tab(0 if current.startswith('gp:') else 1)

    def _new_gesture(self, slot):
        existing = {g['name'] for g in self._lib['hands'][slot]['gestures']}
        n = 1
        while ui_text(f'我的手势 {n}', f'My gesture {n}') in existing:
            n += 1
        g = camera_profile.new_gesture(ui_text(f'我的手势 {n}', f'My gesture {n}'))
        self._lib['hands'][slot]['gestures'].append(g)
        self._rebuild_gestures(slot)
        self._open_editor(slot, g['id'])

    def _open_editor(self, slot, gid):
        self._source = None
        self._editing = (slot, gid)
        self._show_level2(slot, self._editor, ui_text(*SLOT_NAMES[slot]) + ' · ' + ui_text('自定义手势', 'Custom gesture'))
        self._refresh_editor()

    def _editing_gesture(self):
        if self._editing is None:
            return None, None
        slot, gid = self._editing
        return slot, camera_profile.find_gesture(self._lib, slot, gid)

    def _refresh_editor(self):
        slot, g = self._editing_gesture()
        if g is None:
            return
        if not self._ed_name.hasFocus():
            self._ed_name.setText(g['name'])
        self._ed_icon.set_pixmap(samples_pixmap(g['samples'], 96, slot))
        count = len(g['samples'])
        lines = [ui_text(f'样本 {count} 帧', f'{count} frames')]
        ev = self._evaluation.get(slot, {}).get(g['id'])
        if count == 0:
            lines = [ui_text('还没录。', 'Not recorded yet.')]
        elif self._eval_pending.get(slot):
            lines.append(ui_text('正在估算准确率…', 'Estimating accuracy…'))
        elif ev is not None:
            if ev['accuracy'] is None:
                lines.append(ui_text('样本不够，估不了准确率', 'Too few samples to estimate accuracy'))
            else:
                lines.append(ui_text(f'准确率 {ev["accuracy"] * 100:.0f}%', f'Accuracy {ev["accuracy"] * 100:.0f}%'))
                other = ev.get('confused_with')
                if other and ev['confused_rate'] >= 0.05:
                    name = (ui_text('乱动', 'random movement') if other == 'None'
                            else shape_name(CUSTOM + other, self._lib, slot))
                    lines.append(ui_text(f'和「{name}」有点像：{ev["confused_rate"] * 100:.0f}% 会认错',
                                         f'Looks like "{name}": {ev["confused_rate"] * 100:.0f}% mistaken'))
        self._ed_stats.setText('<br>'.join(lines))
        self._ed_record.setText(ui_text('补录 2 秒', 'Record 2 s more') if count else ui_text('录制 2 秒', 'Record 2 s'))
        negatives = len(self._lib['hands'][slot]['negatives'])
        self._ed_neg.setText(ui_text(f'已录 {negatives} 帧。手在画面里随便动、放松、半握、指东指西 —— 不是任何手势的样子。'
                                     f'不录的话，什么动作都可能被硬认成某个手势。',
                                     f'{negatives} frames. Move the hand around naturally — anything that is not a '
                                     f'gesture. Without these, any movement may be forced into a gesture.'))

    def _on_editor_name(self):
        slot, g = self._editing_gesture()
        if g is None:
            return
        name = self._ed_name.text().strip()
        if name and name != g['name']:
            g['name'] = name[:40]
            g['updated'] = time.strftime('%Y-%m-%d %H:%M')
            if g['samples']:
                camera_profile.save_library(self._lib)
            self._rebuild_gestures(slot)
            self._refresh()

    def _record_gesture(self):
        slot, g = self._editing_gesture()
        if g is None or self.recorder.busy or self._worker is None:
            return
        self._on_editor_name()
        gid = g['id']

        def done(samples):
            gesture = camera_profile.find_gesture(self._lib, slot, gid)
            if gesture is None:
                return
            if len(samples) < 10:
                self._ed_stats.setText(ui_text(f'没怎么看到这只手（{len(samples)} 帧），再录一次。',
                                               f'The hand was hardly seen ({len(samples)} frames); try again.'))
                return
            gesture['samples'] = (gesture['samples'] + samples)[-camera_profile.MAX_SAMPLES:]
            gesture['updated'] = time.strftime('%Y-%m-%d %H:%M')
            self._library_changed(slot)
        self.recorder.start(slot, 2000, done)

    def _record_negatives(self):
        slot, _g = self._editing_gesture()
        if slot is None or self.recorder.busy or self._worker is None:
            return

        def done(samples):
            hand = self._lib['hands'][slot]
            hand['negatives'] = (hand['negatives'] + samples)[-camera_profile.MAX_SAMPLES:]
            self._library_changed(slot)
        self.recorder.start(slot, 8000, done)

    def _clear_negatives(self):
        slot, _g = self._editing_gesture()
        if slot is None:
            return
        self._lib['hands'][slot]['negatives'] = []
        self._library_changed(slot)

    def _delete_gesture(self):
        slot, g = self._editing_gesture()
        if g is None:
            return
        self._lib['hands'][slot]['gestures'].remove(g)
        key = CUSTOM + g['id']
        hand = self._hand(slot)
        hand['gestures'].pop(key, None)
        hand['disabled'] = [d for d in hand['disabled'] if d != key]
        self._editing = None
        self._library_changed(slot)
        self._close_level2()

    def _library_changed(self, slot):
        """A custom gesture or negatives changed: save (global), refresh worker, list,
        accuracy estimate (background thread)."""
        camera_profile.save_library(self._lib)
        self.configure_worker()
        self._rebuild_gestures(slot)
        self._evaluate(slot)
        self._refresh()
        self._refresh_editor()

    def _evaluate(self, slot):
        if self._addon is None:
            return
        hand = self._lib['hands'][slot]
        gestures = [(g['id'], g['samples']) for g in hand['gestures'] if g['samples']]
        negatives = list(hand['negatives'])
        self._eval_pending[slot] = True
        classifier_cls = self._addon.GestureClassifier

        def run():
            try:
                result = {e['id']: e for e in classifier_cls(gestures, negatives).evaluate()} if gestures else {}
            except Exception:
                result = {}
            self._evaluation[slot] = result
            self._eval_pending[slot] = False
        threading.Thread(target=run, name='tegg-gesture-eval', daemon=True).start()

    # ── refresh ──
    def _refresh(self):
        cal = self._cal
        cam = cal['camera']
        self._rotate_seg.set_selected(cam['rotate'])
        self._mirror.setChecked(cam['mirror'])
        self._split_seg.set_selected(cal['split'])
        used = camera_profile.enabled_slots(self._cfg)
        self._split_seg.setEnabled(len(used) == 2)
        from core import addons
        version = addons.installed_version(ADDON_ID) or '?'
        self._addon_btn.setToolTip(ui_text(f'识别组件 v{version}：在「设置 → 驱动和组件」里更新或卸载',
                                           f'Recognition component v{version}: update or remove it in Settings → Drivers & Components'))
        roles = [k for k, _ in ROLES]
        for slot, ui in self._hand_ui.items():
            hand = self._hand(slot)
            in_use = slot in used
            self._hand_switch[slot].set_selected(in_use)
            role = hand['role']
            ui['role_seg'].set_selected(role)
            ui['hint'].setText(ui_text(*ROLE_HINTS[role]))
            ui['stack'].setCurrentIndex(roles.index(role))
            ui['levels'].setEnabled(in_use)
            ui['cover'].setVisible(not in_use)          # 禁用的手: 整列盖一层半透明, 置灰且点不到
            ui['cover'].raise_()
            disabled = set(hand['disabled'])
            for key, (toggle, button, row) in ui['gesture_rows'].items():
                on = key not in disabled
                toggle.setChecked(on)
                target = hand['gestures'].get(key, '')
                button.setText((target_label(target, 18) if target else ui_text('未设置', 'Not set'))
                               if on else ui_text('已禁用', 'Disabled'))
                button.setEnabled(on)
                button.setStyleSheet(CELL_BTN)
            stick = hand['output'] == 'stick'
            usable = ('right', 'up', 'left', 'down') if hand['output'] == 'dir4' else tuple(SECTOR_ANGLES)
            ui['wheel'].set_config(hand['output'], {d: hand['actions'].get(d, '') for d in usable},
                                   hand['deadzone'] / 100.0)
            ui['output_seg'].set_selected(hand['output'])
            move_own = cal['move'][slot]['use'] == 'own'
            ui['move_use_seg'].set_selected('own' if move_own else 'default')
            ui['move_pose_stack'].setCurrentIndex(1 if move_own else 0)
            ui['move_pose_stack'].setFixedHeight(ui['move_pose_stack'].currentWidget().sizeHint().height())
            if move_own:
                self._show_move_rows(slot, icons=True)
            chose_own = cal['poses'][slot]['use'] == 'own'
            ui['use_seg'].set_selected('own' if chose_own else 'default')
            ui['pose_stack'].setCurrentIndex(1 if chose_own else 0)
            ui['pose_stack'].setFixedHeight(ui['pose_stack'].currentWidget().sizeHint().height())
            ui['preset_check'].setChecked(bool(hand.get('fingers')))
            if not chose_own:
                for key, icon in ui['preset_anim'].items():
                    self._set_motion_icon(icon, slot, key, False)
            for kind, (status, button, icon) in ui['pose_rows'].items():
                count = len(cal['poses'][slot][kind])
                samples = cal['poses'][slot][kind]
                icon.set_pixmap(samples_pixmap(samples, 44, slot) if samples else preset_pixmap(kind, 44, slot))
                status.setText(ui_text(f'已录 {count} 帧', f'{count} frames') if count else ui_text('还没录', 'Not recorded'))
                status.setStyleSheet(f'color: {"#9CCFB0" if count else AMBER_BG}; background: transparent;')
                button.setText(ui_text('重录 2 秒', 'Redo 2 s') if count else ui_text('录制 2 秒', 'Record 2 s'))
                button.setStyleSheet(SECONDARY_BTN)
            items = model_items(self._cal['fingers'][slot].get('model'))
            ui['own_check'].setEnabled(bool(items))
            ui['own_check'].setChecked(bool(items) and bool(hand.get('fingers')))
            ui['own_check'].setToolTip('' if items else ui_text('先录好左键、右键或滚轮中的一项', 'Record a motion first'))
            if chose_own:
                for key, (_status, _button, icon) in ui['dyn_rows'].items():
                    if key != 'base':
                        self._set_motion_icon(icon, slot, key, key in items)
            self._show_motion_rows(slot)
            for key, (lbl, slider) in list(ui['move_sliders'].items()):
                value = hand[key]
                slider.blockSignals(True)
                slider.setValue(value // 100 if key == 'mouse_idle_ms' else value)
                slider.blockSignals(False)
                lbl.setText({
                    'sensitivity': ui_text(f'灵敏度 {value}', f'Speed {value}'),
                    'accel': ui_text(f'加速 {value}', f'Acceleration {value}'),
                    'mouse_idle_ms': ui_text(f'真鼠标停 {value / 1000:.1f} 秒', f'Mouse rests {value / 1000:.1f} s'),
                    'deadzone': ui_text(f'死区 {value}%', f'Dead zone {value}%'),
                    'range': ui_text(f'推满 {value / 10:.1f} 个手掌', f'Full at {value / 10:.1f} palms'),
                }[key])
            ui['move_sliders']['deadzone'][1].setEnabled(not stick)

    # ── live preview ──
    def _fill_cameras(self):
        from core import camera_source
        self._filling_cameras = True
        self._camera_combo.clear()
        self._camera_combo.addItem(ui_text('默认摄像头', 'Default camera'), '')
        selected = 0
        for device, description in camera_source.list_cameras():
            self._camera_combo.addItem(description, device)
            if device == self._cal['camera']['device']:
                selected = self._camera_combo.count() - 1
        self._camera_combo.setCurrentIndex(selected)
        self._filling_cameras = False

    def _on_icons_ready(self):
        from PyQt6 import sip
        if sip.isdeleted(self) or self._icons_pending:
            return
        self._icons_pending = True
        QTimer.singleShot(60, self._redraw_icons)            # one redraw for a burst of icons

    def _redraw_icons(self):
        from PyQt6 import sip
        if sip.isdeleted(self):
            return
        self._icons_pending = False
        try:
            for slot in SLOTS:
                self._rebuild_gestures(slot)
            self._refresh()
            if self._editing is not None:
                self._refresh_editor()
        except Exception:
            log.exception('重画手势图标失败')

    def _start_preview(self):
        from core import addons, camera_source
        self._fill_cameras()
        if not camera_source.list_cameras():
            self._preview.set_message(ui_text('没有找到摄像头。请接上摄像头后重新打开这个窗口。',
                                              'No camera found. Connect one and reopen this window.'))
            return
        try:
            self._addon = addons.load(ADDON_ID)
            self._worker = self._addon.create_worker(addons.model_path(ADDON_ID))
            self.configure_worker()
        except Exception as e:
            self._preview.set_message(ui_text('识别组件加载失败：', 'Could not load the recognition component: ') + str(e))
            return
        self._camera = camera_source.CameraSource(self)
        self._camera.set_consumer(self._worker)
        self._camera.frame_ready.connect(self._preview.set_frame)
        self._camera.error.connect(lambda m: self._preview.set_message(
            ui_text('摄像头打不开（可能被别的程序占用）：', 'The camera could not be opened (maybe in use): ') + m))
        cam = self._cal['camera']
        self._camera.start(cam['device'], cam['rotate'], cam['mirror'])
        self._timer.start()
        for slot in SLOTS:
            self._evaluate(slot)

    def _poll(self):
        if self._worker is None:
            return
        snapshot = self._worker.latest()
        self.recorder.feed(snapshot)
        self.wizard.feed(snapshot)
        out = self._mapper.update(snapshot, time.monotonic(), 0.0)      # 预览: 不发任何按键, 不看真鼠标
        roles = {s: self._hand(s)['role'] for s in SLOTS}
        centers = {}
        aspect = snapshot.width / snapshot.height if snapshot.height else 4 / 3
        for slot in SLOTS:
            st = self._mapper._move[slot]
            if roles[slot] == 'move' and st.center is not None:
                hand = self._hand(slot)
                radius = st.size * hand['range'] / 10.0
                dead = radius * (hand['deadzone'] / 100.0 if hand['output'] != 'stick' else 0.15)
                centers[slot] = ((st.center[0] / aspect, st.center[1]), dead)
        self._preview.names = {s: (lambda shape, s=s: shape_name(shape, self._lib, s)) for s in SLOTS}
        self._preview.set_state(snapshot, out.status, roles, centers, self.wizard.overlay() or self.recorder.overlay())
        self._show_trigger(out)
        self._update_recording()
        info = f'{snapshot.fps:.0f} fps · ' + ui_text(f'识别 {snapshot.infer_ms:.0f} ms', f'{snapshot.infer_ms:.0f} ms per frame')
        if snapshot.offline:
            info += ui_text(' · 离线（不上传）', ' · offline')
        self._info.setText(info)
        opens = []
        for slot, ui in self._hand_ui.items():
            status = out.status.get(slot, {})
            state = status.get('state', 'off')
            text = ui_text(*STATE_TEXT.get(state, (state, state)))
            if status.get('direction'):
                d = status['direction']
                text += ' · ' + (ui_text(*DIRECTION_NAMES[d]) if d in DIRECTION_NAMES
                                 else shape_name(d, self._lib, slot))
            ui['live'].setText(text)
            hand_info = snapshot.hands.get(slot)
            present = hand_info is not None and hand_info.present
            if present:
                opens.append(ui_text(*SLOT_NAMES[slot]) + f' {hand_info.openness * 100:.0f}%'
                             + (ui_text('（张开）', ' (open)') if self._mapper.is_open(slot) else ui_text('（握着）', ' (grip)')))
            if roles[slot] == 'gestures':
                active = hand_info.shape if present else None
                for key, (_toggle, button, _row) in ui['gesture_rows'].items():
                    button.setStyleSheet(ACTIVE_BTN if key == active else CELL_BTN)
            elif roles[slot] == 'move':
                ui['wheel'].set_status(status)
            elif roles[slot] == 'air_mouse':
                ui['air_preview'].feed(out.mouse, status.get('state', 'no-hand'))
        self._open_live.setText(ui_text('张开 / 握着：', 'Open / grip: ') + ('，'.join(opens) if opens else ui_text('没看到手', 'no hand')))
        if self._editing is not None and not self.recorder.busy:
            self._refresh_editor()

    def _stop_preview(self):
        self._timer.stop()
        self.recorder.cancel()
        if self._camera is not None:
            self._camera.stop()
            self._camera = None
        if self._worker is not None:
            self._worker.close()
            self._worker = None

    # ── actions ──
    def _on_save(self):
        camera_profile.save_calibration(self._cal)       # 摄像头设置是全局的
        self.saved.emit(copy.deepcopy(self._cfg))
        self.accept()

    def _on_manage(self):
        self.reject()                      # 摄像头要先关掉, 组件才能更新 / 卸载
        self.manage_requested.emit()

    def done(self, result):
        self._stop_preview()
        super().done(result)

    def closeEvent(self, event):
        self._stop_preview()
        super().closeEvent(event)

    # ── frameless drag ──
    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._drag_pos and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_pos)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self._drag_pos = None
        super().mouseReleaseEvent(event)
