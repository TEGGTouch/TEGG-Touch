"""
TEGG Touch - views/telemetry_notice.py
One-time, non-blocking notice that anonymous usage statistics are on (design doc §7): what is
sent, what is never sent, and where to turn it off. Shown once; nothing waits for it.
"""

from __future__ import annotations

import webbrowser

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import QApplication, QDialog, QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

from core import cloud, telemetry
from core.i18n import get_font
from views.gamepad_assist_setup_dialog import PRIMARY_BTN, SECONDARY_BTN
from views.key_remap_dialog import _make_font
from views.ui_components import ui_text


class TelemetryNotice(QDialog):
    open_settings = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool | Qt.WindowType.WindowStaysOnTopHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setModal(False)
        fn = get_font()
        box = QFrame(self)
        box.setObjectName('notice_container')
        box.setStyleSheet('QFrame#notice_container { background: #2D2D2D; border-radius: 12px; }')
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(box)
        v = QVBoxLayout(box)
        v.setContentsMargins(22, 18, 22, 18)
        v.setSpacing(10)
        title = QLabel(ui_text('蛋挞会发送匿名使用统计', 'TEGG Touch sends anonymous usage statistics'))
        title.setFont(_make_font(fn, 16, bold=True))
        title.setStyleSheet('color: white; background: transparent;')
        v.addWidget(title)
        body = QLabel(ui_text(
            '比如用了哪个版本、哪些功能、用了多久、哪里出错，帮助我们把蛋挞做得更好。\n'
            '不会发送你按的键、打的字、语音、摄像头画面和方案内容，也不绑定账号。\n'
            '随时可以在「设置 → 数据与隐私」里关闭。',
            'Such as the version, which features are used, for how long, and where errors happen — to make TEGG Touch better.\n'
            'Never sent: keys you press, text you type, voice, camera images or profile contents. Not linked to any account.\n'
            'You can turn it off any time in Settings → Privacy.'))
        body.setWordWrap(True)
        body.setFont(_make_font(fn, 13))
        body.setStyleSheet('color: #CCC; background: transparent;')
        v.addWidget(body)
        row = QHBoxLayout()
        row.setSpacing(8)
        policy = QPushButton(ui_text('隐私政策', 'Privacy policy'))
        settings = QPushButton(ui_text('去设置', 'Settings'))
        ok = QPushButton(ui_text('知道了', 'OK'))
        for b, primary in ((policy, False), (settings, False), (ok, True)):
            b.setFixedHeight(34)
            b.setMinimumWidth(b.sizeHint().width() + 28)
            b.setStyleSheet(PRIMARY_BTN if primary else SECONDARY_BTN)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
        policy.clicked.connect(lambda: webbrowser.open(cloud.PRIVACY_URL))
        settings.clicked.connect(self._settings)
        ok.clicked.connect(self.close)
        row.addWidget(policy)
        row.addStretch()
        row.addWidget(settings)
        row.addWidget(ok)
        v.addLayout(row)
        self.setFixedWidth(560)
        self.adjustSize()
        screen = (parent.screen() if parent else None) or QApplication.primaryScreen()
        area = screen.availableGeometry()
        self.move(area.right() - self.width() - 24, area.bottom() - self.height() - 24)

    def _settings(self):
        self.open_settings.emit()
        self.close()


def maybe_show(parent, open_settings) -> TelemetryNotice | None:
    """Show the notice once, only when statistics are actually being sent."""
    if cloud.get('notice_shown') or not telemetry.enabled() or not telemetry.allowed_build():
        return None
    cloud.update(notice_shown=True)
    notice = TelemetryNotice(parent)
    notice.open_settings.connect(open_settings)
    notice.show()
    return notice
