"""
TEGG Touch - views/camera_mode_help.py
摄像头辅助 → 「一直响应 | 复合操作」 的说明弹窗 (工具栏开关后的「这是什么？」).
"""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication, QDialog, QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

from core.i18n import get_font
from views.gamepad_assist_setup_dialog import PRIMARY_BTN
from views.key_remap_dialog import _make_font
from views.ui_components import AMBER_BG, RECESSED_BG, ui_text

SECTIONS = (
    (('复合操作（默认，推荐）', 'Combined (default, recommended)'), [
        ('真鼠标优先：握着鼠标移动时，摄像头辅助全部暂停，并松开它按住的键。',
         'The real mouse comes first: while you move it, Camera Assist pauses and releases any key it holds.'),
        ('松开鼠标、手离开鼠标，或者鼠标停下一会儿（默认 0.3 秒），摄像头接管：手移动出方向键（WASD）或左摇杆，'
         '手势按下对应按键，空气鼠标移动指针。',
         'Let go of the mouse, or stop moving it for a moment (0.3 s by default), and the camera takes over: hand movement '
         'gives WASD or the stick, gestures press their keys, the air mouse moves the pointer.'),
        ('再碰鼠标，马上交还给鼠标。',
         'Touch the mouse again and control goes straight back to it.'),
        ('适合：用鼠标 + 语音操作界面，抬起鼠标时用手势移动角色。',
         'Good for: mouse + voice for the interface, the hand for moving when the mouse is let go.'),
    ]),
    (('一直响应', 'Always on'), [
        ('摄像头不管真鼠标，一直工作。', 'The camera ignores the real mouse and keeps working.'),
        ('适合：完全不用真鼠标；或者桌子容易震动、鼠标会自己漂移，让摄像头时不时停一下。',
         'Good for: not using a real mouse at all, or a desk / mouse that jiggles and keeps pausing the camera.'),
    ]),
    (('需要知道', 'Good to know'), [
        ('蛋挞只能看鼠标有没有移动信号，分不出鼠标是被拿起来，还是手放在上面没动。所以复合操作时，手搭在鼠标上不动，摄像头也会接管。',
         'TEGG Touch can only see whether the mouse sends movement; it cannot tell a lifted mouse from a hand resting on it. '
         'So in Combined mode a hand resting still on the mouse also hands over to the camera.'),
        ('「停多久算松开」可以在摄像头设置里，「空气鼠标」和「移动」页的「真鼠标停 x 秒」调。',
         'How long counts as letting go: "Mouse rests x s" on the Air Mouse and Move pages of Camera Setup.'),
        ('这个开关跟着方案保存，不同游戏可以设不同模式。',
         'This switch is saved with the profile, so each game can have its own mode.'),
    ]),
)


class CameraModeHelp(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool | Qt.WindowType.WindowStaysOnTopHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        fn = get_font()
        box = QFrame(self)
        box.setObjectName('cammode_container')
        box.setStyleSheet('QFrame#cammode_container { background: #2D2D2D; border: 1px solid #555; border-radius: 12px; }')
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(box)
        v = QVBoxLayout(box)
        v.setContentsMargins(24, 20, 24, 20)
        v.setSpacing(12)
        title = QLabel(ui_text('「一直响应」和「复合操作」', '"Always on" and "Combined"'))
        title.setFont(_make_font(fn, 17, bold=True))
        title.setStyleSheet('color: white; background: transparent; border: none;')
        v.addWidget(title)
        for (head, items) in SECTIONS:
            card = QFrame()
            card.setObjectName('cammode_card')
            card.setStyleSheet(f'QFrame#cammode_card {{ background: {RECESSED_BG}; border: none; border-radius: 8px; }}')
            c = QVBoxLayout(card)
            c.setContentsMargins(16, 12, 16, 14)
            c.setSpacing(6)
            h = QLabel(ui_text(*head))
            h.setFont(_make_font(fn, 14, bold=True))
            h.setStyleSheet(f'color: {AMBER_BG}; background: transparent; border: none;')
            c.addWidget(h)
            for zh, en in items:
                line = QLabel('·  ' + ui_text(zh, en))
                line.setWordWrap(True)
                line.setFont(_make_font(fn, 13))
                line.setStyleSheet('color: #DDD; background: transparent; border: none;')
                c.addWidget(line)
            v.addWidget(card)
        row = QHBoxLayout()
        row.addStretch()
        ok = QPushButton(ui_text('知道了', 'OK'))
        ok.setFixedHeight(36)
        ok.setMinimumWidth(110)
        ok.setStyleSheet(PRIMARY_BTN)
        ok.setCursor(Qt.CursorShape.PointingHandCursor)
        ok.clicked.connect(self.close)
        row.addWidget(ok)
        v.addLayout(row)
        # 换行文字会让 sizeHint 估高; 按固定宽度算实际高度
        outer.activate()
        height = outer.heightForWidth(640) if outer.hasHeightForWidth() else self.sizeHint().height()
        self.setFixedSize(640, height)
        screen = (parent.screen() if parent else None) or QApplication.primaryScreen()
        area = screen.availableGeometry()
        self.move(area.center().x() - self.width() // 2, area.center().y() - self.height() // 2)
        self._drag = None

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag = event.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, event):
        if self._drag is not None:
            self.move(event.globalPosition().toPoint() - self._drag)

    def mouseReleaseEvent(self, event):
        self._drag = None
