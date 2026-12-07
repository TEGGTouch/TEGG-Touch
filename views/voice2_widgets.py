"""
TEGG Touch - views/voice2_widgets.py
语音V2 small widgets: 5-bar input level indicator, microphone monitor, microphone owner bus,
toolbar microphone panel (status line + level bars on top, device list below),
phrase-list delegate (喇叭 icon + status tag).
"""
from __future__ import annotations

import array
import logging
import math
import time

from PyQt6.QtCore import QEvent, QObject, QPointF, QRect, QRectF, QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QPainter, QPen
from PyQt6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QStyle, QStyledItemDelegate, QVBoxLayout, QWidget

from views.ui_components import RECESSED_BG, ui_text

log = logging.getLogger(__name__)
GREEN = '#10B981'
AMBER = '#F59E0B'
RED = '#EF4444'
DIM = '#444444'
STEPS_DB = (-50, -40, -30, -20, -10)      # bar k lights at or above this level (dBFS)


class LevelBars(QWidget):
    """Five small vertical bars, like a signal meter. Peak hold 0.3 s, then falls ~30 dB/s.
    Bars 1-4 green, the 5th amber (close to clipping)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(30, 18)
        self._db = -90.0
        self._peak = -90.0
        self._peak_t = 0.0
        self._last = time.monotonic()
        self._active = True
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._decay)
        self._timer.start(50)

    def set_active(self, active: bool):
        self._active = active
        if not active:
            self._db = self._peak = -90.0
        self.update()

    def set_level(self, db: float):
        now = time.monotonic()
        self._db = db
        if db >= self._peak:
            self._peak, self._peak_t = db, now
        self.update()

    def lit(self) -> int:
        return sum(1 for s in STEPS_DB if self._peak >= s)

    def _decay(self):
        now = time.monotonic()
        dt, self._last = now - self._last, now
        if now - self._peak_t > 0.3 and self._peak > -90:
            self._peak = max(self._db, self._peak - 30 * dt)
            self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        n = self.lit() if self._active else 0
        w, gap = 4, 2
        h = self.height()
        for k in range(5):
            bh = 6 + k * 3
            x = k * (w + gap)
            color = (AMBER if k == 4 else GREEN) if k < n else DIM
            p.setBrush(QColor(color))
            p.setPen(Qt.PenStyle.NoPen)
            p.drawRoundedRect(QRectF(x, h - bh, w, bh), 1.5, 1.5)


class MicMonitor(QObject):
    """Opens the chosen input only to show its level (nothing is stored or sent).
    level(db) ~20 Hz; failed(str) when the device cannot be opened."""
    level = pyqtSignal(float)
    failed = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._stream = None
        self._device = None
        self._last_emit = 0.0
        self._peak_db = -90.0

    def open(self, device_name=None):
        self.close()
        self._device = device_name
        try:
            import sounddevice as sd
            from engine.voice_engine import resolve_mic_device
            dev = resolve_mic_device(device_name) if device_name else None
            self._stream = sd.RawInputStream(samplerate=16000, channels=1, dtype='int16', blocksize=800,
                                             device=dev, callback=self._cb)
            self._stream.start()
            return True
        except Exception as e:  # noqa: BLE001
            self._stream = None
            log.info('语音V2: 麦克风监听打开失败: %s', e)
            self.failed.emit(str(e))
            return False

    def close(self):
        s, self._stream = self._stream, None
        if s is not None:
            try:
                s.stop()
                s.close()
            except Exception:  # noqa: BLE001
                pass

    @property
    def is_open(self):
        return self._stream is not None

    def _cb(self, indata, frames, t, status):
        a = array.array('h', bytes(indata))
        if not a:
            return
        rms = math.sqrt(sum(v * v for v in a[::2]) / max(1, len(a[::2]))) / 32768
        db = 20 * math.log10(rms + 1e-9)
        self._peak_db = max(self._peak_db, db)
        now = time.monotonic()
        if now - self._last_emit >= 0.05:
            self._last_emit = now
            try:
                self.level.emit(self._peak_db)
            except RuntimeError:
                return
            self._peak_db = -90.0


# ── who owns the microphone: recorders / test windows claim it while shown, level monitors step aside ──
class _MicBus(QObject):
    busy_changed = pyqtSignal(bool)

    def __init__(self):
        super().__init__()
        self._owners = set()

    @property
    def busy(self):
        return bool(self._owners)

    def eventFilter(self, obj, ev):
        if ev.type() == QEvent.Type.Show:
            self._set(id(obj), True)
        elif ev.type() == QEvent.Type.Hide:
            self._set(id(obj), False)
        return False

    def _set(self, key, on):
        was = self.busy
        if on:
            self._owners.add(key)
        else:
            self._owners.discard(key)
        if self.busy != was:
            self.busy_changed.emit(self.busy)


_BUS = None


def mic_bus() -> _MicBus:
    global _BUS
    if _BUS is None:
        _BUS = _MicBus()
    return _BUS


def claims_mic(widget):
    """`widget` records from the microphone while it is shown (recorder, test window)."""
    bus = mic_bus()
    widget.installEventFilter(bus)
    widget.destroyed.connect(lambda *_a, k=id(widget): bus._set(k, False))


class _ChevronCombo(QComboBox):
    """Styled combo with a drawn chevron (the stylesheet's drop-down area has no arrow)."""

    def paintEvent(self, e):
        super().paintEvent(e)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen = QPen(QColor('#AAAAAA' if self.isEnabled() else '#666666'), 1.6)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        cx, cy = self.width() - 14, self.height() / 2
        p.drawPolyline([QPointF(cx - 4, cy - 2), QPointF(cx, cy + 2), QPointF(cx + 4, cy - 2)])


class MicPanel(QWidget):
    """Microphone block for the toolbar's voice page (fills the width right of the divider):
    [status ........ bars] / [device list].
    Listens only while shown (voice tab visible, edit toolbar up) and nobody else owns the microphone;
    the device list is read on first show so start-up does not wait for the audio system."""
    device_changed = pyqtSignal(object)          # device name or None (system default)

    MIN_WIDTH = 200

    def __init__(self, fn_name, current=None, parent=None, top_height=18, combo_height=40, spacing=8):
        super().__init__(parent)
        from PyQt6.QtWidgets import QSizePolicy
        from views.key_remap_dialog import _make_font
        self.setMinimumWidth(self.MIN_WIDTH)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.setStyleSheet('background: transparent;')
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(spacing)
        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(8)
        self.status = QLabel('')
        self.status.setFixedHeight(top_height)
        self.status.setFont(_make_font(fn_name, 12))
        top.addWidget(self.status, 1)
        self.bars = LevelBars()
        self.bars.setFixedHeight(min(18, top_height))
        top.addWidget(self.bars, 0, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        v.addLayout(top)
        self.combo = _ChevronCombo()
        self.combo.setCursor(Qt.CursorShape.PointingHandCursor)
        self.combo.setFixedHeight(combo_height)
        self.combo.setFont(_make_font(fn_name, 12))
        self.combo.setStyleSheet(f"""
            QComboBox {{ background: {RECESSED_BG}; color: #E0E0E0; border: 1px solid #3A3A3A; border-radius: 6px; padding: 2px 26px 2px 10px; }}
            QComboBox:hover {{ border-color: #666; }}
            QComboBox::drop-down {{ border: none; width: 22px; }}
            QComboBox QAbstractItemView {{ background: #2A2A2A; color: #E0E0E0; selection-background-color: {GREEN}; selection-color: #000; border: 1px solid #444; }}
        """)
        v.addWidget(self.combo)
        v.addStretch()
        self._mics = None                        # read on first show
        self._wanted = current or None
        self.combo.addItem(ui_text('系统默认麦克风', 'System default microphone'), None)
        self.combo.currentIndexChanged.connect(self._on_pick)
        self._quiet_since = None
        self._loud_seen = False
        self._state = ''
        self.monitor = MicMonitor(self)
        self.monitor.level.connect(self._on_level, Qt.ConnectionType.QueuedConnection)
        self.monitor.failed.connect(lambda _e: self._set_status('fail'), Qt.ConnectionType.QueuedConnection)
        mic_bus().busy_changed.connect(self._sync)
        self._set_status('idle')

    # ── device list ──
    def _populate(self):
        from views.voice2_dialogs import list_mics
        self._mics = list_mics()
        self.combo.blockSignals(True)
        for _i, name in self._mics:
            self.combo.addItem(name, name)
        self.combo.blockSignals(False)
        wanted, self._wanted = self._wanted, None
        self.set_current(wanted)

    def set_current(self, name):
        """Select `name` (None = system default) without emitting device_changed."""
        name = name or None
        if self._mics is None:
            self._wanted = name
            return
        if name == self._wanted and self.combo.currentData() == name:
            return
        self._wanted = name
        i = self.combo.findData(name) if name else 0
        if name and i < 0:                       # saved device is unplugged: keep showing its name
            self.combo.blockSignals(True)
            self.combo.addItem(name + ui_text('（未连接）', ' (not connected)'), name)
            self.combo.blockSignals(False)
            i = self.combo.count() - 1
        self.combo.blockSignals(True)
        self.combo.setCurrentIndex(i)
        self.combo.blockSignals(False)
        self.combo.setToolTip(self.combo.currentText())
        self._loud_seen = False
        self._sync()

    def current(self):
        return self.combo.currentData()

    # ── status ──
    def _set_status(self, state):
        text, color = {
            'idle': ('', '#888888'),
            'ready': (ui_text('● 麦克风就绪', '● Microphone ready'), GREEN),
            'none': (ui_text('没有找到麦克风', 'No microphone found'), RED),
            'fail': (ui_text('麦克风打不开，可能被其他程序占用', 'Cannot open the microphone (in use?)'), RED),
            'quiet': (ui_text('声音很小：靠近麦克风或调大输入音量', 'Very quiet: move closer or raise input volume'), AMBER),
            'paused': (ui_text('录音 / 测试中…', 'Recording / testing…'), '#888888'),
        }[state]
        self._state = state
        self.status.setText(text)
        self.status.setToolTip(text)
        self.status.setStyleSheet(f'color: {color}; background: transparent;')
        self.bars.set_active(state in ('ready', 'quiet'))

    def _on_level(self, db):
        if not self.monitor.is_open:
            return
        self.bars.set_level(db)
        # "speaking but very quiet": something above the noise floor for a while, never past bar 2
        if db > -55:
            if db > -40:
                self._loud_seen = True
                self._quiet_since = None
                if self._state == 'quiet':
                    self._set_status('ready')
            elif self._quiet_since is None:
                self._quiet_since = time.monotonic()
            elif not self._loud_seen and time.monotonic() - self._quiet_since > 4 and self._state == 'ready':
                self._set_status('quiet')

    def _on_pick(self, _i):
        self._wanted = self.combo.currentData()
        self.combo.setToolTip(self.combo.currentText())
        self._loud_seen = False
        self.device_changed.emit(self._wanted)
        self._sync()

    # ── monitor: on while visible and the microphone is free ──
    def _sync(self, *_):
        if not self.isVisible() or self._mics is None:
            self.monitor.close()
            return
        if not self._mics:
            self.monitor.close()
            self._set_status('none')
        elif mic_bus().busy:
            self.monitor.close()
            self._set_status('paused')
        elif self.monitor.open(self.combo.currentData()):
            self._quiet_since = None
            self._set_status('ready')

    def showEvent(self, e):
        super().showEvent(e)
        if self._mics is None:
            self._populate()
        self._sync()

    def hideEvent(self, e):
        super().hideEvent(e)
        self.monitor.close()

    def shutdown(self):
        self.monitor.close()


class BusyMask(QWidget):
    """Covers a finished shell dialog below its title bar (the close button stays usable) with a
    spinner and a line of text, and swallows clicks, while something is still getting ready."""

    def __init__(self, dialog, fn_name, text, sub='', color=GREEN):
        header = getattr(dialog, '_ui_header', None)
        host = header.parentWidget() if header is not None else dialog
        super().__init__(host)
        from views.feedback_page import _Spinner
        from views.key_remap_dialog import _make_font
        from views.ui_components import OUTER_RADIUS
        self._header = header
        self._radius = OUTER_RADIUS
        v = QVBoxLayout(self)
        v.setSpacing(12)
        v.addStretch()
        v.addWidget(_Spinner(40, color=color), 0, Qt.AlignmentFlag.AlignHCenter)
        self.text = QLabel(text)
        self.text.setFont(_make_font(fn_name, 15))
        self.text.setStyleSheet('color: #E0E0E0; background: transparent;')
        self.text.setAlignment(Qt.AlignmentFlag.AlignCenter)
        v.addWidget(self.text)
        self.sub = QLabel(sub)
        self.sub.setFont(_make_font(fn_name, 12))
        self.sub.setStyleSheet('color: #999999; background: transparent;')
        self.sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.sub.setVisible(bool(sub))
        v.addWidget(self.sub)
        v.addStretch()
        host.installEventFilter(self)
        self._fit()
        self.raise_()

    def set_text(self, text, sub=None):
        self.text.setText(text)
        if sub is not None:
            self.sub.setText(sub)
            self.sub.setVisible(bool(sub))

    def _fit(self):
        host = self.parentWidget()
        top = self._header.geometry().bottom() + 1 if self._header is not None else 0
        self.setGeometry(1, top, host.width() - 2, host.height() - top - 1)     # inside the 1 px border
        self.raise_()

    def eventFilter(self, obj, ev):
        if ev.type() in (QEvent.Type.Resize, QEvent.Type.Show, QEvent.Type.LayoutRequest):
            self._fit()
        return False

    def paintEvent(self, e):
        from PyQt6.QtGui import QPainterPath
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect())
        path = QPainterPath()
        path.addRoundedRect(r, self._radius - 1, self._radius - 1)
        top = QPainterPath()
        top.addRect(QRectF(r.x(), r.y(), r.width(), self._radius))    # square top: it meets the title bar
        p.fillPath(path.united(top), QColor(32, 32, 32, 235))

    def mousePressEvent(self, e):
        e.accept()

    def mouseReleaseEvent(self, e):
        e.accept()

    def wheelEvent(self, e):
        e.accept()


# ── phrase list: 喇叭 after recorded phrases, status tag right-aligned ──
STATUS_ROLE = Qt.ItemDataRole.UserRole + 11
RECORDED_ROLE = Qt.ItemDataRole.UserRole + 12
MISSING_ROLE = Qt.ItemDataRole.UserRole + 13


class PhraseDelegate(QStyledItemDelegate):
    """Background + phrase come from the list's own style; this adds the speaker icon and the
    right-aligned status (缺指令 in amber, or the mapped key)."""

    def __init__(self, icon_font, fn_name, parent=None):
        super().__init__(parent)
        self._icon_font = icon_font
        self._fn = fn_name

    def paint(self, painter, option, index):
        super().paint(painter, option, index)
        from views.key_remap_dialog import _make_font
        painter.save()
        r = option.rect.adjusted(10, 0, -10, -5)            # matches item padding / bottom gap
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        text = index.data(Qt.ItemDataRole.DisplayRole) or ''
        fm = option.fontMetrics
        x = r.left() + fm.horizontalAdvance(text) + 6
        if index.data(RECORDED_ROLE):
            if self._icon_font:
                f = QFont(self._icon_font)
                f.setPixelSize(13)
                glyph = '\uE767'                    # Segoe MDL2 / Fluent: Volume
            else:
                f = _make_font(self._fn, 13)
                glyph = '♪'
            painter.setFont(f)
            painter.setPen(QColor('#1A1A1A' if selected else GREEN))
            painter.drawText(QRect(x, r.top(), 18, r.height()), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, glyph)
        status = index.data(STATUS_ROLE) or ''
        if status:
            f = _make_font(self._fn, 12)
            painter.setFont(f)
            missing = bool(index.data(MISSING_ROLE))
            painter.setPen(QColor('#1A1A1A' if selected else (AMBER if missing else '#AAAAAA')))
            avail = max(20, r.right() - x - 22)
            shown = painter.fontMetrics().elidedText(status, Qt.TextElideMode.ElideRight, avail)
            painter.drawText(r, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, shown)
        painter.restore()

    def sizeHint(self, option, index):
        s = super().sizeHint(option, index)
        return QSize(s.width(), max(s.height(), 40))
