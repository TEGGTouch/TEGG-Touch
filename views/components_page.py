"""
TEGG Touch - views/components_page.py
设置 → 「驱动和组件」: manage what is installed besides the built-in parts (design doc §13).

One card each: the app itself, the gamepad drivers (ViGEmBus + HidHide, always together)
and the Camera Assist recognition component. Each shows what it is for, the installed
and latest version, a status chip and the actions that make sense in that state.
Opening the page checks the network once (background); nothing downloads by itself.
First-time installs keep their explanation dialogs on the toolbar; this is where
updates, reinstalls and removals happen afterwards.
"""

from __future__ import annotations

import logging
import os
import threading
import webbrowser

from PyQt6 import sip
from PyQt6.QtCore import QObject, Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import (QFileDialog, QFrame, QHBoxLayout, QLabel, QProgressBar, QPushButton,
                             QVBoxLayout, QWidget)

from core import components
from core.i18n import get_font
from views.gamepad_assist_setup_dialog import PRIMARY_BTN, SECONDARY_BTN
from views.key_remap_dialog import _make_font
from views.ui_components import AMBER_BG, RECESSED_BG, ui_text

log = logging.getLogger(__name__)

STAGED_SAY = ('组件正在使用，新版已下载好。点「立即重启」完成更新（会先保存当前设置）。',
              'The component is in use; the new version is downloaded. Press Restart Now to finish the update.')


def addons_staged(addon_id):
    from core import addons
    return addons.staged_version(addon_id)


STATE_CHIP = {
    'installed': (('已安装', 'Installed'), '#4ADE80'),
    'missing': (('未安装', 'Not installed'), '#9CA3AF'),
    'update': (('有更新', 'Update available'), AMBER_BG),
    'reboot': (('待重启', 'Restart needed'), '#60A5FA'),
    'checking': (('检查中…', 'Checking…'), '#9CA3AF'),
}


# 后台任务用守护线程: 关掉设置或退出程序时还在联网也不会卡住或崩溃 (QThread 运行中被销毁会崩溃)。
# 结果通过 Qt 信号回到界面线程; 页面已关掉就直接丢弃。
_RUNNING = set()


class _Task(QObject):
    progress = pyqtSignal(str, int, int)
    done = pyqtSignal(object, str)          # result, error ('' when fine)

    def __init__(self, fn):
        super().__init__()
        self._fn = fn
        self.done.connect(lambda *_a: _RUNNING.discard(self))

    def start(self):
        _RUNNING.add(self)
        threading.Thread(target=self._work, name='tegg-components', daemon=True).start()

    def _emit(self, signal_name, *args):
        # 程序退出时 Qt 对象可能已被销毁, 后台线程这时才回来: 结果直接丢掉
        try:
            getattr(self, signal_name).emit(*args)
        except RuntimeError:
            log.debug('驱动和组件: 结果到达时对象已销毁')

    def _work(self):
        try:
            result = self._fn(lambda stage, a=0, b=0: self._emit('progress', str(stage), int(a or 0), int(b or 0)))
            self._emit('done', result, '')
        except Exception as e:      # keep the page usable whatever happens
            log.info('驱动和组件: %s: %s', type(e).__name__, e)
            self._emit('done', None, str(e) or type(e).__name__)


def manage_link(dialog):
    """First-install dialogs (toolbar): a link to 设置 → 驱动和组件, where updates, reinstalls and
    removals happen afterwards. Closes the dialog, then opens the page on its owner window."""
    link = QPushButton(ui_text('以后更新、重装或卸载：在「设置 → 驱动和组件」里管理 →',
                               'Update, reinstall or remove later: Settings → Components →'))
    link.setCursor(Qt.CursorShape.PointingHandCursor)
    link.setFont(_make_font(get_font(), 12))
    link.setStyleSheet(f'QPushButton {{ color: {AMBER_BG}; background: transparent; border: none; '
                       f'text-align: left; padding: 0; text-decoration: underline; }}')

    def go():
        owner = dialog.parent()
        dialog.reject()
        if owner is not None and hasattr(owner, '_open_hotkey_settings'):
            QTimer.singleShot(0, lambda: owner._open_hotkey_settings(components=True))
    link.clicked.connect(go)
    return link


class _Card(QFrame):
    def __init__(self, title, purpose, fn, parent=None):
        super().__init__(parent)
        self.setObjectName('compcard')
        self.setStyleSheet(f'QFrame#compcard {{ background: {RECESSED_BG}; border-radius: 8px; }}')
        outer = QVBoxLayout(self)
        outer.setContentsMargins(18, 14, 18, 14)
        outer.setSpacing(8)
        row = QHBoxLayout()
        row.setSpacing(16)
        text = QVBoxLayout()
        text.setSpacing(3)
        name = QLabel(title)
        name.setFont(_make_font(fn, 15, bold=True))
        name.setStyleSheet('color: white; background: transparent;')
        text.addWidget(name)
        what = QLabel(purpose)
        what.setWordWrap(True)
        what.setFont(_make_font(fn, 12))
        what.setStyleSheet('color: #AAA; background: transparent;')
        text.addWidget(what)
        self.version = QLabel('')
        self.version.setFont(_make_font(fn, 12))
        self.version.setStyleSheet('color: #DDD; background: transparent;')
        text.addWidget(self.version)
        self.link = QPushButton('')
        self.link.setFont(_make_font(fn, 12))
        self.link.setCursor(Qt.CursorShape.PointingHandCursor)
        self.link.setStyleSheet(f'QPushButton {{ color: {AMBER_BG}; background: transparent; border: none; '
                                f'text-align: left; padding: 0; text-decoration: underline; }}')
        self.link.hide()
        text.addWidget(self.link, 0, Qt.AlignmentFlag.AlignLeft)
        row.addLayout(text, 1)
        self.chip = QLabel('')
        self.chip.setFont(_make_font(fn, 13, bold=True))
        self.chip.setFixedWidth(110)
        self.chip.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        row.addWidget(self.chip)
        self.buttons = QHBoxLayout()
        self.buttons.setSpacing(8)
        row.addLayout(self.buttons)
        outer.addLayout(row)
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(6)
        self.progress.setStyleSheet(f'QProgressBar {{ background: #1A1A1A; border: none; border-radius: 3px; }} '
                                    f'QProgressBar::chunk {{ background: {AMBER_BG}; border-radius: 3px; }}')
        self.progress.hide()
        outer.addWidget(self.progress)
        self.message = QLabel('')
        self.message.setWordWrap(True)
        self.message.setFont(_make_font(fn, 12))
        self.message.setStyleSheet(f'color: {AMBER_BG}; background: transparent;')
        self.message.hide()
        outer.addWidget(self.message)

    def set_state(self, state):
        (text, color) = STATE_CHIP.get(state, STATE_CHIP['installed'])
        self.chip.setText(ui_text(*text))
        self.chip.setStyleSheet(f'color: {color}; background: transparent;')

    def set_buttons(self, buttons):
        while self.buttons.count():
            item = self.buttons.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        for label, slot, primary in buttons:
            button = QPushButton(label)
            button.setFixedHeight(36)
            button.setMinimumWidth(max(88, button.sizeHint().width() + 24))
            button.setStyleSheet(PRIMARY_BTN if primary else SECONDARY_BTN)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.clicked.connect(slot)
            self.buttons.addWidget(button)

    def set_link(self, text, slot):
        """A small text link under the version line (e.g. 从文件安装 for offline computers)."""
        try:
            self.link.clicked.disconnect()
        except TypeError:
            pass
        self.link.setVisible(bool(text))
        if text:
            self.link.setText(text)
            self.link.clicked.connect(slot)

    def say(self, text, error=False):
        self.message.setVisible(bool(text))
        self.message.setText(text)
        self.message.setStyleSheet(f'color: {"#F87171" if error else AMBER_BG}; background: transparent;')


class ComponentsPage(QWidget):
    """The 驱动和组件 page. `host` is the settings dialog (parent of popups)."""

    def __init__(self, host, parent=None):
        super().__init__(parent)
        self.host = host
        self._latest = {}            # component id -> latest version (from the network)
        self._release = None         # the newest app release (download URL, size, SHA256)
        self._busy = set()           # cards with a download / install running
        self._bg = set()             # cards whose add-on the 组件更新 window is updating (shown here too)
        self._checked = False
        fn = get_font()
        self.setStyleSheet('background: transparent;')
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(12)
        head = QHBoxLayout()
        head.setSpacing(12)
        title = QLabel(ui_text('驱动和组件', 'Drivers & components'))
        title.setFont(_make_font(fn, 18, bold=True))
        title.setStyleSheet('color: white; background: transparent;')
        head.addWidget(title)
        head.addStretch()
        # 「一键更新」: the app first (restart), then every add-on (core/addon_updates.py); drivers need admin, not included
        self._all_btn = QPushButton(ui_text('一键更新', 'Update all'))
        self._all_btn.setFixedHeight(36)
        self._all_btn.setMinimumWidth(120)
        self._all_btn.setStyleSheet(PRIMARY_BTN)
        self._all_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._all_btn.clicked.connect(self._update_all)
        self._all_btn.hide()
        head.addWidget(self._all_btn)
        lay.addLayout(head)
        self._all_line = QLabel('')
        self._all_line.setWordWrap(True)
        self._all_line.setFont(_make_font(fn, 13))
        self._all_line.setStyleSheet(f'color: {AMBER_BG}; background: transparent;')
        self._all_line.hide()
        intro = QLabel(ui_text('这里管理需要另外安装的驱动和组件：装好以后有新版本，从这里更新。打开本页时会检查一次新版本，不会自动下载。',
                               'Drivers and components installed separately. Update them here once they are '
                               'installed. Opening this page checks for new versions once; nothing downloads by itself.'))
        intro.setWordWrap(True)
        intro.setFont(_make_font(fn, 13))
        intro.setStyleSheet('color: #AAA; background: transparent;')
        lay.addWidget(intro)
        lay.addWidget(self._all_line)
        self._app = _Card(ui_text('蛋挞', 'TEGG Touch'), ui_text('程序本体。', 'The app itself.'), fn)
        self._drivers = {
            'vigem': _Card(ui_text('虚拟手柄驱动 ViGEmBus', 'Virtual controller driver ViGEmBus'),
                           ui_text('游戏收到的那个 Xbox 手柄，由蛋挞模拟。鼠标+语音里的手柄按键、手柄辅助输入、摄像头辅助的摇杆输出都要用。',
                                   'The Xbox controller the game receives, simulated by TEGG Touch. Used by gamepad keys, '
                                   'Gamepad Assist and the Camera Assist stick.'), fn),
            'hidhide': _Card(ui_text('手柄隐藏驱动 HidHide', 'Controller hiding driver HidHide'),
                             ui_text('运行时把真手柄对游戏藏起来，避免同一个操作被收到两次。只有手柄辅助输入要用。',
                                     'Hides the real controller from the game while running, so one action is not received twice. '
                                     'Only Gamepad Assist needs it.'), fn),
        }
        self._cam = _Card(ui_text('摄像头辅助识别组件', 'Camera Assist recognition component'),
                          ui_text('摄像头辅助要用（MediaPipe 和手势模型）。识别全部在本机完成，不联网。',
                                  'Used by Camera Assist (MediaPipe and the hand model). Runs entirely on this computer.'), fn)
        self._voice = _Card(ui_text('语音V2 模组（含中文）', 'Voice V2 module (with Chinese)'),
                            ui_text('「语音V2（推荐）」要用（运行库和中文识别模型）。识别全部在本机完成，游戏中的声音不上传。',
                                    'Used by Voice V2 (runtime and Chinese speech model). Runs entirely on this computer.'), fn)
        self._voice_en = _Card(ui_text('语音V2 英文包', 'Voice V2 English pack'),
                               ui_text('语音V2 的录音语言选英文时要用（SenseVoice 英文识别模型），需要先装语音V2 模组。',
                                       'Used when Voice V2 records in English (SenseVoice); needs the Voice V2 module.'), fn)
        self._skill = _Card(ui_text('AI 技能：蛋挞配置助手', 'AI skill: TEGG Touch setup'),
                            ui_text('教你的 AI 怎么用好蛋挞的 MCP 工具，和「AI 接入」里装给 AI 软件的是同一份。'
                                    '更新后，已经装进 AI 软件的会一起更新。',
                                    'Teaches your AI to use the TEGG Touch MCP tools well; the same copy AI connection installs. '
                                    'Updating also refreshes the copies already installed in your AI apps.'), fn)
        for card in (self._app, self._drivers['vigem'], self._drivers['hidhide'], self._cam, self._voice,
                     self._voice_en, self._skill):
            lay.addWidget(card)
        lay.addStretch()
        self.refresh()
        self._sync = QTimer(self)    # follow updates running in the 组件更新 window (it may be hidden)
        self._sync.setInterval(400)
        self._sync.timeout.connect(self._sync_background)
        self._sync.start()

    # ── helpers ──
    def _run(self, card, fn, done, progress=None):
        task = _Task(fn)
        if progress:
            task.progress.connect(lambda *a: progress(*a) if not sip.isdeleted(card) else None)

        def finished(result, error):
            if sip.isdeleted(self) or sip.isdeleted(card):     # 页面已经关掉: 结果丢掉
                return
            card.progress.hide()
            done(result, error)
        task.done.connect(finished)
        task.start()
        return task

    def showEvent(self, event):
        super().showEvent(event)
        if not self._checked:
            self._checked = True
            self.check_latest()

    # ── state ──
    def refresh(self):
        self._refresh_app()
        self._refresh_pad()
        self._refresh_cam()
        self._refresh_voice()
        self._refresh_addon(self._voice_en, components.VOICE_EN)
        self._refresh_skill()
        self._refresh_all()

    # ── 一键更新 ──
    def _updates(self):
        """[(component id, name, installed, latest)] the one-click update would install (app first)."""
        out = []
        latest = self._latest.get(components.APP)
        installed = components.app_info()['installed']
        if self._release is not None and latest not in (None, '?', 'none') and components._cmp(installed, latest) < 0:
            out.append((components.APP, ui_text('蛋挞', 'TEGG Touch'), installed, latest))
        from core import addon_updates, addons
        for addon_id in addon_updates.ORDER:
            latest = self._latest.get(addon_id)
            if latest in (None, '?', 'none'):
                continue
            current = addon_updates.installed_version(addon_id)
            if current and components._cmp(current, latest) < 0 and not addons.staged_version(addon_id):
                out.append((addon_id, ui_text(*addons.REGISTRY[addon_id]['name']), current, latest))
        return out

    def _refresh_all(self):
        if self._bg:                 # the 组件更新 window is at work: one button brings it back
            self._all_btn.setText(ui_text('查看更新进度', 'Show progress'))
            self._all_btn.setVisible(True)
            self._all_btn.setEnabled(True)
            self._all_line.setVisible(True)
            self._all_line.setText(ui_text('组件正在后台更新，进度显示在下面的卡片上。', 'Components are updating in the background; see the cards below.'))
            return
        self._all_btn.setText(ui_text('一键更新', 'Update all'))
        updates = self._updates()
        running = bool(self._busy) or getattr(self, '_all_running', False)
        self._all_btn.setVisible(bool(updates))
        self._all_btn.setEnabled(not running)
        self._all_line.setVisible(bool(updates))
        if updates:
            items = ui_text('、', ', ').join(f'{name} {old} → {new}' for _id, name, old, new in updates)
            note = ui_text('（先更新本体并重启，重启后自动接着更新组件）', ' (the app first; components follow after the restart)') \
                if updates[0][0] == components.APP and len(updates) > 1 else ''
            self._all_line.setText(ui_text('可更新：', 'Updates: ') + items + note)

    def _update_all(self):
        """App first: download + restart, the add-ons follow at the next start (addon_updates flag).
        No app update: the 组件更新 window updates every add-on one after another."""
        from core import addon_updates
        if self._bg:
            self._show_update_window()
            return
        updates = self._updates()
        if not updates:
            return
        if updates[0][0] == components.APP:
            if len(updates) > 1:
                addon_updates.request_after_restart()
            self._app_update(after_failure=addon_updates.cancel_after_restart)
            return
        self._all_running = True
        self._all_btn.setEnabled(False)
        self._all_line.setText(ui_text('正在准备组件更新…', 'Getting the component updates ready…'))

        def done(pending, error):
            self._all_running = False
            if error or not pending:
                self._all_line.setText(ui_text('暂时查不到组件更新，稍后再试。', 'Could not get the component updates; try again later.')
                                       if error else ui_text('组件都已是最新版。', 'All components are up to date.'))
                self.check_latest()
                return
            from views.addon_update_dialog import show_for
            dlg = show_for(pending, self.host, auto_start=True, on_restart=self._restart_now)
            dlg.updated.connect(lambda: (None if sip.isdeleted(self) else (self.check_latest(), self._notify_owner())))
            self.refresh()
        self._run(self._app, lambda _p: addon_updates.check(), done)

    def check_now(self):
        """关于蛋挞 → 检查更新 lands here: check local drivers / add-on again and ask the server."""
        self._checked = True
        try:
            from core import gamepad_install
            gamepad_install.invalidate_status_cache()
        except Exception:
            log.debug('driver cache reset failed', exc_info=True)
        for card in (self._app, self._cam, self._voice, self._voice_en, self._skill, *self._drivers.values()):
            if card not in self._busy:
                card.say('')
        self.check_latest()

    def check_latest(self):
        from core.update_checker import fetch_latest

        def app_done(release, error):
            if error:
                self._latest[components.APP] = '?'
            else:
                self._release = release
                self._latest[components.APP] = release.version
            self.refresh()

        def addon_done(result, error):
            if error:
                self._latest[components.VIDEO_ASSIST] = 'none' if '404' in error else '?'   # 404: 服务器上还没有
            else:
                self._latest[components.VIDEO_ASSIST] = result
            self.refresh()
        def voice_done(result, error):
            if error:
                self._latest[components.VOICE_MODEL] = 'none' if '404' in error else '?'
            else:
                self._latest[components.VOICE_MODEL] = result
            self.refresh()

        def voice_en_done(result, error):
            if error:
                self._latest[components.VOICE_EN] = 'none' if '404' in error else '?'
            else:
                self._latest[components.VOICE_EN] = result
            self.refresh()

        def skill_done(result, error):
            if error:
                self._latest[components.SKILL] = 'none' if '404' in error else '?'   # 404: 还没有发布过
            else:
                self._latest[components.SKILL] = result or 'none'                   # '': 需要更新的蛋挞
            self.refresh()
        self._latest.pop(components.APP, None)
        self._latest.pop(components.VIDEO_ASSIST, None)
        self._latest.pop(components.SKILL, None)
        self._latest.pop(components.VOICE_MODEL, None)
        self._latest.pop(components.VOICE_EN, None)
        self._run(self._app, lambda _p: fetch_latest(), app_done)
        self._run(self._voice, lambda _p: components.latest_addon_version(components.VOICE_MODEL), voice_done)
        self._run(self._voice_en, lambda _p: components.latest_addon_version(components.VOICE_EN), voice_en_done)
        self._run(self._cam, lambda _p: components.latest_addon_version(), addon_done)
        self._run(self._skill, lambda _p: components.latest_skill_version(), skill_done)
        self.refresh()

    def _refresh_app(self):
        info = components.app_info()
        latest = self._latest.get(components.APP)
        card = self._app
        line = ui_text(f'当前版本 {info["installed"]}', f'Version {info["installed"]}')
        if latest is None:
            state = 'checking'
        elif latest in ('?', 'none'):
            state, line = 'installed', line + ui_text(' · 暂时查不到最新版本', ' · could not check for updates')
        elif components._cmp(info['installed'], latest) < 0:
            state, line = 'update', line + ui_text(f' · 最新 {latest}', f' · latest {latest}')
        else:
            state, line = 'installed', line + ui_text(' · 已是最新', ' · up to date')
        card.version.setText(line)
        card.set_state(state)
        if self._app in self._busy:
            return
        if state == 'update':
            card.set_buttons([(ui_text('立即更新', 'Update now'), self._app_update, True)])
        else:
            card.set_buttons([(ui_text('检查更新', 'Check'), self.check_now, False)])

    def _refresh_pad(self):
        """ViGEmBus and HidHide each get their own card: one can be installed without the other."""
        info = components.gamepad_info()
        for d in info['drivers']:
            key, card = d['key'], self._drivers[d['key']]
            if d['present']:
                line = ui_text(f'当前版本 {d["installed"] or "未知"}', f'Version {d["installed"] or "unknown"}')
                if d['state'] == 'update':
                    line += ui_text(f' · 可更新到 {d["target"]}', f' · update to {d["target"]}')
            else:
                line = ui_text(f'未安装 · 内置版本 {d["target"]}', f'Not installed · bundled {d["target"]}')
            card.version.setText(line)
            card.set_state({'ok': 'installed'}.get(d['state'], d['state']))
            if card in self._busy:
                continue
            buttons = []
            if d['state'] in ('missing', 'update'):
                buttons.append((ui_text('安装' if d['state'] == 'missing' else '更新',
                                        'Install' if d['state'] == 'missing' else 'Update'),
                                lambda _=False, k=key: self._pad_install(k), True))
            buttons.append((ui_text('重新检测', 'Check again'), lambda _=False, k=key: self._pad_recheck(k), False))
            if d['present']:
                buttons.append((ui_text('卸载说明', 'How to remove'), lambda _=False, k=key: self._pad_uninstall_help(k), False))
            card.set_buttons(buttons)

    def _refresh_cam(self):
        self._refresh_addon(self._cam, components.VIDEO_ASSIST)

    def _refresh_voice(self):
        self._refresh_addon(self._voice, components.VOICE_MODEL)

    def _refresh_addon(self, card, addon_id):
        latest = self._latest.get(addon_id)
        info = components.addon_info(latest if latest not in (None, '?', 'none') else None, addon_id)
        if info['installed']:
            line = ui_text(f'已装 {info["installed"]}', f'Installed {info["installed"]}')
            if info['dev']:
                line += ui_text('（开发版，来自 .addons-dev，不检查更新）', ' (development copy, not updated)')
        else:
            line = ui_text(f'未安装 · 下载约 {info["approx_mb"]} MB', f'Not installed · about {info["approx_mb"]} MB')
        if latest == 'none':
            line += ui_text(' · 服务器上还没有这个组件', ' · not on the server yet')
        elif latest == '?':
            line += ui_text(' · 暂时查不到最新版本', ' · could not check the server')
        elif latest:
            line += ui_text(f' · 最新 {latest}', f' · latest {latest}')
        staged = addons_staged(addon_id)
        if staged:
            line += ui_text(f' · 新版 {staged} 已下载，重启蛋挞后生效', f' · {staged} downloaded, applies after a restart')
        card.version.setText(line)
        state = info['state'] if latest is not None or info['state'] == 'missing' else 'checking'
        if info['dev'] and state in ('update', 'checking'):
            state = 'installed'         # a download goes to addons/, which .addons-dev shadows: never offer one
        card.set_state('reboot' if staged else state)
        if card in self._busy or card in self._bg:
            return
        if staged:                                      # nothing to guess: one button finishes the update
            card.set_buttons([(ui_text('立即重启', 'Restart Now'), lambda _=False: self._restart_now(), True)])
            card.set_link('', None)
            return
        buttons = []
        install = lambda _=False, a=addon_id: self._addon_install(a)          # noqa: E731
        if info['state'] == 'missing' and latest != 'none':
            buttons.append((ui_text('下载安装', 'Download'), install, True))
        elif info['state'] == 'update' and not info['dev']:
            buttons.append((ui_text('更新', 'Update'), install, True))
        if info['installed'] and not info['dev']:
            buttons.append((ui_text('卸载', 'Uninstall'), lambda _=False, a=addon_id: self._addon_uninstall(a), False))
        card.set_buttons(buttons)
        card.set_link(ui_text('没有网络？从文件安装', 'Offline? Install from a file'),
                      lambda _=False, a=addon_id: self._addon_from_file(a))

    def _refresh_skill(self):
        latest = self._latest.get(components.SKILL)
        info = components.skill_info(latest if latest not in (None, '?', 'none') else None)
        card = self._skill
        line = ui_text(f'当前版本 {info["installed"] or "未知"}', f'Version {info["installed"] or "unknown"}')
        if info['origin'] == 'downloaded':
            line += ui_text('（已从服务器更新）', ' (updated from the server)')
        if latest == '?':
            line += ui_text(' · 暂时查不到最新版本', ' · could not check the server')
        elif info['state'] == 'update':
            line += ui_text(f' · 最新 {latest}', f' · latest {latest}')
        elif latest is not None:
            line += ui_text(' · 已是最新', ' · up to date')
        card.version.setText(line)
        card.set_state(info['state'] if latest is not None else 'checking')
        if card in self._busy or card in self._bg:
            return
        card.set_buttons([(ui_text('更新', 'Update'), self._skill_update, True)] if info['state'] == 'update' else [])
        card.set_link(ui_text('在「AI 接入」里装给 AI 软件 →', 'Install it for your AI apps in AI connection →'),
                      lambda: self.host.open_page('ai') if hasattr(self.host, 'open_page') else None)

    def _skill_update(self):
        """Download the newer skill, then refresh the copies already installed in AI apps."""
        from core import addon_updates, addons, mcp_skills
        card = self._skill
        if not addon_updates.claim(components.SKILL):
            self._show_update_window()
            return
        self._busy.add(card)
        card.set_buttons([])
        card.progress.setRange(0, 0)
        card.progress.show()
        card.say(ui_text('正在下载…', 'Downloading…'))

        def work(report):
            result = addons.install(components.SKILL, progress=report)
            result['synced'] = mcp_skills.refresh_installed()
            return result

        def done(result, error):
            addon_updates.release(components.SKILL)
            self._busy.discard(card)
            if error:
                from views.camera_addon_dialog import _error_text
                card.say(_error_text(error), error=True)
            elif result['synced']:
                names = '、'.join(result['synced'])
                card.say(ui_text(f'已更新到 {result["version"]}，并同步到：{names}。重新打开 AI 软件后生效。',
                                 f'Updated to {result["version"]} and refreshed in: {names}. Reopen the AI app to use it.'))
            else:
                card.say(ui_text(f'已更新到 {result["version"]}。还没有装进 AI 软件：可以在「AI 接入」里安装。',
                                 f'Updated to {result["version"]}. Not installed in any AI app yet; see AI connection.'))
            self.refresh()
            ai_page = getattr(self.host, '_ai_page', None)
            if ai_page is not None and hasattr(ai_page, 'refresh'):
                ai_page.refresh()
        self._run(card, work, done)

    # ── updates running in the 组件更新 window ──
    def _addon_cards(self):
        return {components.VOICE_MODEL: self._voice, components.VOICE_EN: self._voice_en,
                components.VIDEO_ASSIST: self._cam, components.SKILL: self._skill}

    def _sync_background(self):
        """Show on each card what the 组件更新 window is doing (it may be hidden); refresh when it is done."""
        if not self.isVisible():
            return
        from core import addon_updates
        changed = False
        for addon_id, card in self._addon_cards().items():
            if card in self._busy:                       # this page's own download
                continue
            prog = addon_updates.progress(addon_id)
            if prog is None:
                if card in self._bg:
                    self._bg.discard(card)
                    card.progress.hide()
                    card.say('')
                    changed = True
                continue
            if card not in self._bg:
                self._bg.add(card)
                card.set_buttons([(ui_text('查看更新窗口', 'Show update window'), self._show_update_window, False),
                                  (ui_text('取消', 'Cancel'), lambda _=False, a=addon_id: addon_updates.request_cancel(a), False)])
                card.set_link('', None)
                changed = True
            done, total = prog
            card.progress.show()
            if total:
                card.progress.setRange(0, total)
                card.progress.setValue(done)
                card.say(ui_text(f'「组件更新」窗口正在后台更新：{done / 1048576:.1f} / {total / 1048576:.1f} MB',
                                 f'Updating in the Component updates window: {done / 1048576:.1f} / {total / 1048576:.1f} MB'))
            else:
                card.progress.setRange(0, 0)
                card.say(ui_text('「组件更新」窗口正在后台更新…', 'Updating in the Component updates window…'))
        if changed:
            if not self._bg:
                self.check_latest()                      # finished: show the new versions
                self._notify_owner()
            self._refresh_all()

    def _show_update_window(self, _checked=False):
        from views.addon_update_dialog import bring_back
        if not bring_back():
            self.refresh()

    # ── app ──
    def _app_update(self, _checked=False, after_failure=None):
        """Download the new version with progress in the card, then restart TEGG Touch to install it.
        `after_failure`: called when it does not get to the restart (一键更新 drops its add-on flag)."""
        failed = after_failure or (lambda: None)
        import tempfile
        from core import telemetry
        from core.update_installer import UpdateError, apply_update, begin_update, download_release, end_update
        from core.update_manifest import package_name
        release = self._release
        if release is None:
            failed()
            self.check_now()
            return
        card = self._app
        if not begin_update():
            failed()
            card.say(ui_text('更新窗口里已经在下载新版本了，请稍候。', 'The update window is already downloading the new version.'))
            return
        self._busy.add(card)
        card.set_buttons([])
        card.progress.setRange(0, 100)
        card.progress.setValue(0)
        card.progress.show()
        card.say(ui_text('正在下载新版本…', 'Downloading the new version…'))

        def progress(_stage, done_bytes, total):
            if total:
                card.progress.setValue(int(done_bytes * 100 / total))
                card.say(ui_text(f'正在下载 {release.version}… {done_bytes / 1048576:.1f} / {total / 1048576:.1f} MB',
                                 f'Downloading {release.version}… {done_bytes / 1048576:.1f} / {total / 1048576:.1f} MB'))

        def work(report):
            folder = tempfile.mkdtemp(prefix='teggtouch-update-')
            return download_release(release, os.path.join(folder, package_name(release.version)),
                                    lambda done_bytes, total: report('download', done_bytes, total))

        def done(zip_path, error):
            self._busy.discard(card)
            if error:
                end_update()
                failed()
                telemetry.track('update', id='app', action='download', result='error')
                card.say(ui_text('下载失败：', 'Download failed: ') + error, error=True)
                self.refresh()
                return
            card.say(ui_text('下载完成，正在重启蛋挞完成更新…', 'Downloaded. Restarting TEGG Touch to finish the update…'))
            try:
                telemetry.track('update', id='app', action='apply', result='started', target=release.version)
                apply_update(zip_path)
            except UpdateError as e:
                end_update()
                failed()
                card.say(str(e), error=True)
                self.refresh()
            except Exception as e:
                end_update()
                failed()
                telemetry.track('update', id='app', action='apply', result='error', code=type(e).__name__)
                card.say(ui_text('无法启动更新：', 'Could not start the update: ') + str(e), error=True)
                self.refresh()
        self._run(card, work, done, progress)

    # ── gamepad drivers ──
    def _pad_install(self, key):
        from core import gamepad_assist
        from views.gamepad_assist_setup_dialog import STAGE_TEXT
        card = self._drivers[key]
        self._busy.add(card)
        card.set_buttons([])
        card.progress.setRange(0, 100)
        card.progress.setValue(0)
        card.progress.show()
        card.say(ui_text('需要一次管理员授权，请在系统弹出的窗口里点「是」。安装过程无需操作。',
                         'One administrator prompt: click Yes. Nothing else to do.'))

        def progress(stage, percent, _total):
            card.progress.setValue(int(percent))
            if stage in STAGE_TEXT:
                card.say(ui_text(*STAGE_TEXT[stage]))

        def done(result, error):
            self._busy.discard(card)
            if error:
                card.say(ui_text('安装失败：', 'Install failed: ') + error, error=True)
            else:
                outcome = (result or {}).get('result')
                card.say({'ready': ui_text('驱动已就绪。', 'The driver is ready.'),
                          'reboot': ui_text('装好了。如果未生效，需要重启电脑。', 'Installed. If it does not take effect, restart the computer.'),
                          'cancelled': ui_text('已取消授权。', 'Cancelled.')}.get(
                    outcome, ui_text('安装没有成功，可以重试或到官网手动安装。', 'Install did not succeed; try again.')),
                         error=outcome not in ('ready', 'reboot'))
            self.refresh()
        self._run(card, lambda report: gamepad_assist.install([key], progress=lambda stage, pct: report(stage, pct, 100)),
                  done, progress)

    def _pad_recheck(self, key):
        from core import gamepad_install
        gamepad_install.invalidate_status_cache()
        self.refresh()
        self._drivers[key].say(ui_text('已重新检测。', 'Checked again.'))

    def _pad_uninstall_help(self, key):
        from core import gamepad_assist
        name = gamepad_assist.DRIVERS[key]['name']
        self._drivers[key].say(ui_text(f'{name} 要在 Windows「设置 → 应用 → 已安装的应用」里卸载，已为你打开。',
                                       f'Remove {name} in Windows Settings → Apps → Installed apps. Opened for you.'))
        webbrowser.open('ms-settings:appsfeatures')

    # ── camera add-on ──
    def _addon_card(self, addon_id):
        return {components.VOICE_MODEL: self._voice, components.VOICE_EN: self._voice_en}.get(addon_id, self._cam)

    def _notify_owner(self):
        owner = self.host.parent()
        for name in ('_refresh_camera_assist_state', '_refresh_voice_state'):
            if owner is not None and hasattr(owner, name):
                getattr(owner, name)()

    def _cam_install(self, archive=None):
        self._addon_install(components.VIDEO_ASSIST, archive)

    def _addon_install(self, addon_id, archive=None):
        from core import addon_updates, addons
        card = self._addon_card(addon_id)
        if not addon_updates.claim(addon_id):
            self._show_update_window()
            return
        self._busy.add(card)
        card.set_buttons([] if archive else
                         [(ui_text('取消', 'Cancel'), lambda _=False, a=addon_id: addon_updates.request_cancel(a), False)])
        card.set_link('', None)
        card.progress.setRange(0, 0)
        card.progress.show()
        card.say(ui_text('正在下载…' if not archive else '正在校验并安装…', 'Downloading…' if not archive else 'Installing…'))

        def progress(stage, done_bytes, total):
            if stage == 'download' and total:
                card.progress.setRange(0, 100)
                card.progress.setValue(int(done_bytes * 100 / total))
                card.say(ui_text(f'正在下载… {done_bytes / 1048576:.1f} / {total / 1048576:.1f} MB',
                                 f'Downloading… {done_bytes / 1048576:.1f} / {total / 1048576:.1f} MB'))
            elif stage == 'install':
                card.progress.setRange(0, 0)
                card.say(ui_text('正在校验并安装…', 'Verifying and installing…'))

        def work(report):
            if archive:
                addons.install_archive(addon_id, archive)
                return None
            return addons.install(addon_id, progress=report, cancelled=lambda: addon_updates.cancel_requested(addon_id))

        def done(result, error):
            addon_updates.release(addon_id)
            self._busy.discard(card)
            if error:
                from views.camera_addon_dialog import _error_text
                card.say(_error_text(error), error=True)
            elif addons.staged_version(addon_id):
                card.say(ui_text(*STAGED_SAY))                  # in use: swapped in at the next start
            else:
                card.say(ui_text('已安装。', 'Installed.'))
            self.refresh()
            self._notify_owner()
        self._run(card, work, done, progress)

    def _restart_now(self):
        """「立即重启」: the settings window's restart (same as after a language change; saves first)."""
        signal = getattr(self.host, 'restart_requested', None)
        if signal is not None:
            signal.emit()
            return
        owner = self.host.parent()
        if owner is not None and hasattr(owner, '_restart_app'):
            owner._restart_app()

    def _cam_from_file(self):
        self._addon_from_file(components.VIDEO_ASSIST)

    def _addon_from_file(self, addon_id):
        path, _ = QFileDialog.getOpenFileName(self, ui_text('选择组件压缩包', 'Choose the component zip'), '', 'Zip (*.zip)')
        if path:
            self._addon_install(addon_id, path)

    def _cam_uninstall(self):
        self._addon_uninstall(components.VIDEO_ASSIST)

    def _addon_uninstall(self, addon_id):
        from core import addons
        card = self._addon_card(addon_id)
        try:
            result = addons.uninstall(addon_id)
        except OSError as e:
            card.say(ui_text(f'卸载失败：{e}', f'Could not remove: {e}'), error=True)
            return
        card.say({'pending': ui_text('组件正在使用，下次启动蛋挞时删除。', 'In use; it will be removed next time TEGG Touch starts.'),
                  'removed': ui_text('已卸载。', 'Removed.')}.get(result, ''))
        self.refresh()
        self._notify_owner()
