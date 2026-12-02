"""
TEGG Touch - views/gamepad_assist_setup_dialog.py
「开启手柄辅助输入」: explain, then install both drivers with one UAC prompt.

States shown per driver: 已就绪 / 未安装 / 待重启. The one-click install runs in a
worker thread (core.gamepad_assist.install). Never reboots by itself; when a reboot
is needed it says so and offers 「重新检测」 afterwards.
"""

from __future__ import annotations

from PyQt6.QtCore import QThread, Qt, pyqtSignal
from PyQt6.QtWidgets import (QDialog, QFrame, QHBoxLayout, QLabel, QProgressBar, QPushButton,
                             QVBoxLayout)

from core import gamepad_assist
from core.i18n import get_font
from views.button_editor_dialog import C_GRAY, C_GRAY_H, C_PM_BG
from views.key_remap_dialog import _make_font
from views.ui_components import AMBER_BG, AMBER_HOVER, AMBER_TEXT, RECESSED_BG, ui_text


# 底栏按钮: 与「取消 / 保存」同一套 —— 次要实心灰无边框, 主操作琥珀实心, 均圆角 6
SECONDARY_BTN = (f"QPushButton {{ background: {C_GRAY}; color: #E0E0E0; border: none; border-radius: 6px; padding: 0 16px; }} "
                 f"QPushButton:hover {{ background: {C_GRAY_H}; }} "
                 f"QPushButton:disabled {{ color: #777; }}")
PRIMARY_BTN = (f"QPushButton {{ background: {AMBER_BG}; color: {AMBER_TEXT}; border: none; border-radius: 6px; }} "
               f"QPushButton:hover {{ background: {AMBER_HOVER}; }} "
               f"QPushButton:disabled {{ background: {C_GRAY}; color: #777; }}")

DRIVER_TEXT = {
    'vigem': (('虚拟手柄驱动 ViGEmBus', 'Virtual controller driver (ViGEmBus)'),
              ('游戏收到的那个 Xbox 手柄，由蛋挞模拟。', 'The Xbox controller the game sees, emulated by TEGG Touch.')),
    'hidhide': (('手柄隐藏驱动 HidHide', 'Controller hiding driver (HidHide)'),
                ('运行时把真手柄对游戏隐藏，避免同一个操作被游戏收到两次。',
                 'Hides your physical controllers from games while running, so input is not doubled.')),
}
STATUS_TEXT = {'ok': (('已就绪', 'Ready'), '#4ADE80'),
               'missing': (('未安装', 'Not installed'), '#F59E0B'),
               'reboot': (('待重启', 'Restart needed'), '#60A5FA')}
STAGE_TEXT = {
    'verify': ('正在校验内置安装包…', 'Checking the bundled installers…'),
    'uac': ('请在系统弹出的授权窗口中点「是」。', 'Click "Yes" in the Windows permission prompt.'),
    'installing': ('正在安装驱动，无需操作，约 1 分钟…', 'Installing drivers, no action needed (about a minute)…'),
    'winget': ('内置安装未成功，正在通过 winget 在线安装…', 'Bundled install failed, trying winget online…'),
    'checking': ('正在检查驱动是否可用…', 'Checking that the drivers work…'),
}


class _InstallWorker(QThread):
    progress = pyqtSignal(str, int)
    finished_result = pyqtSignal(dict)

    def run(self):
        try:
            result = gamepad_assist.install(progress=lambda stage, pct: self.progress.emit(stage, pct))
        except Exception as e:      # keep the dialog usable whatever happens
            result = {'result': 'failed', 'message': str(e), 'status': gamepad_assist.driver_status(),
                      'outcomes': {}}
        self.finished_result.emit(result)


class GamepadAssistSetupDialog(QDialog):
    status_changed = pyqtSignal(str)     # overall: ready | reboot | missing

    WIN_W, WIN_H = 720, 640

    def __init__(self, parent=None, statuses=None):
        super().__init__(parent)
        self._statuses = statuses or gamepad_assist.driver_status()
        self._worker = None
        self._drag_pos = None
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
                            | Qt.WindowType.Tool)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFixedSize(self.WIN_W, self.WIN_H)
        self._init_ui()
        from views.ui_components import finish_dialog
        finish_dialog(self, (self.WIN_W, self.WIN_H),
                      actions=[self._page_btn, self._recheck_btn, self._install_btn],
                      guidance=('① 一键安装 → ② 授权点「是」→ ③ 未生效时重启电脑',
                                '1 Install → 2 Click "Yes" → 3 Restart only if it does not work'))
        self._apply_statuses()

    def _init_ui(self):
        fn = get_font()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        container = QFrame()
        container.setObjectName('gpsetup_container')
        container.setStyleSheet(f"QFrame#gpsetup_container {{ background: {C_PM_BG}; border-radius: 6px; border: 1px solid #444; }}")
        outer.addWidget(container)
        root = QVBoxLayout(container)
        root.setContentsMargins(20, 20, 20, 20)
        root.setSpacing(12)
        title_row = QHBoxLayout()
        title = QLabel(ui_text('开启手柄辅助输入', 'Turn on Gamepad Assist'))
        title.setFont(_make_font(fn, 18, bold=True))
        title.setStyleSheet('color: white; background: transparent;')
        title_row.addWidget(title)
        title_row.addStretch()
        close = QPushButton('✕')
        close.setFixedSize(40, 40)
        close.clicked.connect(self.reject)
        title_row.addWidget(close)
        root.addLayout(title_row)

        intro = QLabel(ui_text('用摇杆方向代替不方便按的手柄按键。需要先装两个驱动，只需装一次。',
                               'Use stick directions in place of hard-to-press buttons. '
                               'Two drivers are needed, installed once.'))
        intro.setWordWrap(True)
        intro.setFont(_make_font(fn, 14))
        intro.setStyleSheet('color: #DDD; background: transparent;')
        root.addWidget(intro)

        self._rows = {}
        for key in ('vigem', 'hidhide'):
            (name, purpose) = DRIVER_TEXT[key]
            card = QFrame()
            card.setObjectName(f'gpsetup_{key}')
            card.setStyleSheet(f'QFrame#gpsetup_{key} {{ background: {RECESSED_BG}; border-radius: 6px; }}')
            row = QHBoxLayout(card)
            row.setContentsMargins(14, 12, 14, 12)
            text = QVBoxLayout()
            text.setSpacing(2)
            title_lbl = QLabel(ui_text(*name) + f"  {gamepad_assist.DRIVERS[key]['version']}")
            title_lbl.setFont(_make_font(fn, 14, bold=True))
            title_lbl.setStyleSheet('color: white; background: transparent;')
            text.addWidget(title_lbl)
            purpose_lbl = QLabel(ui_text(*purpose))
            purpose_lbl.setWordWrap(True)
            purpose_lbl.setFont(_make_font(fn, 12))
            purpose_lbl.setStyleSheet('color: #AAA; background: transparent;')
            text.addWidget(purpose_lbl)
            row.addLayout(text, 1)
            chip = QLabel('')
            chip.setFont(_make_font(fn, 13, bold=True))
            chip.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            chip.setFixedWidth(120)
            row.addWidget(chip)
            self._rows[key] = chip
            root.addWidget(card)

        notes = QLabel('\n'.join('• ' + ui_text(zh, en) for zh, en in (
            ('两个都是免费开源驱动（作者 nefarius，MIT 许可）。安装包已内置在蛋挞里，并与官方发布的文件逐字节校验。',
             'Both are free open-source drivers (by nefarius, MIT). The installers ship with TEGG Touch '
             'and are checked byte-for-byte against the official releases.'),
            ('只需要一次管理员授权，安装过程无需操作。', 'One administrator prompt; nothing else to click.'),
            ('装完通常可以直接用；如果未生效，需要重启电脑。', 'Usually works right away; if it does not take effect, restart the computer.'),
            ('只有启用了手柄辅助输入的方案在运行时才会隐藏真手柄，退出运行立即恢复。',
             'Controllers are hidden only while a profile that uses Gamepad Assist is running.'),
            ('不再使用时，可在 Windows「设置 → 应用」里卸载这两个驱动。',
             'You can uninstall both drivers later in Windows Settings → Apps.'),
        )))
        notes.setWordWrap(True)
        notes.setFont(_make_font(fn, 12))
        notes.setStyleSheet('color: #BBB; background: transparent;')
        root.addWidget(notes)
        from views.components_page import manage_link
        root.addWidget(manage_link(self), 0, Qt.AlignmentFlag.AlignLeft)

        self._progress = QProgressBar()
        self._progress.setRange(0, 100)
        self._progress.setTextVisible(False)
        self._progress.setFixedHeight(8)
        self._progress.setStyleSheet(f'QProgressBar {{ background: {RECESSED_BG}; border: none; border-radius: 4px; }} '
                                     f'QProgressBar::chunk {{ background: {AMBER_BG}; border-radius: 4px; }}')
        self._progress.hide()
        root.addWidget(self._progress)
        self._message = QLabel('')
        self._message.setWordWrap(True)
        self._message.setFont(_make_font(fn, 13))
        self._message.setStyleSheet(f'color: {AMBER_BG}; background: transparent;')
        root.addWidget(self._message)
        root.addStretch()

        self._page_btn = QPushButton(ui_text('官方下载页', 'Official downloads'))
        self._page_btn.clicked.connect(self._open_pages)
        self._recheck_btn = QPushButton(ui_text('重新检测', 'Check again'))
        self._recheck_btn.clicked.connect(self._recheck)
        self._install_btn = QPushButton(ui_text('一键安装', 'Install'))
        self._install_btn.clicked.connect(self._on_primary)
        self._save_btn = self._install_btn      # the dialog shell styles _save_btn as the primary action
        self._page_btn.setStyleSheet(SECONDARY_BTN)
        self._recheck_btn.setStyleSheet(SECONDARY_BTN)
        self._install_btn.setStyleSheet(PRIMARY_BTN)
        for button in (self._page_btn, self._recheck_btn, self._install_btn):
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            root.addWidget(button)

    # ── state ──
    def overall(self) -> str:
        return gamepad_assist.overall(self._statuses)

    def _apply_statuses(self):
        for key, chip in self._rows.items():
            (zh, en), color = STATUS_TEXT[self._statuses.get(key, 'missing')]
            # 只标状态: 彩色圆点 + 同色文字, 不加框 (不像按钮)
            chip.setText(f'●  {ui_text(zh, en)}')
            chip.setStyleSheet(f'color: {color}; background: transparent; border: none;')
        state = self.overall()
        busy = self._worker is not None
        self._install_btn.setEnabled(not busy)
        self._recheck_btn.setEnabled(not busy)
        if state == 'ready':
            self._install_btn.setText(ui_text('完成', 'Done'))
        elif state == 'reboot':
            self._install_btn.setText(ui_text('完成', 'Done'))
            if not self._message.text():
                self._message.setText(ui_text('驱动已装好。如果未生效，需要重启电脑，重启后回到这里点「重新检测」。',
                                              'Drivers are installed. If they do not take effect, restart the computer, '
                                              'then come back and click "Check again".'))
        else:
            self._install_btn.setText(ui_text('一键安装', 'Install'))
        self._page_btn.setVisible(state == 'missing')

    def _on_primary(self):
        if self.overall() in ('ready', 'reboot'):
            self.accept()
            return
        self._message.setText('')
        self._progress.setValue(0)
        self._progress.show()
        self._worker = _InstallWorker(self)
        self._worker.progress.connect(self._on_progress)
        self._worker.finished_result.connect(self._on_finished)
        self._apply_statuses()
        self._worker.start()

    def _on_progress(self, stage, percent):
        self._progress.setValue(percent)
        if stage in STAGE_TEXT:
            self._message.setText(ui_text(*STAGE_TEXT[stage]))

    def _on_finished(self, result):
        self._worker = None
        self._progress.hide()
        self._statuses = result.get('status') or gamepad_assist.driver_status()
        outcome = result.get('result')
        if outcome == 'ready':
            self._message.setText(ui_text('安装完成，可以在「手柄设置」里设置映射了。',
                                          'Done. You can set up mappings in Gamepad Settings.'))
        elif outcome == 'reboot':
            self._message.setText('')
        elif outcome == 'cancelled':
            self._message.setText(ui_text('已取消授权，没有安装任何内容。', 'Permission was declined; nothing was installed.'))
        else:
            self._message.setText(ui_text('安装没有成功。可以点「官方下载页」手动安装，装好后点「重新检测」。',
                                          'Installation did not finish. Use "Official downloads" to install manually, '
                                          'then click "Check again".'))
        self._apply_statuses()
        self.status_changed.emit(self.overall())

    def _recheck(self):
        from core import gamepad_install
        gamepad_install.invalidate_status_cache()
        self._statuses = gamepad_assist.driver_status()
        self._message.setText('')
        self._apply_statuses()
        self.status_changed.emit(self.overall())

    def _open_pages(self):
        for key, value in self._statuses.items():
            if value == 'missing':
                gamepad_assist.open_official_page(key)

    def reject(self):
        if self._worker is not None:
            return            # an elevated installer is running; don't orphan it
        super().reject()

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
