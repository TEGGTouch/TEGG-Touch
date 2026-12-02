"""
TEGG Touch - views/zone_remap_dialog.py
「区域映射」: the zone counterpart of the single-key remap dialog.

Same three-column dialog (it subclasses KeyRemapDialog): zone list | editor | target
palette, same footer and the same read-only status line at the top. Differences:
  - the source is a set of keys: press physical keys to add / remove them (capture
    stays on until clicked again), or 「框选按键…」 to drag-select on a keyboard;
  - no behaviour choice: a zone always holds its target while any of its keys is down;
  - F1-F12 and TEGG Touch hotkeys cannot join; a key moved into one zone leaves the
    others; 「恢复默认区域」 restores the default big-board layout.
Single-key and zone mapping are mutually exclusive; 「我的键盘」 picks the active one.
"""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor, QIcon, QPixmap
from PyQt6.QtWidgets import (QDialog, QFrame, QHBoxLayout, QLabel, QListWidgetItem, QPushButton,
                             QVBoxLayout, QWidget)

from core import key_zones, keyboard_hook
from core.i18n import get_font, t
from views.button_editor_dialog import TagInput
from views.key_remap_dialog import (C_ACCENT, C_ACCENT_H, C_AMBER, C_CLOSE, C_CLOSE_H, C_GRAY_H,
                                    KeyRemapDialog, _make_font)
from views.keyboard_overview_dialog import KeyPickerDialog, key_label
from views.ui_components import ui_text


def _swatch(color: str) -> QIcon:
    pixmap = QPixmap(14, 14)
    pixmap.fill(QColor(color))
    return QIcon(pixmap)


class ZoneRemapDialog(KeyRemapDialog):
    STATUS_NAME = ('区域映射', 'Zone remap')
    STATUS_OTHER = ('单键映射', 'single-key remap')
    CAPTURE_TIMEOUT_MS = 30000

    def __init__(self, zones=None, parent=None, xmacros=None, apps=None, recenter_targets=None,
                 active=True, reserved=frozenset()):
        self._reserved = frozenset(reserved)
        items = [dict(z) for z in key_zones.normalize_zones(zones)]
        super().__init__(key_remaps=items, parent=parent, xmacros=xmacros, apps=apps,
                         recenter_targets=recenter_targets, active=active)
        for label in self.findChildren(QLabel):
            if label.text() == t('key_remap.title'):
                label.setText(ui_text('区域映射', 'Zone Remap'))
        for button in getattr(self, '_ui_actions', []):
            if button.text() == t('key_remap.add'):
                button.setText(ui_text('+ 新增区域', '+ Add Zone'))
        if getattr(self, '_ui_guidance', None) is not None:
            self._ui_guidance.setText(ui_text('① 选择或新增区域 → ② 加入按键 → ③ 设置目标',
                                              '1 Select or add a zone → 2 Add keys → 3 Set the target'))
        reset = QPushButton(ui_text('恢复默认区域', 'Restore Default Zones'))
        reset.setFixedHeight(34)
        reset.setCursor(Qt.CursorShape.PointingHandCursor)
        reset.setToolTip(ui_text('左侧几键 A、右侧几键 D、中间第 1~2 行 W、第 3~4 行 S',
                                 'Left keys A, right keys D, middle rows 1-2 W, rows 3-4 S'))
        reset.clicked.connect(self._reset_default)
        self._list.parentWidget().layout().addWidget(reset)
        self._reset_btn = reset
        # 两行显示 (目标 + 键数 / 按键预览), 不出横向滚动条
        self._list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._list.setTextElideMode(Qt.TextElideMode.ElideRight)
        self._rebuild_list()
        if self._remaps:
            self._list.setCurrentRow(0)

    # ── editor column ──
    def _build_col2_editor(self, fn):
        self._mode_btns = {}
        self._current_mode = 'hold'
        wrap = QWidget()
        wrap.setStyleSheet('background: transparent;')
        v = QVBoxLayout(wrap)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        self._editor_hint = QLabel(ui_text('选择左侧一个区域，或点「+ 新增区域」。', 'Select a zone on the left or add one.'))
        self._editor_hint.setFont(_make_font(fn, 14))
        self._editor_hint.setStyleSheet('color: #666; background: transparent;')
        self._editor_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._editor_hint.setWordWrap(True)
        v.addWidget(self._editor_hint, 1)

        self._editor_form = QWidget()
        self._editor_form.setStyleSheet('background: transparent;')
        form = QVBoxLayout(self._editor_form)
        form.setContentsMargins(0, 0, 0, 0)
        form.setSpacing(12)
        self._keys_title = QLabel('')
        self._keys_title.setFont(_make_font(fn, 14))
        self._keys_title.setStyleSheet('color: #E0E0E0; background: transparent;')
        form.addWidget(self._keys_title)
        box = QFrame()
        box.setObjectName('zone_keys_box')
        box.setStyleSheet('QFrame#zone_keys_box { background: #2A2A2A; border-radius: 6px; }')
        box_lay = QVBoxLayout(box)
        box_lay.setContentsMargins(10, 8, 10, 8)
        self._keys_view = QLabel('')
        self._keys_view.setWordWrap(True)
        self._keys_view.setMinimumHeight(64)
        self._keys_view.setFont(_make_font(fn, 13, bold=True))
        self._keys_view.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        box_lay.addWidget(self._keys_view)
        form.addWidget(box)
        row = QHBoxLayout()
        row.setSpacing(8)
        self._src_btn = QPushButton()
        self._src_btn.setFixedHeight(40)
        self._src_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._src_btn.setFont(_make_font(fn, 13, bold=True))
        self._src_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._src_btn.clicked.connect(self._on_capture_clicked)
        row.addWidget(self._src_btn, 1)
        pick = QPushButton(ui_text('框选按键…', 'Select Keys…'))
        pick.setFixedHeight(40)
        pick.setCursor(Qt.CursorShape.PointingHandCursor)
        pick.setFont(_make_font(fn, 13))
        pick.setStyleSheet(f'QPushButton {{ background: #3A3A3A; color: #EEE; border: none; border-radius: 6px; }} '
                           f'QPushButton:hover {{ background: {C_GRAY_H}; }}')
        pick.clicked.connect(self._open_picker)
        row.addWidget(pick, 1)
        self._pick_btn = pick
        form.addLayout(row)

        dst_lbl = QLabel(ui_text('目标（按下区域里任意一个键时触发）', 'Target (triggered by any key in the zone)'))
        dst_lbl.setFont(_make_font(fn, 14))
        dst_lbl.setStyleSheet('color: #E0E0E0; background: transparent;')
        form.addWidget(dst_lbl)
        self._dst_input = TagInput(initial_value='', accent_color=C_AMBER, tag_text_color='#1A1A1A')
        self._dst_input.setMinimumHeight(42)
        self._dst_input.focusChanged.connect(self._on_focus_changed)
        form.addWidget(self._dst_input)
        note = QLabel(ui_text('区域固定为「按住」：区域里任意一个键按着，目标就保持按住，全部松开才松开。'
                              'F1~F12 和蛋挞快捷键不能加入区域。',
                              'Zones always hold: the target stays down while any key of the zone is down. '
                              'F1-F12 and TEGG Touch hotkeys cannot join a zone.'))
        note.setWordWrap(True)
        note.setFont(_make_font(fn, 12))
        note.setStyleSheet('color: #777; background: transparent;')
        form.addWidget(note)
        self._row_enable_cb = None
        form.addStretch()

        del_save_row = QHBoxLayout()
        del_save_row.setSpacing(8)
        del_btn = QPushButton(t('key_remap.delete'))
        del_btn.setFixedHeight(40)
        del_btn.setStyleSheet(f'QPushButton {{ background: {C_CLOSE}; color: #FFF; border: none; border-radius: 6px; }} '
                              f'QPushButton:hover {{ background: {C_CLOSE_H}; }}')
        del_btn.clicked.connect(self._on_delete)
        del_save_row.addWidget(del_btn, 1)
        save_btn = QPushButton(t('key_remap.save'))
        save_btn.setFixedHeight(40)
        save_btn.setStyleSheet(f'QPushButton {{ background: {C_ACCENT}; color: #1A1A1A; border: none; border-radius: 6px; }} '
                               f'QPushButton:hover {{ background: {C_ACCENT_H}; }}')
        save_btn.clicked.connect(self._on_save)
        del_save_row.addWidget(save_btn, 1)
        form.addLayout(del_save_row)
        v.addWidget(self._editor_form)
        self._editor_form.setVisible(False)
        self._update_src_btn()
        return wrap

    # ── helpers ──
    def _current(self):
        return self._remaps[self._current_idx] if 0 <= self._current_idx < len(self._remaps) else None

    def _ensure_colors(self):
        used = []
        for zone in self._remaps:
            if zone.get('color') not in key_zones.ZONE_COLORS or zone.get('color') in used:
                zone['color'] = key_zones.next_color([{'color': c} for c in used])
            used.append(zone['color'])

    def _move_keys_into(self, zone, keys):
        """Keys put into `zone` leave every other zone (one zone per key)."""
        keys = [k for k in dict.fromkeys(keys) if key_zones.allowed(k, self._reserved)]
        for other in self._remaps:
            if other is not zone:
                other['keys'] = [k for k in other.get('keys', []) if k not in keys]
        zone['keys'] = keys

    # ── list ──
    def _display_name(self, r: dict) -> str:
        keys = r.get('keys') or []
        from views.keyboard_overview_dialog import action_text
        dst = action_text(r.get('dst', '')) or ui_text('未设置目标', 'no target')
        head = f'→ {dst}   ' + ui_text(f'{len(keys)} 个键', f'{len(keys)} keys')
        if not keys:
            return head + '\n' + ui_text('还没有按键', 'no keys yet')
        shown = ' '.join(key_label(k) for k in keys[:6])
        return head + '\n' + shown + (' …' if len(keys) > 6 else '')

    def _rebuild_list(self):
        self._ensure_colors()
        self._list.blockSignals(True)
        self._list.clear()
        for zone in self._remaps:
            self._list.addItem(QListWidgetItem(_swatch(zone['color']), self._display_name(zone)))
        self._list.blockSignals(False)

    def _refresh_current_item(self):
        for index, zone in enumerate(self._remaps):
            if index < self._list.count():
                self._list.item(index).setText(self._display_name(zone))
        self._update_src_btn()

    # ── editor ──
    def _update_src_btn(self):
        zone = self._current()
        keys = zone.get('keys', []) if zone else []
        if hasattr(self, '_keys_title'):
            self._keys_title.setText(ui_text(f'区域里的按键（{len(keys)} 个）', f'Keys in this zone ({len(keys)})'))
            self._keys_view.setText('  '.join(key_label(k) for k in keys) if keys else
                                    ui_text('还没有按键。按物理键添加，或框选按键。', 'No keys yet. Press keys or select them.'))
            color = zone.get('color', '#888') if zone else '#888'
            self._keys_view.setStyleSheet(f'color: {color}; background: transparent;')
        if self._capturing:
            self._src_btn.setText(ui_text('正在捕获：按键加入/再按移出（点此结束）', 'Capturing: press to add / again to remove (click to stop)'))
            self._src_btn.setStyleSheet(f'QPushButton {{ background: #2A2A2A; color: {C_ACCENT}; '
                                        f'border: 2px dashed {C_ACCENT}; border-radius: 6px; }}')
        else:
            self._src_btn.setText(ui_text('按物理键添加 / 移出', 'Press Keys to Add / Remove'))
            self._src_btn.setStyleSheet(f'QPushButton {{ background: #3A3A3A; color: #EEE; border: none; border-radius: 6px; }} '
                                        f'QPushButton:hover {{ background: {C_GRAY_H}; }}')

    def _poll_capture(self):
        if not self._capturing:
            return
        name = keyboard_hook.poll_captured()
        zone = self._current()
        if not name or zone is None:
            return
        keys = list(zone.get('keys', []))
        if name in keys:
            keys.remove(name)
        elif key_zones.allowed(name, self._reserved):
            keys.append(name)
        self._move_keys_into(zone, keys)
        self._refresh_current_item()       # capture stays on until clicked again

    def _open_picker(self):
        zone = self._current()
        if zone is None:
            return
        if self._capturing:
            self._stop_capture()
        others = [z for z in self._remaps if z is not zone and z.get('keys') and z.get('dst')]
        dialog = KeyPickerDialog(zone.get('keys', []), others, self._reserved, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.apply_picked(dialog.keys())

    def apply_picked(self, keys):
        zone = self._current()
        if zone is None:
            return
        self._move_keys_into(zone, keys)
        self._refresh_current_item()

    def _load_to_editor(self, r: dict):
        self._dst_input.set_value(str(r.get('dst', '') or ''))
        self._update_src_btn()

    def _pull_editor(self):
        zone = self._current()
        if zone is not None:
            zone['dst'] = self._dst_input.get_value()

    def _on_add(self):
        zone = {'keys': [], 'dst': '', 'mode': 'hold'}
        self._remaps.append(zone)
        self._rebuild_list()
        self._list.setCurrentRow(len(self._remaps) - 1)
        self._on_capture_clicked()

    def _reset_default(self):
        if self._capturing:
            self._stop_capture()
        self._remaps = [dict(z) for z in key_zones.default_zones()]
        self._current_idx = -1
        self._rebuild_list()
        self._list.setCurrentRow(0)

    def _on_save(self):
        if self._capturing:
            self._stop_capture()
        self._pull_editor()
        self._result = key_zones.normalize_zones(
            [{'id': z.get('id'), 'color': z.get('color'), 'keys': z.get('keys', []), 'dst': z.get('dst', '')}
             for z in self._remaps])
        self.settings_saved.emit()
        self.accept()

    def get_result(self):
        return {'key_zones': getattr(self, '_result', [])}
