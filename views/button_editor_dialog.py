"""
TEGG Touch 蛋挞 (PyQt6) - button_editor_dialog.py
按钮编辑弹窗 — 双栏布局: 左侧表单 + 右侧键位面板，匹配原版 Tkinter。

原版布局 (920×960):
  左栏 340px: 名称 | Hover | 延迟滑块 × 2 | 鼠标键位 × 7 | Copy/Delete/Save
  右栏 560px: 滚动键位面板 (10分类, flow 布局)
"""

import copy
import logging
from PyQt6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QFormLayout,
    QLineEdit, QLabel, QSlider, QPushButton, QWidget,
    QScrollArea, QFrame, QSizePolicy, QApplication, QMessageBox,
    QStackedWidget, QListWidget, QListWidgetItem,
)
from PyQt6.QtCore import Qt, pyqtSignal, QSize, QTimer
from PyQt6.QtGui import QColor, QFont, QPainter, QPen, QBrush

from core.i18n import t, get_font
from views.ui_components import SMALL_RADIUS, RECESSED_BG, segmented_row, text_on_surface
from core.constants import (
    C_PM_BG, C_GRAY, C_GRAY_H, C_AMBER, C_CYBER, C_CYBER_H,
    C_CLOSE, C_CLOSE_H, C_TAG_BG, C_TAG_HOVER,
    C_TAG_TEXT, C_CAT_LABEL, C_DELAY, ACTION_COLORS,
    BTN_TYPE_GP_BUTTON, GP_BUTTONS, GP_LABEL_TO_KEY, GP_KEY_PREFIX, APP_PREFIX,
    BTN_TYPE_NORMAL, BTN_TYPE_MOBA, MOBA_TIMEOUT_MIN, MOBA_TIMEOUT_MAX,
)
from models.button_model import ButtonData

C_INPUT_BG = RECESSED_BG


logger = logging.getLogger(__name__)

# 鼠标按键 (mouse: 前缀, 与 macro: 前缀对齐) — 惰性初始化，避免模块加载时 t() 未就绪
_MOUSE_KEYS_CACHE = None

def _get_mouse_keys():
    global _MOUSE_KEYS_CACHE
    if _MOUSE_KEYS_CACHE is None:
        _MOUSE_KEYS_CACHE = [
            (t("editor.lclick"), "mouse:left"),
            (t("editor.rclick"), "mouse:right"),
            (t("editor.mclick"), "mouse:middle"),
            (t("editor.xbutton1"), "mouse:x1"),
            (t("editor.xbutton2"), "mouse:x2"),
            (t("editor.wheelup"), "mouse:wheelup"),
            (t("editor.wheeldown"), "mouse:wheeldown"),
        ]
    return _MOUSE_KEYS_CACHE

# 键位面板分类 — 惰性初始化
_KEY_CATEGORIES_CACHE = None

def _get_key_categories():
    global _KEY_CATEGORIES_CACHE
    if _KEY_CATEGORIES_CACHE is None:
        _KEY_CATEGORIES_CACHE = [
            (t("key_cat.letters"), [chr(c) for c in range(ord('a'), ord('z') + 1)]),
            (t("key_cat.numbers"), [str(i) for i in range(10)]),
            (t("key_cat.fkeys"), [f"f{i}" for i in range(1, 13)]),
            (t("key_cat.arrows"), ["up", "down", "left", "right"]),
            # 'shift'/'ctrl'/'alt'/'windows' 是左边那个; 有的游戏分左右, 右边单列
            (t("key_cat.modifiers"), ["shift", "right shift", "ctrl", "right ctrl",
                                      "alt", "right alt", "windows", "right windows",
                                      "caps lock", "menu"]),
            (t("key_cat.functions"), ["space", "enter", "esc", "tab", "backspace"]),
            (t("key_cat.punctuation"), [",", ".", "/", ";", "'", "[", "]", "\\", "-", "=", "`"]),
            (t("key_cat.other"), ["home", "end", "pageup", "pagedown", "insert", "delete",
                                   "print screen", "scroll lock"]),
            (t("key_cat.numpad"), [f"num {i}" for i in range(10)] + ["num lock",
                                    "num *", "num +", "num -", "num /", "num .", "num enter"]),
            (t("key_cat.media"), ["play/pause media", "stop media", "next track", "previous track",
                                   "volume up", "volume down", "volume mute"]),
        ]
    return _KEY_CATEGORIES_CACHE


def _make_font(name, px, bold=False):
    f = QFont(name)
    f.setPixelSize(px)
    if bold:
        f.setWeight(QFont.Weight.Bold)
    return f


# ── 图标字体检测 ──
_ICON_FONT = None

def _detect_icon_font():
    global _ICON_FONT
    if _ICON_FONT is not None:
        return _ICON_FONT
    from PyQt6.QtGui import QFontDatabase
    families = QFontDatabase.families()
    if "Segoe Fluent Icons" in families:
        _ICON_FONT = "Segoe Fluent Icons"
    elif "Segoe MDL2 Assets" in families:
        _ICON_FONT = "Segoe MDL2 Assets"
    else:
        _ICON_FONT = ""
    return _ICON_FONT


# ═══════════════════════════════════════════════════════════════
# TagInput — 标签式输入（替代 QLineEdit 用于键位字段）
# ═══════════════════════════════════════════════════════════════

class TagInput(QWidget):
    """Tag 输入控件: 显示彩色标签，点击面板添加，BackSpace 删除。"""

    focusChanged = pyqtSignal(object)
    changed = pyqtSignal()          # 标签增删 (用户在面板点键 / Backspace)

    def __init__(self, initial_value="", accent_color="#F59E0B", parent=None,
                 tag_text_color="#FFF"):
        super().__init__(parent)
        self.tags: list[str] = []
        self._accent = accent_color
        self._tag_text = text_on_surface(accent_color, tag_text_color)
        self._focused = False

        self.setFixedHeight(42)
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.setCursor(Qt.CursorShape.IBeamCursor)

        # 解析初始值
        if initial_value:
            for part in initial_value.split("+"):
                part = part.strip()
                if part:
                    self.tags.append(part)

        self._build_tags()

    def _build_tags(self):
        lay = self.layout()
        if lay is None:
            lay = QHBoxLayout()
            lay.setContentsMargins(5, 5, 5, 5)
            lay.setSpacing(4)
            self.setLayout(lay)

        # 清理旧项
        while lay.count():
            item = lay.takeAt(0)
            w = item.widget()
            if w:
                w.hide()            # 等待 deleteLater 期间不再画出旧标签 (旧几何会盖住输入框)
                w.deleteLater()

        fn = get_font()
        from core.key_names import display
        for tag_name in self.tags:
            lbl = QLabel(display(tag_name))          # 只改显示 (right shift → R-Shift), 存的还是原名
            lbl.setFont(_make_font(fn, 12, bold=True))
            lbl.setStyleSheet(f"""
                QLabel {{
                    background: {self._accent}; color: {self._tag_text};
                    padding: 2px 6px; border-radius: {SMALL_RADIUS}px;
                }}
            """)
            lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            lay.addWidget(lbl)

        lay.addStretch()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        border_color = QColor(self._accent) if self._focused else QColor(C_GRAY)
        p.setPen(QPen(border_color, 2))
        p.setBrush(QBrush(QColor(C_INPUT_BG)))
        p.drawRoundedRect(1, 1, self.width() - 2, self.height() - 2, 6, 6)

    def focusInEvent(self, event):
        self._focused = True
        self.update()
        self.focusChanged.emit(self)
        super().focusInEvent(event)

    def focusOutEvent(self, event):
        self._focused = False
        self.update()
        super().focusOutEvent(event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Backspace and self.tags:
            self.tags.pop()
            self._build_tags()
            self.changed.emit()
        event.accept()

    def add_tag(self, key_name: str):
        self.tags.append(key_name)
        self._build_tags()
        self.changed.emit()

    def get_value(self) -> str:
        return "+".join(self.tags)

    def set_value(self, value: str):
        self.tags = [p.strip() for p in (value or '').split('+') if p.strip()]
        self._build_tags()


# ═══════════════════════════════════════════════════════════════
# FlowLayout — 自适应换行布局 (用于键位面板)
# ═══════════════════════════════════════════════════════════════

class _FlowLayout(QVBoxLayout):
    """Simplified flow layout: builds rows of QHBoxLayouts."""
    pass


# ═══════════════════════════════════════════════════════════════
# ColorDot — 8×8 彩色圆点 (字段左侧标识)
# ═══════════════════════════════════════════════════════════════

class _ColorDot(QWidget):
    def __init__(self, color, parent=None):
        super().__init__(parent)
        self._color = QColor(color)
        self.setFixedSize(20, 42)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(self._color))
        p.drawEllipse(6, 17, 8, 8)


# ═══════════════════════════════════════════════════════════════
# FocusLineEdit — 带焦点跟踪和强调色的 QLineEdit
# ═══════════════════════════════════════════════════════════════

class _FocusLineEdit(QLineEdit):
    focusChanged = pyqtSignal(object)

    def __init__(self, text="", accent="#F59E0B", parent=None):
        super().__init__(text, parent)
        self._accent = accent
        self._update_border(False)

    def _update_border(self, focused):
        bc = self._accent if focused else "#555"
        self.setStyleSheet(f"""
            QLineEdit {{
                background: {C_INPUT_BG}; color: white;
                border: 2px solid {bc}; border-radius: 6px;
                padding: 4px 8px; font-size: 13px;
            }}
        """)

    def focusInEvent(self, event):
        self._update_border(True)
        self.focusChanged.emit(self)
        super().focusInEvent(event)

    def focusOutEvent(self, event):
        self._update_border(False)
        super().focusOutEvent(event)


# ═══════════════════════════════════════════════════════════════
# 共享: 手柄按钮候选面板 (驱动门控) — 供 button / stick / wheel-mouse / voice 复用
# ═══════════════════════════════════════════════════════════════

def populate_gp_palette(layout, fn, on_gp_click, dialog):
    """填充/重建「手柄按钮」候选面板到 layout (须为 QVBoxLayout)。

    驱动就绪 → GP_BUTTONS 按钮网格 (点击回调 on_gp_click(label), 由调用方做 label→key+gp: 转换);
    未就绪   → 驱动安装引导 (复用 GamepadInstallDialog; 装完热重载并就地重建本面板)。
    dialog 作为安装弹窗的 parent。可重复调用 (会先清空 layout)。
    """
    while layout.count():
        it = layout.takeAt(0)
        w = it.widget()
        if w is not None:
            w.deleteLater()

    ready = False
    try:
        # 轻量门控: 只查驱动+库是否在, 绝不创建真实虚拟手柄 (否则每开编辑器都插拔
        # 一次设备, 响"插拔音"且高频时拖垮 ViGEmBus → 死机)。结果带缓存。
        from core.gamepad_install import palette_ready
        ready = palette_ready()
    except Exception as e:
        logger.warning("手柄驱动检测失败: %s", e)

    if ready:
        cat_lbl = QLabel(f"── {t('key_cat.gp_buttons')} ──")
        cat_lbl.setFont(_make_font(fn, 14, bold=True))
        cat_lbl.setStyleSheet(f"color: {C_CAT_LABEL}; background: transparent;")
        layout.addWidget(cat_lbl)
        layout.addSpacing(8)
        labels = [label for _, label in GP_BUTTONS]
        container = QWidget()
        container.setStyleSheet("background: transparent;")
        flow = _FlowWidget(labels, on_gp_click, fn, container)
        c_lay = QVBoxLayout(container)
        c_lay.setContentsMargins(0, 0, 0, 0)
        c_lay.setSpacing(0)
        c_lay.addWidget(flow)
        layout.addWidget(container)
        layout.addStretch()
    else:
        layout.addStretch()
        tip = QLabel(t("editor.gp_driver_needed"))
        tip.setFont(_make_font(fn, 15))
        tip.setStyleSheet("color: #E0E0E0; background: transparent;")
        tip.setAlignment(Qt.AlignmentFlag.AlignCenter)
        tip.setWordWrap(True)
        layout.addWidget(tip)
        layout.addSpacing(16)
        install_btn = QPushButton(t("editor.gp_install_btn"))
        install_btn.setFixedHeight(44)
        install_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        install_btn.setFont(_make_font(fn, 16, bold=True))
        install_btn.setStyleSheet(f"""
            QPushButton {{
                background: {C_CYBER}; color: #FFF;
                border: none; border-radius: 6px; padding: 0 24px;
            }}
            QPushButton:hover {{ background: {C_CYBER_H}; }}
        """)

        def _on_install():
            from views.gamepad_install_dialog import GamepadInstallDialog
            dlg = GamepadInstallDialog(dialog)
            if dlg.exec() == QDialog.DialogCode.Accepted:
                try:
                    from engine.gamepad_engine import retry_import, GamepadEngine
                    retry_import()
                    GamepadEngine.reset_init_failed()
                except Exception as e:
                    logger.warning("手柄引擎热重载失败: %s", e)
                populate_gp_palette(layout, get_font(), on_gp_click, dialog)

        install_btn.clicked.connect(_on_install)
        row = QHBoxLayout()
        row.addStretch()
        row.addWidget(install_btn)
        row.addStretch()
        layout.addLayout(row)
        layout.addStretch()


# ═══════════════════════════════════════════════════════════════
# ButtonEditorDialog — 主弹窗
# ═══════════════════════════════════════════════════════════════

class ButtonEditorDialog(QDialog):
    """按钮编辑弹窗 — 双栏布局匹配原版"""

    saved = pyqtSignal(object)
    deleted = pyqtSignal(object)
    copied = pyqtSignal(object)
    config_brush_requested = pyqtSignal(object)   # 复制配置 → 打开配置刷 (参数: 来源 item)
    macros_changed = pyqtSignal(list)     # (旧) 键盘宏列表变更, 保留兼容
    gp_macros_changed = pyqtSignal(list)  # (旧) 手柄宏列表变更, 保留兼容
    xmacros_changed = pyqtSignal(list)    # 统一混合宏池变更
    apps_changed = pyqtSignal(list)       # 应用池变更

    LEFT_W = 480
    RIGHT_W = 560
    PADDING = 20
    WIN_W = LEFT_W + RIGHT_W + PADDING * 2 + 20
    WIN_H = 820

    MAX_MACROS = 20
    C_MACRO = "#8B5CF6"  # 宏 tag 紫色

    def __init__(self, item, parent=None, macros=None, gp_macros=None, xmacros=None, apps=None):
        super().__init__(parent)
        self._item = item
        self.data = item.data
        self._focus_widget = None  # 当前聚焦的输入控件
        self._click_repeat_ui = {}  # field -> (连点开关, 间隔输入, 按住输入)
        self._is_wheel = not hasattr(self.data, 'btn_type')
        # 候选键位已统一: 所有按钮类型都给 [常规按键/鼠标/手柄按钮/宏] 全套, 不再按类型隔离
        self._is_gp = (not self._is_wheel
                       and getattr(self.data, 'btn_type', '') == BTN_TYPE_GP_BUTTON)
        # MOBA 专用: 仅键盘普通按钮可转换; 转换只在保存时生效
        self._can_moba = (not self._is_wheel and getattr(self.data, 'btn_type', '')
                          in (BTN_TYPE_NORMAL, BTN_TYPE_MOBA))
        self._moba_mode = getattr(self.data, 'btn_type', '') == BTN_TYPE_MOBA
        # 统一混合宏池 (xmacros) — UI 渲染/CRUD 引用; 兼容旧 macros/gp_macros (已在加载时迁入)
        self._macros = list(xmacros) if xmacros else []
        # 应用池 (apps) — [{name, path}]
        self._apps = [dict(a) for a in apps] if apps else []

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFixedSize(self.WIN_W, self.WIN_H)

        self._init_ui()
        from views.ui_components import finish_dialog
        finish_dialog(self, (1120, 820), actions=[self._moba_btn, self._copy_btn, self._copy_config_btn, self._del_btn, self._save_btn], columns=True, guidance=('① 点击左侧字段 → ② 在右侧添加动作（Backspace 删除）→ ③ 保存', '1 Select a field → 2 Add actions on the right (Backspace removes) → 3 Save'))
        # 转换按钮两种文字宽度不同, 取较宽者避免切换后被截断
        fm = self._moba_btn.fontMetrics()
        self._moba_btn.setMinimumWidth(max([96] + [fm.horizontalAdvance(t(k)) + 32
                                                   for k in ('moba.convert', 'moba.revert')]))
        guidance = getattr(self, '_ui_guidance', None)
        self._regular_guidance = guidance.text() if guidance is not None else ''
        self._apply_moba_mode(self._moba_mode)
        self._center_on_screen()
        self._drag_pos = None

    # ── 拖拽 ──────────────────────────────────────────────────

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

    def _init_ui(self):
        fn = get_font()

        # ── 容器 (带背景) ──
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        container = QFrame()
        container.setObjectName("be_container")
        container.setStyleSheet(f"""
            QFrame#be_container {{
                background: {C_PM_BG};
                border-radius: 6px;
                border: 1px solid #444;
            }}
        """)
        outer.addWidget(container)

        root = QVBoxLayout(container)
        root.setContentsMargins(self.PADDING, self.PADDING, self.PADDING, self.PADDING)
        root.setSpacing(0)

        # ── 标题栏 ──
        title_row = QHBoxLayout()
        title_lbl = QLabel(t("editor.title"))
        title_lbl.setFont(_make_font(fn, 18, bold=True))
        title_lbl.setStyleSheet("color: white; background: transparent;")
        title_row.addWidget(title_lbl)
        title_row.addStretch()

        _detect_icon_font()
        close_icon = "\uE711" if _ICON_FONT else "\u2715"
        close_btn = QPushButton(close_icon)
        close_btn.setFixedSize(40, 40)
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        if _ICON_FONT:
            close_btn.setFont(_make_font(_ICON_FONT, 20))
        else:
            close_btn.setFont(_make_font(fn, 18, bold=True))
        close_btn.setStyleSheet(f"""
            QPushButton {{
                background: {C_CLOSE}; color: #FFF;
                border: none; border-radius: 6px;
            }}
            QPushButton:hover {{ background: {C_CLOSE_H}; }}
        """)
        close_btn.clicked.connect(self.reject)
        title_row.addWidget(close_btn)
        root.addLayout(title_row)

        # ── 双栏 ──
        columns = QHBoxLayout()
        columns.setSpacing(0)

        # ════ 左栏: 上部 ScrollArea + 底部固定按钮 ════
        self._fields = {}
        # 当前悬停模式 (读自 data, 兼容老档默认 'trigger')
        self._hover_mode = getattr(self.data, 'hover_mode', 'trigger') or 'trigger'

        # ── 滚动内容 ──
        scroll_content = QWidget()
        scroll_content.setStyleSheet("background: transparent;")
        sc_lay = QVBoxLayout(scroll_content)
        sc_lay.setSpacing(0)
        sc_lay.setContentsMargins(0, 0, 8, 0)   # 右侧留 8px 给滚动条

        from views.ui_components import section_heading
        sc_lay.addWidget(section_heading("01  基本信息", "01  Basic information"))
        # 名称
        sc_lay.addLayout(self._build_field_row(
            fn, 'name', t("editor.name"), self.data.name, is_tag=False, show_dot=False))

        # 分割线: 名称 / 悬停
        sc_lay.addSpacing(20)
        sep1 = QFrame(); sep1.setFixedHeight(1); sep1.setStyleSheet("background: #444;")
        sc_lay.addWidget(sep1)
        sc_lay.addSpacing(16)

        # 常规设置 (悬停 + 鼠标) 与 MOBA 设置两套内容, 由底部转换按钮切换显示
        self._regular_box = QWidget()
        reg_lay = QVBoxLayout(self._regular_box)
        reg_lay.setContentsMargins(0, 0, 0, 0)
        reg_lay.setSpacing(0)
        sc_lay.addWidget(self._regular_box)
        self._moba_box = self._build_moba_block(fn)
        sc_lay.addWidget(self._moba_box)
        self._moba_box.hide()

        reg_lay.addWidget(section_heading("02  悬停行为", "02  Hover behavior"))
        # 悬停区块 (切换器 + 说明 + 字段 Stack)
        reg_lay.addLayout(self._build_hover_block(fn))

        # 分割线: 悬停 / 鼠标键位
        reg_lay.addSpacing(20)
        sep2 = QFrame(); sep2.setFixedHeight(1); sep2.setStyleSheet("background: #444;")
        reg_lay.addWidget(sep2)
        reg_lay.addSpacing(20)

        reg_lay.addWidget(section_heading("03  鼠标按键", "03  Mouse buttons"))
        # 鼠标键位
        mouse_fields = [
            ('lclick', t("editor.lclick")),
            ('rclick', t("editor.rclick")),
            ('mclick', t("editor.mclick")),
            ('xbutton1', t("editor.xbutton1")),
            ('xbutton2', t("editor.xbutton2")),
            ('wheelup', t("editor.wheelup")),
            ('wheeldown', t("editor.wheeldown")),
        ]
        from core.click_repeat import FIELDS as _REPEAT_FIELDS
        for i, (field, label) in enumerate(mouse_fields):
            if field == "wheelup":
                reg_lay.addSpacing(16)
                reg_lay.addWidget(section_heading("04  鼠标滚轮", "04  Mouse wheel"))
            row = self._build_field_row(fn, field, label, getattr(self.data, field, ''), is_tag=True)
            reg_lay.addLayout(row)
            if field in _REPEAT_FIELDS:
                reg_lay.addWidget(self._attach_click_repeat(fn, field, row))   # 连点开关 + 参数行
            if i < len(mouse_fields) - 1:
                reg_lay.addSpacing(8)

        sc_lay.addStretch()

        # ScrollArea
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setStyleSheet("""
            QScrollArea { background: transparent; border: none; }
            QScrollBar:vertical {
                background: transparent; width: 8px; border: none;
            }
            QScrollBar::handle:vertical {
                background: #404040; border-radius: 6px; min-height: 30px;
            }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
            QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {
                background: transparent;
            }
        """)
        scroll.setWidget(scroll_content)

        # 左栏外层: scroll (拉伸) + 底部分隔线 + 底部按钮 (贴底)
        left_outer = QVBoxLayout()
        left_outer.setSpacing(0)
        left_outer.setContentsMargins(0, 0, 0, 0)
        left_outer.addWidget(scroll, 1)
        left_outer.addLayout(self._build_bottom_buttons(fn))

        left_widget = QWidget()
        left_widget.setLayout(left_outer)
        left_widget.setFixedWidth(self.LEFT_W)
        left_widget.setStyleSheet("background: transparent;")
        columns.addWidget(left_widget)
        columns.addSpacing(20)

        # ── 分隔线 ──
        divider = QFrame()
        divider.setFixedWidth(1)
        divider.setStyleSheet("background: #444;")
        columns.addWidget(divider)

        columns.addSpacing(10)

        # ════ 右栏: Tab 切换 (常规按键 / 自定义宏) ════
        right = self._build_right_tabbed_panel(fn)
        columns.addWidget(right, 1)
        from views.ui_components import target_hint
        target_hint(self, right.layout(), self._fields)

        root.addLayout(columns, 1)

    # ── 悬停区块 (切换器 + 说明 + 字段 Stack) ─────────────────

    # ── MOBA 专用区块 ─────────────────────────────────────────

    def _build_moba_block(self, fn):
        from views.ui_components import section_heading
        box = QWidget()
        lay = QVBoxLayout(box)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(section_heading("02  MOBA 施法", "02  MOBA cast"))
        lay.addLayout(self._build_field_row(
            fn, 'moba_key', t("editor.moba_key"), self.data.hover, is_tag=True))
        lay.addSpacing(14)
        lay.addLayout(self._build_delay_slider(
            fn, t("moba.hover_delay"), self.data.hover_delay, 'moba_hover_delay'))
        lay.addSpacing(14)
        timeout_s = round(getattr(self.data, 'moba_timeout', 5000) / 1000)
        lay.addLayout(self._build_delay_slider(
            fn, t("moba.timeout"), timeout_s, 'moba_timeout', step=1,
            min_val=MOBA_TIMEOUT_MIN // 1000, max_val=MOBA_TIMEOUT_MAX // 1000, unit='s'))
        lay.addSpacing(14)
        lay.addLayout(self._build_delay_slider(
            fn, t("moba.dim"), getattr(self.data, 'moba_dim', 20), 'moba_dim',
            step=5, max_val=100, unit='%', hint=t("moba.dim_hint")))
        lay.addSpacing(16)

        guide = QFrame()
        guide.setObjectName('moba_guide')
        guide.setStyleSheet(f"QFrame#moba_guide {{ background: {RECESSED_BG};"
                            f" border: 1px solid #444; border-radius: 6px; }}")
        gl = QVBoxLayout(guide)
        gl.setContentsMargins(14, 12, 14, 12)
        gl.setSpacing(6)
        title = QLabel(t("moba.guide_title"))
        title.setFont(_make_font(fn, 14, bold=True))
        title.setStyleSheet("color: #5EEAD4; background: transparent; border: none;")
        gl.addWidget(title)
        for key in ('moba.guide_1', 'moba.guide_2', 'moba.guide_3'):
            line = QLabel(t(key))
            line.setWordWrap(True)
            line.setFont(_make_font(fn, 14))
            line.setStyleSheet("color: #DDD; background: transparent; border: none;")
            gl.addWidget(line)
        note = QLabel(t("moba.guide_note"))
        note.setWordWrap(True)
        note.setFont(_make_font(fn, 12))
        note.setStyleSheet("color: #999; background: transparent; border: none;")
        gl.addWidget(note)
        lay.addWidget(guide)
        return box

    def _toggle_moba_mode(self):
        """转换按钮: 两套内容间同步施法键/悬停延迟, 保存时才真正改类型。"""
        to_moba = not self._moba_mode
        src, dst = ('hover', 'moba_key') if to_moba else ('moba_key', 'hover')
        self._fields[dst].set_value(self._fields[src].get_value())
        if to_moba:
            self._moba_hover_delay_entry.setText(self._hover_delay_entry.text())
            self._moba_hover_delay_entry.editingFinished.emit()
        else:
            self._hover_delay_entry.setText(self._moba_hover_delay_entry.text())
            self._hover_delay_entry.editingFinished.emit()
            self._set_hover_mode('trigger')
        self._apply_moba_mode(to_moba)

    def _apply_moba_mode(self, moba: bool):
        self._moba_mode = moba
        self._moba_btn.setVisible(self._can_moba)
        self._moba_btn.setText(t("moba.revert") if moba else t("moba.convert"))
        self._regular_box.setVisible(not moba)
        self._moba_box.setVisible(moba)
        guidance = getattr(self, '_ui_guidance', None)
        if guidance is not None:
            guidance.setText(t("moba.guidance") if moba else self._regular_guidance)

    def _build_hover_block(self, fn):
        block = QVBoxLayout()
        block.setSpacing(0)
        block.setContentsMargins(0, 0, 0, 0)

        # 切换器: [悬停触发] [悬停开关]
        sw_row = QHBoxLayout()
        sw_row.setSpacing(8)
        self._mode_trigger_btn = QPushButton(t("editor.hover_mode_trigger"))
        self._mode_trigger_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._mode_trigger_btn.setFixedHeight(36)
        self._mode_trigger_btn.setFont(_make_font(fn, 14, bold=True))
        self._mode_trigger_btn.clicked.connect(lambda: self._set_hover_mode('trigger'))
        sw_row.addWidget(self._mode_trigger_btn, 1)

        self._mode_toggle_btn = QPushButton(t("editor.hover_mode_toggle"))
        self._mode_toggle_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._mode_toggle_btn.setFixedHeight(36)
        self._mode_toggle_btn.setFont(_make_font(fn, 14, bold=True))
        self._mode_toggle_btn.clicked.connect(lambda: self._set_hover_mode('toggle'))
        sw_row.addWidget(self._mode_toggle_btn, 1)
        self._hover_segments = segmented_row(sw_row, {"trigger": self._mode_trigger_btn, "toggle": self._mode_toggle_btn})
        block.addLayout(sw_row)

        block.addSpacing(10)

        # 说明文字 (根据模式动态)
        self._hover_desc_lbl = QLabel("")
        self._hover_desc_lbl.setFont(_make_font(fn, 13))
        self._hover_desc_lbl.setStyleSheet("color: #888; background: transparent;")
        self._hover_desc_lbl.setWordWrap(True)
        block.addWidget(self._hover_desc_lbl)

        block.addSpacing(14)

        # 字段 Stack
        self._hover_stack = QStackedWidget()
        self._hover_stack.setStyleSheet("background: transparent;")

        # 页 0: 触发模式 = hover key + hover_delay + hover_release_delay
        trigger_page = QWidget()
        trigger_page.setStyleSheet("background: transparent;")
        tv = QVBoxLayout(trigger_page)
        tv.setContentsMargins(0, 0, 0, 0)
        tv.setSpacing(0)
        tv.addLayout(self._build_field_row(
            fn, 'hover', t("editor.hover"), self.data.hover, is_tag=True))
        tv.addSpacing(14)
        tv.addLayout(self._build_delay_slider(
            fn, t("editor.hover_delay"), self.data.hover_delay, 'hover_delay'))
        tv.addSpacing(14)
        tv.addLayout(self._build_delay_slider(
            fn, t("editor.hover_release_delay"),
            self.data.hover_release_delay, 'release_delay'))
        tv.addSpacing(14)
        tv.addLayout(self._build_delay_slider(
            fn, t("editor.hover_repeat_interval"),
            getattr(self.data, 'hover_repeat_interval', 0), 'hover_repeat_interval',
            step=100, max_val=1000, hint=t("editor.hover_repeat_hint")))
        self._hover_stack.addWidget(trigger_page)

        # 页 1: 开关模式 = hover_toggle + 开启延迟 + 关闭延迟
        toggle_page = QWidget()
        toggle_page.setStyleSheet("background: transparent;")
        gv = QVBoxLayout(toggle_page)
        gv.setContentsMargins(0, 0, 0, 0)
        gv.setSpacing(0)
        gv.addLayout(self._build_field_row(
            fn, 'hover_toggle', t("editor.hover_toggle_label"),
            getattr(self.data, 'hover_toggle', ''), is_tag=True))
        gv.addSpacing(14)
        gv.addLayout(self._build_delay_slider(
            fn, t("editor.hover_toggle_delay"),
            getattr(self.data, 'hover_toggle_delay', 200), 'hover_toggle_delay'))
        gv.addSpacing(14)
        gv.addLayout(self._build_delay_slider(
            fn, t("editor.hover_toggle_release_delay"),
            getattr(self.data, 'hover_toggle_release_delay', 0),
            'hover_toggle_release_delay'))
        gv.addSpacing(14)
        gv.addLayout(self._build_delay_slider(
            fn, t("editor.hover_repeat_interval"),
            getattr(self.data, 'hover_toggle_repeat_interval', 0),
            'hover_toggle_repeat_interval',
            step=100, max_val=1000, hint=t("editor.hover_repeat_hint")))
        self._hover_stack.addWidget(toggle_page)

        block.addWidget(self._hover_stack)

        # 初始化状态
        self._set_hover_mode(self._hover_mode, init=True)
        return block

    def _set_hover_mode(self, mode: str, init: bool = False):
        self._hover_mode = mode
        idx = 0 if mode == 'trigger' else 1
        self._hover_stack.setCurrentIndex(idx)
        # 说明文字
        self._hover_desc_lbl.setText(
            t("editor.hover_trigger_desc") if mode == 'trigger'
            else t("editor.hover_toggle_desc"))
        self._hover_segments.set_selected(mode)

    # ── 表单行构建 ────────────────────────────────────────────

    # 标签列按最宽的字段名放宽 (英文更长), 各行输入框保持对齐
    _FIELD_LABEL_KEYS = ('name', 'hover', 'hover_toggle_label', 'lclick', 'rclick', 'mclick',
                         'xbutton1', 'xbutton2', 'wheelup', 'wheeldown', 'moba_key')

    def _build_field_row(self, fn, field_name, label_text, value, is_tag=True, show_dot=True):
        """构建一行: 色点 + 标签 + 输入框"""
        row = QHBoxLayout()
        row.setSpacing(0)

        accent = ACTION_COLORS.get(field_name, C_AMBER)

        # 色点
        if show_dot:
            dot = _ColorDot(accent)
            row.addWidget(dot)

        # 标签
        lbl = QLabel(label_text)
        lbl.setFont(_make_font(fn, 16))
        lbl.setStyleSheet("color: #CCC; background: transparent;")
        lbl.setFixedWidth(max(80, max(lbl.fontMetrics().horizontalAdvance(t('editor.' + key))
                                      for key in self._FIELD_LABEL_KEYS) + 2))
        row.addWidget(lbl)

        row.addSpacing(10)

        # 输入控件
        if is_tag:
            widget = TagInput(initial_value=value, accent_color=accent)
            widget.focusChanged.connect(self._on_focus_changed)
        else:
            widget = _FocusLineEdit(text=value, accent=accent)
            widget.setFont(_make_font(fn, 13))
            widget.setFixedHeight(42)
            widget.focusChanged.connect(self._on_focus_changed)

        self._fields[field_name] = widget
        row.addWidget(widget, 1)

        return row

    # ── 连点: 每个鼠标点击字段行尾一个开关, 打开后下面展开「间隔 / 每次按住」 ──
    def _attach_click_repeat(self, fn, field, row):
        from core.click_repeat import DEFAULT_INTERVAL, DEFAULT_PRESS, normalize
        from PyQt6.QtGui import QIntValidator
        entry = normalize(getattr(self.data, 'click_repeat', {})).get(field)
        accent = ACTION_COLORS.get(field, C_AMBER)
        chip = QPushButton(t("editor.click_repeat"))
        chip.setCheckable(True)
        chip.setChecked(entry is not None)
        chip.setFixedSize(68, 42)
        chip.setCursor(Qt.CursorShape.PointingHandCursor)
        chip.setFont(_make_font(fn, 14))
        chip.setToolTip(t("editor.click_repeat_tip"))
        on_text = text_on_surface(accent, '#FFFFFF')
        chip.setStyleSheet(f"""
            QPushButton {{ background: {C_GRAY}; color: #CCC; border: none; border-radius: 6px; margin-left: 8px; }}
            QPushButton:hover {{ background: {C_GRAY_H}; }}
            QPushButton:checked {{ background: {accent}; color: {on_text}; }}
        """)
        row.addWidget(chip)

        sub = QWidget()
        sub.setStyleSheet("background: transparent;")
        lay = QHBoxLayout(sub)
        # 和输入框左边对齐: 色点 + 标签 (固定宽) + 10px 间距
        indent = 10
        for i in range(row.count()):
            w = row.itemAt(i).widget()
            if isinstance(w, TagInput):
                break
            if w is not None:
                indent += max(w.maximumWidth() if w.maximumWidth() < 10000 else 0, w.sizeHint().width())
        lay.setContentsMargins(indent, 6, 0, 0)
        lay.setSpacing(6)

        def number(value):
            edit = QLineEdit(str(value))
            edit.setValidator(QIntValidator(1, 9999, edit))
            edit.setFixedSize(64, 32)
            edit.setAlignment(Qt.AlignmentFlag.AlignCenter)
            edit.setFont(_make_font(fn, 13))
            edit.setStyleSheet(f"QLineEdit {{ background: {C_INPUT_BG}; color: white; border: 2px solid #555;"
                               f" border-radius: 6px; }} QLineEdit:focus {{ border-color: {accent}; }}")
            return edit

        def text(key):
            lbl = QLabel(t(key))
            lbl.setFont(_make_font(fn, 13))
            lbl.setStyleSheet("color: #AAA; background: transparent;")
            return lbl

        interval = number(entry['interval'] if entry else DEFAULT_INTERVAL)
        press = number(entry['press'] if entry else DEFAULT_PRESS)
        for w in (text("editor.click_repeat_every"), interval, text("editor.click_repeat_ms_click"),
                  text("editor.click_repeat_hold"), press, text("editor.click_repeat_ms")):
            lay.addWidget(w)
        lay.addStretch()
        sub.setVisible(chip.isChecked())
        chip.toggled.connect(sub.setVisible)
        self._click_repeat_ui[field] = (chip, interval, press)
        return sub

    def _read_click_repeat(self) -> dict:
        from core.click_repeat import DEFAULT_INTERVAL, DEFAULT_PRESS, normalize
        raw = {}
        for field, (chip, interval, press) in self._click_repeat_ui.items():
            if chip.isChecked():
                raw[field] = {'interval': int(interval.text() or DEFAULT_INTERVAL),
                              'press': int(press.text() or DEFAULT_PRESS)}
        return normalize(raw)

    def _build_delay_slider(self, fn, label_text, value, key,
                            step=10, max_val=1000, hint=None, unit="ms", min_val=0):
        """构建延迟滑块: 色点 + 标签 + Entry + ms + Slider (+ 可选 hint 说明)"""
        col = QVBoxLayout()
        col.setSpacing(4)

        # Row 1: dot + label + entry + ms
        r1 = QHBoxLayout()
        r1.setSpacing(0)

        dot = _ColorDot(C_DELAY)
        r1.addWidget(dot)

        lbl = QLabel(label_text)
        lbl.setFont(_make_font(fn, 14))
        lbl.setFixedWidth(150)
        lbl.setStyleSheet("color: #CCC; background: transparent;")
        r1.addWidget(lbl)

        r1.addSpacing(8)

        entry = QLineEdit(str(value))
        entry.setFixedSize(64, 28)
        entry.setAlignment(Qt.AlignmentFlag.AlignCenter)
        entry.setFont(_make_font(fn, 13))
        entry.setStyleSheet(f"""
            QLineEdit {{
                background: {C_INPUT_BG}; color: {C_DELAY};
                border: 1px solid #555; border-radius: 6px;
            }}
            QLineEdit:focus {{ border-color: {C_DELAY}; }}
        """)
        r1.addWidget(entry)

        r1.addSpacing(10)

        ms_lbl = QLabel(unit)
        ms_lbl.setFont(_make_font(fn, 14))
        if unit != "ms":   # s / % 占 ms 的宽度, 让各行输入框对齐
            ms_lbl.setFixedWidth(ms_lbl.fontMetrics().horizontalAdvance("ms"))
        ms_lbl.setStyleSheet("color: #888; background: transparent;")
        r1.addWidget(ms_lbl)

        col.addLayout(r1)

        # Row 2: slider
        slider = QSlider(Qt.Orientation.Horizontal)
        slider.setRange(min_val, max_val)
        slider.setValue(max(min_val, min(max_val, value)))
        slider.setSingleStep(step)
        slider.setPageStep(step)
        slider.setStyleSheet(f"""
            QSlider::groove:horizontal {{
                background: {RECESSED_BG}; height: 8px; border-radius: 3px;
            }}
            QSlider::sub-page:horizontal {{
                background: {C_DELAY}; border-radius: 3px;
            }}
            QSlider::add-page:horizontal {{
                background: {RECESSED_BG}; border-radius: 3px;
            }}
            QSlider::handle:horizontal {{
                background: #DDD; border: none;
                width: 16px; height: 16px; margin: -4px 0; border-radius: 8px;
            }}
            QSlider::handle:horizontal:hover {{
                background: {C_DELAY};
            }}
        """)

        # 双向同步 (按 step 对齐, 按 max_val 截断)
        def _slider_to_entry(v):
            v = round(v / step) * step
            entry.setText(str(v))

        def _entry_to_slider():
            try:
                v = max(min_val, int(entry.text()))
                slider.setValue(min(max_val, v))
            except ValueError:
                pass

        slider.valueChanged.connect(_slider_to_entry)
        entry.editingFinished.connect(_entry_to_slider)

        slider.setFixedHeight(24)
        slider.setMinimumWidth(48)
        r1.insertWidget(2, slider, 1)

        # 可选说明文字
        if hint:
            hint_lbl = QLabel(hint)
            hint_lbl.setFont(_make_font(fn, 12))
            hint_lbl.setStyleSheet("color: #888; background: transparent;")
            hint_lbl.setWordWrap(True)
            col.addWidget(hint_lbl)

        # 存储引用
        if key == 'hover_delay':
            self._hover_delay_slider = slider
            self._hover_delay_entry = entry
        elif key == 'release_delay':
            self._release_delay_slider = slider
            self._release_delay_entry = entry
        elif key == 'hover_repeat_interval':
            self._hover_repeat_slider = slider
            self._hover_repeat_entry = entry
        elif key == 'hover_toggle_delay':
            self._hover_toggle_delay_slider = slider
            self._hover_toggle_delay_entry = entry
        elif key == 'hover_toggle_release_delay':
            self._hover_toggle_release_delay_slider = slider
            self._hover_toggle_release_delay_entry = entry
        elif key == 'hover_toggle_repeat_interval':
            self._hover_toggle_repeat_slider = slider
            self._hover_toggle_repeat_entry = entry
        elif key in ('moba_hover_delay', 'moba_timeout', 'moba_dim'):
            setattr(self, f'_{key}_slider', slider)
            setattr(self, f'_{key}_entry', entry)

        return col

    # ── 键位面板 ──────────────────────────────────────────────

    def _build_key_palette(self, fn):
        """构建右侧可滚动键位面板"""
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setStyleSheet("""
            QScrollArea {
                background: transparent; border: none;
            }
            QScrollBar:vertical {
                background: transparent; width: 8px; border: none;
            }
            QScrollBar::handle:vertical {
                background: #404040; border-radius: 6px; min-height: 30px;
            }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
                height: 0;
            }
            QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {
                background: transparent;
            }
        """)

        content = QWidget()
        content.setStyleSheet("background: transparent;")
        layout = QVBoxLayout(content)
        layout.setContentsMargins(10, 0, 10, 10)
        layout.setSpacing(0)

        # 统一: 常规按键 Tab 恒为键盘分类 (手柄按钮已独立成单独 Tab)
        cats = _get_key_categories()

        for i, (cat_name, keys) in enumerate(cats):
            # 分类标签
            if i > 0:
                layout.addSpacing(20)
            cat_lbl = QLabel(f"── {cat_name} ──")
            cat_lbl.setFont(_make_font(fn, 14, bold=True))
            cat_lbl.setStyleSheet(f"color: {C_CAT_LABEL}; background: transparent;")
            layout.addWidget(cat_lbl)
            layout.addSpacing(8)

            # 键位按钮 (flow layout via wrapping rows)
            flow = self._build_flow_keys(fn, keys)
            layout.addWidget(flow)

        layout.addStretch()
        scroll.setWidget(content)
        return scroll

    def _build_flow_keys(self, fn, keys):
        """构建 flow 布局的键位按钮"""
        container = QWidget()
        container.setStyleSheet("background: transparent;")
        flow = _FlowWidget(keys, self._on_key_clicked, fn, container)
        lay = QVBoxLayout(container)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(flow)
        return container

    def _on_key_clicked(self, key_name):
        """常规按键/鼠标面板点击 → 插入到聚焦的输入控件 (无前缀, 鼠标已带 mouse:)"""
        w = self._focus_widget
        if w is None:
            return
        if isinstance(w, TagInput):
            w.add_tag(key_name)
        elif isinstance(w, (_FocusLineEdit, QLineEdit)):
            w.insert(key_name)

    def _on_gp_key_clicked(self, label):
        """手柄按钮面板点击 → 反查存储 key 加 'gp:' 前缀插入 (例如 '左肩 LB' → 'gp:LB')"""
        storage_key = GP_LABEL_TO_KEY.get(label, label)
        self._on_key_clicked(GP_KEY_PREFIX + storage_key)

    def _build_app_tab(self, fn):
        from views.app_palette import AppPaletteWidget
        w = AppPaletteWidget(fn)
        w.app_clicked.connect(self._on_app_clicked)
        return w

    def _on_app_clicked(self, app: dict):
        """应用面板点击 → 合并进应用池 + 插入 app:<名称> 到聚焦输入"""
        name = app.get('name', '')
        path = app.get('path', '')
        if not name:
            return
        for a in self._apps:
            if a.get('name') == name:
                a['path'] = path
                break
        else:
            self._apps.append({'name': name, 'path': path})
        self.apps_changed.emit(self._apps)
        self._on_key_clicked(APP_PREFIX + name)

    def _on_focus_changed(self, widget):
        self._focus_widget = widget

    # ── 底部按钮 ──────────────────────────────────────────────

    def _build_bottom_buttons(self, fn):
        col = QVBoxLayout()
        col.setSpacing(8)

        # 转为 MOBA 专用 / 转为常规按钮 (finish_dialog 移到底栏最左)
        self._moba_btn = QPushButton(t("moba.convert"))
        self._moba_btn.setFixedHeight(40)
        self._moba_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._moba_btn.setFont(_make_font(fn, 18))
        self._moba_btn.setStyleSheet(f"""
            QPushButton {{
                background: {C_GRAY}; color: #E0E0E0;
                border: none; border-radius: 6px;
            }}
            QPushButton:hover {{ background: {C_GRAY_H}; }}
        """)
        self._moba_btn.clicked.connect(self._toggle_moba_mode)
        col.addWidget(self._moba_btn)

        # 两个复制按钮并列: 复制按钮 (复制一个相同的按钮实例) / 复制配置 (打开配置刷)
        # 轮盘的扇区和圆环不能复制出实例: 「复制按钮」置灰, 和置灰的「删除」一致
        from core.button_config import is_brushable
        r1 = QHBoxLayout()
        r1.setSpacing(10)
        copy_btn = QPushButton(t("editor.copy_button"))
        copy_btn.setFixedHeight(40)
        copy_btn.setFont(_make_font(fn, 18))
        if self._is_wheel:
            copy_btn.setEnabled(False)
            copy_btn.setStyleSheet("""
                QPushButton {
                    background: #3A3A3A; color: #666666;
                    border: none; border-radius: 6px;
                }
            """)
        else:
            copy_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            copy_btn.setStyleSheet(f"""
                QPushButton {{
                    background: {C_GRAY}; color: #E0E0E0;
                    border: none; border-radius: 6px;
                }}
                QPushButton:hover {{ background: {C_GRAY_H}; }}
            """)
            copy_btn.clicked.connect(self._on_copy)
        r1.addWidget(copy_btn)
        self._copy_btn = copy_btn

        copy_cfg_btn = QPushButton(t("editor.copy_config"))
        copy_cfg_btn.setFixedHeight(40)
        copy_cfg_btn.setFont(_make_font(fn, 18))
        if is_brushable(self.data):
            copy_cfg_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            copy_cfg_btn.setToolTip(t("editor.copy_config_tip"))
            copy_cfg_btn.setStyleSheet(f"""
                QPushButton {{
                    background: {C_GRAY}; color: #E0E0E0;
                    border: none; border-radius: 6px;
                }}
                QPushButton:hover {{ background: {C_GRAY_H}; }}
            """)
            copy_cfg_btn.clicked.connect(self._on_copy_config)
        else:
            copy_cfg_btn.setEnabled(False)          # 防御: 字段不同的类型不参与配置刷 (见 core.button_config)
            copy_cfg_btn.setStyleSheet("""
                QPushButton {
                    background: #3A3A3A; color: #666666;
                    border: none; border-radius: 6px;
                }
            """)
        r1.addWidget(copy_cfg_btn)
        self._copy_config_btn = copy_cfg_btn
        col.addLayout(r1)

        # Row 2: Delete | Save
        r2 = QHBoxLayout()
        r2.setSpacing(10)

        del_btn = QPushButton(t("editor.delete"))
        del_btn.setFixedHeight(40)
        del_btn.setFont(_make_font(fn, 18))
        if self._is_wheel:
            # 轮盘项: 删除按钮显示但禁用（灰色）
            del_btn.setEnabled(False)
            del_btn.setStyleSheet("""
                QPushButton {
                    background: #3A3A3A; color: #666666;
                    border: none; border-radius: 6px;
                }
            """)
        else:
            # 普通按钮: 正常红色删除按钮
            del_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            del_btn.setStyleSheet(f"""
                QPushButton {{
                    background: {C_CLOSE}; color: #FFF;
                    border: none; border-radius: 6px;
                }}
                QPushButton:hover {{ background: {C_CLOSE_H}; }}
            """)
            del_btn.clicked.connect(self._on_delete)
        r2.addWidget(del_btn)
        self._del_btn = del_btn

        save_btn = QPushButton(t("editor.save"))
        save_btn.setFixedHeight(40)
        save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        save_btn.setFont(_make_font(fn, 18, bold=True))
        save_btn.setStyleSheet(f"""
            QPushButton {{
                background: {C_CYBER}; color: #FFF;
                border: none; border-radius: 6px;
            }}
            QPushButton:hover {{ background: {C_CYBER_H}; }}
        """)
        save_btn.clicked.connect(self._on_save)
        r2.addWidget(save_btn)
        self._save_btn = save_btn

        col.addLayout(r2)
        return col

    # ── 回调 ──────────────────────────────────────────────────

    def _on_save(self):
        # 名称
        name_w = self._fields.get('name')
        if isinstance(name_w, _FocusLineEdit):
            self.data.name = name_w.text()

        if self._can_moba and self._moba_mode:
            self._save_moba()
            return
        if self._can_moba:
            self.data.btn_type = BTN_TYPE_NORMAL

        # 键位字段 — 直接赋值，保持类型可追踪性
        def _read_tag(field_name):
            w = self._fields.get(field_name)
            return w.get_value() if isinstance(w, TagInput) else getattr(self.data, field_name, '')

        self.data.hover = _read_tag('hover')
        self.data.hover_toggle = _read_tag('hover_toggle')
        self.data.lclick = _read_tag('lclick')
        self.data.rclick = _read_tag('rclick')
        self.data.mclick = _read_tag('mclick')
        self.data.xbutton1 = _read_tag('xbutton1')
        self.data.xbutton2 = _read_tag('xbutton2')
        self.data.wheelup = _read_tag('wheelup')
        self.data.wheeldown = _read_tag('wheeldown')
        if hasattr(self.data, 'click_repeat'):
            self.data.click_repeat = self._read_click_repeat()

        # 模式
        self.data.hover_mode = self._hover_mode

        # 延迟 — 从 entry 读取，允许超过 slider 上限 1000
        try:
            self.data.hover_delay = max(0, int(self._hover_delay_entry.text()))
        except ValueError:
            self.data.hover_delay = self._hover_delay_slider.value()
        try:
            self.data.hover_release_delay = max(0, int(self._release_delay_entry.text()))
        except ValueError:
            self.data.hover_release_delay = self._release_delay_slider.value()
        try:
            self.data.hover_toggle_delay = max(
                0, int(self._hover_toggle_delay_entry.text()))
        except ValueError:
            self.data.hover_toggle_delay = self._hover_toggle_delay_slider.value()
        try:
            self.data.hover_toggle_release_delay = max(
                0, int(self._hover_toggle_release_delay_entry.text()))
        except ValueError:
            self.data.hover_toggle_release_delay = (
                self._hover_toggle_release_delay_slider.value())

        # 触发间隔 — 0=只发一次 down; 上限 1000ms (跟滑块一致)
        try:
            self.data.hover_repeat_interval = min(
                1000, max(0, int(self._hover_repeat_entry.text())))
        except ValueError:
            self.data.hover_repeat_interval = self._hover_repeat_slider.value()
        try:
            self.data.hover_toggle_repeat_interval = min(
                1000, max(0, int(self._hover_toggle_repeat_entry.text())))
        except ValueError:
            self.data.hover_toggle_repeat_interval = (
                self._hover_toggle_repeat_slider.value())

        # 更新状态机 (按当前 mode 选 delay + 触发间隔)
        if hasattr(self._item, '_hover_sm'):
            if self.data.hover_mode == 'toggle':
                _active_delay = self.data.hover_toggle_delay
                _release_delay = self.data.hover_toggle_release_delay
                _repeat = self.data.hover_toggle_repeat_interval
            else:
                _active_delay = self.data.hover_delay
                _release_delay = self.data.hover_release_delay
                _repeat = self.data.hover_repeat_interval
            self._item._hover_sm.update_config(
                self.data.hover_mode, _active_delay, _release_delay, _repeat)

        self._item.update()
        if hasattr(self._item, '_resize_handle'):   # 手柄颜色随类型变
            self._item._resize_handle.update()
        self.saved.emit(self.data)
        self.accept()

    def _save_moba(self):
        def _read(key, fallback):
            try:
                return int(getattr(self, f'_{key}_entry').text())
            except ValueError:
                return fallback
        self.data.btn_type = BTN_TYPE_MOBA
        self.data.hover = self._fields['moba_key'].get_value()
        self.data.hover_delay = max(0, _read('moba_hover_delay', self.data.hover_delay))
        self.data.moba_timeout = _read('moba_timeout', self.data.moba_timeout // 1000) * 1000
        self.data.moba_dim = _read('moba_dim', self.data.moba_dim)
        self.data.normalize_moba()
        if hasattr(self._item, '_hover_sm'):
            self._item._hover_sm.update_config('trigger', self.data.hover_delay, 0, 0)
        self._item.update()
        if hasattr(self._item, '_resize_handle'):   # 手柄颜色随类型变
            self._item._resize_handle.update()
        self.saved.emit(self.data)
        self.accept()

    def _on_delete(self):
        self.deleted.emit(self._item)
        self.accept()

    def _on_copy(self):
        if self._is_wheel:          # 扇区 / 圆环不能复制出实例 (旧版会在画布上冒出一个普通按钮)
            return
        self.copied.emit(self._item)
        self.accept()

    def _on_copy_config(self):
        """先保存当前改动并关掉编辑器, 再打开配置刷 (以这个按钮的配置为刷子)。"""
        self._on_save()
        self.config_brush_requested.emit(self._item)

    # ── 右栏 Tab 面板 ────────────────────────────────────────

    def _build_right_tabbed_panel(self, fn):
        """构建右栏: 统一 4 Tab [常规按键] [鼠标] [手柄按钮] [自定义宏]"""
        panel = QWidget()
        panel.setStyleSheet("background: transparent;")
        panel_lay = QVBoxLayout(panel)
        panel_lay.setContentsMargins(0, 0, 0, 0)
        panel_lay.setSpacing(8)

        # Tab 按钮行 (统一 4 个)
        tab_row = QHBoxLayout()
        tab_row.setSpacing(8)

        self._tab_keys_btn = QPushButton(t("macro.tab_keys"))
        self._tab_mouse_btn = QPushButton(t("macro.tab_mouse"))
        self._tab_gp_btn = QPushButton(t("macro.tab_gp"))
        self._tab_macros_btn = QPushButton(t("macro.tab_macros"))
        self._tab_app_btn = QPushButton(t("app.tab"))
        for i, btn in enumerate((self._tab_keys_btn, self._tab_gp_btn,
                                 self._tab_mouse_btn, self._tab_macros_btn,
                                 self._tab_app_btn)):
            btn.setFixedHeight(34)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFont(_make_font(fn, 14, bold=True))
            btn.clicked.connect(lambda _, ix=i: self._switch_tab(ix))
            tab_row.addWidget(btn)

        tab_row.addStretch()
        self._segments = segmented_row(tab_row)
        panel_lay.addLayout(tab_row)
        panel_lay.addSpacing(10)

        # Stacked widget — 固定 4 页
        self._tab_stack = QStackedWidget()
        self._tab_stack.setStyleSheet("background: transparent;")
        self._tab_stack.addWidget(self._build_key_palette(fn))    # 0 键盘
        self._tab_stack.addWidget(self._build_gp_palette(fn))     # 1 手柄
        self._tab_stack.addWidget(self._build_mouse_palette(fn))  # 2 鼠标
        self._tab_stack.addWidget(self._build_macro_tab(fn))      # 3 宏
        self._tab_stack.addWidget(self._build_app_tab(fn))        # 4 应用
        self._macro_tab_idx = 3

        panel_lay.addWidget(self._tab_stack, 1)

        self._switch_tab(0)
        return panel

    def _switch_tab(self, idx):
        self._tab_stack.setCurrentIndex(idx)
        self._segments.set_selected(idx)

    def _build_gp_palette(self, fn):
        """手柄按钮 Tab: 驱动就绪→按钮网格; 未就绪→安装引导。"""
        page = QWidget()
        page.setStyleSheet("background: transparent;")
        lay = QVBoxLayout(page)
        lay.setContentsMargins(10, 0, 10, 10)
        lay.setSpacing(0)
        self._gp_palette_layout = lay
        self._build_gp_palette_content(fn)
        return page

    def _build_gp_palette_content(self, fn):
        """填充/重建手柄 Tab 内容 — 委托共享 populate_gp_palette (驱动门控 + 安装热重载)。"""
        populate_gp_palette(self._gp_palette_layout, fn, self._on_gp_key_clicked, self)

    def _build_mouse_palette(self, fn):
        """构建鼠标操作 Tab: 分类标签 + 5 个鼠标按键 flow"""
        page = QWidget()
        page.setStyleSheet("background: transparent;")
        lay = QVBoxLayout(page)
        lay.setContentsMargins(10, 0, 10, 10)
        lay.setSpacing(0)

        cat_lbl = QLabel(f"── {t('key_cat.mouse_buttons')} ──")
        cat_lbl.setFont(_make_font(fn, 14, bold=True))
        cat_lbl.setStyleSheet(f"color: {C_CAT_LABEL}; background: transparent;")
        lay.addWidget(cat_lbl)
        lay.addSpacing(8)

        # 鼠标按键 flow (显示名称, 点击插入 mouse:xxx tag)
        mouse_keys = _get_mouse_keys()
        mouse_display_names = [label for label, _ in mouse_keys]
        mouse_tag_values = [tag for _, tag in mouse_keys]
        container = QWidget()
        container.setStyleSheet("background: transparent;")
        flow = _FlowWidget(
            mouse_display_names,
            lambda name: self._on_mouse_key_clicked(name),
            fn, container
        )
        c_lay = QVBoxLayout(container)
        c_lay.setContentsMargins(0, 0, 0, 0)
        c_lay.setSpacing(0)
        c_lay.addWidget(flow)
        lay.addWidget(container)

        # 存储 display_name → tag 映射
        self._mouse_name_to_tag = dict(zip(mouse_display_names, mouse_tag_values))

        lay.addStretch()
        return page

    def _on_mouse_key_clicked(self, display_name):
        tag = self._mouse_name_to_tag.get(display_name, display_name)
        self._on_key_clicked(tag)

    # ── 宏 Tab (列表化, 参考 profile_manager_dialog) ─────────

    def _build_macro_tab(self, fn):
        """构建自定义宏 Tab: 横条列表 + 底部「新建」按钮"""
        page = QWidget()
        page.setStyleSheet("background: transparent;")
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)

        # 分类标题 (与常规按键分类标签风格一致)
        cat_lbl = QLabel(f"── {t('macro.macro_list_label')} ──")
        cat_lbl.setFont(_make_font(fn, 14, bold=True))
        cat_lbl.setStyleSheet(f"color: {C_CAT_LABEL}; background: transparent;")
        cat_lbl.setContentsMargins(10, 0, 0, 0)
        lay.addWidget(cat_lbl)

        # 宏列表 (QListWidget, 与 profile_manager_dialog 一致)
        self._macro_list = QListWidget()
        self._macro_list.setStyleSheet(f"""
            QListWidget {{
                background: {C_PM_BG};
                border: none; outline: none;
            }}
            QListWidget::item {{
                background: transparent; padding: 0px;
                border: none; margin-right: 0px;
            }}
            QListWidget::item:selected {{ background: transparent; }}
            QListWidget::item:hover {{ background: transparent; }}
            QScrollBar:vertical {{
                background: transparent; width: 8px; border: none;
            }}
            QScrollBar::handle:vertical {{
                background: #404040; border-radius: 6px; min-height: 30px;
            }}
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
            QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}
        """)
        self._macro_list.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self._macro_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        lay.addWidget(self._macro_list, 1)

        # 底部「新建」按钮 (紫色, icon + 文字双 label)
        _detect_icon_font()
        new_btn = QPushButton()
        new_btn.setFixedHeight(40)
        new_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        new_btn.setStyleSheet(f"""
            QPushButton {{
                background: {self.C_MACRO}; color: #FFF;
                border: none; border-radius: 6px;
            }}
            QPushButton:hover {{ background: #7C3AED; }}
        """)
        nb_lay = QHBoxLayout(new_btn)
        nb_lay.setContentsMargins(0, 0, 0, 0)
        nb_lay.setSpacing(4)
        nb_lay.addStretch()
        if _ICON_FONT:
            nb_icon = QLabel("\uE710")
            nb_icon.setFont(_make_font(_ICON_FONT, 16))
        else:
            nb_icon = QLabel("+")
            nb_icon.setFont(_make_font(fn, 16, bold=True))
        nb_icon.setStyleSheet("color: #FFF; background: transparent;")
        nb_icon.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        nb_lay.addWidget(nb_icon)
        nb_text = QLabel(t("macro.new"))
        nb_text.setFont(_make_font(fn, 16))
        nb_text.setStyleSheet("color: #FFF; background: transparent;")
        nb_text.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        nb_lay.addWidget(nb_text)
        nb_lay.addStretch()
        new_btn.clicked.connect(self._new_macro)
        lay.addWidget(new_btn)

        # 延迟到下一帧事件循环再填充列表，确保 QListWidget 已完成布局
        QTimer.singleShot(0, self._rebuild_macro_list)
        return page

    def _rebuild_macro_list(self):
        """重建宏列表 (横条风格, 参考 _ProfileRowWidget)"""
        fn = get_font()
        _detect_icon_font()
        self._macro_list.clear()

        ROW_H = 40

        if not self._macros:
            # 空状态提示
            hint_item = QListWidgetItem()
            hint_item.setSizeHint(QSize(0, 60))
            hint_item.setFlags(Qt.ItemFlag.NoItemFlags)
            self._macro_list.addItem(hint_item)
            hint = QLabel(t("macro.no_macros_hint"))
            hint.setFont(_make_font(fn, 14))
            hint.setStyleSheet("color: #666; background: transparent;")
            hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
            hint.setWordWrap(True)
            self._macro_list.setItemWidget(hint_item, hint)
            return

        for i, macro in enumerate(self._macros):
            name = macro.get('name', f'Macro {i+1}')

            # 行容器 (横条)
            row = QFrame()
            row.setFixedHeight(ROW_H)
            row.setObjectName("macro_row")
            row.setStyleSheet(f"""
                QFrame#macro_row {{
                    background: {C_GRAY}; border-radius: 6px;
                }}
                QFrame#macro_row:hover {{
                    background: {self.C_MACRO};
                }}
            """)
            row.setCursor(Qt.CursorShape.PointingHandCursor)

            row_lay = QHBoxLayout(row)
            row_lay.setContentsMargins(15, 0, 10, 0)
            row_lay.setSpacing(6)

            # 名称 (左对齐, 占满剩余空间)
            name_lbl = QLabel(name)
            name_lbl.setFont(_make_font(fn, 14))
            name_lbl.setStyleSheet("color: white; background: transparent;")
            name_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            row_lay.addWidget(name_lbl, 1)

            # 编辑 icon
            btn_size = 30
            edit_btn = QPushButton()
            edit_btn.setFixedSize(btn_size, btn_size)
            edit_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            if _ICON_FONT:
                edit_btn.setText("\uE70F")
                edit_btn.setFont(_make_font(_ICON_FONT, 14))
            else:
                edit_btn.setText("\u270E")
                edit_btn.setFont(_make_font(fn, 14))
            edit_btn.setStyleSheet(f"""
                QPushButton {{
                    color: white; background: transparent; border: none;
                }}
                QPushButton:hover {{ background: rgba(255,255,255,0.15); border-radius: 6px; }}
            """)
            edit_btn.clicked.connect(lambda _, idx=i: self._edit_macro(idx))
            row_lay.addWidget(edit_btn)

            # 复制 icon
            copy_btn = QPushButton()
            copy_btn.setFixedSize(btn_size, btn_size)
            copy_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            if _ICON_FONT:
                copy_btn.setText("\uE8C8")
                copy_btn.setFont(_make_font(_ICON_FONT, 14))
            else:
                copy_btn.setText("\u2398")
                copy_btn.setFont(_make_font(fn, 14))
            copy_btn.setStyleSheet(f"""
                QPushButton {{
                    color: white; background: transparent; border: none;
                }}
                QPushButton:hover {{ background: rgba(255,255,255,0.15); border-radius: 6px; }}
            """)
            copy_btn.clicked.connect(lambda _, idx=i: self._copy_macro(idx))
            row_lay.addWidget(copy_btn)

            # 删除 icon
            del_btn = QPushButton()
            del_btn.setFixedSize(btn_size, btn_size)
            del_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            if _ICON_FONT:
                del_btn.setText("\uE74D")
                del_btn.setFont(_make_font(_ICON_FONT, 14))
            else:
                del_btn.setText("\u2715")
                del_btn.setFont(_make_font(fn, 12))
            del_btn.setStyleSheet(f"""
                QPushButton {{
                    color: white; background: transparent; border: none;
                }}
                QPushButton:hover {{ background: rgba(255,255,255,0.15); border-radius: 6px; }}
            """)
            del_btn.clicked.connect(lambda _, idx=i: self._delete_macro(idx))
            row_lay.addWidget(del_btn)

            # 点击行空白区域 → 添加 macro tag
            row.mousePressEvent = lambda e, n=name: self._insert_macro_tag(n)

            item = QListWidgetItem()
            item.setSizeHint(QSize(0, ROW_H + 10))
            self._macro_list.addItem(item)
            self._macro_list.setItemWidget(item, row)

    def _emit_macros_changed(self):
        """发统一宏池变更信号"""
        self.xmacros_changed.emit(self._macros)

    def _insert_macro_tag(self, macro_name):
        """点击宏行 → 添加 xmacro:name 到当前 TagInput"""
        w = self._focus_widget
        if w and isinstance(w, TagInput):
            w.add_tag(f"xmacro:{macro_name}")

    def _new_macro(self):
        from views.macro_editor_dialog import MacroEditorDialog
        names = [m.get('name', '') for m in self._macros]
        dlg = MacroEditorDialog(existing_names=names, parent=self, mode='mix', apps=self._apps)
        dlg.macro_saved.connect(lambda data: self._on_macro_editor_saved(data, -1))
        dlg.apps_changed.connect(self._on_nested_apps_changed)
        dlg.exec()

    def _edit_macro(self, idx):
        from views.macro_editor_dialog import MacroEditorDialog
        data = copy.deepcopy(self._macros[idx])
        names = [m.get('name', '') for m in self._macros]
        dlg = MacroEditorDialog(macro_data=data, existing_names=names, parent=self, mode='mix', apps=self._apps)
        dlg.macro_saved.connect(lambda d: self._on_macro_editor_saved(d, idx))
        dlg.apps_changed.connect(self._on_nested_apps_changed)
        dlg.exec()

    def _on_nested_apps_changed(self, apps_list):
        self._apps = [dict(a) for a in apps_list]
        self.apps_changed.emit(self._apps)

    def _copy_macro(self, idx):
        """复制宏 — deep copy + 名称加 _copy 后缀，直接追加"""
        src = self._macros[idx]
        new_macro = copy.deepcopy(src)
        base_name = src.get('name', f'Macro {idx+1}')
        existing = {m.get('name', '') for m in self._macros}
        # 生成不重复的名称
        candidate = f"{base_name}_copy"
        n = 2
        while candidate in existing:
            candidate = f"{base_name}_copy{n}"
            n += 1
        new_macro['name'] = candidate
        self._macros.append(new_macro)
        self._rebuild_macro_list()
        self._emit_macros_changed()

    def _delete_macro(self, idx):
        from views.profile_manager_dialog import _StyledConfirmDialog
        name = self._macros[idx].get('name', '')
        msg = t("macro.confirm_delete").replace("{name}", name)
        dlg = _StyledConfirmDialog(
            t("macro.confirm_delete_title"), msg,
            parent=self, accent_color="#8B5CF6")
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self._macros.pop(idx)
            self._rebuild_macro_list()
            self._emit_macros_changed()

    def _on_macro_editor_saved(self, data, idx):
        if idx >= 0 and idx < len(self._macros):
            self._macros[idx] = data
        else:
            self._macros.append(data)
        self._rebuild_macro_list()
        self._emit_macros_changed()

    # ── 定位 ──────────────────────────────────────────────────

    def _center_on_screen(self):
        from PyQt6.QtCore import QRect
        _ps = QApplication.primaryScreen()
        screen = _ps.geometry() if _ps else QRect(0, 0, 1920, 1080)
        x = (screen.width() - self.width()) // 2
        y = (screen.height() - self.height()) // 2
        self.move(x, y)


# ═══════════════════════════════════════════════════════════════
# _FlowWidget — 自适应换行的键位按钮容器
# ═══════════════════════════════════════════════════════════════

class _FlowWidget(QWidget):
    """Flow layout: 根据容器宽度自动换行排列按钮。"""

    TAG_H = 40
    TAG_GAP_X = 8
    TAG_GAP_Y = 8
    TAG_PAD_X = 12
    TAG_MIN_W = 40

    def __init__(self, keys, on_click, fn, parent=None):
        super().__init__(parent)
        self._keys = keys
        self._on_click = on_click
        self._fn = fn
        self._buttons = []
        self.setStyleSheet("background: transparent;")

        from core.key_names import display
        for key in keys:
            btn = QPushButton(display(key), self)     # 显示短名, 点击仍传原键名
            btn.setFont(_make_font(fn, 14))
            btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setStyleSheet(f"""
                QPushButton {{
                    background: {C_TAG_BG}; color: {C_TAG_TEXT};
                    border: none; border-radius: {SMALL_RADIUS}px;
                    padding: 0 {self.TAG_PAD_X}px;
                }}
                QPushButton:hover {{ background: {C_TAG_HOVER}; }}
            """)
            btn.setFixedHeight(self.TAG_H)
            # 根据文字宽度设置按钮宽度
            fm = btn.fontMetrics()
            text_w = fm.horizontalAdvance(btn.text())
            btn.setFixedWidth(max(self.TAG_MIN_W, text_w + self.TAG_PAD_X * 2))
            btn.clicked.connect(lambda checked, k=key: self._on_click(k))
            self._buttons.append(btn)

        # 初始布局延迟到 resizeEvent（构造时宽度为 0）

    def _do_layout(self):
        if not self._buttons:
            return
        w = self.width()
        avail_w = w if w > 0 else 520
        x, y = 0, 0
        row_h = self.TAG_H + self.TAG_GAP_Y

        for btn in self._buttons:
            bw = btn.width()
            if x + bw > avail_w and x > 0:
                x = 0
                y += row_h
            btn.move(x, y)
            btn.show()
            x += bw + self.TAG_GAP_X

        total_h = y + self.TAG_H + 4
        self.setFixedHeight(total_h)

    def resizeEvent(self, event):
        self._do_layout()
        super().resizeEvent(event)
