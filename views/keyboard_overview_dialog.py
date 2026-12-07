"""
TEGG Touch - views/keyboard_overview_dialog.py
「我的键盘」: the physical keyboard with this profile's key mapping on it.

Top row switches the profile between two mutually exclusive mapping modes:
  - 单键映射模式 (single): per-key remaps. Amber fill = changes while running,
    amber outline = remap switched off or clashing with a TEGG Touch hotkey.
    Hover for the rule, click a key to edit it in the key-remap dialog.
    F1-F12 can be remapped but we advise against it (our hotkeys live there).
  - 区域映射模式 (zone): drag to select a patch of keys (click toggles one key),
    then 「设置所选区域」 picks the target. Each zone has its own colour. F1-F12
    and our hotkeys can never join a zone. See core/key_zones.py.
Key names are the ones core.keyboard_hook captures, so they match stored data.
"""

from __future__ import annotations

from PyQt6.QtCore import QRect, QSize, Qt, pyqtSignal
from PyQt6.QtWidgets import (QDialog, QFrame, QHBoxLayout, QLabel, QPushButton, QRubberBand,
                             QStackedWidget, QToolTip, QVBoxLayout, QWidget)

from core import key_zones
from core.constants import GP_KEY_PREFIX, GP_KEY_TO_LABEL
from core.i18n import get_font, t
from views.button_editor_dialog import C_PM_BG, TagInput
from views.key_remap_dialog import KeyRemapDialog, _CheckToggle, _make_font
from views.ui_components import AMBER_BG, AMBER_TEXT, RECESSED_BG, segmented_row, ui_text

UNIT = 40      # px per key unit
GAP = 4

# (name, width in units) per row; None = spacer of the given width
_MAIN = [
    [('esc', 1), (None, 1), ('f1', 1), ('f2', 1), ('f3', 1), ('f4', 1), (None, .5),
     ('f5', 1), ('f6', 1), ('f7', 1), ('f8', 1), (None, .5),
     ('f9', 1), ('f10', 1), ('f11', 1), ('f12', 1)],
    [('`', 1)] + [(str(i), 1) for i in (1, 2, 3, 4, 5, 6, 7, 8, 9, 0)] + [('-', 1), ('=', 1), ('backspace', 2)],
    [('tab', 1.5)] + [(c, 1) for c in 'qwertyuiop'] + [('[', 1), (']', 1), ('\\', 1.5)],
    [('caps lock', 1.75)] + [(c, 1) for c in 'asdfghjkl'] + [(';', 1), ("'", 1), ('enter', 2.25)],
    [('shift', 2.25)] + [(c, 1) for c in 'zxcvbnm'] + [(',', 1), ('.', 1), ('/', 1), ('right shift', 2.75)],
    [('ctrl', 1.25), ('windows', 1.25), ('alt', 1.25), ('space', 6.25), ('right alt', 1.25),
     ('right windows', 1.25), ('menu', 1.25), ('right ctrl', 1.25)],
]
_NAV = [
    [('print screen', 1), ('scroll lock', 1)],
    [('insert', 1), ('home', 1), ('pageup', 1)],
    [('delete', 1), ('end', 1), ('pagedown', 1)],
    [],
    [(None, 1), ('up', 1)],
    [('left', 1), ('down', 1), ('right', 1)],
]
_NUM = [
    [],
    [('num lock', 1), ('num /', 1), ('num *', 1), ('num -', 1)],
    [('num 7', 1), ('num 8', 1), ('num 9', 1), ('num +', 1)],
    [('num 4', 1), ('num 5', 1), ('num 6', 1)],
    [('num 1', 1), ('num 2', 1), ('num 3', 1), ('num enter', 1)],
    [('num 0', 2), ('num .', 1)],
]

_LABELS = {
    'esc': 'Esc', 'backspace': '⌫', 'tab': 'Tab', 'caps lock': 'Caps', 'enter': 'Enter',
    'shift': 'Shift', 'right shift': 'Shift', 'ctrl': 'Ctrl', 'right ctrl': 'Ctrl',
    'windows': 'Win', 'right windows': 'Win', 'alt': 'Alt', 'right alt': 'Alt', 'menu': 'Menu',
    'space': 'Space', 'print screen': 'PrtSc', 'scroll lock': 'ScrLk', 'insert': 'Ins',
    'home': 'Home', 'pageup': 'PgUp', 'delete': 'Del', 'end': 'End', 'pagedown': 'PgDn',
    'up': '↑', 'down': '↓', 'left': '←', 'right': '→', 'num lock': 'Num', 'num enter': 'Ent',
}
MODE_TEXT = {'hold': ('按住', 'hold'), 'click': ('单次', 'once'), 'toggle': ('锁定', 'toggle')}


def key_label(name: str) -> str:
    if name in _LABELS:
        return _LABELS[name]
    if name.startswith('num '):
        return name[4:]
    return name.upper()


def action_text(dst: str) -> str:
    """Readable target: 'mouse:left+ctrl' -> '鼠标左键 + Ctrl'."""
    from views.button_editor_dialog import _get_mouse_keys
    mouse = {tag: label for label, tag in _get_mouse_keys()}
    parts = []
    for part in (p.strip() for p in str(dst or '').split('+')):
        if not part:
            continue
        if part in mouse:
            label = mouse[part]          # 编辑器里只写「左键」, 单独出现时补上「鼠标」
            parts.append(label if label.startswith('鼠标') else ui_text('鼠标', 'Mouse ') + label)
        elif part.startswith(GP_KEY_PREFIX):
            key = part[len(GP_KEY_PREFIX):]
            parts.append(ui_text('手柄 ', 'Pad ') + GP_KEY_TO_LABEL.get(key, key))
        elif part.startswith('xmacro:') or part.startswith('macro:'):
            parts.append(ui_text('宏 ', 'Macro ') + part.split(':', 1)[1])
        elif part.startswith('app:'):
            parts.append(ui_text('启动 ', 'Launch ') + part.split(':', 1)[1])
        elif part.startswith('recenter:'):
            parts.append(ui_text('光标回中', 'Recenter'))
        else:
            parts.append(key_label(part))
    return ' + '.join(parts)


def _key_style(bg, fg, border='none', hover=None):
    hover = hover or bg
    return (f'QPushButton {{ background: {bg}; color: {fg}; border: {border}; border-radius: 6px; }} '
            f'QPushButton:hover {{ background: {hover}; }}')


class KeyboardOverview(QWidget):
    """The key grid. In zone mode the keys pass mouse input to this widget, which
    handles click-to-toggle and drag-to-select with a rubber band."""

    key_clicked = pyqtSignal(str)
    selection_changed = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.keys = {}
        self.mode = 'single'
        self.selection = []
        self._remaps = {}
        self._zones = []
        self._enabled = True
        self._reserved = frozenset()
        self._press = None
        self._band = QRubberBand(QRubberBand.Shape.Rectangle, self)
        x_nav = 15 * UNIT + 24
        x_num = x_nav + 3 * UNIT + 24
        for block, x0 in ((_MAIN, 0), (_NAV, x_nav), (_NUM, x_num)):
            for row, keys in enumerate(block):
                x = x0
                y = row * UNIT + (12 if row else 0)
                for name, width in keys:
                    w = int(width * UNIT)
                    if name is not None:
                        button = QPushButton(key_label(name), self)
                        button.setGeometry(QRect(int(x), y, w - GAP, UNIT - GAP))
                        button.setFont(_make_font(get_font(), 12, bold=True))
                        button.setCursor(Qt.CursorShape.PointingHandCursor)
                        button.clicked.connect(lambda _, n=name: self.key_clicked.emit(n))
                        self.keys[name] = button
                    x += w
        self.setFixedSize(x_num + 4 * UNIT, 6 * UNIT + 12)
        self.refresh()

    # ── data ──
    def set_data(self, remaps=None, enabled=True, reserved=frozenset(), zones=None, mode='single'):
        by_key = {}
        for remap in remaps or []:
            src = str((remap or {}).get('src', '')).strip().lower()
            if src and str(remap.get('dst', '')).strip():
                by_key.setdefault(src, []).append(remap)
        self._remaps = by_key
        self._enabled = enabled
        self._reserved = frozenset(reserved)
        self._zones = key_zones.normalize_zones(zones)
        self.mode = mode if mode in ('single', 'zone') else 'single'
        if self.mode != 'zone':
            self.selection = []
        self.refresh()

    def set_remaps(self, remaps, enabled=True, reserved=frozenset()):
        self.set_data(remaps, enabled, reserved, self._zones, self.mode)

    def zone_allowed(self, name) -> bool:
        return key_zones.allowed(name, self._reserved)

    def refresh(self):
        zone_mode = self.mode == 'zone'
        for name, button in self.keys.items():
            button.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, zone_mode)
            if zone_mode:
                self._paint_zone_key(name, button)
            else:
                self._paint_single_key(name, button)

    def _paint_single_key(self, name, button):
        rules = self._remaps.get(name, [])
        reserved = name in self._reserved
        active = [r for r in rules if r.get('enabled', True)] if not reserved else []
        if active and self._enabled:
            button.setStyleSheet(_key_style(AMBER_BG, AMBER_TEXT, hover='#FBBF24'))
        elif rules:
            button.setStyleSheet(_key_style('#2E2E2E', AMBER_BG, f'2px solid {AMBER_BG}', '#3A3A3A'))
        else:
            button.setStyleSheet(_key_style('#3A3A3A', '#DDD', hover='#4A4A4A'))
        button.setProperty('mapped', bool(rules))
        button.setProperty('active', bool(active and self._enabled))
        button.setToolTip(self._single_tooltip(name, rules, reserved))

    def _paint_zone_key(self, name, button):
        zone = key_zones.zone_of(self._zones, name)
        selected = name in self.selection
        border = '3px solid #FFFFFF' if selected else 'none'
        if not self.zone_allowed(name):
            button.setStyleSheet(_key_style('#262626', '#555', border))
        elif zone:
            button.setStyleSheet(_key_style(zone['color'], '#111111', border))
        else:
            button.setStyleSheet(_key_style('#3A3A3A', '#DDD', border))
        button.setProperty('zone', zone['id'] if zone else 0)
        button.setProperty('selected', selected)
        button.setToolTip('')

    def _single_tooltip(self, name, rules, reserved) -> str:
        if not rules:
            text = ui_text(f'{key_label(name)}：未改变，点击添加映射',
                           f'{key_label(name)}: unchanged — click to add a remap')
            if name in key_zones.F_ROW:
                text += '\n' + ui_text('建议不改 F1~F12（蛋挞的快捷键在这里），仍然可以添加',
                                       'Better leave F1-F12 alone (TEGG Touch hotkeys live there), but you can')
            return text
        lines = []
        for rule in rules:
            mode = ui_text(*MODE_TEXT.get(rule.get('mode', 'hold'), MODE_TEXT['hold']))
            line = f"{key_label(name)} → {action_text(rule.get('dst', ''))} · {mode}"
            if not rule.get('enabled', True):
                line += ui_text('（已停用）', ' (off)')
            lines.append(line)
        if reserved:
            lines.append(ui_text('与蛋挞快捷键冲突，运行时会忽略这条映射',
                                 'Clashes with a TEGG Touch hotkey; ignored while running'))
        elif not self._enabled:
            lines.append(ui_text('键盘映射目前已关闭', 'Key remap is currently off'))
        lines.append(ui_text('点击编辑', 'Click to edit'))
        return '\n'.join(lines)

    def zone_tooltip(self, name) -> str:
        if not self.zone_allowed(name):
            return ui_text(f'{key_label(name)}：不能加入区域（F1~F12 和蛋挞快捷键要保留）',
                           f'{key_label(name)}: cannot join a zone (F1-F12 and hotkeys stay free)')
        zone = key_zones.zone_of(self._zones, name)
        if zone:
            return ui_text(f'{key_label(name)} · 区域 → {action_text(zone["dst"])}（{len(zone["keys"])} 个键，按住）',
                           f'{key_label(name)} · zone → {action_text(zone["dst"])} ({len(zone["keys"])} keys, hold)')
        return ui_text(f'{key_label(name)}：不在任何区域', f'{key_label(name)}: not in a zone')

    # ── zone selection ──
    def key_at(self, pos):
        for name, button in self.keys.items():
            if button.geometry().contains(pos):
                return name
        return None

    def set_selection(self, keys):
        self.selection = [k for k in dict.fromkeys(keys) if k in self.keys]
        self.refresh()
        self.selection_changed.emit()

    def select_rect(self, rect: QRect, add=False):
        hit = [n for n, b in self.keys.items() if b.geometry().intersects(rect)]
        self.set_selection((self.selection if add else []) + hit)

    def toggle_key(self, name):
        if name in self.selection:
            self.set_selection([k for k in self.selection if k != name])
        else:
            self.set_selection(self.selection + [name])

    def mousePressEvent(self, event):
        if self.mode != 'zone' or event.button() != Qt.MouseButton.LeftButton:
            return super().mousePressEvent(event)
        self._press = event.position().toPoint()
        self._band.setGeometry(QRect(self._press, QSize()))
        self._band.show()

    def mouseMoveEvent(self, event):
        if self.mode == 'zone' and self._press is not None:
            self._band.setGeometry(QRect(self._press, event.position().toPoint()).normalized())
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self.mode != 'zone' or self._press is None:
            return super().mouseReleaseEvent(event)
        end = event.position().toPoint()
        rect = QRect(self._press, end).normalized()
        self._band.hide()
        add = bool(event.modifiers() & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier))
        if (end - self._press).manhattanLength() < 6:
            name = self.key_at(end)
            if name:
                self.toggle_key(name)
        else:
            self.select_rect(rect, add)
        self._press = None

    def event(self, ev):
        if self.mode == 'zone' and ev.type() == ev.Type.ToolTip:
            name = self.key_at(ev.pos())
            if name:
                QToolTip.showText(ev.globalPos(), self.zone_tooltip(name), self)
            else:
                QToolTip.hideText()
            return True
        return super().event(ev)


class ZoneTargetDialog(QDialog):
    """Pick the target for the selected zone (same palette as key remap)."""

    _scroll_area = KeyRemapDialog._scroll_area
    _build_key_palette = KeyRemapDialog._build_key_palette
    _build_gp_palette = KeyRemapDialog._build_gp_palette
    _on_gp_clicked = KeyRemapDialog._on_gp_clicked
    _build_mouse_palette = KeyRemapDialog._build_mouse_palette
    _on_mouse_clicked = KeyRemapDialog._on_mouse_clicked

    def __init__(self, current='', count=0, xmacros=None, parent=None):
        super().__init__(parent)
        self._macros = list(xmacros or [])
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
                            | Qt.WindowType.Tool)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        fn = get_font()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        container = QFrame()
        container.setObjectName('zonetarget_container')
        container.setStyleSheet(f"QFrame#zonetarget_container {{ background: {C_PM_BG}; border-radius: 6px; border: 1px solid #444; }}")
        outer.addWidget(container)
        root = QVBoxLayout(container)
        root.setContentsMargins(20, 20, 20, 20)
        root.setSpacing(10)
        title_row = QHBoxLayout()
        title = QLabel(ui_text('设置所选区域', 'Set Selected Zone'))
        title.setFont(_make_font(fn, 18, bold=True))
        title.setStyleSheet('color: white; background: transparent;')
        title_row.addWidget(title)
        title_row.addStretch()
        close = QPushButton('✕')
        close.setFixedSize(40, 40)
        close.clicked.connect(self.reject)
        title_row.addWidget(close)
        root.addLayout(title_row)
        info = QLabel(ui_text(f'已选 {count} 个键。按下其中任意一个，都等于按住下面的目标。',
                              f'{count} keys selected. Pressing any of them holds the target below.'))
        info.setWordWrap(True)
        info.setFont(_make_font(fn, 13))
        info.setStyleSheet('color: #DDD; background: transparent;')
        root.addWidget(info)
        self._target = TagInput(initial_value=current)
        root.addWidget(self._target)
        tab_row = QHBoxLayout()
        self._tab_btns = []
        for index, label in enumerate((t('macro.tab_keys'), t('macro.tab_gp'), t('macro.tab_mouse'),
                                       t('macro.tab_macros'))):
            button = QPushButton(label)
            button.setFixedHeight(34)
            button.setFont(_make_font(fn, 14, bold=True))
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            button.clicked.connect(lambda _, i=index: self._switch(i))
            tab_row.addWidget(button)
            self._tab_btns.append(button)
        self._tabs = segmented_row(tab_row, self._tab_btns)
        root.addLayout(tab_row)
        self._stack = QStackedWidget()
        self._stack.addWidget(self._build_key_palette(fn))
        self._stack.addWidget(self._build_gp_palette(fn))
        self._stack.addWidget(self._build_mouse_palette(fn))
        self._stack.addWidget(self._macro_page())
        root.addWidget(self._stack, 1)
        self._switch(0)
        self._ok = QPushButton(ui_text('确定', 'OK'))
        self._ok.clicked.connect(self._accept)
        self._save_btn = self._ok
        root.addWidget(self._ok)
        from views.ui_components import finish_dialog
        finish_dialog(self, (760, 640), actions=[self._ok],
                      guidance=('在下方选择目标；Backspace 删除最后一个', 'Pick a target below; Backspace removes the last one'))

    def _macro_page(self):
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(10, 0, 10, 10)
        names = [m.get('name', '') for m in self._macros if isinstance(m, dict) and m.get('name')]
        if not names:
            empty = QLabel(ui_text('本方案还没有自定义宏。', 'No macros in this profile yet.'))
            empty.setStyleSheet('color: #999; background: transparent;')
            lay.addWidget(empty)
        for name in names:
            button = QPushButton(name)
            button.setFixedHeight(36)
            button.clicked.connect(lambda _, n=name: self._on_key_clicked('xmacro:' + n))
            lay.addWidget(button)
        lay.addStretch()
        return page

    def _switch(self, index):
        self._stack.setCurrentIndex(index)
        self._tabs.set_selected(index)

    def _on_key_clicked(self, key_name):
        self._target.add_tag(key_name)

    def value(self) -> str:
        return self._target.get_value()

    def _accept(self):
        if self.value():
            self.accept()


class KeyboardOverviewDialog(QDialog):
    key_clicked = pyqtSignal(str)
    open_remap = pyqtSignal()
    open_zone_remap = pyqtSignal()
    mode_changed = pyqtSignal(str)          # 'single' | 'zone'
    enabled_changed = pyqtSignal(bool)      # 底栏「运行时启用键盘辅助」(本方案, 立即保存)
    zones_changed = pyqtSignal(list)

    def __init__(self, remaps=None, enabled=True, reserved=frozenset(), parent=None,
                 zones=None, mode='single', xmacros=None):
        super().__init__(parent)
        self._drag_pos = None
        self._xmacros = list(xmacros or [])
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
                            | Qt.WindowType.Tool)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self._init_ui()
        self.set_data(remaps, enabled, reserved, zones, mode)
        from views.ui_components import finish_dialog
        width = self._keyboard.width() + 88
        finish_dialog(self, (width, 680), actions=[self._remap_btn],
                      guidance=('悬停查看规则 · 点击键编辑', 'Hover for the rule · click a key to edit'))
        # 底栏右侧: 启用开关紧挨按钮 (与手柄 / 摄像头辅助同款)
        footer = getattr(self, '_ui_footer', None)
        if footer is not None and footer.layout() is not None:
            index = footer.layout().indexOf(self._remap_btn)
            footer.layout().insertWidget(index, self._enable)
            footer.layout().insertSpacing(index + 1, 12)
        self._apply_mode()

    # ── layout ──
    def _init_ui(self):
        fn = get_font()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        container = QFrame()
        container.setObjectName('kbov_container')
        container.setStyleSheet(f"QFrame#kbov_container {{ background: {C_PM_BG}; border-radius: 6px; border: 1px solid #444; }}")
        outer.addWidget(container)
        root = QVBoxLayout(container)
        root.setContentsMargins(20, 20, 20, 20)
        root.setSpacing(12)
        title_row = QHBoxLayout()
        title = QLabel(ui_text('我的键盘', 'My Keyboard'))
        title.setFont(_make_font(fn, 18, bold=True))
        title.setStyleSheet('color: white; background: transparent;')
        title_row.addWidget(title)
        title_row.addStretch()
        close = QPushButton('✕')
        close.setFixedSize(40, 40)
        close.clicked.connect(self.reject)
        title_row.addWidget(close)
        root.addLayout(title_row)

        mode_row = QHBoxLayout()
        self._mode_btns = {}
        for key, (zh, en) in (('single', ('单键映射模式', 'Single-key mapping')),
                              ('zone', ('区域映射模式', 'Zone mapping'))):
            button = QPushButton(ui_text(zh, en))
            button.setFixedHeight(34)
            button.setFont(_make_font(fn, 14, bold=True))
            button.clicked.connect(lambda _, k=key: self._on_mode(k))
            mode_row.addWidget(button)
            self._mode_btns[key] = button
        self._mode_seg = segmented_row(mode_row, self._mode_btns)
        self._mode_seg.setFixedWidth(max(b.fontMetrics().horizontalAdvance(b.text())
                                         for b in self._mode_btns.values()) * 2 + 88)
        mode_row.addStretch()
        root.addLayout(mode_row)

        self._intro = QLabel('')
        self._intro.setWordWrap(True)
        self._intro.setFont(_make_font(fn, 14))
        self._intro.setStyleSheet('color: #DDD; background: transparent;')
        root.addWidget(self._intro)
        self._hint = QLabel('')
        self._hint.setWordWrap(True)
        self._hint.setFont(_make_font(fn, 12))
        self._hint.setStyleSheet('color: #999; background: transparent;')
        root.addWidget(self._hint)
        # 启用开关: __init__ 把它挪到底栏
        self._enable = _CheckToggle(ui_text('运行时启用键盘辅助', 'Enable Keyboard Assist on run'), fn, True)
        self._enable.toggled = self._on_enable_toggled
        self._enable._lbl.setFont(_make_font(fn, 14, bold=True))
        self._enable.layout().takeAt(self._enable.layout().count() - 1)     # no trailing stretch in the footer

        frame = QFrame()
        frame.setObjectName('kbov_board')
        frame.setStyleSheet(f'QFrame#kbov_board {{ background: {RECESSED_BG}; border-radius: 8px; }}')
        board = QVBoxLayout(frame)
        board.setContentsMargins(16, 16, 16, 16)
        self._keyboard = KeyboardOverview()
        self._keyboard.key_clicked.connect(self.key_clicked.emit)
        self._keyboard.selection_changed.connect(self._update_zone_buttons)
        board.addWidget(self._keyboard, 0, Qt.AlignmentFlag.AlignCenter)
        root.addWidget(frame)

        # single-mode legend
        self._legend = QWidget()
        legend = QHBoxLayout(self._legend)
        legend.setContentsMargins(0, 0, 0, 0)
        legend.setSpacing(8)
        for style, text in ((f'background: {AMBER_BG};', ('运行时会改变', 'Changes while running')),
                            (f'border: 2px solid {AMBER_BG};', ('有映射但已停用', 'Remap switched off')),
                            ('background: #3A3A3A;', ('不改变', 'Unchanged'))):
            swatch = QLabel()
            swatch.setFixedSize(18, 18)
            swatch.setStyleSheet(style + ' border-radius: 4px;')
            legend.addWidget(swatch)
            label = QLabel(ui_text(*text))
            label.setFont(_make_font(fn, 12))
            label.setStyleSheet('color: #AAA; background: transparent;')
            legend.addWidget(label)
            legend.addSpacing(16)
        legend.addStretch()
        root.addWidget(self._legend)

        # zone-mode bar: zone chips + actions
        self._zone_bar = QWidget()
        bar = QVBoxLayout(self._zone_bar)
        bar.setContentsMargins(0, 0, 0, 0)
        bar.setSpacing(8)
        self._zone_chips = QHBoxLayout()
        self._zone_chips.setSpacing(10)
        bar.addLayout(self._zone_chips)
        actions = QHBoxLayout()
        self._zone_status = QLabel('')
        self._zone_status.setFont(_make_font(fn, 12))
        self._zone_status.setStyleSheet('color: #9CA3AF; background: transparent;')
        actions.addWidget(self._zone_status, 1)
        self._clear_btn = QPushButton(ui_text('清除选择', 'Clear Selection'))
        self._clear_btn.clicked.connect(lambda: self._keyboard.set_selection([]))
        self._delete_btn = QPushButton(ui_text('删除所选区域', 'Remove From Zones'))
        self._delete_btn.clicked.connect(self._delete_selected)
        self._set_btn = QPushButton(ui_text('设置所选区域', 'Set Selected Zone'))
        self._set_btn.clicked.connect(self._set_selected)
        self._set_btn.setStyleSheet(f'QPushButton {{ background: {AMBER_BG}; color: {AMBER_TEXT}; border: none; '
                                    f'border-radius: 6px; padding: 0 16px; font-weight: bold; }} '
                                    f'QPushButton:disabled {{ background: #3A3A3A; color: #777; }}')
        for button in (self._clear_btn, self._delete_btn, self._set_btn):
            button.setFixedHeight(36)
            actions.addWidget(button)
        bar.addLayout(actions)
        root.addWidget(self._zone_bar)
        root.addStretch()

        self._remap_btn = QPushButton(ui_text('打开单键映射', 'Open Single-Key Remap'))
        self._remap_btn.clicked.connect(
            lambda: (self.open_zone_remap if self.mode == 'zone' else self.open_remap).emit())
        root.addWidget(self._remap_btn)

    # ── data / mode ──
    def set_data(self, remaps=None, enabled=True, reserved=frozenset(), zones=None, mode='single'):
        self._remaps = list(remaps or [])
        self._enabled = enabled
        self._reserved = frozenset(reserved)
        self._zones = key_zones.normalize_zones(zones)
        self.mode = mode if mode in ('single', 'zone') else 'single'
        self._keyboard.set_data(self._remaps, enabled, self._reserved, self._zones, self.mode)
        self._enable.setChecked(enabled)
        if hasattr(self, '_ui_footer'):
            self._apply_mode()

    def set_remaps(self, remaps, enabled=True, reserved=frozenset()):
        self.set_data(remaps, enabled, reserved, self._zones, self.mode)

    def _on_enable_toggled(self):
        self._enabled = self._enable.isChecked()
        self._keyboard.set_data(self._remaps, self._enabled, self._reserved, self._zones, self.mode)
        self.enabled_changed.emit(self._enabled)

    def _on_mode(self, mode):
        if mode == self.mode:
            return
        self.mode = mode
        self._keyboard.set_data(self._remaps, self._enabled, self._reserved, self._zones, mode)
        self._apply_mode()
        self.mode_changed.emit(mode)

    def _apply_mode(self):
        zone = self.mode == 'zone'
        self._mode_seg.set_selected(self.mode)
        self._legend.setVisible(not zone)
        self._zone_bar.setVisible(zone)
        self._remap_btn.setText(ui_text('打开区域映射', 'Open Zone Remap') if zone
                                else ui_text('打开单键映射', 'Open Single-Key Remap'))
        if zone:
            self._intro.setText(ui_text('拖动框选一片键（点单个键可加入或移出），再点「设置所选区域」。按下区域里任意一个键，都等于按住它的目标。',
                                        'Drag to select a patch of keys (click toggles one key), then "Set Selected Zone". '
                                        'Pressing any key in a zone holds its target.'))
            self._hint.setText(ui_text('F1~F12 和蛋挞快捷键不能加入区域。很多键盘同时只能识别几个键，用手掌压下太多键可能丢键，建议用全键无冲的键盘。',
                                       'F1-F12 and TEGG Touch hotkeys cannot join a zone. Many keyboards only register a few keys at once; '
                                       'pressing too many with a palm may drop some.'))
            guidance = ui_text('框选 → 设置所选区域；Ctrl / Shift 加选', 'Select → Set Selected Zone; Ctrl / Shift adds')
        else:
            self._intro.setText(ui_text('这是你的物理键盘。标黄的键在蛋挞运行时会改变。',
                                        'This is your physical keyboard. Amber keys change while TEGG Touch runs.'))
            self._hint.setText(ui_text('建议不改 F1~F12：蛋挞的快捷键在这里（仍然可以改）。',
                                       'Better leave F1-F12 alone: TEGG Touch hotkeys live there (you still can).'))
            guidance = ui_text('悬停查看规则 · 点击键编辑', 'Hover for the rule · click a key to edit')
        if getattr(self, '_ui_guidance', None) is not None:
            self._ui_guidance.setText(guidance)
        self._rebuild_zone_chips()
        self._update_zone_buttons()

    # ── zones ──
    def _rebuild_zone_chips(self):
        while self._zone_chips.count():
            item = self._zone_chips.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        if not self._zones:
            empty = QLabel(ui_text('还没有区域。', 'No zones yet.'))
            empty.setStyleSheet('color: #888; background: transparent;')
            self._zone_chips.addWidget(empty)
        for zone in self._zones:
            chip = QLabel(f"  {action_text(zone['dst'])}  ·  "
                          + ui_text(f"{len(zone['keys'])} 个键", f"{len(zone['keys'])} keys") + '  ')
            chip.setFont(_make_font(get_font(), 12, bold=True))
            chip.setStyleSheet(f"background: {zone['color']}; color: #111; border-radius: 6px; padding: 4px 2px;")
            chip.setProperty('zone_id', zone['id'])
            self._zone_chips.addWidget(chip)
        self._zone_chips.addStretch()

    def _selection(self):
        return list(self._keyboard.selection)

    def _update_zone_buttons(self):
        selection = self._selection()
        usable = [k for k in selection if self._keyboard.zone_allowed(k)]
        self._set_btn.setEnabled(bool(usable))
        self._delete_btn.setEnabled(any(key_zones.zone_of(self._zones, k) for k in selection))
        self._clear_btn.setEnabled(bool(selection))
        if selection:
            skipped = len(selection) - len(usable)
            text = ui_text(f'已选 {len(selection)} 个键', f'{len(selection)} keys selected')
            if skipped:
                text += ui_text(f'（{skipped} 个不能加入区域，会跳过）',
                                f' ({skipped} cannot join a zone and will be skipped)')
            self._zone_status.setText(text)
        else:
            self._zone_status.setText(ui_text('先在键盘上框选一片键', 'Select some keys on the keyboard first'))

    def pick_target(self, current, count):
        """Ask for the zone target; separate so tests can replace it."""
        dialog = ZoneTargetDialog(current, count, self._xmacros, self)
        return dialog.value() if dialog.exec() == QDialog.DialogCode.Accepted else None

    def _set_selected(self):
        selection = self._selection()
        usable = {k for k in selection if self._keyboard.zone_allowed(k)}
        current = next((z['dst'] for z in self._zones if set(z['keys']) == usable), '')
        dst = self.pick_target(current, len(usable))
        if not dst:
            return
        self._zones, _skipped = key_zones.assign(self._zones, selection, dst, self._reserved)
        self._after_zone_change()

    def _delete_selected(self):
        self._zones = key_zones.remove_keys(self._zones, self._selection())
        self._after_zone_change()

    def _after_zone_change(self):
        self._keyboard.set_data(self._remaps, self._enabled, self._reserved, self._zones, self.mode)
        self._keyboard.set_selection([])
        self._rebuild_zone_chips()
        self._update_zone_buttons()
        self.zones_changed.emit([dict(z) for z in self._zones])

    # ── frameless drag (title area) ──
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


class KeyPickerDialog(QDialog):
    """框选按键: pick the keys of one zone on the keyboard (other zones shown for context)."""

    def __init__(self, selected=(), other_zones=(), reserved=frozenset(), parent=None):
        super().__init__(parent)
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
                            | Qt.WindowType.Tool)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        fn = get_font()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        container = QFrame()
        container.setObjectName('keypick_container')
        container.setStyleSheet(f"QFrame#keypick_container {{ background: {C_PM_BG}; border-radius: 6px; border: 1px solid #444; }}")
        outer.addWidget(container)
        root = QVBoxLayout(container)
        root.setContentsMargins(20, 20, 20, 20)
        root.setSpacing(12)
        title_row = QHBoxLayout()
        title = QLabel(ui_text('框选按键', 'Select Keys'))
        title.setFont(_make_font(fn, 18, bold=True))
        title.setStyleSheet('color: white; background: transparent;')
        title_row.addWidget(title)
        title_row.addStretch()
        close = QPushButton('✕')
        close.setFixedSize(40, 40)
        close.clicked.connect(self.reject)
        title_row.addWidget(close)
        root.addLayout(title_row)
        hint = QLabel(ui_text('拖动框选（Ctrl / Shift 加选），点单个键加入或移出。彩色的是其他区域，选进来会从原区域移出；灰色的键不能加入。',
                              'Drag to select (Ctrl / Shift adds), click a key to toggle. Coloured keys belong to other zones '
                              'and will move here; grey keys cannot join.'))
        hint.setWordWrap(True)
        hint.setFont(_make_font(fn, 13))
        hint.setStyleSheet('color: #DDD; background: transparent;')
        root.addWidget(hint)
        frame = QFrame()
        frame.setObjectName('keypick_board')
        frame.setStyleSheet(f'QFrame#keypick_board {{ background: {RECESSED_BG}; border-radius: 8px; }}')
        board = QVBoxLayout(frame)
        board.setContentsMargins(16, 16, 16, 16)
        self.keyboard = KeyboardOverview()
        self.keyboard.set_data([], True, reserved, list(other_zones), 'zone')
        self.keyboard.set_selection([k for k in selected if self.keyboard.zone_allowed(k)])
        board.addWidget(self.keyboard, 0, Qt.AlignmentFlag.AlignCenter)
        root.addWidget(frame)
        root.addStretch()
        self._ok = QPushButton(ui_text('确定', 'OK'))
        self._ok.clicked.connect(self.accept)
        self._save_btn = self._ok
        root.addWidget(self._ok)
        from views.ui_components import finish_dialog
        finish_dialog(self, (self.keyboard.width() + 88, 560), actions=[self._ok])

    def keys(self) -> list:
        return [k for k in self.keyboard.selection if self.keyboard.zone_allowed(k)]
