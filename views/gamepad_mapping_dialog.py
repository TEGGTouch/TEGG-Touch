"""
TEGG Touch - views/gamepad_mapping_dialog.py
「手柄设置」: per-profile Gamepad Assist mapping, one controller at a time.

Layout (2026-11-26):
  row 1   title
  row 2   controller cards, full width: at least 4, at most 6 (core.pads.SlotBoard),
          empty positions show 未接入. Each card: connected / not connected, model +
          wired / wireless / battery, 已设置 tag, and an amber outline plus "正在操作"
          while that controller is being used — to tell pads apart
  left    live controller diagram — click a stick direction or a button to select it.
          Under it, each stick's settings sit under its own side (mode pass / 8-way /
          4-way / off, output stick or deadzone); the bottom row holds the
          controller-level options (unmapped inputs forward / disable, reset).
  right   what the selected direction / button becomes: target box + palette
          (gamepad buttons, keyboard, mouse, macros).
Left = how this controller works, right = what the selected input does.
Controllers are read through core.pads (bundled SDL3: Xbox / PlayStation / Switch /
generic; XInput as fallback). Our own virtual pad is recognised by key and never listed.
Settings are saved under the card position (手柄 1..6), never a device id, so profiles
can be shared. On save, controllers on configured cards are bound to their card on this
PC (core.pad_bindings) and come back to it after being re-plugged into another port.
Physical controllers are not hidden here (edit mode); the diagram reads them live.
"""

from __future__ import annotations

import copy

from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import (QDialog, QFrame, QHBoxLayout, QLabel, QPushButton, QSlider,
                             QStackedWidget, QVBoxLayout, QWidget)

from core import pads
from core.constants import GP_KEY_PREFIX, GP_KEY_TO_LABEL
from core.i18n import get_font, t
from engine.gamepad_mapper import GamepadMapper, default_controller, normalize_config
from views.button_editor_dialog import C_CAT_LABEL, C_GRAY, C_GRAY_H, C_PM_BG, TagInput
from views.controller_diagram import ControllerDiagram
from views.key_remap_dialog import KeyRemapDialog, _CheckToggle, _make_font
from views.ui_components import AMBER_BG, AMBER_HOVER, AMBER_TEXT, RECESSED_BG, segmented_row, ui_text


# 按钮: 与「取消 / 保存」同一套 —— 次要实心灰无边框, 主操作琥珀实心, 均圆角 6
SECONDARY_BTN = (f"QPushButton {{ background: {C_GRAY}; color: #E0E0E0; border: none; border-radius: 6px; padding: 0 16px; }} "
                 f"QPushButton:hover {{ background: {C_GRAY_H}; }} "
                 f"QPushButton:disabled {{ color: #777; }}")
PRIMARY_BTN = (f"QPushButton {{ background: {AMBER_BG}; color: {AMBER_TEXT}; border: none; border-radius: 6px; }} "
               f"QPushButton:hover {{ background: {AMBER_HOVER}; }} "
               f"QPushButton:disabled {{ background: {C_GRAY}; color: #777; }}")

# 滑块: 与工具栏透明度 / 缩放滑块同款 (琥珀进度 + 浅灰圆点)
SLIDER_STYLE = (f"QSlider::groove:horizontal {{ background: {RECESSED_BG}; height: 6px; border-radius: 3px; }} "
                f"QSlider::sub-page:horizontal {{ background: {AMBER_BG}; border-radius: 3px; }} "
                f"QSlider::add-page:horizontal {{ background: {RECESSED_BG}; border-radius: 3px; }} "
                f"QSlider::handle:horizontal {{ background: #DDD; border: none; width: 16px; height: 16px; "
                f"margin: -5px 0; border-radius: 8px; }}")

STICK_NAMES = {'left_stick': ('左摇杆', 'Left stick'), 'right_stick': ('右摇杆', 'Right stick')}
DIRECTION_NAMES = {
    'up': ('上', 'Up'), 'up_right': ('右上', 'Up-right'), 'right': ('右', 'Right'),
    'down_right': ('右下', 'Down-right'), 'down': ('下', 'Down'), 'down_left': ('左下', 'Down-left'),
    'left': ('左', 'Left'), 'up_left': ('左上', 'Up-left'),
}
MODES = (('pass', ('直通', 'Pass')), ('dir8', ('8 方向', '8-way')),
         ('dir4', ('4 方向', '4-way')), ('mouse', ('鼠标指针', 'Mouse')), ('off', ('关闭', 'Off')))


def short_label(action: str) -> str:
    """Compact text for the diagram: 'gp:LB+gp:A' -> 'LB+', 'xmacro:Combo' -> 'Combo'."""
    parts = [p.strip() for p in action.split('+') if p.strip()]
    if not parts:
        return ''
    first = parts[0]
    if first.startswith(GP_KEY_PREFIX):
        key = first[len(GP_KEY_PREFIX):]
        first = {'D-Up': '↑', 'D-Down': '↓', 'D-Left': '←', 'D-Right': '→'}.get(key, key)
    elif ':' in first:
        first = first.split(':', 1)[1]
    return first + ('+' if len(parts) > 1 else '')


def source_name(source) -> str:
    kind, value = source
    if kind == 'button':
        return ui_text('按键 ', 'Button ') + GP_KEY_TO_LABEL.get(value, value)
    stick = ui_text(*STICK_NAMES[kind])
    return stick if value is None else f"{stick} · {ui_text(*DIRECTION_NAMES[value])}"


class _SlotCard(QPushButton):
    """One controller slot: big, readable connection state + model, activity highlight."""

    def __init__(self, slot: str, parent=None):
        super().__init__(parent)
        self.slot = slot
        self.connected = False
        self.active = False
        self.configured = False
        self.selected = False
        self.model = ''
        self.extra = ''
        self.disabled_text = ui_text('不可用', 'Unavailable')
        self.setFixedHeight(68)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self.setStyleSheet('QPushButton { background: transparent; border: none; }')

    def set_state(self, **kw):
        for key, value in kw.items():
            setattr(self, key, value)
        self.update()

    def paintEvent(self, event):
        from PyQt6.QtCore import QRectF
        from PyQt6.QtGui import QColor, QPainter, QPen
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(1.5, 1.5, -1.5, -1.5)
        enabled = self.isEnabled()
        if self.selected:
            bg, title, sub = QColor(AMBER_BG), QColor('#111111'), QColor('#3B2A05')
        elif not enabled:
            bg, title, sub = QColor('#1C1C1C'), QColor('#555555'), QColor('#444444')
        else:
            bg = QColor('#2A2A2A' if self.underMouse() else RECESSED_BG)   # 凹槽底色, 和弹窗背景区分开
            title, sub = QColor('#EEEEEE'), QColor('#9A9A9A')
        p.setBrush(bg)
        if self.active and enabled:
            p.setPen(QPen(QColor('#FFFFFF' if self.selected else AMBER_BG), 3))
        else:
            p.setPen(Qt.PenStyle.NoPen)
        p.drawRoundedRect(rect, 8, 8)
        fn = get_font()
        x0, w = rect.left() + 14, rect.width() - 28
        # row 1: name + connection state
        p.setFont(_make_font(fn, 15, bold=True))
        p.setPen(title)
        p.drawText(QRectF(x0, rect.top() + 8, w, 24), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                   ui_text(f'手柄 {self.slot}', f'Controller {self.slot}'))
        if enabled or self.connected:
            on = self.connected
            dot = QColor(('#166534' if self.selected else '#22C55E') if on else ('#6B5A2E' if self.selected else '#666666'))
            label = ui_text('已接入', 'Connected') if on else ui_text('未接入', 'Not connected')
            p.setFont(_make_font(fn, 13, bold=True))
            text_w = p.fontMetrics().horizontalAdvance(label)
            right = rect.right() - 14
            p.setPen(title if on else sub)
            p.drawText(QRectF(right - text_w, rect.top() + 8, text_w, 24),
                       Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, label)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(dot)
            p.drawEllipse(QRectF(right - text_w - 16, rect.top() + 15, 10, 10))
        # row 2: model / activity + configured tag
        p.setFont(_make_font(fn, 12, bold=self.active))
        if not enabled:
            line = self.disabled_text
        elif self.active:
            p.setPen(QColor('#111111') if self.selected else QColor(AMBER_BG))
            line = ui_text('● 正在操作', '● In use')
        elif self.connected:
            line = self.model + (f'  ·  {self.extra}' if self.extra else '')
        else:
            line = ui_text('未检测到手柄', 'No controller detected')
        if not (self.active and enabled):
            p.setPen(sub)
        tag = ui_text('已设置', 'Set up') if self.configured and enabled else ''
        tag_w = p.fontMetrics().horizontalAdvance(tag) + 8 if tag else 0
        p.drawText(QRectF(x0, rect.top() + 36, w - tag_w, 22), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                   p.fontMetrics().elidedText(line, Qt.TextElideMode.ElideRight, int(w - tag_w)))
        if tag:
            p.setPen(title)
            p.drawText(QRectF(x0, rect.top() + 36, w, 22), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, tag)


class GamepadMappingDialog(QDialog):
    saved = pyqtSignal(dict)

    TITLE = ('手柄设置', 'Gamepad Settings')
    GUIDANCE = ('① 选手柄 → ② 点摇杆方向或按键 → ③ 在右侧选择目标 → ④ 保存',
                '1 Pick a controller → 2 Click a stick direction or button → 3 Pick a target → 4 Save')

    WIN_W, WIN_H = 1360, 880   # 完整手柄 (缩放 0.66) 正好放下
    RIGHT_W = 460

    # The target palettes are shared with the key-remap dialog.
    _scroll_area = KeyRemapDialog._scroll_area
    _build_key_palette = KeyRemapDialog._build_key_palette
    _build_gp_palette = KeyRemapDialog._build_gp_palette
    _on_gp_clicked = KeyRemapDialog._on_gp_clicked
    _build_mouse_palette = KeyRemapDialog._build_mouse_palette
    _on_mouse_clicked = KeyRemapDialog._on_mouse_clicked

    def __init__(self, mapping=None, parent=None, xmacros=None, virtual_key=None, live=True, reader=None):
        super().__init__(parent)
        self._cfg = copy.deepcopy(normalize_config(mapping))
        self._macros = list(xmacros or [])
        self._virtual_key = virtual_key            # device key of our own virtual pad (never listed)
        self._reader = reader or (pads.reader() if live else None)
        self._board = pads.SlotBoard()
        self._last_states = {}                     # device key -> PadState
        self._slot = None                          # selected card position '1'..'6'
        self._source = None
        self._flash = {}
        self._mapper = None
        self._drag_pos = None
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
                            | Qt.WindowType.Tool)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFixedSize(self.WIN_W, self.WIN_H)
        self._init_ui()
        from views.ui_components import finish_dialog
        finish_dialog(self, (self.WIN_W, self.WIN_H), actions=[self._restore_btn, self._save_btn],
                      columns=True, guidance=self.GUIDANCE)
        # 底栏: 左侧仍是步骤引导; 启用开关 + 说明 (两行) 放在右侧, 紧挨恢复手柄 / 保存
        footer = getattr(self, '_ui_footer', None)
        if footer is not None and footer.layout() is not None:
            index = footer.layout().indexOf(self._restore_btn)
            footer.layout().insertWidget(index, self._enable_box)
            footer.layout().insertSpacing(index + 1, 12)
        if live:
            self._poll()
        self._select_slot(self._initial_slot())
        self._timer = QTimer(self)
        self._timer.setInterval(33)
        self._timer.timeout.connect(self._poll)
        if live:
            self._timer.start()

    # ── layout ──
    def _init_ui(self):
        fn = get_font()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        container = QFrame()
        container.setObjectName('gpmap_container')
        container.setStyleSheet(f"QFrame#gpmap_container {{ background: {C_PM_BG}; border-radius: 6px; border: 1px solid #444; }}")
        outer.addWidget(container)
        root = QVBoxLayout(container)
        root.setContentsMargins(20, 20, 20, 20)
        root.setSpacing(12)
        title_row = QHBoxLayout()
        title = QLabel(ui_text(*self.TITLE))
        title.setFont(_make_font(fn, 18, bold=True))
        title.setStyleSheet('color: white; background: transparent;')
        title_row.addWidget(title)
        title_row.addSpacing(16)
        # 超过 6 个手柄时的提示放在标题行, 出现 / 消失都不挤动下面的布局
        self._overflow_lbl = QLabel()
        self._overflow_lbl.setFont(_make_font(fn, 13))
        self._overflow_lbl.setObjectName('gpmap_overflow')
        self._overflow_lbl.setStyleSheet(f'QLabel#gpmap_overflow {{ color: {AMBER_BG}; background: transparent; '
                                         f'font-size: 13px; font-weight: normal; }}')
        self._overflow_lbl.hide()
        title_row.addWidget(self._overflow_lbl)
        title_row.addStretch()
        close = QPushButton('✕')
        close.setFixedSize(40, 40)
        close.clicked.connect(self.reject)
        title_row.addWidget(close)
        root.addLayout(title_row)

        # enable switch + explanation: two lines, moved into the footer by __init__
        self._enable_box = QWidget()
        enable_col = QVBoxLayout(self._enable_box)
        enable_col.setContentsMargins(0, 0, 0, 0)
        enable_col.setSpacing(0)
        self._enable = _CheckToggle(ui_text('本方案启用手柄辅助输入', 'Use Gamepad Assist in this profile'),
                                    fn, self._cfg['enabled'])
        self._enable.toggled = self._on_enable_toggled
        self._enable._box.setFixedSize(18, 18)
        self._enable._lbl.setFont(_make_font(fn, 14, bold=True))
        self._enable._update_style()
        enable_col.addWidget(self._enable)
        note = QLabel(ui_text('运行时真手柄会对游戏隐藏，由蛋挞转成虚拟手柄输出；退出运行即恢复。',
                              'While running, physical controllers are hidden from games and TEGG Touch '
                              'outputs one virtual controller; they return when you stop.'))
        note.setFont(_make_font(fn, 11))
        note.setStyleSheet('color: #999; background: transparent;')
        note.setContentsMargins(26, 0, 0, 0)
        enable_col.addWidget(note)

        # row 2: controller cards, full width — 4 by default, up to 6 (equal widths)
        card_row = QHBoxLayout()
        card_row.setSpacing(10)
        self._slot_btns = {}
        for slot in range(1, pads.MAX_SLOTS + 1):
            card = _SlotCard(str(slot))
            card.clicked.connect(lambda _, s=str(slot): self._select_slot(s))
            card_row.addWidget(card, 1)
            card.setVisible(slot <= pads.MIN_SLOTS)
            self._slot_btns[str(slot)] = card
        root.addLayout(card_row)

        columns = QHBoxLayout()
        columns.setSpacing(0)
        columns.addWidget(self._build_left(fn), 1)
        columns.addSpacing(16)
        columns.addWidget(self._divider())
        columns.addSpacing(16)
        right = self._build_right(fn)
        right.setFixedWidth(self.RIGHT_W)
        self._right_panel = right
        columns.addWidget(right)
        root.addLayout(columns, 1)

        self._restore_btn = QPushButton(ui_text('恢复手柄', 'Restore Controllers'))
        self._restore_btn.setToolTip(ui_text('取消蛋挞对真手柄的隐藏（运行异常退出后使用）',
                                             'Undo TEGG Touch hiding your physical controllers'))
        self._restore_btn.clicked.connect(self._on_restore)
        self._save_btn = QPushButton(ui_text('保存', 'Save'))
        self._save_btn.clicked.connect(self._on_save)
        self._restore_btn.setStyleSheet(SECONDARY_BTN)
        self._save_btn.setStyleSheet(PRIMARY_BTN)
        for button in (self._restore_btn, self._save_btn):
            button.setCursor(Qt.CursorShape.PointingHandCursor)
        root.addWidget(self._restore_btn)
        root.addWidget(self._save_btn)

    @staticmethod
    def _divider(vertical=True):
        line = QFrame()
        if vertical:
            line.setFixedWidth(1)
        else:
            line.setFixedHeight(1)
        line.setStyleSheet('background: #444;')
        return line

    def _heading(self, text, fn):
        label = QLabel(text)
        label.setFont(_make_font(fn, 13, bold=True))
        label.setStyleSheet(f'color: {C_CAT_LABEL}; background: transparent;')
        return label

    def _build_left(self, fn):
        panel = QWidget()
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(12)
        self._diagram = ControllerDiagram()
        self._diagram.max_scale = 0.66               # 手柄固定这个大小, 完整显示
        self._diagram.align_bottom = True
        self._diagram.source_clicked.connect(self._select_source)
        lay.addWidget(self._diagram, 1)

        sticks = QHBoxLayout()
        sticks.setSpacing(24)
        self._stick_rows = {}
        for stick in ('left_stick', 'right_stick'):
            sticks.addWidget(self._build_stick_group(stick, fn), 1, Qt.AlignmentFlag.AlignTop)
        lay.addLayout(sticks)
        lay.addWidget(self._divider(vertical=False))

        bottom = QHBoxLayout()
        bottom.setSpacing(10)
        policy_lbl = QLabel(ui_text('未映射的输入', 'Inputs without a mapping'))
        policy_lbl.setFont(_make_font(fn, 13, bold=True))
        policy_lbl.setStyleSheet('color: #CCC; background: transparent;')
        bottom.addWidget(policy_lbl)
        policy_row = QHBoxLayout()
        self._policy_btns = {}
        for key, (zh, en) in (('forward', ('原样转发', 'Forward')), ('block', ('禁用', 'Disable'))):
            button = QPushButton(ui_text(zh, en))
            button.setFixedHeight(32)
            button.clicked.connect(lambda _, k=key: self._set_policy(k))
            policy_row.addWidget(button)
            self._policy_btns[key] = button
        self._policy_seg = segmented_row(policy_row, self._policy_btns)
        self._policy_seg.setFixedWidth(220)
        bottom.addLayout(policy_row)
        bottom.addStretch()
        clear = QPushButton(ui_text('清除此手柄的设置', 'Reset this controller'))
        clear.setStyleSheet(SECONDARY_BTN)
        clear.setFixedHeight(36)
        clear.setCursor(Qt.CursorShape.PointingHandCursor)
        clear.clicked.connect(self._reset_slot)
        bottom.addWidget(clear)
        lay.addLayout(bottom)
        self._restore_status = QLabel('')
        self._restore_status.setFont(_make_font(fn, 12))
        self._restore_status.setStyleSheet('color: #9CCFB0; background: transparent;')
        self._restore_status.hide()
        lay.addWidget(self._restore_status)
        return panel

    def _build_stick_group(self, stick, fn):
        box = QWidget()
        col = QVBoxLayout(box)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(6)
        name = QLabel(ui_text(*STICK_NAMES[stick]))
        name.setFont(_make_font(fn, 13, bold=True))
        name.setStyleSheet('color: #CCC; background: transparent;')
        col.addWidget(name)
        seg_row = QHBoxLayout()
        buttons = {}
        for key, (zh, en) in MODES:
            button = QPushButton(ui_text(zh, en))
            button.setFixedHeight(32)
            button.clicked.connect(lambda _, s=stick, k=key: self._set_mode(s, k))
            seg_row.addWidget(button)
            buttons[key] = button
        seg = segmented_row(seg_row, buttons)
        seg.setMinimumWidth(380)
        col.addLayout(seg_row)
        detail_box = QWidget()
        detail_box.setFixedHeight(32)            # 两侧同高, 左右摇杆设置上下对齐
        detail = QHBoxLayout(detail_box)
        detail.setContentsMargins(0, 0, 0, 0)
        detail.setSpacing(8)
        side = QPushButton('')
        side.setStyleSheet(SECONDARY_BTN)
        side.setFixedHeight(32)
        side.setToolTip(ui_text('直通时输出到虚拟手柄的哪个摇杆', 'Which virtual stick receives this stick'))
        side.clicked.connect(lambda _, s=stick: self._toggle_side(s))
        detail.addWidget(side)
        dz_lbl = QLabel('')
        dz_lbl.setFixedWidth(84)
        dz_lbl.setFont(_make_font(fn, 12))
        dz_lbl.setStyleSheet('color: #AAA; background: transparent;')
        detail.addWidget(dz_lbl)
        slider = QSlider(Qt.Orientation.Horizontal)
        slider.setRange(10, 90)
        slider.setSingleStep(5)
        slider.setPageStep(5)
        slider.setStyleSheet(SLIDER_STYLE)
        slider.valueChanged.connect(lambda v, s=stick: self._set_deadzone(s, v))
        detail.addWidget(slider, 1)
        sens_lbl = QLabel('')
        sens_lbl.setFixedWidth(84)
        sens_lbl.setFont(_make_font(fn, 12))
        sens_lbl.setStyleSheet('color: #AAA; background: transparent;')
        detail.addWidget(sens_lbl)
        sens = QSlider(Qt.Orientation.Horizontal)
        sens.setRange(1, 100)
        sens.setPageStep(5)
        sens.setStyleSheet(SLIDER_STYLE)
        sens.valueChanged.connect(lambda v, s=stick: self._set_sensitivity(s, v))
        detail.addWidget(sens, 1)
        detail.addStretch(0)
        col.addWidget(detail_box)
        self._stick_rows[stick] = {'seg': seg, 'side': side, 'dz_lbl': dz_lbl, 'slider': slider,
                                   'sens_lbl': sens_lbl, 'sens': sens}
        return box

    def _build_right(self, fn):
        panel = QWidget()
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)
        frame = QFrame()
        frame.setObjectName('gpmap_target')
        frame.setStyleSheet(f'QFrame#gpmap_target {{ background: {RECESSED_BG}; border-radius: 6px; }}')
        target = QVBoxLayout(frame)
        target.setContentsMargins(12, 10, 12, 10)
        target.setSpacing(6)
        self._source_lbl = QLabel('')
        self._source_lbl.setWordWrap(True)
        self._source_lbl.setFont(_make_font(fn, 14, bold=True))
        self._source_lbl.setStyleSheet(f'color: {AMBER_BG}; background: transparent;')
        target.addWidget(self._source_lbl)
        row = QHBoxLayout()
        self._target = TagInput()
        row.addWidget(self._target, 1)
        clear = QPushButton(ui_text('清除', 'Clear'))
        clear.setStyleSheet(SECONDARY_BTN)
        clear.setFixedHeight(40)
        clear.clicked.connect(self._clear_target)
        row.addWidget(clear)
        target.addLayout(row)
        hint = QLabel(ui_text('在下方选择要触发的手柄按键、键盘按键或宏；Backspace 删除最后一个。',
                              'Pick a gamepad button, key or macro below; Backspace removes the last one.'))
        hint.setWordWrap(True)
        hint.setFont(_make_font(fn, 12))
        hint.setStyleSheet('color: #999; background: transparent;')
        target.addWidget(hint)
        lay.addWidget(frame)

        tab_row = QHBoxLayout()
        self._tab_btns = []
        for index, title in enumerate((t('macro.tab_gp'), t('macro.tab_keys'), t('macro.tab_mouse'),
                                       t('macro.tab_macros'))):
            button = QPushButton(title)
            button.setFixedHeight(34)
            button.setFont(_make_font(fn, 14, bold=True))
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            button.clicked.connect(lambda _, i=index: self._switch_tab(i))
            tab_row.addWidget(button)
            self._tab_btns.append(button)
        self._tabs_seg = segmented_row(tab_row, self._tab_btns)
        lay.addLayout(tab_row)
        self._tab_stack = QStackedWidget()
        self._tab_stack.addWidget(self._build_gp_palette(fn))
        self._tab_stack.addWidget(self._build_key_palette(fn))
        self._tab_stack.addWidget(self._build_mouse_palette(fn))
        self._tab_stack.addWidget(self._build_macro_palette(fn))
        lay.addWidget(self._tab_stack, 1)
        self._switch_tab(0)
        return panel

    def _build_macro_palette(self, fn):
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(10, 0, 10, 10)
        lay.setSpacing(8)
        names = [m.get('name', '') for m in self._macros if isinstance(m, dict) and m.get('name')]
        if not names:
            empty = QLabel(ui_text('本方案还没有自定义宏。可在按键编辑或键盘映射里新建。',
                                   'No macros in this profile yet. Create them in the button editor or key remap.'))
            empty.setWordWrap(True)
            empty.setStyleSheet('color: #999; background: transparent;')
            lay.addWidget(empty)
        for name in names:
            button = QPushButton(name)
            button.setFixedHeight(36)
            button.setStyleSheet(SECONDARY_BTN)
            button.clicked.connect(lambda _, n=name: self._on_key_clicked('xmacro:' + n))
            lay.addWidget(button)
        lay.addStretch()
        return page

    def _switch_tab(self, index):
        self._tab_stack.setCurrentIndex(index)
        self._tabs_seg.set_selected(index)

    # ── model helpers ──
    def _card_key(self, slot):
        """Device key of the controller sitting on card `slot`, or None."""
        return self._board.key_at(int(slot)) if slot else None

    def _cfg_key(self, slot=None) -> str:
        """Where card `slot`'s settings live: the card position (profiles never hold device
        ids; which controller sits on which card is remembered by core.pad_bindings)."""
        slot = slot or self._slot
        return None if slot is None else str(slot)

    def _controller(self, create=False) -> dict:
        controllers = self._cfg['controllers']
        key = self._cfg_key()
        if key in controllers:
            return controllers[key]
        cfg = default_controller()
        if create:
            controllers[key] = cfg
        return cfg

    def _configured(self, slot) -> bool:
        return str(slot) in self._cfg['controllers']

    def _initial_slot(self) -> str:
        if self._board.slots:
            return str(min(self._board.slots))
        for slot in sorted(self._slot_btns, key=int):
            if slot in self._cfg['controllers']:
                return slot
        return '1'

    def _labels(self) -> dict:
        cfg = self._controller()
        labels = {}
        for stick in ('left_stick', 'right_stick'):
            for direction, action in cfg[stick]['actions'].items():
                labels[(stick, direction)] = short_label(action)
        for label, action in cfg['buttons'].items():
            labels[('button', label)] = short_label(action)
        return labels

    def _details(self) -> dict:
        """Hover card for every selectable part: (title, value, mapped)."""
        from views.keyboard_overview_dialog import action_text
        from views.controller_diagram import DPAD, FACE, SYSTEM
        from engine.gamepad_mapper import directions_for
        cfg = self._controller()
        unmapped = ui_text('未设置（原样转发）', 'Not set (forwarded)') if cfg['unmapped'] == 'forward' \
            else ui_text('未设置（禁用）', 'Not set (disabled)')
        details = {}
        labels = list(FACE) + list(SYSTEM) + list(DPAD) + ['LB', 'RB', 'LT', 'RT', 'L3', 'R3']
        for label in labels:
            source = ('button', label)
            action = cfg['buttons'].get(label, '')
            details[source] = (source_name(source), action_text(action) if action else unmapped, bool(action))
        for stick in ('left_stick', 'right_stick'):
            stick_cfg = cfg[stick]
            if stick_cfg['mode'] in ('dir8', 'dir4'):
                for direction in directions_for(stick_cfg['mode']):
                    source = (stick, direction)
                    action = stick_cfg['actions'].get(direction, '')
                    details[source] = (source_name(source),
                                       action_text(action) if action else ui_text('未设置', 'Not set'),
                                       bool(action))
        return details

    def _get_action(self, source) -> str:
        kind, value = source
        cfg = self._controller()
        if kind == 'button':
            return cfg['buttons'].get(value, '')
        return cfg[kind]['actions'].get(value, '') if value else ''

    def _set_action(self, source, action):
        kind, value = source
        cfg = self._controller(create=True)
        table = cfg['buttons'] if kind == 'button' else cfg[kind]['actions']
        if action:
            table[value] = action
        else:
            table.pop(value, None)
        self._refresh()

    # ── interaction ──
    def _select_slot(self, slot):
        if int(slot) > self._board.visible_count():
            return
        self._slot = slot
        self._shown_key = self._card_key(slot)
        self._select_source(None)
        self._refresh()

    def _select_source(self, source):
        if source is not None and source[0] != 'button' and source[1] is None:
            source = None      # clicking a stick in pass mode only highlights it
        self._source = source
        self._diagram.set_selected(source)
        self._target.set_value(self._get_action(source) if source else '')
        self._target.setEnabled(source is not None)
        self._source_lbl.setText(source_name(source) if source else
                                 ui_text('点击左侧手柄图上的摇杆方向或按键进行设置',
                                         'Click a stick direction or a button on the controller'))

    def _on_key_clicked(self, key_name):
        if self._source is None:
            return
        self._target.add_tag(key_name)
        self._set_action(self._source, self._target.get_value())

    def _clear_target(self):
        if self._source is None:
            return
        self._target.set_value('')
        self._set_action(self._source, '')

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Backspace and self._source is not None:
            if self._target.tags:
                self._target.tags.pop()
                self._target.set_value('+'.join(self._target.tags))
                self._set_action(self._source, self._target.get_value())
            return
        super().keyPressEvent(event)

    def _on_enable_toggled(self):
        self._cfg['enabled'] = self._enable.isChecked()

    def _set_policy(self, policy):
        self._controller(create=True)['unmapped'] = policy
        self._refresh()

    def _set_mode(self, stick, mode):
        self._controller(create=True)[stick]['mode'] = mode
        if self._source and self._source[0] == stick and mode not in ('dir8', 'dir4'):
            self._select_source(None)
        self._refresh()

    def _toggle_side(self, stick):
        cfg = self._controller(create=True)[stick]
        cfg['to'] = 'R' if cfg['to'] == 'L' else 'L'
        self._refresh()

    def _set_deadzone(self, stick, value):
        cfg = self._controller()
        if cfg[stick]['deadzone'] != value:
            self._controller(create=True)[stick]['deadzone'] = value
            self._refresh()

    def _set_sensitivity(self, stick, value):
        cfg = self._controller()
        if cfg[stick].get('sensitivity') != value:
            self._controller(create=True)[stick]['sensitivity'] = value
            self._refresh()

    def _reset_slot(self):
        self._cfg['controllers'].pop(self._cfg_key(), None)
        self._select_source(None)
        self._refresh()

    def _refresh(self):
        cfg = self._controller()
        self._mapper = GamepadMapper({'enabled': True, 'controllers': {self._cfg_key(): cfg}})
        self._policy_seg.set_selected(cfg['unmapped'])
        modes = {}
        for stick, row in self._stick_rows.items():
            stick_cfg = cfg[stick]
            modes[stick] = stick_cfg['mode']
            row['seg'].set_selected(stick_cfg['mode'])
            row['side'].setVisible(stick_cfg['mode'] == 'pass')
            row['side'].setText(ui_text('输出到 → 左摇杆', 'Output → Left') if stick_cfg['to'] == 'L'
                                else ui_text('输出到 → 右摇杆', 'Output → Right'))
            directional = stick_cfg['mode'] in ('dir8', 'dir4')
            row['slider'].setVisible(directional)     # 死区只对方向模式有意义
            row['dz_lbl'].setVisible(directional)
            row['slider'].blockSignals(True)
            row['slider'].setValue(stick_cfg['deadzone'])
            row['slider'].blockSignals(False)
            row['dz_lbl'].setText(ui_text(f'死区 {stick_cfg["deadzone"]}%', f'Deadzone {stick_cfg["deadzone"]}%'))
            mouse = stick_cfg['mode'] == 'mouse'
            row['sens'].setVisible(mouse)               # 鼠标指针模式: 灵敏度 (指针速度)
            row['sens_lbl'].setVisible(mouse)
            row['sens'].blockSignals(True)
            row['sens'].setValue(stick_cfg.get('sensitivity', 50))
            row['sens'].blockSignals(False)
            row['sens_lbl'].setText(ui_text(f'灵敏度 {stick_cfg.get("sensitivity", 50)}',
                                            f'Speed {stick_cfg.get("sensitivity", 50)}'))
        self._diagram.set_config(modes, self._labels(), self._details())
        self._refresh_tabs()

    def _device_text(self, key):
        """Model + wired / wireless / battery for a connected controller."""
        info = self._reader.info(key) if self._reader is not None else None
        if info is None:
            return ui_text('手柄', 'Controller'), ''
        from core.i18n import get_lang
        model = info.model(chinese=get_lang().startswith('zh'))
        extra = []
        if info.wireless:
            extra.append(ui_text('无线', 'Wireless'))
        elif info.wireless is False:
            extra.append(ui_text('有线', 'Wired'))
        if info.battery is not None and info.wireless:
            extra.append(ui_text(f'电量 {info.battery}%', f'Battery {info.battery}%'))
        return model, '  ·  '.join(extra)

    def _refresh_tabs(self):
        count = self._board.visible_count()
        for slot, card in self._slot_btns.items():
            card.setVisible(int(slot) <= count)
            key = self._card_key(slot)
            connected = key is not None
            model, extra = self._device_text(key) if connected else ('', '')
            card.setEnabled(self._card_enabled(slot, key))
            card.set_state(connected=connected, active=connected and self._flash.get(key, 0) > 0,
                           configured=self._configured(slot), selected=slot == self._slot,
                           model=model, extra=extra)
        over = self._board.overflow
        self._overflow_lbl.setVisible(over > 0)
        self._overflow_lbl.setText(ui_text(f'最多支持 {pads.MAX_SLOTS} 个手柄，另有 {over} 个没有显示，也不会被映射。',
                                           f'Up to {pads.MAX_SLOTS} controllers; {over} more not shown or mapped.'))

    def _card_enabled(self, slot, key) -> bool:
        return True

    def _poll(self, states=None):
        """states: {device key: PadState} (tests); None = read the shared reader."""
        if states is None:
            states = self._reader.poll() if self._reader is not None else {}
        states = {k: s for k, s in states.items() if k != self._virtual_key and s.connected}
        before = (dict(self._board.slots), self._board.overflow)
        self._board.update(list(states))
        self._last_states = states
        changed = before != (dict(self._board.slots), self._board.overflow)
        for key in set(states) | set(self._flash):
            state = states.get(key)
            moving = state is not None and (state.buttons or abs(state.lx) > .3 or abs(state.ly) > .3
                                            or abs(state.rx) > .3 or abs(state.ry) > .3
                                            or state.lt > .3 or state.rt > .3)
            previous = self._flash.get(key, 0)
            self._flash[key] = 15 if moving else max(0, previous - 1)
            if (self._flash[key] > 0) != (previous > 0):
                changed = True
        if self._slot is not None and self._card_key(self._slot) != getattr(self, '_shown_key', None):
            # a controller arrived on / left the selected card: show its own settings
            self._shown_key = self._card_key(self._slot)
            self._refresh()
        elif changed and self._slot is not None:
            self._refresh_tabs()
        if self._slot is None:
            return
        key = self._card_key(self._slot)
        self._show_live(key, states.get(key) if key else None)

    def _show_live(self, key, state):
        """Selected controller's live frame → diagram + active directions."""
        self._diagram.set_state(state)
        if self._mapper is not None and state is not None:
            out = self._mapper.update({self._cfg_key(): state})
            self._diagram.set_active({(source, direction) for (_k, source), direction in out.active.items()
                                      if source in ('left_stick', 'right_stick')})

    # ── footer ──
    def _on_restore(self):
        from core import hidhide
        restored = hidhide.end_session()
        self._restore_status.setText(ui_text('已恢复被蛋挞隐藏的手柄。', 'Controllers hidden by TEGG Touch were restored.')
                                     if restored else
                                     ui_text('当前没有被蛋挞隐藏的手柄。', 'No controllers are hidden by TEGG Touch.'))
        self._restore_status.show()

    def result_config(self) -> dict:
        return normalize_config(self._cfg)

    def _bind_cards(self):
        """Controllers on configured cards come back to the same card next time (this PC only)."""
        from core import pad_bindings
        for slot, key in self._board.slots.items():
            if self._configured(slot):
                pad_bindings.bind(key, slot)

    def _on_save(self):
        self._timer.stop()
        self._bind_cards()
        self.saved.emit(self.result_config())
        self.accept()

    def reject(self):
        self._timer.stop()
        super().reject()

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
