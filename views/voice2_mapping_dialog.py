"""
TEGG Touch - views/voice2_mapping_dialog.py
「语音映射」(语音V2): the phrases of the global voice library, mapped to keys for THIS profile.

Built on VoiceSettingsDialog so adding a mapping works exactly like today's voice editor (same trigger
card, key palette, macros, apps, recenter). Differences:
  - the list is the voice library (every phrase is recorded); unmapped ones show 缺指令
  - 「口令要做什么」: 触发按键 / 回中 / 取消操作 (release the last / every key a voice command pressed)
  - 动作 has a fourth choice 「自动」: short sound = click, long sound = press, released when the sound ends
    (按到发音结束) or by 取消操作 (长按)
  - 「新建口令」 writes phrases (one per line) and records them 3 times each; only recorded ones are added
  - 「从库中删除」 at the bottom of the editor column (confirmed) removes the phrase and its recordings
  - the recognition-settings row is replaced by the V2 notes, 录音语言 (中文 | English) and the ambient clip;
    only phrases of the recording language are listed, saving keeps the other language's bindings
"""
from __future__ import annotations

from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from core import voice_library as vl
from views.button_editor_dialog import C_CLOSE, C_CLOSE_H
from views.gamepad_assist_setup_dialog import PRIMARY_BTN, SECONDARY_BTN
from views.key_remap_dialog import _make_font
from views.ui_components import ui_text
from views.voice_settings_dialog import VoiceSettingsDialog
from views import voice2_dialogs as v2d

MISSING = ('缺指令', 'No key')
PENDING = ('待补录', 'Needs recording')
PENDING_TIP = ('本机还没有这句口令的录音：点「补录」录 3 遍，或先在「语音库」导入语音库。',
               'No recordings of this phrase on this computer: press Record (3 takes), or import a voice library first.')
CANCEL_LABELS = {'last': ('取消上一个按下的操作', 'Cancel the last held action'),
                 'all': ('取消所有正在按下的操作', 'Cancel every held action')}
CANCEL_TAGS = {'last': ('取消上一个', 'Cancel last'), 'all': ('取消全部', 'Cancel all')}
HOLD_NAMES = {'voice': ('发音结束时', 'When the sound ends'), 'cancel': ('说「取消」时', 'At "Cancel"'),
              'time': ('一段时间后', 'After a while')}
LONG_NAMES = {'press': ('按住', 'Hold'), 'repeat': ('连击', 'Repeat')}
LONG_LEVEL_NAMES = {'fast': ('更快按住', 'Faster'), 'normal': ('默认', 'Default'), 'stable': ('不易误按', 'Steadier')}
SLIDER_QSS = (f"QSlider::groove:horizontal {{ background: #202020; height: 8px; border-radius: 3px; }} "
              f"QSlider::sub-page:horizontal {{ background: {v2d.GREEN}; border-radius: 3px; }} "
              f"QSlider::add-page:horizontal {{ background: #202020; border-radius: 3px; }} "
              f"QSlider::handle:horizontal {{ background: #DDD; border: none; width: 16px; height: 16px; "
              f"margin: -4px 0; border-radius: 8px; }} "
              f"QSlider::handle:horizontal:hover {{ background: {v2d.GREEN}; }}")


class Voice2MappingDialog(VoiceSettingsDialog):
    library_changed = pyqtSignal()
    SHOW_RECOGNITION = True     # the top row carries the V2 notes + ambient status
    DELETE_IN_FOOTER = True     # the footer keeps it, renamed 「清除按键」; 「从库中删除」 is in the editor column
    COL1_W = 220                # list / editor / key palette: the editor gets the width the
    COL2_W = 450                # recording row needs, the key palette (stretch) gives it up

    def __init__(self, config, profiles, parent=None, xmacros=None, apps=None, recenter_targets=None):
        self._lib = vl.load()
        self._profiles = profiles
        self._lang = vl.current_lang(self._lib)
        config = dict(config or {}, voice2_bindings=dict((config or {}).get('voice2_bindings') or {}))
        vl.resolve(config, self._lib)                  # moved from another computer: same text = same phrase
        self._all_binds = vl.bindings(config)          # every language; the dialog edits one at a time
        self._phrases = vl.phrases_of(config)          # words of mapped phrases (待补录 ones have no recordings)
        commands = self._commands_for(self._lang)
        super().__init__(commands, config.get('voice_language'), None, parent, xmacros=xmacros,
                         voice_auto_start=config.get('voice_auto_start', True), apps=apps,
                         recenter_targets=recenter_targets)
        self._adapt_ui()
        if not vl.has_ambient(self._lib):
            QTimer.singleShot(250, self._ask_ambient)

    def _commands_for(self, lang):
        out = []
        for e in vl.entries_of(self._lib, lang):
            b = self._all_binds.get(e['id'], {})
            cmd = {'id': e['id'], 'phrase': e['text'], 'keys': b.get('keys', ''), 'action': b.get('action', 'click')}
            if b.get('mode'):
                cmd['mode'] = b['mode']
            if b.get('recenter_target'):
                cmd['recenter_target'] = b['recenter_target']
            for k in ('hold', 'long', 'repeat_ms', 'stop_s', 'click_ms'):
                if k in b:
                    cmd[k] = b[k]
            out.append(cmd)
        for p in vl.pending({'voice2_bindings': self._all_binds, vl.PHRASES_KEY: self._phrases}, self._lib, lang):
            b = self._all_binds.get(p['id'], {})       # 待补录: mapped here, recordings not on this computer
            cmd = {'id': p['id'], 'phrase': p['text'], 'pending': True}
            cmd.update({k: b[k] for k in ('keys', 'action', 'mode', 'recenter_target', 'hold', 'long',
                                          'repeat_ms', 'stop_s', 'click_ms') if k in b})
            cmd.setdefault('keys', '')
            cmd.setdefault('action', 'click')
            out.append(cmd)
        return out

    def _is_pending(self, cmd):
        return bool(cmd and cmd.get('pending')) and vl.find(self._lib, cmd.get('id')) is None

    @staticmethod
    def _binding_of(c):
        keys = (c.get('keys') or '').strip()
        if not keys:
            return None
        b = {'keys': keys, 'action': c.get('action', 'click')}
        if c.get('mode'):
            b['mode'] = c['mode']
        if c.get('recenter_target'):
            b['recenter_target'] = c['recenter_target']
        if b['action'] in ('click', 'auto') and isinstance(c.get('click_ms'), int):
            b['click_ms'] = c['click_ms']
        if b['action'] == 'auto':
            b['hold'] = c.get('hold', 'voice')
            b['long'] = c.get('long', 'press')
            if b['long'] == 'repeat' and isinstance(c.get('repeat_ms'), int):
                b['repeat_ms'] = c['repeat_ms']
            if b['hold'] == 'time' and isinstance(c.get('stop_s'), (int, float)):
                b['stop_s'] = float(c['stop_s'])
        return b

    def _stash(self):
        """current language's edits -> self._all_binds"""
        self._pull_editor_to_command()
        for c in self._commands:
            b = self._binding_of(c) if c.get('id') else None
            if b:
                self._all_binds[c['id']] = b
            elif c.get('id'):
                self._all_binds.pop(c['id'], None)

    # ── layout changes over the V1 editor ──
    def _build_bottom_status(self, fn):
        """V2 top row: what V2 does + ambient clip. (The microphone is picked on the toolbar's voice page.)"""
        row = QHBoxLayout()
        row.setSpacing(16)
        left = QVBoxLayout()
        left.setSpacing(4)
        line1 = QLabel(ui_text('用你自己的声音识别：每句口令都录了 3 遍，口音、方言也能认。',
                               'Recognises your own voice: every phrase is recorded 3 times, any accent works.'))
        line1.setWordWrap(True)
        line1.setFont(_make_font(fn, 13))
        line1.setStyleSheet('color: #DDD; background: transparent;')
        left.addWidget(line1)
        note = QLabel(ui_text('声音是通用的，所有方案共用；每个方案在这里配自己的按键。',
                              'Phrases are shared by every profile; each profile maps its own keys here.'))
        note.setFont(_make_font(fn, 12))
        note.setStyleSheet('color: #999; background: transparent;')
        left.addWidget(note)
        row.addLayout(left, 1)
        # 录音语言 (默认跟随界面; 改过就按改的), then 环境音: 状态 + 按钮, 右对齐
        lang_lbl = QLabel(ui_text('录音语言', 'Recording language'))
        lang_lbl.setFont(_make_font(fn, 12))
        lang_lbl.setStyleSheet('color: #CCC; background: transparent;')
        row.addWidget(lang_lbl, 0, Qt.AlignmentFlag.AlignVCenter)
        self._lang_seg = v2d.lang_switch(fn, self._lang, self._on_lang_pick, width=180)
        row.addWidget(self._lang_seg, 0, Qt.AlignmentFlag.AlignVCenter)
        row.addSpacing(8)
        # 环境音: 状态 + 按钮, 右对齐 (最早的样子)
        self._amb_lbl = QLabel('')
        self._amb_lbl.setFont(_make_font(fn, 12))
        row.addWidget(self._amb_lbl, 0, Qt.AlignmentFlag.AlignVCenter)
        self._amb_btn = QPushButton('')
        self._amb_btn.setFixedHeight(32)
        self._amb_btn.setFont(_make_font(fn, 13))
        self._amb_btn.setStyleSheet(SECONDARY_BTN)
        self._amb_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._amb_btn.setToolTip(ui_text('录 10 秒你平时玩游戏时的环境声音（不说话），减少误触',
                                         'Record 10 s of your usual background sound (no talking) to cut false triggers'))
        self._amb_btn.clicked.connect(self._record_ambient)
        row.addWidget(self._amb_btn, 0, Qt.AlignmentFlag.AlignVCenter)
        # attributes the V1 code reads (运行时启用语音 is mounted in the footer by the base class)
        self._mic_devices = []
        return row

    def _adapt_ui(self):
        from core.i18n import get_font, t
        fn = get_font()
        for lbl in self.findChildren(QLabel):
            if lbl.text() == t('voice_dialog.title'):
                lbl.setText(ui_text('语音映射 · V2（推荐）', 'Voice Mapping · V2 (recommended)'))
            elif lbl.text() in ('识别设置', 'Recognition settings'):
                lbl.hide()                      # one row saved: V2 is in the title
            elif lbl.text() in ('指令列表', 'Commands'):
                lbl.setText(ui_text('口令列表', 'Phrases'))
            elif lbl.text() == t('voice_dialog.phrase'):
                lbl.setText(ui_text('口令（在语音库里改名）', 'Phrase (rename in the library)'))
            elif lbl.text().startswith('① 选择指令') or lbl.text().startswith('1 Select a command'):
                lbl.setText(ui_text('① 选择口令 → ② 选它要做什么 → ③ 保存',
                                    '1 Pick a phrase → 2 Choose what it does → 3 Save'))
        for b in self.findChildren(QPushButton):
            if b.text() == t('voice_dialog.add_command'):
                b.setText(ui_text('+ 新建口令', '+ New Phrases'))
            elif b.text() == t('voice_dialog.copy'):
                b.hide()
            elif b.text() == t('voice_dialog.delete_command'):
                b.setText(ui_text('清除按键', 'Clear Key'))
        self._phrase_edit.setReadOnly(True)
        self._phrase_edit.setToolTip(ui_text('口令在「语音库」里改名或删除', 'Rename or delete phrases in the Voice Library'))
        self._short_phrase_hint.hide()
        # recording row under the phrase
        form = self._editor_form.layout()
        rec = QWidget()
        rec.setStyleSheet('background: transparent;')
        r = QHBoxLayout(rec)
        r.setContentsMargins(0, 0, 0, 0)
        r.setSpacing(8)
        self._rec_lbl = QLabel('')
        self._rec_lbl.setFont(_make_font(fn, 13))
        self._rec_lbl.setWordWrap(True)          # never widens the column
        self._rec_lbl.setMinimumWidth(0)
        r.addWidget(self._rec_lbl, 1)
        self._play_btn = QPushButton(ui_text('回放', 'Play'))
        self._rec_btn = QPushButton(ui_text('录音', 'Record'))
        for b, style in ((self._play_btn, SECONDARY_BTN), (self._rec_btn, PRIMARY_BTN)):
            b.setFixedHeight(32)
            b.setFixedWidth(76)
            b.setStyleSheet(style)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            r.addWidget(b)
        self._play_btn.clicked.connect(self._play_current)
        self._rec_btn.clicked.connect(self._record_current)
        idx = form.indexOf(self._short_phrase_hint)
        form.insertWidget(idx + 1 if idx >= 0 else 2, rec)
        self._add_action_parts(fn, form)
        from views.voice2_widgets import PhraseDelegate
        from views.voice_settings_dialog import _ICON_FONT
        self._cmd_list.setItemDelegate(PhraseDelegate(_ICON_FONT, fn, self._cmd_list))
        lst = self._cmd_list

        # tight list: 6 px between the items and the scrollbar, no extra gutter around the column
        from PyQt6.QtWidgets import QAbstractScrollArea
        lst.setProperty('ui_scroll_gap', 6)
        lst.setViewportMargins(0, 0, 6, 0)
        outer = lst.parentWidget()
        while outer is not None and not isinstance(outer, QAbstractScrollArea):
            outer = outer.parentWidget()
        if outer is not None and outer is not self:
            outer.setProperty('ui_scroll_gap', 0)
            outer.setViewportMargins(0, 0, 0, 0)

        def tight_margin(*_a, _l=lst):
            r = 0
            if r != _l._sb_margin:
                _l._sb_margin = r
                _l.setStyleSheet(_l._base_qss + f"\nQListWidget::item {{ margin: 0px {r}px 5px 0px; }}")
        lst._refresh_sb_margin = tight_margin
        lst._sb_margin = -1
        tight_margin()
        self._refresh_ambient()
        self._rebuild_command_list()
        if self._commands:
            self._cmd_list.setCurrentRow(max(0, self._current_idx))
        self._refresh_recording()

    def _add_action_parts(self, fn, form):
        """「口令要做什么」 above the cards, a third card 「取消操作」, 「从库中删除」 at the bottom."""
        from PyQt6.QtWidgets import QStackedWidget
        from views.ui_components import segmented_row
        self._add_auto_action(fn)
        what = QLabel(ui_text('口令要做什么', 'What should this phrase do?'))
        what.setFont(_make_font(fn, 14))
        what.setStyleSheet('color: #E0E0E0; background: transparent;')
        form.insertWidget(form.indexOf(self._cards['key']['frame']), what)
        body = QWidget()
        body.setStyleSheet('background: transparent;')
        v = QVBoxLayout(body)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(10)
        desc = QLabel(ui_text('不管上一个操作是什么，说这句就取消它。比如「走」设成按下，就会一直走；说这句就松开，'
                              '不走了。说过走、左还是右，都能用它取消。',
                              'Whatever the last action was, saying this cancels it. If "walk" is set to Hold you keep '
                              'walking; say this and the key is released. Works after walk, left, right or any other.'))
        desc.setWordWrap(True)
        desc.setFont(_make_font(fn, 12))
        desc.setStyleSheet('color: #AAA; background: transparent;')
        v.addWidget(desc)
        row = QHBoxLayout()
        row.setSpacing(6)
        self._cancel_btns = {}
        for scope in vl.CANCEL_SCOPES:
            b = QPushButton(ui_text(*CANCEL_LABELS[scope]))
            b.setFixedHeight(34)
            b.setFont(_make_font(fn, 13))
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            b.clicked.connect(lambda _, sc=scope: self._on_cancel_scope(sc))
            row.addWidget(b)
            self._cancel_btns[scope] = b
        self._cancel_segments = segmented_row(row, self._cancel_btns)
        v.addLayout(row)
        self._cancel_scope = 'last'
        self._cancel_segments.set_selected('last')
        card = self._build_behavior_card(fn, 'cancel', ui_text('取消操作', 'Cancel Action'), body)
        form.insertWidget(form.indexOf(self._cards['recenter']['frame']) + 1, card)
        # right column for 取消操作: nothing to pick
        hint = QLabel(ui_text('取消操作不用选按键：它松开语音按下、还没松开的键。',
                              'Cancel Action needs no key: it releases keys a voice command is holding.'))
        hint.setWordWrap(True)
        hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        hint.setFont(_make_font(fn, 13))
        hint.setStyleSheet('color: #777; background: transparent; padding: 24px;')
        self._col3_stack.addWidget(hint)                      # 2 取消操作
        # 从库中删除: bottom of the editor column
        self._lib_del_btn = QPushButton(ui_text('从库中删除', 'Delete from Library'))
        self._lib_del_btn.setFixedHeight(36)
        self._lib_del_btn.setFont(_make_font(fn, 13))
        self._lib_del_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._lib_del_btn.setToolTip(ui_text('删除这句口令和它的录音（所有方案共用）',
                                             'Delete this phrase and its recordings (shared by every profile)'))
        self._lib_del_btn.setStyleSheet(f'QPushButton {{ background: transparent; color: #F87171; border: 1px solid {C_CLOSE}; '
                                        f'border-radius: 6px; }} QPushButton:hover {{ background: {C_CLOSE_H}; color: #FFF; }}')
        self._lib_del_btn.clicked.connect(self._delete_from_library)
        form.addWidget(self._lib_del_btn)
        self._refresh_cards()

    def _add_auto_action(self, fn):
        """动作: 点击 | 按下 | 自动 | 释放, a permanent note on 自动, and (自动 only) what a long sound does"""
        from core.i18n import t
        from views.ui_components import SegmentedControl
        kform = self._key_config_box.layout()
        row = next((kform.itemAt(i).layout() for i in range(kform.count())
                    if kform.itemAt(i).layout() is not None and kform.itemAt(i).layout().indexOf(self._action_segments) >= 0), None)
        btns = {}
        for key, label in (('click', t('voice_dialog.action_click')), ('press', t('voice_dialog.action_press')),
                           ('auto', ui_text('自动', 'Auto')), ('release', t('voice_dialog.action_release'))):
            b = QPushButton(label)
            b.setFixedHeight(34)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setFont(_make_font(fn, 13))
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            b.clicked.connect(lambda _, k=key: self._on_action_clicked(k))
            btns[key] = b
        seg = SegmentedControl(btns)
        seg.set_accent(v2d.GREEN, '#000000')
        if row is not None:
            old = self._action_segments
            row.replaceWidget(old, seg)
            old.hide()
            old.deleteLater()
        self._action_btns, self._action_segments = btns, seg
        self._auto_note = QLabel(ui_text('自动：短音点一下，拖长音执行下面的长音效果。',
                                         'Auto: a short sound clicks, a drawn-out sound runs the long effect below.'))
        self._auto_note.setWordWrap(True)
        self._auto_note.setFont(_make_font(fn, 12))
        self._auto_note.setStyleSheet('color: #999; background: transparent;')
        kform.addWidget(self._auto_note)
        # 点击 / 自动的短音: 按住多久
        self._click_row, self._click_title, self._click_slider, self._click_val = self._slider_row(
            fn, ui_text('按住', 'Hold'), *vl.CLICK_MS, 10, self._on_click_ms)
        kform.addWidget(self._click_row)
        # 自动: 长音效果 + 停止条件
        self._long_box = QWidget()
        self._long_box.setStyleSheet('background: transparent;')
        lb = QVBoxLayout(self._long_box)
        lb.setContentsMargins(0, 2, 0, 0)
        lb.setSpacing(8)
        self._long_seg = self._seg_row(lb, fn, ui_text('长音', 'Long'), LONG_NAMES, self._on_long)
        self._repeat_row, _, self._repeat_slider, self._repeat_val = self._slider_row(
            fn, ui_text('连击间隔', 'Interval'), *vl.REPEAT_MS, 10, self._on_repeat_ms)
        lb.addWidget(self._repeat_row)
        self._hold_seg = self._seg_row(lb, fn, ui_text('停止', 'Stop'), HOLD_NAMES, self._on_hold)
        self._stop_row, _, self._stop_slider, self._stop_val = self._slider_row(
            fn, ui_text('持续', 'For'), int(vl.STOP_S[0] * 10), int(vl.STOP_S[1] * 10), 1, self._on_stop_s)
        lb.addWidget(self._stop_row)
        self._long_info = QLabel('')
        self._long_info.setWordWrap(True)
        self._long_info.setFont(_make_font(fn, 12))
        self._long_info.setStyleSheet('color: #999; background: transparent;')
        lb.addWidget(self._long_info)
        kform.addWidget(self._long_box)
        self._normal_s = {}                     # entry id -> normal length of its takes (s), for the info line
        self._update_action_btn_styles()
        self._refresh_hold()

    # ── 自动 / 点击 settings ──
    def _slider_row(self, fn, title, lo, hi, step, slot):
        from PyQt6.QtWidgets import QSlider
        row = QWidget()
        row.setStyleSheet('background: transparent;')
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(10)
        lbl = QLabel(title)
        lbl.setFont(_make_font(fn, 13))
        lbl.setFixedWidth(64)
        lbl.setStyleSheet('color: #E0E0E0; background: transparent;')
        h.addWidget(lbl)
        slider = QSlider(Qt.Orientation.Horizontal)
        slider.setRange(lo, hi)
        slider.setSingleStep(step)
        slider.setPageStep(step * 5)
        slider.setCursor(Qt.CursorShape.PointingHandCursor)
        slider.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        slider.setStyleSheet(SLIDER_QSS)
        slider.valueChanged.connect(lambda v: slot(round(v / step) * step))
        h.addWidget(slider, 1)
        val = QLabel('')
        val.setFont(_make_font(fn, 12))
        val.setMinimumWidth(150)
        val.setStyleSheet('color: #DDD; background: transparent;')
        h.addWidget(val)
        return row, lbl, slider, val

    def _seg_row(self, layout, fn, title, names, slot):
        from views.ui_components import SegmentedControl
        row = QHBoxLayout()
        row.setSpacing(10)
        lbl = QLabel(title)
        lbl.setFont(_make_font(fn, 13))
        lbl.setFixedWidth(64)
        lbl.setStyleSheet('color: #E0E0E0; background: transparent;')
        row.addWidget(lbl)
        btns = {}
        for key, zh_en in names.items():
            b = QPushButton(ui_text(*zh_en))
            b.setFixedHeight(32)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setFont(_make_font(fn, 12))
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            b.clicked.connect(lambda _, k=key: slot(k))
            btns[key] = b
        seg = SegmentedControl(btns)
        seg.set_accent(v2d.GREEN, '#000000')
        row.addWidget(seg, 1)
        layout.addLayout(row)
        return seg

    def _cur_cmd(self):
        return self._commands[self._current_idx] if 0 <= self._current_idx < len(self._commands) else None

    @staticmethod
    def _set_slider(slider, value):
        slider.blockSignals(True)
        slider.setValue(int(value))
        slider.blockSignals(False)

    def _refresh_hold(self):
        """show / fill the 点击 hold row and the 自动 panel for the current phrase"""
        if not hasattr(self, '_long_box'):
            return
        cmd = self._cur_cmd() or {}
        key_mode = getattr(self, '_current_mode', 'key') == 'key'
        action = self._current_action
        auto = key_mode and action == 'auto'
        self._auto_note.setVisible(auto)
        self._click_row.setVisible(key_mode and action in ('click', 'auto'))
        self._long_box.setVisible(auto)
        self._click_title.setText(ui_text('短音按住', 'Short hold') if auto else ui_text('按住', 'Hold'))
        ms = vl.click_ms(cmd)
        self._set_slider(self._click_slider, ms)
        self._click_val.setText(self._click_text(ms, 'click_ms' not in cmd))
        long_effect = cmd.get('long') if cmd.get('long') in vl.LONG_EFFECTS else 'press'
        hold = cmd.get('hold') if cmd.get('hold') in vl.HOLD_MODES else 'voice'
        self._long_seg.set_selected(long_effect)
        self._hold_seg.set_selected(hold)
        self._current_hold = hold
        rep = int(cmd.get('repeat_ms') or vl.REPEAT_MS_DEFAULT)
        self._set_slider(self._repeat_slider, rep)
        self._repeat_val.setText(ui_text(f'{rep / 1000:.2f} 秒（每秒约 {1000 / rep:.0f} 次）',
                                         f'{rep / 1000:.2f} s (about {1000 / rep:.0f} per second)'))
        self._repeat_row.setVisible(long_effect == 'repeat')
        stop = float(cmd.get('stop_s') or vl.STOP_S_DEFAULT)
        self._set_slider(self._stop_slider, round(stop * 10))
        self._stop_val.setText(ui_text(f'{stop:.1f} 秒', f'{stop:.1f} s'))
        self._stop_row.setVisible(hold == 'time')
        self._long_info.setText(self._long_info_text(cmd))

    @staticmethod
    def _click_text(ms, default):
        text = ui_text(f'{ms / 1000:.2f} 秒', f'{ms / 1000:.2f} s')
        if ms <= 60:
            text += ui_text('（轻点）', ' (tap)')
        return text + (ui_text('  默认', '  default') if default else '')

    def _long_info_text(self, cmd):
        """这句平时约 0.42 秒，拖过 0.67 秒算长音（长音判定：默认）"""
        eid = cmd.get('id')
        if not eid:
            return ''
        if eid not in self._normal_s:
            self._normal_s[eid] = None
            e = vl.find(self._lib, eid)
            if e is not None:       # pure Python: opening this window must not load (and lock) the model pack
                durs = sorted(d for d in (vl.speech_seconds(path) for path in vl.take_paths(e)) if d > 0)
                if durs:
                    self._normal_s[eid] = durs[len(durs) // 2]
        normal = self._normal_s.get(eid)
        level = self._lib.get('long_level', 'normal')
        name = ui_text(*LONG_LEVEL_NAMES.get(level, LONG_LEVEL_NAMES['normal']))
        if not normal:
            return ui_text(f'长音判定：{name}（在「测试」里调）', f'Long sound: {name} (change it in Test)')
        thr = vl.long_threshold(normal, vl.long_factor(self._lib))
        return ui_text(f'这句平时约 {normal:.2f} 秒，拖过 {thr:.2f} 秒算长音（长音判定：{name}，在「测试」里调）',
                       f'Normally about {normal:.2f} s; longer than {thr:.2f} s counts as long '
                       f'(long sound: {name}, change it in Test)')

    def _on_click_ms(self, ms):
        cmd = self._cur_cmd()
        if cmd is not None:
            cmd['click_ms'] = int(ms)
        self._click_val.setText(self._click_text(int(ms), False))

    def _on_repeat_ms(self, ms):
        cmd = self._cur_cmd()
        if cmd is not None:
            cmd['repeat_ms'] = int(ms)
        self._refresh_hold()

    def _on_stop_s(self, tenths):
        cmd = self._cur_cmd()
        if cmd is not None:
            cmd['stop_s'] = round(tenths / 10, 1)
        self._refresh_hold()

    def _on_long(self, key):
        cmd = self._cur_cmd()
        if cmd is not None:
            cmd['long'] = key
        self._refresh_hold()

    def _on_hold(self, key):
        self._current_hold = key
        cmd = self._cur_cmd()
        if cmd is not None:
            cmd['hold'] = key
        self._refresh_hold()

    def _on_action_clicked(self, action):
        super()._on_action_clicked(action)
        cmd = self._cur_cmd()
        if action == 'auto' and cmd is not None:
            cmd.setdefault('hold', getattr(self, '_current_hold', 'voice'))
            cmd.setdefault('long', 'press')
        self._refresh_hold()

    def _on_cancel_scope(self, scope):
        self._cancel_scope = scope
        self._cancel_segments.set_selected(scope)
        if 0 <= self._current_idx < len(self._commands) and self._current_mode == 'cancel':
            self._commands[self._current_idx]['keys'] = 'cancel:' + scope
            self._refresh_current_list_item()

    def _refresh_cards(self):
        super()._refresh_cards()
        if getattr(self, '_current_mode', '') == 'cancel' and hasattr(self, '_col3_stack') \
                and self._col3_stack.count() > 2:
            self._col3_stack.setCurrentIndex(2)

    def _on_card_selected(self, mode):
        super()._on_card_selected(mode)
        self._refresh_hold()
        if mode == 'cancel':
            self._on_cancel_scope(getattr(self, '_cancel_scope', 'last'))

    def _load_command_to_editor(self, cmd):
        scope = vl.cancel_scope(cmd.get('keys', ''))
        if scope or cmd.get('mode') == 'cancel':
            shown = dict(cmd, keys='', mode='cancel')
            super()._load_command_to_editor(shown)
            self._cancel_scope = scope or 'last'
            if hasattr(self, '_cancel_segments'):
                self._cancel_segments.set_selected(self._cancel_scope)
            self._refresh_hold()
            return
        super()._load_command_to_editor(cmd)
        self._current_hold = cmd.get('hold') if cmd.get('hold') in vl.HOLD_MODES else 'voice'
        self._refresh_hold()

    # ── list / editor ──
    def _display_name(self, cmd):
        return (cmd.get('phrase') or '').strip() or '?'

    def _status_of(self, cmd):
        keys = (cmd.get('keys') or '').strip()
        if keys.startswith('recenter:'):
            return ui_text('回中', 'Recenter'), False
        scope = vl.cancel_scope(keys)
        if scope:
            return ui_text(*CANCEL_TAGS[scope]), False
        return (keys, False) if keys else (ui_text(*MISSING), True)

    def _decorate(self, item, cmd):
        from views.voice2_widgets import MISSING_ROLE, RECORDED_ROLE, STATUS_ROLE
        status, missing = self._status_of(cmd)
        e = vl.find(self._lib, cmd.get('id')) if hasattr(self, '_lib') else None
        if self._is_pending(cmd):
            status, missing = ui_text(*PENDING), True
        item.setData(STATUS_ROLE, status)
        item.setData(MISSING_ROLE, missing)
        item.setData(RECORDED_ROLE, False)          # every phrase is recorded: no marker needed
        if self._is_pending(cmd):
            item.setToolTip(ui_text(*PENDING_TIP))
        else:
            item.setToolTip('' if e is None or len(vl.take_paths(e)) >= vl.TAKES
                            else ui_text('录音文件缺失，请重录', 'Recording files missing; record again'))

    def _rebuild_command_list(self):
        super()._rebuild_command_list()
        for i, cmd in enumerate(self._commands):
            it = self._cmd_list.item(i)
            if it is not None:
                self._decorate(it, cmd)

    def _refresh_current_list_item(self):
        super()._refresh_current_list_item()
        if 0 <= self._current_idx < self._cmd_list.count():
            self._decorate(self._cmd_list.item(self._current_idx), self._commands[self._current_idx])

    def _on_phrase_changed(self, text):
        pass                                    # read-only here

    def _on_list_row_changed(self, row):
        super()._on_list_row_changed(row)
        self._refresh_recording()

    def _current_entry(self):
        if 0 <= self._current_idx < len(self._commands):
            return vl.find(self._lib, self._commands[self._current_idx].get('id'))
        return None

    def _refresh_recording(self):
        if not hasattr(self, '_rec_lbl'):
            return
        e = self._current_entry()
        n = len(vl.take_paths(e)) if e else 0
        cur = self._commands[self._current_idx] if 0 <= self._current_idx < len(self._commands) else None
        if e is None and self._is_pending(cur):
            self._rec_lbl.setText("<span style='color:#FBBF24'>" + ui_text(*PENDING_TIP) + '</span>')
            self._rec_btn.setText(ui_text('补录', 'Record'))
            self._rec_btn.setEnabled(True)
            self._play_btn.setEnabled(False)
            if hasattr(self, '_lib_del_btn'):
                self._lib_del_btn.setEnabled(False)
            return
        if n >= vl.TAKES:
            self._rec_lbl.setText("<span style='color:#4ADE80'>" + ui_text(f'录音：已录 {n} 遍', f'Recordings: {n} takes') + '</span>')
            self._rec_btn.setText(ui_text('重录', 'Re-record'))
        else:
            self._rec_lbl.setText("<span style='color:#FBBF24'>" + ui_text('录音文件缺失，请重录', 'Recordings missing; record again') + '</span>')
            self._rec_btn.setText(ui_text('重录', 'Re-record'))
        self._play_btn.setEnabled(n > 0)
        self._rec_btn.setEnabled(e is not None)
        if hasattr(self, '_lib_del_btn'):
            self._lib_del_btn.setEnabled(e is not None)

    def _refresh_ambient(self):
        has = vl.has_ambient(self._lib)
        self._amb_lbl.setText(ui_text('环境音已录' if has else '还没录环境音', 'Ambient recorded' if has else 'No ambient yet'))
        self._amb_lbl.setStyleSheet(f"color: {'#4ADE80' if has else '#FBBF24'}; background: transparent;")
        self._amb_btn.setText(ui_text('重录环境音' if has else '录环境音', 'Re-record Ambient' if has else 'Record Ambient'))

    def _on_lang_pick(self, lang):
        """switch the recording language: English downloads its pack first; the list shows that language"""
        if lang == self._lang:
            return
        if not v2d.change_lang(self, lang):
            self._lang_seg.set_selected(self._lang)
            return
        self._stash()
        self._lang = lang
        self._lang_seg.set_selected(lang)
        self._lib = vl.load()
        if not vl.entries_of(self._lib, lang):          # first time in this language: the guide
            guide = v2d.VoiceOnboardingDialog(self)
            guide.exec()
            self._lib = vl.load()
        self._commands = self._commands_for(lang)
        self._current_idx = -1
        self._rebuild_command_list()
        if self._commands:
            self._cmd_list.setCurrentRow(0)
        else:
            self._update_editor_visibility()
        self._refresh_recording()
        self.library_changed.emit()

    def _exclusive(self, dialog):
        """run a recorder (it claims the microphone itself, see voice2_widgets.claims_mic)."""
        return dialog.exec()

    # ── actions ──
    def _ask_ambient(self):
        if vl.has_ambient(self._lib) or not self.isVisible():
            return
        self._record_ambient()

    def _record_ambient(self):
        self._exclusive(v2d.RecordDialog(self._lib, ambient=True, parent=self))
        self._lib = vl.load()
        self._refresh_ambient()
        self.library_changed.emit()

    def _record_current(self):
        e = self._current_entry()
        cur = self._commands[self._current_idx] if 0 <= self._current_idx < len(self._commands) else None
        if e is None and self._is_pending(cur):
            self._record_pending(cur)
            return
        if not e:
            return
        self._exclusive(v2d.RecordDialog(self._lib, [e['id']], parent=self))
        self._lib = vl.load()
        self._share_library([e['id']])
        self._refresh_recording()
        self._refresh_current_list_item()
        self.library_changed.emit()

    def _record_pending(self, cmd):
        """补录: record the 3 takes under the id this profile's mapping already uses."""
        lib = vl.load()
        vl.add_draft(lib, cmd['id'], cmd['phrase'], self._phrases.get(cmd['id'], {}).get('lang', self._lang))
        dlg = v2d.RecordDialog(lib, [cmd['id']], parent=self)
        self._exclusive(dlg)
        self._lib = vl.load()
        if vl.find(self._lib, cmd['id']) is not None:
            cmd.pop('pending', None)
            self._share_library([cmd['id']])
        self._refresh_recording()
        self._refresh_current_list_item()
        self.library_changed.emit()

    def _play_current(self):
        e = self._current_entry()
        paths = vl.take_paths(e) if e else []
        if paths:
            import wave
            with wave.open(paths[-1], 'rb') as w:
                v2d._play_raw(w.readframes(w.getnframes()))

    def _on_add_command(self):
        """「新建口令」: write phrases, record each 3 times; only recorded ones join the library."""
        self._pull_editor_to_command()
        dlg = v2d.BatchNewDialog(vl.load(), self, self._lang)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        ids = v2d.record_new_phrases(self, dlg.texts, self._lang)
        self._lib = vl.load()
        if not ids:
            return
        for eid in ids:
            e = vl.find(self._lib, eid)
            if e:
                self._commands.append({'id': eid, 'phrase': e['text'], 'keys': '', 'action': 'click'})
        self._current_idx = -1
        self._rebuild_command_list()
        first = next((i for i, c in enumerate(self._commands) if c['id'] == ids[0]), 0)
        self._cmd_list.setCurrentRow(first)
        self._refresh_recording()
        self.library_changed.emit()

    def _delete_from_library(self):
        """「从库中删除」 (confirmed): the phrase and its recordings leave the library (every profile)."""
        e = self._current_entry()
        if not e:
            return
        self._pull_editor_to_command()
        from views.profile_manager_dialog import _StyledConfirmDialog
        users = vl.used_by(e['id'], self._profiles)
        dlg = _StyledConfirmDialog(ui_text('从库中删除', 'Delete from Library'),
                                   v2d.delete_phrase_message(e['text'], users), self, accent_color=C_CLOSE)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        lib = vl.load()
        vl.remove_entry(lib, e['id'])
        vl.save(lib)
        self._lib = lib
        idx = self._current_idx
        self._commands = [c for c in self._commands if c.get('id') != e['id']]
        self._current_idx = -1
        self._rebuild_command_list()
        if self._commands:
            self._cmd_list.setCurrentRow(min(idx, len(self._commands) - 1))
        else:
            self._update_editor_visibility()
        self._refresh_recording()
        self.library_changed.emit()

    def _on_copy_command(self):
        pass

    def _on_delete_current(self):
        """「清除按键」: back to 缺指令 (the phrase stays in the library)."""
        if not (0 <= self._current_idx < len(self._commands)):
            return
        cmd = self._commands[self._current_idx]
        cmd['keys'] = ''
        cmd.pop('mode', None)
        cmd.pop('recenter_target', None)
        self._load_command_to_editor(cmd)
        self._refresh_current_list_item()

    def _pull_editor_to_command(self):
        super()._pull_editor_to_command()
        if 0 <= self._current_idx < len(self._commands) and self._current_mode == 'cancel':
            cmd = self._commands[self._current_idx]
            cmd['keys'] = 'cancel:' + getattr(self, '_cancel_scope', 'last')
            cmd['action'] = 'click'
            cmd.pop('recenter_target', None)
        if 0 <= self._current_idx < len(self._commands):
            cmd = self._commands[self._current_idx]
            if cmd.get('action') == 'auto' and self._current_mode == 'key':
                cmd['hold'] = getattr(self, '_current_hold', 'voice')
                cmd.setdefault('long', 'press')
            else:
                for k in ('hold', 'long', 'repeat_ms', 'stop_s'):
                    cmd.pop(k, None)
            if not (cmd.get('action') in ('click', 'auto') and self._current_mode == 'key'):
                cmd.pop('click_ms', None)
        self._refresh_current_list_item()

    def _share_library(self, ids):
        try:
            from core import voice_share
            voice_share.queue_library(self._lib, ids)
        except Exception:  # noqa: BLE001
            pass

    # ── save ──
    def _on_save(self):
        self._stash()
        lib = vl.load()
        # every language's bindings whose phrase is still in the library (hidden languages stay as they were),
        # plus 待补录 ones (their words are kept so they can still be recorded here)
        waiting = {p['id'] for p in vl.pending({'voice2_bindings': self._all_binds, vl.PHRASES_KEY: self._phrases}, lib)}
        self._result_bindings = {eid: b for eid, b in self._all_binds.items() if vl.find(lib, eid) or eid in waiting}
        self._result_phrases = vl.phrase_texts(
            {'voice2_bindings': self._result_bindings, vl.PHRASES_KEY: self._phrases}, lib)
        self.settings_saved.emit()
        self.accept()

    def get_result(self):
        return {'voice2_bindings': getattr(self, '_result_bindings', {}),
                'voice2_phrases': getattr(self, '_result_phrases', {}),
                'voice_auto_start': self._auto_start_cb.isChecked()}
