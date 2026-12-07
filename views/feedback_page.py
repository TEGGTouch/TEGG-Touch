"""
TEGG Touch - views/feedback_page.py
设置 → 「问题反馈」 (design doc §3.1, §7): the user's feedback threads and the conversation with
the developer.

  header  title + one-line explanation, 「新建反馈」 on the right; a divider below
  left    my threads as grey buttons (selected: amber outline; red dot = a reply not read yet)
  right   the conversation (my bubbles amber on the right, the developer's grey on the left,
          images as thumbnails) or the new-feedback form
  compose text (pasting a screenshot works), 「图片」 / 「截屏」, the 「附带日志和系统信息」 tick
          box (「查看」 shows exactly what goes out), status text next to 「发送」

Loading shows a spinner inside the list / conversation area (no text line pushing the layout).
Every network call runs in a daemon thread (views.components_page._Task); results come back
through Qt signals and are dropped if the page has been closed (sip.isdeleted).
"""

from __future__ import annotations

import logging
import os
import tempfile
import time

from PyQt6 import sip
from PyQt6.QtCore import QBuffer, QByteArray, QEvent, QIODevice, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QGuiApplication, QImage, QPainter, QPen, QPixmap
from PyQt6.QtWidgets import (QCheckBox, QSizePolicy, QFileDialog, QFrame, QHBoxLayout, QLabel, QLineEdit,
                             QPlainTextEdit, QPushButton, QScrollArea, QStackedWidget, QVBoxLayout,
                             QWidget)

from core import cloud, feedback
from core.i18n import get_font
from views.components_page import _Task
from views.gamepad_assist_setup_dialog import PRIMARY_BTN, SECONDARY_BTN
from views.key_remap_dialog import _make_font
from views.ui_components import AMBER_BG, CONTROL_BG, RECESSED_BG, SMALL_RADIUS, SegmentedControl, ui_text

log = logging.getLogger(__name__)

KIND_NAMES = {'bug': ('问题', 'Problem'), 'idea': ('建议', 'Idea'), 'help': ('求助', 'Help'), 'other': ('其他', 'Other')}
STATUS = {'open': (('待处理', 'Open'), '#FBBF24'), 'replied': (('已回复', 'Replied'), '#60A5FA'),
          'resolved': (('已解决', 'Solved'), '#4ADE80')}
GAP = 12                    # spacing between blocks, same as 驱动和组件
ROW_HOVER = '#474747'
DEV_BG = CONTROL_BG
MINE_TEXT = '#1A1A1A'
_THUMBS: dict[str, QPixmap] = {}
_SCROLL_QSS = ('QScrollArea { background: transparent; border: none; } '
               'QScrollBar:vertical { background: transparent; width: 8px; } '
               'QScrollBar::handle:vertical { background: #626262; min-height: 28px; border-radius: 4px; } '
               'QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }')
FIELD_QSS = f'background: {RECESSED_BG}; color: #EEE; border: 1px solid #3A3A3A; border-radius: 6px; padding: 6px 8px;'
def _check_icon():
    from core.constants import APP_DIR
    return os.path.join(APP_DIR, 'assets', 'check_dark.svg').replace(os.sep, '/')


LINK_QSS = (f'QPushButton {{ color: #AAA; background: transparent; border: none; padding: 0 2px; }} '
            f'QPushButton:hover {{ color: white; }}')


def _label(text, fn, px=13, color='#AAA', bold=False, wrap=True):
    label = QLabel(text)
    label.setWordWrap(wrap)
    label.setFont(_make_font(fn, px, bold=bold))
    label.setStyleSheet(f'color: {color}; background: transparent;')
    return label


def _button(text, primary=False, height=36):
    button = QPushButton(text)
    button.setFixedHeight(height)
    button.setMinimumWidth(button.sizeHint().width() + 24)
    button.setStyleSheet(PRIMARY_BTN if primary else SECONDARY_BTN)
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    return button


def _divider():
    line = QFrame()
    line.setFixedHeight(1)
    line.setStyleSheet('background: #444; border: none;')
    return line


def _clear(layout, keep=0):
    while layout.count() > keep:
        item = layout.takeAt(0)
        if item.widget():
            item.widget().deleteLater()


def _when(ms) -> str:
    if not ms:
        return ''
    t = time.localtime(ms / 1000)
    now = time.localtime()
    return time.strftime('%H:%M' if t[:3] == now[:3] else '%m-%d %H:%M' if t[0] == now[0] else '%Y-%m-%d', t)


def _png_bytes(image: QImage) -> bytes:
    """PNG, or JPEG when the PNG would be over the 5 MB limit (large screenshots)."""
    for fmt, quality in (('PNG', -1), ('JPG', 88), ('JPG', 75)):
        data = QByteArray()
        buf = QBuffer(data)
        buf.open(QIODevice.OpenModeFlag.WriteOnly)
        image.save(buf, fmt, quality)
        if data.size() <= feedback.MAX_IMAGE:
            return bytes(data)
    scaled = image.scaledToWidth(min(image.width(), 2560), Qt.TransformationMode.SmoothTransformation)
    data = QByteArray()
    buf = QBuffer(data)
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    scaled.save(buf, 'JPG', 75)
    return bytes(data)


class _Spinner(QWidget):
    """A small rotating arc (amber unless `color` is given); runs only while visible."""

    def __init__(self, size=34, parent=None, color=None):
        super().__init__(parent)
        self.setFixedSize(size, size)
        self._color = color or AMBER_BG
        self._angle = 0
        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick)

    def _tick(self):
        self._angle = (self._angle + 6) % 360
        self.update()

    def showEvent(self, event):
        super().showEvent(event)
        self._timer.start()

    def hideEvent(self, event):
        super().hideEvent(event)
        self._timer.stop()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(3, 3, self.width() - 6, self.height() - 6)
        p.setPen(QPen(QColor('#444'), 3))
        p.drawEllipse(r)
        pen = QPen(QColor(self._color), 3)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        p.drawArc(r, -self._angle * 16, 100 * 16)


class _Area(QStackedWidget):
    """Content / loading spinner / centred message, all the same size: switching never moves anything."""
    retry = pyqtSignal()

    def __init__(self, content: QWidget, fn, parent=None):
        super().__init__(parent)
        self.addWidget(content)
        loading = QWidget()
        lv = QVBoxLayout(loading)
        lv.addStretch()
        lv.addWidget(_Spinner(), 0, Qt.AlignmentFlag.AlignHCenter)
        lv.addStretch()
        self.addWidget(loading)
        note = QWidget()
        nv = QVBoxLayout(note)
        nv.setSpacing(GAP)
        nv.addStretch()
        self._note = _label('', fn, 13, '#999')
        self._note.setAlignment(Qt.AlignmentFlag.AlignCenter)
        nv.addWidget(self._note)
        self._retry = QPushButton(ui_text('重试', 'Retry'))
        self._retry.setFont(_make_font(fn, 13))
        self._retry.setCursor(Qt.CursorShape.PointingHandCursor)
        self._retry.setStyleSheet(f'QPushButton {{ color: {AMBER_BG}; background: transparent; border: none; text-decoration: underline; }}')
        self._retry.clicked.connect(self.retry.emit)
        nv.addWidget(self._retry, 0, Qt.AlignmentFlag.AlignHCenter)
        nv.addStretch()
        self.addWidget(note)

    def show_content(self):
        self.setCurrentIndex(0)

    def show_loading(self):
        self.setCurrentIndex(1)

    def show_note(self, text, retry=False):
        self._note.setText(text)
        self._retry.setVisible(retry)
        self.setCurrentIndex(2)


class _Tag(QLabel):
    """Solid small tag with a small radius, the same look as the key tags elsewhere in the app."""

    def __init__(self, fn, parent=None):
        super().__init__(parent)
        self.setFont(_make_font(fn, 12, bold=True))
        self.setStyleSheet(f'color: #EEE; background: {ROW_HOVER}; border-radius: {SMALL_RADIUS}px; padding: 2px 8px;')
        self.hide()

    def set(self, text):
        self.setText(text)
        self.show()


class _Composer(QPlainTextEdit):
    """Multi-line text; a pasted image becomes an attachment instead of text."""
    image_pasted = pyqtSignal(QImage)

    def canInsertFromMimeData(self, source):
        return source.hasImage() or super().canInsertFromMimeData(source)

    def insertFromMimeData(self, source):
        if source.hasImage():
            image = source.imageData()
            if isinstance(image, QImage) and not image.isNull():
                self.image_pasted.emit(image)
                return
        super().insertFromMimeData(source)


class _ElideLabel(QLabel):
    """One-line label that gives up width instead of taking it: shows '…' when the text does not fit."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._full = ''
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

    def set_full_text(self, text):
        self._full = text or ''
        self.setToolTip(self._full)
        self._fit()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()

    def _fit(self):
        super().setText(self.fontMetrics().elidedText(self._full, Qt.TextElideMode.ElideRight, max(0, self.width())))


class _Attachments(QWidget):
    """Images waiting to be sent (chips with ×), 图片 / 截屏, the 「附带日志」 tick box, and on the
    right a fixed status text + the send button (so messages never shift the layout)."""
    changed = pyqtSignal()

    def __init__(self, fn, page, log_default=False, profile_option=False, send_text=None, parent=None):
        super().__init__(parent)
        self.fn = fn
        self.page = page
        self.images: list[tuple[str, bytes]] = []
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(8)
        self._chips = QHBoxLayout()
        self._chips.setContentsMargins(0, 0, 0, 0)
        self._chips.setSpacing(6)
        self._chips_box = QWidget()
        self._chips_box.setLayout(self._chips)
        self._chips_box.hide()
        v.addWidget(self._chips_box)
        row = QHBoxLayout()
        row.setSpacing(8)
        pick = _button(ui_text('图片', 'Image'), height=34)
        pick.clicked.connect(self._pick)
        row.addWidget(pick)
        shot = _button(ui_text('截屏', 'Screenshot'), height=34)
        shot.clicked.connect(self._screenshot)
        row.addWidget(shot)
        row.addSpacing(GAP)
        box_qss = (f'QCheckBox {{ color: #DDD; background: transparent; spacing: 6px; }} '
                   f'QCheckBox::indicator {{ width: 16px; height: 16px; border-radius: 3px; border: 1px solid #666; background: {RECESSED_BG}; }} '
                   f'QCheckBox::indicator:checked {{ background: {AMBER_BG}; border-color: {AMBER_BG}; image: url({_check_icon()}); }}')
        self.with_logs = QCheckBox(ui_text('附带日志和系统信息', 'Attach logs and system info'))
        self.with_logs.setFont(_make_font(fn, 13))
        self.with_logs.setStyleSheet(box_qss)
        self.with_logs.setChecked(log_default)
        self.with_logs.setCursor(Qt.CursorShape.PointingHandCursor)
        row.addWidget(self.with_logs)
        view = QPushButton(ui_text('查看', 'View'))
        view.setFont(_make_font(fn, 13))
        view.setCursor(Qt.CursorShape.PointingHandCursor)
        view.setStyleSheet(f'QPushButton {{ color: {AMBER_BG}; background: transparent; border: none; text-decoration: underline; padding: 0 2px; }}')
        view.clicked.connect(self._preview)
        row.addWidget(view)
        self.with_profile = None
        if profile_option:
            self.with_profile = QCheckBox(ui_text('附带当前方案', 'Attach current profile'))
            self.with_profile.setFont(_make_font(fn, 13))
            self.with_profile.setStyleSheet(box_qss)
            self.with_profile.setToolTip(ui_text('方案里的按钮名字可能有个人信息，默认不附带。', 'Button names may contain personal information; off by default.'))
            row.addSpacing(GAP)
            row.addWidget(self.with_profile)
        self.status = _ElideLabel()
        self.status.setFont(_make_font(fn, 13))
        self.status.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.status.setStyleSheet(f'color: {AMBER_BG}; background: transparent;')
        row.addWidget(self.status, 1)
        self.send = None
        if send_text:
            self.send = _button(send_text, primary=True, height=34)
            self.send.setMinimumWidth(100)
            row.addWidget(self.send)
        v.addLayout(row)

    def say(self, text, error=False):
        self.status.set_full_text(text)
        self.status.setStyleSheet(f'color: {"#F87171" if error else AMBER_BG}; background: transparent;')

    def add_image(self, name: str, data: bytes):
        if len(self.images) >= feedback.MAX_IMAGES:
            self.say(ui_text('最多 6 张图片。', 'Up to 6 images.'), error=True)
            return
        if len(data) > feedback.MAX_IMAGE:
            image = QImage.fromData(data)
            if image.isNull():
                self.say(ui_text(f'{name} 超过 5 MB。', f'{name} is over 5 MB.'), error=True)
                return
            data = _png_bytes(image)
        self.images.append((name, data))
        self._rebuild()

    def add_qimage(self, image: QImage, name: str):
        self.add_image(name, _png_bytes(image))

    def clear(self):
        self.images = []
        self._rebuild()

    def _rebuild(self):
        _clear(self._chips)
        for i, (name, data) in enumerate(self.images):
            chip = QFrame()
            chip.setObjectName('fbchip')
            chip.setStyleSheet(f'QFrame#fbchip {{ background: {CONTROL_BG}; border-radius: 6px; }}')
            h = QHBoxLayout(chip)
            h.setContentsMargins(4, 4, 6, 4)
            h.setSpacing(6)
            thumb = QLabel()
            pix = QPixmap()
            pix.loadFromData(data)
            if not pix.isNull():
                thumb.setPixmap(pix.scaled(44, 32, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
            h.addWidget(thumb)
            h.addWidget(_label(name[:18], self.fn, 12, '#CCC', wrap=False))
            x = QPushButton('×')
            x.setFixedSize(20, 20)
            x.setCursor(Qt.CursorShape.PointingHandCursor)
            x.setStyleSheet('QPushButton { color: #AAA; background: transparent; border: none; font-size: 16px; } QPushButton:hover { color: white; }')
            x.clicked.connect(lambda _=False, idx=i: self._remove(idx))
            h.addWidget(x)
            self._chips.addWidget(chip)
        self._chips.addStretch()
        self._chips_box.setVisible(bool(self.images))
        self.changed.emit()

    def _remove(self, index):
        if 0 <= index < len(self.images):
            self.images.pop(index)
            self._rebuild()

    def _pick(self):
        paths, _ = QFileDialog.getOpenFileNames(self.window(), ui_text('选择图片', 'Choose images'), '',
                                                ui_text('图片', 'Images') + ' (*.png *.jpg *.jpeg *.gif *.webp)')
        for path in paths:
            try:
                with open(path, 'rb') as f:
                    self.add_image(os.path.basename(path), f.read())
            except OSError as e:
                self.say(str(e), error=True)

    def _screenshot(self):
        """Hide the settings window briefly and capture the screen it is on."""
        win = self.window()
        screen = win.screen() if win else QGuiApplication.primaryScreen()
        win.hide()

        def grab():
            try:
                image = screen.grabWindow(0).toImage()
                self.add_qimage(image, time.strftime('screenshot-%H%M%S.png'))
            finally:
                win.show()
                win.raise_()
                win.activateWindow()
        QTimer.singleShot(400, grab)

    def _preview(self):
        include_profile = bool(self.with_profile and self.with_profile.isChecked())
        owner = self
        self.say(ui_text('正在整理…', 'Preparing…'))

        def done(result, error):
            if sip.isdeleted(owner):
                return
            owner.say('')
            if error:
                owner.say(error, error=True)
                return
            from views.privacy_page import _TextDialog
            _TextDialog(ui_text('将附带的日志和系统信息', 'Logs and system info to be attached'),
                        ui_text('用户名、电脑名、个人文件夹路径和邮箱已替换。\n\n', 'User name, computer name, home folder paths and emails are replaced.\n\n') + result,
                        owner.window()).show()
        task = _Task(lambda _p: feedback.describe_diag(feedback.build_diag(include_profile)))
        task.done.connect(done)
        task.start()

    def diag_wanted(self):
        return self.with_logs.isChecked(), bool(self.with_profile and self.with_profile.isChecked())


class _ThreadRow(QFrame):
    """One thread as a grey button; the selected one has an amber outline."""
    clicked = pyqtSignal(str)

    def __init__(self, thread, fn, selected=False, parent=None):
        super().__init__(parent)
        self.thread_id = thread['id']
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setObjectName('fbrow')
        border = AMBER_BG if selected else CONTROL_BG
        self.setStyleSheet(f'QFrame#fbrow {{ background: {CONTROL_BG}; border: 1px solid {border}; border-radius: 8px; }} '
                           f'QFrame#fbrow:hover {{ background: {ROW_HOVER}; }}')
        h = QHBoxLayout(self)
        h.setContentsMargins(12, 10, 12, 10)
        h.setSpacing(8)
        v = QVBoxLayout()
        v.setSpacing(4)
        top = QHBoxLayout()
        top.setSpacing(6)
        title = _label(thread.get('title', ''), fn, 14, 'white', bold=bool(thread.get('unread')))
        top.addWidget(title, 1)
        if thread.get('unread'):
            dot = QLabel()
            dot.setFixedSize(8, 8)
            dot.setStyleSheet(f'background: {AMBER_BG}; border-radius: 4px;')
            top.addWidget(dot, 0, Qt.AlignmentFlag.AlignTop)
        v.addLayout(top)
        (status_text, color) = STATUS.get(thread.get('status'), STATUS['open'])
        kind = ui_text(*KIND_NAMES.get(thread.get('kind'), KIND_NAMES['other']))
        meta = QLabel(f'{kind} · <span style="color:{color}">{ui_text(*status_text)}</span> · {_when(thread.get("updated"))}')
        meta.setFont(_make_font(fn, 12))
        meta.setStyleSheet('color: #999; background: transparent; border: none;')
        v.addWidget(meta)
        h.addLayout(v, 1)
        for child in self.findChildren(QLabel):
            child.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self.thread_id)


class _ImageThumb(QLabel):
    def __init__(self, attachment_id, page, parent=None):
        super().__init__(parent)
        self.attachment_id = attachment_id
        self.page = page
        self.setFixedSize(150, 110)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setStyleSheet(f'background: {RECESSED_BG}; border-radius: 6px; color: #777;')
        self.setToolTip(ui_text('点击查看大图', 'Click to open'))
        if attachment_id in _THUMBS:
            self._show(_THUMBS[attachment_id])
        else:
            self.setText('…')
            label = self

            def done(data, error):
                if sip.isdeleted(label) or error or not data:
                    return
                pix = QPixmap()
                pix.loadFromData(data)
                if not pix.isNull():
                    _THUMBS[attachment_id] = pix
                    label._show(pix)
            task = _Task(lambda _p: feedback.attachment(attachment_id))
            task.done.connect(done)
            task.start()

    def _show(self, pix):
        self.setText('')
        self.setPixmap(pix.scaled(146, 106, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))

    def mouseReleaseEvent(self, event):
        pix = _THUMBS.get(self.attachment_id)
        if pix is None:
            return
        path = os.path.join(tempfile.gettempdir(), f'teggtouch-feedback-{self.attachment_id}.png')
        if pix.save(path, 'PNG'):
            try:
                os.startfile(path)
            except OSError as e:
                self.page.say(str(e), error=True)


def _error_text(error):
    known = {
        'slow down': ('操作太频繁了，请过一会儿再试。', 'Too many requests; please try again later.'),
        'size': ('图片或日志太大了。', 'An image or the logs are too large.'),
        'too large': ('图片或日志太大了。', 'An image or the logs are too large.'),
        'type': ('有一张图片的格式不支持（支持 PNG、JPG、GIF、WebP）。', 'An image format is not supported (PNG, JPG, GIF, WebP).'),
        'feedback is paused': ('反馈功能暂时关闭了，请稍后再试。', 'Feedback is paused for now; please try later.'),
        'thread': ('这条反馈已经不存在了。', 'This feedback no longer exists.'),
        'open-source build': ('开源版不包含在线问题反馈，请到 GitHub Issues 提问：https://github.com/TEGGTouch/TEGG-Touch/issues',
                              'The open-source build has no online feedback; please use GitHub Issues: https://github.com/TEGGTouch/TEGG-Touch/issues'),
    }
    text = known.get(str(error or '').strip())
    return ui_text(*text) if text else ui_text('连不上蛋挞服务器，请检查网络后再试。', 'Cannot reach the TEGG Touch server; check your connection.')


class FeedbackPage(QWidget):
    unread_changed = pyqtSignal(int)

    def __init__(self, host=None, parent=None):
        super().__init__(parent)
        self.host = host
        self.fn = fn = get_font()
        self._threads: list[dict] = []
        self._current: str | None = None
        self._shown: str | None = None          # thread whose messages are on screen
        self._loaded = False
        self.setStyleSheet('background: transparent;')
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 8, 0)
        root.setSpacing(GAP)

        head = QHBoxLayout()
        head.setSpacing(GAP)
        title = QVBoxLayout()
        title.setSpacing(4)
        title.addWidget(_label(ui_text('问题反馈', 'Feedback'), fn, 18, 'white', True))
        title.addWidget(_label(ui_text('有问题、建议，或者需要帮助，都可以在这里告诉开发者。开发者的回复也会显示在这里。',
                                       'Tell the developer about a problem, an idea, or ask for help. Replies show up here.'), fn))
        head.addLayout(title, 1)
        self._new_btn = _button(ui_text('＋ 新建反馈', '+ New feedback'), primary=True)
        self._new_btn.clicked.connect(self.show_new)
        head.addWidget(self._new_btn, 0, Qt.AlignmentFlag.AlignVCenter)
        root.addLayout(head)
        root.addWidget(_divider())

        body = QHBoxLayout()
        body.setSpacing(16)
        # left: threads (no panel background; each thread is a grey button)
        left = QVBoxLayout()
        left.setSpacing(8)
        lh = QHBoxLayout()
        lh.setContentsMargins(2, 0, 2, 0)
        lh.addWidget(_label(ui_text('我的反馈', 'My feedback'), fn, 13, '#DDD', True, wrap=False))
        lh.addStretch()
        self._refreshing = _Spinner(16)
        self._refreshing.hide()
        lh.addWidget(self._refreshing)
        refresh = QPushButton(ui_text('刷新', 'Refresh'))
        refresh.setFont(_make_font(fn, 12))
        refresh.setCursor(Qt.CursorShape.PointingHandCursor)
        refresh.setStyleSheet(LINK_QSS)
        refresh.clicked.connect(self.reload)
        lh.addWidget(refresh)
        left.addLayout(lh)
        self._list_scroll = QScrollArea()
        self._list_scroll.setWidgetResizable(True)
        self._list_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._list_scroll.setStyleSheet(_SCROLL_QSS)
        self._list_box = QWidget()
        self._list_box.setStyleSheet('background: transparent;')
        self._list = QVBoxLayout(self._list_box)
        self._list.setContentsMargins(0, 0, 6, 0)
        self._list.setSpacing(8)
        self._list.addStretch()
        self._list_scroll.setWidget(self._list_box)
        self._list_area = _Area(self._list_scroll, fn)
        self._list_area.retry.connect(self.reload)
        left.addWidget(self._list_area, 1)
        left_box = QWidget()
        left_box.setFixedWidth(300)
        left_box.setLayout(left)
        left.setContentsMargins(0, 0, 0, 0)
        body.addWidget(left_box)
        vline = QFrame()
        vline.setFixedWidth(1)
        vline.setStyleSheet('background: #444; border: none;')
        body.addWidget(vline)

        self._right = QStackedWidget()
        self._right.addWidget(self._build_intro())
        self._right.addWidget(self._build_new())
        self._right.addWidget(self._build_conversation())
        body.addWidget(self._right, 1)
        root.addLayout(body, 1)
        self.setMinimumHeight(600)

    # ── building ──────────────────────────────────────────────────────────────────────────
    def _build_intro(self):
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(GAP)
        v.addStretch(1)
        head = _label(ui_text('选择左边的一条查看对话', 'Pick a thread on the left'), self.fn, 16, 'white', True)
        head.setAlignment(Qt.AlignmentFlag.AlignCenter)
        v.addWidget(head)
        tip = _label(ui_text('或者点「新建反馈」告诉开发者你遇到的问题。\n勾选「附带日志和系统信息」，开发者更容易找到原因。',
                             'Or click "New feedback".\nTick "Attach logs and system info" so the developer can find the cause faster.'), self.fn, 13, '#999')
        tip.setAlignment(Qt.AlignmentFlag.AlignCenter)
        v.addWidget(tip)
        v.addStretch(2)
        return w

    def _build_new(self):
        fn = self.fn
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(GAP)
        top = QHBoxLayout()
        top.addWidget(_label(ui_text('新建反馈', 'New feedback'), fn, 16, 'white', True, wrap=False))
        top.addStretch()
        cancel = QPushButton(ui_text('取消', 'Cancel'))
        cancel.setFont(_make_font(fn, 13))
        cancel.setCursor(Qt.CursorShape.PointingHandCursor)
        cancel.setStyleSheet(LINK_QSS)
        cancel.clicked.connect(self._cancel_new)
        top.addWidget(cancel)
        v.addLayout(top)
        self._kind_btns = {}
        for key, names in KIND_NAMES.items():
            b = QPushButton(ui_text(*names))
            b.setFont(_make_font(fn, 13, bold=True))
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setFixedHeight(30)
            b.clicked.connect(lambda _=False, k=key: self._set_kind(k))
            self._kind_btns[key] = b
        self._kind = SegmentedControl(self._kind_btns)
        self._kind.setFixedWidth(360)
        self._kind_value = 'bug'
        self._kind.set_selected('bug')
        row = QHBoxLayout()
        row.setSpacing(GAP)
        row.addWidget(_label(ui_text('类型', 'Type'), fn, 13, '#CCC', wrap=False))
        row.addWidget(self._kind)
        row.addStretch()
        v.addLayout(row)
        self._title = QLineEdit()
        self._title.setMaxLength(80)
        self._title.setPlaceholderText(ui_text('一句话说清楚，比如「摄像头辅助打开后画面是黑的」', 'One line, e.g. "Camera Assist shows a black picture"'))
        self._title.setFont(_make_font(fn, 14))
        self._title.setStyleSheet(f'QLineEdit {{ {FIELD_QSS} }}')
        self._title.setFixedHeight(38)
        v.addWidget(self._title)
        self._body = _Composer()
        self._body.setPlaceholderText(ui_text('详细说说：做了什么、希望怎样、实际怎样。可以直接粘贴截图。',
                                              'Details: what you did, what you expected, what happened. You can paste screenshots.'))
        self._body.setFont(_make_font(fn, 14))
        self._body.setStyleSheet(f'QPlainTextEdit {{ {FIELD_QSS} }}')
        self._body.setMinimumHeight(170)
        v.addWidget(self._body, 1)
        crow = QHBoxLayout()
        crow.setSpacing(GAP)
        crow.addWidget(_label(ui_text('昵称（选填）', 'Nickname (optional)'), fn, 13, '#CCC', wrap=False))
        self._contact = QLineEdit(feedback.nickname())
        self._contact.setMaxLength(40)
        self._contact.setPlaceholderText(ui_text('开发者回复时怎么称呼你；保存在本机，下次自动带入', 'What the developer may call you; kept on this computer for next time'))
        self._contact.textChanged.connect(lambda text: feedback.set_nickname(text))
        self._contact.setFont(_make_font(fn, 13))
        self._contact.setStyleSheet(f'QLineEdit {{ {FIELD_QSS} }}')
        self._contact.setFixedHeight(34)
        crow.addWidget(self._contact, 1)
        v.addLayout(crow)
        self._new_att = _Attachments(fn, self, log_default=True, profile_option=True, send_text=ui_text('发送', 'Send'))
        self._send_new = self._new_att.send
        self._send_new.clicked.connect(self._submit_new)
        self._body.image_pasted.connect(lambda img: self._new_att.add_qimage(img, time.strftime('paste-%H%M%S.png')))
        v.addWidget(self._new_att)
        return w

    def _build_conversation(self):
        fn = self.fn
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(GAP)
        head = QHBoxLayout()
        head.setSpacing(8)
        self._conv_kind = _Tag(fn)
        head.addWidget(self._conv_kind, 0, Qt.AlignmentFlag.AlignVCenter)
        self._conv_title = _label('', fn, 16, 'white', True, wrap=False)
        head.addWidget(self._conv_title, 0, Qt.AlignmentFlag.AlignVCenter)
        self._conv_status = _label('', fn, 13, '#AAA', wrap=False)
        head.addWidget(self._conv_status, 0, Qt.AlignmentFlag.AlignVCenter)
        head.addStretch(1)
        delete = QPushButton(ui_text('删除', 'Delete'))
        delete.setFont(_make_font(fn, 12))
        delete.setCursor(Qt.CursorShape.PointingHandCursor)
        delete.setStyleSheet('QPushButton { color: #999; background: transparent; border: none; padding: 0 2px; } QPushButton:hover { color: #F87171; }')
        delete.clicked.connect(self._delete_current)
        self._delete_btn = delete
        head.addWidget(delete)
        v.addLayout(head)
        self._conv_scroll = QScrollArea()
        self._conv_scroll.setWidgetResizable(True)
        self._conv_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._conv_scroll.setStyleSheet(_SCROLL_QSS)
        self._conv_box = QWidget()
        self._conv_box.setStyleSheet('background: transparent;')
        self._conv = QVBoxLayout(self._conv_box)
        self._conv.setContentsMargins(0, 0, 10, 0)
        self._conv.setSpacing(GAP)
        self._conv.addStretch()
        self._conv_scroll.setWidget(self._conv_box)
        self._bubbles = []
        self._conv_viewport = self._conv_scroll.viewport()
        self._conv_viewport.installEventFilter(self)
        self._conv_area = _Area(self._conv_scroll, fn)
        self._conv_area.retry.connect(lambda: self.open_thread(self._current) if self._current else None)
        v.addWidget(self._conv_area, 1)
        self._reply = _Composer()
        self._reply.setPlaceholderText(ui_text('继续补充或回复开发者…（可以直接粘贴截图）', 'Reply or add details… (you can paste screenshots)'))
        self._reply.setFont(_make_font(fn, 14))
        self._reply.setStyleSheet(f'QPlainTextEdit {{ {FIELD_QSS} }}')
        self._reply.setFixedHeight(92)
        v.addWidget(self._reply)
        self._reply_att = _Attachments(fn, self, log_default=False, send_text=ui_text('发送', 'Send'))
        self._send_reply = self._reply_att.send
        self._send_reply.clicked.connect(self._submit_reply)
        self._reply.image_pasted.connect(lambda img: self._reply_att.add_qimage(img, time.strftime('paste-%H%M%S.png')))
        v.addWidget(self._reply_att)
        return w

    # ── state ─────────────────────────────────────────────────────────────────────────────
    def say(self, text, error=False):
        """Short status next to the send button of whatever is on the right."""
        target = self._new_att if self._right.currentIndex() == 1 else self._reply_att
        target.say(text, error)

    def _run(self, fn, done):
        page = self
        task = _Task(lambda _p: fn())

        def finished(result, error):
            if not sip.isdeleted(page):
                done(result, error)
        task.done.connect(finished)
        task.start()

    def showEvent(self, event):
        super().showEvent(event)
        if not self._loaded:
            self._loaded = True
            self.reload()

    def reload(self):
        if not feedback.has_device():
            self._threads = []
            self._fill_list()
            self.unread_changed.emit(0)
            return
        first = not self._threads
        if first:
            self._list_area.show_loading()
        else:
            self._refreshing.show()

        def done(threads, error):
            self._refreshing.hide()
            if error:
                if first:
                    self._list_area.show_note(_error_text(error), retry=True)
                return
            self._threads = threads or []
            self._fill_list()
            self.unread_changed.emit(sum(1 for t in self._threads if t.get('unread')))
        self._run(feedback.list_threads, done)

    def _fill_list(self):
        if not self._threads:
            self._list_area.show_note(ui_text('还没有反馈。\n点右上角「新建反馈」开始。', 'No feedback yet.\nClick "New feedback" to start.'))
            return
        _clear(self._list, keep=1)
        for i, thread in enumerate(self._threads):
            row = _ThreadRow(thread, self.fn, selected=thread['id'] == self._current)
            row.clicked.connect(self.open_thread)
            self._list.insertWidget(i, row)
        self._list_area.show_content()

    def show_new(self):
        self._current = None
        if self._threads:
            self._fill_list()
        self._right.setCurrentIndex(1)
        self._new_att.say('')
        self._title.setFocus()

    def _set_kind(self, key):
        self._kind_value = key
        self._kind.set_selected(key)

    def _cancel_new(self):
        self._right.setCurrentIndex(0)

    def _sending(self, button, busy):
        button.setEnabled(not busy)
        button.setText(ui_text('发送中…', 'Sending…') if busy else ui_text('发送', 'Send'))

    def _submit_new(self):
        if not self._send_new.isEnabled():
            return
        title = self._title.text().strip()
        body = self._body.toPlainText().strip()
        if not title:
            self._new_att.say(ui_text('先写一句标题。', 'Please write a title first.'), error=True)
            self._title.setFocus()
            return
        if not body and not self._new_att.images:
            self._new_att.say(ui_text('再写几句说明吧。', 'Please add a few words.'), error=True)
            self._body.setFocus()
            return
        with_logs, with_profile = self._new_att.diag_wanted()
        images = list(self._new_att.images)
        kind = self._kind_value
        contact = self._contact.text().strip()
        self._new_att.say('')
        self._sending(self._send_new, True)

        def work():
            diag = feedback.build_diag(with_profile) if (with_logs or with_profile) else None
            return feedback.create_thread(title, kind, body, images, diag, contact)

        def done(thread, error):
            self._sending(self._send_new, False)
            if error:
                self._new_att.say(_error_text(error), error=True)
                return
            self._title.clear()
            self._body.clear()
            self._new_att.clear()
            self._current = thread['id']
            self._threads.insert(0, thread)
            self._fill_list()
            self.open_thread(thread['id'])
            self._reply_att.say(ui_text('已发送。开发者回复后，工具栏「问题反馈」上会出现数字。', 'Sent. A number appears on "Feedback" in the toolbar when the developer replies.'))
            self.reload()
        self._run(work, done)

    def open_thread(self, thread_id):
        if not thread_id:
            return
        switching = thread_id != self._shown
        self._current = thread_id
        self._fill_list()
        self._right.setCurrentIndex(2)
        if switching:
            self._reply_att.say('')
            known = next((t for t in self._threads if t['id'] == thread_id), None)
            self._set_header(known)
            self._conv_area.show_loading()

        def done(view, error):
            if self._current != thread_id:
                return
            if error:
                if switching:
                    self._conv_area.show_note(_error_text(error), retry=True)
                else:
                    self._reply_att.say(_error_text(error), error=True)
                return
            self._show_conversation(view)
            changed = False
            for t in self._threads:
                if t['id'] == thread_id and t.get('unread'):
                    t['unread'] = False
                    changed = True
            if changed:
                self._fill_list()
                self.unread_changed.emit(sum(1 for t in self._threads if t.get('unread')))
        self._run(lambda: feedback.get_thread(thread_id), done)

    def _bubble(self, message):
        fn = self.fn
        mine = message.get('author') == 'user'
        bubble = QFrame()
        bubble.setObjectName('fbbubble')
        bubble.setStyleSheet(f'QFrame#fbbubble {{ background: {AMBER_BG if mine else DEV_BG}; border-radius: 10px; }}')
        b = QVBoxLayout(bubble)
        b.setContentsMargins(14, 10, 14, 12)
        b.setSpacing(6)
        who = ui_text('我', 'Me') if mine else ui_text('开发者', 'Developer')
        b.addWidget(_label(f'{who} · {_when(message.get("created"))}', fn, 12, '#5A3A00' if mine else '#AAA', wrap=False))
        if message.get('body'):
            text = _label(message['body'], fn, 14, MINE_TEXT if mine else '#EEE')
            text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            # 按文字自然宽度撑开气泡 (换行标签默认会挤得很窄), 但不超过对话区宽度的 72% (_fit_bubbles)
            natural = max(text.fontMetrics().horizontalAdvance(line) for line in message['body'].splitlines() or [''])
            text._natural = natural + 6
            text.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
            b.addWidget(text)
            bubble._text = text
        images = [a for a in message.get('attachments', []) if a.get('kind') == 'image']
        if images:
            grid = QHBoxLayout()
            grid.setSpacing(6)
            for a in images:
                grid.addWidget(_ImageThumb(a['id'], self))
            grid.addStretch()
            b.addLayout(grid)
        for _a in (a for a in message.get('attachments', []) if a.get('kind') == 'diag'):
            b.addWidget(_label(ui_text('已附带日志和系统信息', 'Logs and system info attached'), fn, 12, '#5A3A00' if mine else '#CCC'))
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        if mine:
            row.addStretch()
            row.addWidget(bubble)
        else:
            row.addWidget(bubble)
            row.addStretch()
        holder = QWidget()
        holder.setStyleSheet('background: transparent;')
        holder.setLayout(row)
        self._bubbles.append(bubble)
        self._fit_bubble(bubble)
        return holder

    def _bubble_cap(self):
        width = self._conv_scroll.viewport().width() - 10 if hasattr(self, '_conv_scroll') else 600
        return max(220, int(width * 0.72))

    def _fit_bubble(self, bubble):
        cap = self._bubble_cap()
        bubble.setMaximumWidth(cap)
        text = getattr(bubble, '_text', None)
        if text is not None:
            text.setMinimumWidth(min(text._natural, cap - 28))

    def _fit_bubbles(self):
        alive = []
        for bubble in self._bubbles:
            if not sip.isdeleted(bubble):
                self._fit_bubble(bubble)
                alive.append(bubble)
        self._bubbles = alive

    def eventFilter(self, obj, event):
        if obj is getattr(self, '_conv_viewport', None) and event.type() == QEvent.Type.Resize:
            self._fit_bubbles()
        return super().eventFilter(obj, event)

    def _show_conversation(self, view):
        self._shown = view.get('id')
        self._set_header(view)
        _clear(self._conv, keep=1)
        self._bubbles = []
        for i, message in enumerate(view.get('messages', [])):
            self._conv.insertWidget(i, self._bubble(message))
        self._conv_area.show_content()
        QTimer.singleShot(50, lambda: None if sip.isdeleted(self) else self._conv_scroll.verticalScrollBar().setValue(
            self._conv_scroll.verticalScrollBar().maximum()))

    def _set_header(self, thread):
        """[类型] 标题 状态: type as a small tag before the title, status as small coloured text after."""
        if not thread:
            self._conv_kind.hide()
            self._conv_status.setText('')
            self._conv_title.setText('')
            return
        title = thread.get('title', '')
        metrics = self._conv_title.fontMetrics()
        self._conv_title.setText(metrics.elidedText(title, Qt.TextElideMode.ElideRight, 520))
        self._conv_title.setToolTip(title)
        self._conv_kind.set(ui_text(*KIND_NAMES.get(thread.get('kind'), KIND_NAMES['other'])))
        (status_text, color) = STATUS.get(thread.get('status'), STATUS['open'])
        self._conv_status.setText(f'<span style="color:{color}">{ui_text(*status_text)}</span>')

    def _submit_reply(self):
        if not self._send_reply.isEnabled() or not self._current:
            return
        body = self._reply.toPlainText().strip()
        with_logs, _profile = self._reply_att.diag_wanted()
        images = list(self._reply_att.images)
        if not body and not images and not with_logs:
            self._reply.setFocus()
            return
        thread_id = self._current
        self._reply_att.say('')
        self._sending(self._send_reply, True)

        def work():
            diag = feedback.build_diag(False) if with_logs else None
            feedback.add_message(thread_id, body or ui_text('（附件）', '(attachments)'), images, diag)
            return True

        def done(_ok, error):
            self._sending(self._send_reply, False)
            if error:
                self._reply_att.say(_error_text(error), error=True)
                return
            self._reply.clear()
            self._reply_att.clear()
            self._reply_att.with_logs.setChecked(False)
            self.open_thread(thread_id)
            self.reload()
        self._run(work, done)

    def _delete_current(self):
        if not self._current:
            return
        if self._delete_btn.property('armed') != self._current:
            self._delete_btn.setProperty('armed', self._current)
            self._delete_btn.setText(ui_text('再点一次确认删除', 'Click again to delete'))
            QTimer.singleShot(4000, lambda: None if sip.isdeleted(self) else self._disarm())
            return
        thread_id = self._current
        self._disarm()

        def done(_r, error):
            if error:
                self._reply_att.say(_error_text(error), error=True)
                return
            self._current = self._shown = None
            self._threads = [t for t in self._threads if t['id'] != thread_id]
            self._fill_list()
            self._right.setCurrentIndex(0)
            self.reload()
        self._run(lambda: feedback.delete_thread(thread_id), done)

    def _disarm(self):
        self._delete_btn.setProperty('armed', None)
        self._delete_btn.setText(ui_text('删除', 'Delete'))
