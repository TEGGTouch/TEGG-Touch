"""
TEGG Touch - views/camera_addon_dialog.py
「下载摄像头辅助组件」: explain the add-on, download + verify + install it.

The download runs in a worker thread (core.addons.install): manifest from our OSS,
size + SHA256 check, archive path check, staged install. 「从文件安装」 installs a
zip the user already has (offline machines, or testing a package before it is
published) through the same checks except the manifest.
"""

from __future__ import annotations

from PyQt6.QtCore import QThread, Qt, pyqtSignal
from PyQt6.QtWidgets import (QDialog, QFileDialog, QFrame, QHBoxLayout, QLabel, QProgressBar,
                             QPushButton, QVBoxLayout)

from core import addons
from core.i18n import get_font
from views.button_editor_dialog import C_PM_BG
from views.gamepad_assist_setup_dialog import PRIMARY_BTN, SECONDARY_BTN
from views.key_remap_dialog import _make_font
from views.ui_components import AMBER_BG, RECESSED_BG, ui_text

ADDON_ID = 'video-assist'
STAGES = {
    'manifest': ('正在查询组件版本…', 'Checking the component version…'),
    'download': ('正在下载组件…', 'Downloading the component…'),
    'install': ('正在校验并安装…', 'Verifying and installing…'),
}


def _error_text(message: str) -> str:
    low = message.lower()
    if 'cancelled' in low:
        return ui_text('已取消下载。', 'Download cancelled.')
    if '404' in low or 'not found' in low:
        return ui_text('服务器上暂时还没有适合这个版本的组件，请稍后再试，或用「从文件安装」。',
                       'The server has no component for this version yet. Try later, or use Install from File.')
    if 'app too old' in low:
        return ui_text('这个组件需要更新版本的蛋挞，请先升级蛋挞。',
                       'This component needs a newer TEGG Touch; please update first.')
    if any(k in low for k in ('timed out', 'urlopen', 'connection', 'getaddrinfo', 'ssl')):
        return ui_text('网络连接失败，请检查网络后重试。', 'Network error; check your connection and try again.')
    return ui_text('安装失败：', 'Install failed: ') + message


class _InstallWorker(QThread):
    progress = pyqtSignal(str, int, int)
    finished_result = pyqtSignal(bool, str)

    def __init__(self, archive=None, parent=None, addon_id=ADDON_ID):
        super().__init__(parent)
        self._archive = archive
        self._addon_id = addon_id

    def run(self):
        try:
            if self._archive:
                self.progress.emit('install', 0, 0)
                addons.install_archive(self._addon_id, self._archive)
            else:
                addons.install(self._addon_id, progress=lambda s, d, t: self.progress.emit(s, d, t),
                               cancelled=self.isInterruptionRequested)
            self.finished_result.emit(True, '')
        except Exception as e:      # keep the dialog usable whatever happens
            self.finished_result.emit(False, str(e) or type(e).__name__)


class CameraAddonDialog(QDialog):
    installed = pyqtSignal()
    WIN_W, WIN_H = 720, 600
    ADDON = ADDON_ID
    INSTALLED_MB = 111
    # (zh, en) texts; subclasses (语音V2 模型包) replace them
    TEXT = {
        'title': ('下载摄像头辅助组件', 'Download the Camera Assist component'),
        'intro': ('摄像头辅助用摄像头看你的手：手势当按键、手当空气鼠标、手移动出 WASD。'
                  '识别手的组件比较大，没有放进安装包，需要时下载一次即可。',
                  'Camera Assist watches your hands: gestures as keys, the hand as an air mouse, '
                  'hand movement as WASD. The hand-recognition component is large, so it is '
                  'downloaded once when you need it.'),
        'name': ('手部识别组件（MediaPipe）', 'Hand recognition component (MediaPipe)'),
        'notes': (
            ('从蛋挞官方服务器下载，下载后核对文件大小和 SHA256，不一致就不安装。',
             'Downloaded from the official TEGG Touch server; size and SHA256 are checked before installing.'),
            ('识别全部在你的电脑上完成，画面不上传、不联网。组件自带的使用数据上报已被蛋挞拦截。',
             'Recognition runs entirely on your computer; nothing is uploaded. The usage reporting built '
             'into the component is blocked by TEGG Touch.'),
            ('装在蛋挞目录的 addons 文件夹里，升级蛋挞时保留。',
             'Installed in the addons folder next to TEGG Touch and kept across updates.'),
            ('组件包含 Google MediaPipe（Apache-2.0）和 NumPy（BSD），许可证文件随组件一起安装。',
             'Includes Google MediaPipe (Apache-2.0) and NumPy (BSD); their licences are installed with it.'),
        ),
        'guidance': ('① 下载组件 → ② 自动校验安装 → ③ 设置摄像头',
                     '1 Download → 2 Verified and installed → 3 Set up the camera'),
        'done': ('组件已安装，可以设置摄像头了。', 'Installed. You can set up the camera now.'),
    }

    def __init__(self, parent=None):
        super().__init__(parent)
        self._worker = None
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
                            | Qt.WindowType.Tool)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFixedSize(self.WIN_W, self.WIN_H)
        self._init_ui()
        from views.ui_components import finish_dialog
        finish_dialog(self, (self.WIN_W, self.WIN_H),
                      actions=[self._file_btn, self._cancel_btn, self._download_btn],
                      guidance=self.TEXT['guidance'])
        self._refresh()

    def _init_ui(self):
        fn = get_font()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        container = QFrame()
        container.setObjectName('camaddon_container')
        container.setStyleSheet(f"QFrame#camaddon_container {{ background: {C_PM_BG}; border-radius: 6px; border: 1px solid #444; }}")
        outer.addWidget(container)
        root = QVBoxLayout(container)
        root.setContentsMargins(20, 20, 20, 20)
        root.setSpacing(12)
        title_row = QHBoxLayout()
        title = QLabel(ui_text(*self.TEXT['title']))
        title.setFont(_make_font(fn, 18, bold=True))
        title.setStyleSheet('color: white; background: transparent;')
        title_row.addWidget(title)
        title_row.addStretch()
        close = QPushButton('✕')
        close.setFixedSize(40, 40)
        close.clicked.connect(self.reject)
        title_row.addWidget(close)
        root.addLayout(title_row)

        intro = QLabel(ui_text(*self.TEXT['intro']))
        intro.setWordWrap(True)
        intro.setFont(_make_font(fn, 14))
        intro.setStyleSheet('color: #DDD; background: transparent;')
        root.addWidget(intro)

        card = QFrame()
        card.setObjectName('camaddon_card')
        card.setStyleSheet(f'QFrame#camaddon_card {{ background: {RECESSED_BG}; border-radius: 6px; }}')
        row = QHBoxLayout(card)
        row.setContentsMargins(14, 12, 14, 12)
        text = QVBoxLayout()
        text.setSpacing(2)
        name = QLabel(ui_text(*self.TEXT['name']))
        name.setFont(_make_font(fn, 14, bold=True))
        name.setStyleSheet('color: white; background: transparent;')
        text.addWidget(name)
        size = QLabel(ui_text(f"下载约 {addons.REGISTRY[self.ADDON]['approx_mb']} MB，安装后约 {self.INSTALLED_MB} MB",
                              f"About {addons.REGISTRY[self.ADDON]['approx_mb']} MB download, {self.INSTALLED_MB} MB installed"))
        size.setFont(_make_font(fn, 12))
        size.setStyleSheet('color: #AAA; background: transparent;')
        text.addWidget(size)
        row.addLayout(text, 1)
        self._chip = QLabel('')
        self._chip.setFont(_make_font(fn, 13, bold=True))
        self._chip.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self._chip.setFixedWidth(160)
        row.addWidget(self._chip)
        root.addWidget(card)

        notes = QLabel('\n'.join('• ' + ui_text(zh, en) for zh, en in self.TEXT['notes']))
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
        self._message.setStyleSheet('color: #DDD; background: transparent;')
        root.addWidget(self._message)
        root.addStretch()

        self._file_btn = QPushButton(ui_text('从文件安装', 'Install from File'))
        self._file_btn.setToolTip(ui_text('已经有组件压缩包（例如在别的电脑下载的）时使用',
                                          'Use a component zip you already have'))
        self._file_btn.clicked.connect(self._install_from_file)
        self._cancel_btn = QPushButton(ui_text('取消', 'Cancel'))
        self._cancel_btn.clicked.connect(self.reject)
        self._download_btn = QPushButton(ui_text('下载并安装', 'Download and Install'))
        self._download_btn.clicked.connect(self._start)
        for button, style in ((self._file_btn, SECONDARY_BTN), (self._cancel_btn, SECONDARY_BTN),
                              (self._download_btn, PRIMARY_BTN)):
            button.setStyleSheet(style)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            root.addWidget(button)

    def _refresh(self):
        state = addons.status(self.ADDON)
        text, color = {
            'ready': (ui_text('已安装', 'Installed'), '#4ADE80'),
            'incompatible': (ui_text('需要更新', 'Needs update'), '#60A5FA'),
        }.get(state, (ui_text('未安装', 'Not installed'), '#F59E0B'))
        version = addons.installed_version(self.ADDON)
        if state == 'ready' and version:
            text += f'  {version}'
        self._chip.setText(text)
        self._chip.setStyleSheet(f'color: {color}; background: transparent;')

    def _busy(self, busy: bool):
        self._download_btn.setEnabled(not busy)
        self._file_btn.setEnabled(not busy)
        self._cancel_btn.setText(ui_text('停止', 'Stop') if busy else ui_text('取消', 'Cancel'))
        self._progress.setVisible(busy)

    def _start(self, archive=None):
        if self._worker is not None:
            return
        self._busy(True)
        self._progress.setRange(0, 0)
        self._message.setStyleSheet('color: #DDD; background: transparent;')
        self._message.setText(ui_text(*STAGES['manifest']))
        self._worker = _InstallWorker(archive or None, self, addon_id=self.ADDON)
        self._worker.progress.connect(self._on_progress)
        self._worker.finished_result.connect(self._on_finished)
        self._worker.start()

    def _install_from_file(self):
        path, _ = QFileDialog.getOpenFileName(self, ui_text('选择组件压缩包', 'Choose the component zip'),
                                              '', 'Zip (*.zip)')
        if path:
            self._start(path)

    def _on_progress(self, stage, done, total):
        if stage == 'download' and total:
            self._progress.setRange(0, 100)
            self._progress.setValue(int(done * 100 / total))
            self._message.setText(ui_text(*STAGES['download'])
                                  + f'  {done / 1048576:.1f} / {total / 1048576:.1f} MB')
        else:
            self._progress.setRange(0, 0)
            self._message.setText(ui_text(*STAGES.get(stage, STAGES['install'])))

    def _on_finished(self, ok, message):
        self._worker = None
        self._busy(False)
        self._refresh()
        if ok and addons.staged_version(self.ADDON):         # in use: the update applies after a restart
            self._message.setText(ui_text('组件正在使用，新版已下载好，重启蛋挞后自动换上。',
                                          'The component is in use; the new version applies after a restart.'))
        elif ok:
            self._message.setText(ui_text(*self.TEXT['done']))
            self.installed.emit()
            self.accept()
        else:
            self._message.setText(_error_text(message))
            self._message.setStyleSheet('color: #F87171; background: transparent;')

    def reject(self):
        if self._worker is not None:
            self._worker.requestInterruption()
            self._message.setText(ui_text('正在停止…', 'Stopping…'))
            return
        super().reject()


class Voice2AddonDialog(CameraAddonDialog):
    """「下载语音V2 模型包」: same verified download / install flow."""
    ADDON = 'voice-model'
    INSTALLED_MB = 145
    TEXT = {
        'title': ('下载语音V2 模组（含中文）', 'Download the Voice V2 module (with Chinese)'),
        'intro': ('语音V2 用一个中文识别模型听你的口令，还能对照你自己录的声音来认，口音、方言、'
                  '不是字的声音都能用。模型比较大，没有放进安装包，需要时下载一次即可。',
                  'Voice V2 listens with a speech model and can also compare with recordings of your own '
                  'voice, so any accent, dialect or sound works. The model is large, so it is downloaded once '
                  'when you need it.'),
        'name': ('语音V2 模组和中文识别模型（约 80 MB）', 'Voice V2 module and Chinese speech model (about 80 MB)'),
        'notes': (
            ('从蛋挞官方服务器下载，下载后核对文件大小和 SHA256，不一致就不安装。',
             'Downloaded from the official TEGG Touch server; size and SHA256 are checked before installing.'),
            ('识别全部在你的电脑上完成，游戏中的声音不上传。',
             'Recognition runs entirely on your computer; in-game audio is never uploaded.'),
            ('装在蛋挞目录的 addons 文件夹里，升级蛋挞时保留；可在 设置 → 驱动和组件 里卸载。',
             'Installed in the addons folder next to TEGG Touch, kept across updates; remove it in '
             'Settings → Drivers & Components.'),
            ('包含 k2-fsa 中文识别模型（Apache-2.0）、ONNX Runtime（MIT）、NumPy（BSD）等，许可证随组件安装。',
             'Includes the k2-fsa Chinese speech model (Apache-2.0), ONNX Runtime (MIT), NumPy (BSD) and '
             'more; licences are installed with it.'),
        ),
        'guidance': ('① 下载模型包 → ② 自动校验安装 → ③ 设置语音映射',
                     '1 Download → 2 Verified and installed → 3 Set up voice mapping'),
        'done': ('模型包已安装，可以设置语音映射了。', 'Installed. You can set up voice mapping now.'),
    }


class Voice2EnAddonDialog(CameraAddonDialog):
    """「下载语音V2 英文包」: English recording language (SenseVoice). Needs the 语音V2 模组 as well."""
    ADDON = 'voice-model-en'
    INSTALLED_MB = 232
    TEXT = {
        'title': ('下载语音V2 英文包', 'Download the Voice V2 English pack'),
        'intro': ('录音语言选英文时，语音V2 用这个英文识别模型听你的英文口令，同时对照你自己录的声音来认。'
                  '模型比较大，只有用英文时才需要下载一次。',
                  'With English as the recording language, Voice V2 listens with this English speech model and '
                  'also compares with your own recordings. It is large, so it is downloaded once, only for English.'),
        'name': ('英文识别模型（约 170 MB）', 'English speech model (about 170 MB)'),
        'notes': (
            ('从蛋挞官方服务器下载，下载后核对文件大小和 SHA256，不一致就不安装。',
             'Downloaded from the official TEGG Touch server; size and SHA256 are checked before installing.'),
            ('识别全部在你的电脑上完成，游戏中的声音不上传。',
             'Recognition runs entirely on your computer; in-game audio is never uploaded.'),
            ('装在蛋挞目录的 addons 文件夹里，升级蛋挞时保留；可在 设置 → 驱动和组件 里卸载。',
             'Installed in the addons folder next to TEGG Touch, kept across updates; remove it in '
             'Settings → Drivers & Components.'),
            ('包含 SenseVoice-Small 模型（FunASR，阿里巴巴；FunASR 模型开源协议），许可证随组件安装。',
             'Includes the SenseVoice-Small model (FunASR, Alibaba; FunASR model licence); the licence is '
             'installed with it.'),
        ),
        'guidance': ('① 下载英文包 → ② 自动校验安装 → ③ 录英文口令',
                     '1 Download → 2 Verified and installed → 3 Record English phrases'),
        'done': ('英文包已安装，可以录英文口令了。', 'Installed. You can record English phrases now.'),
    }
