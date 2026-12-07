"""
TEGG Touch 蛋挞 (PyQt6) - edit_toolbar.py
编辑模式工具栏 — 可拖动的三行任务布局。

  Row 1: Profile | Opacity | Scale | Minimize | Settings | Close
  Row 2: Input-form tabs (Mouse + Voice | Keyboard assist | Gamepad assist)   | Version
  Row 3: Content of the selected tab                                          | Run
         Mouse + Voice: Components | Voice | Soft keyboard | Quick switch
         Keyboard assist: Key remap.  Gamepad assist: stick mapping (coming soon)
"""

from PyQt6.QtWidgets import (
    QWidget, QHBoxLayout, QVBoxLayout, QPushButton,
    QLabel, QFrame, QSlider,
)
from PyQt6.QtCore import Qt, QSize, QPoint, QRect, QPropertyAnimation, QEasingCurve, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QPainter, QPen, QFontDatabase

from core.i18n import t, get_font
from core.constants import (
    TOOLBAR_WIDTH, TOOLBAR_HEIGHT, TOOLBAR_RADIUS,
    TOOLBAR_BOTTOM_MARGIN, APP_VERSION,
)
from views.toolbar_tip_widget import ToolbarTipWidget
from views.ui_components import (
    OUTER_RADIUS, INNER_RADIUS, SMALL_RADIUS,
    RECESSED_BG, PANEL_BG, CONTROL_BG, AMBER_BG, AMBER_HOVER, AMBER_TEXT, text_on_surface, ui_text,
)

# ── 功能色保持原配色；基础灰色按表面距离统一 ──
C_CYBER = "#0C4A6E"
C_CYBER_H = "#0284C7"
C_GRAY = CONTROL_BG
C_GRAY_H = "#505050"
C_AMBER = "#F59E0B"
C_AMBER_D = "#D97706"
C_CLOSE = "#6E1E1E"
C_CLOSE_H = "#8B2020"
C_PANEL = PANEL_BG
C_WH_ON = "#E11D48"       # 玫瑰红 (rose-600)
C_WH_ON_H = "#F43F5E"     # 玫瑰红 hover (rose-500)

# ── 图标字体检测 ──
_ICON_FONT = None


def _detect_icon_font():
    global _ICON_FONT
    if _ICON_FONT is not None:
        return
    families = QFontDatabase.families()
    if "Segoe Fluent Icons" in families:
        _ICON_FONT = "Segoe Fluent Icons"
    elif "Segoe MDL2 Assets" in families:
        _ICON_FONT = "Segoe MDL2 Assets"
    else:
        _ICON_FONT = ""


def _make_font(name, pixel_size, bold=False):
    f = QFont(name)
    f.setPixelSize(pixel_size)
    if bold:
        f.setWeight(QFont.Weight.Bold)
    return f


# ── 拖拽把手 (原版: 4行×2列圆点 + 分隔线) ──
class _DragHandle(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedWidth(30)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        cx, cy = 14, self.height() // 2
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#666"))
        for dy in [-12, -4, 4, 12]:
            for dx in [-4, 4]:
                p.drawEllipse(cx + dx - 2, cy + dy - 2, 4, 4)
        p.setPen(QPen(QColor("#444"), 1))
        p.drawLine(28, 4, 28, self.height() - 4)


# ── 竖分隔线 (原版: #555, 1px) ──
class _VSep(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedWidth(12)

    def paintEvent(self, event):
        p = QPainter(self)
        x = self.width() // 2
        p.setPen(QPen(QColor("#555"), 1))
        p.drawLine(x, 4, x, self.height() - 4)


# ── 图标+文字按钮 (自适应宽度, 深灰圆角) ──
class _IconTextBtn(QPushButton):
    """带图标字体和文字的工具栏按钮 — 宽度自适应内容。"""

    def __init__(self, icon_char, fallback, text, bg, bg_hover,
                 fg="#E0E0E0", width=None, height=40, parent=None):
        super().__init__(parent)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setFixedHeight(height)
        if width:
            self.setFixedWidth(width)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._bg = bg
        self._bg_h = bg_hover
        self._fg = fg
        self._apply_style()

        fn = get_font()
        lay = QHBoxLayout(self)
        lay.setContentsMargins(10, 0, 10, 0)
        lay.setSpacing(4)

        # Icon
        if _ICON_FONT:
            self._icon_lbl = QLabel(icon_char)
            self._icon_lbl.setFont(_make_font(_ICON_FONT, 20))
        elif fallback:
            self._icon_lbl = QLabel(fallback)
            self._icon_lbl.setFont(_make_font(fn, 16, bold=True))
        else:
            self._icon_lbl = None

        if self._icon_lbl:
            self._icon_lbl.setStyleSheet(f"color: {text_on_surface(bg, fg)}; background: transparent;")
            self._icon_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            lay.addWidget(self._icon_lbl)

        # Text
        self._text_lbl = QLabel(text)
        self._text_lbl.setFont(_make_font(fn, 14))
        self._text_lbl.setStyleSheet(f"color: {text_on_surface(bg, fg)}; background: transparent;")
        self._text_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        lay.addWidget(self._text_lbl)

    def sizeHint(self):
        lay = self.layout()
        if lay:
            m = self.contentsMargins()
            s = lay.sizeHint()
            return QSize(
                s.width() + m.left() + m.right(),
                max(s.height() + m.top() + m.bottom(), self.minimumHeight())
            )
        return super().sizeHint()

    def _apply_style(self):
        self.setStyleSheet(f"""
            QPushButton {{
                background: {self._bg}; border: none; border-radius: {INNER_RADIUS}px;
            }}
            QPushButton:hover {{ background: {self._bg_h}; }}
        """)

    def set_colors(self, bg, bg_hover):
        self._bg = bg
        self._bg_h = bg_hover
        self._apply_style()
        for label in (self._icon_lbl, self._text_lbl):
            if label:
                label.setStyleSheet(f"color: {text_on_surface(bg, self._fg)}; background: transparent;")

    def set_icon_text(self, icon_char, fallback=None):
        if self._icon_lbl:
            self._icon_lbl.setText(icon_char if _ICON_FONT else (fallback or ""))

    def set_label(self, text):
        self._text_lbl.setText(text)


class _ModeSwitch(QFrame):
    """Two choices share one recessed track and one sliding selection."""

    requested = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName('simulation_switch')
        self.setFixedSize(144, 40)
        self.setStyleSheet(f'QFrame#simulation_switch {{ background: {RECESSED_BG}; border: none; border-radius: 8px; }}')
        self._thumb = QFrame(self)
        self._thumb.setStyleSheet(f'background: {C_AMBER}; border: none; border-radius: 6px;')
        self._thumb.setGeometry(4, 4, 68, 32)
        self._thumb.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._animation = QPropertyAnimation(self._thumb, b'geometry', self)
        self._animation.setDuration(160)
        self._animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.buttons = {}
        for index, (mode, label) in enumerate((('keyboard', t('toolbar.sim_keyboard')),
                                               ('gamepad', t('toolbar.sim_gamepad')))):
            button = QPushButton(label, self)
            button.setGeometry(4 + index * 68, 4, 68, 32)
            button.setFont(_make_font(get_font(), 13))
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.clicked.connect(lambda _, picked=mode: self.requested.emit(picked))
            self.buttons[mode] = button

    def set_mode(self, mode):
        target = QRect(72 if mode == 'gamepad' else 4, 4, 68, 32)
        self._animation.stop()
        if self.isVisible() and self._thumb.geometry() != target:
            self._animation.setStartValue(self._thumb.geometry())
            self._animation.setEndValue(target)
            self._animation.start()
        else:
            self._thumb.setGeometry(target)
        for key, button in self.buttons.items():
            color = AMBER_TEXT if key == mode else '#AAAAAA'
            button.setStyleSheet(f'QPushButton {{ background: transparent; color: {color}; border: none; border-radius: 6px; }}')


class _TwoWaySwitch(QFrame):
    """Same look as the 键盘 / 手柄 switch, with any two labels (语音 | 语音V2（推荐）)."""

    requested = pyqtSignal(str)

    def __init__(self, options, parent=None):
        super().__init__(parent)
        self.setObjectName('two_way_switch')
        font = _make_font(get_font(), 13)
        from PyQt6.QtGui import QFontMetrics
        fm = QFontMetrics(font)
        self._widths = [max(68, fm.horizontalAdvance(label) + 28) for _, label in options]
        self.setFixedSize(sum(self._widths) + 8, 40)
        self.setStyleSheet(f'QFrame#two_way_switch {{ background: {RECESSED_BG}; border: none; border-radius: 8px; }}')
        self._thumb = QFrame(self)
        self._thumb.setStyleSheet(f'background: {C_AMBER}; border: none; border-radius: 6px;')
        self._thumb.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._animation = QPropertyAnimation(self._thumb, b'geometry', self)
        self._animation.setDuration(160)
        self._animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.buttons, self._rects = {}, {}
        x = 4
        for (mode, label), w in zip(options, self._widths):
            button = QPushButton(label, self)
            button.setGeometry(x, 4, w, 32)
            button.setFont(font)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.clicked.connect(lambda _, picked=mode: self.requested.emit(picked))
            self.buttons[mode] = button
            self._rects[mode] = QRect(x, 4, w, 32)
            x += w
        self._thumb.setGeometry(next(iter(self._rects.values())))

    def set_mode(self, mode):
        target = self._rects.get(mode) or next(iter(self._rects.values()))
        self._animation.stop()
        if self.isVisible() and self._thumb.geometry() != target:
            self._animation.setStartValue(self._thumb.geometry())
            self._animation.setEndValue(target)
            self._animation.start()
        else:
            self._thumb.setGeometry(target)
        for key, button in self.buttons.items():
            color = AMBER_TEXT if key == mode else '#AAAAAA'
            button.setStyleSheet(f'QPushButton {{ background: transparent; color: {color}; border: none; border-radius: 6px; }}')


class _CheckIndicator(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(20, 20)
        self.checked = False
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor(C_AMBER if self.checked else '#AAAAAA'), 1.5))
        painter.setBrush(QColor(C_AMBER) if self.checked else Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(2, 2, 16, 16, SMALL_RADIUS, SMALL_RADIUS)
        if self.checked:
            painter.setPen(QPen(QColor(AMBER_TEXT), 2.0, Qt.PenStyle.SolidLine,
                                Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            painter.drawLine(6, 10, 9, 13)
            painter.drawLine(9, 13, 14, 7)


class _ComponentToggle(_IconTextBtn):
    """Singleton entry: gray button, an empty / checked indicator, original signal."""

    def __init__(self, text, width, parent=None):
        super().__init__('', '', text, C_GRAY, C_GRAY_H, width=width, parent=parent)
        if self._icon_lbl:
            self.layout().removeWidget(self._icon_lbl)
            self._icon_lbl.deleteLater()
            self._icon_lbl = None
        self._indicator = _CheckIndicator(self)
        # 与图标标签一样参与分配余宽, 文字位置与其他组件按钮一致
        slot = QWidget(self)
        slot.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        slot_lay = QHBoxLayout(slot)
        slot_lay.setContentsMargins(0, 0, 0, 0)
        slot_lay.addWidget(self._indicator, 0, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.layout().insertWidget(0, slot)
        self.setCheckable(True)

    def set_colors(self, background, hover):
        super().set_colors(C_GRAY, C_GRAY_H)

    def set_icon_text(self, icon, fallback=None):
        checked = icon == '\uE73E'
        self.setChecked(checked)
        self._indicator.checked = checked
        self._indicator.update()


class _InputTabs(QWidget):
    """输入形态标签栏: 与「键盘 / 手柄」切换同款的分段控件, 选中项琥珀黄。

    槽内最前面是一段固定琥珀色的说明文字 (prefix); 每个标签带图标。图标写在按钮
    文字里, 字体回退到图标字体, 因此颜色随选中态 (黑 / 灰) 自动变化。
    """

    changed = pyqtSignal(str)

    def __init__(self, tabs, parent=None, prefix=''):
        super().__init__(parent)
        from views.ui_components import SegmentedControl
        self.buttons = {}
        font = _make_font(get_font(), 14, bold=True)
        if _ICON_FONT:
            font.setFamilies([get_font(), _ICON_FONT])
        width = 0
        for key, icon, text in tabs:
            label = f"{icon}  {text}" if (_ICON_FONT and icon) else text
            button = QPushButton(label)
            button.setFont(font)
            button.setCheckable(True)
            button.setFixedHeight(32)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.clicked.connect(lambda _, picked=key: self._pick(picked))
            self.buttons[key] = button
            width = max(width, button.fontMetrics().horizontalAdvance(label) + 40)
        self._control = SegmentedControl(self.buttons, self)
        prefix_width = 0
        self.prefix_label = None
        if prefix:
            self.prefix_label = QLabel(prefix, self._control)
            self.prefix_label.setFont(_make_font(get_font(), 13, bold=True))
            self.prefix_label.setStyleSheet(f'color: {AMBER_BG}; background: transparent; padding: 0 12px 0 10px;')
            self.prefix_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            self._control.layout().insertWidget(0, self.prefix_label)
            prefix_width = self.prefix_label.sizeHint().width()
            self.prefix_label.setFixedWidth(prefix_width)   # 不参与分配余宽, 紧贴第一个标签
        self._control.setFixedWidth(prefix_width + width * len(tabs) + 8)   # 各格等宽, 按最长文字
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self._control)
        row.addStretch()
        self.current = tabs[0][0]
        self.set_current(self.current)

    def _pick(self, key):
        changed = key != self.current
        self.set_current(key)
        if changed:
            self.changed.emit(key)

    def set_current(self, key):
        if key not in self.buttons:
            key = next(iter(self.buttons))
        self.current = key
        for name, button in self.buttons.items():
            button.setChecked(name == key)
        self._control.set_selected(key)


INPUT_TABS = ('mouse', 'voice', 'keyboard', 'gamepad', 'camera')    # 顺序 = 下面页面的顺序


class _FeedbackBtn(QPushButton):
    """灰色小按钮 (第二行右侧): 「问题反馈」有新回复时文字右边一个圆圈数字; 「AI 接入」同样式、不带数字。"""

    def __init__(self, parent=None, text=None, tip=None):
        super().__init__(parent)
        self._tip = tip
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(32)
        self.setStyleSheet(f"QPushButton {{ background: {C_GRAY}; border: none; border-radius: {INNER_RADIUS}px; }} "
                           f"QPushButton:hover {{ background: {C_GRAY_H}; }}")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 0, 10, 0)
        lay.setSpacing(6)
        self._text = QLabel(text or ui_text('问题反馈', 'Feedback'))
        self._text.setFont(_make_font(get_font(), 13))
        self._text.setStyleSheet("color: #CCC; background: transparent;")
        self._text.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        lay.addWidget(self._text)
        self._badge = QLabel('')
        self._badge.setFixedHeight(18)
        self._badge.setMinimumWidth(18)
        self._badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._badge.setFont(_make_font(get_font(), 11, bold=True))
        self._badge.setStyleSheet(f"color: {AMBER_TEXT}; background: {AMBER_BG}; border-radius: 9px; padding: 0 5px;")
        self._badge.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._badge.hide()
        lay.addWidget(self._badge)
        self.count = 0

    def set_count(self, count: int):
        self.count = max(0, int(count or 0))
        self._badge.setText(str(self.count) if self.count < 100 else '99+')
        self._badge.setVisible(self.count > 0)
        if self._tip:
            self.setToolTip(self._tip)
        else:
            self.setToolTip(ui_text(f'开发者回复了你的 {self.count} 条反馈', f'The developer replied to {self.count} of your feedback threads')
                            if self.count else ui_text('遇到问题或有建议，告诉开发者', 'Tell the developer about a problem or an idea'))
        self.updateGeometry()

    def sizeHint(self):
        lay = self.layout()
        s = lay.sizeHint()
        return QSize(s.width(), 32)


# ═══════════════════════════════════════════════════════════════
class EditToolbar(QWidget):
    """编辑模式工具栏 — 浮动在场景底部"""

    # 信号
    add_button_clicked = pyqtSignal()
    add_profile_switch_clicked = pyqtSignal()
    add_center_band_clicked = pyqtSignal()
    voice_clicked = pyqtSignal()             # 「语音」: 语音映射 (旧版编辑器)
    voice_mode_change_requested = pyqtSignal(str)   # 'v1' 语音 | 'v2' 语音V2（推荐）
    voice_test_clicked = pyqtSignal(str)     # 测试弹窗 (各版本各自一个): 'v1' | 'v2'
    voice2_mapping_clicked = pyqtSignal()    # 语音V2: 语音映射 (本方案)
    voice2_library_clicked = pyqtSignal()    # 语音V2: 语音库 (全局)
    voice2_download_clicked = pyqtSignal()   # 语音V2: 模型包未安装 → 下载
    voice_mic_changed = pyqtSignal(object)   # 语音页右侧选麦克风: 设备名 | None (系统默认)
    keyboard_clicked = pyqtSignal()
    key_remap_clicked = pyqtSignal()
    my_keyboard_clicked = pyqtSignal()       # 键盘辅助输入 → 我的键盘 (物理键盘总览)
    zone_remap_clicked = pyqtSignal()        # 键盘辅助输入 → 区域映射
    run_clicked = pyqtSignal()
    wheel_clicked = pyqtSignal()
    opacity_changed = pyqtSignal(float)
    scene_scale_changed = pyqtSignal(int)   # 百分比 50-200
    profile_clicked = pyqtSignal()
    settings_clicked = pyqtSignal()
    minimize_clicked = pyqtSignal()
    quit_clicked = pyqtSignal()
    moved = pyqtSignal()  # 工具栏被拖拽移动时发出，用于同步软键盘位置
    sim_mode_change_requested = pyqtSignal(str)  # 'keyboard' | 'gamepad'
    # 手柄模式按钮添加 (+手柄键 / +摇杆) + 方向盘 toggle
    add_gp_button_clicked = pyqtSignal()
    add_gp_stick_clicked = pyqtSignal()
    gp_wheel_toggle_clicked = pyqtSignal()   # 方向盘 toggle (单例: 显/隐)
    input_tab_changed = pyqtSignal(str)      # 'mouse' | 'keyboard' | 'gamepad' (仅界面归类, 不影响运行)
    gamepad_assist_clicked = pyqtSignal(str) # 当前状态: missing (去开启) | reboot (重新检测) | ready (手柄管理)
    gyro_settings_clicked = pyqtSignal()     # 驱动就绪后的第二个按钮「陀螺仪设置」
    camera_assist_clicked = pyqtSignal(str)  # 摄像头辅助: missing / incompatible (下载组件) | ready (摄像头设置)
    feedback_clicked = pyqtSignal()          # 「问题反馈」 → 设置 → 问题反馈
    ai_clicked = pyqtSignal()                # 「AI 接入」 → 设置 → AI 接入
    camera_mode_changed = pyqtSignal(str)    # 摄像头辅助: 'always' 一直响应 | 'combo' 复合操作
    camera_mode_help_clicked = pyqtSignal()  # 开关后的「这是什么？」

    def __init__(self, parent=None):
        super().__init__(parent)
        _detect_icon_font()

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)

        self._wheel_on = False
        self._drag_pos = None
        self._sim_mode = 'keyboard'  # 'keyboard' | 'gamepad'
        self._tip = ToolbarTipWidget()
        self._status_tip = ''            # 常驻状态提示 (如「已选中…」); 悬停按钮时临时让位给按钮说明
        self._hovering_tip = False
        self._init_ui()
        self._position_toolbar()

    # ── UI 构建 ──────────────────────────────────────────────

    def _init_ui(self):
        from PyQt6.QtWidgets import QStackedWidget, QSizePolicy
        from views.ui_components import ui_text
        fn = get_font()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        container = QFrame()
        container.setObjectName("et_container")
        container.setStyleSheet(f"QFrame#et_container {{ background: {C_PANEL}; border: none; border-radius: {OUTER_RADIUS}px; }}")
        outer.addWidget(container)
        main = QVBoxLayout(container)
        main.setContentsMargins(12, 12, 12, 12)
        main.setSpacing(12)
        header = QHBoxLayout()
        header.setSpacing(10)
        grip = _DragHandle()
        grip.setFixedWidth(24)
        grip.setCursor(Qt.CursorShape.SizeAllCursor)
        header.addWidget(grip)
        self._profile_btn = self._build_profile_btn(fn)
        self._profile_btn.setFixedWidth(240)
        self._prof_name_lbl.setMinimumWidth(0)
        self._prof_name_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._profile_full_name = "Default"
        self._profile_btn.setToolTip(t("tooltip.profiles"))
        self._install_tip(self._profile_btn)
        header.addWidget(self._profile_btn)

        self._switch_btn = _IconTextBtn('\uE710', '+', ui_text('切换键', 'Switch Key'), C_GRAY, C_GRAY_H)
        if self._switch_btn._icon_lbl:
            self._switch_btn._icon_lbl.setFont(_make_font(_ICON_FONT or fn, 24))
        self._switch_btn.clicked.connect(self.add_profile_switch_clicked.emit)
        self._switch_btn.setToolTip(t('profile_switch.entry_tip'))
        self._install_tip(self._switch_btn)

        def slider_group(label, color, low, high, value, callback):
            widget = QWidget()
            widget.setMinimumWidth(125)
            column = QVBoxLayout(widget)
            column.setContentsMargins(0, 0, 0, 0)
            column.setSpacing(0)
            row = QHBoxLayout()
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(8)
            column.addLayout(row)
            text = QLabel(label)
            text.setFont(_make_font(fn, 12))
            text.setStyleSheet("color: #AAA; background: transparent;")
            row.addWidget(text)
            row.addStretch()
            slider = QSlider(Qt.Orientation.Horizontal)
            slider.setRange(low, high)
            slider.setValue(value)
            slider.setFixedHeight(24)
            slider.setMinimumWidth(54)
            slider.setStyleSheet(f"QSlider::groove:horizontal {{ background: {RECESSED_BG}; height: 6px; border-radius: 3px; }} QSlider::sub-page:horizontal {{ background: {color}; border-radius: 3px; }} QSlider::add-page:horizontal {{ background: {RECESSED_BG}; border-radius: 3px; }} QSlider::handle:horizontal {{ background: #DDD; border: none; width: 16px; height: 16px; margin: -5px 0; border-radius: 8px; }}")
            slider.valueChanged.connect(callback)
            column.addWidget(slider)
            number = QLabel(f"{value}%")
            number.setFixedWidth(40)
            number.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            number.setFont(_make_font(fn, 13))
            number.setStyleSheet(f"color: {color}; background: transparent;")
            row.addWidget(number)
            header.addWidget(widget, 1)
            return slider, number

        self._slider, self._val_lbl = slider_group(t("toolbar.opacity"), C_AMBER, 10, 90, 75, self._on_opacity)
        self._scale_slider, self._scale_val_lbl = slider_group(t("toolbar.scale"), C_AMBER, 50, 200, 100, self._on_scale_changed)
        self._scale_slider.setSingleStep(10)
        self._scale_slider.setPageStep(10)
        header.addWidget(_VSep())
        for icon, fallback, signal, tip in [
            ("\uE921", "_", self.minimize_clicked, "tooltip.minimize"),
            ("\uE713", "⚙", self.settings_clicked, "tooltip.settings"),
            ("\uE711", "×", self.quit_clicked, "tooltip.quit")]:
            button = self._build_sq_btn(icon, fallback, C_CLOSE if tip == "tooltip.quit" else C_GRAY,
                                        C_CLOSE_H if tip == "tooltip.quit" else C_GRAY_H, "#CCC", signal)
            button.setToolTip(t(tip))
            self._install_tip(button)
            header.addWidget(button)
        main.addLayout(header)
        line = QFrame()
        line.setFixedHeight(1)
        line.setStyleSheet("background: #444;")
        main.addWidget(line)
        # 下半区: 第一行输入形态标签; 第二行 [灰色分割线 | 当前标签内容 | 分割线 | 版本号 + 启动]
        lower = QVBoxLayout()
        lower.setSpacing(10)
        # 五个标签等宽 (按最长的「摄像头辅助」, 见 _InputTabs); 2026-12-04 鼠标和语音拆开
        self._input_tabs = _InputTabs([
            ('mouse', '\uE962', ui_text('鼠标辅助', 'Mouse')),
            ('voice', '\uE720', ui_text('语音辅助', 'Voice')),
            ('keyboard', '\uE765', ui_text('键盘辅助', 'Keyboard')),
            ('gamepad', '\uE7FC', ui_text('手柄辅助', 'Gamepad')),
            ('camera', '\uE722', ui_text('摄像头辅助', 'Camera')),
        ], prefix=ui_text('你的硬件是', 'Your hardware'))
        self._input_tabs.changed.connect(self._on_input_tab_picked)
        # 同一行最右边: 灰色「问题反馈」(有新回复时带圆圈数字)
        tabs_row = QHBoxLayout()
        tabs_row.setContentsMargins(0, 0, 0, 0)
        tabs_row.setSpacing(8)
        tabs_row.addWidget(self._input_tabs, 1)
        self._ai_btn = _FeedbackBtn(text=ui_text('AI 接入', 'AI'), tip=ui_text(
            '让你自己的 AI 助手帮你设置蛋挞', 'Let your own AI assistant set TEGG Touch up'))
        self._ai_btn.set_count(0)
        self._ai_btn.clicked.connect(self.ai_clicked.emit)
        tabs_row.addWidget(self._ai_btn, 0, Qt.AlignmentFlag.AlignVCenter)
        self._feedback_btn = _FeedbackBtn()
        self._feedback_btn.set_count(0)
        self._feedback_btn.clicked.connect(self.feedback_clicked.emit)
        tabs_row.addWidget(self._feedback_btn, 0, Qt.AlignmentFlag.AlignVCenter)
        lower.addLayout(tabs_row)
        content = QHBoxLayout()
        content.setSpacing(8)
        self._content_divider = _VSep()          # 灰色竖线: 下面是当前标签的内容
        content.addWidget(self._content_divider)
        self._input_stack = QStackedWidget()
        content.addWidget(self._input_stack, 1)

        def new_page():
            widget = QWidget()
            row = QHBoxLayout(widget)
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(8)
            self._input_stack.addWidget(widget)
            return row

        groups = new_page()

        remap = _IconTextBtn("\uE8AB", "⇄", t("toolbar.key_remap"), C_GRAY, C_GRAY_H)
        self._component_width = max(108, remap.sizeHint().width() + 8)
        self._switch_btn.setFixedWidth(max(self._component_width, self._switch_btn.sizeHint().width()))
        remap.setFixedWidth(self._component_width)
        self._remap_btn = remap

        def group(title, width=None):
            widget = QWidget()
            if width:
                widget.setFixedWidth(width)
            col = QVBoxLayout(widget)
            col.setContentsMargins(0, 0, 0, 0)
            col.setSpacing(8)
            text = QLabel(title)
            text.setFixedHeight(18)
            text.setFont(_make_font(fn, 12))
            text.setStyleSheet("color: #AAA; background: transparent;")
            col.addWidget(text)
            row = QHBoxLayout()
            row.setSpacing(8)
            col.addLayout(row)
            return widget, row

        self._mode_group, mode = group(ui_text("添加虚拟按键，用鼠标触发键盘", "Add virtual keys, triggered by the mouse"), 144 + 3 * self._component_width + 24)
        self._mode_switch = _ModeSwitch()
        self._mode_switch.requested.connect(self._on_sim_mode_picked)
        self._mode_buttons = self._mode_switch.buttons
        mode.addWidget(self._mode_switch)
        self._mode_stack = QStackedWidget()
        self._mode_stack.setFixedHeight(40)
        mode.addWidget(self._mode_stack, 1)
        for specs in [
            [("_add_kb_btn", "toolbar.add_button", self.add_button_clicked.emit, "＋"),
             ("_cb_btn", "toolbar.add_center_band", self.add_center_band_clicked.emit, "＋"),
             ("_wheel_btn", "toolbar.center_wheel", self._on_wheel_toggle, "▣")],
            [("_add_gp_btn", "toolbar.add_gp_button", self.add_gp_button_clicked.emit, "＋"),
             ("_add_stick_btn", "toolbar.add_gp_stick", self.add_gp_stick_clicked.emit, "＋"),
             ("_wheel_gp_btn", "toolbar.toggle_gp_wheel", self._on_gp_wheel_toggle, "▣")]]:
            page = QWidget()
            row = QHBoxLayout(page)
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(8)
            for attr, label, callback, icon in specs:
                if attr in ('_wheel_btn', '_wheel_gp_btn'):
                    button = _ComponentToggle(t(label), self._component_width)
                else:
                    button = _IconTextBtn('\uE710', '+', t(label), C_GRAY, C_GRAY_H, width=self._component_width)
                    if button._icon_lbl:
                        button._icon_lbl.setFont(_make_font(_ICON_FONT or fn, 24))
                button.clicked.connect(callback)
                button.setToolTip(t(label))
                self._install_tip(button)
                button.set_colors(C_GRAY, C_GRAY_H)
                setattr(self, attr, button)
                row.addWidget(button)
            self._mode_stack.addWidget(page)
        self._wheel_gp_on = False
        groups.addWidget(self._mode_group)
        groups.addWidget(_VSep())
        keys_widget, keys = group(t("toolbar.keyboard"), self._component_width)
        self._keyboard_btn = _IconTextBtn("\uE765", "⌨", ui_text("打开", "Show"), C_GRAY, C_GRAY_H, width=self._component_width)
        self._keyboard_btn.clicked.connect(self.keyboard_clicked.emit)
        self._keyboard_btn.setToolTip(t("tooltip.keyboard"))
        self._install_tip(self._keyboard_btn)
        keys.addWidget(self._keyboard_btn)
        groups.addWidget(keys_widget)
        groups.addWidget(_VSep())
        switch_widget, switch_row = group(t('profile_switch.entry'), self._component_width)
        switch_row.addWidget(self._switch_btn)
        groups.addWidget(switch_widget)
        groups.addStretch()

        # 语音辅助: 「语音 | 语音V2（推荐）」切换 (同鼠标页「键盘 / 手柄」), 右侧按钮随版本变化
        voice_page = new_page()
        self._voice_group, voice = group(ui_text("说出口令触发按键", "Say a phrase to trigger keys"))
        self._voice_status_lbl = self._voice_group.layout().itemAt(0).widget()
        self._voice_mode = 'v1'
        self._voice2_state = 'missing'
        self._voice_switch = _TwoWaySwitch((('v1', ui_text('语音', 'Voice')),
                                            ('v2', ui_text('语音V2（推荐）', 'Voice V2 (recommended)'))))
        self._voice_switch.requested.connect(self.voice_mode_change_requested.emit)
        voice.addWidget(self._voice_switch)
        self._voice_stack = QStackedWidget()
        self._voice_stack.setFixedHeight(40)
        voice.addWidget(self._voice_stack, 1)

        def voice_btn(icon, fb, text, tip, slot):
            b = _IconTextBtn(icon, fb, text, C_GRAY, C_GRAY_H, width=self._component_width)
            b.setFixedWidth(max(self._component_width, b.sizeHint().width() + 8))
            b.clicked.connect(slot)
            b.setToolTip(tip)
            self._install_tip(b)
            return b

        def voice_row(buttons):
            page = QWidget()
            row = QHBoxLayout(page)
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(8)
            for b in buttons:
                row.addWidget(b)
            row.addStretch()
            self._voice_stack.addWidget(page)

        self._voice_btn = voice_btn("\uE8FD", "\u2261", ui_text('语音映射', 'Voice Mapping'),
                                    ui_text('设置语音口令和对应的按键', 'Edit voice phrases and their keys'),
                                    self.voice_clicked.emit)
        self._voice_test_btn = voice_btn("\uE9D9", "\u25B6", ui_text('测试', 'Test'),
                                         ui_text('识别语言、延迟等设置，并测试当前口令', 'Recognition settings and a live test of your phrases'),
                                         lambda: self.voice_test_clicked.emit('v1'))
        voice_row([self._voice_btn, self._voice_test_btn])
        self._voice2_map_btn = voice_btn("\uE8FD", "\u2261", ui_text('语音映射', 'Voice Mapping'),
                                         ui_text('本方案里每句口令对应的按键', 'Which key each phrase triggers in this profile'),
                                         self.voice2_mapping_clicked.emit)
        self._voice2_lib_btn = voice_btn("\uE8F1", "\u266B", ui_text('语音库', 'Voice Library'),
                                         ui_text('所有方案共用的口令和你的录音', 'Phrases and your recordings, shared by every profile'),
                                         self.voice2_library_clicked.emit)
        self._voice2_test_btn = voice_btn("\uE9D9", "\u25B6", ui_text('测试', 'Test'),
                                          ui_text('试说口令，调整灵敏度，标记认对 / 认错', 'Try phrases, adjust sensitivity, mark right / wrong'),
                                          lambda: self.voice_test_clicked.emit('v2'))
        voice_row([self._voice2_map_btn, self._voice2_lib_btn, self._voice2_test_btn])
        self._voice2_dl_btn = voice_btn("\uE896", "\u2193", ui_text('下载模型包', 'Download Model Pack'),
                                        ui_text('语音V2 需要先下载模型包（约 80 MB）', 'Voice V2 needs its model pack (about 80 MB)'),
                                        self.voice2_download_clicked.emit)
        voice_row([self._voice2_dl_btn])
        # 左组宽度 = 最宽的一页 (QStackedWidget 按最宽页算 = 语音V2 三个按钮), 各模式相同;
        # 竖线 + 麦克风撑满剩下的宽度 → 切「语音 / 语音V2」时竖线和麦克风一像素不动, V2 页刚好撑满
        voice_page.addWidget(self._voice_group, 0)
        self._voice_mic_sep = _VSep()
        voice_page.addWidget(self._voice_mic_sep)
        from views.voice2_widgets import MicPanel
        self._mic_panel = MicPanel(fn)
        self._mic_panel.device_changed.connect(self.voice_mic_changed.emit)
        voice_page.addWidget(self._mic_panel, 1, Qt.AlignmentFlag.AlignTop)
        self._refresh_voice_visual()

        # 键盘辅助输入: 目前只有键盘映射 (功能不变, 从软键盘旁边挪过来)
        keyboard_page = new_page()
        remap_widget, remap_row = group(ui_text('在蛋挞运行时改变键值', 'Change key values while TEGG Touch runs'))
        self._my_keyboard_btn = _IconTextBtn("\uE765", "⌨", ui_text('我的键盘', 'My Keyboard'),
                                             C_GRAY, C_GRAY_H, width=self._component_width)
        self._my_keyboard_btn.setFixedWidth(max(self._component_width,
                                                self._my_keyboard_btn.sizeHint().width() + 8))
        self._my_keyboard_btn.clicked.connect(self.my_keyboard_clicked.emit)
        self._my_keyboard_btn.setToolTip(ui_text('查看哪些物理按键在运行时会改变，点击按键可编辑',
                                                 'See which physical keys change while running; click a key to edit'))
        self._install_tip(self._my_keyboard_btn)
        remap_row.addWidget(self._my_keyboard_btn)
        remap.clicked.connect(self.key_remap_clicked.emit)
        remap.setToolTip(t("tooltip.key_remap"))
        self._install_tip(remap)
        remap_row.addWidget(remap)
        self._zone_remap_btn = _IconTextBtn("\uE8A9", "▦", ui_text('区域映射', 'Zone Remap'),
                                            C_GRAY, C_GRAY_H, width=self._component_width)
        self._zone_remap_btn.setFixedWidth(max(self._component_width,
                                               self._zone_remap_btn.sizeHint().width() + 8))
        self._zone_remap_btn.clicked.connect(self.zone_remap_clicked.emit)
        self._zone_remap_btn.setToolTip(ui_text('把一片按键设成同一个键值，按到区域里任意一个键都算',
                                                'Make a patch of keys act as one key; any key in the zone counts'))
        self._install_tip(self._zone_remap_btn)
        remap_row.addWidget(self._zone_remap_btn)
        remap_row.addStretch()
        keyboard_page.addWidget(remap_widget)
        keyboard_page.addStretch()

        # 手柄辅助输入: 一个按钮随驱动状态变化 (开启 → 重新检测 → 手柄管理), 上方一行状态说明
        gamepad_page = new_page()
        gp_widget, gp_row = group('')
        self._gp_status_lbl = gp_widget.layout().itemAt(0).widget()
        self._gp_map_btn = _IconTextBtn("\uE7FC", "GP", '', C_GRAY, C_GRAY_H, width=self._component_width)
        self._gp_map_btn.clicked.connect(lambda: self.gamepad_assist_clicked.emit(self._gp_state))
        self._install_tip(self._gp_map_btn)
        gp_row.addWidget(self._gp_map_btn)
        # 陀螺仪设置: 只在驱动就绪 (ready) 时出现, 紧跟手柄设置
        self._gyro_btn = _IconTextBtn("\uE7AD", "\u21BB", ui_text('陀螺仪设置', 'Gyro Settings'),
                                      C_GRAY, C_GRAY_H, width=self._component_width)
        self._gyro_btn.setFixedWidth(max(self._component_width, self._gyro_btn.sizeHint().width() + 8))
        self._gyro_btn.clicked.connect(self.gyro_settings_clicked.emit)
        self._gyro_btn.setToolTip(ui_text('用 PS5 / PS4 / Switch Pro 等手柄的陀螺仪瞄准、倾斜或甩动触发按键',
                                          'Use the gyro of PS5 / PS4 / Switch Pro controllers to aim, tilt or shake'))
        self._install_tip(self._gyro_btn)
        gp_row.addWidget(self._gyro_btn)
        gp_row.addStretch()
        gamepad_page.addWidget(gp_widget)
        gamepad_page.addStretch()

        # 摄像头辅助: 一个按钮随补充包状态变化 (下载组件 → 摄像头设置), 上方一行状态说明
        camera_page = new_page()
        cam_widget, cam_row = group('')
        self._cam_status_lbl = cam_widget.layout().itemAt(0).widget()
        self._cam_btn = _IconTextBtn("\uE722", "CAM", '', C_GRAY, C_GRAY_H, width=self._component_width)
        self._cam_btn.clicked.connect(lambda: self.camera_assist_clicked.emit(self._cam_state))
        self._install_tip(self._cam_btn)
        cam_row.addWidget(self._cam_btn)
        cam_row.addStretch()
        camera_page.addWidget(cam_widget)
        # 第二块 (组件装好后才显示): 「操作模式 这是什么？」 一行, 下面是「一直响应 | 复合操作」开关
        self._cam_mode_sep = _VSep()
        camera_page.addWidget(self._cam_mode_sep)
        self._cam_mode_group = QWidget()
        mode_col = QVBoxLayout(self._cam_mode_group)
        mode_col.setContentsMargins(0, 0, 0, 0)
        mode_col.setSpacing(8)
        mode_title = QHBoxLayout()
        mode_title.setSpacing(6)
        mode_label = QLabel(ui_text('操作模式', 'Mode'))
        mode_label.setFixedHeight(18)
        mode_label.setFont(_make_font(fn, 12))
        mode_label.setStyleSheet("color: #AAA; background: transparent;")
        mode_title.addWidget(mode_label)
        from views.ui_components import SegmentedControl
        self._cam_mode_btns = {}
        for key, (zh, en) in (('always', ('一直响应', 'Always on')), ('combo', ('复合操作', 'Combined'))):
            button = QPushButton(ui_text(zh, en))
            button.setFont(_make_font(fn, 13, bold=True))
            button.setFixedHeight(32)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setToolTip(ui_text('一直响应：摄像头不管真鼠标；复合操作：真鼠标在动时摄像头暂停，松开鼠标后接管',
                                      'Always on: the camera ignores the real mouse. Combined: it pauses while the mouse moves.'))
            button.clicked.connect(lambda _=False, picked=key: self._on_camera_mode_picked(picked))
            self._cam_mode_btns[key] = button
        self._cam_mode = SegmentedControl(self._cam_mode_btns)
        self._cam_mode.setFixedWidth(max(196, max(b.fontMetrics().horizontalAdvance(b.text()) for b in self._cam_mode_btns.values()) * 2 + 48))
        self._cam_mode_value = 'combo'
        self._cam_mode.set_selected('combo')
        self._cam_mode_help = QPushButton(ui_text('这是什么？', 'What is this?'))
        self._cam_mode_help.setFont(_make_font(fn, 12))
        self._cam_mode_help.setFixedHeight(18)
        self._cam_mode_help.setCursor(Qt.CursorShape.PointingHandCursor)
        self._cam_mode_help.setStyleSheet(f'QPushButton {{ color: {AMBER_BG}; background: transparent; border: none; '
                                          f'text-decoration: underline; padding: 0; }}')
        self._cam_mode_help.clicked.connect(self.camera_mode_help_clicked.emit)
        mode_title.addWidget(self._cam_mode_help)
        mode_title.addStretch()
        mode_col.addLayout(mode_title)
        mode_row = QHBoxLayout()
        mode_row.addWidget(self._cam_mode)
        mode_row.addStretch()
        mode_col.addLayout(mode_row)
        camera_page.addWidget(self._cam_mode_group)
        camera_page.addStretch()

        self._launch_separator = _VSep()
        content.addWidget(self._launch_separator)
        # 版本号与各组小标题同一行 (同高 18px, 间距 8px), 贴着启动按钮顶部, 右对齐
        launch_col = QVBoxLayout()
        launch_col.setContentsMargins(0, 0, 0, 0)
        launch_col.setSpacing(8)
        self._brand_label = QLabel(f"{ui_text('蛋挞', 'TEGG Touch')} v{APP_VERSION}")
        self._brand_label.setFixedHeight(18)
        self._brand_label.setFont(_make_font(fn, 12))
        self._brand_label.setStyleSheet("color: #AAA; background: transparent;")
        self._brand_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        launch_col.addWidget(self._brand_label)
        # 与分段控件选中项同一种琥珀黄 (原来的 #D97706 偏橙)
        run = _IconTextBtn("\uE768", "▶", t("toolbar.start"), AMBER_BG, AMBER_HOVER, fg=AMBER_TEXT)
        run.setMinimumWidth(max(96, self._component_width + 16))   # 主操作比组件按钮宽
        self._run_btn = run
        run.clicked.connect(self.run_clicked.emit)
        run.setToolTip(t("tooltip.start"))
        self._install_tip(run)
        launch_col.addWidget(run)
        launch_col.addStretch()
        content.addLayout(launch_col)
        lower.addLayout(content)
        main.addLayout(lower)
        self._refresh_mode_visual()
        self.set_gamepad_assist_state('missing')
        self.set_camera_assist_state('missing')

    # ── 输入形态标签 ─────────────────────────────────────────

    def _on_input_tab_picked(self, tab: str):
        self._input_stack.setCurrentIndex(INPUT_TABS.index(tab))
        self.input_tab_changed.emit(tab)

    def set_gamepad_assist_state(self, state: str, enabled: bool = False):
        """手柄辅助输入标签: missing=需装驱动 / reboot=待重启 / ready=可设置映射。"""
        from views.ui_components import ui_text
        self._gp_state = state if state in ('missing', 'reboot', 'ready') else 'missing'
        if self._gp_state == 'missing':
            status = ui_text('摇杆转按键键值，重定义手柄操作 · 需要先安装驱动',
                             'Sticks to key values, redefine your controller · drivers needed')
            label, icon, tip = ui_text('开启', 'Turn On'), '\uE7FC', ui_text(
                '安装所需驱动并开启手柄辅助输入', 'Install the drivers and turn on Gamepad Assist')
        elif self._gp_state == 'reboot':
            status = ui_text('摇杆转按键键值，重定义手柄操作 · 如果未生效，需要重启电脑',
                             'Sticks to key values, redefine your controller · restart if it does not take effect')
            label, icon, tip = ui_text('重新检测', 'Check Again'), '\uE72C', ui_text(
                '点这里确认驱动是否已生效；如果未生效，需要重启电脑', 'Click to check the drivers; if they do not work, restart the computer')
        else:
            status = (ui_text('摇杆转按键键值，重定义手柄操作 · 本方案已启用',
                              'Sticks to key values, redefine your controller · on in this profile')
                      if enabled else
                      ui_text('摇杆转按键键值，重定义手柄操作 · 本方案未启用',
                              'Sticks to key values, redefine your controller · off in this profile'))
            label, icon, tip = ui_text('手柄设置', 'Gamepad Map'), '\uE7FC', ui_text(
                '为每个手柄设置摇杆方向和按键的映射', 'Map stick directions and buttons for each controller')
        self._gp_status_lbl.setText(status)
        self._gp_map_btn.set_label(label)
        self._gp_map_btn.set_icon_text(icon, 'GP')
        self._gp_map_btn.setToolTip(tip)
        self._gyro_btn.setVisible(self._gp_state == 'ready')

    def set_camera_assist_state(self, state: str, enabled: bool = False):
        """摄像头辅助标签: missing=补充包未下载 / incompatible=要更新补充包 / ready=可设置。"""
        from views.ui_components import ui_text
        self._cam_state = state if state in ('missing', 'incompatible', 'ready') else 'missing'
        summary = ui_text('俯拍摄像头看手：手势按键、空气鼠标、手移动出 WASD',
                          'Overhead camera: gestures to keys, air mouse, hand moves to WASD')
        if self._cam_state == 'missing':
            status = summary + ui_text(' · 需要先下载组件', ' · component needed')
            label, icon, tip = ui_text('下载组件', 'Download'), '\uE896', ui_text(
                '下载摄像头辅助组件（约 42 MB），下载后才能使用', 'Download the Camera Assist component (about 42 MB)')
        elif self._cam_state == 'incompatible':
            status = summary + ui_text(' · 组件需要更新', ' · component needs an update')
            label, icon, tip = ui_text('更新组件', 'Update'), '\uE896', ui_text(
                '已装的组件和这个版本的蛋挞不匹配，重新下载',
                'The installed component does not match this version; download it again')
        else:
            status = summary + (ui_text(' · 本方案已启用', ' · on in this profile') if enabled
                                else ui_text(' · 本方案未启用', ' · off in this profile'))
            label, icon, tip = ui_text('摄像头设置', 'Camera Setup'), '\uE722', ui_text(
                '选择摄像头，设置左手、右手各做什么', 'Pick the camera and choose what each hand does')
        self._cam_status_lbl.setText(status)
        ready = self._cam_state == 'ready'
        self._cam_mode_sep.setVisible(ready)
        self._cam_mode_group.setVisible(ready)
        self._cam_btn.set_label(label)
        self._cam_btn.set_icon_text(icon, 'CAM')
        self._cam_btn.setToolTip(tip)
        # 与陀螺仪设置同法: 至少组件宽, 文字长时 (摄像头设置 / Camera Setup) 按内容放宽
        self._cam_btn.setFixedWidth(self._component_width)
        self._cam_btn.setFixedWidth(max(self._component_width, self._cam_btn.sizeHint().width() + 8))

    def _on_camera_mode_picked(self, mode: str):
        changed = mode != self._cam_mode_value
        self.set_camera_mode(mode)
        if changed:
            self.camera_mode_changed.emit(mode)

    def set_camera_mode(self, mode: str):
        """摄像头辅助模式开关: 'always' | 'combo' (按方案保存)。"""
        self._cam_mode_value = mode if mode in ('always', 'combo') else 'combo'
        self._cam_mode.set_selected(self._cam_mode_value)

    def set_feedback_unread(self, count: int):
        """「问题反馈」上的圆圈数字 = 有新回复的反馈条数 (0 隐藏)。"""
        self._feedback_btn.set_count(count)

    def set_input_tab(self, tab: str):
        """恢复上次选择的标签 (不发信号)。"""
        tab = tab if tab in INPUT_TABS else 'mouse'
        self._input_tabs.set_current(tab)
        self._input_stack.setCurrentIndex(INPUT_TABS.index(tab))

    def set_voice_mode(self, mode: str):
        """当前方案用「语音」(v1) 还是「语音V2」(v2) (不发信号)。"""
        self._voice_mode = 'v2' if mode == 'v2' else 'v1'
        self._refresh_voice_visual()

    def set_voice_mic(self, name):
        """语音页麦克风当前选择 (None = 系统默认; 不发信号)。"""
        self._mic_panel.set_current(name)

    def set_voice2_state(self, state: str):
        """语音V2 模型包: missing / incompatible (显示下载) | ready。"""
        self._voice2_state = state if state in ('missing', 'incompatible', 'ready') else 'missing'
        self._refresh_voice_visual()

    def _refresh_voice_visual(self):
        from views.ui_components import ui_text
        self._voice_switch.set_mode(self._voice_mode)
        if self._voice_mode == 'v1':
            self._voice_stack.setCurrentIndex(0)
            text = ui_text('说出口令触发按键 · 输入文字即可识别', 'Say a phrase to trigger keys · type the phrase')
        elif self._voice2_state == 'ready':
            self._voice_stack.setCurrentIndex(1)
            text = ui_text('说出口令触发按键 · 用你自己的声音识别，口音、方言也能认',
                           'Say a phrase to trigger keys · uses your own voice, any accent works')
        else:
            self._voice_stack.setCurrentIndex(2)
            text = ui_text('说出口令触发按键 · 语音V2 需要先下载模型包',
                           'Say a phrase to trigger keys · Voice V2 needs its model pack')
        self._voice_status_lbl.setText(text)

    def _refresh_mode_visual(self):
        self._mode_switch.set_mode(self._sim_mode)
        self._mode_stack.setCurrentIndex(1 if self._sim_mode == 'gamepad' else 0)

    def set_keyboard_visible(self, visible):
        from views.ui_components import ui_text
        self._keyboard_btn.set_label(ui_text("隐藏", "Hide") if visible else ui_text("打开", "Show"))

    def _elide_profile_name(self):
        metrics = self._prof_name_lbl.fontMetrics()
        self._prof_name_lbl.setText(metrics.elidedText(self._profile_full_name, Qt.TextElideMode.ElideRight, self._prof_name_lbl.width()))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, '_profile_full_name'):
            self._elide_profile_name()

    # ── 组件构建辅助 ─────────────────────────────────────────

    def _build_profile_btn(self, fn):
        """Compact profile selector with a document icon for both input modes."""
        btn = QPushButton()
        btn.setFixedHeight(40)
        btn.setMinimumWidth(220)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setStyleSheet(f"""
            QPushButton {{
                background: {C_GRAY}; border: none; border-radius: {INNER_RADIUS}px;
            }}
            QPushButton:hover {{ background: {C_GRAY_H}; }}
        """)
        btn.clicked.connect(self.profile_clicked.emit)

        lay = QHBoxLayout(btn)
        lay.setContentsMargins(14, 0, 14, 0)
        lay.setSpacing(6)

        # 图标
        if _ICON_FONT:
            ic = QLabel("\uE8A5")
            ic.setFont(_make_font(_ICON_FONT, 20))
        else:
            ic = QLabel("\U0001F4C4")
        ic.setStyleSheet("color: #E0E0E0; background: transparent;")
        ic.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        lay.addWidget(ic)

        # 名称
        self._prof_name_lbl = QLabel("Default")
        self._prof_name_lbl.setFont(_make_font(fn, 16))
        self._prof_name_lbl.setStyleSheet("color: #E0E0E0; background: transparent;")
        self._prof_name_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        lay.addWidget(self._prof_name_lbl, 1)

        # 下拉箭头
        if _ICON_FONT:
            ar = QLabel("\uE700")
            ar.setFont(_make_font(_ICON_FONT, 14))
        else:
            ar = QLabel("\u2630")
        ar.setStyleSheet("color: #AAA; background: transparent;")
        ar.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        lay.addWidget(ar)

        return btn

    def _build_sq_btn(self, icon_char, fallback, bg, bg_h, fg, signal):
        """36×36 方形图标按钮 (关于/设置/关闭)"""
        btn = QPushButton()
        btn.setFixedSize(40, 40)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        if _ICON_FONT:
            btn.setText(icon_char)
            btn.setFont(_make_font(_ICON_FONT, 20))
        else:
            btn.setText(fallback)
            btn.setFont(_make_font(get_font(), 16, bold=True))
        btn.setStyleSheet(f"""
            QPushButton {{
                background: {bg}; color: {fg}; border: none; border-radius: {INNER_RADIUS}px;
            }}
            QPushButton:hover {{ background: {bg_h}; }}
        """)
        btn.clicked.connect(signal.emit)
        return btn

    # ── 回调 ─────────────────────────────────────────────────

    def _on_wheel_toggle(self):
        self._wheel_on = not self._wheel_on
        if self._wheel_on:
            self._wheel_btn.set_colors(C_WH_ON, C_WH_ON_H)
            self._wheel_btn.set_icon_text("\uE73E", "\u2611")
        else:
            self._wheel_btn.set_colors(C_GRAY, C_GRAY_H)
            self._wheel_btn.set_icon_text("\uE739", "\u25a3")
        self.wheel_clicked.emit()

    def _on_gp_wheel_toggle(self):
        """方向盘 toggle: 翻转视觉 (玫红/灰) + emit 信号"""
        self._wheel_gp_on = not self._wheel_gp_on
        self._apply_gp_wheel_visual()
        self.gp_wheel_toggle_clicked.emit()

    def _apply_gp_wheel_visual(self):
        if self._wheel_gp_on:
            self._wheel_gp_btn.set_colors(C_WH_ON, C_WH_ON_H)
            self._wheel_gp_btn.set_icon_text("\uE73E", "\u2611")
        else:
            self._wheel_gp_btn.set_colors(C_GRAY, C_GRAY_H)
            self._wheel_gp_btn.set_icon_text("\uE739", "\u25a3")

    def set_gp_wheel_state(self, visible: bool):
        """外部同步 (启动 / 编辑器内删除等场景): 直接设状态, 不 emit 信号"""
        self._wheel_gp_on = bool(visible)
        self._apply_gp_wheel_visual()

    def _on_opacity(self, value):
        self._val_lbl.setText(f"{value}%")
        self.opacity_changed.emit(value / 100.0)

    def _on_scale_changed(self, value):
        """场景缩放滑块回调 — 吸附到 10% 步进"""
        snapped = round(value / 10) * 10
        snapped = max(50, min(200, snapped))
        if snapped != value:
            self._scale_slider.blockSignals(True)
            self._scale_slider.setValue(snapped)
            self._scale_slider.blockSignals(False)
        self._scale_val_lbl.setText(f"{snapped}%")
        self.scene_scale_changed.emit(snapped)

    def set_opacity(self, value: float):
        """外部设置透明度 (0.1~0.9)，同步滑块和标签"""
        int_val = max(10, min(90, int(value * 100)))
        self._slider.blockSignals(True)
        self._slider.setValue(int_val)
        self._slider.blockSignals(False)
        self._val_lbl.setText(f"{int_val}%")

    def set_scene_scale(self, percent: int):
        """外部设置场景缩放百分比 (50-200)，同步滑块和标签"""
        percent = max(50, min(200, round(percent / 10) * 10))
        self._scale_slider.blockSignals(True)
        self._scale_slider.setValue(percent)
        self._scale_slider.blockSignals(False)
        self._scale_val_lbl.setText(f"{percent}%")

    # ── 定位 ─────────────────────────────────────────────────

    def _position_toolbar(self):
        from PyQt6.QtWidgets import QApplication
        from PyQt6.QtCore import QRect
        _ps = QApplication.primaryScreen()
        screen = _ps.geometry() if _ps else QRect(0, 0, 1920, 1080)
        # 宽度取内容自适应与原版 TOOLBAR_WIDTH 的较大值，但不超出屏幕
        self.adjustSize()
        w = min(max(TOOLBAR_WIDTH, self.sizeHint().width()), screen.width() - 40)
        h = self.sizeHint().height()
        x = (screen.width() - w) // 2
        y = screen.height() - h - TOOLBAR_BOTTOM_MARGIN
        self.setGeometry(x, y, w, h)

    # ── 外部接口 ─────────────────────────────────────────────

    def set_profile_name(self, name: str):
        self._profile_full_name = name
        self._profile_btn.setToolTip(name + "\n" + t("tooltip.profiles"))
        self._elide_profile_name()

    def set_wheel_state(self, visible: bool):
        """同步轮盘按钮外观 — 配置加载/切换时调用"""
        self._wheel_on = visible
        if visible:
            self._wheel_btn.set_colors(C_WH_ON, C_WH_ON_H)
            self._wheel_btn.set_icon_text("\uE73E", "\u2611")
        else:
            self._wheel_btn.set_colors(C_GRAY, C_GRAY_H)
            self._wheel_btn.set_icon_text("\uE739", "\u25a3")

    # ── 模拟模式 (键盘 / 手柄) ───────────────────────────────────

    def _on_sim_mode_picked(self, mode: str):
        """模式选择 — 转发给外部决定能否切换 (手柄要先检测驱动)。"""
        if mode == self._sim_mode:
            return
        self.sim_mode_change_requested.emit(mode)

    def set_sim_mode(self, mode: str):
        """Only reflect the mode confirmed by the overlay / driver check."""
        self._sim_mode = mode if mode in ('keyboard', 'gamepad') else 'keyboard'
        self._refresh_mode_visual()

    # ── Tip 事件过滤器 ───────────────────────────────────────

    def _install_tip(self, widget):
        """为按钮安装 hover 事件过滤器，触发下方 tip 浮窗。"""
        widget.installEventFilter(self)

    def eventFilter(self, obj, event):
        from PyQt6.QtCore import QEvent
        if event.type() == QEvent.Type.Enter:
            tip_text = obj.toolTip()
            if tip_text:
                self._hovering_tip = True
                self._tip.show_tip(tip_text, self)
        elif event.type() == QEvent.Type.Leave:
            self._hovering_tip = False
            self._show_status_tip()
        return super().eventFilter(obj, event)

    # ── 常驻状态提示 (编辑区选中状态等), 和按钮悬停说明共用工具栏上方的位置 ──
    def set_status_tip(self, text: str):
        self._status_tip = text or ''
        if not self._hovering_tip:
            self._show_status_tip()

    def status_tip(self) -> str:
        return self._status_tip

    def _show_status_tip(self):
        if self._status_tip and self.isVisible():
            self._tip.show_tip(self._status_tip, self)
        else:
            self._tip.hide_tip()

    def showEvent(self, event):
        super().showEvent(event)
        if not self._hovering_tip:
            self._show_status_tip()

    def moveEvent(self, event):
        super().moveEvent(event)
        if self._status_tip and not self._hovering_tip and self._tip.isVisible():
            self._tip.show_tip(self._status_tip, self)       # 拖动工具栏时提示跟着走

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
        self._drag_pos = None
        super().mouseReleaseEvent(event)
