"""
TEGG Touch - views/voice_test_settings_dialog.py
「语音」(old version) → 「测试」: recognition settings and the live test in ONE popup.

Top row: 识别语言 · 识别延迟 (saved per profile as before: voice_language / voice_chunk_size; the microphone
is picked on the toolbar's voice page; 运行时启用语音 is in the 语音映射 editor's footer). Below: input level,
the recognised phrases (left) and the profile's phrases that can be said (right). Listening starts when the
popup opens and restarts whenever a setting changes. Nothing is triggered — recognition only.
"""
from __future__ import annotations

import math

from PyQt6.QtCore import QElapsedTimer, QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QVBoxLayout, QWidget

from core.i18n import t
from views.key_remap_dialog import _make_font
from views.ui_components import ui_text
from views.voice2_dialogs import _Shell, BAD, GREEN, binding_text, lang_switch

CHUNKS = ((800, ('50 毫秒（更快）', '50 ms (faster)')), (1600, ('100 毫秒（默认）', '100 ms (default)')),
          (2400, ('150 毫秒', '150 ms')), (3200, ('200 毫秒（最稳）', '200 ms (steadiest)')))


class VoiceTestSettingsDialog(_Shell):
    settings_changed = pyqtSignal(dict)

    def __init__(self, config: dict, parent=None):
        super().__init__(ui_text('语音 · 测试', 'Voice · Test'), (1100, 720), parent, 'v1test')
        from views.voice2_widgets import claims_mic
        claims_mic(self)                    # toolbar level meter pauses while this listens
        self._config = config
        self._mic = config.get('voice_mic_device') or None
        self._chunk = config.get('voice_chunk_size', None)
        self._language = config.get('voice_language') or 'zh-CN'
        self._engine = None
        self._clock = QElapsedTimer()
        self._commands = [dict(c) for c in config.get('voice_commands', []) if (c.get('phrase') or '').strip()]
        # ── settings row ──
        top = QHBoxLayout()
        top.setSpacing(10)
        top.addWidget(self.label(t('voice_dialog.language'), 14, '#DDD', wrap=False))
        self.lang_seg = lang_switch(self.fn, 'zh' if self._language.startswith('zh') else 'en', self._on_lang)
        top.addWidget(self.lang_seg)
        top.addSpacing(18)
        top.addWidget(self.label(ui_text('识别延迟', 'Latency'), 14, '#DDD', wrap=False))
        from views.voice2_widgets import _ChevronCombo
        self.chunk = _ChevronCombo()
        self.chunk.setFixedHeight(32)
        self.chunk.setFont(_make_font(self.fn, 13))
        self.chunk.setCursor(Qt.CursorShape.PointingHandCursor)
        self.chunk.setStyleSheet(
            f"QComboBox {{ background: #2A2A2A; color: #E0E0E0; border: 1px solid #444; border-radius: 6px; padding: 2px 26px 2px 10px; }} "
            f"QComboBox:hover {{ border-color: #666; }} QComboBox::drop-down {{ border: none; width: 22px; }} "
            f"QComboBox QAbstractItemView {{ background: #2A2A2A; color: #E0E0E0; selection-background-color: {GREEN}; "
            f"selection-color: #000; border: 1px solid #444; }}")
        cur = self._chunk if isinstance(self._chunk, int) and self._chunk > 0 else 1600
        for value, names in CHUNKS:
            self.chunk.addItem(ui_text(*names), value)
        if self.chunk.findData(cur) < 0:                      # a custom value from the old slider
            self.chunk.addItem(ui_text(f'{cur // 16} 毫秒（自定义）', f'{cur // 16} ms (custom)'), cur)
        self.chunk.setCurrentIndex(self.chunk.findData(cur))
        self.chunk.setToolTip(ui_text('多久识别一次：越短反应越快，但更容易误触', 'How often to recognise: shorter reacts faster but triggers falsely more'))
        self.chunk.currentIndexChanged.connect(self._on_chunk)
        top.addWidget(self.chunk)
        top.addStretch()
        self.status = self.label('', 13, '#AAA', wrap=False)
        top.addWidget(self.status)
        self.root.addLayout(top)
        self.root.addWidget(self.label(ui_text(
            '这个版本按你输入的文字来认读音；发音不标准时可能认错。改动立即保存到本方案，识别会重新开始。',
            'This version recognises the phrases from their text; non-standard pronunciation may be misheard. '
            'Changes are saved to this profile and recognition restarts.'), 12, '#888'))
        meter_row = QHBoxLayout()
        self.clock_lbl = self.label('', 12, '#777', wrap=False)
        meter_row.addWidget(self.clock_lbl, 1)
        meter_row.addWidget(self.label(ui_text('收音', 'Input'), 12, '#999', wrap=False))
        from views.voice2_widgets import LevelBars
        self.meter = LevelBars()
        meter_row.addWidget(self.meter)
        self.root.addLayout(meter_row)
        # ── results (left) | phrases that can be said (right) ──
        head = self.label(ui_text('对着麦克风说右边列出的口令，认出来的会出现在这里（只识别，不触发按键）。',
                                  'Say the phrases listed on the right; what is recognised appears here (nothing is triggered).'),
                          13, '#BBB')
        self.log = QListWidget()
        self.log.setStyleSheet('QListWidget { background: transparent; border: none; outline: none; } '
                               'QListWidget::item { background: #3A3A3A; border-radius: 6px; padding: 0; margin: 0 0 6px 0; }')
        self.log.setProperty('ui_scroll_gap', 4)
        self.log.setSelectionMode(QListWidget.SelectionMode.NoSelection)
        body = QHBoxLayout()
        body.setSpacing(16)
        left = QVBoxLayout()
        left.setSpacing(8)
        left.addWidget(head)
        left.addWidget(self.log, 1)
        body.addLayout(left, 1)
        body.addWidget(self._ready_panel())
        self.root.addLayout(body, 1)
        self._close = self.button(ui_text('关闭', 'Close'), True, self.accept)
        self._finish([self._close], guidance=('① 选识别语言 → ② 说口令 → ③ 看认出了什么',
                                               '1 Pick the language → 2 Say a phrase → 3 See what was recognised'))
        from views.voice2_widgets import BusyMask
        self._mask = BusyMask(self, self.fn, ui_text('正在准备识别模型…', 'Getting the recognition model ready…'),
                              ui_text('准备好就可以开始说口令', 'Start talking once it is ready'))
        self._tick = QTimer(self)
        self._tick.setInterval(1000)
        self._tick.timeout.connect(self._update_clock)
        QTimer.singleShot(50, self._start)

    # ── right column ──
    def _ready_panel(self):
        panel = self.card()
        panel.setFixedWidth(300)
        v = QVBoxLayout(panel)
        v.setContentsMargins(14, 12, 6, 12)
        v.setSpacing(8)
        title = QHBoxLayout()
        title.setContentsMargins(0, 0, 8, 0)
        title.addWidget(self.label(ui_text('已配置 可测试', 'Ready to Test'), 15, '#FFF', wrap=False))
        title.addStretch()
        title.addWidget(self.label(ui_text(f'{len(self._commands)} 句', f'{len(self._commands)}'), 12, '#888', wrap=False))
        v.addLayout(title)
        if not self._commands:
            v.addWidget(self.label(ui_text('本方案还没有口令。在「语音映射」里添加。', 'No phrases in this profile yet. Add them in Voice Mapping.'),
                                   13, '#999'))
            v.addStretch()
            return panel
        lst = QListWidget()
        lst.setSelectionMode(QListWidget.SelectionMode.NoSelection)
        lst.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        lst.setStyleSheet('QListWidget { background: transparent; border: none; outline: none; } '
                          'QListWidget::item { background: transparent; border: none; padding: 0; }')
        lst.setProperty('ui_scroll_gap', 4)
        for c in self._commands:
            self._add_row(lst, c['phrase'], binding_text(c.get('keys', ''), c.get('action', 'click')))
        v.addWidget(lst, 1)
        return panel

    def _add_row(self, lst, name, what):
        w = QWidget()
        w.setStyleSheet('background: transparent;')
        r = QHBoxLayout(w)
        r.setContentsMargins(0, 5, 8, 5)
        r.setSpacing(10)
        n = QLabel(name)
        n.setFont(_make_font(self.fn, 14, bold=True))
        n.setStyleSheet('color: #EEE; background: transparent;')
        r.addWidget(n)
        r.addStretch()
        k = QLabel(what)
        k.setFont(_make_font(self.fn, 12))
        k.setStyleSheet('color: #AAA; background: transparent;')
        r.addWidget(k)
        it = QListWidgetItem()
        it.setSizeHint(QSize(0, w.sizeHint().height()))
        it.setFlags(Qt.ItemFlag.NoItemFlags)
        lst.addItem(it)
        lst.setItemWidget(it, w)

    # ── settings ──
    def values(self) -> dict:
        return {'voice_mic_device': self._mic, 'voice_chunk_size': self._chunk, 'voice_language': self._language}

    def _emit(self, *_):
        self.settings_changed.emit(self.values())

    def _on_lang(self, key):
        lang = 'zh-CN' if key == 'zh' else 'en'
        self.lang_seg.set_selected(key)
        if lang != self._language:
            self._language = lang
            self._emit()
            self._restart()

    def _on_chunk(self, _i):
        value = self.chunk.currentData()
        self._chunk = None if value == 1600 else value
        self._emit()
        self._restart()

    def set_mic(self, name):
        """the toolbar's microphone changed"""
        if (name or None) != self._mic:
            self._mic = name or None
            self._restart()

    # ── test ──
    def _start(self):
        if not self._commands:
            self._mask.hide()
            self.status.setText(ui_text('本方案还没有口令', 'No phrases in this profile'))
            return
        from engine.voice_engine import VoiceEngine
        self._engine = VoiceEngine(self)
        self._engine.command_recognized.connect(self._on_command)
        self._engine.audio_data_ready.connect(self._on_audio)
        self._engine.status_changed.connect(self._on_status)
        self._engine.error_occurred.connect(self._on_error)
        self._engine.start(self._commands, self._language, mic_device=self._mic, chunk_size=self._chunk)
        self._clock.start()
        self._tick.start()

    def _stop(self):
        self._tick.stop()
        if self._engine:
            for sig, slot in ((self._engine.audio_data_ready, self._on_audio),):
                try:
                    sig.disconnect(slot)
                except (TypeError, RuntimeError):
                    pass
            self._engine.stop()
            self._engine = None

    def _restart(self):
        self._stop()
        self.status.setText('')
        self.status.setStyleSheet('color: #AAA; background: transparent;')
        self._mask.set_text(ui_text('正在准备识别模型…', 'Getting the recognition model ready…'))
        self._mask.show()
        self._mask.raise_()
        QTimer.singleShot(50, self._start)

    def _on_status(self, key):
        if key == 'voice.status_listening':
            self._mask.hide()
            self.status.setText(ui_text('● 正在听', '● Listening'))
            self.status.setStyleSheet(f'color: {GREEN}; background: transparent;')
        elif key == 'voice.status_loading':
            self.status.setText(ui_text('正在准备…', 'Preparing…'))
        elif key == 'voice.status_stopped' and not self.status.text().startswith(('出错', 'Error')):
            self._mask.hide()
            self.status.setText(ui_text('已停止', 'Stopped'))

    def _on_error(self, key):
        self._mask.hide()
        detail = key.split(':', 1)[1][:60] if ':' in key else t('voice_test.error')
        self.status.setText(ui_text('出错：', 'Error: ') + detail)
        self.status.setStyleSheet(f'color: {BAD}; background: transparent;')

    def _on_audio(self, pcm):
        import array
        a = array.array('h', bytes(pcm))
        if a:
            rms = math.sqrt(sum(v * v for v in a[::4]) / max(1, len(a[::4]))) / 32768
            self.meter.set_level(20 * math.log10(rms + 1e-9))

    def _update_clock(self):
        if self._clock.isValid():
            s = self._clock.elapsed() // 1000
            self.clock_lbl.setText(ui_text(f'已听 {s // 60:02d}:{s % 60:02d}', f'Listening {s // 60:02d}:{s % 60:02d}'))

    def _on_command(self, phrase, keys, action, latency_ms=0):
        s = self._clock.elapsed() // 1000 if self._clock.isValid() else 0
        w = QWidget()
        w.setStyleSheet('background: transparent;')
        row = QHBoxLayout(w)
        row.setContentsMargins(12, 8, 12, 8)
        lbl = QLabel(f"<b>{phrase}</b>  →  {binding_text(keys, action)}&nbsp;&nbsp;&nbsp;"
                     f"<span style='color:#999'>{s // 60:02d}:{s % 60:02d} · {latency_ms} ms</span>")
        lbl.setFont(_make_font(self.fn, 13))
        lbl.setStyleSheet('color: #EEE; background: transparent;')
        row.addWidget(lbl, 1)
        it = QListWidgetItem()
        it.setSizeHint(QSize(0, w.sizeHint().height() + 6))
        self.log.insertItem(0, it)
        self.log.setItemWidget(it, w)

    def done(self, r):
        self._stop()
        super().done(r)
