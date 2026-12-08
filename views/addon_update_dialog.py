"""
TEGG Touch - views/addon_update_dialog.py
「组件更新」 window: the add-on counterpart of the app's update window (views/update_dialog.py, same look).

Lists every add-on with a newer version (core/addon_updates.Pending): name, old → new, notes, and
「需要更新」 when this app needs it. 「全部更新」 updates them one after another in a background thread
(download, SHA256, install; an add-on in use is staged and the window then offers 「立即重启」).
auto_start=True starts at once: after an app update and from 「一键更新」 the player already said yes.
Closing the window while it works only hides it; the updates go on and apply as usual.
"""

from __future__ import annotations

import logging
import threading

from PyQt6.QtCore import QObject, Qt, pyqtSignal
from PyQt6.QtWidgets import (QApplication, QDialog, QFrame, QHBoxLayout, QLabel, QProgressBar, QPushButton,
                             QVBoxLayout)

from core import addon_updates, addons
from core.constants import C_CYBER, C_CYBER_H, C_GRAY, C_PM_BG
from core.i18n import get_font
from views.edit_toolbar import C_CLOSE, C_CLOSE_H, _detect_icon_font, _make_font
from views.ui_components import AMBER_BG, ui_text

log = logging.getLogger(__name__)

_WAIT, _RUN, _DONE, _STAGED, _FAILED, _SKIPPED, _CANCELLED = 'wait', 'run', 'done', 'staged', 'failed', 'skipped', 'cancelled'


class _Worker(QObject):
    """Updates the list in order in a daemon thread (quitting the app never waits for it)."""
    progress = pyqtSignal(str, int, int)            # addon id, done bytes, total bytes
    item_done = pyqtSignal(str, str, object)        # addon id, state, result dict or error text
    finished = pyqtSignal()

    def __init__(self, pending, should_stop=lambda: False):
        super().__init__()
        self._pending = list(pending)
        self._stop = should_stop                 # 「取消下载」: the running download stops, the rest are skipped

    def start(self):
        threading.Thread(target=self._work, name='tegg-addon-updates', daemon=True).start()

    def _emit(self, name, *args):
        if name == 'progress':
            addon_updates.set_progress(*args)        # 驱动和组件 shows the same progress
        try:
            getattr(self, name).emit(*args)
        except RuntimeError:                         # window already gone (app quitting)
            pass

    def _work(self):
        for p in self._pending:
            if self._stop():
                self._emit('item_done', p.addon_id, _CANCELLED, '')
                continue
            if not addon_updates.claim(p.addon_id):
                self._emit('item_done', p.addon_id, _SKIPPED, '')
                continue
            try:
                self._emit('progress', p.addon_id, 0, 0)
                result = addon_updates.update_one(
                    p.addon_id, lambda stage, done, total, a=p.addon_id: self._emit('progress', a, int(done or 0), int(total or 0))
                    if stage == 'download' else None, cancelled=self._stop)
                self._emit('item_done', p.addon_id, _STAGED if result.get('staged') else _DONE, result)
            except Exception as e:  # noqa: BLE001 - one failure must not stop the others
                text = str(e) or type(e).__name__
                cancelled = isinstance(e, addons.AddonError) and text == 'cancelled'      # addons.download
                log.info('组件更新%s: %s: %s', '已取消' if cancelled else '失败', p.addon_id, text)
                self._emit('item_done', p.addon_id, _CANCELLED if cancelled else _FAILED, text)
            finally:
                addon_updates.release(p.addon_id)
        self._emit('finished')


class _Row(QFrame):
    def __init__(self, pending, fn):
        super().__init__()
        self.pending = pending
        self.setObjectName('addon_row')
        self.setStyleSheet(f'QFrame#addon_row {{ background: {C_GRAY}; border-radius: 6px; }}')
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 10, 14, 10)
        lay.setSpacing(4)
        head = QHBoxLayout()
        head.setSpacing(10)
        name = QLabel(ui_text(*pending.name))
        name.setFont(_make_font(fn, 14, bold=True))
        name.setStyleSheet('color: #FFF; background: transparent;')
        head.addWidget(name)
        ver = QLabel(f'{pending.installed}  →  {pending.release.version}')
        ver.setFont(_make_font(fn, 13))
        ver.setStyleSheet(f'color: {AMBER_BG}; background: transparent;')
        head.addWidget(ver)
        if pending.required:
            tag = QLabel(ui_text('需要更新', 'Required'))
            tag.setFont(_make_font(fn, 11, bold=True))
            tag.setStyleSheet(f'color: #000; background: {AMBER_BG}; border-radius: 3px; padding: 1px 8px;')
            head.addWidget(tag)
        head.addStretch()
        lay.addLayout(head)
        notes = pending.release.notes.strip()
        if pending.required and not notes:
            notes = ui_text('这个版本的蛋挞需要新版组件才能正常使用。', 'This version of TEGG Touch needs the new component.')
        if notes:
            text = QLabel(notes[:400])
            text.setTextFormat(Qt.TextFormat.PlainText)
            text.setWordWrap(True)
            text.setFont(_make_font(fn, 12))
            text.setStyleSheet('color: #BBB; background: transparent;')
            lay.addWidget(text)
        self.bar = QProgressBar()
        self.bar.setFixedHeight(6)
        self.bar.setTextVisible(False)
        self.bar.setStyleSheet(f'QProgressBar {{ background: #1F1F1F; border: none; border-radius: 3px; }} '
                               f'QProgressBar::chunk {{ background: {AMBER_BG}; border-radius: 3px; }}')
        self.bar.hide()
        lay.addWidget(self.bar)
        self.state = QLabel(ui_text('等待', 'Waiting'))
        self.state.setFont(_make_font(fn, 12))
        self.state.setStyleSheet('color: #999; background: transparent;')
        lay.addWidget(self.state)

    def say(self, text, color='#999'):
        self.state.setText(text)
        self.state.setStyleSheet(f'color: {color}; background: transparent;')


class AddonUpdateDialog(QDialog):
    """`on_restart`: how 「立即重启」 restarts (overlay window or settings dialog); `updated` fires when done."""
    updated = pyqtSignal()

    def __init__(self, pending, parent=None, auto_start=False, on_restart=None):
        super().__init__(parent)
        self._pending = list(pending)
        self._on_restart = on_restart
        self._running = False
        self._finished = False
        self._staged = False
        self._failed = []
        self._retry = []                 # cancelled or failed: 「重新下载」 starts them again
        self._stop_requested = False
        self._worker = None
        self._drag_pos = None
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self._init_ui()
        from views.ui_components import finish_dialog
        finish_dialog(self, (620, 220 + 104 * len(self._pending)), actions=[self._cancel_btn, self._later_btn, self._main_btn],
                      columns=False, guidance=None)
        self._center_on_screen()
        if auto_start:
            self._start()

    # ── UI ──
    def _init_ui(self):
        fn = get_font()
        _detect_icon_font()
        from views.edit_toolbar import _ICON_FONT
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        container = QFrame()
        container.setObjectName('addon_update_container')
        container.setStyleSheet(f'QFrame#addon_update_container {{ background: {C_PM_BG}; border-radius: 6px; '
                                f'border: 1px solid #444; }} QLabel {{ color: #CCC; }}')
        outer.addWidget(container)
        layout = QVBoxLayout(container)
        layout.setContentsMargins(28, 20, 28, 24)
        layout.setSpacing(12)
        header = QHBoxLayout()
        title = QLabel(ui_text('组件更新', 'Component updates'))
        title.setStyleSheet(f"color: #FFF; font-size: 22px; font-weight: bold; font-family: '{fn}';")
        header.addWidget(title)
        header.addStretch()
        close = QPushButton()
        close.setFixedSize(40, 40)
        close.setCursor(Qt.CursorShape.PointingHandCursor)
        if _ICON_FONT:
            close.setText('')
            close.setFont(_make_font(_ICON_FONT, 18))
        else:
            close.setText('✕')
            close.setFont(_make_font(fn, 16, bold=True))
        close.setStyleSheet(f'QPushButton {{ background: {C_CLOSE}; color: #FFF; border: none; border-radius: 6px; }} '
                            f'QPushButton:hover {{ background: {C_CLOSE_H}; }}')
        close.clicked.connect(self.close)
        header.addWidget(close)
        layout.addLayout(header)
        self._intro = QLabel(ui_text('这些组件有新版本。组件和程序本体分开更新，更新时会校验文件，不影响你的设置和方案。',
                                     'These components have new versions. Components update separately from the app; '
                                     'files are verified and your settings and profiles stay as they are.'))
        self._intro.setWordWrap(True)
        self._intro.setMinimumHeight(44)              # room for two lines (the finished texts are longer)
        self._intro.setStyleSheet(f"color: #AAA; font-size: 13px; font-family: '{fn}';")
        layout.addWidget(self._intro)
        self._rows = {}
        for p in self._pending:
            row = _Row(p, fn)
            self._rows[p.addon_id] = row
            layout.addWidget(row)
        layout.addStretch()
        btns = QHBoxLayout()
        btns.setSpacing(14)
        self._cancel_btn = QPushButton(ui_text('取消下载', 'Cancel download'))
        self._cancel_btn.setFixedHeight(44)
        self._cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._cancel_btn.setStyleSheet(f'QPushButton {{ background: {C_GRAY}; color: #F87171; border: none; border-radius: 6px; '
                                       f'padding: 0 22px; font-size: 16px; }} QPushButton:hover {{ background: #505050; }} '
                                       f'QPushButton:disabled {{ color: #888; }}')
        self._cancel_btn.clicked.connect(self._on_cancel)
        self._cancel_btn.hide()
        btns.addWidget(self._cancel_btn)
        self._later_btn = QPushButton(ui_text('以后再说', 'Later'))
        self._later_btn.setFixedHeight(44)
        self._later_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._later_btn.setStyleSheet(f'QPushButton {{ background: {C_GRAY}; color: #CCC; border: none; border-radius: 6px; '
                                      f'padding: 0 28px; font-size: 16px; }} QPushButton:hover {{ background: #505050; }}')
        self._later_btn.clicked.connect(self._on_later)
        btns.addWidget(self._later_btn)
        self._main_btn = QPushButton(ui_text('全部更新', 'Update all'))
        self._main_btn.setFixedHeight(44)
        self._main_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._main_btn.setStyleSheet(f'QPushButton {{ background: {C_CYBER}; color: #FFF; border: none; border-radius: 6px; '
                                     f'padding: 0 28px; font-size: 16px; font-weight: bold; }} '
                                     f'QPushButton:hover {{ background: {C_CYBER_H}; }} '
                                     f'QPushButton:disabled {{ background: #3A3A3A; color: #888; }}')
        self._main_btn.clicked.connect(self._on_main)
        btns.addWidget(self._main_btn, 1)
        layout.addLayout(btns)

    # ── flow ──
    def _on_main(self):
        if self._finished:
            if self._retry:
                self._start([p for p in self._pending if p.addon_id in self._retry])
            elif self._staged:
                self._restart()
            else:
                self.close()
            return
        self._start()

    def _start(self, items=None):
        if self._running:
            return
        items = list(items or self._pending)
        self._items = items
        self._running = True
        self._finished = False
        self._stop_requested = False
        self._failed = []
        self._retry = []
        for p in items:
            row = self._rows[p.addon_id]
            row.say(ui_text('等待', 'Waiting'))
            row.setToolTip('')
        self._main_btn.setEnabled(False)
        self._main_btn.setText(ui_text('正在更新…', 'Updating…'))
        self._later_btn.setText(ui_text('后台继续', 'Keep going in background'))
        self._cancel_btn.setEnabled(True)
        self._cancel_btn.setText(ui_text('取消下载', 'Cancel download'))
        self._cancel_btn.show()
        self._worker = _Worker(items, lambda: self._stop_requested)
        self._worker.progress.connect(self._on_progress)
        self._worker.item_done.connect(self._on_item_done)
        self._worker.finished.connect(self._on_finished)
        self._worker.start()

    def _on_progress(self, addon_id, done, total):
        row = self._rows.get(addon_id)
        if row is None:
            return
        row.bar.show()
        if total:
            row.bar.setRange(0, total)
            row.bar.setValue(done)
            row.say(ui_text(f'下载中 {done / 1048576:.1f} / {total / 1048576:.1f} MB',
                            f'Downloading {done / 1048576:.1f} / {total / 1048576:.1f} MB'), '#DDD')
        else:
            row.bar.setRange(0, 0)
            row.say(ui_text('准备中…', 'Preparing…'), '#DDD')

    def _on_later(self):
        if self._finished and self._retry and self._staged:     # 「重新下载」 is the main button: restart here
            self._restart()
        else:
            self.close()

    def _on_cancel(self):
        """Stop now: the running download is dropped, the rest skipped; 「重新下载」 starts them again."""
        self._stop_requested = True
        for p in getattr(self, '_items', self._pending):
            addon_updates.request_cancel(p.addon_id)
        self._cancel_btn.setEnabled(False)
        self._cancel_btn.setText(ui_text('正在取消…', 'Cancelling…'))

    def _on_item_done(self, addon_id, state, result):
        row = self._rows.get(addon_id)
        if row is None:
            return
        row.bar.hide()
        if state == _CANCELLED:
            self._retry.append(addon_id)
            row.say(ui_text('已取消', 'Cancelled'), '#999')
            return
        if state == _DONE:
            row.say(ui_text('已更新', 'Updated'), '#4ADE80')
        elif state == _STAGED:
            self._staged = True
            row.say(ui_text('已下载，重启后生效', 'Downloaded · restart to apply'), '#60A5FA')
        elif state == _SKIPPED:
            row.say(ui_text('正在别处更新', 'Already updating elsewhere'), '#999')
        else:
            from views.camera_addon_dialog import _error_text
            self._failed.append(addon_id)
            self._retry.append(addon_id)
            row.say(ui_text('失败', 'Failed'), '#F87171')
            row.setToolTip(_error_text(result))

    def _on_finished(self):
        self._running = False
        self._finished = True
        failed = self._failed
        self._main_btn.setEnabled(True)
        self._cancel_btn.hide()
        if self._retry:                              # cancelled / failed: offer to start them again
            self._main_btn.setText(ui_text('重新下载', 'Download again'))
            if failed:
                text = ui_text('部分组件没有更新成功（鼠标停在「失败」上看原因）。点「重新下载」再试一次。',
                               'Some components did not update (hover Failed for the reason). Press Download again to retry.')
            else:
                text = ui_text('已取消下载。点「重新下载」重新开始（比如关掉 VPN 或换了网络之后）。',
                               'Download cancelled. Press Download again to start over (e.g. after switching networks).')
            if self._staged:
                text += ui_text('已下载好的组件重启蛋挞后生效。', ' Downloaded components apply after a restart.')
            self._intro.setText(text)
        elif self._staged:
            self._main_btn.setText(ui_text('立即重启', 'Restart Now'))
            text = ui_text('有组件正在使用，新版已下载好，重启蛋挞后生效（会先保存当前设置）。',
                           'A component is in use; its new version is downloaded and applies after a restart.')
            if failed:
                text += ui_text('有组件没有更新成功（鼠标停在「失败」上看原因），可以稍后在「设置 → 驱动和组件」里重试。',
                                ' Some did not update (hover Failed for the reason); retry later in Settings → Components.')
            self._intro.setText(text)
        else:
            self._main_btn.setText(ui_text('完成', 'Done'))
            if failed:
                self._intro.setText(ui_text('部分组件没有更新成功（鼠标停在「失败」上看原因），可以稍后在「设置 → 驱动和组件」里重试。',
                                            'Some components did not update (hover Failed for the reason); retry later in Settings → Components.'))
            else:
                self._intro.setText(ui_text('组件都已更新到最新版。', 'All components are up to date.'))
        self._later_btn.setText(ui_text('立即重启', 'Restart Now') if self._retry and self._staged else ui_text('关闭', 'Close'))
        self.updated.emit()
        if not self.isVisible() and not self._retry and not self._staged:
            self.deleteLater()                       # finished in the background with nothing to say
        elif not self.isVisible():
            self.show()                              # needs a restart / had a failure: tell the player

    def _restart(self):
        self.close()
        if self._on_restart:
            self._on_restart()
            return
        owner = self.parent()
        if owner is not None and hasattr(owner, '_restart_app'):
            owner._restart_app()

    # ── window ──
    def closeEvent(self, event):
        if self._running:                            # keep working: hide only
            event.ignore()
            self.hide()
            return
        super().closeEvent(event)

    def _center_on_screen(self):
        screen = QApplication.primaryScreen()
        if screen is None:
            return
        geo = screen.availableGeometry()
        self.move(geo.x() + (geo.width() - self.width()) // 2, geo.y() + (geo.height() - self.height()) // 2)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._drag_pos and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_pos)
        super().mouseMoveEvent(event)


def active():
    """The 组件更新 window while it exists (shown or working hidden), else None."""
    dlg = getattr(QApplication.instance(), '_active_addon_update_dialog', None)
    try:
        if dlg is not None and (dlg.isVisible() or dlg._running):
            return dlg
    except RuntimeError:                             # deleted
        pass
    return None


def bring_back():
    """Show the 组件更新 window again (closing it while it works only hides it). False when there is none."""
    dlg = active()
    if dlg is None:
        return False
    dlg.show()
    dlg.raise_()
    dlg.activateWindow()
    return True


def show_for(pending, parent, auto_start=False, on_restart=None):
    """Open (or bring back) the single 组件更新 window."""
    app = QApplication.instance()
    existing = getattr(app, '_active_addon_update_dialog', None)
    try:
        if existing is not None and (existing.isVisible() or existing._running):
            existing.show()
            existing.raise_()
            existing.activateWindow()
            return existing
    except RuntimeError:                             # deleted
        pass
    dlg = AddonUpdateDialog(pending, parent, auto_start=auto_start, on_restart=on_restart)
    app._active_addon_update_dialog = dlg
    dlg.show()
    dlg.raise_()
    dlg.activateWindow()
    return dlg
