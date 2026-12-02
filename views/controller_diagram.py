"""
TEGG Touch - views/controller_diagram.py
Xbox controller diagram for the Gamepad Assist mapping dialog.

Layout and styling follow scouTEGG's ControllerDiagram (750 x 630.455 space);
the outline paths come from views/controller_geometry.py (e7d/gamepad-viewer,
MIT). Added for mapping: an 8- or 4-direction wedge ring around each stick, a
selected-source outline, assignment labels and live input feedback.

Sources (what the user can select / map):
  ('left_stick', direction|None), ('right_stick', direction|None), ('button', label)
"""

from __future__ import annotations

import math
import re

from PyQt6.QtCore import QPointF, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import (QBrush, QColor, QFont, QLinearGradient, QPainter, QPainterPath,
                         QPen, QRadialGradient, QTransform)
from PyQt6.QtWidgets import QSizePolicy, QWidget

from core.i18n import get_font
from engine.gamepad_mapper import directions_for
from views.controller_geometry import PATHS, VIEW_H, VIEW_W

STICK_CENTRES = {'left_stick': (185.468, 279.865), 'right_stick': (473.042, 393.815)}
WEDGE_INNER, WEDGE_OUTER = 47.0, 67.7
FACE = {'A': (566.491, 329.498, '#86c797'), 'B': (616.493, 279.493, '#eb8990'),
        'X': (516.486, 279.493, '#8bbedd'), 'Y': (566.491, 228.490, '#e9d984')}
SYSTEM = {'Back': (322.118, 280.366), 'Start': (430.126, 280.366)}
DPAD_CENTRE = (277.671, 401.487)
DPAD = {'D-Up': 0, 'D-Down': 180, 'D-Left': 270, 'D-Right': 90}
DPAD_ARM = 'M-20-21 V-46 Q-20-51-15-51 H15 Q20-51 20-46 V-21 L0-1 Z'

C_IDLE = QColor('#626d76')
C_PRESSED = QColor('#83c79f')
C_PRESSED_FILL = QColor('#345246')
C_ACTIVE_WEDGE = QColor('#3E8E66')   # stick direction being held right now
C_SELECTED = QColor('#F59E0B')
C_MAPPED_FILL = QColor('#4A3410')
C_MAPPED_TEXT = QColor('#FCD34D')
C_TEXT = QColor('#c9d1d6')


# ── minimal SVG path parser (M L H V C S Q Z + one tiny arc drawn as a line) ──

_TOKEN = re.compile(r'[A-Za-z]|-?(?:\d+\.?\d*|\.\d+)(?:e-?\d+)?')


def svg_path(d: str) -> QPainterPath:
    tokens = _TOKEN.findall(d)
    path = QPainterPath()
    i, cmd = 0, ''
    x = y = sx = sy = 0.0
    last_ctrl = None

    def num():
        nonlocal i
        value = float(tokens[i])
        i += 1
        return value

    while i < len(tokens):
        if tokens[i].isalpha():
            cmd = tokens[i]
            i += 1
            if cmd in 'Zz':
                path.closeSubpath()
                x, y = sx, sy
                last_ctrl = None
                continue
        rel = cmd.islower()
        c = cmd.upper()
        ox, oy = (x, y) if rel else (0.0, 0.0)
        if c == 'M':
            x, y = ox + num(), oy + num()
            path.moveTo(x, y)
            sx, sy = x, y
            cmd = 'l' if rel else 'L'
            last_ctrl = None
        elif c == 'L':
            x, y = ox + num(), oy + num()
            path.lineTo(x, y)
            last_ctrl = None
        elif c == 'H':
            x = (x if rel else 0.0) + num()
            path.lineTo(x, y)
            last_ctrl = None
        elif c == 'V':
            y = (y if rel else 0.0) + num()
            path.lineTo(x, y)
            last_ctrl = None
        elif c == 'C':
            x1, y1, x2, y2 = ox + num(), oy + num(), ox + num(), oy + num()
            x, y = ox + num(), oy + num()
            path.cubicTo(x1, y1, x2, y2, x, y)
            last_ctrl = (x2, y2)
        elif c == 'S':
            x1, y1 = (2 * x - last_ctrl[0], 2 * y - last_ctrl[1]) if last_ctrl else (x, y)
            x2, y2 = ox + num(), oy + num()
            x, y = ox + num(), oy + num()
            path.cubicTo(x1, y1, x2, y2, x, y)
            last_ctrl = (x2, y2)
        elif c == 'Q':
            x1, y1 = ox + num(), oy + num()
            x, y = ox + num(), oy + num()
            path.quadTo(x1, y1, x, y)
            last_ctrl = None
        elif c == 'A':
            for _ in range(5):
                num()
            x, y = ox + num(), oy + num()
            path.lineTo(x, y)
            last_ctrl = None
        else:
            i += 1
    return path


_PATHS = {}


def outline(name: str) -> QPainterPath:
    if name not in _PATHS:
        _PATHS[name] = svg_path(PATHS[name] if name in PATHS else name)
    return _PATHS[name]


def wedge_path(cx, cy, index, count) -> QPainterPath:
    """Ring segment for direction `index` of `count` (0 = right, counter-clockwise, y up)."""
    width = 360.0 / count
    start = index * width - width / 2 + 1.5
    span = width - 3.0
    outer = QRectF(cx - WEDGE_OUTER, cy - WEDGE_OUTER, WEDGE_OUTER * 2, WEDGE_OUTER * 2)
    inner = QRectF(cx - WEDGE_INNER, cy - WEDGE_INNER, WEDGE_INNER * 2, WEDGE_INNER * 2)
    path = QPainterPath()
    path.arcMoveTo(outer, start)
    path.arcTo(outer, start, span)
    path.arcTo(inner, start + span, -span)
    path.closeSubpath()
    return path


class ControllerDiagram(QWidget):
    """Interactive controller picture. Call set_* then it repaints itself."""

    source_clicked = pyqtSignal(object)   # ('left_stick', dir|None) / ('button', label)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(380, 320)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMouseTracking(True)
        self.state = None                # core.xinput.PadState or None
        self.stick_modes = {'left_stick': 'pass', 'right_stick': 'pass'}
        self.labels = {}                 # source -> short text
        self.details = {}                # source -> (title, value, mapped) for the hover card
        self._hover_pos = None
        self.active = set()              # sources live-active this frame
        self.selected = None
        self._hover = None
        # crop_h < VIEW_H: draw only the top of the controller (the grips have no
        # controls) and fade the cut edge into fade_color, so the rest can be larger.
        self.crop_h = VIEW_H
        self.fade_color = None
        self.max_scale = None        # cap the drawing size (keeps the controller at a fixed size)
        self.align_bottom = False    # sit on the widget's bottom edge (grips fade into what follows)

    # ── state ──
    def set_state(self, state):
        self.state = state
        self.update()

    def set_config(self, stick_modes: dict, labels: dict, details: dict | None = None):
        self.stick_modes = dict(stick_modes)
        self.labels = dict(labels)
        self.details = dict(details or {})
        self.update()

    def tooltip_for(self, source):
        """Plain text of the hover card (used by tests / accessibility)."""
        if source is None or source not in self.details:
            return ''
        title, value, _mapped = self.details[source]
        return f'{title} → {value}'

    def set_active(self, sources: set):
        if sources != self.active:
            self.active = set(sources)
            self.update()

    def set_selected(self, source):
        self.selected = source
        self.update()

    # ── coordinates ──
    def set_crop(self, height, fade_color):
        self.crop_h = float(height)
        self.fade_color = QColor(fade_color) if fade_color else None
        self.update()

    def _transform(self) -> QTransform:
        scale = min(self.width() / VIEW_W, self.height() / self.crop_h)
        if self.max_scale:
            scale = min(scale, self.max_scale)
        dx = (self.width() - VIEW_W * scale) / 2
        free = self.height() - self.crop_h * scale
        dy = free if self.align_bottom else free / 2
        return QTransform(scale, 0, 0, scale, dx, dy)

    def source_at(self, pos) -> object:
        inverted, ok = self._transform().inverted()
        if not ok:
            return None
        p = inverted.map(QPointF(pos))
        for stick, (cx, cy) in STICK_CENTRES.items():
            dx, dy = p.x() - cx, cy - p.y()
            r = math.hypot(dx, dy)
            if r <= WEDGE_OUTER + 4:
                mode = self.stick_modes.get(stick, 'pass')
                if mode in ('dir8', 'dir4') and r >= WEDGE_INNER - 2:
                    names = directions_for(mode)
                    width = 360.0 / len(names)
                    angle = math.degrees(math.atan2(dy, dx)) % 360
                    return (stick, names[int(round(angle / width)) % len(names)])
                # 摇杆中心 = 摇杆下压 (L3 / R3), 可以像其他按键一样设置目标
                return ('button', 'L3' if stick == 'left_stick' else 'R3')
        for label, (cx, cy, _) in FACE.items():
            if math.hypot(p.x() - cx, p.y() - cy) <= 27:
                return ('button', label)
        for label, (cx, cy) in SYSTEM.items():
            if math.hypot(p.x() - cx, p.y() - cy) <= 20:
                return ('button', label)
        dx, dy = p.x() - DPAD_CENTRE[0], p.y() - DPAD_CENTRE[1]
        if math.hypot(dx, dy) <= 61:
            if abs(dx) > abs(dy):
                return ('button', 'D-Right' if dx > 0 else 'D-Left')
            return ('button', 'D-Down' if dy > 0 else 'D-Up')
        for label, name in (('LB', 'leftBumper'), ('RB', 'rightBumper')):
            if outline(name).contains(p):
                return ('button', label)
        for label, side, face in (('LT', 'leftTriggerSide', 'leftTriggerFace'),
                                  ('RT', 'rightTriggerSide', 'rightTriggerFace')):
            if outline(side).contains(p) or outline(face).contains(p):
                return ('button', label)
        return None

    def mousePressEvent(self, event):
        source = self.source_at(event.position())
        if source is not None and event.button() == Qt.MouseButton.LeftButton:
            self.source_clicked.emit(source)

    def mouseMoveEvent(self, event):
        source = self.source_at(event.position())
        self._hover_pos = event.position()
        if source != self._hover:
            self._hover = source
            self.setCursor(Qt.CursorShape.PointingHandCursor if source else Qt.CursorShape.ArrowCursor)
        self.update()            # the hover card follows the cursor

    def leaveEvent(self, event):
        self._hover = None
        self._hover_pos = None
        self.update()

    def _paint_hover_card(self, painter):
        """Same look as the virtual-key tooltip (#1E1E2E, #555 border, radius 6), larger type:
        line 1 = which part (bold), line 2 = what it maps to (amber) or 'not set' (grey)."""
        if self._hover is None or self._hover_pos is None or self._hover not in self.details:
            return
        title, value, mapped = self.details[self._hover]
        painter.save()
        painter.resetTransform()
        painter.setClipping(False)
        title_font = QFont(get_font())
        title_font.setPixelSize(13)
        title_font.setBold(True)
        value_font = QFont(get_font())
        value_font.setPixelSize(14)
        value_font.setBold(mapped)
        from PyQt6.QtGui import QFontMetricsF
        tfm, vfm = QFontMetricsF(title_font), QFontMetricsF(value_font)
        value_text = ('→ ' + value) if mapped else value
        pad_x, pad_y, gap = 12, 9, 4
        width = max(tfm.horizontalAdvance(title), vfm.horizontalAdvance(value_text)) + pad_x * 2
        height = tfm.height() + gap + vfm.height() + pad_y * 2
        x, y = self._hover_pos.x() + 16, self._hover_pos.y() + 16
        if x + width > self.width() - 2:
            x = self._hover_pos.x() - width - 8
        if y + height > self.height() - 2:
            y = self._hover_pos.y() - height - 8
        card = QRectF(max(2.0, x), max(2.0, y), width, height)
        painter.setPen(QPen(QColor('#555555'), 1))
        painter.setBrush(QColor('#1E1E2E'))
        painter.drawRoundedRect(card, 6, 6)
        painter.setFont(title_font)
        painter.setPen(QColor('#E0E0E0'))
        painter.drawText(QRectF(card.left() + pad_x, card.top() + pad_y, width, tfm.height()),
                         Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, title)
        painter.setFont(value_font)
        painter.setPen(QColor('#F59E0B') if mapped else QColor('#9A9A9A'))
        painter.drawText(QRectF(card.left() + pad_x, card.top() + pad_y + tfm.height() + gap, width, vfm.height()),
                         Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, value_text)
        painter.restore()

    # ── painting ──
    def _pressed(self, label) -> bool:
        s = self.state
        if s is None or not s.connected:
            return False
        if label == 'LT':
            return s.lt >= 0.12
        if label == 'RT':
            return s.rt >= 0.12
        return label in s.buttons

    def _outline_pen(self, source, pressed):
        if source == self.selected:
            return QPen(C_SELECTED, 3.2)
        if pressed or source in self.active:
            return QPen(C_PRESSED, 2.5)
        if source == self._hover:
            return QPen(QColor('#9aa6ae'), 2.0)
        return QPen(C_IDLE, 1.6)

    def _key_brush(self, top, bottom):
        gradient = QLinearGradient(top, bottom)
        gradient.setColorAt(0, QColor('#373f44'))
        gradient.setColorAt(.55, QColor('#252c30'))
        gradient.setColorAt(1, QColor('#1c2226'))
        return QBrush(gradient)

    def _label(self, painter, x, y, text, color=C_TEXT, px=16, bold=True):
        font = QFont(get_font())
        font.setPixelSize(px)
        font.setBold(bold)
        painter.setFont(font)
        painter.setPen(color)
        painter.drawText(QRectF(x - 80, y - px, 160, px * 2), Qt.AlignmentFlag.AlignCenter, text)

    def _mapped_chip(self, painter, x, y, source):
        text = self.labels.get(source)
        if not text:
            return
        self._label(painter, x, y, text if len(text) <= 5 else text[:4] + '…', C_MAPPED_TEXT, 19)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setTransform(self._transform())
        if self.crop_h < VIEW_H:
            painter.setClipRect(QRectF(-40, -40, VIEW_W + 80, self.crop_h + 40))
        self._paint_triggers(painter)
        self._paint_shell(painter)
        self._paint_bumpers(painter)
        for stick in STICK_CENTRES:
            self._paint_stick(painter, stick)
        self._paint_dpad(painter)
        self._paint_face(painter)
        self._paint_system(painter)
        if self.crop_h < VIEW_H and self.fade_color is not None:
            # 握把淡出: 表示手柄继续往下, 只是没有可设置的按键
            fade = QLinearGradient(QPointF(0, self.crop_h - 70), QPointF(0, self.crop_h))
            clear = QColor(self.fade_color)
            clear.setAlpha(0)
            fade.setColorAt(0, clear)
            fade.setColorAt(1, self.fade_color)
            painter.fillRect(QRectF(-40, self.crop_h - 70, VIEW_W + 80, 72), QBrush(fade))
        self._paint_hover_card(painter)

    def _paint_triggers(self, painter):
        for label, side, face, x, centre in (('LT', 'leftTriggerSide', 'leftTriggerFace', 151, 201),
                                             ('RT', 'rightTriggerSide', 'rightTriggerFace', 510, 549)):
            source = ('button', label)
            shape = outline(side) | outline(face)
            painter.fillPath(outline(side), QColor('#22282d'))
            painter.fillPath(outline(face), self._key_brush(QPointF(0, 0), QPointF(0, 122)))
            value = 0.0
            if self.state is not None and self.state.connected:
                value = self.state.lt if label == 'LT' else self.state.rt
            if value > 0:
                painter.save()
                painter.setClipPath(shape)
                painter.fillRect(QRectF(x, 122 - value * 122, 89, value * 122), QColor(139, 190, 221, 200))
                painter.restore()
            if source in self.labels:
                painter.fillPath(shape, QColor(74, 52, 16, 150))
            painter.strokePath(shape, self._outline_pen(source, self._pressed(label)))
            self._label(painter, centre, 43, label, C_TEXT, 24)
            self._mapped_chip(painter, centre, 80, source)

    def _paint_shell(self, painter):
        body = outline('body')
        painter.fillPath(body, QColor('#15191d'))
        gradient = QLinearGradient(QPointF(0, 0), QPointF(VIEW_W * .25, VIEW_H))
        gradient.setColorAt(0, QColor('#292e32'))
        gradient.setColorAt(.48, QColor('#202529'))
        gradient.setColorAt(1, QColor('#121619'))
        painter.fillPath(outline('front'), QBrush(gradient))
        painter.strokePath(body, QPen(QColor('#495159'), 1.6))
        painter.fillPath(outline('topPanel'), QColor('#252a2e'))
        painter.strokePath(outline('topPanel'), QPen(QColor('#3f484f'), 1.2))
        painter.fillPath(outline('topRim'), QColor('#15191d'))
        # Guide button: plain circle (no trademark logo)
        painter.setBrush(QColor('#2a3135'))
        painter.setPen(QPen(QColor('#3f484f'), 1.5))
        painter.drawEllipse(QPointF(375.005, 196.412), 30, 30)

    def _paint_bumpers(self, painter):
        for label, name, x in (('LB', 'leftBumper', 198), ('RB', 'rightBumper', 552)):
            source = ('button', label)
            pressed = self._pressed(label)
            shape = outline(name)
            painter.fillPath(shape, QBrush(C_PRESSED_FILL) if pressed else self._key_brush(QPointF(0, 120), QPointF(0, 200)))
            if source in self.labels and not pressed:
                painter.fillPath(shape, QColor(74, 52, 16, 150))
            painter.strokePath(shape, self._outline_pen(source, pressed))
            self._label(painter, x, 152, label, C_TEXT, 22)
            self._mapped_chip(painter, x - 52 if label == 'LB' else x + 52, 150, source)

    def _paint_stick(self, painter, stick):
        cx, cy = STICK_CENTRES[stick]
        mode = self.stick_modes.get(stick, 'pass')
        painter.setPen(QPen(QColor('#10161b'), 1.5))
        painter.setBrush(QColor('#11161a'))
        painter.drawEllipse(QPointF(cx, cy), WEDGE_OUTER, WEDGE_OUTER)
        if mode in ('dir8', 'dir4'):
            names = directions_for(mode)
            for index, name in enumerate(names):
                source = (stick, name)
                path = wedge_path(cx, cy, index, len(names))
                if source in self.active:
                    fill = C_ACTIVE_WEDGE
                elif source in self.labels:
                    fill = C_MAPPED_FILL
                else:
                    fill = QColor('#1d2327')
                painter.fillPath(path, fill)
                painter.strokePath(path, self._outline_pen(source, False))
                angle = math.radians(index * 360.0 / len(names))
                r = (WEDGE_INNER + WEDGE_OUTER) / 2
                self._mapped_chip(painter, cx + r * math.cos(angle), cy - r * math.sin(angle), source)
            cap_r, travel = 26.0, 18.0
        else:
            painter.setPen(QPen(QColor('#3a444b'), 1.2))
            for dx, dy in ((0, -1), (0, 1), (-1, 0), (1, 0)):
                painter.drawLine(QPointF(cx + dx * 47, cy + dy * 47), QPointF(cx + dx * 52, cy + dy * 52))
            cap_r, travel = 44.0, 32.0 if mode in ('pass', 'mouse') else 0.0
        sx = sy = 0.0
        if self.state is not None and self.state.connected:
            sx, sy = ((self.state.lx, self.state.ly) if stick == 'left_stick'
                      else (self.state.rx, self.state.ry))
        px, py = cx + sx * travel, cy - sy * travel
        gradient = QRadialGradient(QPointF(px - cap_r * .25, py - cap_r * .45), cap_r * 1.6)
        gradient.setColorAt(0, QColor('#424a50'))
        gradient.setColorAt(.65, QColor('#2e353a'))
        gradient.setColorAt(1, QColor('#1b2125'))
        click = 'L3' if stick == 'left_stick' else 'R3'
        source = ('button', click)
        pressed = self._pressed(click)
        painter.setBrush(QBrush(C_MAPPED_FILL) if source in self.labels and not pressed else QBrush(gradient))
        painter.setPen(self._outline_pen(source, pressed))
        painter.drawEllipse(QPointF(px, py), cap_r, cap_r)
        if source in self.labels:
            self._mapped_chip(painter, px, py + 4, source)
        elif mode == 'off':
            self._label(painter, cx, cy + 4, '—', C_IDLE, 24)
        elif mode == 'mouse':
            from views.ui_components import ui_text
            self._label(painter, px, py + 4, ui_text('鼠标', 'Mouse'), C_TEXT, 20)
        else:
            self._label(painter, px, py + 4, 'LS' if stick == 'left_stick' else 'RS', C_TEXT, 22)

    def _paint_dpad(self, painter):
        cx, cy = DPAD_CENTRE
        painter.setPen(QPen(QColor('#10161b'), 1.5))
        painter.setBrush(QColor('#11161a'))
        painter.drawEllipse(QPointF(cx, cy), 61.6, 61.6)
        arm = outline(DPAD_ARM)
        for label, angle in DPAD.items():
            source = ('button', label)
            pressed = self._pressed(label)
            painter.save()
            painter.translate(cx, cy)
            painter.rotate(angle)
            painter.fillPath(arm, QBrush(C_PRESSED_FILL) if pressed else self._key_brush(QPointF(0, -51), QPointF(0, 0)))
            if source in self.labels and not pressed:
                painter.fillPath(arm, QColor(74, 52, 16, 160))
            painter.strokePath(arm, self._outline_pen(source, pressed))
            painter.restore()
            rad = math.radians(90 - angle)
            self._mapped_chip(painter, cx + 34 * math.cos(rad), cy - 34 * math.sin(rad), source)

    def _paint_face(self, painter):
        for label, (cx, cy, color) in FACE.items():
            source = ('button', label)
            pressed = self._pressed(label)
            painter.setBrush(QBrush(C_PRESSED_FILL) if pressed
                             else self._key_brush(QPointF(cx, cy - 25), QPointF(cx, cy + 25)))
            if source in self.labels and not pressed:
                painter.setBrush(C_MAPPED_FILL)
            painter.setPen(self._outline_pen(source, pressed))
            painter.drawEllipse(QPointF(cx, cy), 25, 25)
            if source in self.labels:
                self._mapped_chip(painter, cx, cy + 2, source)
            else:
                self._label(painter, cx, cy + 2, label, QColor(color), 28)

    def _paint_system(self, painter):
        for label, (cx, cy) in SYSTEM.items():
            source = ('button', label)
            pressed = self._pressed(label)
            painter.setBrush(QBrush(C_PRESSED_FILL) if pressed
                             else self._key_brush(QPointF(cx, cy - 16), QPointF(cx, cy + 16)))
            if source in self.labels and not pressed:
                painter.setBrush(C_MAPPED_FILL)
            painter.setPen(self._outline_pen(source, pressed))
            painter.drawEllipse(QPointF(cx, cy), 16, 16)
            painter.setPen(QPen(QColor('#9aa6ae'), 2))
            if label == 'Start':
                for dy in (-6, 0, 6):
                    painter.drawLine(QPointF(cx - 7, cy + dy), QPointF(cx + 7, cy + dy))
            else:
                painter.drawRect(QRectF(cx - 6, cy - 4, 12, 9))
            self._mapped_chip(painter, cx, cy + 34, source)
