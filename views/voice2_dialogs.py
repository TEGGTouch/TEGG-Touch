"""
TEGG Touch - views/voice2_dialogs.py
语音V2 dialogs: share consent, batch new, recorder (ambient / takes), voice library, test popup.

The recogniser itself lives in the voice-model add-on (numpy / onnxruntime are not in the app build);
these dialogs only record audio (sounddevice raw int16), store it through core.voice_library and call
the add-on for checks.
"""
from __future__ import annotations

import logging
import threading
import time

from PyQt6.QtCore import QObject, QSize, Qt, QThread, QTimer, pyqtSignal
from PyQt6.QtWidgets import (QDialog, QFrame, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
                             QPlainTextEdit, QProgressBar, QPushButton, QVBoxLayout, QWidget)

from core import voice_library as vl
from core.i18n import get_font
from views.button_editor_dialog import C_PM_BG
from views.gamepad_assist_setup_dialog import PRIMARY_BTN, SECONDARY_BTN
from views.key_remap_dialog import _make_font
from views.ui_components import AMBER_BG, RECESSED_BG, VOICE_ACCENT, ui_text

log = logging.getLogger(__name__)
SR = 16000
OK_GREEN = '#4ADE80'
WARN = '#FBBF24'          # not #F59E0B: the shell recolours that one to the dialog accent (green)
BAD = '#F87171'
TAKE_MAX_S = 4.0
AMBIENT_S = 10.0

# 语音 theme: green accent like the voice editor (VOICE_ACCENT)
GREEN, GREEN_H = VOICE_ACCENT[0], VOICE_ACCENT[1]
GREEN_BTN = (f"QPushButton {{ background: {GREEN}; color: #000000; border: none; border-radius: 6px; padding: 0 16px; }} "
             f"QPushButton:hover {{ background: {GREEN_H}; }} "
             f"QPushButton:disabled {{ background: #3A3A3A; color: #777777; }}")
# 认对 / 认错 inside a #3A3A3A result row: one step lighter so they read as buttons
MARK_BTN = ("QPushButton { background: #4A4A4A; color: #E0E0E0; border: none; border-radius: 6px; padding: 0 12px; } "
            "QPushButton:hover { background: #5A5A5A; }")
LIST_QSS = f"""
    QListWidget {{ background: transparent; border: none; color: #E0E0E0; outline: none; }}
    QListWidget::item {{ background: #3A3A3A; border-radius: 6px; padding: 8px 10px; margin: 0 0 6px 0; }}
    QListWidget::item:selected {{ background: {VOICE_ACCENT[0]}; color: #000; }}
    QListWidget::item:hover {{ background: #505050; color: #FFF; }}
    QListWidget::item:selected:hover {{ background: {VOICE_ACCENT[0]}; color: #000; }}
"""


def list_mics():
    """[(sounddevice index, name)] of input devices, WASAPI first (same rule as the voice editor)."""
    try:
        import sounddevice as sd
        devs = sd.query_devices()
        apis = sd.query_hostapis()
    except Exception:  # noqa: BLE001
        return []
    wasapi = next((i for i, a in enumerate(apis) if 'WASAPI' in a.get('name', '')), None)
    out, seen = [], set()
    for only_wasapi in ((True, False) if wasapi is not None else (False,)):
        for i, d in enumerate(devs):
            if d.get('max_input_channels', 0) <= 0:
                continue
            if only_wasapi and d.get('hostapi') != wasapi:
                continue
            name = d.get('name', f'Device {i}').strip()
            if name not in seen:
                seen.add(name)
                out.append((i, name))
        if out:
            break
    return out


def voice_addon():
    """The loaded voice-model module, or None."""
    from core import addons
    if addons.status('voice-model') != 'ready':
        return None
    try:
        return addons.load('voice-model')
    except Exception:  # noqa: BLE001
        log.exception('语音V2: 组件加载失败')
        return None


def batch_notes(text, lib, lang):
    """Hints under a phrase list: lines dropped for the wrong language, Latin-only Chinese phrases,
    phrases that sound like each other or like a phrase already in the library."""
    lines = [' '.join(line.split()).strip() for line in text.splitlines()]
    lines = [t for t in lines if t]
    notes = []
    if lang == 'en':
        bad = [t for t in lines if vl.has_cjk(t)]
        if bad:
            notes.append(ui_text('英文模式不能用汉字，已略过：', 'Chinese characters are not used in English mode, skipped: ')
                         + '、'.join(bad))
    else:
        latin = [t for t in lines if not vl.has_cjk(t)]
        if latin:
            notes.append(ui_text('建议用汉字，认得更准：', 'Chinese characters work better: ') + '、'.join(latin))
    new, _dup = vl.parse_batch(text, lib, lang)
    probe = {'entries': list(vl.entries_of(lib, lang)), 'lang': lang}
    similar = []
    for t in new:
        hit = vl.phrase_issues(t, probe, lang).get('similar')
        if hit:
            similar.append(f'{t} ≈ {"/".join(hit)}')
        probe['entries'].append({'text': t, 'lang': lang})
    if similar:
        notes.append(ui_text('读音很像，认的时候容易混：', 'These sound alike and may be confused: ') + '、'.join(similar))
    return notes


# ── recording language (录音语言) ────────────────────────────────────────
LANG_NAMES = {'zh': '中文', 'en': 'English'}

_VOICE_ERRORS = {
    'voice2.error_restart': ('模型包刚装好，请重启蛋挞后再使用语音V2。', 'The model pack was just installed; restart TEGG Touch to use Voice V2.'),
    'voice2.error_model_missing': ('还没有下载语音V2 模组。', 'The Voice V2 module is not installed.'),
    'voice2.error_en_missing': ('还没有下载语音V2 英文包。', 'The Voice V2 English pack is not installed.'),
    'voice2.error_addon_old': ('语音V2 模组需要更新才能使用：在「设置 → 驱动和组件」里更新。',
                               'The Voice V2 module needs an update: Settings → Components.'),
    'voice.error_no_commands': ('本方案还没有配按键的口令。', 'No mapped phrases in this profile.'),
    'voice.error_model_load': ('语音模型加载失败，语音没有启动。语音V2 可以在「设置 → 驱动和组件」里更新或重装语音V2 模组。',
                               'The speech model could not load; voice is off. For Voice V2, update or reinstall the module '
                               'in Settings → Components.'),
    'voice.error_no_mic': ('麦克风打不开，语音没有启动。', 'The microphone could not be opened; voice is off.'),
}


def voice_error_text(key: str) -> str:
    """A voice engine error key ('voice.error_model_load:<detail>' …) as one line for the player."""
    zh_en = _VOICE_ERRORS.get(key.split(':')[0])
    return ui_text(*zh_en) if zh_en else ui_text('语音出错：', 'Voice error: ') + key


def ensure_lang_pack(parent, lang) -> bool:
    """English needs the 语音V2 英文包: offer the verified download. True when the language is usable."""
    if vl.lang_ready(lang):
        return True
    from core import addons
    if addons.status('voice-model') != 'ready':
        return False
    from views.camera_addon_dialog import Voice2EnAddonDialog
    Voice2EnAddonDialog(parent).exec()
    return vl.lang_ready(lang)


def change_lang(parent, lang) -> bool:
    """Switch the global recording language (English downloads its pack first). False = not switched."""
    if lang not in vl.LANGS or not ensure_lang_pack(parent, lang):
        return False
    lib = vl.load()
    lib['lang'] = lang
    vl.save(lib)
    log.info('语音V2: 录音语言 -> %s', lang)
    return True


def lang_switch(fn, current, on_pick, width=200):
    """「中文 | English」 segmented switch; on_pick(lang) decides (it may refuse and set it back)."""
    from views.ui_components import SegmentedControl
    btns = {}
    for key in vl.LANGS:
        b = QPushButton(LANG_NAMES[key])
        b.setFont(_make_font(fn, 13))
        b.setMinimumHeight(30)
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        b.clicked.connect(lambda _, k=key: on_pick(k))
        btns[key] = b
    seg = SegmentedControl(btns)
    seg.set_accent(GREEN, '#000000')
    seg.setFixedWidth(width)
    seg.set_selected(current)
    return seg


def voice_model():
    from core.msvc_runtime import runtime_ok
    if not runtime_ok():
        return None, None
    vv = voice_addon()
    if vv is None:
        return None, None
    from core import addons
    return vv, vv.open_model(addons.model_path('voice-model'))


# ── shared shell ────────────────────────────────────────────────────────

class _Shell(QDialog):
    """Frameless dark dialog: title row + body layout; subclasses add buttons then call _finish()."""

    def __init__(self, title, size, parent=None, name='v2'):
        super().__init__(parent)
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
                            | Qt.WindowType.Tool)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFixedSize(*size)
        self._size = size
        self._drag_pos = None
        self.fn = get_font()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        container = QFrame()
        container.setObjectName(f'{name}_container')
        container.setStyleSheet(f"QFrame#{name}_container {{ background: {C_PM_BG}; border-radius: 6px; border: 1px solid #444; }}")
        outer.addWidget(container)
        self.root = QVBoxLayout(container)
        self.root.setContentsMargins(20, 20, 20, 20)
        self.root.setSpacing(12)
        row = QHBoxLayout()
        self.title_lbl = QLabel(title)
        self.title_lbl.setFont(_make_font(self.fn, 18, bold=True))
        self.title_lbl.setStyleSheet('color: white; background: transparent;')
        row.addWidget(self.title_lbl)
        row.addStretch()
        close = QPushButton('✕')
        close.setFixedSize(40, 40)
        close.clicked.connect(self.reject)
        row.addWidget(close)
        self.root.addLayout(row)

    def label(self, text, px=14, color='#DDD', wrap=True):
        lbl = QLabel(text)
        lbl.setWordWrap(wrap)
        lbl.setFont(_make_font(self.fn, px))
        lbl.setStyleSheet(f'color: {color}; background: transparent;')
        return lbl

    def button(self, text, primary=False, slot=None):
        b = QPushButton(text)
        b.setStyleSheet(GREEN_BTN if primary else SECONDARY_BTN)
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        if slot:
            b.clicked.connect(slot)
        self.root.addWidget(b)
        return b

    def card(self):
        f = QFrame()
        f.setObjectName('v2card')
        f.setStyleSheet(f'QFrame#v2card {{ background: {RECESSED_BG}; border-radius: 6px; }}')
        return f

    def _finish(self, actions, guidance=None):
        from views.ui_components import finish_dialog
        finish_dialog(self, self._size, actions=actions, guidance=guidance, accent=VOICE_ACCENT)

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self._drag_pos = e.globalPosition().toPoint() - self.frameGeometry().topLeft()
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e):
        if self._drag_pos and e.buttons() & Qt.MouseButton.LeftButton:
            self.move(e.globalPosition().toPoint() - self._drag_pos)
        super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e):
        self._drag_pos = None
        super().mouseReleaseEvent(e)


# ── 1. share consent ────────────────────────────────────────────────────

class ConsentDialog(_Shell):
    """First switch to 语音V2: may we receive the user's voice-library and test recordings?"""

    def __init__(self, parent=None):
        super().__init__(ui_text('帮我们把语音V2 做得更好？', 'Help us improve Voice V2?'), (680, 620), parent, 'v2consent')
        self.root.addWidget(self.label(ui_text(
            '语音V2 还在 Beta 阶段。如果你愿意，把下面这些录音共享给蛋挞开发者，我们只用来分析和改进识别效果。',
            'Voice V2 is in beta. If you agree, the recordings below are shared with the TEGG Touch developer, '
            'only to analyse and improve recognition.')))
        yes = self.card()
        lay = QVBoxLayout(yes)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.addWidget(self.label(ui_text('会共享', 'Shared'), 14, OK_GREEN))
        lay.addWidget(self.label('\n'.join('• ' + ui_text(z, e) for z, e in (
            ('语音库里你录的口令（每句 3 遍）和 10 秒环境音', 'The phrases you record in the voice library (3 takes each) and the 10 s ambient clip'),
            ('测试窗口里你说的话、识别结果，以及你点的「认对 / 认错」', 'What you say in the test window, the results, and your right / wrong marks'),
            ('模型版本、灵敏度档位、麦克风名称、语言、匿名设备编号', 'Model version, sensitivity level, microphone name, language, an anonymous device id'),
        )), 13, '#CCC'))
        self.root.addWidget(yes)
        no = self.card()
        lay = QVBoxLayout(no)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.addWidget(self.label(ui_text('不会共享', 'Never shared'), 14, BAD))
        lay.addWidget(self.label('\n'.join('• ' + ui_text(z, e) for z, e in (
            ('玩游戏时麦克风听到的任何声音（识别只在你的电脑上进行）', 'Anything the microphone hears while you play (recognition runs only on your computer)'),
            ('账号、昵称等个人信息', 'Your account, nickname or other personal information'),
        )), 13, '#CCC'))
        self.root.addWidget(no)
        self.root.addWidget(self.label(ui_text(
            '随时可以在 设置 → 隐私 里关闭共享，或删除已经上传的录音。选「不共享」也能正常使用语音V2。',
            'You can turn sharing off or delete uploaded recordings any time in Settings → Privacy. '
            'Voice V2 works the same if you choose not to share.'), 12, '#999'))
        self.root.addStretch()
        self._no = self.button(ui_text('不共享', 'Don\'t Share'), slot=self.reject)
        self._yes = self.button(ui_text('同意共享', 'Share'), True, self.accept)
        self._finish([self._no, self._yes])


# ── 2. batch new ────────────────────────────────────────────────────────

class BatchNewDialog(_Shell):
    """Textarea, one phrase per line -> new library entries (then batch recording)."""

    def __init__(self, lib, parent=None, lang=None):
        super().__init__(ui_text('新建口令', 'New Phrases'), (600, 580), parent, 'v2batch')
        self._lib = lib
        self._lang = lang or vl.current_lang(lib)
        self.texts = []
        self.root.addWidget(self.label(ui_text(
            '一行一句口令，例如「换弹」「技能一」「打开背包」。下一步每句录 3 遍，录完才会加进语音库。',
            'One phrase per line, e.g. "reload", "skill one". Next you record each 3 times; '
            'a phrase joins the library once it is recorded.')))
        self.edit = QPlainTextEdit()
        self.edit.setFont(_make_font(self.fn, 15))
        self.edit.setPlaceholderText('reload\nskill one\nopen bag' if self._lang == 'en' else '换弹\n技能一\n打开背包')
        self.edit.setStyleSheet(f'QPlainTextEdit {{ background: {RECESSED_BG}; color: #FFF; border: 2px solid #3A3A3A; border-radius: 6px; padding: 8px; }}'
                                f'QPlainTextEdit:focus {{ border-color: {GREEN}; }}')
        self.edit.textChanged.connect(self._preview)
        self.root.addWidget(self.edit, 1)
        self.info = self.label('', 12, '#999')
        self.root.addWidget(self.info)
        self._cancel = self.button(ui_text('取消', 'Cancel'), slot=self.reject)
        self._ok = self.button(ui_text('下一步：录音', 'Next: Record'), True, self._accept)
        self._finish([self._cancel, self._ok])
        self._preview()

    def _preview(self):
        new, dup = vl.parse_batch(self.edit.toPlainText(), self._lib, self._lang)
        parts = [ui_text(f'将录 {len(new)} 句，每句 3 遍', f'{len(new)} to record, 3 takes each')]
        if dup:
            parts.append(ui_text('已在语音库里：', 'Already in the library: ') + '、'.join(dup))
        self.info.setText(ui_text('；', '; ').join(parts + batch_notes(self.edit.toPlainText(), self._lib, self._lang)))
        self._ok.setEnabled(bool(new))

    def _accept(self):
        self.texts, _ = vl.parse_batch(self.edit.toPlainText(), self._lib, self._lang)
        if self.texts:
            self.accept()


# ── 3. recorder ─────────────────────────────────────────────────────────

class _Mic(QObject):
    """Raw 16 kHz int16 capture with auto-stop (speech seen, then 0.7 s quiet) or a fixed length."""
    level = pyqtSignal(float)
    done = pyqtSignal(bytes)
    error = pyqtSignal(str)

    def __init__(self, device=None):
        super().__init__()
        self._device = device
        self._stream = None
        self._lock = threading.Lock()
        self._buf = []
        self._active = False
        self._fixed = False
        self._max = TAKE_MAX_S
        self._t0 = 0.0
        self._noise = 200.0
        self._speech = False
        self._last_loud = 0.0

    def open(self):
        import sounddevice as sd
        from engine.voice_engine import resolve_mic_device
        dev = resolve_mic_device(self._device) if isinstance(self._device, str) and self._device else None
        self._stream = sd.RawInputStream(samplerate=SR, channels=1, dtype='int16', blocksize=480,
                                         device=dev, callback=self._cb)
        self._stream.start()

    def close(self):
        s, self._stream = self._stream, None
        if s:
            try:
                s.stop()
                s.close()
            except Exception:  # noqa: BLE001
                pass

    @property
    def active(self):
        return self._active

    def start(self, max_s, fixed=False):
        with self._lock:
            self._buf, self._active, self._fixed, self._max = [], True, fixed, max_s
            self._t0 = self._last_loud = time.monotonic()
            self._speech = False

    def stop(self):
        with self._lock:
            if not self._active:
                return
            self._active = False
            data = b''.join(self._buf)
        self.done.emit(data)

    def _cb(self, indata, frames, t, status):
        import array
        raw = bytes(indata)
        a = array.array('h', raw)
        rms = (sum(v * v for v in a[::4]) / max(1, len(a[::4]))) ** 0.5 + 1e-6
        self.level.emit(rms)
        now = time.monotonic()
        stop = False
        with self._lock:
            if not self._active:
                if rms < self._noise * 3:
                    self._noise = 0.95 * self._noise + 0.05 * rms
                return
            self._buf.append(raw)
            el = now - self._t0
            if not self._fixed:
                if rms > max(self._noise * 4, 400):
                    self._speech, self._last_loud = True, now
                if self._speech and now - self._last_loud > 0.7 and el > 0.6:
                    stop = True
            if el >= self._max:
                stop = True
        if stop:
            QTimer.singleShot(0, self.stop)


TAKE_PROBLEMS = {
    'too_short': ('太短了，请再说一次。', 'Too short, please say it again.'),
    'too_quiet': ('声音太小，没录到。靠近麦克风再说一次，或检查麦克风。', 'Too quiet. Move closer or check the microphone.'),
    'no_speech': ('没听到说话，请再说一次。', 'No speech heard, please try again.'),
    'clipped': ('声音太大爆音了，离麦克风远一点再说一次。', 'Too loud (clipping); move back a little and try again.'),
}


class RecordDialog(_Shell):
    """Ambient (10 s, countdown) or a queue of phrases x takes.

    Phrases use the guide's continuous recorder (_GuideRecorder): one 「开始录音」, then take after take and
    phrase after phrase on their own, pausing only on a bad take. Every phrase with all TAKES new takes is
    written (replacing its old takes); a phrase left half-recorded keeps its old takes — or, if it is a new
    phrase (a draft in `lib`), is never created. `committed` lists the ids written."""
    saved = pyqtSignal()

    def __init__(self, lib, queue=(), ambient=False, parent=None):
        """queue: [entry id] to record TAKES times each (in order)."""
        super().__init__(ui_text('录音', 'Record'), (720, 600) if ambient else (860, 620), parent, 'v2rec')
        from views.voice2_widgets import claims_mic
        claims_mic(self)                  # toolbar level meter pauses while recording
        self._lib = lib
        self._ambient = ambient
        self._guide = None
        self.committed = []
        if not ambient:
            self._build_phrases(lib, list(queue))
            return
        self._plan = [] if ambient else [(eid, k) for eid in queue for k in range(vl.TAKES)]
        self._idx = 0
        self._last_pcm = b''
        self._mic = _Mic(lib.get('mic') or None)
        self._mic.level.connect(self._on_level, Qt.ConnectionType.QueuedConnection)
        self._mic.done.connect(self._on_done, Qt.ConnectionType.QueuedConnection)
        self._vv = voice_addon()
        self._pending = {}                # entry id -> [pcm] recorded in this session
        self.committed = []
        self._amb_t0 = 0.0
        self._amb_timer = QTimer(self)
        self._amb_timer.setInterval(100)
        self._amb_timer.timeout.connect(self._amb_tick)

        self.hint = self.label('', 14, '#AAA')
        self.root.addWidget(self.hint)
        self.big = QLabel('')
        self.big.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.big.setFont(_make_font(self.fn, 64, bold=True))
        self.big.setStyleSheet('color: #FFF; background: transparent;')
        self.big.setMinimumHeight(140)
        self.root.addWidget(self.big, 1)
        self.state = self.label('', 16, '#DDD')
        self.state.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.root.addWidget(self.state)
        self.meter = QProgressBar()
        self.meter.setRange(0, 100)
        self.meter.setTextVisible(False)
        self.meter.setFixedHeight(8)
        self.meter.setStyleSheet(f'QProgressBar {{ background: {RECESSED_BG}; border: none; border-radius: 4px; }} '
                                 f'QProgressBar::chunk {{ background: {OK_GREEN}; border-radius: 4px; }}')
        self.root.addWidget(self.meter)
        self.progress = self.label('', 12, '#888')
        self.root.addWidget(self.progress)
        self._play = self.button(ui_text('回放', 'Play'), slot=self._play_last)
        self._redo = self.button(ui_text('重录上一遍', 'Redo Last'), slot=self._redo_last)
        self._skip = self.button(ui_text('跳过这一句', 'Skip Phrase'), slot=self._skip_entry)
        self._start = self.button(ui_text('开始', 'Start'), True, self._toggle)
        acts = [self._play, self._skip, self._start] if ambient else [self._play, self._redo, self._skip, self._start]
        if ambient:
            self._redo.hide()
            self._skip.hide()
        self._finish(acts, guidance=(('保持平时玩游戏的环境 → 开始 → 安静 10 秒', 'Keep your usual game background → Start → stay quiet 10 s')
                                     if ambient else ('开始 → 说口令 → 自动停 → 下一遍',
                                                      'Start → say it → auto stop → next')))
        try:
            self._mic.open()
        except Exception as e:  # noqa: BLE001
            self.state.setText(ui_text('麦克风打开失败：', 'Microphone failed: ') + str(e))
            self._start.setEnabled(False)
        self._refresh()

    def _build_phrases(self, lib, queue):
        """phrase mode: the guide's continuous recorder in this window"""
        self.title_lbl.setText(ui_text('录口令', 'Record Phrases'))
        plan = [(eid, (vl.find(lib, eid) or {}).get('text', '?')) for eid in dict.fromkeys(queue)]
        first = vl.find(lib, queue[0]) if queue else None
        lang = (first or {}).get('lang') or vl.current_lang(lib)
        self._guide = _GuideRecorder(self.fn)
        self.root.addWidget(self._guide, 1)
        done_btn = self.button(ui_text('完成', 'Done'), slot=self.accept)
        self._finish([done_btn], guidance=('开始录音 → 每说完一遍自动保存、自动录下一遍',
                                           'Start Recording → each take saves itself and the next one starts'))
        self._guide.begin_entries(plan, lang)
        self._guide.all_done.connect(self.accept)

    # ── flow ──
    def _current(self):
        if self._ambient:
            return None, 0
        if self._idx >= len(self._plan):
            return None, None
        return self._plan[self._idx]

    def _refresh(self):
        self._play.setEnabled(bool(self._last_pcm))
        self._redo.setEnabled(self._idx > 0 and not self._ambient)
        if self._ambient:
            self.title_lbl.setText(ui_text('录环境音', 'Record Ambient Sound'))
            self.hint.setText(ui_text('录 10 秒你平时玩游戏时的环境：可以开着游戏声音，但这 10 秒里不要说话。'
                                      '它用来分辨你的口令和背景声音。',
                                      'Record 10 s of your usual game background (game sound on is fine), without speaking. '
                                      'It helps tell your phrases from the background.'))
            self.big.setText(ui_text('环境音', 'Ambient'))
            self.progress.setText(ui_text('已有环境音，录完会替换' if vl.has_ambient(self._lib) else '',
                                          'Replaces the current ambient clip' if vl.has_ambient(self._lib) else ''))
            if not self._mic.active:
                self.state.setText(ui_text('准备好后点「开始」', 'Press Start when ready'))
            return
        eid, k = self._current()
        if eid is None:
            self.big.setText(ui_text('录完了', 'All done'))
            self.hint.setText('')
            self.state.setText(ui_text('全部录完，点「完成」保存。', 'All recorded. Press Done to save.'))
            self._start.setText(ui_text('完成', 'Done'))
            self._skip.setEnabled(False)
            self.progress.setText(self._summary())
            return
        e = vl.find(self._lib, eid)
        self.title_lbl.setText(ui_text('录口令', 'Record Phrases'))
        self.big.setText(e['text'] if e else '?')
        self.hint.setText(ui_text(f'第 {k + 1} / {vl.TAKES} 遍  ·  用平时玩游戏的音量和语速说，每遍可以稍微变一下快慢',
                                  f'Take {k + 1} / {vl.TAKES}  ·  speak as you do in game; vary the speed a little'))
        entries = len({p[0] for p in self._plan})
        pos = len({p[0] for p in self._plan[:self._idx + 1]})
        self.progress.setText(ui_text(f'第 {pos} / {entries} 句', f'Phrase {pos} / {entries}'))
        if not self._mic.active:
            self.state.setStyleSheet('color: #DDD; background: transparent;')
            self.state.setText(ui_text('点「开始」，然后说出上面的口令', 'Press Start, then say the phrase above'))

    def _summary(self):
        names = []
        for eid in dict.fromkeys(p[0] for p in self._plan):
            e = vl.find(self._lib, eid)
            if e:
                names.append(f"{e['text']} {len(self._pending.get(eid, []))}/{vl.TAKES}")
        return '  '.join(names)

    def _toggle(self):
        if self._mic.active:
            self._mic.stop()
            return
        if not self._ambient and self._current()[0] is None:
            self.accept()
            return
        self._mic.start(AMBIENT_S if self._ambient else TAKE_MAX_S, fixed=self._ambient)
        self.state.setStyleSheet(f'color: {BAD}; background: transparent;')
        self.state.setText(ui_text('正在录音… 说完会自动停', 'Recording… stops when you finish'))
        self._start.setText(ui_text('停止', 'Stop'))
        if self._ambient:
            self._amb_t0 = time.monotonic()
            self._amb_tick()
            self._amb_timer.start()

    def _amb_tick(self):
        """ambient: remaining seconds as the big number + text; the bar fills over the 10 s"""
        el = time.monotonic() - self._amb_t0
        left = max(0, int(AMBIENT_S - el + 0.99))
        self.big.setText(str(left))
        self.state.setText(ui_text(f'正在录音… 还剩 {left} 秒，请不要说话', f'Recording… {left} s left, please stay quiet'))
        self.meter.setValue(int(min(100, 100 * el / AMBIENT_S)))

    def _on_level(self, rms):
        if self._ambient:
            return                          # the bar is the countdown here
        import math
        self.meter.setValue(int(min(100, 100 * math.log10(1 + rms) / math.log10(1 + 12000))))

    def _on_done(self, pcm):
        self._start.setText(ui_text('开始', 'Start'))
        self.state.setStyleSheet('color: #DDD; background: transparent;')
        if self._ambient:
            self._amb_timer.stop()
            self.big.setText(ui_text('环境音', 'Ambient'))
            if len(pcm) < SR * 2 * 5:
                self.state.setText(ui_text('太短了，请录满 10 秒。', 'Too short; please record the full 10 s.'))
                return
            vl.set_ambient(self._lib, pcm)
            vl.save(self._lib)
            self._last_pcm = pcm
            self.saved.emit()
            self.state.setText(ui_text('环境音已保存。', 'Ambient clip saved.'))
            QTimer.singleShot(600, self.accept)
            return
        problem = self._vv.check_take(pcm) if self._vv else ('' if len(pcm) > SR * 0.6 else 'too_short')
        if problem and problem != 'clipped':
            self.state.setStyleSheet(f'color: {WARN}; background: transparent;')
            self.state.setText(ui_text(*TAKE_PROBLEMS.get(problem, TAKE_PROBLEMS['no_speech'])))
            return
        eid, k = self._current()
        self._pending.setdefault(eid, []).append(pcm)
        self._last_pcm = pcm
        self._idx += 1
        self._refresh()
        if problem == 'clipped':
            self.state.setStyleSheet(f'color: {WARN}; background: transparent;')
            self.state.setText(ui_text(*TAKE_PROBLEMS['clipped']))
        else:
            self.state.setStyleSheet(f'color: {OK_GREEN}; background: transparent;')
            self.state.setText(ui_text('已保存。点「开始」录下一遍', 'Saved. Press Start for the next take')
                               if self._current()[0] is not None else self.state.text())

    def _play_last(self):
        if not self._last_pcm:
            return
        _play_raw(self._last_pcm)

    def _redo_last(self):
        if self._mic.active or self._idx == 0:
            return
        self._idx -= 1
        eid, k = self._current()
        if self._pending.get(eid):
            self._pending[eid].pop()
        self._refresh()

    def _skip_entry(self):
        if self._mic.active:
            return
        eid, _ = self._current()
        if eid is None:
            return
        while self._idx < len(self._plan) and self._plan[self._idx][0] == eid:
            self._idx += 1
        self._pending.pop(eid, None)
        self._refresh()

    def _commit(self):
        for eid, takes in self._pending.items():
            if len(takes) < vl.TAKES or vl.find(self._lib, eid) is None:
                continue
            vl.clear_takes(self._lib, eid)
            for pcm in takes[:vl.TAKES]:
                vl.add_take(self._lib, eid, pcm)
            self.committed.append(eid)
        self._pending = {}
        if self.committed:
            vl.save(self._lib)              # drafts that were not finished are dropped by normalize()
            self.saved.emit()

    def done(self, r):
        if not self._ambient:
            if self._guide is not None:         # (all_done may close the window a second time: nothing left to do)
                self.committed = self._guide.finish()
                self._guide = None
                if self.committed:
                    self.saved.emit()
            super().done(r)
            return
        self._amb_timer.stop()
        if self._mic.active:
            self._mic.stop()
        self._mic.close()
        super().done(r)


def record_new_phrases(parent, texts, lang=None) -> list:
    """Record `texts` as new library phrases of `lang` (TAKES takes each); only fully recorded ones are
    created. Returns the new entry ids."""
    lib = vl.load()
    lang = lang or vl.current_lang(lib)
    ids = []
    for text in texts:
        if text.strip() and vl.find_text(lib, text, lang) is None:
            e = vl.new_entry(text, lang)
            lib['entries'].append(e)
            ids.append(e['id'])
    if not ids:
        return []
    dlg = RecordDialog(lib, ids, parent=parent)
    dlg.exec()
    kept = list(dlg.committed)
    if kept:
        try:
            from core import voice_share
            voice_share.queue_library(vl.load(), kept)
        except Exception:  # noqa: BLE001
            log.exception('语音V2: 录音排队上传失败')
    return kept


# ── 3b. first-run guide ─────────────────────────────────────────────────

def _commit_phrase(eid, text, takes, lang='zh'):
    """Write one phrase (all TAKES takes) into the library file, replacing older takes of the same id."""
    lib = vl.load()
    e = vl.find(lib, eid)
    if e is None:
        e = {'id': eid, 'text': text, 'lang': lang, 'takes': [], 'created': time.strftime('%Y-%m-%d')}
        lib['entries'].append(e)
    vl.clear_takes(lib, eid)
    for pcm in takes[:vl.TAKES]:
        vl.add_take(lib, eid, pcm)
    vl.save(lib)


class _GuideAmbient(QWidget):
    """Step 1 of the guide: 10 s ambient recording inside the guide (countdown + level bar)."""
    changed = pyqtSignal()

    def __init__(self, fn, parent=None):
        super().__init__(parent)
        self.setStyleSheet('background: transparent;')
        self.fn = fn
        self._mic = None
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(8)
        row = QHBoxLayout()
        self.state = QLabel('')
        self.state.setFont(_make_font(fn, 14))
        row.addWidget(self.state, 1)
        self.btn = QPushButton('')
        self.btn.setFixedHeight(36)
        self.btn.setMinimumWidth(150)
        self.btn.setFont(_make_font(fn, 14))
        self.btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn.clicked.connect(self._toggle)
        row.addWidget(self.btn)
        v.addLayout(row)
        self.meter = QProgressBar()
        self.meter.setRange(0, 100)
        self.meter.setTextVisible(False)
        self.meter.setFixedHeight(8)
        self.meter.setStyleSheet(f'QProgressBar {{ background: {RECESSED_BG}; border: none; border-radius: 4px; }} '
                                 f'QProgressBar::chunk {{ background: {OK_GREEN}; border-radius: 4px; }}')
        v.addWidget(self.meter)
        self._tick = QTimer(self)
        self._tick.setInterval(100)
        self._tick.timeout.connect(self._countdown)
        self._t0 = 0.0
        self.refresh()

    def recording(self):
        return self._mic is not None and self._mic.active

    def refresh(self, note=''):
        has = vl.has_ambient(vl.load())
        self.state.setText(note or (ui_text('环境音已录好', 'Ambient recorded') if has
                                    else ui_text('还没录环境音', 'Not recorded yet')))
        self.state.setStyleSheet(f"color: {OK_GREEN if has and not note else WARN}; background: transparent;")
        self.btn.setText(ui_text('重录环境音', 'Re-record') if has else ui_text('开始录环境音', 'Record Ambient'))
        self.btn.setStyleSheet(SECONDARY_BTN if has else GREEN_BTN)
        self.meter.setValue(0)

    def _toggle(self):
        if self.recording():
            self._mic.stop()
            return
        lib = vl.load()
        self._mic = _Mic(lib.get('mic') or None)
        self._mic.level.connect(self._on_level, Qt.ConnectionType.QueuedConnection)
        self._mic.done.connect(self._on_done, Qt.ConnectionType.QueuedConnection)
        try:
            self._mic.open()
        except Exception as e:  # noqa: BLE001
            self._mic = None
            self.refresh(ui_text('麦克风打开失败：', 'Microphone failed: ') + str(e))
            return
        self._mic.start(AMBIENT_S, fixed=True)
        self._t0 = time.monotonic()
        self.btn.setText(ui_text('停止', 'Stop'))
        self.btn.setStyleSheet(SECONDARY_BTN)
        self._countdown()
        self._tick.start()
        self.changed.emit()

    def _countdown(self):
        el = time.monotonic() - self._t0
        left = max(0, int(AMBIENT_S - el + 0.99))
        self.state.setText(ui_text(f'正在录… 还剩 {left} 秒，请不要说话', f'Recording… {left} s left, please stay quiet'))
        self.state.setStyleSheet(f'color: {BAD}; background: transparent;')
        self.meter.setValue(int(min(100, 100 * el / AMBIENT_S)))

    def _on_level(self, rms):
        pass                                # while recording the bar shows the countdown

    def _on_done(self, pcm):
        self._tick.stop()
        mic, self._mic = self._mic, None
        if mic:
            mic.close()
        if len(pcm) < SR * 2 * 5:
            self.refresh(ui_text('太短了，请录满 10 秒。', 'Too short; please record the full 10 s.'))
        else:
            lib = vl.load()
            vl.set_ambient(lib, pcm)
            vl.save(lib)
            self.refresh()
        self.changed.emit()

    def shutdown(self):
        self._tick.stop()
        if self._mic:
            mic, self._mic = self._mic, None
            try:
                mic.done.disconnect()
            except TypeError:
                pass
            if mic.active:
                mic.stop()
            mic.close()


class _GuideRecorder(QWidget):
    """Step 3 of the guide: the guide's own batch recorder (not the standard 录音 window).

    Left: every phrase with its progress. Right: the current phrase, its take dots, level bar, state.
    「开始录音」 runs continuously — take after take, phrase after phrase — and pauses on a bad take.
    A phrase is written to the library once its 3 takes are done and the next take has been recorded
    (so 「重录上一遍」 can still undo the last take); the rest is written by finish()."""
    progress = pyqtSignal()
    all_done = pyqtSignal()

    def __init__(self, fn, parent=None):
        super().__init__(parent)
        self.setStyleSheet('background: transparent;')
        self.fn = fn
        self._plan = []                     # [(eid, text)]
        self._pending = {}                  # eid -> [pcm]
        self._history = []                  # eid of every take, in order (for 重录上一遍)
        self._committed = []
        self._skipped = set()
        self._cur = 0
        self._running = False
        self._discard = False
        self._last_pcm = b''
        self._mic = None
        self._vv = None
        h = QHBoxLayout(self)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(16)
        self.list = QListWidget()
        self.list.setFixedWidth(220)
        self.list.setFont(_make_font(fn, 14))
        self.list.setStyleSheet(LIST_QSS)
        self.list.setProperty('ui_scroll_gap', 6)
        self.list.itemClicked.connect(self._on_pick)
        h.addWidget(self.list)
        right = QVBoxLayout()
        right.setSpacing(10)
        self.pos = QLabel('')
        self.pos.setFont(_make_font(fn, 13))
        self.pos.setStyleSheet('color: #999; background: transparent;')
        right.addWidget(self.pos)
        self.big = QLabel('')
        self.big.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.big.setFont(_make_font(fn, 60, bold=True))
        self.big.setStyleSheet('color: #FFF; background: transparent;')
        self.big.setMinimumHeight(120)
        right.addWidget(self.big, 1)
        self.dots = QLabel('')
        self.dots.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.dots.setFont(_make_font(fn, 22))
        right.addWidget(self.dots)
        self.meter = QProgressBar()
        self.meter.setRange(0, 100)
        self.meter.setTextVisible(False)
        self.meter.setFixedHeight(8)
        self.meter.setStyleSheet(f'QProgressBar {{ background: {RECESSED_BG}; border: none; border-radius: 4px; }} '
                                 f'QProgressBar::chunk {{ background: {OK_GREEN}; border-radius: 4px; }}')
        right.addWidget(self.meter)
        self.state = QLabel('')
        self.state.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.state.setWordWrap(True)
        self.state.setFont(_make_font(fn, 15))
        right.addWidget(self.state)
        tip = QLabel(ui_text('用平时玩游戏的音量和语速说；3 遍可以稍微变一下快慢。',
                             'Speak as you do in game; vary the speed a little across the 3 takes.'))
        tip.setAlignment(Qt.AlignmentFlag.AlignCenter)
        tip.setWordWrap(True)
        tip.setFont(_make_font(fn, 12))
        tip.setStyleSheet('color: #888; background: transparent;')
        right.addWidget(tip)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.play_btn = QPushButton(ui_text('回放', 'Play'))
        self.redo_btn = QPushButton(ui_text('重录上一遍', 'Redo Last'))
        self.skip_btn = QPushButton(ui_text('跳过这一句', 'Skip Phrase'))
        self.go_btn = QPushButton('')
        for b in (self.play_btn, self.redo_btn, self.skip_btn, self.go_btn):
            b.setFixedHeight(38)
            b.setFont(_make_font(fn, 13))
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setStyleSheet(SECONDARY_BTN)
            row.addWidget(b)
        self.go_btn.setMinimumWidth(130)
        self.play_btn.clicked.connect(lambda: self._last_pcm and _play_raw(self._last_pcm))
        self.redo_btn.clicked.connect(self._redo_last)
        self.skip_btn.clicked.connect(self._skip)
        self.go_btn.clicked.connect(self._toggle)
        right.addLayout(row)
        h.addLayout(right, 1)
        self._next_timer = QTimer(self)
        self._next_timer.setSingleShot(True)
        self._next_timer.timeout.connect(self._start_take)
        self._done_timer = QTimer(self)     # owned: dies with the recorder (a window closed right after the last take)
        self._done_timer.setSingleShot(True)
        self._done_timer.setInterval(700)
        self._done_timer.timeout.connect(self.all_done.emit)

    # ── setup ──
    def begin(self, texts, lang=None):
        """new phrases (texts already in the library are left out)"""
        lib = vl.load()
        lang = lang or vl.current_lang(lib)
        self.begin_entries([(vl.new_entry(t)['id'], t) for t in texts if vl.find_text(lib, t, lang) is None], lang)

    def begin_entries(self, plan, lang):
        """plan: [(entry id, text)] — new ids are created when complete, existing ones get 3 new takes"""
        self.finish()
        lib = vl.load()
        self._lang = lang
        self._plan = list(plan)
        self._pending, self._history, self._committed, self._skipped = {}, [], [], set()
        self._cur, self._running, self._last_pcm = 0, False, b''
        self._vv = voice_addon()
        self._mic = _Mic(lib.get('mic') or None)
        self._mic.level.connect(self._on_level, Qt.ConnectionType.QueuedConnection)
        self._mic.done.connect(self._on_done, Qt.ConnectionType.QueuedConnection)
        try:
            self._mic.open()
        except Exception as e:  # noqa: BLE001
            self._mic = None
            self._set_state(ui_text('麦克风打开失败：', 'Microphone failed: ') + str(e), BAD)
        self._refresh()

    # ── state ──
    def _takes(self, eid):
        return len(self._pending.get(eid, []))

    def _done(self, eid):
        return eid in self._committed and eid not in self._pending

    def _complete(self, eid):
        return self._done(eid) or self._takes(eid) >= vl.TAKES

    def _next_open(self, start):
        n = len(self._plan)
        for k in list(range(start, n)) + list(range(0, start)):
            eid = self._plan[k][0]
            if not self._complete(eid) and eid not in self._skipped:
                return k
        return None

    def _set_state(self, text, color='#DDD'):
        self.state.setText(text)
        self.state.setStyleSheet(f'color: {color}; background: transparent;')

    def _refresh(self):
        self.list.blockSignals(True)
        self.list.clear()
        for k, (eid, text) in enumerate(self._plan):
            if self._complete(eid):
                mark = '✓'
            elif eid in self._skipped:
                mark = ui_text('跳过', 'skipped')
            else:
                n = self._takes(eid)
                mark = '●' * n + '○' * (vl.TAKES - n)
            it = QListWidgetItem(f'{text}\t{mark}')
            it.setData(Qt.ItemDataRole.UserRole, k)
            self.list.addItem(it)
        self.list.blockSignals(False)
        if not self._plan:
            return
        self.list.setCurrentRow(self._cur)
        eid, text = self._plan[self._cur]
        n = self._takes(eid)
        self.big.setText(text)
        self.pos.setText(ui_text(f'第 {self._cur + 1} / {len(self._plan)} 句', f'Phrase {self._cur + 1} / {len(self._plan)}')
                         + ('' if self._complete(eid) else
                            ui_text(f'  ·  第 {min(n + 1, vl.TAKES)} / {vl.TAKES} 遍', f'  ·  take {min(n + 1, vl.TAKES)} / {vl.TAKES}')))
        filled = vl.TAKES if self._complete(eid) else n
        self.dots.setText(f"<span style='color:{OK_GREEN}'>{'●  ' * filled}</span>"
                          f"<span style='color:#555'>{'●  ' * (vl.TAKES - filled)}</span>")
        busy = self._mic is not None and self._mic.active
        self.go_btn.setText(ui_text('暂停', 'Pause') if self._running else
                            ui_text('开始录音', 'Start Recording') if not self._history else ui_text('继续录音', 'Continue'))
        self.go_btn.setStyleSheet(SECONDARY_BTN if self._running else GREEN_BTN)
        self.go_btn.setEnabled(self._mic is not None and (self._running or self._next_open(self._cur) is not None))
        self.play_btn.setEnabled(bool(self._last_pcm) and not busy)
        self.redo_btn.setEnabled(self._can_redo() and not self._running)
        self.skip_btn.setEnabled(not self._running and not self._complete(eid))
        self.progress.emit()

    def kept(self):
        return list(self._committed)

    def missed(self):
        return [t for eid, t in self._plan if eid not in self._committed]

    def recording(self):
        return self._running

    # ── flow ──
    def _toggle(self):
        if self._running:
            self._pause()
            return
        k = self._next_open(self._cur)
        if k is None:
            return
        self._cur = k
        self._running = True
        self._start_take()

    def _pause(self, note=None):
        self._running = False
        self._next_timer.stop()
        if self._mic is not None and self._mic.active:
            self._discard = True
            self._mic.stop()
        self._set_state(note or ui_text('已暂停。点「继续录音」接着录。', 'Paused. Press Continue to go on.'))
        self._refresh()

    def _start_take(self):
        if not self._running or self._mic is None:
            return
        eid, text = self._plan[self._cur]
        self._mic.start(TAKE_MAX_S)
        self._set_state(ui_text(f'请说「{text}」… 说完会自动停', f'Say "{text}"… stops when you finish'), BAD)
        self._refresh()

    def _on_level(self, rms):
        import math
        self.meter.setValue(int(min(100, 100 * math.log10(1 + rms) / math.log10(1 + 12000))))

    def _on_done(self, pcm):
        if self._discard:
            self._discard = False
            self._refresh()
            return
        problem = self._vv.check_take(pcm) if self._vv else ('' if len(pcm) > SR * 0.6 else 'too_short')
        if problem and problem != 'clipped':
            self._pause(ui_text(*TAKE_PROBLEMS.get(problem, TAKE_PROBLEMS['no_speech'])) +
                        ui_text(' 点「继续录音」再录这一遍。', ' Press Continue to record it again.'))
            self.state.setStyleSheet(f'color: {WARN}; background: transparent;')
            return
        eid, _text = self._plan[self._cur]
        self._pending.setdefault(eid, []).append(pcm)
        self._history.append(eid)
        self._last_pcm = pcm
        self._commit_ready()
        if self._takes(eid) >= vl.TAKES:
            k = self._next_open(self._cur + 1 if self._cur + 1 < len(self._plan) else 0)
            if k is None:
                self._running = False
                self._commit_all()
                self._set_state(ui_text('全部录完了！', 'All recorded!'), OK_GREEN)
                self._refresh()
                self._done_timer.start()
                return
            self._cur = k
        note = ui_text('有点爆音，下次离麦克风远一点。', 'A bit loud; move back a little next time.') if problem else ''
        self._set_state((note + ' ' if note else '') + ui_text('已保存，准备下一遍…', 'Saved, next take…'),
                        WARN if problem else OK_GREEN)
        self._refresh()
        if self._running:
            self._next_timer.start(800)

    def _commit_ready(self):
        """phrases with all takes, except the one the last take belongs to (重录上一遍 may still undo it)"""
        last = self._history[-1] if self._history else None
        for eid, text in self._plan:
            if eid != last and self._takes(eid) >= vl.TAKES:
                self._commit(eid, text)

    def _commit_all(self):
        for eid, text in self._plan:
            if self._takes(eid) >= vl.TAKES:
                self._commit(eid, text)

    def _commit(self, eid, text):
        _commit_phrase(eid, text, self._pending.pop(eid), getattr(self, '_lang', 'zh'))
        if eid not in self._committed:
            self._committed.append(eid)

    def _can_redo(self):
        """the last take is still in memory (not written with its phrase yet)"""
        return bool(self._history) and bool(self._pending.get(self._history[-1]))

    def _redo_last(self):
        if not self._can_redo() or self._running:
            return
        eid = self._history.pop()
        if self._pending.get(eid):
            self._pending[eid].pop()
        self._cur = next(k for k, p in enumerate(self._plan) if p[0] == eid)
        self._set_state(ui_text('上一遍已删除，点「继续录音」重录。', 'Last take removed; press Continue to record it again.'))
        self._refresh()

    def _skip(self):
        if self._running or not self._plan:
            return
        eid, _ = self._plan[self._cur]
        self._skipped.add(eid)
        self._pending.pop(eid, None)
        self._history = [h for h in self._history if h != eid]
        k = self._next_open(self._cur)
        if k is not None:
            self._cur = k
        self._set_state(ui_text('已跳过，这句不会加入语音库。', 'Skipped; this phrase is not added.'))
        self._refresh()

    def _on_pick(self, item):
        if self._running:
            return
        k = item.data(Qt.ItemDataRole.UserRole)
        eid, _ = self._plan[k]
        self._skipped.discard(eid)
        if self._done(eid):                 # recorded already: 3 new takes replace them (old ones stay until then)
            self._pending[eid] = []
        self._cur = k
        self._set_state(ui_text('点「继续录音」录这一句。', 'Press Continue to record this phrase.'))
        self._refresh()

    def finish(self):
        """Stop, write every phrase with all takes; returns the ids written in this session."""
        self._running = False
        self._next_timer.stop()
        self._done_timer.stop()
        if self._mic is not None:
            mic, self._mic = self._mic, None
            try:
                mic.done.disconnect()
            except TypeError:
                pass
            if mic.active:
                mic.stop()
            mic.close()
        self._commit_all()
        return self.kept()


class VoiceOnboardingDialog(_Shell):
    """First time in 语音V2 (library empty): ① ambient → ② phrases (suggestions, editable) → ③ batch record,
    all inside this window. `go_mapping` is True when the user leaves with 「去语音映射配按键」."""

    P_AMBIENT, P_PHRASES, P_RECORD, P_DONE, P_PACK = range(5)

    def __init__(self, parent=None):
        from PyQt6.QtWidgets import QStackedWidget
        super().__init__(ui_text('语音V2 · 新手引导', 'Voice V2 · Getting Started'), (860, 700), parent, 'v2guide')
        from views.voice2_widgets import claims_mic
        claims_mic(self)                  # toolbar level meter steps aside while the guide is open
        self.go_mapping = False
        self.lang = vl.current_lang()
        self.with_pack = not vl.lang_ready(self.lang)          # English without its pack: download first
        steps = [('环境音', 'Ambient'), ('口令', 'Phrases'), ('录音', 'Record')]
        self.STEPS = [('英文包', 'English pack')] + steps if self.with_pack else steps
        self.steps_lbl = self.label('', 14, '#888', wrap=False)
        self.root.addWidget(self.steps_lbl)
        self.stack = QStackedWidget()
        self.stack.setStyleSheet('background: transparent;')
        self.root.addWidget(self.stack, 1)
        self.stack.addWidget(self._page_ambient())
        self.stack.addWidget(self._page_phrases())
        self.stack.addWidget(self._page_record())
        self.stack.addWidget(self._page_done())
        self.stack.addWidget(self._page_pack())
        self._back = self.button(ui_text('上一步', 'Back'), slot=self._go_back)
        self._close_btn = self.button(ui_text('关闭', 'Close'), slot=self.reject)
        self._next = self.button(ui_text('下一步', 'Next'), True, self._go_next)
        self._finish([self._back, self._close_btn, self._next])
        self._show_step(self.P_PACK if self.with_pack else self.P_AMBIENT)

    # ── pages ──
    def _page(self):
        w = QWidget()
        w.setStyleSheet('background: transparent;')
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 4, 0, 0)
        v.setSpacing(12)
        return w, v

    def _page_ambient(self):
        w, v = self._page()
        v.addWidget(self.label(ui_text('新的语音版本用你自己的声音来识别', 'The new voice version recognises your own voice'),
                               17, '#FFF'))
        card = self.card()
        lay = QVBoxLayout(card)
        lay.setContentsMargins(16, 12, 16, 12)
        lay.setSpacing(6)
        for zh, en in (('认得准很多：拿你录的声音来比对，口音、方言都能认。',
                        'Much more accurate: it compares with your own recordings, any accent or dialect works.'),
                       ('需要先录好口令：每句录 3 遍，一句大约 10 秒。',
                        'Record your phrases first: 3 takes each, about 10 s per phrase.'),
                       ('只录一次：以后换方案不用重录，在「语音映射」里改按键就行。',
                        'Record once: switching profiles needs no new recordings, just change the mapping.'),
                       ('同一句口令，在不同方案里可以对应不同的操作。',
                        'The same phrase can do something different in each profile.')):
            lay.addWidget(self.label('• ' + ui_text(zh, en), 13, '#DDD'))
        v.addWidget(card)
        v.addSpacing(6)
        v.addWidget(self.label(ui_text('第一步：录 10 秒环境音', 'Step 1: record 10 s of ambient sound'), 15, '#FFF'))
        v.addWidget(self.label(ui_text(
            '保持你平时玩游戏的环境（可以开着游戏声音），这 10 秒里不要说话。它用来分辨你的口令和背景声音，减少误触。',
            'Keep your usual game background (game sound on is fine) and do not talk for these 10 s. '
            'It tells your phrases apart from the background and cuts false triggers.'), 13, '#AAA'))
        self.ambient = _GuideAmbient(self.fn)
        self.ambient.changed.connect(lambda: self._show_step(self.P_AMBIENT))
        v.addWidget(self.ambient)
        v.addStretch()
        return w

    def _page_pack(self):
        w, v = self._page()
        v.addWidget(self.label(ui_text('录音语言是英文：先下载语音V2 英文包', 'English recording language: get the Voice V2 English pack first'),
                               17, '#FFF'))
        v.addWidget(self.label(ui_text(
            '英文口令用一个专门的英文识别模型来听，同时对照你自己录的声音。英文包约 170 MB，只需要下载一次；'
            '以后在语音映射里可以随时切回中文。',
            'English phrases are heard by a dedicated English speech model, together with your own recordings. '
            'The English pack is about 170 MB and is downloaded once; you can switch back to Chinese in Voice Mapping any time.'),
            13, '#AAA'))
        row = QHBoxLayout()
        self.pack_state = self.label('', 14, WARN, wrap=False)
        row.addWidget(self.pack_state, 1)
        self.pack_btn = QPushButton(ui_text('下载英文包', 'Download English Pack'))
        self.pack_btn.setFixedHeight(36)
        self.pack_btn.setMinimumWidth(160)
        self.pack_btn.setFont(_make_font(self.fn, 14))
        self.pack_btn.setStyleSheet(GREEN_BTN)
        self.pack_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.pack_btn.clicked.connect(self._get_pack)
        row.addWidget(self.pack_btn)
        v.addLayout(row)
        v.addStretch()
        return w

    def _get_pack(self):
        ensure_lang_pack(self, 'en')
        self._show_step(self.P_PACK)

    def _page_phrases(self):
        w, v = self._page()
        v.addWidget(self.label(ui_text('第二步：确认要录的口令', 'Step 2: check the phrases to record'), 15, '#FFF'))
        v.addWidget(self.label(ui_text(
            '我预设了一些常用口令，每行一个。觉得合适就直接下一步；也可以改、删、加。',
            'Here are some common phrases, one per line. Go on if they suit you, or edit, delete and add.'), 13, '#AAA'))
        self.edit = QPlainTextEdit()
        self.edit.setFont(_make_font(self.fn, 15))
        self.edit.setStyleSheet(f'QPlainTextEdit {{ background: {RECESSED_BG}; color: #FFF; border: 2px solid #3A3A3A; '
                                f'border-radius: 6px; padding: 8px; }} QPlainTextEdit:focus {{ border-color: {GREEN}; }}')
        lib = vl.load()
        self.edit.setPlainText('\n'.join(t for t in vl.presets(self.lang) if vl.find_text(lib, t, self.lang) is None))
        self.edit.textChanged.connect(self._preview)
        v.addWidget(self.edit, 1)
        self.info = self.label('', 13, '#999')
        v.addWidget(self.info)
        return w

    def _page_record(self):
        w, v = self._page()
        v.addWidget(self.label(ui_text('第三步：录音（每句 3 遍）', 'Step 3: record (3 takes each)'), 15, '#FFF'))
        v.addWidget(self.label(ui_text(
            '点「开始录音」后会一句接一句自动录下去：看到口令就说，说完自动停，然后自动录下一遍。'
            '想歇一下就点「暂停」；录得不好就「重录上一遍」。',
            'Press Start Recording and it goes on by itself: say the phrase you see, it stops when you finish and '
            'moves to the next take. Pause any time; Redo Last if a take went wrong.'), 13, '#AAA'))
        self.recorder = _GuideRecorder(self.fn)
        self.recorder.progress.connect(self._on_record_progress)
        self.recorder.all_done.connect(self._record_finished)
        v.addWidget(self.recorder, 1)
        return w

    def _page_done(self):
        w, v = self._page()
        v.addWidget(self.label(ui_text('录好了', 'All set'), 17, '#FFF'))
        self.done_lbl = self.label('', 14, '#DDD')
        v.addWidget(self.done_lbl)
        self.skip_lbl = self.label('', 13, WARN)
        v.addWidget(self.skip_lbl)
        v.addSpacing(6)
        v.addWidget(self.label(ui_text(
            '接下来去「语音映射」给口令配按键。每个方案可以配不同的按键；口令和录音所有方案共用，以后不用重录。'
            '以后想加口令，在语音库里点「新建口令」。',
            'Next, map keys to your phrases in Voice Mapping. Each profile can use different keys; phrases and '
            'recordings are shared and never need recording again. Add more later with New Phrases in the library.'),
            13, '#AAA'))
        v.addStretch()
        return w

    # ── flow ──
    def _show_step(self, page):
        self.stack.setCurrentIndex(page)
        step = 0 if page == self.P_PACK else min(page, 2) + (1 if self.with_pack else 0)
        parts = []
        for k, (zh, en) in enumerate(self.STEPS):
            text = f"{'①②③④'[k]} {ui_text(zh, en)}"
            parts.append(f"<span style='color:{GREEN}; font-weight:bold'>{text}</span>" if k == step else text)
        self.steps_lbl.setText('  →  '.join(parts))
        self._back.setVisible(page == self.P_PHRASES)
        self._close_btn.setVisible(page == self.P_DONE)
        if page == self.P_PACK:
            ready = vl.lang_ready(self.lang)
            self.pack_state.setText(ui_text('英文包已安装', 'English pack installed') if ready
                                    else ui_text('还没安装英文包', 'English pack not installed'))
            self.pack_state.setStyleSheet(f"color: {OK_GREEN if ready else WARN}; background: transparent;")
            self.pack_btn.setVisible(not ready)
            self._next.setText(ui_text('下一步', 'Next'))
            self._next.setEnabled(ready)
        elif page == self.P_AMBIENT:
            self._next.setText(ui_text('下一步', 'Next'))
            self._next.setEnabled(vl.has_ambient(vl.load()) and not self.ambient.recording())
        elif page == self.P_PHRASES:
            self._next.setText(ui_text('下一步：录音', 'Next: Record'))
            self._preview()
        elif page == self.P_RECORD:
            self._next.setText(ui_text('录完了，下一步', 'Done Recording'))
            self._on_record_progress()
        else:
            kept = bool(vl.entries_of(vl.load(), self.lang))
            self._next.setText(ui_text('去语音映射配按键', 'Map Keys Now') if kept else ui_text('回去录音', 'Back to Recording'))
            self._next.setEnabled(True)
        self._next.setMinimumWidth(max(96, self._next.fontMetrics().horizontalAdvance(self._next.text()) + 32))

    def _texts(self):
        return vl.parse_batch(self.edit.toPlainText(), vl.load(), self.lang)

    def _preview(self):
        new, dup = self._texts()
        minutes = max(1, round(len(new) * 10 / 60))
        parts = [ui_text(f'将录 {len(new)} 句，每句 3 遍，大约 {minutes} 分钟',
                         f'{len(new)} phrases, 3 takes each, about {minutes} min')]
        if dup:
            parts.append(ui_text('已在语音库里：', 'Already in the library: ') + '、'.join(dup))
        self.info.setText(ui_text('；', '; ').join(parts + batch_notes(self.edit.toPlainText(), vl.load(), self.lang)))
        self._next.setEnabled(bool(new))

    def _on_record_progress(self):
        if self.stack.currentIndex() == self.P_RECORD:
            self._next.setEnabled(not self.recorder.recording())

    def _record_finished(self):
        if self.stack.currentIndex() != self.P_RECORD:
            return
        self.recorder.finish()
        names = [t for eid, t in self.recorder._plan if eid in self.recorder.kept()]
        missed = self.recorder.missed()
        self.done_lbl.setText(ui_text(f'已加入语音库（{len(names)} 句）：', f'Added to the library ({len(names)}): ')
                              + ('、'.join(names) if names else ui_text('还没有', 'none yet')))
        self.skip_lbl.setText(ui_text('没录完、没有加入：', 'Not finished, not added: ') + '、'.join(missed) if missed else '')
        self.edit.setPlainText('\n'.join(missed))          # a second round starts with what is left
        if names:
            try:
                from core import voice_share
                voice_share.queue_library(vl.load(), self.recorder.kept())
            except Exception:  # noqa: BLE001
                log.exception('语音V2: 录音排队上传失败')
        self._show_step(self.P_DONE)

    def _go_back(self):
        self._show_step(max(0, self.stack.currentIndex() - 1))

    def _go_next(self):
        i = self.stack.currentIndex()
        if i == self.P_PACK:
            if vl.lang_ready(self.lang):
                self._show_step(self.P_AMBIENT)
        elif i == self.P_AMBIENT:
            self._show_step(self.P_PHRASES)
        elif i == self.P_PHRASES:
            texts, _ = self._texts()
            if texts:
                self.recorder.begin(texts, self.lang)
                self._show_step(self.P_RECORD)
        elif i == self.P_RECORD:
            self._record_finished()
        elif vl.entries_of(vl.load(), self.lang):
            self.go_mapping = True
            self.accept()
        else:
            self._show_step(self.P_PHRASES)

    def done(self, r):
        self.ambient.shutdown()
        self.recorder.finish()              # closing mid-way keeps every phrase that has all its takes
        super().done(r)


def _play_raw(pcm: bytes):
    """Play int16 mono 16 kHz through the default output (sounddevice RawOutputStream, no numpy)."""
    import sounddevice as sd

    def run():
        try:
            with sd.RawOutputStream(samplerate=SR, channels=1, dtype='int16') as out:
                out.write(pcm)
        except Exception:  # noqa: BLE001
            log.exception('回放失败')
    threading.Thread(target=run, daemon=True).start()


def delete_phrase_message(text, users):
    msg = ui_text(f'从语音库删除「{text}」和它的录音？删除后不能恢复。',
                  f'Delete "{text}" and its recordings from the library? This cannot be undone.')
    if users:
        msg += ui_text(f'\n用到它的方案（{"、".join(users)}）里，这句口令的设置也会失效。',
                       f'\nIts setting stops working in: {", ".join(users)}.')
    return msg


def binding_text(keys, action='click', hold=None):
    """What a mapped phrase does, short: 「w · 按下」, 「w · 自动」, 「回中」, 「取消全部」."""
    from core.i18n import t
    keys = (keys or '').strip()
    scope = vl.cancel_scope(keys)
    if scope:
        return ui_text('取消全部', 'Cancel all') if scope == 'all' else ui_text('取消上一个', 'Cancel last')
    if keys.startswith('recenter:'):
        return ui_text('回中', 'Recenter')
    act = {'click': t('voice_dialog.action_click'), 'press': t('voice_dialog.action_press'),
           'release': t('voice_dialog.action_release'), 'auto': ui_text('自动', 'Auto')}.get(action, action)
    if action == 'auto' and hold == 'cancel':
        act += ui_text(' · 长按', ' · hold')
    return f'{keys} · {act}'


# ── 4. voice library ────────────────────────────────────────────────────

class LibraryDialog(_Shell):
    """Global phrases (each with its recordings): play / re-record / delete; ambient clip."""
    changed = pyqtSignal()

    def __init__(self, profiles: dict, parent=None):
        super().__init__(ui_text('语音库', 'Voice Library'), (980, 680), parent, 'v2lib')
        self._profiles = profiles
        self._lib = vl.load()
        self.root.addWidget(self.label(ui_text(
            '语音库里的口令和录音所有方案共用；每个方案在「语音映射」里给它们配不同的按键。',
            'Phrases and recordings here are shared by every profile; each profile maps them to its own keys in Voice Mapping.'),
            13, '#AAA'))
        # one row, two dark cards: 录音语言 (left) | 环境音 (right)
        top = QHBoxLayout()
        top.setSpacing(12)
        lang_card = self.card()
        lang_card.setFixedWidth(300)
        lr = QHBoxLayout(lang_card)
        lr.setContentsMargins(14, 10, 14, 10)
        lr.addWidget(self.label(ui_text('录音语言', 'Recording language'), 14, '#DDD', wrap=False))
        from views.voice2_widgets import _ChevronCombo
        self.lang_combo = _ChevronCombo()
        self.lang_combo.setCursor(Qt.CursorShape.PointingHandCursor)
        self.lang_combo.setFixedHeight(32)
        self.lang_combo.setFont(_make_font(self.fn, 13))
        self.lang_combo.setStyleSheet(
            f"QComboBox {{ background: #2A2A2A; color: #E0E0E0; border: 1px solid #444; border-radius: 6px; padding: 2px 26px 2px 10px; }} "
            f"QComboBox:hover {{ border-color: #666; }} QComboBox::drop-down {{ border: none; width: 22px; }} "
            f"QComboBox QAbstractItemView {{ background: #2A2A2A; color: #E0E0E0; selection-background-color: {GREEN}; "
            f"selection-color: #000; border: 1px solid #444; }}")
        for key in vl.LANGS:
            self.lang_combo.addItem(LANG_NAMES[key], key)
        self.lang_combo.setCurrentIndex(vl.LANGS.index(vl.current_lang(self._lib)))
        self.lang_combo.currentIndexChanged.connect(self._on_lang)
        lr.addWidget(self.lang_combo, 1)
        top.addWidget(lang_card)
        amb = self.card()
        row = QHBoxLayout(amb)
        row.setContentsMargins(14, 10, 14, 10)
        self.amb_lbl = self.label('', 14, '#DDD', wrap=False)
        row.addWidget(self.amb_lbl, 1)
        self.amb_play = QPushButton(ui_text('回放', 'Play'))
        self.amb_rec = QPushButton(ui_text('重录环境音', 'Re-record'))
        for b in (self.amb_play, self.amb_rec):
            b.setStyleSheet(SECONDARY_BTN)
            b.setFixedHeight(32)
            row.addWidget(b)
        self.amb_play.clicked.connect(lambda: self._play_file(vl.ambient_path(self._lib)))
        self.amb_rec.clicked.connect(self._record_ambient)
        top.addWidget(amb, 1)
        self.root.addLayout(top)
        body = QHBoxLayout()
        self.list = QListWidget()
        self.list.setStyleSheet(LIST_QSS)
        self.list.setFont(_make_font(self.fn, 14))
        self.list.setFixedWidth(300)
        from views.voice2_widgets import PhraseDelegate
        from views.voice_settings_dialog import _ICON_FONT, _detect_icon_font
        _detect_icon_font()
        from views import voice_settings_dialog as _vsd
        self.list.setItemDelegate(PhraseDelegate(_vsd._ICON_FONT, self.fn, self.list))
        self.list.setProperty('ui_scroll_gap', 6)
        self.list.currentRowChanged.connect(self._show)
        body.addWidget(self.list)
        right = QVBoxLayout()
        self.name = self.label('', 22, '#FFF')
        right.addWidget(self.name)
        self.detail = self.label('', 13, '#BBB')
        right.addWidget(self.detail)
        takes_row = QHBoxLayout()
        self.take_btns = []
        for i in range(vl.TAKES):
            b = QPushButton(ui_text(f'回放第 {i + 1} 遍', f'Play take {i + 1}'))
            b.setStyleSheet(SECONDARY_BTN)
            b.setFixedHeight(32)
            b.clicked.connect(lambda _, k=i: self._play_take(k))
            takes_row.addWidget(b)
            self.take_btns.append(b)
        right.addLayout(takes_row)
        acts = QHBoxLayout()
        self.rec_btn = QPushButton(ui_text('重新录 3 遍', 'Record 3 Takes'))
        self.rec_btn.setStyleSheet(GREEN_BTN)
        self.rec_btn.setFixedHeight(36)
        self.rec_btn.clicked.connect(self._record)
        self.del_btn = QPushButton(ui_text('删除这句口令', 'Delete Phrase'))
        self.del_btn.setStyleSheet(SECONDARY_BTN)
        self.del_btn.setFixedHeight(36)
        self.del_btn.clicked.connect(self._delete)
        acts.addWidget(self.rec_btn)
        acts.addWidget(self.del_btn)
        right.addLayout(acts)
        # 用在方案: one row per profile with what the phrase does there (scrolls inside its card)
        right.addSpacing(10)
        self.users_title = self.label('', 14, '#FFF', wrap=False)
        right.addWidget(self.users_title)
        users_card = self.card()
        uv = QVBoxLayout(users_card)
        uv.setContentsMargins(14, 8, 6, 8)
        uv.setSpacing(0)
        self.users_list = QListWidget()
        self.users_list.setSelectionMode(QListWidget.SelectionMode.NoSelection)
        self.users_list.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.users_list.setStyleSheet('QListWidget { background: transparent; border: none; outline: none; } '
                                      'QListWidget::item { background: transparent; border: none; padding: 0; }')
        self.users_list.setProperty('ui_scroll_gap', 4)
        uv.addWidget(self.users_list)
        self.users_empty = self.label(ui_text('还没有方案用它。去「语音映射」给它配按键。',
                                              'No profile uses it yet. Map a key to it in Voice Mapping.'), 13, '#999')
        self.users_empty.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self.users_empty.setContentsMargins(0, 6, 0, 0)
        uv.addWidget(self.users_empty)
        right.addWidget(users_card, 1)
        body.addLayout(right, 1)
        self.root.addLayout(body, 1)
        self._new = self.button(ui_text('新建口令', 'New Phrases'), slot=self._batch)
        self._import = self.button(ui_text('导入语音库', 'Import Library'), slot=self._import_library)
        self._export = self.button(ui_text('导出语音库', 'Export Library'), slot=self._export_library)
        self._close = self.button(ui_text('关闭', 'Close'), True, self.accept)
        self._finish([self._new, self._import, self._export, self._close])
        self._reload()

    def _reload(self, select=None):
        self._lib = vl.load()
        has = vl.has_ambient(self._lib)
        self.amb_lbl.setText(ui_text('环境音：已录' if has else '环境音：还没录（语音映射前需要先录）',
                                     'Ambient: recorded' if has else 'Ambient: not recorded yet (needed before mapping)'))
        self.amb_lbl.setStyleSheet(f"color: {OK_GREEN if has else WARN}; background: transparent;")
        self.amb_play.setEnabled(has)
        cur = select or (self._entry()['id'] if self._entry() else None)
        self.list.blockSignals(True)
        self.list.clear()
        row = 0
        from views.voice2_widgets import MISSING_ROLE, RECORDED_ROLE, STATUS_ROLE
        for i, e in enumerate(vl.entries_of(self._lib)):
            n = len(vl.take_paths(e))
            it = QListWidgetItem(e['text'])
            it.setData(Qt.ItemDataRole.UserRole, e['id'])
            it.setData(RECORDED_ROLE, False)        # every phrase is recorded: no marker needed
            it.setData(STATUS_ROLE, '' if n >= vl.TAKES else ui_text('录音文件缺失', 'Recording missing'))
            it.setData(MISSING_ROLE, n < vl.TAKES)
            self.list.addItem(it)
            if e['id'] == cur:
                row = i
        self.list.blockSignals(False)
        if self.list.count():
            self.list.setCurrentRow(row)
        self._show(self.list.currentRow())

    def _entry(self):
        it = self.list.currentItem() if hasattr(self, 'list') else None
        return vl.find(self._lib, it.data(Qt.ItemDataRole.UserRole)) if it else None

    def _show(self, _row):
        e = self._entry()
        for w in [self.rec_btn, self.del_btn] + self.take_btns:
            w.setEnabled(e is not None)
        if not e:
            self.name.setText('')
            lang = LANG_NAMES[vl.current_lang(self._lib)]
            self.detail.setText(ui_text(f'还没有{lang}口令，点「新建口令」：写下口令，每句录 3 遍。',
                                        f'No {lang} phrases yet. Use New Phrases: write them, record each 3 times.'))
            self._show_users([])
            return
        paths = vl.take_paths(e)
        self.name.setText(e['text'])
        self.detail.setText(ui_text(f'录音：{len(paths)} 遍', f'Recordings: {len(paths)} takes'))
        for i, b in enumerate(self.take_btns):
            b.setEnabled(i < len(paths))
        rows = []
        for name, cfg in self._profiles.items():
            b = vl.bindings(cfg).get(e['id'])
            if vl.is_mapped(b):
                rows.append((name, binding_text(b['keys'], b.get('action', 'click'), b.get('hold'))))
        self._show_users(rows)

    def _show_users(self, rows):
        self.users_title.setText(ui_text(f'用在方案（{len(rows)}）', f'Used in profiles ({len(rows)})'))
        self.users_list.clear()
        self.users_list.setVisible(bool(rows))
        self.users_empty.setVisible(not rows and self._entry() is not None)
        for name, what in rows:
            w = QWidget()
            w.setStyleSheet('background: transparent;')
            r = QHBoxLayout(w)
            r.setContentsMargins(0, 6, 8, 6)
            r.setSpacing(12)
            n = QLabel(name)
            n.setFont(_make_font(self.fn, 14))
            n.setStyleSheet('color: #EEE; background: transparent;')
            r.addWidget(n, 1)
            v = QLabel(what)
            v.setFont(_make_font(self.fn, 13))
            v.setStyleSheet('color: #AAA; background: transparent;')
            r.addWidget(v)
            it = QListWidgetItem()
            it.setSizeHint(QSize(0, w.sizeHint().height()))
            it.setFlags(Qt.ItemFlag.NoItemFlags)
            self.users_list.addItem(it)
            self.users_list.setItemWidget(it, w)

    def _play_file(self, path):
        if not path:
            return
        import wave
        with wave.open(path, 'rb') as w:
            _play_raw(w.readframes(w.getnframes()))

    def _play_take(self, k):
        e = self._entry()
        if e:
            paths = vl.take_paths(e)
            if k < len(paths):
                self._play_file(paths[k])

    def _record(self):
        e = self._entry()
        if not e:
            return
        dlg = RecordDialog(self._lib, [e['id']], parent=self)
        dlg.exec()
        self.changed.emit()
        self._reload(e['id'])

    def _record_ambient(self):
        dlg = RecordDialog(self._lib, ambient=True, parent=self)
        dlg.exec()
        self.changed.emit()
        self._reload()

    def _on_lang(self, _i):
        lang = self.lang_combo.currentData()
        if not change_lang(self, lang):
            self.lang_combo.blockSignals(True)
            self.lang_combo.setCurrentIndex(vl.LANGS.index(vl.current_lang()))
            self.lang_combo.blockSignals(False)
            return
        self.changed.emit()
        self._reload()

    def _batch(self):
        lang = vl.current_lang()
        dlg = BatchNewDialog(vl.load(), self, lang)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        ids = record_new_phrases(self, dlg.texts, lang)
        self.changed.emit()
        self._reload(ids[0] if ids else None)

    def _export_library(self):
        """导出语音库: every phrase + its recordings in one zip (no ambient clip / microphone)."""
        import os
        from PyQt6.QtWidgets import QFileDialog
        from views.profile_manager_dialog import _StyledMessageDialog
        if not any(len(vl.take_paths(e)) >= vl.TAKES for e in vl.load()['entries']):
            _StyledMessageDialog(ui_text('导出语音库', 'Export Library'),
                                 ui_text('语音库还是空的。', 'The voice library is empty.'), self).exec()
            return
        default = os.path.join(os.path.expanduser('~'), 'Desktop',
                               ui_text('蛋挞语音库', 'TEGGTouch-voice-library') + time.strftime('-%Y%m%d') + '.zip')
        path, _ = QFileDialog.getSaveFileName(self, ui_text('导出语音库', 'Export Library'), default, 'Zip (*.zip)')
        if not path:
            return
        if not path.lower().endswith('.zip'):
            path += '.zip'
        try:
            n = vl.export_zip(path)
        except Exception as e:  # noqa: BLE001
            log.exception('语音库: 导出失败')
            _StyledMessageDialog(ui_text('导出失败', 'Export failed'), str(e), self).exec()
            return
        _StyledMessageDialog(ui_text('导出语音库', 'Export Library'), ui_text(
            f'已导出 {n} 句口令和录音：\n{path}\n\n环境音和麦克风不导出，换电脑后请在那台电脑上重录环境音。',
            f'Exported {n} phrases with their recordings:\n{path}\n\n'
            f'The ambient clip and microphone are not included; record the ambient again on the other computer.'),
            self).exec()

    def _import_library(self):
        """导入语音库: add the zip's phrases; phrases already here (same id or same words) stay as they are."""
        import os
        from PyQt6.QtWidgets import QFileDialog
        from views.profile_manager_dialog import _StyledMessageDialog
        path, _ = QFileDialog.getOpenFileName(self, ui_text('导入语音库', 'Import Library'),
                                              os.path.join(os.path.expanduser('~'), 'Desktop'), 'Zip (*.zip)')
        if not path:
            return
        try:
            r = vl.import_zip(path)
        except ValueError as e:
            _StyledMessageDialog(ui_text('导入失败', 'Import failed'), str(e), self).exec()
            return
        except Exception as e:  # noqa: BLE001
            log.exception('语音库: 导入失败')
            _StyledMessageDialog(ui_text('导入失败', 'Import failed'), str(e), self).exec()
            return
        msg = ui_text(f'新增 {r["added"]} 句口令。', f'Added {r["added"]} phrases.')
        if r['kept']:
            msg += ui_text(f'\n{r["kept"]} 句本机已有，保留本机的录音。',
                           f"\n{r['kept']} already here; kept this computer's recordings.")
        if r['bad']:
            msg += ui_text(f'\n{r["bad"]} 句录音不完整，已跳过。',
                           f'\n{r["bad"]} had incomplete recordings and were skipped.')
        if r['added']:
            msg += ui_text('\n方案里待补录的同名口令会自动用上这些录音。',
                           '\nPending phrases with the same words in your profiles now use these recordings.')
        self.changed.emit()
        self._reload()
        _StyledMessageDialog(ui_text('导入语音库', 'Import Library'), msg, self).exec()

    def _delete(self):
        e = self._entry()
        if not e:
            return
        users = vl.used_by(e['id'], self._profiles)
        from views.profile_manager_dialog import _StyledConfirmDialog
        msg = delete_phrase_message(e['text'], users)
        if _StyledConfirmDialog(ui_text('删除口令', 'Delete Phrase'), msg, self).exec() != QDialog.DialogCode.Accepted:
            return
        vl.remove_entry(self._lib, e['id'])
        vl.save(self._lib)
        self.changed.emit()
        self._reload()


# ── 5. V2 test popup ────────────────────────────────────────────────────

class Voice2TestDialog(_Shell):
    """Live test of this profile's mapped phrases: level, sensitivity, path + score, right / wrong marks."""

    def __init__(self, config: dict, parent=None, share=False):
        super().__init__(ui_text('语音V2 测试', 'Voice V2 Test'), (1100, 720), parent, 'v2test')
        from views.voice2_widgets import claims_mic
        claims_mic(self)                  # toolbar level meter pauses while testing
        self._config = config
        self._lib = vl.load()
        self._share = share
        self._records = []
        self._engine = None
        top = QHBoxLayout()
        top.addWidget(self.label(ui_text('灵敏度', 'Sensitivity'), 14, '#DDD', wrap=False))
        from views.ui_components import SegmentedControl
        btns = {}
        for key, text in (('stable', ui_text('更稳', 'Stable')), ('normal', ui_text('默认', 'Default')),
                          ('sensitive', ui_text('更灵敏', 'Sensitive'))):
            b = QPushButton(text)
            b.setFont(_make_font(self.fn, 13))
            b.setMinimumHeight(30)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _, k=key: self._on_level(k))
            btns[key] = b
        self.level = SegmentedControl(btns)
        self.level.set_accent(GREEN, '#000000')
        self.level.setFixedWidth(300)
        self.level.set_selected(self._lib.get('level', 'normal'))
        top.addWidget(self.level)
        top.addSpacing(24)
        # 长音判定 (global): how much longer than a phrase's normal length counts as a long sound
        top.addWidget(self.label(ui_text('长音判定', 'Long sound'), 14, '#DDD', wrap=False))
        lbtns = {}
        for key, text in (('fast', ui_text('更快按住', 'Faster')), ('normal', ui_text('默认', 'Default')),
                          ('stable', ui_text('不易误按', 'Steadier'))):
            b = QPushButton(text)
            b.setFont(_make_font(self.fn, 13))
            b.setMinimumHeight(30)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _, k=key: self._on_long_level(k))
            lbtns[key] = b
        self.long_level = SegmentedControl(lbtns)
        self.long_level.set_accent(GREEN, '#000000')
        self.long_level.setFixedWidth(300)
        self.long_level.set_selected(self._lib.get('long_level', 'normal'))
        top.addWidget(self.long_level)
        top.addSpacing(24)
        top.addWidget(self.label(ui_text('录音语言', 'Recording language'), 14, '#DDD', wrap=False))
        self._lang = vl.current_lang(self._lib)
        self.lang_seg = lang_switch(self.fn, self._lang, self._on_test_lang)
        top.addWidget(self.lang_seg)
        top.addStretch()
        self.status = self.label('', 13, '#AAA', wrap=False)
        top.addWidget(self.status)
        self.root.addLayout(top)
        self.level_hint = self.label(ui_text('灵敏度 · 更稳：几乎不误触，偶尔要多说一次；更灵敏：更容易触发，偶尔会误触。'
                                             '　长音判定 · 更快按住：稍微拖长就算长音；不易误按：要明显拖长才算。',
                                             'Sensitivity · Stable: almost no false triggers; Sensitive: triggers more easily.  '
                                             'Long sound · Faster: a little drawn out counts; Steadier: it must be clearly drawn out.'),
                                     12, '#888')
        self.root.addWidget(self.level_hint)
        meter_row = QHBoxLayout()
        self.noise = self.label('', 12, WARN, wrap=False)
        meter_row.addWidget(self.noise, 1)
        meter_row.addWidget(self.label(ui_text('收音', 'Input'), 12, '#999', wrap=False))
        from views.voice2_widgets import LevelBars
        self.meter = LevelBars()
        meter_row.addWidget(self.meter)
        self.root.addLayout(meter_row)
        head = self.label(ui_text('对着麦克风说右边列出的口令。认错了点「认错」，帮我们改进。'
                                  '（试验：每条结果显示短音 / 长音和时长，可以拖长说「走——」试试）',
                                  'Say the phrases listed on the right. Mark wrong results to help us improve. '
                                  '(Trial: each result shows short / long and the length; try drawing a word out.)'), 13, '#BBB')
        self.log = QListWidget()
        # rows are item widgets: no item padding (it would squash them), the gap is the item margin
        self.log.setStyleSheet('QListWidget { background: transparent; border: none; outline: none; } '
                               'QListWidget::item { background: #3A3A3A; border-radius: 6px; padding: 0; margin: 0 0 6px 0; }')
        self.log.setProperty('ui_scroll_gap', 4)
        self.log.setFont(_make_font(self.fn, 13))
        self.log.setSelectionMode(QListWidget.SelectionMode.NoSelection)
        body = QHBoxLayout()
        body.setSpacing(16)
        left = QVBoxLayout()
        left.setSpacing(8)
        left.addWidget(head)
        left.addWidget(self.log, 1)
        body.addLayout(left, 1)
        self._body = body
        self._panel = self._ready_panel()
        body.addWidget(self._panel)
        self.root.addLayout(body, 1)
        self._close = self.button(ui_text('关闭', 'Close'), True, self.accept)
        self._finish([self._close], guidance=('① 说口令 → ② 看结果 → ③ 认错就标记 / 调灵敏度',
                                               '1 Say a phrase → 2 Check → 3 Mark wrong / adjust'))
        from views.voice2_widgets import BusyMask
        self._mask = BusyMask(self, self.fn, ui_text('正在准备识别模型…', 'Getting the recognition model ready…'),
                              ui_text('准备好就可以开始说口令', 'Start talking once it is ready'))
        QTimer.singleShot(50, self._start)

    def _ready_panel(self):
        """Right column 「已配置 可测试」: what this profile can say right now (information only)."""
        panel = self.card()
        panel.setFixedWidth(300)
        v = QVBoxLayout(panel)
        v.setContentsMargins(14, 12, 6, 12)
        v.setSpacing(8)
        cmds = vl.runtime_commands(self._config, self._lib, self._lang)
        title = QHBoxLayout()
        title.addWidget(self.label(ui_text('已配置 可测试', 'Ready to Test'), 15, '#FFF', wrap=False))
        title.addStretch()
        title.addWidget(self.label(ui_text(f'{len(cmds)} 句', f'{len(cmds)}'), 12, '#888', wrap=False))
        title.setContentsMargins(0, 0, 8, 0)
        v.addLayout(title)
        if not cmds:
            v.addWidget(self.label(ui_text('本方案还没有配好按键的口令。去「语音映射」给口令配按键。',
                                           'No phrase has a key in this profile yet. Map keys in Voice Mapping.'), 13, '#999'))
            v.addStretch()
            return panel
        lst = QListWidget()
        lst.setSelectionMode(QListWidget.SelectionMode.NoSelection)
        lst.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        lst.setStyleSheet('QListWidget { background: transparent; border: none; outline: none; } '
                          'QListWidget::item { background: transparent; border: none; padding: 0; }')
        lst.setProperty('ui_scroll_gap', 4)
        for c in cmds:
            w = QWidget()
            w.setStyleSheet('background: transparent;')
            r = QHBoxLayout(w)
            r.setContentsMargins(0, 5, 8, 5)
            r.setSpacing(10)
            name = QLabel(c['text'])
            name.setFont(_make_font(self.fn, 14, bold=True))
            name.setStyleSheet('color: #EEE; background: transparent;')
            r.addWidget(name)
            r.addStretch()
            what = QLabel(binding_text(c['keys'], c.get('action', 'click'), c.get('hold')))
            what.setFont(_make_font(self.fn, 12))
            what.setStyleSheet('color: #AAA; background: transparent;')
            r.addWidget(what)
            it = QListWidgetItem()
            it.setSizeHint(QSize(0, w.sizeHint().height()))
            it.setFlags(Qt.ItemFlag.NoItemFlags)
            lst.addItem(it)
            lst.setItemWidget(it, w)
        v.addWidget(lst, 1)
        return panel

    def _on_test_lang(self, lang):
        """switch the recording language here too: recognition restarts with that language's phrases"""
        if lang == self._lang:
            return
        if not change_lang(self, lang):
            self.lang_seg.set_selected(self._lang)
            return
        self.lang_seg.set_selected(lang)
        self._lang = lang
        if self._engine:
            self._engine.stop()
            self._engine = None
        self._lib = vl.load()
        old, self._panel = self._panel, self._ready_panel()
        self._body.replaceWidget(old, self._panel)
        old.deleteLater()
        self.status.setText('')
        self.status.setStyleSheet('color: #AAA; background: transparent;')
        self._mask.set_text(ui_text('正在准备识别模型…', 'Getting the recognition model ready…'))
        self._mask.show()
        self._mask.raise_()
        QTimer.singleShot(50, self._start)

    def _start(self):
        cmds = vl.runtime_commands(self._config, self._lib, self._lang)
        if not cmds:
            self._mask.hide()
            self.status.setText(ui_text('本方案还没有配按键的口令', 'No mapped phrases in this profile'))
            return
        from engine.voice2_engine import Voice2Engine
        self._engine = Voice2Engine(self)
        self._engine.status_changed.connect(self._on_status)
        self._engine.error_occurred.connect(self._on_error)
        self._engine.detail.connect(self._on_detail)
        self._engine.meter.connect(self._on_meter)
        self._engine.templates_ready.connect(self._on_templates)
        self._engine.start(cmds, mic_device=self._lib.get('mic') or None, ambient=vl.ambient_path(self._lib),
                           long_factor=vl.long_factor(self._lib),
                           level=self._lib.get('level', 'normal'), keep_audio=self._share, lang=self._lang,
                           long_press=True)          # trial: short / long sounds, shown per result

    def _on_error(self, key):
        self._mask.hide()
        self.status.setText(voice_error_text(key))
        self.status.setStyleSheet(f'color: {BAD}; background: transparent;')

    def _on_status(self, key):
        if key in ('voice.status_listening', 'voice.status_stopped'):
            self._mask.hide()
        self.status.setText({'voice.status_loading': ui_text('正在准备…', 'Preparing…'),
                             'voice.status_listening': ui_text('● 正在听', '● Listening'),
                             'voice.status_stopped': ui_text('已停止', 'Stopped')}.get(key, key))

    def _on_templates(self, info):
        self._mask.set_text(ui_text('正在打开麦克风…', 'Opening the microphone…'))
        voice = len(info.get('voice_ready', []))
        self.status.setToolTip(ui_text(f'{voice} 句口令可以按你的录音认', f'{voice} phrases can match your recordings'))

    def _on_meter(self, level_db, bg_db):
        self.meter.set_level(level_db)
        self.noise.setText(ui_text('背景声音太大，识别会变差', 'Background too loud; recognition suffers')
                           if bg_db > -32 else '')

    @staticmethod
    def _length_tag(d):
        kind, dur = d.get('kind'), d.get('dur', 0.0)
        if kind == 'short':
            return f"<span style='color:#7DD3FC'>{ui_text(f'短音 {dur:.2f} 秒', f'short {dur:.2f} s')}</span>"
        if kind == 'long' and d.get('early'):
            return f"<span style='color:{WARN}'>{ui_text(f'长音 · {dur:.2f} 秒时提前判断', f'long · decided at {dur:.2f} s')}</span>"
        if kind == 'long':
            return f"<span style='color:{WARN}'>{ui_text(f'长音 {dur:.2f} 秒', f'long {dur:.2f} s')}</span>"
        return ''

    def _on_detail(self, d):
        if d.get('kind') == 'long_end':                 # the long sound ended: total length on its row
            for rid, lbl, html, rec in reversed(getattr(self, '_rows', [])):
                if rid == d['id'] and rec.get('early') and 'dur_total' not in rec:
                    rec['dur_total'] = d.get('dur', 0.0)
                    tail = ui_text(f"，共 {rec['dur_total']:.2f} 秒", f", {rec['dur_total']:.2f} s in all")
                    lbl.setText(html.replace('<!--len-->', f"<span style='color:{WARN}'>{tail}</span>"))
                    break
            return
        path = {'text': ui_text('文字', 'text'), 'voice': ui_text('你的录音', 'your voice'),
                'multi': ui_text('连说', 'combo')}.get(d['path'], d['path'])
        score = f"{d['score']:.2f}"
        rec = dict(d)
        rec['mark'] = ''
        self._records.append(rec)
        w = QWidget()
        row = QHBoxLayout(w)
        row.setContentsMargins(12, 6, 10, 6)
        row.setSpacing(8)
        tag = self._length_tag(d)
        html = (f"<b>{d['text']}</b>  →  {d['keys'] or '-'}&nbsp;&nbsp;&nbsp;" + (tag + '<!--len-->&nbsp;&nbsp;&nbsp;' if tag else '')
                + f"<span style='color:#999'>{path} · {score} · {d['latency_ms']} ms"
                + (f" · {ui_text('听到', 'heard')}「{d['hyp']}」" if d.get('hyp') else '') + '</span>')
        txt = QLabel(html)
        if not hasattr(self, '_rows'):
            self._rows = []
        self._rows.append((d['id'], txt, html, rec))
        txt.setFont(_make_font(self.fn, 13))
        txt.setStyleSheet('color: #EEE; background: transparent;')
        row.addWidget(txt, 1)
        for label, mark in ((ui_text('认对', 'Right'), 'right'), (ui_text('认错', 'Wrong'), 'wrong')):
            b = QPushButton(label)
            b.setFixedHeight(28)
            b.setMinimumWidth(64)
            b.setFont(_make_font(self.fn, 12))
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setStyleSheet(MARK_BTN)
            b.clicked.connect(lambda _, r=rec, m=mark, btn=b, row_w=w: self._mark(r, m, row_w))
            row.addWidget(b)
        w.setStyleSheet('background: transparent;')
        it = QListWidgetItem()
        it.setSizeHint(QSize(0, w.sizeHint().height() + 6))       # + the item's bottom margin
        self.log.insertItem(0, it)
        self.log.setItemWidget(it, w)

    def _mark(self, rec, mark, row_w):
        rec['mark'] = mark
        for b in row_w.findChildren(QPushButton):
            on = (b.text() == (ui_text('认对', 'Right') if mark == 'right' else ui_text('认错', 'Wrong')))
            b.setStyleSheet(GREEN_BTN if on else MARK_BTN)

    def _on_long_level(self, level):
        """长音判定 is read when recognition starts: restart it with the new factor"""
        self.long_level.set_selected(level)
        self._lib = vl.load()
        if self._lib.get('long_level', 'normal') == level:
            return
        self._lib['long_level'] = level
        vl.save(self._lib)
        if self._engine:
            self._engine.stop()
            self._engine = None
            self._mask.set_text(ui_text('正在准备识别模型…', 'Getting the recognition model ready…'))
            self._mask.show()
            self._mask.raise_()
            QTimer.singleShot(50, self._start)

    def _on_level(self, level):
        self.level.set_selected(level)
        self._lib = vl.load()
        self._lib['level'] = level
        vl.save(self._lib)
        if self._engine:
            self._engine.set_level(level)

    def done(self, r):
        if self._engine:
            self._engine.stop()
            self._engine = None
        if self._share and self._records:
            try:
                from core import voice_share
                voice_share.queue_test(self._records, self._lib)
            except Exception:  # noqa: BLE001
                log.exception('语音V2: 测试记录排队上传失败')
        super().done(r)
