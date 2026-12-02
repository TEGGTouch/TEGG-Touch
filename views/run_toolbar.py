"""
TEGG Touch 蛋挞 (PyQt6) - run_toolbar.py
运行模式工具栏 — 两行:
  第一行  方案名 ……… 语音控制 / 键盘辅助 / 手柄辅助 的当前状态 (右对齐, 只显示);
  第二行  全部快捷键: 键盘辅助 光标 悬浮球 语音 回中 按键UI 软键盘 穿透 | 停止。
"""

from PyQt6.QtWidgets import (
    QWidget, QHBoxLayout, QVBoxLayout, QLabel, QFrame,
)
from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QIcon, QPixmap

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
RUN_W = 1070
RUN_H = 106
RUN_PROFILE_W = 360
RUN_BOTTOM_MARGIN = 50

C_ON = C_GREEN_H      # 状态圆点 + 文字: 启用 (按钮绿, 不用亮绿)
C_OFF = "#666666"
C_OFF_TEXT = "#888888"  # 未启用文字: 灰


class _RunStatus(QWidget):
    """第一行右侧的一项状态: 名称 [模式] ● 启用/未启用。只显示, 不可点。"""

    def __init__(self, name, fn, parent=None):
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(5)
        self._name = QLabel(name)
        self._name.setFont(_make_font(fn, 13))
        self._name.setStyleSheet("color: #9A9A9A; background: transparent;")
        lay.addWidget(self._name)
        self._mode = QLabel()
        self._mode.setFont(_make_font(fn, 13))
        self._mode.setStyleSheet("color: #E0E0E0; background: transparent;")
        self._mode.hide()
        lay.addWidget(self._mode)
        lay.addSpacing(2)
        self._dot = QLabel("\u25CF")
        self._dot.setFont(_make_font(fn, 16))
        lay.addWidget(self._dot)
        self._state = QLabel()
        self._state.setFont(_make_font(fn, 13, bold=True))
        lay.addWidget(self._state)
        self.on = None
        self.set_state(False)

    def set_state(self, on: bool, mode: str | None = None):
        self.on = bool(on)
        self._mode.setText(mode or "")
        self._mode.setVisible(bool(mode))
        self._dot.setStyleSheet(f"color: {C_ON if on else C_OFF}; background: transparent;")
        self._state.setText(ui_text("启用", "On") if on else ui_text("未启用", "Off"))
        self._state.setStyleSheet(
            f"color: {C_ON if on else C_OFF_TEXT}; background: transparent;")

    def text(self) -> str:
        parts = [self._name.text(), self._mode.text() if self._mode.isVisible() else "", self._state.text()]
        return " ".join(p for p in parts if p)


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
    collapse_clicked = pyqtSignal()
    cursor_toggle_clicked = pyqtSignal()  # 切换自绘光标显隐
    key_remap_clicked = pyqtSignal()      # 键盘辅助 [F2] 临时开关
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

        # ── 第一行: 方案名 | ……… | 语音控制 · 键盘辅助 · 手柄辅助 (只显示状态) ──
        info = QHBoxLayout()
        info.setContentsMargins(0, 0, 0, 0)
        info.setSpacing(14)
        self._profile_lbl = QLabel()
        self._profile_lbl.setFont(_make_font(fn, 14, bold=True))
        self._profile_lbl.setStyleSheet("color: #DDD; background: transparent;")
        self._profile_lbl.setFixedWidth(RUN_PROFILE_W)
        info.addWidget(self._profile_lbl)
        info.addStretch()
        self._voice_status = _RunStatus(ui_text('语音控制', 'Voice Control'), fn)
        self._kb_status = _RunStatus(ui_text('键盘辅助', 'Keyboard Assist'), fn)
        self._gp_status = _RunStatus(ui_text('手柄辅助', 'Gamepad Assist'), fn)
        self._cam_status = _RunStatus(ui_text('摄像头辅助', 'Camera Assist'), fn)
        for i, status in enumerate((self._voice_status, self._kb_status, self._gp_status, self._cam_status)):
            if i:
                info.addWidget(_StatusSep())
            info.addWidget(status)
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
        row.addStretch()

        # 键盘辅助 [F2] (开: 绿 / 关: 灰)
        self._kb_btn = _IconTextBtn(
            "\uE8AB", "\u21C4",
            ui_text(f'键盘辅助 [{_K_REMAP}]', f'Keyboard Assist [{_K_REMAP}]'),
            C_GRAY, C_GRAY_H)
        self._kb_btn.setToolTip(ui_text('运行中临时开关键盘辅助（单键 / 区域映射）；要正常打字时按一下放行原键',
                                        'Turn Keyboard Assist (key / zone remap) on or off while running; '
                                        'press it when you need to type normally'))
        self._install_tip(self._kb_btn)
        self._kb_btn.clicked.connect(self.key_remap_clicked.emit)
        row.addWidget(self._kb_btn)

        # 光标 [F3] (眼睛图标; 隐藏时琥珀高亮+闭眼)
        self._cursor_btn = _IconTextBtn(
            "\uED1A", "\U0001F441",
            t("run.cursor", key=_K_CURSOR),
            C_GRAY, C_GRAY_H)
        self._cursor_btn.setToolTip(t("tooltip.cursor"))
        self._install_tip(self._cursor_btn)
        self._cursor_btn.clicked.connect(self.cursor_toggle_clicked.emit)
        row.addWidget(self._cursor_btn)

        # 悬浮球 [F4] (激活后变琥珀色)
        self._collapse_btn = _IconTextBtn(
            "\uE944", "\u2913",
            t("run.collapse", key=_K_COLLAPSE),
            C_GRAY, C_GRAY_H)
        self._collapse_btn.setToolTip(t("tooltip.collapse"))
        self._install_tip(self._collapse_btn)
        self._collapse_btn.clicked.connect(self.collapse_clicked.emit)
        row.addWidget(self._collapse_btn)

        # 语音 [F5] (绿/灰 toggle, 默认灰色-关闭)
        self._voice_btn = _IconTextBtn(
            "\uE720", "\U0001F3A4",
            t("run.voice", key=_K_VOICE),
            C_GRAY, C_GRAY_H)
        self._voice_btn.setToolTip(t("tooltip.voice_run"))
        self._install_tip(self._voice_btn)
        self._voice_btn.clicked.connect(self.voice_toggle_clicked.emit)
        row.addWidget(self._voice_btn)

        # 回中 [F6] (绿/灰 toggle, 统一文案)
        self._ac_btn = _IconTextBtn(
            "\uEA3A", "\u21BA",
            t("run.auto_center", key=_K_AC),
            C_GRAY, C_GRAY_H)
        self._ac_btn.setToolTip(t("tooltip.auto_center"))
        self._install_tip(self._ac_btn)
        self._ac_btn.clicked.connect(self.auto_center_clicked.emit)
        row.addWidget(self._ac_btn)

        # 按键UI [F7] (隐藏/显示全部虚拟按键)
        self._vis_btn = _IconTextBtn(
            "\uED1A", "\U0001F441",
            t("run.toggle_vis", key=_K_VIS),
            C_GRAY, C_GRAY_H)
        self._vis_btn.setToolTip(t("tooltip.toggle_vis"))
        self._install_tip(self._vis_btn)
        self._vis_btn.clicked.connect(self.toggle_buttons_clicked.emit)
        row.addWidget(self._vis_btn)

        # 软键盘 [F8] (灰色)
        kb_btn = _IconTextBtn(
            "\uE765", "\u2328",
            t("run.soft_keyboard", key=_K_KB),
            C_GRAY, C_GRAY_H)
        kb_btn.setToolTip(t("tooltip.soft_keyboard"))
        self._install_tip(kb_btn)
        kb_btn.clicked.connect(self.soft_keyboard_clicked.emit)
        row.addWidget(kb_btn)

        # 穿透模式 (2-state cycle)
        self._pt_btn = _IconTextBtn(
            "\uE739", "\u26A1",
            t("run.pt_off", key=_K_PTOFF),
            C_BLUE, C_BLUE_H, fg="#FFF")
        self._pt_btn.setToolTip(t("tooltip.passthrough"))
        self._install_tip(self._pt_btn)
        self._pt_btn.clicked.connect(self._cycle_pt)
        row.addWidget(self._pt_btn)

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
        row.addWidget(stop_btn)

        self.update_voice_state(False)
        self.update_key_remap_state(False)
        self.update_gamepad_assist_state(False)

    # ── 穿透循环 ──────────────────────────────────────────────

    def _cycle_pt(self):
        from core.constants import PT_CYCLE
        idx = PT_CYCLE.index(self._pt_mode) if self._pt_mode in PT_CYCLE else 0
        new_mode = PT_CYCLE[(idx + 1) % len(PT_CYCLE)]
        self.pt_clicked.emit(new_mode)

    # ── 状态更新 (外部调用) ──────────────────────────────────

    def update_voice_state(self, enabled: bool):
        """语音开关状态变化 → 更新按钮颜色 + 第一行状态"""
        self._voice_status.set_state(enabled)
        if enabled:
            self._voice_btn.set_colors(C_GREEN, C_GREEN_H)
            self._voice_btn.set_icon_text("\uE720", "\U0001F3A4")
        else:
            self._voice_btn.set_colors(C_GRAY, C_GRAY_H)
            self._voice_btn.set_icon_text("\uE720", "\U0001F3A4")

    def update_key_remap_state(self, enabled: bool, mode: str | None = None):
        """键盘辅助: 第一行显示模式 + 启用/未启用; F2 按钮开为绿色。
        mode: 'single' 单键模式 / 'zone' 区域模式 / None 不显示模式。"""
        if mode is not None:
            self._kb_mode = mode
        mode = getattr(self, '_kb_mode', None)
        mode_text = {'single': ui_text('单键模式', 'Single key'),
                     'zone': ui_text('区域模式', 'Zone')}.get(mode)
        self._kb_status.set_state(enabled, mode_text)
        self._kb_btn.set_colors(*((C_GREEN, C_GREEN_H) if enabled else (C_GRAY, C_GRAY_H)))

    def update_gamepad_assist_state(self, enabled: bool):
        """手柄辅助: 本次运行是否真正在工作 (方案启用 + 驱动就绪 + 启动成功)。"""
        self._gp_status.set_state(enabled)

    def update_camera_assist_state(self, enabled: bool):
        """摄像头辅助: 本次运行是否真正在工作 (方案启用 + 组件已装 + 摄像头打开)。"""
        self._cam_status.set_state(enabled)

    def update_auto_center(self, enabled):
        self._auto_center = enabled
        # 仅切换颜色和icon，文案统一为 "回中 [F6]"
        if enabled:
            self._ac_btn.set_colors(C_GREEN, C_GREEN_H)
            self._ac_btn.set_icon_text("\uE7C9", "\u2714")
        else:
            self._ac_btn.set_colors(C_GRAY, C_GRAY_H)
            self._ac_btn.set_icon_text("\uEA3A", "\u21BA")

    def update_buttons_visibility(self, hidden):
        self._buttons_hidden = hidden
        # 仅切换icon，文案统一为 "按键UI [F7]"
        if hidden:
            self._vis_btn.set_icon_text("\uE7B3", "\U0001F648")
        else:
            self._vis_btn.set_icon_text("\uED1A", "\U0001F441")

    def update_collapse_state(self, active: bool):
        """悬浮球是否处于激活状态: 激活 → 琥珀色; 否则恢复灰色"""
        if active:
            self._collapse_btn.set_colors(C_AMBER_D, C_AMBER)
        else:
            self._collapse_btn.set_colors(C_GRAY, C_GRAY_H)

    def update_cursor_state(self, visible: bool):
        """自绘光标显隐: 仅切图标 (睁眼/闭眼), 颜色恒为灰 — 与 F7 一致"""
        if visible:
            self._cursor_btn.set_icon_text("", "\U0001F441")
        else:
            self._cursor_btn.set_icon_text("", "\U0001F648")

    def update_pt_mode(self, mode):
        self._pt_mode = mode
        hotkeys = {}
        try:
            from core.config_manager import load_hotkeys
            hotkeys = load_hotkeys()
        except Exception:
            pass

        PT_MAP = {
            PT_ON: {
                "bg": C_GRAY, "bg_h": C_GRAY_H,
                "icon": "\uE73E", "fallback": "\u2714",
                "text": t("run.pt_on", key=hotkeys.get('pt_on', 'F9').upper()),
                "fg": "#E0E0E0",
            },
            PT_OFF: {
                "bg": C_BLUE, "bg_h": C_BLUE_H,
                "icon": "\uE739", "fallback": "\u26A1",
                "text": t("run.pt_off", key=hotkeys.get('pt_off', 'F10').upper()),
                "fg": "#FFF",
            },
        }
        m = PT_MAP.get(mode, PT_MAP[PT_OFF])
        self._pt_btn.set_colors(m["bg"], m["bg_h"])
        self._pt_btn.set_icon_text(m["icon"], m["fallback"])
        self._pt_btn.set_label(m["text"])
        # 更新文字颜色
        if hasattr(self._pt_btn, '_text_lbl'):
            self._pt_btn._text_lbl.setStyleSheet(
                f"color: {m['fg']}; background: transparent;")
        if hasattr(self._pt_btn, '_icon_lbl') and self._pt_btn._icon_lbl:
            self._pt_btn._icon_lbl.setStyleSheet(
                f"color: {m['fg']}; background: transparent;")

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
    """悬浮球 — 显示"蛋挞"图标，可拖动。
    左键单击 → 切换工具栏显示/隐藏；右键单击 → 切换按键显示/隐藏 (同 F7)。
    """

    toggle_toolbar_requested = pyqtSignal()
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
        import os
        from core.constants import APP_DIR
        _ico_path = os.path.join(APP_DIR, "assets", "icon.ico")
        icon_size = self.SIZE - 16
        _pm = QIcon(_ico_path).pixmap(icon_size, icon_size) if os.path.exists(_ico_path) else QPixmap()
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
