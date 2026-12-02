"""
TEGG Touch - views/gyro_dialog.py
「陀螺仪设置」: motion assist per controller (engine/gyro.py), same frame as 手柄设置.

  row 2   the same 4-6 controller cards; controllers without a gyro (Xbox, most
          generic pads) are shown but not selectable (无陀螺仪)
  left    live preview: pose (attitude) | output. For 陀螺仪→按键 the output is a ring
          of four sectors and for 甩动触发 one disc — they light up when triggered and
          are clicked to choose what to set on the right. Below: 校准, the use
          (陀螺仪→鼠标 / 陀螺仪→摇杆 / 陀螺仪→按键 / 甩动触发 / 关闭), when it works
          (always / hold a button / toggle with a button) and that use's settings
  right   target box + shared palettes; greyed out for uses that need no target
Saved into the same profile key as 手柄设置 (gamepad_mapping.controllers.<key>.gyro).
"""

from __future__ import annotations

import math

from PyQt6.QtCore import QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import (QGraphicsOpacityEffect, QHBoxLayout, QLabel, QPushButton, QSlider,
                             QStackedWidget, QVBoxLayout, QWidget)

from core.i18n import get_font
from engine.gyro import ACTIVATION_BUTTONS, GyroOutput, default_gyro, normalize_gyro, tilt_angles
from views.gamepad_mapping_dialog import (SECONDARY_BTN, SLIDER_STYLE, GamepadMappingDialog, short_label)
from views.key_remap_dialog import _CheckToggle, _make_font
from views.ui_components import AMBER_BG, RECESSED_BG, segmented_row, ui_text

USES = (('aim', ('陀螺仪→鼠标', 'Gyro → Mouse')), ('stick', ('陀螺仪→摇杆', 'Gyro → Stick')),
        ('tilt_keys', ('陀螺仪→按键', 'Gyro → Keys')), ('shake', ('甩动触发', 'Shake')),
        ('off', ('关闭', 'Off')))
USE_HINTS = {
    'aim': ('转动手柄移动鼠标指针 —— 模拟的是鼠标，不是手柄摇杆。适合用鼠标瞄准的游戏。',
            'Turn the controller to move the mouse pointer — it acts as a mouse, not a stick.'),
    'stick': ('推动虚拟手柄的摇杆，适合只认手柄的游戏。按倾斜：歪多少推多少，像方向盘；按转动：转多快推多少，停下回中，像转视角。',
              'Pushes a virtual stick for controller-only games. Tilt: lean further, push further (like a wheel). '
              'Turn: turn faster, push further, stop to centre (like looking around).'),
    'tilt_keys': ('倾斜超过设定角度就按住对应按键，回正松开。点上方「输出」里的扇形，在右侧选择按键。',
                  'Tilt past the angle to hold a key, level out to release. Click a sector in Output, pick its key on the right.'),
    'shake': ('用力甩一下手柄触发一次按键或宏。点上方「输出」里的圆，在右侧选择按键。',
              'Shake the controller to trigger a key or macro once. Click the disc in Output, pick it on the right.'),
    'off': ('这个手柄不使用体感。', 'This controller does not use motion.'),
}
ACTIVATIONS = (('always', ('一直生效', 'Always')), ('hold', ('按住时生效', 'While held')),
               ('toggle', ('按一下开关', 'Toggle')))
DIRECTION_NAMES = {'left': ('向左倾', 'Tilt left'), 'right': ('向右倾', 'Tilt right'),
                   'up': ('前端抬起', 'Front up'), 'down': ('前端压低', 'Front down'),
                   'shake': ('甩动', 'Shake')}
SECTOR_NAMES = {'left': ('左倾', 'Left'), 'right': ('右倾', 'Right'), 'up': ('抬起', 'Up'),
                'down': ('压低', 'Down'), 'shake': ('甩动', 'Shake')}
SECTOR_ANGLES = {'right': 0, 'up': 90, 'left': 180, 'down': 270}     # centre of each 90° sector
NEEDS_TARGET = ('tilt_keys', 'shake')


def gyro_source_name(direction) -> str:
    return ui_text('体感 · ', 'Motion · ') + ui_text(*DIRECTION_NAMES[direction])


class _MotionPreview(QWidget):
    """Left box: artificial horizon (roll / pitch from neutral). Right box: the output —
    a dot (mouse / stick), four clickable sectors (keys) or a clickable disc (shake)."""

    target_clicked = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(200)
        self.setMouseTracking(True)
        self.mode = 'off'
        self.output = None          # engine.gyro.GyroOutput
        self.has_motion = False
        self.labels = {}            # direction -> short target label
        self.selected = None        # direction being edited
        self._hover = None
        self._dot = [0.0, 0.0]      # mouse preview: wandering dot, pulled back to the centre

    def set_output(self, mode, output, has_motion):
        self.mode, self.output, self.has_motion = mode, output, has_motion
        if output is not None and mode == 'aim':
            vx, vy = output.mouse
            self._dot[0] = self._dot[0] * 0.92 + vx / 900.0
            self._dot[1] = self._dot[1] * 0.92 + vy / 900.0
        else:
            self._dot = [0.0, 0.0]
        self.update()

    # geometry of the two boxes / the output circle
    def _boxes(self):
        half = (self.width() - 16) / 2
        return QRectF(0, 0, half, self.height()), QRectF(half + 16, 0, half, self.height())

    @staticmethod
    def _circle(box):
        r = min(box.width(), box.height() - 60) / 2 - 6
        return QPointF(box.center().x(), box.top() + 32 + r), r

    def target_at(self, pos):
        if self.mode not in NEEDS_TARGET:
            return None
        c, r = self._circle(self._boxes()[1])
        dx, dy = pos.x() - c.x(), pos.y() - c.y()
        dist = math.hypot(dx, dy)
        if self.mode == 'shake':
            return 'shake' if dist <= r * 0.8 else None
        if dist > r or dist < r * 0.3:
            return None
        angle = math.degrees(math.atan2(-dy, dx)) % 360
        return min(SECTOR_ANGLES, key=lambda d: abs((angle - SECTOR_ANGLES[d] + 180) % 360 - 180))

    def mouseMoveEvent(self, event):
        target = self.target_at(event.position())
        if target != self._hover:
            self._hover = target
            self.setCursor(Qt.CursorShape.PointingHandCursor if target else Qt.CursorShape.ArrowCursor)
            self.update()

    def leaveEvent(self, event):
        self._hover = None
        self.update()

    def mousePressEvent(self, event):
        target = self.target_at(event.position())
        if target and event.button() == Qt.MouseButton.LeftButton:
            self.target_clicked.emit(target)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        fn = get_font()
        boxes = self._boxes()
        for box, title in zip(boxes, (ui_text('手柄姿态', 'Pose'), ui_text('输出', 'Output'))):
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(RECESSED_BG))
            p.drawRoundedRect(box, 8, 8)
            p.setPen(QColor('#9A9A9A'))
            p.setFont(_make_font(fn, 12, bold=True))
            p.drawText(box.adjusted(12, 8, -12, 0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop, title)
        out = self.output
        if self.has_motion and out is not None:
            self._paint_pose(p, boxes[0], out, fn)
        else:
            p.setPen(QColor('#777'))
            p.setFont(_make_font(fn, 12))
            p.drawText(boxes[0].adjusted(16, 30, -16, -10), Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
                       ui_text('接入带陀螺仪的手柄（PS5 / PS4 / Switch Pro）后这里会实时显示',
                               'Connect a controller with a gyro (PS5 / PS4 / Switch Pro) to see it live'))
        self._paint_output(p, boxes[1], out or GyroOutput(), fn)

    def _paint_pose(self, p, box, out, fn):
        roll, pitch = out.tilt
        c, r = self._circle(box)
        p.save()
        p.translate(c)
        p.setPen(QPen(QColor('#555'), 2))
        p.setBrush(QColor('#1A1A1A'))
        p.drawEllipse(QPointF(0, 0), r, r)
        p.rotate(roll)                      # 右侧压低 → 地平线向右下
        shift = max(-r, min(r, pitch / 45.0 * r))
        p.setPen(QPen(QColor(AMBER_BG), 3))
        p.drawLine(QPointF(-r * 0.8, shift), QPointF(r * 0.8, shift))
        p.restore()
        p.setPen(QPen(QColor('#DDD'), 2))
        p.drawLine(QPointF(c.x() - 18, c.y()), QPointF(c.x() + 18, c.y()))
        pitch_v, yaw_v, _roll_v = out.rate
        p.setPen(QColor('#CCC'))
        p.setFont(_make_font(fn, 12))
        p.drawText(QRectF(box.left(), box.bottom() - 26, box.width(), 20), Qt.AlignmentFlag.AlignCenter,
                   ui_text(f'左右倾 {roll:+.0f}°   前后倾 {pitch:+.0f}°   转动 {math.hypot(pitch_v, yaw_v):.0f}°/s',
                           f'Roll {roll:+.0f}°   Pitch {pitch:+.0f}°   Turn {math.hypot(pitch_v, yaw_v):.0f}°/s'))

    def _paint_output(self, p, box, out, fn):
        c, r = self._circle(box)
        label = ''
        if self.has_motion and not out.active and self.mode != 'off':
            label = ui_text('未生效（按住 / 切换生效键）', 'Inactive (hold / toggle the button)')
        if self.mode == 'tilt_keys':
            self._paint_sectors(p, c, r, out, fn)
            label = label or ui_text('点扇形设置按键', 'Click a sector to set its key')
        elif self.mode == 'shake':
            self._paint_disc(p, c, r * 0.8, 'shake', 'shake' in out.directions, fn)
            label = label or ui_text('点圆设置按键', 'Click the disc to set its key')
        else:
            p.setPen(QPen(QColor('#555'), 2))
            p.setBrush(QColor('#1A1A1A'))
            p.drawEllipse(c, r, r)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(AMBER_BG))
            if self.mode == 'aim':
                x, y = max(-1, min(1, self._dot[0])), max(-1, min(1, self._dot[1]))
                p.drawEllipse(QPointF(c.x() + x * r, c.y() + y * r), 9, 9)
                vx, vy = out.mouse
                label = label or ui_text(f'鼠标指针 {math.hypot(vx, vy):.0f} px/s',
                                         f'Pointer {math.hypot(vx, vy):.0f} px/s')
            elif self.mode == 'stick':
                x, y = out.stick[1] if out.stick else (0.0, 0.0)
                p.drawEllipse(QPointF(c.x() + x * r * 0.85, c.y() - y * r * 0.85), 14, 14)
                side = out.stick[0] if out.stick else 'R'
                name = ui_text('右摇杆', 'Right stick') if side == 'R' else ui_text('左摇杆', 'Left stick')
                label = label or f'{name} {x:+.2f}, {y:+.2f}'
        p.setPen(QColor('#CCC'))
        p.setFont(_make_font(fn, 12))
        p.drawText(QRectF(box.left(), box.bottom() - 26, box.width(), 20), Qt.AlignmentFlag.AlignCenter, label)

    def _target_text(self, direction):
        action = self.labels.get(direction, '')
        return ('→ ' + action) if action else ui_text('未设置', 'Not set')

    def _paint_sectors(self, p, c, r, out, fn):
        inner = r * 0.3
        for direction, centre in SECTOR_ANGLES.items():
            path = QPainterPath()
            outer_rect = QRectF(c.x() - r, c.y() - r, r * 2, r * 2)
            inner_rect = QRectF(c.x() - inner, c.y() - inner, inner * 2, inner * 2)
            start, span = centre - 43, 86                       # 4° gap between sectors
            path.arcMoveTo(outer_rect, start)
            path.arcTo(outer_rect, start, span)
            path.arcTo(inner_rect, start + span, -span)
            path.closeSubpath()
            lit = direction in out.directions
            selected = direction == self.selected
            fill = QColor(AMBER_BG) if lit else QColor('#383838' if direction == self._hover else '#2A2A2A')
            # 选中: 琥珀描边; 选中且正亮着 (底色已是琥珀) 改白描边
            p.setPen(QPen(QColor('#FFFFFF' if lit else AMBER_BG), 3) if selected else Qt.PenStyle.NoPen)
            p.setBrush(fill)
            p.drawPath(path)
            mid = (r + inner) / 2
            a = math.radians(centre)
            tx, ty = c.x() + math.cos(a) * mid, c.y() - math.sin(a) * mid
            text_color = QColor('#111') if lit else QColor('#EEE')
            p.setPen(text_color)
            p.setFont(_make_font(fn, 13, bold=True))
            p.drawText(QRectF(tx - 60, ty - 20, 120, 20), Qt.AlignmentFlag.AlignCenter, ui_text(*SECTOR_NAMES[direction]))
            p.setPen(QColor('#3B2A05') if lit else (QColor(AMBER_BG) if self.labels.get(direction) else QColor('#888')))
            p.setFont(_make_font(fn, 12, bold=bool(self.labels.get(direction))))
            p.drawText(QRectF(tx - 60, ty, 120, 20), Qt.AlignmentFlag.AlignCenter, self._target_text(direction))

    def _paint_disc(self, p, c, r, direction, lit, fn):
        selected = direction == self.selected
        p.setPen(QPen(QColor('#FFFFFF' if lit else AMBER_BG), 3) if selected else Qt.PenStyle.NoPen)
        p.setBrush(QColor(AMBER_BG) if lit else QColor('#383838' if self._hover == direction else '#2A2A2A'))
        p.drawEllipse(c, r, r)
        p.setPen(QColor('#111') if lit else QColor('#EEE'))
        p.setFont(_make_font(fn, 15, bold=True))
        p.drawText(QRectF(c.x() - r, c.y() - 26, r * 2, 24), Qt.AlignmentFlag.AlignCenter, ui_text(*SECTOR_NAMES[direction]))
        p.setPen(QColor('#3B2A05') if lit else (QColor(AMBER_BG) if self.labels.get(direction) else QColor('#888')))
        p.setFont(_make_font(fn, 13, bold=bool(self.labels.get(direction))))
        p.drawText(QRectF(c.x() - r, c.y() + 2, r * 2, 24), Qt.AlignmentFlag.AlignCenter, self._target_text(direction))


class GyroSettingsDialog(GamepadMappingDialog):
    TITLE = ('陀螺仪设置', 'Gyro Settings')
    GUIDANCE = ('① 选带陀螺仪的手柄 → ② 选用法和生效方式 → ③ 需要时点输出图选按键 → ④ 保存',
                '1 Pick a controller with a gyro → 2 Choose the use and when it works → 3 Click Output to set keys → 4 Save')

    def __init__(self, *args, **kwargs):
        self._calibrating = []
        self._cal_until = 0
        self._motion_on = set()
        super().__init__(*args, **kwargs)
        self._restore_btn.hide()        # 恢复手柄只在手柄设置里

    # ── layout ──
    def _build_left(self, fn):
        panel = QWidget()
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(12)
        self._preview = _MotionPreview()
        self._preview.target_clicked.connect(lambda d: self._select_source(('gyro', d)))
        lay.addWidget(self._preview, 1)       # 预览吃掉剩余高度, 其余各行都是固定高
        cal_row = QHBoxLayout()
        self._cal_hint = QLabel(ui_text('把手柄平放静止，点「校准」消除漂移并设定水平姿态；运行中静止片刻也会自动校准。',
                                        'Lay the controller flat and still, then Calibrate to remove drift and set level; '
                                        'it also recalibrates whenever held still while running.'))
        self._cal_hint.setWordWrap(True)
        self._cal_hint.setFont(_make_font(fn, 12))
        self._cal_hint.setStyleSheet('color: #999; background: transparent;')
        cal_row.addWidget(self._cal_hint, 1)
        self._cal_btn = QPushButton(ui_text('校准', 'Calibrate'))
        self._cal_btn.setStyleSheet(SECONDARY_BTN)
        self._cal_btn.setFixedHeight(36)
        self._cal_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._cal_btn.clicked.connect(self._start_calibration)
        cal_row.addWidget(self._cal_btn)
        lay.addLayout(cal_row)
        lay.addWidget(self._divider(vertical=False))

        use_row = QHBoxLayout()
        self._use_btns = {}
        for key, (zh, en) in USES:
            button = QPushButton(ui_text(zh, en))
            button.setFixedHeight(34)
            button.clicked.connect(lambda _, k=key: self._set_gyro('mode', k))
            use_row.addWidget(button)
            self._use_btns[key] = button
        self._use_seg = segmented_row(use_row, self._use_btns)
        lay.addLayout(use_row)
        self._use_hint = QLabel('')
        self._use_hint.setWordWrap(True)
        self._use_hint.setFixedHeight(36)
        self._use_hint.setFont(_make_font(fn, 12))
        self._use_hint.setStyleSheet('color: #AAA; background: transparent;')
        lay.addWidget(self._use_hint)

        act_row = QHBoxLayout()
        act_row.setContentsMargins(0, 0, 0, 0)
        act_row.setSpacing(10)
        act_lbl = QLabel(ui_text('生效方式', 'Works'))
        act_lbl.setFont(_make_font(fn, 13, bold=True))
        act_lbl.setStyleSheet('color: #CCC; background: transparent;')
        act_lbl.setFixedWidth(80)
        act_row.addWidget(act_lbl)
        act_inner = QHBoxLayout()
        self._act_btns = {}
        for key, (zh, en) in ACTIVATIONS:
            button = QPushButton(ui_text(zh, en))
            button.setFixedHeight(32)
            button.clicked.connect(lambda _, k=key: self._set_gyro('activation', k))
            act_inner.addWidget(button)
            self._act_btns[key] = button
        self._act_seg = segmented_row(act_inner, self._act_btns)
        self._act_seg.setFixedWidth(330)
        act_row.addLayout(act_inner)
        btn_inner = QHBoxLayout()
        self._btn_btns = {}
        for label in ACTIVATION_BUTTONS[:6]:
            button = QPushButton(label)
            button.setFixedHeight(32)
            button.clicked.connect(lambda _, k=label: self._set_gyro('button', k))
            btn_inner.addWidget(button)
            self._btn_btns[label] = button
        self._btn_seg = segmented_row(btn_inner, self._btn_btns)
        self._btn_seg.setToolTip(ui_text('生效键只用来开关体感，不再转发给游戏', 'The button only switches motion on/off'))
        act_row.addLayout(btn_inner)
        act_row.addStretch()
        self._act_box = QWidget()
        self._act_box.setFixedHeight(36)
        self._act_box.setLayout(act_row)
        lay.addWidget(self._act_box)

        # settings of the use — one page per use (stick: tilt / turn)
        self._settings = QStackedWidget()
        self._settings.setFixedHeight(80)
        self._sliders = {}
        self._axis_segs, self._side_segs, self._by_segs, self._inverts = [], [], [], []
        self._pages = {}
        self._add_page('aim', fn, [('sensitivity', ui_text('灵敏度', 'Speed'), 1, 100, ''),
                                   ('deadzone', ui_text('防抖', 'Steady'), 0, 30, '°/s'),
                                   ('smoothing', ui_text('平滑', 'Smooth'), 0, 100, '')],
                       axis=True, invert=True)
        self._add_page('stick_tilt', fn, [('angle', ui_text('满偏角度', 'Full tilt'), 10, 60, '°'),
                                          ('deadzone', ui_text('死区', 'Deadzone'), 0, 30, '°')],
                       stick=True, invert=True)
        self._add_page('stick_turn', fn, [('sensitivity', ui_text('灵敏度', 'Speed'), 1, 100, ''),
                                          ('deadzone', ui_text('防抖', 'Steady'), 0, 30, '°/s'),
                                          ('smoothing', ui_text('平滑', 'Smooth'), 0, 100, '')],
                       stick=True, axis=True, invert=True)
        self._add_page('tilt_keys', fn, [('angle', ui_text('触发角度', 'Tilt angle'), 10, 60, '°')], invert=True)
        self._add_page('shake', fn, [('sensitivity', ui_text('灵敏度', 'Sensitivity'), 1, 100, '')])
        self._add_page('off', fn, [])
        lay.addWidget(self._settings)
        lay.addWidget(self._divider(vertical=False))
        bottom = QHBoxLayout()
        bottom.addStretch()
        clear = QPushButton(ui_text('清除此手柄的体感设置', 'Reset motion for this controller'))
        clear.setStyleSheet(SECONDARY_BTN)
        clear.setFixedHeight(36)
        clear.setCursor(Qt.CursorShape.PointingHandCursor)
        clear.clicked.connect(self._reset_slot)
        bottom.addWidget(clear)
        lay.addLayout(bottom)
        self._restore_status = QLabel('')
        self._restore_status.hide()
        return panel

    def _seg(self, options, key, width):
        inner = QHBoxLayout()
        buttons = {}
        for value, (zh, en) in options:
            button = QPushButton(ui_text(zh, en))
            button.setFixedHeight(30)
            button.clicked.connect(lambda _, v=value: self._set_gyro(key, v))
            inner.addWidget(button)
            buttons[value] = button
        seg = segmented_row(inner, buttons)
        seg.setFixedWidth(width)
        return inner, seg

    def _add_page(self, name, fn, sliders, axis=False, stick=False, invert=False):
        page = QWidget()
        col = QVBoxLayout(page)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(8)
        if stick:                          # 摇杆: 先选方式 / 输出到哪个摇杆
            top = QHBoxLayout()
            top.setSpacing(12)
            inner, seg = self._seg((('tilt', ('按倾斜', 'By tilt')), ('turn', ('按转动', 'By turning'))), 'stick_by', 200)
            top.addLayout(inner)
            self._by_segs.append(seg)
            inner, seg = self._seg((('L', ('输出到左摇杆', 'Left stick')), ('R', ('输出到右摇杆', 'Right stick'))),
                                   'stick', 260)
            top.addLayout(inner)
            self._side_segs.append(seg)
            col.addLayout(top)
        row = QHBoxLayout()
        row.setSpacing(10)
        for key, label_text, low, high, unit in sliders:
            label = QLabel('')
            label.setFixedWidth(104)
            label.setFont(_make_font(fn, 12))
            label.setStyleSheet('color: #AAA; background: transparent;')
            row.addWidget(label)
            slider = QSlider(Qt.Orientation.Horizontal)
            slider.setRange(low, high)
            slider.setStyleSheet(SLIDER_STYLE)
            slider.valueChanged.connect(lambda v, k=key: self._set_gyro(k, v))
            row.addWidget(slider, 1)
            self._sliders.setdefault(key, []).append((slider, label, label_text, unit))
        if sliders:
            col.addLayout(row)
        extra = QHBoxLayout()
        extra.setSpacing(10)
        if axis and not stick:
            axis_lbl = QLabel(ui_text('水平方向用', 'Horizontal from'))
            axis_lbl.setStyleSheet('color: #AAA; background: transparent;')
            extra.addWidget(axis_lbl)
        if axis:
            inner, seg = self._seg((('yaw', ('左右转动', 'Turn')), ('roll', ('左右倾斜', 'Lean'))), 'axis', 200)
            extra.addLayout(inner)
            self._axis_segs.append(seg)
        if invert:
            box = _CheckToggle(ui_text('上下反转', 'Invert up/down'), get_font(), False)
            box._lbl.setFont(_make_font(get_font(), 12))
            box._lbl.setStyleSheet('color: #CCC; background: transparent;')
            box.toggled = lambda b=box: self._set_gyro('invert_y', b.isChecked())
            extra.addWidget(box)
            self._inverts.append(box)
        extra.addStretch()
        if stick:
            top.addLayout(extra)             # 摇杆页: 方式 / 输出到 / 水平方向 / 反转 同一行, 下一行是滑块
        elif axis or invert:
            col.addLayout(extra)
        col.addStretch()
        self._pages[name] = self._settings.addWidget(page)

    # ── model ──
    def _gyro(self, create=False) -> dict:
        cfg = self._controller(create=create)
        if 'gyro' not in cfg:
            cfg['gyro'] = default_gyro()
        return cfg['gyro']

    def _set_gyro(self, key, value):
        gyro = self._gyro()
        if gyro.get(key) == value:
            return
        gyro = self._gyro(create=True)
        gyro[key] = value
        gyro['configured'] = True
        if key == 'mode':
            # 进入要选按键的用法时直接选中第一个, 右侧马上就能设置
            self._source = ('gyro', 'shake' if value == 'shake' else 'left') if value in NEEDS_TARGET else None
        self._refresh()

    def _get_action(self, source) -> str:
        return self._gyro()['actions'].get(source[1], '') if source else ''

    def _set_action(self, source, action):
        actions = self._gyro(create=True)['actions']
        if action:
            actions[source[1]] = action
        else:
            actions.pop(source[1], None)
        self._refresh()

    def _reset_slot(self):
        self._controller(create=True)['gyro'] = dict(default_gyro(), configured=True)
        self._source = None
        self._refresh()

    def _card_enabled(self, slot, key) -> bool:
        info = self._reader.info(key) if (key and self._reader is not None) else None
        return bool(info and info.has_gyro)

    def _initial_slot(self) -> str:
        for position in sorted(self._board.slots):
            if self._card_enabled(str(position), self._board.slots[position]):
                return str(position)
        return '1'

    def _select_slot(self, slot):
        if self._slot is not None and not self._card_enabled(slot, self._card_key(slot)):
            return
        super()._select_slot(slot)
        if self._card_enabled(slot, self._card_key(slot)):
            # 在这里看到的就是保存后的效果: 默认「陀螺仪→鼠标」, 保存即生效
            gyro = self._gyro(create=True)
            if not gyro.get('configured'):
                gyro['configured'] = True
                self._refresh()

    # ── interaction ──
    def _select_source(self, source):
        gyro = self._gyro() if self._slot else default_gyro()
        mode = gyro['mode']
        if source is not None and (mode not in NEEDS_TARGET or (mode == 'shake') != (source[1] == 'shake')):
            source = None
        if source is None and mode in NEEDS_TARGET:
            source = ('gyro', 'shake' if mode == 'shake' else 'left')
        self._source = source
        self._preview.selected = source[1] if source else None
        self._preview.update()
        self._target.set_value(self._get_action(source) if source else '')
        self._target.setEnabled(source is not None)
        self._source_lbl.setText(gyro_source_name(source[1]) if source else
                                 ui_text('这个用法不需要选择按键', 'This use needs no target'))

    def _set_right_enabled(self, enabled: bool):
        panel = getattr(self, '_right_panel', None)
        if panel is None:
            return
        panel.setEnabled(enabled)
        if enabled:
            panel.setGraphicsEffect(None)
        elif panel.graphicsEffect() is None:
            fade = QGraphicsOpacityEffect(panel)
            fade.setOpacity(0.35)           # 整块置灰: 这个用法不需要选按键
            panel.setGraphicsEffect(fade)

    def _refresh(self):
        gyro = normalize_gyro(self._gyro())
        from engine.gamepad_mapper import GamepadMapper
        cfg = dict(self._controller(), gyro=gyro)
        previous = self._mapper
        self._mapper = GamepadMapper({'enabled': True, 'controllers': {self._cfg_key(): cfg}})
        if previous is not None:                      # keep the learned bias / calibration
            old = previous._gyro.get(self._cfg_key())
            if old is not None:
                self._mapper._gyro[self._cfg_key()] = old
        mode = gyro['mode']
        self._use_seg.set_selected(mode)
        self._use_hint.setText(ui_text(*USE_HINTS[mode]))
        self._act_box.setVisible(mode != 'off')
        self._act_seg.set_selected(gyro['activation'])
        self._btn_seg.set_selected(gyro['button'] if gyro['button'] in self._btn_btns else 'LB')
        self._btn_seg.setEnabled(gyro['activation'] != 'always')
        page = 'stick_' + gyro['stick_by'] if mode == 'stick' else mode
        self._settings.setCurrentIndex(self._pages[page])
        for key, entries in self._sliders.items():
            for slider, label, name, unit in entries:
                slider.blockSignals(True)
                slider.setValue(int(gyro[key]))
                slider.blockSignals(False)
                label.setText(f'{name} {gyro[key]}{unit}')
        for seg in self._axis_segs:
            seg.set_selected(gyro['axis'])
        for seg in self._side_segs:
            seg.set_selected(gyro['stick'])
        for seg in self._by_segs:
            seg.set_selected(gyro['stick_by'])
        for box in self._inverts:
            box.setChecked(gyro['invert_y'])
        self._preview.labels = {d: short_label(a) for d, a in gyro['actions'].items()}
        self._preview.mode = mode
        self._set_right_enabled(mode in NEEDS_TARGET)
        self._select_source(self._source)
        self._refresh_tabs()

    def _refresh_tabs(self):
        super()._refresh_tabs()
        for card in self._slot_btns.values():
            card.disabled_text = ui_text('无陀螺仪', 'No gyro') if card.connected else \
                ui_text('未检测到手柄', 'No controller detected')
            card.update()

    # ── live ──
    def _show_live(self, key, state):
        motion = None
        if key and self._reader is not None:
            if key not in self._motion_on and self._reader.set_motion(key, True):
                self._motion_on.add(key)
            motion = self._reader.motion(key)
        if self._cal_until and motion is not None:
            self._calibrating.append(motion)
        gyro = self._gyro() if self._slot else default_gyro()
        output = None
        if self._mapper is not None and state is not None and motion is not None:
            out = self._mapper.update({self._cfg_key(): state}, {self._cfg_key(): motion})
            output = out.gyro.get(self._cfg_key())
            if output is None:                       # 关闭: 仍显示姿态
                output = GyroOutput(rate=tuple(math.degrees(v) for v in motion[0]), tilt=tilt_angles(motion[1]))
        self._preview.set_output(gyro['mode'], output, motion is not None)

    def _start_calibration(self):
        self._calibrating = []
        self._cal_until = 1
        self._cal_btn.setEnabled(False)
        self._cal_btn.setText(ui_text('校准中…', 'Calibrating…'))
        QTimer.singleShot(1000, self._finish_calibration)

    def _finish_calibration(self):
        samples, self._calibrating, self._cal_until = self._calibrating, [], 0
        self._cal_btn.setEnabled(True)
        self._cal_btn.setText(ui_text('校准', 'Calibrate'))
        if not samples or self._mapper is None:
            return
        processor = self._mapper.gyro_processor(self._cfg_key())
        processor.calibrate([g for g, _a in samples], samples[-1][1])
        self._cal_hint.setText(ui_text('已校准。', 'Calibrated.'))

    def _release_motion(self):
        for key in self._motion_on:
            try:
                self._reader.set_motion(key, False)
            except Exception:
                pass
        self._motion_on.clear()

    def _on_save(self):
        self._release_motion()
        super()._on_save()

    def reject(self):
        self._release_motion()
        super().reject()
