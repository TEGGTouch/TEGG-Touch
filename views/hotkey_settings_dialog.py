"""
TEGG Touch 蛋挞 (PyQt6) - hotkey_settings_dialog.py
快捷键设置弹窗 — 双栏布局匹配原版: 左侧表单 + 右侧键位面板。

原版布局 (~900×880):
  左栏 380px: 热键字段(带色点+描述) + 延迟滑块 + 语言切换 + Reset/Save
  右栏 500px: 滚动键位面板 (分类, flow 布局)
"""

from PyQt6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QGridLayout,
    QLineEdit, QLabel, QSlider, QPushButton, QWidget,
    QScrollArea, QFrame, QApplication, QStackedWidget,
    QComboBox, QColorDialog,
)
from PyQt6.QtCore import Qt, QSize, pyqtSignal
from PyQt6.QtGui import QFont, QColor, QPainter, QPen, QBrush, QPixmap

import os
import webbrowser

from core.i18n import t, get_font, load_locale, get_lang
from views.ui_components import SMALL_RADIUS, RECESSED_BG, segmented_row, text_on_surface, ui_text
from views.color_picker_dialog import ColorPickerDialog
from core.constants import (
    DEFAULT_HOTKEYS, get_hotkey_labels, APP_VERSION, get_app_title, APP_DIR,
    DEFAULT_CURSOR_STYLES, CURSOR_SCALE_OPTIONS, CURSOR_BASE_SIZE,
)
from core.config_manager import load_hotkeys, save_hotkeys
from scene.virtual_cursor_item import render_cursor_pixmap, clear_cursor_render_cache

C_INPUT_BG = RECESSED_BG

# ── 颜色 ──
C_PM_BG = "#2D2D2D"
C_GRAY = "#3A3A3A"
C_GRAY_H = "#505050"
C_CLOSE = "#6E1E1E"
C_CLOSE_H = "#8B2020"
C_CYBER = "#0C4A6E"
C_CYBER_H = "#0284C7"
C_TAG_BG = "#404040"
C_TAG_HOVER = "#555555"
C_TAG_TEXT = "#E0E0E0"
C_CAT_LABEL = "#888888"

# 各热键字段的强调色
HOTKEY_COLORS = {
    'key_remap':      '#F59E0B',
    'cursor':         '#0D9488',
    'collapse':       '#9333EA',
    'voice':          '#10B981',
    'auto_center':    '#176F2C',
    'toggle_buttons': '#6B7280',
    'soft_keyboard':  '#0284C7',
    'pt_on':          '#6B7280',
    'pt_off':         '#1976D2',
    'stop':           '#C42B1C',
}

# 键位面板分类 — 惰性初始化，避免模块加载时 t() 未就绪
_SETTINGS_KEY_CATEGORIES_CACHE = None

def _get_settings_key_categories():
    global _SETTINGS_KEY_CATEGORIES_CACHE
    if _SETTINGS_KEY_CATEGORIES_CACHE is None:
        _SETTINGS_KEY_CATEGORIES_CACHE = [
            (t("key_cat.modifiers"), ["ctrl", "shift", "alt", "windows"]),
            (t("key_cat.fkeys"), [f"f{i}" for i in range(1, 13)]),
            (t("key_cat.letters"), [chr(c) for c in range(ord('a'), ord('z') + 1)]),
            (t("key_cat.numbers"), [str(i) for i in range(10)]),
            (t("key_cat.punctuation"), [",", ".", "/", ";", "'", "[", "]", "\\", "-", "=", "`"]),
            (t("key_cat.other"), ["home", "end", "pageup", "pagedown", "insert", "delete",
                                   "print screen", "scroll lock", "pause",
                                   "up", "down", "left", "right"]),
            (t("key_cat.numpad"), [f"num {i}" for i in range(10)] + ["num lock",
                                    "num *", "num +", "num -", "num /", "num .", "num enter"]),
        ]
    return _SETTINGS_KEY_CATEGORIES_CACHE


def _make_font(name, px, bold=False):
    f = QFont(name)
    f.setPixelSize(px)
    if bold:
        f.setWeight(QFont.Weight.Bold)
    return f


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


# ── 自适应宽度语言按钮（参照 edit_toolbar._IconTextBtn 的 sizeHint）──
class _LangBtn(QPushButton):
    def sizeHint(self):
        lay = self.layout()
        if lay:
            m = self.contentsMargins()
            s = lay.sizeHint()
            return QSize(
                s.width() + m.left() + m.right(),
                max(s.height() + m.top() + m.bottom(), self.minimumHeight()))
        return super().sizeHint()


# ── 色点 ──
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


# ── 可让位的标签 (窄屏时隐藏文字, 不撑宽卡片) ──
class _YieldingLabel(QLabel):
    def minimumSizeHint(self):
        return QSize(0, super().minimumSizeHint().height())

    def paintEvent(self, event):
        if self.fontMetrics().horizontalAdvance(self.text()) <= self.contentsRect().width():
            super().paintEvent(event)


# ── Tag 输入控件 ──
class TagInput(QWidget):
    """Tag 输入控件: 显示彩色标签，点击面板添加，BackSpace 删除。"""

    focusChanged = pyqtSignal(object)

    def __init__(self, initial_value="", accent_color="#0284C7", parent=None):
        super().__init__(parent)
        self.tags: list[str] = []
        self._accent = accent_color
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
                w.deleteLater()

        fn = get_font()
        for tag_name in self.tags:
            lbl = QLabel(tag_name)
            lbl.setFont(_make_font(fn, 12, bold=True))
            lbl.setStyleSheet(f"""
                QLabel {{
                    background: {self._accent}; color: {text_on_surface(self._accent)};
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
        event.accept()

    def add_tag(self, key_name: str):
        self.tags.append(key_name)
        self._build_tags()

    def get_value(self) -> str:
        return "+".join(self.tags)


# ── Flow 键位按钮容器 ──
class _FlowKeys(QWidget):
    TAG_H = 40
    TAG_GAP_X = 8
    TAG_GAP_Y = 8
    TAG_PAD_X = 12
    TAG_MIN_W = 40

    def __init__(self, keys, on_click, fn, parent=None):
        super().__init__(parent)
        self._buttons = []
        self.setStyleSheet("background: transparent;")

        for key in keys:
            btn = QPushButton(key, self)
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
            fm = btn.fontMetrics()
            tw = fm.horizontalAdvance(key)
            btn.setFixedWidth(max(self.TAG_MIN_W, tw + self.TAG_PAD_X * 2))
            btn.clicked.connect(lambda checked, k=key: on_click(k))
            self._buttons.append(btn)

        if parent:
            parent.resizeEvent = self._do_layout_event

    def _do_layout_event(self, event):
        self._do_layout()

    def _do_layout(self):
        if not self._buttons:
            return
        avail_w = self.parent().width() - 20 if self.parent() else 460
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
        self.setFixedHeight(y + self.TAG_H + 4)

    def resizeEvent(self, event):
        self._do_layout()
        super().resizeEvent(event)


class HotkeySettingsDialog(QDialog):
    """快捷键设置弹窗 — 双栏布局"""

    settings_saved = pyqtSignal()
    defaults_reset = pyqtSignal()   # 重置默认时发出，通知主窗口重置透明度和工具栏位置
    language_changed = pyqtSignal(str)
    restart_requested = pyqtSignal()
    feedback_unread_changed = pyqtSignal(int)   # 问题反馈页读到的「有新回复的反馈条数」

    SIDEBAR_W = 168
    PAGE_COMPONENTS = 6
    PAGE_FEEDBACK = 7
    PAGE_PRIVACY = 8
    PAGE_AI = 9
    CONTENT_W = 440                                # 中间内容区 (快捷键/语言页)
    LEFT_W = SIDEBAR_W + 10 + 1 + 10 + CONTENT_W   # = 551 (sidebar+spacing+divider+spacing+content)
    PADDING = 20
    WIN_W = 1280
    WIN_H = 820
    # 右侧 wrapper = 剩余宽度 (含 divider + spacing + palette)
    RIGHT_PANEL_W = WIN_W - LEFT_W - 20 - PADDING * 2   # = 589
    RIGHT_W = RIGHT_PANEL_W - 1 - 10                    # = 578 (palette 实际宽度)
    # 关于页撑满: left_wrapper 占满 columns 内部 (sidebar 仍贴左, content 撑剩余)
    WIDE_LEFT_W = WIN_W - PADDING * 2                                # = 1160
    WIDE_CONTENT_W = WIDE_LEFT_W - SIDEBAR_W - 10 - 1 - 10           # = 1009

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        from views.ui_components import dialog_size
        actual_width, actual_height = dialog_size(self, (1280, 820))
        self.WIN_W = actual_width
        self.RIGHT_PANEL_W = actual_width - self.LEFT_W - 70
        self.RIGHT_W = self.RIGHT_PANEL_W - 11
        self.WIDE_LEFT_W = actual_width - 48
        self.WIDE_CONTENT_W = self.WIDE_LEFT_W - self.SIDEBAR_W - 21
        self.setFixedSize(actual_width, actual_height)

        self._hotkeys = load_hotkeys()
        self._focus_widget = None
        self._init_ui()
        from views.ui_components import finish_dialog, scroll_widget
        page_actions = []
        actions = []
        for index in (0, 1, 5):
            page = self._stack.widget(index)
            buttons = [b for b in page.findChildren(QPushButton)
                       if b.text() in (t("hotkey.save"), t("hotkey.reset"),
                                       t("hotkey.cursor_reset_arrow"), t("hotkey.cursor_reset_ball"))]
            actions.extend(buttons)
            page_actions.append((page, buttons))
        current = self._stack.currentIndex()
        for index in range(self._stack.count()):
            page = self._stack.widget(index)
            self._stack.removeWidget(page)
            self._stack.insertWidget(index, scroll_widget(page))
        self._stack.setCurrentIndex(current)
        finish_dialog(self, (1280, 820), actions=actions, columns=True, guidance=None,
                      page_actions=page_actions)
        # 不要整条底栏: 左侧菜单到底; 有「保存 / 重置」的三页 (快捷键 0 / 光标配色 1 / 按钮配色 5)
        # 在右边内容区底部放一行 [提示文字 … 按钮]
        self._footer_pages = {page_index for page_index, (page, buttons) in zip((0, 1, 5), page_actions) if buttons}
        self._relayout_actions()
        self._select_page(self._stack.currentIndex())
        for binding in self._ui_action_filters:
            binding.sync()
        self._center_on_screen()
        self._drag_pos = None

    def _init_ui(self):
        fn = get_font()

        # ── 容器 ──
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        container = QFrame()
        container.setObjectName("hs_container")
        container.setStyleSheet(f"""
            QFrame#hs_container {{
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

        _detect_icon_font()
        gear_icon = QLabel("\uE713" if _ICON_FONT else "\u2699")
        if _ICON_FONT:
            gear_icon.setFont(_make_font(_ICON_FONT, 20))
        else:
            gear_icon.setFont(_make_font(fn, 20))
        gear_icon.setStyleSheet("color: white; background: transparent;")
        title_row.addWidget(gear_icon)
        title_row.addSpacing(6)

        title_lbl = QLabel(t("hotkey.title"))
        title_lbl.setFont(_make_font(fn, 18, bold=True))
        title_lbl.setStyleSheet("color: white; background: transparent;")
        title_row.addWidget(title_lbl)
        title_row.addStretch()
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

        # title 行与下方 columns 之间的间距 (tip 已挪到右栏顶部)
        root.addSpacing(12)

        # ── 左 wrapper(固定) + 右 wrapper(可隐藏) + addStretch ──
        # 左 wrapper 固定宽度, 保证 sidebar 永远在最左; 右 wrapper 在语言页时整体隐藏
        columns = QHBoxLayout()
        columns.setSpacing(0)

        # ════ 左侧 wrapper: sidebar | 分隔线 | stack ════
        # 关于页时会被 _select_page 拉宽到 WIDE_LEFT_W
        self._left_wrapper = QWidget()
        self._left_wrapper.setFixedWidth(self.LEFT_W)
        ll = QHBoxLayout(self._left_wrapper)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.setSpacing(0)

        sidebar = self._build_sidebar(fn)
        self._sidebar_widget = sidebar
        self._ll = ll
        self._columns = columns
        ll.addWidget(sidebar)
        ll.addSpacing(10)

        sb_divider = QFrame()
        sb_divider.setFixedWidth(1)
        sb_divider.setStyleSheet("background: #444;")
        self._sb_divider = sb_divider
        ll.addWidget(sb_divider)
        ll.addSpacing(10)

        # 中间内容 (Stacked)
        labels = get_hotkey_labels()
        descriptions = {
            'key_remap': t("hotkey.desc_key_remap"),
            'cursor': t("hotkey.desc_cursor"),
            'collapse': t("hotkey.desc_collapse"),
            'voice': t("hotkey.desc_voice"),
            'auto_center': t("hotkey.desc_auto_center"),
            'toggle_buttons': t("hotkey.desc_toggle_buttons"),
            'soft_keyboard': t("hotkey.desc_soft_keyboard"),
            'pt_on': t("hotkey.desc_pt_on"),
            'pt_off': t("hotkey.desc_pt_off"),
            'stop': t("hotkey.desc_stop"),
        }

        self._key_edits = {}

        self._stack = QStackedWidget()
        self._stack.setFixedWidth(self.CONTENT_W)
        self._stack.setStyleSheet("background: transparent;")

        # 页 0: 快捷键设置
        self._hotkey_page = self._build_hotkey_page(fn, labels, descriptions)
        self._stack.addWidget(self._hotkey_page)

        # 页 1: 光标配色
        self._cursor_page = self._build_cursor_page(fn)
        self._stack.addWidget(self._cursor_page)

        # 页 2: 语言设置
        self._language_page = self._build_language_page(fn)
        self._stack.addWidget(self._language_page)

        # 页 3: 日志 (诊断报告)
        self._log_page = self._build_log_page(fn)
        self._stack.addWidget(self._log_page)

        # 页 4: 关于蛋挞
        self._about_page = self._build_about_page(fn)
        self._stack.addWidget(self._about_page)

        # 页 5: 按钮配色 (含方向盘)
        self._button_color_page = self._build_button_color_page(fn)
        self._stack.addWidget(self._button_color_page)

        # 页 6: 驱动和组件 (需要另外安装 / 更新的东西, 见 views/components_page.py)
        from views.components_page import ComponentsPage
        self._components_page = ComponentsPage(self)
        self._stack.addWidget(self._components_page)

        # 页 7: 问题反馈 (views/feedback_page.py); 页 8: 数据与隐私 (views/privacy_page.py)
        from views.feedback_page import FeedbackPage
        self._feedback_page = FeedbackPage(self)
        self._feedback_page.unread_changed.connect(self.feedback_unread_changed.emit)
        self._stack.addWidget(self._feedback_page)
        from views.privacy_page import PrivacyPage
        self._privacy_page = PrivacyPage(self)
        self._stack.addWidget(self._privacy_page)

        # 页 9: AI 接入 (views/ai_page.py) — 让用户自己的 AI 助手通过 MCP 设置蛋挞
        from views.ai_page import AiPage
        self._ai_page = AiPage(self)
        self._stack.addWidget(self._ai_page)

        ll.addWidget(self._stack)

        columns.addWidget(self._left_wrapper)
        columns.addSpacing(20)

        # ════ 右侧 wrapper: 分隔线 | (tip + 细线 + 键位面板) ════
        # 语言/关于页时整体隐藏 → 两列布局
        self._right_wrapper = QWidget()
        self._right_wrapper.setFixedWidth(self.RIGHT_PANEL_W)
        rl = QHBoxLayout(self._right_wrapper)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(0)

        divider = QFrame()
        divider.setFixedWidth(1)
        divider.setStyleSheet("background: #444;")
        rl.addWidget(divider)
        rl.addSpacing(10)

        # 右栏内部: tip + 细线 + 键位面板 (常驻顶部, 不随键位面板滚动)
        right_inner = QVBoxLayout()
        right_inner.setContentsMargins(0, 0, 0, 0)
        right_inner.setSpacing(0)

        tip = QLabel(t("hotkey.tip"))
        tip.setFont(_make_font(fn, 14))
        tip.setStyleSheet("color: #888; background: transparent;")
        tip.setWordWrap(True)
        tip.setContentsMargins(10, 0, 10, 0)
        right_inner.addWidget(tip)
        right_inner.addSpacing(8)

        tip_sep = QFrame()
        tip_sep.setFixedHeight(1)
        tip_sep.setStyleSheet("background: #444;")
        right_inner.addWidget(tip_sep)
        right_inner.addSpacing(8)

        self._right_palette = self._build_key_palette(fn)
        right_inner.addWidget(self._right_palette, 1)

        rl.addLayout(right_inner, 1)

        columns.addWidget(self._right_wrapper)
        columns.addStretch()   # 关键: right_wrapper 隐藏时余量在末尾, sidebar 不偏移

        root.addLayout(columns, 1)

        # 默认显示快捷键页
        self._select_page(0)

    # ── 侧边菜单 ──

    def _build_sidebar(self, fn):
        sb = QWidget()
        sb.setFixedWidth(self.SIDEBAR_W)
        sb.setStyleSheet("background: transparent;")
        v = QVBoxLayout(sb)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(6)

        self._sidebar_btns = []
        # 三组, 组间细分割线: 调整使用 | 维护 | 支持与隐私
        items = [
            (t("hotkey.menu_hotkeys"), 0),
            (t("hotkey.menu_cursor"), 1),
            (t("hotkey.menu_button_colors"), 5),
            (t("hotkey.menu_language"), 2),
            None,
            (ui_text('驱动和组件', 'Components'), self.PAGE_COMPONENTS),
            (ui_text('AI 接入', 'AI'), self.PAGE_AI),
            (t("hotkey.menu_log"), 3),
            None,
            (ui_text('问题反馈', 'Feedback'), self.PAGE_FEEDBACK),
            (ui_text('数据与隐私', 'Privacy'), self.PAGE_PRIVACY),
            (t("hotkey.menu_about"), 4),
        ]
        for item in items:
            if item is None:
                v.addSpacing(4)
                line = QFrame()
                line.setFixedHeight(1)
                line.setStyleSheet("background: #444; border: none;")
                v.addWidget(line)
                v.addSpacing(4)
                continue
            label_text, idx = item
            b = QPushButton(label_text)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setFixedHeight(40)
            b.setFont(_make_font(fn, 15, bold=True))
            b.clicked.connect(lambda _, i=idx: self._select_page(i))
            v.addWidget(b)
            self._sidebar_btns.append((idx, b))

        v.addStretch()
        return sb

    def open_components(self):
        """Jump to 驱动和组件 (from 摄像头设置 → 管理)."""
        self._select_page(self.PAGE_COMPONENTS)

    def open_page(self, name):
        """Jump to a page by name: 'components' | 'feedback' | 'privacy'."""
        index = {'components': self.PAGE_COMPONENTS, 'feedback': self.PAGE_FEEDBACK,
                 'privacy': self.PAGE_PRIVACY, 'ai': self.PAGE_AI}.get(name)
        if index is not None:
            self._select_page(index)

    def _relayout_actions(self):
        """Move the shell's footer buttons into a row under the content (right of the sidebar), with
        the hint text, and let the sidebar run to the bottom. The shell footer itself stays hidden."""
        from views.ui_components import guide_label
        footer = self._ui_footer
        footer.hide()
        flay = footer.layout()
        buttons = [flay.itemAt(i).widget() for i in range(flay.count())
                   if isinstance(flay.itemAt(i).widget(), QPushButton)]
        row_widget = QWidget()
        row_widget.setStyleSheet('background: transparent;')
        row = QHBoxLayout(row_widget)
        row.setContentsMargins(0, 12, 0, 0)
        row.setSpacing(10)
        self._action_hint = guide_label('', '')
        row.addWidget(self._action_hint, 1)
        for button in buttons:
            flay.removeWidget(button)
            row.addWidget(button)
        self._action_row = row_widget
        # Sidebar + divider leave the left wrapper and span the whole body height.
        ll = self._ll
        ll.removeWidget(self._sidebar_widget)
        ll.removeWidget(self._sb_divider)
        for index in range(ll.count() - 1, -1, -1):
            if ll.itemAt(index).spacerItem():
                ll.takeAt(index)
        body = self._ui_body.layout()
        index = next(i for i in range(body.count()) if body.itemAt(i).layout() is self._columns)
        body.takeAt(index)
        outer = QHBoxLayout()
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(self._sidebar_widget)
        outer.addSpacing(10)
        outer.addWidget(self._sb_divider)
        outer.addSpacing(10)
        content = QVBoxLayout()
        content.setContentsMargins(0, 0, 0, 0)
        content.setSpacing(0)
        content.addLayout(self._columns, 1)
        content.addWidget(row_widget)
        outer.addLayout(content, 1)
        body.insertLayout(index, outer, 1)
        self._side_w = self.SIDEBAR_W + 21

    # 各页底部的说明: 只讲本页按钮实际做什么 (保存会一起保存所有页的改动并关闭设置)
    ACTION_HINTS = {
        0: ('点输入框，再点右侧按键或直接按键来设置。「保存」后生效并关闭设置。'
            '「重置默认」把快捷键填回默认值（保存后生效），并立即恢复光标和按钮配色、透明度、缩放和运行工具栏位置。',
            'Click a box, then click keys on the right or press them. Save applies and closes Settings. '
            'Reset Defaults refills the default hotkeys (applied on Save) and immediately restores cursor and button colors, '
            'opacity, scale and the run toolbar position.'),
        1: ('点「箭头」或「圆球」卡片选择使用哪种光标，分别设置穿透开 / 关时的颜色和大小。'
            '「重置箭头」「重置圆球」只恢复对应光标的默认样式。「保存」后生效并关闭设置。',
            'Click the Arrow or Ball card to choose the cursor, then set its colors and size for pass-through on / off. '
            'Each reset restores only that cursor. Save applies and closes Settings.'),
        5: ('每组只选一个基色，填充、描边、字色等颜色自动配好。「重置该组」只恢复那一组的默认颜色。「保存」后生效并关闭设置。',
            'Pick one base color per group; fill, outline and text colors follow automatically. '
            '"Reset group" restores only that group. Save applies and closes Settings.'),
    }

    def _sync_footer(self):
        row = getattr(self, '_action_row', None)
        if row is not None and hasattr(self, '_footer_pages'):
            index = self._stack.currentIndex()
            row.setVisible(index in self._footer_pages)
            hint = self.ACTION_HINTS.get(index)
            if hint:
                self._action_hint.setText(ui_text(*hint))

    def _select_page(self, idx):
        self._stack.setCurrentIndex(idx)
        self._sync_footer()
        # 高亮选中项 (按各按钮存的 page idx 匹配, 非显示顺序)
        for page_i, b in self._sidebar_btns:
            selected = (page_i == idx)
            bg = C_CYBER if selected else "transparent"
            bg_h = C_CYBER_H if selected else C_GRAY_H
            fg = "#FFF" if selected else "#CCC"
            b.setStyleSheet(f"""
                QPushButton {{
                    background: {bg}; color: {fg};
                    border: none; border-radius: 6px;
                    text-align: left; padding: 0 12px;
                }}
                QPushButton:hover {{ background: {bg_h}; color: #FFF; }}
            """)
        # 仅快捷键页(0)显示右侧键位面板; 其余页隐藏 right_wrapper → 两列
        if hasattr(self, '_right_wrapper'):
            self._right_wrapper.setVisible(idx == 0)
        # 光标(1) / 按钮配色(5) / 日志(3) / 关于(4) 页拉宽 left_wrapper 和 stack
        if hasattr(self, '_left_wrapper'):
            if idx in (1, 3, 4, 5, self.PAGE_COMPONENTS, self.PAGE_FEEDBACK, self.PAGE_PRIVACY, self.PAGE_AI):
                self._stack.setFixedWidth(self.width() - 48 - self.SIDEBAR_W - 21)
                self._left_wrapper.setFixedWidth(self.width() - 48 - getattr(self, '_side_w', 0))
            else:
                self._stack.setFixedWidth(self.CONTENT_W)
                self._left_wrapper.setFixedWidth(self.LEFT_W - getattr(self, '_side_w', 0))

    # ── 快捷键页 ──

    def _build_hotkey_page(self, fn, labels, descriptions):
        page = QWidget()
        page.setStyleSheet("background: transparent;")
        v = QVBoxLayout(page)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)

        hotkey_fields = [
            'key_remap', 'cursor', 'collapse', 'voice', 'auto_center', 'toggle_buttons',
            'soft_keyboard', 'pt_on', 'pt_off', 'stop',
        ]

        v.addLayout(self._build_hotkey_row(fn, 'key_remap', labels, descriptions))
        v.addSpacing(10)
        v.addLayout(self._build_hotkey_row(fn, 'cursor', labels, descriptions))
        v.addSpacing(10)
        v.addLayout(self._build_hotkey_row(fn, 'collapse', labels, descriptions))
        v.addSpacing(10)
        v.addLayout(self._build_hotkey_row(fn, 'voice', labels, descriptions))
        v.addSpacing(10)
        v.addLayout(self._build_hotkey_row(fn, 'auto_center', labels, descriptions))
        v.addSpacing(4)
        v.addLayout(self._build_delay_slider(
            fn, t("hotkey.auto_center_delay"), HOTKEY_COLORS['auto_center']))
        v.addSpacing(14)
        for field in hotkey_fields[5:]:
            v.addLayout(self._build_hotkey_row(fn, field, labels, descriptions))
            v.addSpacing(10)

        v.addStretch()

        # 底部按钮: Reset | Save
        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)

        reset_btn = QPushButton(t("hotkey.reset"))
        reset_btn.setFixedHeight(40)
        reset_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        reset_btn.setFont(_make_font(fn, 18))
        reset_btn.setStyleSheet(f"""
            QPushButton {{
                background: {C_CLOSE}; color: #FFF;
                border: none; border-radius: 6px;
            }}
            QPushButton:hover {{ background: {C_CLOSE_H}; }}
        """)
        reset_btn.clicked.connect(self._on_reset)
        btn_row.addWidget(reset_btn)

        save_btn = QPushButton(t("hotkey.save"))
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
        btn_row.addWidget(save_btn)

        v.addLayout(btn_row)
        return page

    # ── 光标配色页 ──

    # 当前编辑中的 styles (保存按钮才写盘)
    def _ensure_cursor_buf(self):
        if not hasattr(self, '_cursor_buf'):
            from core.constants import DEFAULT_BALL_STYLES, DEFAULT_CURSOR_SHAPE
            hk = load_hotkeys() or {}
            existing = hk.get('cursor_styles') or {}
            # 箭头组默认值兜底
            self._cursor_buf = {}
            for ct in ('cursor', 'cursor_off'):
                d = dict(DEFAULT_CURSOR_STYLES[ct])
                d.update(existing.get(ct, {}))
                self._cursor_buf[ct] = d
            # 圆球组默认值兜底
            existing_ball = hk.get('ball_styles') or {}
            self._ball_buf = {}
            for ct in ('cursor', 'cursor_off'):
                d = dict(DEFAULT_BALL_STYLES[ct])
                d.update(existing_ball.get(ct, {}))
                self._ball_buf[ct] = d
            # 激活形状
            sh = hk.get('cursor_shape')
            self._cursor_shape = sh if sh in ('arrow', 'ball') else DEFAULT_CURSOR_SHAPE

    def _build_cursor_page(self, fn):
        self._ensure_cursor_buf()
        page = QWidget()
        page.setStyleSheet("background: transparent;")
        v = QVBoxLayout(page)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)

        tip = QLabel(t("hotkey.cursor_page_tip"))
        tip.setFont(_make_font(fn, 13))
        tip.setStyleSheet("color: #888; background: transparent;")
        tip.setWordWrap(True)
        v.addWidget(tip)
        v.addSpacing(14)

        items = [
            ('cursor',       t("hotkey.cursor_default")),
            ('cursor_off',   t("hotkey.cursor_off_label")),
        ]
        self._cursor_widgets = {}
        self._ball_widgets = {}
        self._shape_groups = {}   # shape → {'frame', 'tag', 'hint'}

        # 上下两组展开: 箭头组 (上) + 圆球组 (下), 点击组头部激活, 激活组带 tag
        v.addWidget(self._build_shape_group(
            fn, 'arrow', t("hotkey.shape_arrow"), items, is_ball=False))
        v.addSpacing(14)
        v.addWidget(self._build_shape_group(
            fn, 'ball', t("hotkey.shape_ball"), items, is_ball=True))
        self._refresh_shape_groups()
        v.addStretch()

        # 底部: 重置箭头 | 重置圆球 | 保存
        bottom = QHBoxLayout()
        bottom.addStretch()
        for label_key, slot in (("hotkey.cursor_reset_arrow", self._on_arrow_reset),
                                 ("hotkey.cursor_reset_ball", self._on_ball_reset)):
            rbtn = QPushButton(t(label_key))
            rbtn.setFixedHeight(40)
            rbtn.setCursor(Qt.CursorShape.PointingHandCursor)
            rbtn.setFont(_make_font(fn, 14, bold=True))
            rbtn.setStyleSheet(f"""
                QPushButton {{
                    background: {C_GRAY}; color: #FFF;
                    border: none; border-radius: 6px; padding: 0 16px;
                }}
                QPushButton:hover {{ background: {C_GRAY_H}; }}
            """)
            rbtn.clicked.connect(slot)
            bottom.addWidget(rbtn)
            bottom.addSpacing(10)
        save_btn = QPushButton(t("hotkey.save"))
        save_btn.setFixedHeight(40)
        save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        save_btn.setFont(_make_font(fn, 14, bold=True))
        save_btn.setStyleSheet(f"""
            QPushButton {{
                background: {C_CYBER}; color: #FFF;
                border: none; border-radius: 6px; padding: 0 24px;
            }}
            QPushButton:hover {{ background: {C_CYBER_H}; }}
        """)
        save_btn.clicked.connect(self._on_save)
        bottom.addWidget(save_btn)
        v.addLayout(bottom)

        return page

    def _build_cursor_column(self, fn, ct: str, label_text: str):
        col = QFrame()
        col.setStyleSheet(
            "QFrame { background: #232323; border: 1px solid #3A3A3A; border-radius: 6px; }")
        cl = QVBoxLayout(col)
        cl.setContentsMargins(20, 18, 20, 18)
        cl.setSpacing(12)

        # 标签
        title = QLabel(label_text)
        title.setFont(_make_font(fn, 15, bold=True))
        title.setStyleSheet("color: #FFF; background: transparent; border: none;")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        cl.addWidget(title)

        # 预览 (160×160 容器, 居中显示当前 scale 下的实际尺寸)
        preview = QLabel()
        preview.setFixedSize(160, 160)
        preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        preview.setStyleSheet(
            "background: #1A1A1A; border: 1px solid #2A2A2A; border-radius: 6px;")
        cl.addWidget(preview, 0, Qt.AlignmentFlag.AlignHCenter)

        # 调节控件容器 (未激活组收起, 只留上面的样式预览)
        controls = QWidget()
        controls.setStyleSheet("background: transparent;")
        cl_inner = QVBoxLayout(controls)
        cl_inner.setContentsMargins(0, 0, 0, 0)
        cl_inner.setSpacing(12)
        _col_layout = cl   # 原列布局 (放预览的)
        cl = cl_inner      # 下面的行都加进 controls

        # 底色行
        fill_row = self._build_color_row(fn, ct, 'fill', t("hotkey.cursor_fill"))
        cl.addLayout(fill_row)

        # 描边行
        stroke_row = self._build_color_row(fn, ct, 'stroke', t("hotkey.cursor_stroke"))
        cl.addLayout(stroke_row)

        # 大小行: 标签 + 当前值 + 滑块 (参考延迟滑块样式)
        scale_top = QHBoxLayout()
        scale_lbl = QLabel(t("hotkey.cursor_scale"))
        scale_lbl.setFont(_make_font(fn, 14))
        scale_lbl.setStyleSheet("color: #CCC; background: transparent; border: none;")
        scale_top.addWidget(scale_lbl)
        scale_top.addStretch()
        cur_scale = float(self._cursor_buf[ct].get('scale', 1.0))
        scale_value_lbl = QLabel(f"{int(round(cur_scale * 100))}%")
        scale_value_lbl.setFont(_make_font(fn, 13, bold=True))
        scale_value_lbl.setStyleSheet(f"color: {C_CYBER_H}; background: transparent; border: none;")
        scale_value_lbl.setFixedWidth(50)
        scale_value_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        scale_top.addWidget(scale_value_lbl)
        cl.addLayout(scale_top)

        scale_slider = QSlider(Qt.Orientation.Horizontal)
        scale_slider.setRange(100, 400)          # 100% - 400%
        scale_slider.setSingleStep(10)
        scale_slider.setPageStep(50)
        scale_slider.setValue(int(round(cur_scale * 100)))
        scale_slider.setStyleSheet(f"""
            QSlider::groove:horizontal {{
                background: {RECESSED_BG}; height: 8px; border-radius: 3px;
            }}
            QSlider::sub-page:horizontal {{
                background: {C_CYBER_H}; border-radius: 3px;
            }}
            QSlider::add-page:horizontal {{
                background: {RECESSED_BG}; border-radius: 3px;
            }}
            QSlider::handle:horizontal {{
                background: #DDD; border: none;
                width: 16px; height: 16px; margin: -4px 0; border-radius: 8px;
            }}
            QSlider::handle:horizontal:hover {{
                background: {C_CYBER_H};
            }}
        """)
        scale_slider.valueChanged.connect(
            lambda v, c=ct: self._on_cursor_scale_changed(c, v))
        cl.addWidget(scale_slider)
        _col_layout.addWidget(controls)   # 控件容器加回列布局

        # 存引用 + 初始预览
        self._cursor_widgets[ct] = {
            'preview': preview, 'scale_slider': scale_slider,
            'scale_value_lbl': scale_value_lbl, 'controls': controls,
        }
        self._refresh_cursor_preview(ct)
        return col

    def _build_color_row(self, fn, ct: str, key: str, label_text: str):
        row = QHBoxLayout()
        lbl = QLabel(label_text)
        lbl.setFont(_make_font(fn, 14))
        lbl.setStyleSheet("color: #CCC; background: transparent; border: none;")
        row.addWidget(lbl)
        row.addStretch()

        # 色块按钮
        btn = QPushButton()
        btn.setFixedSize(96, 28)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        cur_color = self._cursor_buf[ct].get(key, '#FFFFFF')
        self._apply_color_btn_style(btn, cur_color)
        btn.clicked.connect(lambda _, c=ct, k=key, b=btn: self._on_pick_color(c, k, b))
        row.addWidget(btn)

        # 存按钮引用便于 reset
        if ct not in getattr(self, '_cursor_color_btns', {}):
            if not hasattr(self, '_cursor_color_btns'):
                self._cursor_color_btns = {}
            self._cursor_color_btns[ct] = {}
        self._cursor_color_btns[ct][key] = btn
        return row

    def _apply_color_btn_style(self, btn: QPushButton, color_hex: str):
        btn.setProperty('ui_color_sample', True)
        btn.setText(color_hex.upper())
        # 选个对比色文字: 暗色背景白字, 亮色背景黑字
        c = QColor(color_hex)
        # luminance
        lum = 0.299 * c.red() + 0.587 * c.green() + 0.114 * c.blue()
        fg = text_on_surface(color_hex, "#000" if lum > 140 else "#FFF")
        btn.setStyleSheet(f"""
            QPushButton {{
                background: {color_hex}; color: {fg};
                border: 1px solid #555; border-radius: 6px;
                font-family: monospace; font-size: 12px;
            }}
            QPushButton:hover {{ border-color: #888; }}
        """)

    def _on_pick_color(self, ct: str, key: str, btn: QPushButton):
        initial = QColor(self._cursor_buf[ct].get(key, '#FFFFFF'))
        color = ColorPickerDialog.getColor(
            initial, self, t(f"hotkey.cursor_{key}"),
            QColorDialog.ColorDialogOption.DontUseNativeDialog)
        if not color.isValid():
            return
        hex_val = color.name(QColor.NameFormat.HexRgb).upper()  # #RRGGBB
        self._cursor_buf[ct][key] = hex_val
        self._apply_color_btn_style(btn, hex_val)
        self._refresh_cursor_preview(ct)

    def _on_cursor_scale_changed(self, ct: str, value: int):
        # value 是 100-400 (百分比)
        self._cursor_buf[ct]['scale'] = value / 100.0
        widgets = self._cursor_widgets.get(ct, {})
        lbl = widgets.get('scale_value_lbl')
        if lbl:
            lbl.setText(f"{value}%")
        self._refresh_cursor_preview(ct)

    def _refresh_cursor_preview(self, ct: str):
        # 预览不缓存 (使用临时 base_size, 不污染主缓存)
        from PyQt6.QtGui import QPixmap
        style = self._cursor_buf[ct]
        pm = render_cursor_pixmap(ct, style)
        widgets = self._cursor_widgets.get(ct, {})
        preview = widgets.get('preview')
        if preview:
            if pm and not pm.isNull():
                preview.setPixmap(pm)
            else:
                preview.setText(t("hotkey.svg_missing"))
                preview.setStyleSheet(
                    "background: #1A1A1A; color: #888; "
                    "border: 1px solid #2A2A2A; border-radius: 6px;")

    def _on_arrow_reset(self):
        self._cursor_buf = {ct: dict(DEFAULT_CURSOR_STYLES[ct])
                            for ct in ('cursor', 'cursor_off')}
        for ct, style in self._cursor_buf.items():
            # 同步色块按钮 + 滑块 + 数值标签
            for k in ('fill', 'stroke'):
                btn = self._cursor_color_btns.get(ct, {}).get(k)
                if btn:
                    self._apply_color_btn_style(btn, style[k])
            widgets = self._cursor_widgets.get(ct, {})
            slider = widgets.get('scale_slider')
            if slider:
                slider.setValue(int(round(float(style.get('scale', 1.0)) * 100)))
            self._refresh_cursor_preview(ct)

    # ── 形状切换卡片 ──────────────────────────────────────────

    def _build_shape_group(self, fn, shape: str, title: str, items, is_ball: bool):
        """一个展开的形状组卡片: 头部(标题 + 激活tag/提示) + 3 列编辑区; 点头部即激活。"""
        frame = QFrame()
        frame.setObjectName(f"shape_group_{shape}")
        gl = QVBoxLayout(frame)
        gl.setContentsMargins(16, 12, 16, 16)
        gl.setSpacing(10)

        # 头部 (整行可点 → 激活该组)
        header = QWidget()
        header.setStyleSheet("background: transparent;")
        header.setCursor(Qt.CursorShape.PointingHandCursor)
        hl = QHBoxLayout(header)
        hl.setContentsMargins(0, 0, 0, 0); hl.setSpacing(8)
        tlbl = QLabel(title)
        tlbl.setFont(_make_font(fn, 15, bold=True))
        tlbl.setStyleSheet("color: #FFF; background: transparent;")
        hl.addWidget(tlbl)
        tag = QLabel(t("hotkey.shape_active_tag"))
        tag.setFont(_make_font(fn, 11, bold=True))
        tag.setStyleSheet(
            f"color: #000; background: #F59E0B; border-radius: {SMALL_RADIUS}px; padding: 1px 10px;")
        hl.addWidget(tag)
        hl.addStretch()
        hint = QLabel(t("hotkey.shape_click_activate"))
        hint.setFont(_make_font(fn, 11))
        hint.setStyleSheet("color: #777; background: transparent;")
        hl.addWidget(hint)
        header.mousePressEvent = lambda e, s=shape: self._on_shape_selected(s)
        gl.addWidget(header)

        # 3 列编辑区 — 放进可收起 body, 仅激活组展开 (控制弹窗高度)
        body = QWidget()
        body.setStyleSheet("background: transparent;")
        cols = QHBoxLayout(body)
        cols.setContentsMargins(0, 0, 0, 0)
        cols.setSpacing(24)
        for ct, label_text in items:
            if is_ball:
                cols.addWidget(self._build_ball_column(fn, ct, label_text), 1)
            else:
                cols.addWidget(self._build_cursor_column(fn, ct, label_text), 1)
        gl.addWidget(body)

        # 整张卡片可点激活 (滑块/取色按钮会自己消费点击, 不冒泡; 其余区域冒泡到此)
        frame.mousePressEvent = lambda e, s=shape: self._on_shape_selected(s)

        self._shape_groups[shape] = {'frame': frame, 'tag': tag, 'hint': hint, 'body': body}
        return frame

    def _on_shape_selected(self, shape: str):
        self._cursor_shape = shape
        self._refresh_shape_groups()

    def _refresh_shape_groups(self):
        for s, g in self._shape_groups.items():
            active = (s == self._cursor_shape)
            g['tag'].setVisible(active)
            g['hint'].setVisible(not active)
            # 卡片(含三列样式预览)始终显示; 仅激活组展开「底色/描边/透明度/大小」控件
            wmap = self._cursor_widgets if s == 'arrow' else self._ball_widgets
            for ct, w in wmap.items():
                if w.get('controls'):
                    w['controls'].setVisible(active)
            border = "#F59E0B" if active else "#3A3A3A"
            bg = "#2A2620" if active else "#1E1E1E"
            g['frame'].setStyleSheet(
                f"QFrame#shape_group_{s} {{ background: {bg}; "
                f"border: 2px solid {border}; border-radius: 6px; }}")

    # ── 圆球组列 ──────────────────────────────────────────────

    def _build_ball_column(self, fn, ct: str, label_text: str):
        col = QFrame()
        col.setStyleSheet(
            "QFrame { background: #232323; border: 1px solid #3A3A3A; border-radius: 6px; }")
        cl = QVBoxLayout(col)
        cl.setContentsMargins(20, 18, 20, 18)
        cl.setSpacing(12)

        title = QLabel(label_text)
        title.setFont(_make_font(fn, 15, bold=True))
        title.setStyleSheet("color: #FFF; background: transparent; border: none;")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        cl.addWidget(title)

        # 预览 (黑底, 与箭头光标预览一致)
        preview = QLabel()
        preview.setFixedSize(160, 160)
        preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        preview.setStyleSheet(
            "background: #1A1A1A; border: 1px solid #2A2A2A; border-radius: 6px;")
        cl.addWidget(preview, 0, Qt.AlignmentFlag.AlignHCenter)

        # 调节控件容器 (未激活组收起, 只留预览)
        controls = QWidget()
        controls.setStyleSheet("background: transparent;")
        cl_inner = QVBoxLayout(controls)
        cl_inner.setContentsMargins(0, 0, 0, 0)
        cl_inner.setSpacing(12)
        _col_layout = cl
        cl = cl_inner

        # 颜色行
        cl.addLayout(self._build_ball_color_row(fn, ct))

        # 透明度行
        alpha_top = QHBoxLayout()
        a_lbl = QLabel(t("hotkey.cursor_alpha"))
        a_lbl.setFont(_make_font(fn, 14))
        a_lbl.setStyleSheet("color: #CCC; background: transparent; border: none;")
        alpha_top.addWidget(a_lbl)
        alpha_top.addStretch()
        cur_alpha = int(round(float(self._ball_buf[ct].get('alpha', 0.6)) * 100))
        a_val = QLabel(f"{cur_alpha}%")
        a_val.setFont(_make_font(fn, 13, bold=True))
        a_val.setStyleSheet(f"color: {C_CYBER_H}; background: transparent; border: none;")
        a_val.setFixedWidth(50)
        a_val.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        alpha_top.addWidget(a_val)
        cl.addLayout(alpha_top)
        alpha_slider = QSlider(Qt.Orientation.Horizontal)
        alpha_slider.setRange(10, 100)
        alpha_slider.setValue(cur_alpha)
        alpha_slider.setStyleSheet(self._slider_qss())
        alpha_slider.valueChanged.connect(lambda v, c=ct: self._on_ball_alpha_changed(c, v))
        cl.addWidget(alpha_slider)

        # 大小行
        scale_top = QHBoxLayout()
        s_lbl = QLabel(t("hotkey.cursor_scale"))
        s_lbl.setFont(_make_font(fn, 14))
        s_lbl.setStyleSheet("color: #CCC; background: transparent; border: none;")
        scale_top.addWidget(s_lbl)
        scale_top.addStretch()
        cur_scale = int(round(float(self._ball_buf[ct].get('scale', 1.0)) * 100))
        s_val = QLabel(f"{cur_scale}%")
        s_val.setFont(_make_font(fn, 13, bold=True))
        s_val.setStyleSheet(f"color: {C_CYBER_H}; background: transparent; border: none;")
        s_val.setFixedWidth(50)
        s_val.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        scale_top.addWidget(s_val)
        cl.addLayout(scale_top)
        scale_slider = QSlider(Qt.Orientation.Horizontal)
        scale_slider.setRange(100, 400)
        scale_slider.setValue(cur_scale)
        scale_slider.setStyleSheet(self._slider_qss())
        scale_slider.valueChanged.connect(lambda v, c=ct: self._on_ball_scale_changed(c, v))
        cl.addWidget(scale_slider)
        _col_layout.addWidget(controls)

        self._ball_widgets[ct] = {
            'preview': preview, 'alpha_slider': alpha_slider, 'alpha_val': a_val,
            'scale_slider': scale_slider, 'scale_val': s_val, 'controls': controls,
        }
        self._refresh_ball_preview(ct)
        return col

    def _slider_qss(self):
        return f"""
            QSlider::groove:horizontal {{ background: {RECESSED_BG}; height: 8px; border-radius: 3px; }}
            QSlider::sub-page:horizontal {{ background: {C_CYBER_H}; border-radius: 3px; }}
            QSlider::add-page:horizontal {{ background: {RECESSED_BG}; border-radius: 3px; }}
            QSlider::handle:horizontal {{ background: #DDD; border: none;
                width: 16px; height: 16px; margin: -4px 0; border-radius: 8px; }}
            QSlider::handle:horizontal:hover {{ background: {C_CYBER_H}; }}
        """

    def _build_ball_color_row(self, fn, ct: str):
        row = QHBoxLayout()
        lbl = QLabel(t("hotkey.cursor_color"))
        lbl.setFont(_make_font(fn, 14))
        lbl.setStyleSheet("color: #CCC; background: transparent; border: none;")
        row.addWidget(lbl)
        row.addStretch()
        btn = QPushButton()
        btn.setFixedSize(96, 28)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._apply_color_btn_style(btn, self._ball_buf[ct].get('color', '#000000'))
        btn.clicked.connect(lambda _, c=ct, b=btn: self._on_ball_pick_color(c, b))
        row.addWidget(btn)
        if not hasattr(self, '_ball_color_btns'):
            self._ball_color_btns = {}
        self._ball_color_btns[ct] = btn
        return row

    def _on_ball_pick_color(self, ct: str, btn: QPushButton):
        initial = QColor(self._ball_buf[ct].get('color', '#000000'))
        color = ColorPickerDialog.getColor(
            initial, self, t("hotkey.cursor_color"),
            QColorDialog.ColorDialogOption.DontUseNativeDialog)
        if not color.isValid():
            return
        hex_val = color.name(QColor.NameFormat.HexRgb).upper()
        self._ball_buf[ct]['color'] = hex_val
        self._apply_color_btn_style(btn, hex_val)
        self._refresh_ball_preview(ct)

    def _on_ball_alpha_changed(self, ct: str, value: int):
        self._ball_buf[ct]['alpha'] = value / 100.0
        w = self._ball_widgets.get(ct, {})
        if w.get('alpha_val'):
            w['alpha_val'].setText(f"{value}%")
        self._refresh_ball_preview(ct)

    def _on_ball_scale_changed(self, ct: str, value: int):
        self._ball_buf[ct]['scale'] = value / 100.0
        w = self._ball_widgets.get(ct, {})
        if w.get('scale_val'):
            w['scale_val'].setText(f"{value}%")
        self._refresh_ball_preview(ct)

    def _refresh_ball_preview(self, ct: str):
        pm = self._render_ball_pixmap(self._ball_buf[ct])
        w = self._ball_widgets.get(ct, {})
        preview = w.get('preview')
        if preview and pm and not pm.isNull():
            preview.setPixmap(pm)

    def _render_ball_pixmap(self, style: dict):
        from PyQt6.QtGui import QPixmap, QPainter
        from core.constants import BALL_BASE_SIZE
        color = style.get('color', '#000000')
        alpha = max(0.0, min(1.0, float(style.get('alpha', 0.6))))
        scale = float(style.get('scale', 1.0))
        d = max(2, int(round(BALL_BASE_SIZE * scale)))
        pm = QPixmap(d, d)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        c = QColor(color)
        c.setAlphaF(alpha)
        p.setBrush(c)
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(0, 0, d, d)
        p.end()
        return pm

    def _on_ball_reset(self):
        from core.constants import DEFAULT_BALL_STYLES
        self._ball_buf = {ct: dict(DEFAULT_BALL_STYLES[ct])
                          for ct in ('cursor', 'cursor_off')}
        for ct, style in self._ball_buf.items():
            btn = getattr(self, '_ball_color_btns', {}).get(ct)
            if btn:
                self._apply_color_btn_style(btn, style['color'])
            w = self._ball_widgets.get(ct, {})
            if w.get('alpha_slider'):
                w['alpha_slider'].setValue(int(round(float(style.get('alpha', 0.6)) * 100)))
            if w.get('scale_slider'):
                w['scale_slider'].setValue(int(round(float(style.get('scale', 1.0)) * 100)))
            self._refresh_ball_preview(ct)

    # ── 按钮配色页 ──

    def _ensure_button_colors_buf(self):
        if not hasattr(self, '_button_colors_buf'):
            from core.button_theme import DEFAULT_BUTTON_COLORS, GROUPS
            existing = (load_hotkeys() or {}).get('button_colors') or {}
            self._button_colors_buf = {}
            for g in GROUPS:
                base = existing.get(g) or DEFAULT_BUTTON_COLORS[g]
                self._button_colors_buf[g] = base.upper()

    def _build_button_color_page(self, fn):
        self._ensure_button_colors_buf()
        page = QWidget()
        page.setStyleSheet("background: transparent;")
        v = QVBoxLayout(page)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)

        tip = QLabel(t("hotkey.button_colors_tip"))
        tip.setFont(_make_font(fn, 13))
        tip.setStyleSheet("color: #888; background: transparent;")
        tip.setWordWrap(True)
        v.addWidget(tip)
        v.addSpacing(8)

        # 三列两行：第一行三组配色；第二行快捷切换、MOBA 施法、方向盘。
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(8)
        for column in range(3):
            grid.setColumnStretch(column, 1)
        grid.setRowStretch(0, 1)
        grid.setRowStretch(1, 1)
        self._bc_widgets = {}
        for column, (g, label) in enumerate((('keyboard', t("hotkey.bc_keyboard")),
                                            ('gamepad', t("hotkey.bc_gamepad")),
                                            ('center_band', t("hotkey.bc_center_band")))):
            grid.addWidget(self._build_bc_column(fn, g, label), 0, column)
        grid.addWidget(self._build_bc_column(fn, 'profile_switch', t("hotkey.bc_profile_switch")), 1, 0)
        grid.addWidget(self._build_bc_column(fn, 'moba', t("hotkey.bc_moba")), 1, 1)
        grid.addWidget(self._build_wheel_card(fn), 1, 2)
        v.addLayout(grid, 1)

        bottom = QHBoxLayout()
        bottom.addStretch()
        save_btn = QPushButton(t("hotkey.save"))
        save_btn.setFixedHeight(40)
        save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        save_btn.setFont(_make_font(fn, 14, bold=True))
        save_btn.setStyleSheet(f"""
            QPushButton {{
                background: {C_CYBER}; color: #FFF;
                border: none; border-radius: 6px; padding: 0 24px;
            }}
            QPushButton:hover {{ background: {C_CYBER_H}; }}
        """)
        save_btn.clicked.connect(self._on_save)
        bottom.addWidget(save_btn)
        v.addLayout(bottom)
        return page

    def _build_bc_column(self, fn, g: str, label_text: str):
        col = QFrame()
        col.setStyleSheet(
            "QFrame { background: #232323; border: 1px solid #3A3A3A; border-radius: 6px; }")
        cl = QVBoxLayout(col)
        cl.setContentsMargins(8, 8, 8, 8)
        cl.setSpacing(8)

        title = QLabel(label_text)
        title.setFont(_make_font(fn, 15, bold=True))
        title.setStyleSheet("color: #FFF; background: transparent; border: none;")
        title.setFixedHeight(24)
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        cl.addWidget(title)

        # 预览 (用派生族渲染: 填充底 + 描边 + 字色示例)
        preview = QLabel("Aa")
        preview.setFixedSize(160, 90)
        preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        preview.setFont(_make_font(fn, 22, bold=True))
        body = QVBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.addStretch()
        body.addWidget(preview, 0, Qt.AlignmentFlag.AlignHCenter)
        body.addStretch()
        cl.addLayout(body, 1)

        # 底部单行：左侧重置，右侧基色与取色按钮。
        row = QHBoxLayout()
        row.setSpacing(6)
        reset = QPushButton(t("hotkey.bc_reset"))
        reset.setFont(_make_font(fn, 13))
        reset.setFixedWidth(max(96, reset.fontMetrics().horizontalAdvance(reset.text()) + 36))
        reset.setFixedHeight(32)
        reset.setCursor(Qt.CursorShape.PointingHandCursor)
        reset.setFont(_make_font(fn, 13))
        reset.setStyleSheet(f"""
            QPushButton {{ background: {C_GRAY}; color: #E0E0E0;
                border: none; border-radius: 6px; }}
            QPushButton:hover {{ background: {C_GRAY_H}; }}
        """)
        reset.clicked.connect(lambda _, gg=g: self._on_bc_reset(gg))
        row.addWidget(reset)
        row.addStretch()
        lbl = _YieldingLabel(t("hotkey.bc_base"))
        lbl.setFont(_make_font(fn, 14))
        lbl.setStyleSheet("color: #CCC; background: transparent; border: none;")
        row.addWidget(lbl)
        btn = QPushButton()
        btn.setFixedSize(96, 32)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._apply_color_btn_style(btn, self._button_colors_buf[g])
        btn.clicked.connect(lambda _, gg=g, b=btn: self._on_bc_pick(gg, b))
        row.addWidget(btn)
        cl.addLayout(row)

        self._bc_widgets[g] = {'preview': preview, 'btn': btn}
        self._refresh_bc_preview(g)
        return col

    def _refresh_bc_preview(self, g: str):
        from core.button_theme import derive_family
        fam = derive_family(g, self._button_colors_buf[g])
        prev = self._bc_widgets.get(g, {}).get('preview')
        if prev:
            prev.setStyleSheet(
                f"background: {fam['fill']}; color: {fam['text']}; "
                f"border: 2px solid {fam['border']}; border-radius: 6px;")

    def _on_bc_pick(self, g: str, btn: QPushButton):
        initial = QColor(self._button_colors_buf[g])
        color = ColorPickerDialog.getColor(
            initial, self, t("hotkey.bc_base"),
            QColorDialog.ColorDialogOption.DontUseNativeDialog)
        if not color.isValid():
            return
        hex_val = color.name(QColor.NameFormat.HexRgb).upper()
        self._button_colors_buf[g] = hex_val
        self._apply_color_btn_style(btn, hex_val)
        self._refresh_bc_preview(g)

    def _on_bc_reset(self, g: str):
        from core.button_theme import DEFAULT_BUTTON_COLORS
        base = DEFAULT_BUTTON_COLORS[g].upper()
        self._button_colors_buf[g] = base
        btn = self._bc_widgets.get(g, {}).get('btn')
        if btn:
            self._apply_color_btn_style(btn, base)
        self._refresh_bc_preview(g)

    # ── 方向盘卡片 (并入按钮配色页第二行) ──

    def _build_wheel_card(self, fn):
        self._ensure_wheel_buf()
        col = QFrame()
        col.setStyleSheet(
            "QFrame { background: #232323; border: 1px solid #3A3A3A; border-radius: 6px; }")
        cl = QVBoxLayout(col)
        cl.setContentsMargins(8, 8, 8, 8)
        cl.setSpacing(8)

        title = QLabel(t("hotkey.bc_wheel"))
        title.setFont(_make_font(fn, 15, bold=True))
        title.setStyleSheet("color: #FFF; background: transparent; border: none;")
        title.setFixedHeight(24)
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        cl.addWidget(title)

        preview = QLabel()
        preview.setFixedSize(300, 200)
        preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        preview.setStyleSheet(
            "background: #1A1A1A; border: 1px solid #2A2A2A; border-radius: 6px;")
        body = QVBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.addStretch()
        body.addWidget(preview, 0, Qt.AlignmentFlag.AlignHCenter)
        body.addStretch()
        cl.addLayout(body, 1)
        self._wheel_card_preview = preview

        row = QHBoxLayout()
        row.setSpacing(6)
        reset = QPushButton(t("hotkey.bc_reset"))
        reset.setFont(_make_font(fn, 13))
        reset.setFixedWidth(max(96, reset.fontMetrics().horizontalAdvance(reset.text()) + 36))
        reset.setFixedHeight(32)
        reset.setCursor(Qt.CursorShape.PointingHandCursor)
        reset.setFont(_make_font(fn, 13))
        reset.setStyleSheet(f"""
            QPushButton {{ background: {C_GRAY}; color: #E0E0E0;
                border: none; border-radius: 6px; }}
            QPushButton:hover {{ background: {C_GRAY_H}; }}
        """)
        reset.clicked.connect(self._on_wheel_card_reset)
        row.addWidget(reset)
        row.addStretch()
        lbl = _YieldingLabel(t("hotkey.bc_base"))
        lbl.setFont(_make_font(fn, 14))
        lbl.setStyleSheet("color: #CCC; background: transparent; border: none;")
        row.addWidget(lbl)
        btn = QPushButton()
        btn.setFixedSize(96, 32)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._apply_color_btn_style(btn, self._wheel_buf.get('color', '#3B82F6'))
        btn.clicked.connect(self._on_wheel_card_pick)
        row.addWidget(btn)
        self._wheel_card_btn = btn
        cl.addLayout(row)

        self._refresh_wheel_card_preview()
        return col

    def _render_wheel_card_preview(self):
        """用真实 GpWheelItem (run 态: 方向盘 + 真实 LT/RT 扳机, 无外框/手柄) 渲染预览。"""
        from PyQt6.QtGui import QPixmap, QPainter
        from PyQt6.QtCore import QRectF
        from PyQt6.QtWidgets import QGraphicsScene
        from scene.gp_wheel_item import GpWheelItem
        from core.constants import DEFAULT_GRID_SIZE
        from models.gamepad_model import GamepadWheelData
        color = self._wheel_buf.get('color', '#3B82F6')
        data = GamepadWheelData()
        data.w = data.h = 4 * DEFAULT_GRID_SIZE
        item = GpWheelItem(data)
        item._mode = 'run'                       # 无外框/手柄, 只有盘 + 扳机
        item._resize_handle.setVisible(False)
        item._lt, item._rt = 0.55, 0.8           # 让扳机条有填充, 展示配色
        item.set_preview_color(color)
        sc = QGraphicsScene()
        sc.addItem(item)
        # boundingRect 包含运行时释放阈值范围，即使该区域未绘制也会占缩放空间。
        # 配色预览只取方向盘及 LT/RT 的可见范围，保留描边所需的少量余量。
        bar_w = item._bar_width()
        rect = QRectF(-bar_w + 4, 4, data.w + 2 * bar_w - 8, data.h - 8)
        W = max(1, int(rect.width())); H = max(1, int(rect.height()))
        pm = QPixmap(W, H)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        sc.render(p, QRectF(0, 0, W, H), rect)
        p.end()
        sc.removeItem(item)
        # 按预览内框等比缩放，完整保留方向盘和两侧扳机。
        prev = getattr(self, '_wheel_card_preview', None)
        if prev and prev.width() > 12 and prev.height() > 12:
            pm = pm.scaled(prev.width() - 12, prev.height() - 12,
                           Qt.AspectRatioMode.KeepAspectRatio,
                           Qt.TransformationMode.SmoothTransformation)
        return pm

    def _refresh_wheel_card_preview(self):
        if getattr(self, '_wheel_card_preview', None):
            self._wheel_card_preview.setPixmap(self._render_wheel_card_preview())

    def _on_wheel_card_pick(self):
        initial = QColor(self._wheel_buf.get('color', '#3B82F6'))
        color = ColorPickerDialog.getColor(
            initial, self, t("hotkey.bc_wheel"),
            QColorDialog.ColorDialogOption.DontUseNativeDialog)
        if not color.isValid():
            return
        hex_val = color.name(QColor.NameFormat.HexRgb).upper()
        self._wheel_buf['color'] = hex_val
        self._apply_color_btn_style(self._wheel_card_btn, hex_val)
        from scene.gp_wheel_item import clear_wheel_render_cache
        clear_wheel_render_cache()
        self._refresh_wheel_card_preview()

    def _on_wheel_card_reset(self):
        from core.constants import DEFAULT_WHEEL_STYLE
        base = DEFAULT_WHEEL_STYLE['color'].upper()
        self._wheel_buf['color'] = base
        self._apply_color_btn_style(self._wheel_card_btn, base)
        from scene.gp_wheel_item import clear_wheel_render_cache
        clear_wheel_render_cache()
        self._refresh_wheel_card_preview()

    # ── 方向盘样式页 (旧, 已并入按钮配色页, 不再注册到侧栏) ──

    def _ensure_wheel_buf(self):
        if not hasattr(self, '_wheel_buf'):
            from core.constants import DEFAULT_WHEEL_STYLE
            existing = (load_hotkeys() or {}).get('wheel_style') or {}
            buf = dict(DEFAULT_WHEEL_STYLE)
            c = existing.get('color')
            if isinstance(c, str) and c.startswith('#') and len(c) == 7:
                buf['color'] = c.upper()
            self._wheel_buf = buf

    def _build_wheel_page(self, fn):
        self._ensure_wheel_buf()
        page = QWidget()
        page.setStyleSheet("background: transparent;")
        v = QVBoxLayout(page)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)

        tip = QLabel("方向盘外观: 描边色可配, 填充用按钮底色 (方向盘永远不透; active 100% / idle 50% 透明度)")
        tip.setFont(_make_font(fn, 13))
        tip.setStyleSheet("color: #888; background: transparent;")
        tip.setWordWrap(True)
        v.addWidget(tip)
        v.addSpacing(20)

        # 单卡片: 预览 + color
        card = QFrame()
        card.setStyleSheet(
            "QFrame { background: #232323; border: 1px solid #3A3A3A; border-radius: 6px; }")
        card.setFixedWidth(400)
        cl = QVBoxLayout(card)
        cl.setContentsMargins(24, 22, 24, 22)
        cl.setSpacing(16)

        # 预览
        preview = QLabel()
        preview.setFixedSize(240, 240)
        preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        preview.setStyleSheet(
            "background: #1A1A1A; border: 1px solid #2A2A2A; border-radius: 6px;")
        cl.addWidget(preview, 0, Qt.AlignmentFlag.AlignHCenter)
        self._wheel_preview_lbl = preview

        # color 行
        color_row = QHBoxLayout()
        color_lbl = QLabel("颜色")
        color_lbl.setFont(_make_font(fn, 14))
        color_lbl.setStyleSheet("color: #CCC; background: transparent; border: none;")
        color_row.addWidget(color_lbl)
        color_row.addStretch()
        self._wheel_color_btn = QPushButton()
        self._wheel_color_btn.setFixedSize(96, 28)
        self._wheel_color_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._apply_color_btn_style(self._wheel_color_btn, self._wheel_buf['color'])
        self._wheel_color_btn.clicked.connect(self._on_wheel_color_pick)
        color_row.addWidget(self._wheel_color_btn)
        cl.addLayout(color_row)

        # LT / RT 扳机色行
        for key, label in (('lt_color', "LT 扳机色"), ('rt_color', "RT 扳机色")):
            r = QHBoxLayout()
            lb = QLabel(label)
            lb.setFont(_make_font(fn, 14))
            lb.setStyleSheet("color: #CCC; background: transparent; border: none;")
            r.addWidget(lb)
            r.addStretch()
            b = QPushButton()
            b.setFixedSize(96, 28)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            self._apply_color_btn_style(b, self._wheel_buf[key])
            b.clicked.connect(lambda _, k=key, bb=b: self._on_wheel_trigger_pick(k, bb))
            r.addWidget(b)
            cl.addLayout(r)
            if not hasattr(self, '_wheel_trigger_btns'):
                self._wheel_trigger_btns = {}
            self._wheel_trigger_btns[key] = b

        # 卡片居左
        wrap = QHBoxLayout()
        wrap.addWidget(card)
        wrap.addStretch()
        v.addLayout(wrap)
        v.addStretch()

        # 底部: 重置 + 保存
        bottom = QHBoxLayout()
        bottom.addStretch()
        reset_btn = QPushButton("重置默认")
        reset_btn.setFixedHeight(40)
        reset_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        reset_btn.setFont(_make_font(fn, 14, bold=True))
        reset_btn.setStyleSheet(f"""
            QPushButton {{
                background: {C_GRAY}; color: #FFF;
                border: none; border-radius: 6px; padding: 0 18px;
            }}
            QPushButton:hover {{ background: {C_GRAY_H}; }}
        """)
        reset_btn.clicked.connect(self._on_wheel_reset)
        bottom.addWidget(reset_btn)
        bottom.addSpacing(10)
        save_btn = QPushButton(t("hotkey.save"))
        save_btn.setFixedHeight(40)
        save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        save_btn.setFont(_make_font(fn, 14, bold=True))
        save_btn.setStyleSheet(f"""
            QPushButton {{
                background: {C_CYBER}; color: #FFF;
                border: none; border-radius: 6px; padding: 0 24px;
            }}
            QPushButton:hover {{ background: {C_CYBER_H}; }}
        """)
        save_btn.clicked.connect(self._on_save)
        bottom.addWidget(save_btn)
        v.addLayout(bottom)

        # 初始预览
        self._refresh_wheel_preview()
        return page

    def _refresh_wheel_preview(self):
        from scene.gp_wheel_item import render_wheel_pixmap
        pm = render_wheel_pixmap(self._wheel_buf['color'])
        if pm and not pm.isNull():
            scaled = pm.scaled(
                self._wheel_preview_lbl.width() - 8,
                self._wheel_preview_lbl.height() - 8,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation)
            self._wheel_preview_lbl.setPixmap(scaled)
        else:
            self._wheel_preview_lbl.setText("(SVG 缺失)")
            self._wheel_preview_lbl.setStyleSheet(
                "background: #1A1A1A; color: #888; "
                "border: 1px solid #2A2A2A; border-radius: 6px;")

    def _on_wheel_color_pick(self):
        initial = QColor(self._wheel_buf.get('color', '#3B82F6'))
        color = ColorPickerDialog.getColor(
            initial, self, "方向盘颜色",
            QColorDialog.ColorDialogOption.DontUseNativeDialog)
        if not color.isValid():
            return
        hex_val = color.name(QColor.NameFormat.HexRgb).upper()
        self._wheel_buf['color'] = hex_val
        self._apply_color_btn_style(self._wheel_color_btn, hex_val)
        self._refresh_wheel_preview()

    def _on_wheel_trigger_pick(self, key: str, btn: QPushButton):
        initial = QColor(self._wheel_buf.get(key, '#0284C7'))
        color = ColorPickerDialog.getColor(
            initial, self, "扳机色",
            QColorDialog.ColorDialogOption.DontUseNativeDialog)
        if not color.isValid():
            return
        hex_val = color.name(QColor.NameFormat.HexRgb).upper()
        self._wheel_buf[key] = hex_val
        self._apply_color_btn_style(btn, hex_val)

    def _on_wheel_reset(self):
        from core.constants import DEFAULT_WHEEL_STYLE
        self._wheel_buf = dict(DEFAULT_WHEEL_STYLE)
        self._apply_color_btn_style(self._wheel_color_btn, self._wheel_buf['color'])
        for key, b in getattr(self, '_wheel_trigger_btns', {}).items():
            self._apply_color_btn_style(b, self._wheel_buf[key])
        self._refresh_wheel_preview()

    # ── 语言页 ──

    def _build_language_page(self, fn):
        page = QWidget()
        page.setStyleSheet("background: transparent;")
        v = QVBoxLayout(page)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)

        _detect_icon_font()

        # 标题行
        title_row = QHBoxLayout()
        lang_icon = QLabel("" if _ICON_FONT else "\U0001F310")
        if _ICON_FONT:
            lang_icon.setFont(_make_font(_ICON_FONT, 20))
        else:
            lang_icon.setFont(_make_font(fn, 20))
        lang_icon.setStyleSheet("color: #CCC; background: transparent;")
        title_row.addWidget(lang_icon)
        title_row.addSpacing(8)
        lang_lbl = QLabel("Language / 语言")
        lang_lbl.setFont(_make_font(fn, 17, bold=True))
        lang_lbl.setStyleSheet("color: #FFF; background: transparent;")
        title_row.addWidget(lang_lbl)
        title_row.addStretch()
        v.addLayout(title_row)

        v.addSpacing(20)

        # 切换按钮行
        btn_row = QHBoxLayout()

        self._lang_zh_btn = _LangBtn()
        self._lang_zh_btn.setFixedHeight(40)
        self._lang_zh_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._lang_zh_btn.clicked.connect(lambda: self._set_lang("zh-CN"))
        zh_lay = QHBoxLayout(self._lang_zh_btn)
        zh_lay.setContentsMargins(12, 0, 12, 0)
        zh_lay.setSpacing(6)
        self._zh_icon_lbl = QLabel("" if _ICON_FONT else "✓")
        if _ICON_FONT:
            self._zh_icon_lbl.setFont(_make_font(_ICON_FONT, 16))
        else:
            self._zh_icon_lbl.setFont(_make_font(fn, 16, bold=True))
        self._zh_icon_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        zh_lay.addWidget(self._zh_icon_lbl)
        self._zh_text_lbl = QLabel("中文")
        self._zh_text_lbl.setFont(_make_font(fn, 16, bold=True))
        self._zh_text_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        zh_lay.addWidget(self._zh_text_lbl)
        btn_row.addWidget(self._lang_zh_btn)

        btn_row.addSpacing(10)

        self._lang_en_btn = _LangBtn()
        self._lang_en_btn.setFixedHeight(40)
        self._lang_en_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._lang_en_btn.clicked.connect(lambda: self._set_lang("en"))
        en_lay = QHBoxLayout(self._lang_en_btn)
        en_lay.setContentsMargins(12, 0, 12, 0)
        en_lay.setSpacing(6)
        self._en_icon_lbl = QLabel("" if _ICON_FONT else "✓")
        if _ICON_FONT:
            self._en_icon_lbl.setFont(_make_font(_ICON_FONT, 16))
        else:
            self._en_icon_lbl.setFont(_make_font(fn, 16, bold=True))
        self._en_icon_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        en_lay.addWidget(self._en_icon_lbl)
        self._en_text_lbl = QLabel("English")
        self._en_text_lbl.setFont(_make_font(fn, 16, bold=True))
        self._en_text_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        en_lay.addWidget(self._en_text_lbl)
        btn_row.addWidget(self._lang_en_btn)

        btn_row.addStretch()
        self._lang_segments = segmented_row(btn_row)
        v.addLayout(btn_row)

        v.addSpacing(20)
        restart_hint = QLabel(
            "切换语言需要重启应用才能生效\n"
            "Language change requires restart to take effect")
        restart_hint.setFont(_make_font(fn, 13))
        restart_hint.setStyleSheet("color: #888; background: transparent;")
        restart_hint.setWordWrap(True)
        v.addWidget(restart_hint)

        v.addStretch()

        self._selected_lang = get_lang()
        self._update_lang_buttons()
        return page

    # ── 日志 (诊断报告) 页 ──

    def _build_log_page(self, fn):
        """日志 (诊断报告) 页 — 通栏布局: 顶部 标题+说明 跨整行, 下方两列 状态/操作"""
        from core.log_setup import (
            get_session_log_path, list_recent_log_paths,
        )
        page = QWidget()
        page.setStyleSheet("background: transparent;")
        v = QVBoxLayout(page)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)

        # ── 顶部: 标题 + 说明 ──
        title = QLabel(t("hotkey.log_page_title"))
        title.setFont(_make_font(fn, 24, bold=True))
        title.setStyleSheet("color: #F59E0B; background: transparent;")
        v.addWidget(title)
        v.addSpacing(8)
        tip = QLabel(t("hotkey.log_page_tip"))
        tip.setFont(_make_font(fn, 14))
        tip.setStyleSheet("color: #AAA; background: transparent;")
        tip.setWordWrap(True)
        v.addWidget(tip)

        v.addSpacing(20)
        sep1 = QFrame(); sep1.setFixedHeight(1); sep1.setStyleSheet("background: #444;")
        v.addWidget(sep1)
        v.addSpacing(20)

        # ── 下方双栏: 左 状态卡 / 右 操作卡 ──
        two_col = QHBoxLayout()
        two_col.setSpacing(24)

        # === 左栏: 状态卡 ===
        left = QFrame()
        left.setStyleSheet(
            "QFrame { background: #232323; border: 1px solid #3A3A3A; border-radius: 6px; }")
        ll = QVBoxLayout(left)
        ll.setContentsMargins(20, 18, 20, 18)
        ll.setSpacing(10)

        # 当前会话日志
        cur_path = get_session_log_path() or '-'
        cur_lbl = QLabel(t("hotkey.log_session_current"))
        cur_lbl.setFont(_make_font(fn, 13, bold=True))
        cur_lbl.setStyleSheet("color: #FFF; background: transparent; border: none;")
        ll.addWidget(cur_lbl)
        self._log_cur_path_lbl = QLabel(cur_path)
        self._log_cur_path_lbl.setFont(_make_font(fn, 12))
        self._log_cur_path_lbl.setStyleSheet(
            "color: #888; background: transparent; border: none; font-family: monospace;")
        self._log_cur_path_lbl.setWordWrap(True)
        self._log_cur_path_lbl.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse)
        ll.addWidget(self._log_cur_path_lbl)

        ll.addSpacing(6)
        sep_in = QFrame(); sep_in.setFixedHeight(1); sep_in.setStyleSheet("background: #3A3A3A;")
        ll.addWidget(sep_in)
        ll.addSpacing(6)

        # 保留数
        kept_n = len(list_recent_log_paths())
        self._log_retained_lbl = QLabel(t("hotkey.log_retained", n=kept_n))
        self._log_retained_lbl.setFont(_make_font(fn, 13))
        self._log_retained_lbl.setStyleSheet(
            "color: #CCC; background: transparent; border: none;")
        ll.addWidget(self._log_retained_lbl)

        ll.addSpacing(12)

        # 启用日志开关
        self._log_enable_cb = QPushButton(t("hotkey.log_enable"))
        self._log_enable_cb.setCheckable(True)
        self._log_enable_cb.setChecked(self._is_logging_enabled())
        self._log_enable_cb.setCursor(Qt.CursorShape.PointingHandCursor)
        self._log_enable_cb.setFixedHeight(34)
        self._log_enable_cb.setFont(_make_font(fn, 13, bold=True))
        self._log_enable_cb.clicked.connect(self._on_toggle_logging)
        self._apply_log_enable_btn_style()
        ll.addWidget(self._log_enable_cb)
        en_hint = QLabel(t("hotkey.log_enable_hint"))
        en_hint.setFont(_make_font(fn, 11))
        en_hint.setStyleSheet("color: #777; background: transparent; border: none;")
        en_hint.setWordWrap(True)
        ll.addWidget(en_hint)

        ll.addStretch()
        two_col.addWidget(left, 1)

        # === 右栏: 操作卡 ===
        right = QFrame()
        right.setStyleSheet(
            "QFrame { background: #232323; border: 1px solid #3A3A3A; border-radius: 6px; }")
        rl = QVBoxLayout(right)
        rl.setContentsMargins(20, 18, 20, 18)
        rl.setSpacing(14)

        # 操作标题
        ops_lbl = QLabel(t("hotkey.log_export").rsplit('—', 1)[0].strip() or t("hotkey.menu_log"))
        ops_lbl.setFont(_make_font(fn, 13, bold=True))
        ops_lbl.setStyleSheet("color: #FFF; background: transparent; border: none;")
        # 用更通用的"操作" — 直接取菜单名 + 后缀, 简单点
        ops_lbl.setText(t("hotkey.menu_log"))
        rl.addWidget(ops_lbl)

        # 打开日志文件夹
        open_btn = QPushButton(t("hotkey.log_open_folder"))
        open_btn.setFixedHeight(40)
        open_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        open_btn.setFont(_make_font(fn, 14))
        open_btn.setStyleSheet(f"""
            QPushButton {{
                background: {C_GRAY}; color: #E0E0E0;
                border: none; border-radius: 6px; padding: 0 14px;
                text-align: left;
            }}
            QPushButton:hover {{ background: {C_GRAY_H}; }}
        """)
        open_btn.clicked.connect(self._on_open_log_folder)
        rl.addWidget(open_btn)

        rl.addSpacing(4)

        # 导出诊断包 (主按钮)
        export_btn = QPushButton(t("hotkey.log_export"))
        export_btn.setFixedHeight(48)
        export_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        export_btn.setFont(_make_font(fn, 15, bold=True))
        export_btn.setStyleSheet(f"""
            QPushButton {{
                background: {C_CYBER}; color: #FFF;
                border: none; border-radius: 6px; padding: 0 14px;
                text-align: left;
            }}
            QPushButton:hover {{ background: {C_CYBER_H}; }}
        """)
        export_btn.clicked.connect(self._on_export_diag)
        rl.addWidget(export_btn)

        ex_hint = QLabel(t("hotkey.log_export_hint"))
        ex_hint.setFont(_make_font(fn, 12))
        ex_hint.setStyleSheet("color: #999; background: transparent; border: none;")
        ex_hint.setWordWrap(True)
        rl.addWidget(ex_hint)

        rl.addStretch()
        two_col.addWidget(right, 1)

        v.addLayout(two_col)
        v.addStretch()
        return page

    # ── 日志页操作 ──

    def _is_logging_enabled(self) -> bool:
        import logging
        root = logging.getLogger()
        # FileHandler 是否还存在且 level <= CRITICAL
        for h in root.handlers:
            if isinstance(h, logging.FileHandler) and h.level <= logging.CRITICAL:
                return True
        return False

    def _on_toggle_logging(self):
        """开关日志: 关 = file handler.level=CRITICAL+1, 开 = 恢复 INFO"""
        import logging
        enabled = self._log_enable_cb.isChecked()
        root = logging.getLogger()
        for h in root.handlers:
            if isinstance(h, logging.FileHandler):
                h.setLevel(logging.INFO if enabled else logging.CRITICAL + 1)
        self._apply_log_enable_btn_style()

    def _apply_log_enable_btn_style(self):
        if self._log_enable_cb.isChecked():
            bg, bg_h, fg = C_CYBER, C_CYBER_H, "#FFF"
            prefix = "\u2713 "
        else:
            bg, bg_h, fg = "#404040", "#505050", "#AAA"
            prefix = ""
        self._log_enable_cb.setText(prefix + t("hotkey.log_enable"))
        self._log_enable_cb.setStyleSheet(f"""
            QPushButton {{
                background: {bg}; color: {fg};
                border: none; border-radius: 6px; padding: 0 14px;
                text-align: left;
            }}
            QPushButton:hover {{ background: {bg_h}; }}
        """)

    def _on_open_log_folder(self):
        from core.log_setup import _logs_root
        import subprocess
        path = _logs_root()
        try:
            subprocess.Popen(['explorer', path])
        except Exception:
            pass

    def _on_export_diag(self):
        """导出诊断包到桌面 + 进度弹窗"""
        from views.diag_export_dialog import DiagExportDialog
        dlg = DiagExportDialog(self)
        dlg.exec()

    def _on_check_update_clicked(self):
        """关于蛋挞 → 检查更新: everything that updates lives in 驱动和组件 — go there and check."""
        self._components_page.check_now()
        self._select_page(self.PAGE_COMPONENTS)

    # ── 关于页 ──

    def _build_about_page(self, fn):
        page = QWidget()
        page.setStyleSheet("background: transparent;")
        v = QVBoxLayout(page)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)

        # ── 应用图标 (居中, 100x100, 用 PNG 源缩放更清晰) ──
        icon_path = os.path.join(APP_DIR, "assets", "icon_source.png")
        if os.path.exists(icon_path):
            icon_lbl = QLabel()
            pm = QPixmap(icon_path)
            icon_lbl.setPixmap(pm.scaled(
                100, 100,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation))
            icon_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            icon_lbl.setStyleSheet("background: transparent;")
            v.addWidget(icon_lbl)
            v.addSpacing(8)

        # ── 标题 + 版本 (居中) ──
        title = QLabel(get_app_title())
        title.setStyleSheet(
            f"color: #F59E0B; font-size: 28px; font-weight: bold; "
            f"font-family: '{fn}'; background: transparent;")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        v.addWidget(title)

        v.addSpacing(6)

        version = QLabel(f"v{APP_VERSION}")
        version.setStyleSheet("color: #888; font-size: 14px; background: transparent;")
        version.setAlignment(Qt.AlignmentFlag.AlignCenter)
        v.addWidget(version)

        v.addSpacing(2)

        # ── 检查更新 / 访问官网 按钮 ──
        btn_row = QHBoxLayout()
        btn_row.setSpacing(12)
        btn_row.addStretch()

        self._check_update_btn = QPushButton(t("about.check_update"))
        self._check_update_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._check_update_btn.setStyleSheet(
            f"QPushButton {{ background: #0C4A6E; color: #FFF; border: none; "
            f"border-radius: 6px; padding: 8px 22px; font-size: 15px; font-family: '{fn}'; }}"
            f"QPushButton:hover {{ background: #0284C7; }}"
            f"QPushButton:disabled {{ background: #2A4A5E; color: #888; }}")
        self._check_update_btn.clicked.connect(self._on_check_update_clicked)
        btn_row.addWidget(self._check_update_btn)

        website_btn = QPushButton(t("about.visit_website"))
        website_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        website_btn.setStyleSheet(
            f"QPushButton {{ background: #3A3A3A; color: #DDD; border: none; "
            f"border-radius: 6px; padding: 8px 22px; font-size: 15px; font-family: '{fn}'; }}"
            f"QPushButton:hover {{ background: #505050; }}")
        website_btn.clicked.connect(lambda: webbrowser.open("https://danta.ningshen.net/"))
        btn_row.addWidget(website_btn)

        btn_row.addStretch()
        v.addLayout(btn_row)

        v.addSpacing(6)

        self._update_status_lbl = QLabel("")
        self._update_status_lbl.setStyleSheet("color: #F59E0B; font-size: 12px; background: transparent;")
        self._update_status_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        v.addWidget(self._update_status_lbl)

        v.addSpacing(16)

        sep1 = QFrame()
        sep1.setFixedHeight(1)
        sep1.setStyleSheet("background: #444;")
        v.addWidget(sep1)

        v.addSpacing(16)

        # ── 产品介绍 ──
        desc = QLabel(t("about.description"))
        desc.setStyleSheet(
            f"color: #CCC; font-size: 16px; font-family: '{fn}'; background: transparent;")
        desc.setWordWrap(True)
        v.addWidget(desc)

        v.addSpacing(16)

        sep2 = QFrame()
        sep2.setFixedHeight(1)
        sep2.setStyleSheet("background: #444;")
        v.addWidget(sep2)

        v.addSpacing(24)

        # ── QR 码 + 右侧文字 ──
        qr_row = QHBoxLayout()
        qr_row.setSpacing(24)

        qr_path = os.path.join(APP_DIR, "assets", "wechat_qr.png")
        qr_label = QLabel()
        qr_size = 180
        if os.path.exists(qr_path):
            pixmap = QPixmap(qr_path)
            qr_label.setPixmap(pixmap.scaled(
                qr_size, qr_size,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation))
            qr_label.setFixedSize(qr_size, qr_size)
        else:
            qr_label.setText(t("about.qr_missing"))
            qr_label.setStyleSheet(
                "background: #3A3A3A; color: #888; "
                "border: 1px solid #555; border-radius: 6px; font-size: 14px;")
            qr_label.setFixedSize(qr_size, qr_size)
            qr_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        qr_row.addWidget(qr_label, 0, Qt.AlignmentFlag.AlignTop)

        # 右侧 hint + email + github
        right_col = QVBoxLayout()
        right_col.setSpacing(10)
        right_col.setContentsMargins(0, 4, 0, 0)

        hint = QLabel(t("about.qr_hint"))
        hint.setStyleSheet(
            f"color: #AAA; font-size: 16px; font-family: '{fn}'; background: transparent;")
        hint.setWordWrap(True)
        right_col.addWidget(hint)

        right_col.addSpacing(16)

        email = QLabel(t("about.email"))
        email.setStyleSheet(
            f"color: #888; font-size: 16px; font-family: '{fn}'; background: transparent;")
        email.setCursor(Qt.CursorShape.PointingHandCursor)
        email.mousePressEvent = lambda e: webbrowser.open(
            "mailto:life.is.like.a.boat@gmail.com")
        right_col.addWidget(email)

        github = QLabel(t("about.github"))
        github.setStyleSheet(
            f"color: #888; font-size: 16px; font-family: '{fn}'; background: transparent;")
        github.setCursor(Qt.CursorShape.PointingHandCursor)
        github.mousePressEvent = lambda e: webbrowser.open(
            "https://github.com/TEGGTouch/TEGG-Touch/releases")
        right_col.addWidget(github)

        website = QLabel(t("about.website"))
        website.setStyleSheet(
            f"color: #888; font-size: 16px; font-family: '{fn}'; background: transparent;")
        website.setCursor(Qt.CursorShape.PointingHandCursor)
        website.mousePressEvent = lambda e: webbrowser.open(
            "https://danta.ningshen.net/")
        right_col.addWidget(website)

        right_col.addStretch()
        qr_row.addLayout(right_col, 1)

        v.addLayout(qr_row)

        v.addStretch()
        return page

    # ── 热键行 ──

    def _build_hotkey_row(self, fn, field, labels, descriptions):
        col = QVBoxLayout()
        col.setSpacing(2)
        col.setContentsMargins(0, 0, 0, 0)

        # Row 1: dot + label + input
        r1 = QHBoxLayout()
        r1.setSpacing(0)

        accent = HOTKEY_COLORS.get(field, '#888')
        dot = _ColorDot(accent)
        r1.addWidget(dot)

        lbl = QLabel(labels.get(field, field))
        lbl.setFont(_make_font(fn, 16))
        lbl.setStyleSheet("color: #CCC; background: transparent;")
        # 按最宽的热键名放宽 (英文更长), 各行输入框保持对齐
        lbl.setFixedWidth(max(110, max(lbl.fontMetrics().horizontalAdvance(text)
                                       for text in labels.values()) + 2))
        r1.addWidget(lbl)

        r1.addSpacing(10)

        edit = TagInput(
            initial_value=self._hotkeys.get(field, DEFAULT_HOTKEYS.get(field, '')),
            accent_color=accent)
        edit.focusChanged.connect(self._on_focus_changed)
        self._key_edits[field] = edit
        r1.addWidget(edit, 1)

        col.addLayout(r1)

        # Row 2: description
        desc_text = descriptions.get(field, '')
        if desc_text:
            col.addSpacing(5)
            desc = QLabel(desc_text)
            desc.setFont(_make_font(fn, 13))
            desc.setStyleSheet("color: #666; background: transparent;")
            desc.setContentsMargins(20, 0, 0, 0)
            desc.setWordWrap(True)
            col.addWidget(desc)

        return col

    def _build_delay_slider(self, fn, label_text, accent):
        col = QVBoxLayout()
        col.setSpacing(4)
        col.setContentsMargins(0, 0, 0, 0)

        r1 = QHBoxLayout()
        r1.setSpacing(0)

        dot = _ColorDot(accent)
        r1.addWidget(dot)

        lbl = QLabel(label_text)
        lbl.setFont(_make_font(fn, 16))
        lbl.setStyleSheet("color: #CCC; background: transparent;")
        r1.addWidget(lbl)

        r1.addStretch()

        self._ac_delay_entry = QLineEdit(
            str(self._hotkeys.get('auto_center_delay', 1500)))
        self._ac_delay_entry.setFixedSize(80, 28)
        self._ac_delay_entry.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._ac_delay_entry.setFont(_make_font(fn, 13))
        self._ac_delay_entry.setStyleSheet(f"""
            QLineEdit {{
                background: {C_INPUT_BG}; color: {accent};
                border: 1px solid #555; border-radius: 6px;
            }}
            QLineEdit:focus {{ border-color: {accent}; }}
        """)
        r1.addWidget(self._ac_delay_entry)

        r1.addSpacing(10)

        ms_lbl = QLabel("ms")
        ms_lbl.setFont(_make_font(fn, 16))
        ms_lbl.setStyleSheet("color: #888; background: transparent;")
        ms_lbl.setFixedWidth(26)
        r1.addWidget(ms_lbl)

        col.addLayout(r1)

        self._ac_delay_slider = QSlider(Qt.Orientation.Horizontal)
        self._ac_delay_slider.setRange(200, 5000)
        self._ac_delay_slider.setValue(self._hotkeys.get('auto_center_delay', 1500))
        self._ac_delay_slider.setSingleStep(100)
        self._ac_delay_slider.setStyleSheet(f"""
            QSlider::groove:horizontal {{
                background: {RECESSED_BG}; height: 8px; border-radius: 3px;
            }}
            QSlider::sub-page:horizontal {{
                background: {accent}; border-radius: 3px;
            }}
            QSlider::add-page:horizontal {{
                background: {RECESSED_BG}; border-radius: 3px;
            }}
            QSlider::handle:horizontal {{
                background: #DDD; border: none;
                width: 16px; height: 16px; margin: -4px 0; border-radius: 8px;
            }}
            QSlider::handle:horizontal:hover {{
                background: {accent};
            }}
        """)

        def _s2e(v):
            self._ac_delay_entry.setText(str(v))

        def _e2s():
            try:
                v = max(200, min(5000, int(self._ac_delay_entry.text())))
                self._ac_delay_slider.setValue(v)
            except ValueError:
                pass

        self._ac_delay_slider.valueChanged.connect(_s2e)
        self._ac_delay_entry.editingFinished.connect(_e2s)

        col.addWidget(self._ac_delay_slider)
        return col

    # ── 键位面板 ──

    def _build_key_palette(self, fn):
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setStyleSheet("""
            QScrollArea { background: transparent; border: none; }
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

        for i, (cat_name, keys) in enumerate(_get_settings_key_categories()):
            if i > 0:
                layout.addSpacing(20)
            cat_lbl = QLabel(f"── {cat_name} ──")
            cat_lbl.setFont(_make_font(fn, 14, bold=True))
            cat_lbl.setStyleSheet(f"color: {C_CAT_LABEL}; background: transparent;")
            layout.addWidget(cat_lbl)
            layout.addSpacing(8)

            container = QWidget()
            container.setStyleSheet("background: transparent;")
            flow = _FlowKeys(keys, self._on_key_clicked, fn, container)
            c_lay = QVBoxLayout(container)
            c_lay.setContentsMargins(0, 0, 0, 0)
            c_lay.setSpacing(0)
            c_lay.addWidget(flow)
            layout.addWidget(container)

        layout.addStretch()
        scroll.setWidget(content)
        return scroll

    def _on_key_clicked(self, key_name):
        w = self._focus_widget
        if w and isinstance(w, TagInput):
            w.add_tag(key_name)

    def _on_focus_changed(self, widget):
        self._focus_widget = widget

    # ── 语言切换 ──

    def _set_lang(self, lang):
        if lang == self._selected_lang:
            return
        self._selected_lang = lang
        self._update_lang_buttons()
        # 立即保存到磁盘（合并到现有 hotkeys 配置）
        current = load_hotkeys() or {}
        current['language'] = lang
        save_hotkeys(current)
        load_locale(lang)
        self.language_changed.emit(lang)
        # 界面文字只在启动时加载, 询问是否立即重启 (提示用新选的语言)
        from views.profile_manager_dialog import _StyledConfirmDialog
        if _StyledConfirmDialog(t("hotkey.restart_title"), t("hotkey.restart_msg"), self).exec():
            self.restart_requested.emit()

    def _update_lang_buttons(self):
        is_zh = self._selected_lang.startswith("zh")
        self._zh_icon_lbl.setVisible(is_zh)
        self._en_icon_lbl.setVisible(not is_zh)
        self._lang_segments.set_selected(0 if is_zh else 1)

    # ── 保存/重置 ──

    def _on_save(self):
        data = {}
        for field, edit in self._key_edits.items():
            data[field] = edit.get_value()
        data['auto_center_delay'] = self._ac_delay_slider.value()
        # 语言已在切换时即时保存，这里只保留当前值
        data['language'] = self._selected_lang
        # 光标配色 (用户在 cursor 页改动的 buffer)
        if hasattr(self, '_cursor_buf'):
            data['cursor_styles'] = self._cursor_buf
            clear_cursor_render_cache()
        # 圆球配色 + 激活形状
        if hasattr(self, '_ball_buf'):
            data['ball_styles'] = self._ball_buf
        if hasattr(self, '_cursor_shape'):
            data['cursor_shape'] = self._cursor_shape
        # 方向盘样式
        if hasattr(self, '_wheel_buf'):
            data['wheel_style'] = self._wheel_buf
            from scene.gp_wheel_item import clear_wheel_render_cache
            clear_wheel_render_cache()
        # 按钮配色 (各组基色)
        if hasattr(self, '_button_colors_buf'):
            data['button_colors'] = self._button_colors_buf

        save_hotkeys(data)

        self.settings_saved.emit()
        self.accept()

    def _on_reset(self):
        for field, default in DEFAULT_HOTKEYS.items():
            if field in self._key_edits:
                widget = self._key_edits[field]
                widget.tags = [p.strip() for p in str(default).split("+") if p.strip()]
                widget._build_tags()
        self._ac_delay_slider.setValue(DEFAULT_HOTKEYS.get('auto_center_delay', 1500))
        # 通知主窗口重置透明度和运行工具栏位置
        self.defaults_reset.emit()

    # ── 定位 ──

    def _center_on_screen(self):
        from PyQt6.QtCore import QRect
        _ps = QApplication.primaryScreen()
        screen = _ps.geometry() if _ps else QRect(0, 0, 1920, 1080)
        x = (screen.width() - self.width()) // 2
        y = (screen.height() - self.height()) // 2
        self.move(x, y)

    # ── 拖拽 ──

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_pos = (
                event.globalPosition().toPoint() - self.frameGeometry().topLeft())
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._drag_pos and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_pos)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self._drag_pos = None
        super().mouseReleaseEvent(event)
