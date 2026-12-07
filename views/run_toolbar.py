"""
TEGG Touch 蛋挞 (PyQt6) - run_toolbar.py
运行模式工具栏 — 两行 + 最右侧收起按钮:
  第一行  小 logo 方案名 ……… 语音控制 / 键盘辅助 / 手柄辅助 / 摄像头辅助 (名称 + 胶囊开关, 点击暂停 / 恢复);
  第二行  快捷键: 光标 按键UI 软键盘 [完全穿透 | 按钮拦截] | 停止 (回中只留快捷键);
  最右侧  「‹」收起: 整条工具栏变成蛋挞悬浮球 (以工具栏左上角为准), 点悬浮球再展开。
"""

from PyQt6.QtWidgets import (
    QWidget, QHBoxLayout, QVBoxLayout, QLabel, QFrame,
)
from PyQt6.QtCore import QRectF, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QIcon, QPainter, QPixmap

from core.i18n import t, get_font
from core.constants import PT_ON, PT_OFF

# 共用组件 & 颜色常量 (从 edit_toolbar 导入)
from views.edit_toolbar import (
    _DragHandle, _VSep, _IconTextBtn, _detect_icon_font, _make_font,
    C_GRAY, C_GRAY_H, C_CLOSE, C_CLOSE_H, C_PANEL,
    C_AMBER, C_AMBER_D,
)
from views.toolbar_tip_widget import ToolbarTipWidget
from views.ui_components import OUTER_RADIUS, ui_text

# 运行工具栏专用颜色
C_GREEN = "#176F2C"
C_GREEN_H = "#1E8E38"
C_BLUE = "#1976D2"
C_BLUE_H = "#2196F3"

# 运行工具栏最小宽度与固定高度 (两行: 状态行 + 快捷键行)
RUN_W = 760
RUN_H = 106
RUN_PROFILE_W = 220
ASSISTS = ('voice', 'keyboard', 'gamepad', 'camera')
RUN_BOTTOM_MARGIN = 50

C_ON = C_GREEN_H      # 状态圆点 + 文字: 启用 (按钮绿, 不用亮绿)
C_OFF = "#666666"
C_OFF_TEXT = "#888888"  # 未启用文字: 灰


def logo_pixmap(size: int) -> QPixmap:
    """蛋挞 logo (assets/icon.ico, 多分辨率), 正方形; 找不到时返回空 pixmap。"""
    import os
    from core.constants import APP_DIR
    path = os.path.join(APP_DIR, "assets", "icon.ico")
    return QIcon(path).pixmap(size, size) if os.path.exists(path) else QPixmap()


class _Capsule(QWidget):
    """小胶囊开关 (只画, 点击由外层的 _AssistChip 处理)。"""
    W, H = 30, 16

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(self.W, self.H)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.on, self.available = False, True

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if not self.available:
            track, knob = QColor('#333333'), QColor('#555555')
        elif self.on:
            track, knob = QColor(C_ON), QColor('#FFFFFF')
        else:
            track, knob = QColor('#4A4A4A'), QColor('#A0A0A0')
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(track)
        p.drawRoundedRect(QRectF(0, 0, self.W, self.H), self.H / 2, self.H / 2)
        d = self.H - 4
        x = self.W - d - 2 if (self.on and self.available) else 2
        p.setBrush(knob)
        p.drawEllipse(QRectF(x, 2, d, d))


class _AssistChip(QFrame):
    """第一行右侧的一项辅助: 名称 [模式] + 胶囊开关。默认无底色无边框; 可用时悬停出线框,
    点击 = 本次运行暂停 / 恢复 (toolTip 由工具栏的提示浮窗显示)。本方案没设置时灰色、不可点。"""
    clicked = pyqtSignal()

    def __init__(self, name, fn, parent=None):
        super().__init__(parent)
        self.setObjectName("assistChip")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(8, 4, 8, 4)
        lay.setSpacing(6)
        self._name = QLabel(name)
        self._name.setFont(_make_font(fn, 13))
        lay.addWidget(self._name)
        self._mode = QLabel()
        self._mode.setFont(_make_font(fn, 13))
        self._mode.hide()
        lay.addWidget(self._mode)
        self._capsule = _Capsule()
        lay.addWidget(self._capsule)
        for label in (self._name, self._mode):
            label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.on, self.available, self._hover = False, False, False
        self.set_state(False, False)

    def set_state(self, on: bool, available: bool = True, mode: str | None = None, tip: str = ''):
        self.on, self.available = bool(on) and bool(available), bool(available)
        self._capsule.on, self._capsule.available = self.on, self.available
        self._capsule.update()
        self._mode.setText(mode or "")
        self._mode.setVisible(bool(mode))
        self._name.setStyleSheet(f"color: {'#9A9A9A' if available else '#5A5A5A'}; background: transparent;")
        self._mode.setStyleSheet(f"color: {'#E0E0E0' if available else '#5A5A5A'}; background: transparent;")
        self.setCursor(Qt.CursorShape.PointingHandCursor if available else Qt.CursorShape.ArrowCursor)
        self.setToolTip(tip)
        self._restyle()

    def _restyle(self):
        border = '#777' if (self._hover and self.available) else 'transparent'
        self.setStyleSheet(f"QFrame#assistChip {{ background: transparent; border: 1px solid {border}; "
                           f"border-radius: 6px; }}")

    def enterEvent(self, event):
        self._hover = True
        self._restyle()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hover = False
        self._restyle()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        event.accept()                      # 不让工具栏把它当拖动起点

    def mouseReleaseEvent(self, event):
        if (self.available and event.button() == Qt.MouseButton.LeftButton
                and self.rect().contains(event.position().toPoint())):
            self.clicked.emit()
        event.accept()

    def text(self) -> str:
        parts = [self._name.text(), self._mode.text() if self._mode.isVisible() else "",
                 ui_text("启用", "On") if self.on else ui_text("停用", "Off")]
        return " ".join(p for p in parts if p)


def _fill(button):
    """运行工具栏第二行: 按钮可以被拉宽, 图标 + 文字保持居中"""
    lay = button.layout()
    if lay is not None:
        lay.insertStretch(0, 1)
        lay.addStretch(1)
    return button


class _StatusSep(QWidget):
    """状态项之间的细竖线"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(1, 14)
        self.setStyleSheet("background: #444;")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)


class RunToolbar(QWidget):
    """运行模式工具栏 — 状态行 + 快捷键行"""

    stop_clicked = pyqtSignal()
    voice_toggle_clicked = pyqtSignal()
    auto_center_clicked = pyqtSignal()
    toggle_buttons_clicked = pyqtSignal()
    soft_keyboard_clicked = pyqtSignal()
    pt_clicked = pyqtSignal(str)
    collapse_clicked = pyqtSignal()       # 最右侧「‹」/ F4: 收起成悬浮球
    cursor_toggle_clicked = pyqtSignal()  # 切换自绘光标显隐
    key_remap_clicked = pyqtSignal()      # 键盘辅助胶囊 (同 F2): 本次运行暂停 / 恢复
    assist_clicked = pyqtSignal(str)      # 'voice' | 'keyboard' | 'gamepad' | 'camera' 胶囊被点
    moved = pyqtSignal()  # 工具栏被拖拽移动时发出，用于同步软键盘位置
    position_changed = pyqtSignal(int, int)  # 拖拽结束后发出 (x, y)，用于持久化

    def __init__(self, parent=None):
        super().__init__(parent)
        _detect_icon_font()

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)

        self._auto_center = False
        self._buttons_hidden = False
        self._pt_mode = PT_OFF
        self._drag_pos = None
        self._tip = ToolbarTipWidget()

        self._init_ui()
        self.setFixedHeight(RUN_H)
        self._position_toolbar()

    # ── UI 构建 ──────────────────────────────────────────────

    def _init_ui(self):
        fn = get_font()

        # 读取热键配置
        hotkeys = {}
        try:
            from core.config_manager import load_hotkeys
            hotkeys = load_hotkeys()
        except Exception:
            pass

        _K_REMAP = hotkeys.get('key_remap', 'F2').upper()
        _K_CURSOR = hotkeys.get('cursor', 'F3').upper()
        _K_COLLAPSE = hotkeys.get('collapse', 'F4').upper()
        _K_VOICE = hotkeys.get('voice', 'F5').upper()
        _K_AC = hotkeys.get('auto_center', 'F6').upper()
        _K_VIS = hotkeys.get('toggle_buttons', 'F7').upper()
        _K_KB = hotkeys.get('soft_keyboard', 'F8').upper()
        _K_PTON = hotkeys.get('pt_on', 'F9').upper()
        _K_PTOFF = hotkeys.get('pt_off', 'F10').upper()
        _K_STOP = hotkeys.get('stop', 'F12').upper()

        # 外层透明
        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        container = QFrame()
        container.setObjectName("rt_container")
        container.setStyleSheet(f"""
            QFrame#rt_container {{
                background: {C_PANEL};
                border-radius: 12px;
                border: none;
            }}
            QToolTip {{
                background: #1A1A1A;
                color: #E0E0E0;
                border: 1px solid #333;
                padding: 4px 8px;
                font-size: 12px;
            }}
        """)
        outer.addWidget(container)

        body = QHBoxLayout(container)
        body.setContentsMargins(0, 10, 10, 10)
        body.setSpacing(10)

        # ── 拖拽把手 (贯穿两行) ──
        body.addWidget(_DragHandle())

        col = QVBoxLayout()
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(8)
        body.addLayout(col, 1)

        # ── 第一行: 小 logo 方案名 | ……… | 四项辅助 (名称 + 胶囊开关) ──
        info = QHBoxLayout()
        info.setContentsMargins(0, 0, 0, 0)
        info.setSpacing(6)
        logo = QLabel()
        logo.setFixedSize(22, 22)
        logo.setStyleSheet("background: transparent;")
        pm = logo_pixmap(22)
        if not pm.isNull():
            logo.setPixmap(pm)
        info.addWidget(logo)
        info.addSpacing(2)
        self._profile_lbl = QLabel()
        self._profile_lbl.setFont(_make_font(fn, 14, bold=True))
        self._profile_lbl.setStyleSheet("color: #DDD; background: transparent;")
        self._profile_lbl.setFixedWidth(RUN_PROFILE_W)
        info.addWidget(self._profile_lbl)
        info.addStretch()
        self._chips = {
            'voice': _AssistChip(ui_text('语音控制', 'Voice Control'), fn),
            'keyboard': _AssistChip(ui_text('键盘辅助', 'Keyboard Assist'), fn),
            'gamepad': _AssistChip(ui_text('手柄辅助', 'Gamepad Assist'), fn),
            'camera': _AssistChip(ui_text('摄像头辅助', 'Camera Assist'), fn),
        }
        self._chip_keys = {'voice': _K_VOICE, 'keyboard': _K_REMAP}
        for i, key in enumerate(ASSISTS):
            if i:
                info.addWidget(_StatusSep())
            chip = self._chips[key]
            self._install_tip(chip)
            chip.clicked.connect(lambda k=key: self.assist_clicked.emit(k))
            info.addWidget(chip)
        # 旧名字 (只读状态) 仍指向同一个控件
        self._voice_status, self._kb_status = self._chips['voice'], self._chips['keyboard']
        self._gp_status, self._cam_status = self._chips['gamepad'], self._chips['camera']
        col.addLayout(info)

        line = QFrame()
        line.setFixedHeight(1)
        line.setStyleSheet("background: #3A3A3A;")
        col.addWidget(line)

        # ── 第二行: 整行快捷键 (右对齐, 10px 间距) ──
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(10)
        col.addLayout(row)
        # 按钮撑满整行 (内容居中); 穿透分段按两格算

        # 光标 [F3] (眼睛图标; 隐藏时琥珀高亮+闭眼)
        self._cursor_btn = _IconTextBtn(
            "\uED1A", "\U0001F441",
            t("run.cursor", key=_K_CURSOR),
            C_GRAY, C_GRAY_H)
        self._cursor_btn.setToolTip(t("tooltip.cursor"))
        self._install_tip(self._cursor_btn)
        self._cursor_btn.clicked.connect(self.cursor_toggle_clicked.emit)
        row.addWidget(_fill(self._cursor_btn), 1)

        # 按键UI [F7] (隐藏/显示全部虚拟按键)
        self._vis_btn = _IconTextBtn(
            "\uED1A", "\U0001F441",
            t("run.toggle_vis", key=_K_VIS),
            C_GRAY, C_GRAY_H)
        self._vis_btn.setToolTip(t("tooltip.toggle_vis"))
        self._install_tip(self._vis_btn)
        self._vis_btn.clicked.connect(self.toggle_buttons_clicked.emit)
        row.addWidget(_fill(self._vis_btn), 1)

        # 软键盘 [F8] (灰色)
        kb_btn = _IconTextBtn(
            "\uE765", "\u2328",
            t("run.soft_keyboard", key=_K_KB),
            C_GRAY, C_GRAY_H)
        kb_btn.setToolTip(t("tooltip.soft_keyboard"))
        self._install_tip(kb_btn)
        kb_btn.clicked.connect(self.soft_keyboard_clicked.emit)
        row.addWidget(_fill(kb_btn), 1)

        # 穿透: 深色凹槽分段按钮 [完全穿透 | 按钮拦截], 选中用灰色 (不用琥珀)
        from PyQt6.QtWidgets import QPushButton
        from views.ui_components import SegmentedControl
        self._pt_btns = {}
        for mode, (zh, en, key) in ((PT_ON, ('完全穿透', 'Pass Through', _K_PTON)),
                                    (PT_OFF, ('按钮拦截', 'Buttons Block', _K_PTOFF))):
            button = QPushButton(ui_text(f'{zh} [{key}]', f'{en} [{key}]'))
            button.setFont(_make_font(fn, 14))
            button.setMinimumHeight(32)
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setToolTip(ui_text('点击穿透到下层游戏 / 桌面', 'Clicks pass through to the game / desktop')
                              if mode == PT_ON else
                              ui_text('点到按钮由蛋挞处理，空白处穿透', 'Buttons catch clicks; empty areas pass through'))
            self._install_tip(button)
            button.clicked.connect(lambda _=False, m=mode: self._pick_pt(m))
            self._pt_btns[mode] = button
        self._pt_seg = SegmentedControl(self._pt_btns)
        self._pt_seg.set_accent('#555555', '#FFFFFF')
        widest = max(b.fontMetrics().horizontalAdvance(b.text()) for b in self._pt_btns.values())
        self._pt_seg.setMinimumWidth((widest + 28) * 2 + 8)
        row.addWidget(self._pt_seg, 2)

        # 分隔线
        row.addWidget(_VSep())

        # 停止 [F12] (#6E1E1E)
        stop_btn = _IconTextBtn(
            "\uE71A", "\u25A0",
            t("run.stop", key=_K_STOP),
            C_CLOSE, C_CLOSE_H, fg="#FFF")
        stop_btn.setToolTip(t("tooltip.stop"))
        self._install_tip(stop_btn)
        stop_btn.clicked.connect(self.stop_clicked.emit)
        row.addWidget(_fill(stop_btn), 1)

        # ── 最右侧: 收起成悬浮球 (贯穿两行) ──
        from PyQt6.QtWidgets import QPushButton
        from views.edit_toolbar import _ICON_FONT
        self._collapse_btn = QPushButton("\uE76B" if _ICON_FONT else "\u2039")
        if _ICON_FONT:
            self._collapse_btn.setFont(_make_font(_ICON_FONT, 14))
        else:
            self._collapse_btn.setFont(_make_font(fn, 20, bold=True))
        self._collapse_btn.setFixedWidth(30)
        from PyQt6.QtWidgets import QSizePolicy
        self._collapse_btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)
        self._collapse_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._collapse_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._collapse_btn.setStyleSheet(
            f"QPushButton {{ background: {C_GRAY}; color: #CCC; border: none; border-radius: 6px; }} "
            f"QPushButton:hover {{ background: {C_GRAY_H}; color: #FFF; }}")
        self._collapse_btn.setToolTip(ui_text(f'收起为悬浮球 [{_K_COLLAPSE}]', f'Collapse to the bubble [{_K_COLLAPSE}]'))
        self._install_tip(self._collapse_btn)
        self._collapse_btn.clicked.connect(self.collapse_clicked.emit)
        body.addWidget(self._collapse_btn)

        for key in ASSISTS:
            self.set_assist(key, False, False)
        self.update_pt_mode(self._pt_mode)

    # ── 穿透循环 ──────────────────────────────────────────────

    def _cycle_pt(self):
        from core.constants import PT_CYCLE
        idx = PT_CYCLE.index(self._pt_mode) if self._pt_mode in PT_CYCLE else 0
        new_mode = PT_CYCLE[(idx + 1) % len(PT_CYCLE)]
        self.pt_clicked.emit(new_mode)

    def _pick_pt(self, mode):
        """分段按钮: 点哪个就切到哪个 (已经是它就不动)"""
        if mode != self._pt_mode:
            self.pt_clicked.emit(mode)

    # ── 状态更新 (外部调用) ──────────────────────────────────

    def set_assist(self, key: str, on: bool, available: bool, reason: str = '', mode: str | None = None):
        """第一行一项辅助的胶囊: available=False 灰色不可点 (reason 作提示); 否则 on = 本次运行在输出。
        mode: 键盘辅助的 'single' / 'zone' (显示在名称后)。"""
        mode_text = {'single': ui_text('单键模式', 'Single key'),
                     'zone': ui_text('区域模式', 'Zone')}.get(mode)
        if available:
            hotkey = self._chip_keys.get(key)
            tip = ui_text('点击切换启用或停用', 'Click to turn it on or off')
            if hotkey:
                tip += f' [{hotkey}]'
            tip += '\n' + ui_text('只在这次运行里暂停，不改方案设置', 'Only pauses it for this run; the profile is unchanged')
        else:
            tip = reason
        self._chips[key].set_state(on, available, mode_text, tip)

    def update_auto_center(self, enabled):
        """自动回中 (F6): 工具栏上已没有按钮, 只记状态"""
        self._auto_center = enabled

    def update_buttons_visibility(self, hidden):
        self._buttons_hidden = hidden
        # 仅切换icon，文案统一为 "按键UI [F7]"
        if hidden:
            self._vis_btn.set_icon_text("\uE7B3", "\U0001F648")
        else:
            self._vis_btn.set_icon_text("\uED1A", "\U0001F441")

    def update_cursor_state(self, visible: bool):
        """自绘光标显隐: 仅切图标 (睁眼/闭眼), 颜色恒为灰 — 与 F7 一致"""
        if visible:
            self._cursor_btn.set_icon_text("", "\U0001F441")
        else:
            self._cursor_btn.set_icon_text("", "\U0001F648")

    def update_pt_mode(self, mode):
        """穿透模式变化 (按钮 / F9 / F10 / 其他地方) → 分段按钮选中对应一格"""
        self._pt_mode = mode
        self._pt_seg.set_selected(mode if mode in self._pt_btns else PT_OFF)

    def set_profile_name(self, name):
        """显示方案名称（过长则截断为 ...，悬停可查看全文）。"""
        from PyQt6.QtGui import QFontMetricsF
        metrics = QFontMetricsF(self._profile_lbl.font())
        elided = metrics.elidedText(
            name, Qt.TextElideMode.ElideRight, self._profile_lbl.width() - 4)
        self._profile_lbl.setText(elided)
        self._profile_lbl.setToolTip(name)  # 完整名称显示在 tooltip

    # ── 定位 ─────────────────────────────────────────────────

    def _position_toolbar(self):
        from PyQt6.QtWidgets import QApplication
        from PyQt6.QtCore import QRect
        _ps = QApplication.primaryScreen()
        screen = _ps.geometry() if _ps else QRect(0, 0, 1920, 1080)
        self.adjustSize()
        w = min(max(RUN_W, self.minimumSizeHint().width()), screen.width() - 40)
        h = max(RUN_H, self.sizeHint().height())
        x = (screen.width() - w) // 2
        y = screen.height() - h - RUN_BOTTOM_MARGIN
        self.setGeometry(x, y, w, h)

    def set_saved_position(self, x, y):
        """从配置恢复工具栏位置（若坐标有效则使用，否则居中默认）"""
        if x is not None and y is not None:
            from PyQt6.QtWidgets import QApplication
            from PyQt6.QtCore import QRect
            _ps = QApplication.primaryScreen()
            screen = _ps.geometry() if _ps else QRect(0, 0, 1920, 1080)
            self.adjustSize()
            w = min(max(RUN_W, self.minimumSizeHint().width()), screen.width() - 40)
            h = max(RUN_H, self.sizeHint().height())
            # 确保在屏幕范围内
            x = max(0, min(x, screen.width() - w))
            y = max(0, min(y, screen.height() - h))
            self.setGeometry(x, y, w, h)

    # ── Tip 事件过滤器 ───────────────────────────────────────

    def _install_tip(self, widget):
        """为按钮安装 hover 事件过滤器，触发下方 tip 浮窗。"""
        widget.installEventFilter(self)

    def eventFilter(self, obj, event):
        from PyQt6.QtCore import QEvent
        if event.type() == QEvent.Type.Enter:
            tip_text = obj.toolTip()
            if tip_text:
                self._tip.show_tip(tip_text, self)
        elif event.type() == QEvent.Type.Leave:
            self._tip.hide_tip()
        return super().eventFilter(obj, event)

    def hideEvent(self, event):
        self._tip.hide_tip()
        super().hideEvent(event)

    def closeEvent(self, event):
        self._tip.close()
        super().closeEvent(event)

    # ── 拖拽 ─────────────────────────────────────────────────

    def mousePressEvent(self, event):
        self.raise_()
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_pos = (
                event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            )
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._drag_pos and event.buttons() & Qt.MouseButton.LeftButton:
            new_pos = event.globalPosition().toPoint() - self._drag_pos
            # 屏幕边缘保护：不允许拖出屏幕
            from PyQt6.QtWidgets import QApplication
            from PyQt6.QtCore import QRect
            _ps = QApplication.primaryScreen()
            screen = _ps.geometry() if _ps else QRect(0, 0, 1920, 1080)
            x = max(screen.left(), min(new_pos.x(), screen.right() - self.width() + 1))
            y = max(screen.top(), min(new_pos.y(), screen.bottom() - self.height() + 1))
            self.move(x, y)
            self.moved.emit()  # 同步软键盘位置
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self._drag_pos is not None:
            # 拖拽结束，发射位置变更信号用于持久化
            pos = self.frameGeometry().topLeft()
            self.position_changed.emit(pos.x(), pos.y())
        self._drag_pos = None
        super().mouseReleaseEvent(event)


class CollapsedBubble(QWidget):
    """悬浮球 — 运行工具栏收起后的样子 (占工具栏左上角), 显示"蛋挞"图标，可拖动 (= 移动工具栏)。
    左键单击 → 展开工具栏；右键单击 → 切换按键显示/隐藏 (同 F7)；中键 → 停止运行。
    """

    toggle_toolbar_requested = pyqtSignal()     # 左键: 展开工具栏
    toggle_buttons_requested = pyqtSignal()
    stop_requested = pyqtSignal()
    moved = pyqtSignal(int, int)         # 拖拽结束后发出 (x, y)

    SIZE = 60             # 固定原尺寸 (不随两行工具栏变高)
    DRAG_THRESHOLD = 4    # 鼠标移动 >4px 才视为拖拽, 否则当点击

    def __init__(self, parent=None):
        super().__init__(parent)
        # WindowDoesNotAcceptFocus: 在 Win32 层设 WS_EX_NOACTIVATE,
        # 让点击/拖动悬浮球时不抢前台焦点 — 否则游戏会失焦暂停,
        # 配合 Special K 禁鼠标时还会切不回游戏。
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setFixedSize(self.SIZE, self.SIZE)
        # hover 提示文字 (多行, 列出三键 + 拖动); 用自定义浮窗显示 (原生 tooltip
        # 在 WA_ShowWithoutActivating 的 overlay 窗口上弹不出来)
        self._tip_text = t("run_bubble.tip")
        self._tip = ToolbarTipWidget()

        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        frame = QFrame(self)
        self._frame = frame
        frame.installEventFilter(self)
        frame.setObjectName("bubble")
        # 与运行工具栏同一面板灰；悬停通过边框提示。
        frame.setStyleSheet(f"""
            QFrame#bubble {{
                background: {C_PANEL};
                border-radius: {OUTER_RADIUS}px;
                border: 1px solid #444;
            }}
            QFrame#bubble:hover {{
                background: {C_PANEL};
                border: 1px solid #555;
            }}
        """)
        outer.addWidget(frame)

        inner = QHBoxLayout(frame)
        inner.setContentsMargins(0, 0, 0, 0)
        lbl = QLabel()
        lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lbl.setStyleSheet("background: transparent;")
        # 从 assets/icon.ico 加载 (内含多分辨率)，保持正方形并居中显示。
        _pm = logo_pixmap(self.SIZE - 16)
        if not _pm.isNull():
            lbl.setPixmap(_pm)
        else:
            lbl.setText(t("run_bubble.fallback"))
            lbl.setFont(_make_font(get_font(), 14, bold=True))
            lbl.setStyleSheet("color: #E0E0E0; background: transparent;")
        inner.addWidget(lbl)

        self._drag_pos = None
        self._moved = False
        self._press_button = None
        self._press_global_pos = None

    def show_at(self, x, y):
        from PyQt6.QtWidgets import QApplication
        from PyQt6.QtCore import QRect
        _ps = QApplication.primaryScreen()
        screen = _ps.geometry() if _ps else QRect(0, 0, 1920, 1080)
        x = max(screen.left(), min(x, screen.right() - self.width() + 1))
        y = max(screen.top(), min(y, screen.bottom() - self.height() + 1))
        self.move(x, y)
        self.show()
        self.raise_()

    # ── hover 提示 ──────────────────────────────────────────
    def eventFilter(self, obj, event):
        from PyQt6.QtCore import QEvent
        if obj is self._frame:
            if event.type() == QEvent.Type.Enter:
                self._tip.show_tip(self._tip_text, self)
            elif event.type() == QEvent.Type.Leave:
                self._tip.hide_tip()
        return super().eventFilter(obj, event)

    def hideEvent(self, event):
        self._tip.hide_tip()
        super().hideEvent(event)

    def closeEvent(self, event):
        self._tip.close()
        super().closeEvent(event)

    def mousePressEvent(self, event):
        self.raise_()
        # 仅左键支持拖拽; 三个键按下都记录起点用于点击/拖拽判定
        if event.button() in (Qt.MouseButton.LeftButton,
                              Qt.MouseButton.RightButton,
                              Qt.MouseButton.MiddleButton):
            self._press_button = event.button()
            self._press_global_pos = event.globalPosition().toPoint()
            self._drag_pos = (
                event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            )
            self._moved = False
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if (self._drag_pos and getattr(self, '_press_button', None) == Qt.MouseButton.LeftButton
                and event.buttons() & Qt.MouseButton.LeftButton):
            # 越过阈值后才认为是拖拽
            cur = event.globalPosition().toPoint()
            if not self._moved:
                dx = cur.x() - self._press_global_pos.x()
                dy = cur.y() - self._press_global_pos.y()
                if (dx * dx + dy * dy) < (self.DRAG_THRESHOLD * self.DRAG_THRESHOLD):
                    super().mouseMoveEvent(event)
                    return
            from PyQt6.QtWidgets import QApplication
            from PyQt6.QtCore import QRect
            new_pos = cur - self._drag_pos
            _ps = QApplication.primaryScreen()
            screen = _ps.geometry() if _ps else QRect(0, 0, 1920, 1080)
            x = max(screen.left(), min(new_pos.x(), screen.right() - self.width() + 1))
            y = max(screen.top(), min(new_pos.y(), screen.bottom() - self.height() + 1))
            self.move(x, y)
            self._moved = True
            self._tip.hide_tip()   # 拖动时不显示提示
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        pressed_btn = getattr(self, '_press_button', None)
        moved = self._moved
        self._drag_pos = None
        self._press_button = None
        # 未发生拖拽时按按钮派发: 左键→切工具栏, 右键→切按键, 中键→停止
        if not moved and event.button() == pressed_btn:
            if pressed_btn == Qt.MouseButton.LeftButton:
                self.toggle_toolbar_requested.emit()
            elif pressed_btn == Qt.MouseButton.RightButton:
                self.toggle_buttons_requested.emit()
            elif pressed_btn == Qt.MouseButton.MiddleButton:
                self.stop_requested.emit()
        elif moved:
            self.moved.emit(self.x(), self.y())
        super().mouseReleaseEvent(event)
