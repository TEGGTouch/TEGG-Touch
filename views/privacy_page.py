"""
TEGG Touch - views/privacy_page.py
设置 → 「数据与隐私」: the usage-statistics switch (default on), what is and is not collected,
the queued data in plain text, and deleting what the server has for this installation.
"""

from __future__ import annotations

import json
import logging
import webbrowser

from PyQt6 import sip
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (QDialog, QFrame, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton,
                             QVBoxLayout, QWidget)

from core import cloud, telemetry
from core.i18n import get_font
from views.gamepad_assist_setup_dialog import PRIMARY_BTN, SECONDARY_BTN
from views.key_remap_dialog import _make_font
from views.ui_components import AMBER_BG, RECESSED_BG, SegmentedControl, ui_text

log = logging.getLogger(__name__)

COLLECTED = (
    ('启动：蛋挞版本、Windows 版本、界面语言、屏幕数量、分辨率和缩放',
     'Start-up: app version, Windows version, language, number of screens, resolution and scaling'),
    ('使用时长：每次打开多久、运行模式用了多久', 'Usage time: how long the app and run mode were used'),
    ('用到的输入方式（鼠标、语音、键盘、手柄、摄像头）和打开过的功能',
     'Input methods used (mouse, voice, keyboard, gamepad, camera) and features opened'),
    ('更新、驱动和组件的安装结果', 'Results of updates and driver / component installs'),
    ('程序出错的类型和位置（不含报错原文）', 'Type and place of program errors (not the message text)'),
)
NOT_COLLECTED = ('你按了哪些键、打的字、语音、摄像头画面、方案内容、文件路径、用户名、电脑名。服务器不保存 IP 地址。',
                 'Keys you press, text you type, voice, camera images, profile contents, file paths, user or computer names. The server keeps no IP addresses.')


def _label(text, fn, px=13, color='#AAA', bold=False):
    label = QLabel(text)
    label.setWordWrap(True)
    label.setFont(_make_font(fn, px, bold=bold))
    label.setStyleSheet(f'color: {color}; background: transparent;')
    return label


def _button(text, primary=False):
    button = QPushButton(text)
    button.setFixedHeight(36)
    button.setMinimumWidth(button.sizeHint().width() + 28)
    button.setStyleSheet(PRIMARY_BTN if primary else SECONDARY_BTN)
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    return button


class _TextDialog(QDialog):
    """Read-only text in a simple frameless dialog (pending data / diagnostics preview)."""

    def __init__(self, title, text, parent=None):
        super().__init__(parent)
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Dialog | Qt.WindowType.WindowStaysOnTopHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.resize(760, 560)
        fn = get_font()
        box = QFrame(self)
        box.setObjectName('textdlg_container')
        box.setStyleSheet('QFrame#textdlg_container { background: #2D2D2D; border-radius: 12px; }')
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(box)
        v = QVBoxLayout(box)
        v.setContentsMargins(22, 18, 22, 18)
        v.setSpacing(12)
        v.addWidget(_label(title, fn, 16, 'white', True))
        view = QPlainTextEdit(text)
        view.setReadOnly(True)
        view.setFont(_make_font('Consolas', 12))
        view.setStyleSheet(f'QPlainTextEdit {{ background: {RECESSED_BG}; color: #DDD; border: none; border-radius: 8px; padding: 8px; }}')
        v.addWidget(view, 1)
        row = QHBoxLayout()
        row.addStretch()
        close = _button(ui_text('关闭', 'Close'), primary=True)
        close.clicked.connect(self.close)
        row.addWidget(close)
        v.addLayout(row)
        self._drag = None

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag = event.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, event):
        if self._drag is not None:
            self.move(event.globalPosition().toPoint() - self._drag)

    def mouseReleaseEvent(self, event):
        self._drag = None


class PrivacyPage(QWidget):
    def __init__(self, host=None, parent=None):
        super().__init__(parent)
        self.host = host
        fn = get_font()
        self.setStyleSheet('background: transparent;')
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 8, 0)
        v.setSpacing(14)
        v.addWidget(_label(ui_text('数据与隐私', 'Privacy'), fn, 18, 'white', True))

        card = QFrame()
        card.setObjectName('privcard')
        card.setStyleSheet(f'QFrame#privcard {{ background: {RECESSED_BG}; border-radius: 8px; }}')
        c = QVBoxLayout(card)
        c.setContentsMargins(18, 14, 18, 16)
        c.setSpacing(10)
        row = QHBoxLayout()
        row.setSpacing(16)
        text = QVBoxLayout()
        text.setSpacing(3)
        text.addWidget(_label(ui_text('发送匿名使用统计', 'Send anonymous usage statistics'), fn, 15, 'white', True))
        text.addWidget(_label(ui_text('帮助我们知道哪些功能有人用、哪里容易出问题，好把蛋挞做得更好。不绑定账号，也不能认出是你。',
                                      'Helps us learn which features are used and where problems happen. Not linked to any account and cannot identify you.'), fn))
        row.addLayout(text, 1)
        self._on = QPushButton(ui_text('开启', 'On'))
        self._off = QPushButton(ui_text('关闭', 'Off'))
        for b in (self._on, self._off):
            b.setFont(_make_font(fn, 13, bold=True))
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setFixedHeight(30)
        self._switch = SegmentedControl({'on': self._on, 'off': self._off})
        self._switch.setFixedWidth(150)
        self._on.clicked.connect(lambda: self._set(True))
        self._off.clicked.connect(lambda: self._set(False))
        row.addWidget(self._switch, 0, Qt.AlignmentFlag.AlignTop)
        c.addLayout(row)

        sep = QFrame()
        sep.setFixedHeight(1)
        sep.setStyleSheet('background: #3A3A3A;')
        c.addWidget(sep)
        c.addWidget(_label(ui_text('会收集', 'Collected'), fn, 13, '#E0E0E0', True))
        for zh, en in COLLECTED:
            c.addWidget(_label('·  ' + ui_text(zh, en), fn, 13, '#BBB'))
        c.addSpacing(4)
        c.addWidget(_label(ui_text('不会收集', 'Never collected'), fn, 13, '#E0E0E0', True))
        c.addWidget(_label(ui_text(*NOT_COLLECTED), fn, 13, '#BBB'))
        c.addWidget(_label(ui_text('数据保存在蛋挞自己的服务器上，原始记录 13 个月后自动删除。',
                                   'Data is kept on TEGG Touch\'s own server; raw records are deleted after 13 months.'), fn, 12, '#888'))
        v.addWidget(card)

        actions = QHBoxLayout()
        actions.setSpacing(10)
        view = _button(ui_text('查看将要发送的数据', 'View data waiting to be sent'))
        view.clicked.connect(self._show_pending)
        actions.addWidget(view)
        delete = _button(ui_text('删除我的统计数据', 'Delete my statistics'))
        delete.clicked.connect(self._delete)
        actions.addWidget(delete)
        policy = _button(ui_text('隐私政策', 'Privacy policy'))
        policy.clicked.connect(lambda: webbrowser.open(cloud.PRIVACY_URL))
        actions.addWidget(policy)
        actions.addStretch()
        v.addLayout(actions)
        # 语音V2 录音共享 (单独同意, 与使用统计无关; 默认不共享)
        vcard = QFrame()
        vcard.setObjectName('privvoice')
        vcard.setStyleSheet(f'QFrame#privvoice {{ background: {RECESSED_BG}; border-radius: 8px; }}')
        vc = QVBoxLayout(vcard)
        vc.setContentsMargins(18, 14, 18, 16)
        vc.setSpacing(8)
        vrow = QHBoxLayout()
        vtext = QVBoxLayout()
        vtext.setSpacing(3)
        vtext.addWidget(_label(ui_text('共享语音V2 录音', 'Share Voice V2 recordings'), fn, 15, 'white', True))
        vtext.addWidget(_label(ui_text('只共享语音库里你录的口令、环境音和测试窗口里的录音，用来改进识别。'
                                       '游戏中的声音从不上传。',
                                       'Only the phrases you record in the voice library, the ambient clip and test-window clips, '
                                       'to improve recognition. In-game audio is never uploaded.'), fn))
        vrow.addLayout(vtext, 1)
        self._von = QPushButton(ui_text('共享', 'Share'))
        self._voff = QPushButton(ui_text('不共享', 'Off'))
        for b in (self._von, self._voff):
            b.setFont(_make_font(fn, 13, bold=True))
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setFixedHeight(30)
        self._vswitch = SegmentedControl({'on': self._von, 'off': self._voff})
        self._vswitch.setFixedWidth(170)
        self._von.clicked.connect(lambda: self._set_voice(True))
        self._voff.clicked.connect(lambda: self._set_voice(False))
        vrow.addWidget(self._vswitch, 0, Qt.AlignmentFlag.AlignTop)
        vc.addLayout(vrow)
        vdel = _button(ui_text('删除已上传的语音录音', 'Delete uploaded voice recordings'))
        vdel.clicked.connect(self._delete_voice)
        vc.addWidget(vdel, 0, Qt.AlignmentFlag.AlignLeft)
        v.addWidget(vcard)
        vcard.setVisible(bool(cloud.BASE_URL))      # 开源版没有服务器地址: 不显示

        self._message = _label('', fn, 13, '#BBB')
        self._message.hide()
        v.addWidget(self._message)
        self._install = _label('', fn, 12, '#777')
        v.addWidget(self._install)
        if not telemetry.allowed_build():
            v.addWidget(_label(ui_text('（开发版：源码运行时不发送统计。）', '(Development build: statistics are not sent when running from source.)'), fn, 12, '#777'))
        v.addStretch()
        self.refresh()

    def refresh(self):
        on = telemetry.enabled()
        self._switch.set_selected('on' if on else 'off')
        from core import voice_share
        self._vswitch.set_selected('on' if voice_share.enabled() else 'off')
        install = cloud.get('install')
        self._install.setText(ui_text('匿名安装编号：', 'Anonymous installation id: ') + (install or ui_text('（还没有）', '(none yet)')))

    def _say(self, text, error=False):
        self._message.setText(text)
        self._message.setStyleSheet(f'color: {"#F87171" if error else AMBER_BG}; background: transparent;')
        self._message.setVisible(bool(text))

    def _set(self, value):
        telemetry.set_enabled(value)
        self.refresh()
        self._say(ui_text('已开启，谢谢你的帮助。', 'On. Thank you for helping.') if value
                  else ui_text('已关闭，蛋挞不会再发送使用统计。', 'Off. TEGG Touch will not send usage statistics.'))

    def _show_pending(self):
        events = telemetry.pending()
        if events:
            text = '\n'.join(json.dumps(e, ensure_ascii=False) for e in events)
        else:
            text = ui_text('现在没有等待发送的数据。', 'Nothing is waiting to be sent.')
        header = ui_text(f'安装编号 {cloud.get("install") or "-"} · {len(events)} 条记录', f'Installation {cloud.get("install") or "-"} · {len(events)} records')
        _TextDialog(ui_text('将要发送的数据', 'Data waiting to be sent'), header + '\n\n' + text, self.window()).show()

    def _delete(self):
        from views.components_page import _Task
        self._say(ui_text('正在删除…', 'Deleting…'))

        def done(result, error):
            if sip.isdeleted(self):
                return
            if error:
                self._say(ui_text('删除失败，请检查网络后重试。', 'Could not delete; check your connection.'), error=True)
                return
            self.refresh()
            self._say(ui_text(f'已删除服务器上的 {result} 条记录，并换了一个新的安装编号。',
                              f'Deleted {result} records from the server and started a new installation id.'))
        task = _Task(lambda _p: telemetry.delete_my_data())
        task.done.connect(done)
        task.start()

    def _set_voice(self, value):
        from core import voice_share
        voice_share.set_consent(value)
        self.refresh()
        self._say(ui_text('已开启语音录音共享，谢谢你的帮助。', 'Voice recording sharing is on. Thank you.') if value
                  else ui_text('已关闭，蛋挞不会再上传语音录音。', 'Off. TEGG Touch will not upload voice recordings.'))

    def _delete_voice(self):
        from core import voice_share
        from views.components_page import _Task
        self._say(ui_text('正在删除…', 'Deleting…'))

        def done(result, error):
            if sip.isdeleted(self):
                return
            if error:
                self._say(ui_text('删除失败，请检查网络后重试。', 'Could not delete; check your connection.'), error=True)
                return
            self._say(ui_text(f'已删除服务器上的 {result} 批语音录音。', f'Deleted {result} batches of voice recordings from the server.'))
        task = _Task(lambda _p: voice_share.delete_uploaded())
        task.done.connect(done)
        task.start()
