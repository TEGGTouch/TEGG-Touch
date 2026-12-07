"""
TEGG Touch 蛋挞 (PyQt6) - profile_manager_dialog.py
方案管理弹窗 — 列表（行内编辑/删除/导出）、新建、复制、导入。
对齐原版 Tkinter 布局。
"""

from PyQt6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QPushButton,
    QLabel, QListWidget, QListWidgetItem, QWidget,
    QLineEdit, QFileDialog, QFrame,
    QCheckBox, QRadioButton, QButtonGroup,
)
from PyQt6.QtCore import Qt, pyqtSignal, QSize, QEvent
from PyQt6.QtGui import QFont, QColor

from core.i18n import t, get_font
from views.ui_components import SMALL_RADIUS, RECESSED_BG, segmented_row, ui_text
from core.config_manager import (
    list_profiles, get_active_profile_name,
    create_profile, delete_profile, rename_profile,
    export_profile, import_profile,
    load_profile, save_profile,
)
from views.edit_toolbar import (
    _detect_icon_font, _make_font,
    C_GRAY, C_GRAY_H, C_CLOSE, C_CLOSE_H,
)

# ── 颜色常量 (对齐原版 widgets.py) ──
C_PM_BG = "#2D2D2D"
C_PM_ITEM = "#3A3A3A"
C_PM_SEL = "#F59E0B"
C_PM_HOVER = "#474747"
C_AMBER = "#F59E0B"
C_AMBER_D = "#D97706"

# ── 复用 assets/check.svg + radio_dot.svg (CSS url 需 forward slash) ──
import os
from core.constants import APP_DIR as _APP_DIR

C_INPUT_BG = RECESSED_BG
_CHECK_ICON_URL = os.path.join(_APP_DIR, "assets", "check.svg").replace("\\", "/")
_CHECK_AMBER_URL = os.path.join(_APP_DIR, "assets", "check_amber.svg").replace("\\", "/")
_CHECK_DARK_URL = os.path.join(_APP_DIR, "assets", "check_dark.svg").replace("\\", "/")
_RADIO_DOT_URL = os.path.join(_APP_DIR, "assets", "radio_dot_amber.svg").replace("\\", "/")


# ═══════════════════════════════════════════════════════════════
#  通用暗色弹窗 (对齐原版 create_styled_dialog / create_styled_yesno_dialog)
# ═══════════════════════════════════════════════════════════════


class _StyledInputDialog(QDialog):
    """暗色输入弹窗: 标题 + 标签 + 输入框 + 确认按钮。"""

    confirmed = pyqtSignal(str)

    def __init__(self, title, label_text, initial_value="", parent=None):
        super().__init__(parent)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint |
            Qt.WindowType.WindowStaysOnTopHint |
            Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFixedSize(360, 220)
        self._result = None
        self._drag_pos = None

        _detect_icon_font()
        from views.edit_toolbar import _ICON_FONT
        fn = get_font()

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        container = QFrame()
        container.setObjectName("sid_container")
        container.setStyleSheet(f"""
            QFrame#sid_container {{
                background: {C_PM_BG};
                border-radius: 6px;
                border: 1px solid #444;
            }}
        """)
        outer.addWidget(container)

        layout = QVBoxLayout(container)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(12)

        # 标题栏
        header = QHBoxLayout()
        title_lbl = QLabel(title)
        title_lbl.setFont(_make_font(fn, 18, bold=True))
        title_lbl.setStyleSheet("color: white; background: transparent;")
        header.addWidget(title_lbl)
        header.addStretch()

        close_btn = QPushButton()
        close_btn.setFixedSize(40, 40)
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        if _ICON_FONT:
            close_btn.setText("\uE711")
            close_btn.setFont(_make_font(_ICON_FONT, 20))
        else:
            close_btn.setText("\u2715")
            close_btn.setFont(_make_font(fn, 16, bold=True))
        close_btn.setStyleSheet(f"""
            QPushButton {{
                background: {C_CLOSE}; color: #FFF;
                border: none; border-radius: 6px;
            }}
            QPushButton:hover {{ background: {C_CLOSE_H}; }}
        """)
        close_btn.clicked.connect(self.reject)
        header.addWidget(close_btn)
        layout.addLayout(header)

        # 标签
        lbl = QLabel(label_text)
        lbl.setFont(_make_font(fn, 14))
        lbl.setStyleSheet("color: #CCC; background: transparent;")
        lbl.setWordWrap(True)
        layout.addWidget(lbl)

        # 输入框
        self._entry = QLineEdit()
        self._entry.setFont(_make_font(fn, 14))
        self._entry.setStyleSheet(f"""
            QLineEdit {{
                background: {C_GRAY}; color: white;
                border: none; border-radius: 6px;
                padding: 8px 12px;
                selection-background-color: {C_AMBER};
                selection-color: black;
            }}
        """)
        if initial_value:
            self._entry.setText(initial_value)
            self._entry.selectAll()
        self._entry.returnPressed.connect(self._on_confirm)
        layout.addWidget(self._entry)

        layout.addStretch()

        # 确认按钮 (琥珀色, 居中)
        btn_row = QHBoxLayout()
        btn_row.addStretch()
        confirm_btn = QPushButton(t("dialog.confirm"))
        confirm_btn.setFixedSize(100, 40)
        confirm_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        confirm_btn.setFont(_make_font(fn, 16))
        confirm_btn.setStyleSheet(f"""
            QPushButton {{
                background: {C_AMBER}; color: black;
                border: none; border-radius: 6px;
            }}
            QPushButton:hover {{ background: {C_AMBER_D}; }}
        """)
        confirm_btn.clicked.connect(self._on_confirm)
        btn_row.addWidget(confirm_btn)
        btn_row.addStretch()
        layout.addLayout(btn_row)

        self._entry.setFocus()
        from views.ui_components import finish_dialog
        finish_dialog(self, (480, 280), actions=[t("dialog.confirm")], columns=False, guidance=None)
        self._center_on_screen()

    def _on_confirm(self):
        val = self._entry.text().strip()
        if val:
            self._result = val
            self.confirmed.emit(val)
            self.accept()

    def result_text(self):
        return self._result

    def _center_on_screen(self):
        from PyQt6.QtWidgets import QApplication
        from PyQt6.QtCore import QRect
        _ps = QApplication.primaryScreen()
        screen = _ps.geometry() if _ps else QRect(0, 0, 1920, 1080)
        self.move((screen.width() - self.width()) // 2,
                  (screen.height() - self.height()) // 2)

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


class _StyledConfirmDialog(QDialog):
    """暗色确认弹窗: 标题 + 消息 + 是/否 按钮。accent_color 控制确定按钮颜色。"""

    def __init__(self, title, message, parent=None, accent_color=None):
        super().__init__(parent)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint |
            Qt.WindowType.WindowStaysOnTopHint |
            Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFixedSize(360, 200)
        self._drag_pos = None

        _detect_icon_font()
        from views.edit_toolbar import _ICON_FONT
        fn = get_font()

        # 确定按钮配色
        ac = accent_color or C_AMBER
        ac_hover = C_AMBER_D if ac == C_AMBER else ac
        ac_fg = "black" if ac == C_AMBER else "#FFF"

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        container = QFrame()
        container.setObjectName("scd_container")
        container.setStyleSheet(f"""
            QFrame#scd_container {{
                background: {C_PM_BG};
                border-radius: 6px;
                border: 1px solid #444;
            }}
        """)
        outer.addWidget(container)

        layout = QVBoxLayout(container)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(12)

        # 标题栏
        header = QHBoxLayout()
        title_lbl = QLabel(title)
        title_lbl.setFont(_make_font(fn, 18, bold=True))
        title_lbl.setStyleSheet("color: white; background: transparent;")
        header.addWidget(title_lbl)
        header.addStretch()

        close_btn = QPushButton()
        close_btn.setFixedSize(40, 40)
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        if _ICON_FONT:
            close_btn.setText("\uE711")
            close_btn.setFont(_make_font(_ICON_FONT, 20))
        else:
            close_btn.setText("\u2715")
            close_btn.setFont(_make_font(fn, 16, bold=True))
        close_btn.setStyleSheet(f"""
            QPushButton {{
                background: {C_CLOSE}; color: #FFF;
                border: none; border-radius: 6px;
            }}
            QPushButton:hover {{ background: {C_CLOSE_H}; }}
        """)
        close_btn.clicked.connect(self.reject)
        header.addWidget(close_btn)
        layout.addLayout(header)

        # 消息
        msg_lbl = QLabel(message)
        msg_lbl.setFont(_make_font(fn, 14))
        msg_lbl.setStyleSheet("color: white; background: transparent;")
        msg_lbl.setWordWrap(True)
        layout.addWidget(msg_lbl)

        layout.addStretch()

        # 按钮: 是(强调色) | 否(灰)
        btn_row = QHBoxLayout()
        btn_row.addStretch()

        yes_btn = QPushButton(t("dialog.yes"))
        yes_btn.setFixedSize(90, 40)
        yes_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        yes_btn.setFont(_make_font(fn, 16))
        yes_btn.setStyleSheet(f"""
            QPushButton {{
                background: {ac}; color: {ac_fg};
                border: none; border-radius: 6px;
            }}
            QPushButton:hover {{ background: {ac_hover}; }}
        """)
        yes_btn.clicked.connect(self.accept)
        btn_row.addWidget(yes_btn)

        btn_row.addSpacing(20)

        no_btn = QPushButton(t("dialog.no"))
        no_btn.setFixedSize(90, 40)
        no_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        no_btn.setFont(_make_font(fn, 16))
        no_btn.setStyleSheet(f"""
            QPushButton {{
                background: {C_GRAY}; color: #EEE;
                border: none; border-radius: 6px;
            }}
            QPushButton:hover {{ background: {C_GRAY_H}; }}
        """)
        no_btn.clicked.connect(self.reject)
        btn_row.addWidget(no_btn)

        btn_row.addStretch()
        layout.addLayout(btn_row)

        from views.ui_components import finish_dialog
        finish_dialog(self, (480, 260), actions=[t("dialog.yes"), t("dialog.no")], columns=False, guidance=None)
        self._center_on_screen()

    def _center_on_screen(self):
        from PyQt6.QtWidgets import QApplication
        from PyQt6.QtCore import QRect
        _ps = QApplication.primaryScreen()
        screen = _ps.geometry() if _ps else QRect(0, 0, 1920, 1080)
        self.move((screen.width() - self.width()) // 2,
                  (screen.height() - self.height()) // 2)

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


class _StyledMessageDialog(QDialog):
    """暗色消息弹窗: 标题 + 消息 + 确认按钮。用于替代 QMessageBox.warning/information。"""

    def __init__(self, title, message, parent=None):
        super().__init__(parent)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint |
            Qt.WindowType.WindowStaysOnTopHint |
            Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFixedSize(360, 200)
        self._drag_pos = None

        _detect_icon_font()
        from views.edit_toolbar import _ICON_FONT
        fn = get_font()

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        container = QFrame()
        container.setObjectName("smd_container")
        container.setStyleSheet(f"""
            QFrame#smd_container {{
                background: {C_PM_BG};
                border-radius: 6px;
                border: 1px solid #444;
            }}
        """)
        outer.addWidget(container)

        layout = QVBoxLayout(container)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(12)

        # 标题栏
        header = QHBoxLayout()
        title_lbl = QLabel(title)
        title_lbl.setFont(_make_font(fn, 18, bold=True))
        title_lbl.setStyleSheet("color: white; background: transparent;")
        header.addWidget(title_lbl)
        header.addStretch()

        close_btn = QPushButton()
        close_btn.setFixedSize(40, 40)
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        if _ICON_FONT:
            close_btn.setText("\uE711")
            close_btn.setFont(_make_font(_ICON_FONT, 20))
        else:
            close_btn.setText("\u2715")
            close_btn.setFont(_make_font(fn, 16, bold=True))
        close_btn.setStyleSheet(f"""
            QPushButton {{
                background: {C_CLOSE}; color: #FFF;
                border: none; border-radius: 6px;
            }}
            QPushButton:hover {{ background: {C_CLOSE_H}; }}
        """)
        close_btn.clicked.connect(self.accept)
        header.addWidget(close_btn)
        layout.addLayout(header)

        # 消息
        msg_lbl = QLabel(message)
        msg_lbl.setFont(_make_font(fn, 14))
        msg_lbl.setStyleSheet("color: white; background: transparent;")
        msg_lbl.setWordWrap(True)
        layout.addWidget(msg_lbl)

        layout.addStretch()

        # 确认按钮 (居中)
        btn_row = QHBoxLayout()
        btn_row.addStretch()
        ok_btn = QPushButton(t("dialog.confirm"))
        ok_btn.setFixedSize(100, 40)
        ok_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        ok_btn.setFont(_make_font(fn, 16))
        ok_btn.setStyleSheet(f"""
            QPushButton {{
                background: {C_AMBER}; color: black;
                border: none; border-radius: 6px;
            }}
            QPushButton:hover {{ background: {C_AMBER_D}; }}
        """)
        ok_btn.clicked.connect(self.accept)
        btn_row.addWidget(ok_btn)
        btn_row.addStretch()
        layout.addLayout(btn_row)

        from views.ui_components import finish_dialog
        finish_dialog(self, (480, 240), actions=[t("dialog.confirm")], columns=False, guidance=None)
        self._center_on_screen()

    def _center_on_screen(self):
        from PyQt6.QtWidgets import QApplication
        from PyQt6.QtCore import QRect
        _ps = QApplication.primaryScreen()
        screen = _ps.geometry() if _ps else QRect(0, 0, 1920, 1080)
        self.move((screen.width() - self.width()) // 2,
                  (screen.height() - self.height()) // 2)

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


# ═══════════════════════════════════════════════════════════════
#  详情面板 (右侧) — chip 标签 + 4 tab + 4 stacked 详情页
# ═══════════════════════════════════════════════════════════════

class _Chip(QLabel):
    """小色块标签 — 用于动作类型 (Hover/L/R/...)"""

    def __init__(self, text: str, color: str = "#3B82F6", parent=None):
        super().__init__(text, parent)
        self.setFont(_make_font(get_font(), 11, bold=True))
        self.setStyleSheet(f"""
            QLabel {{
                background: {color}; color: white;
                border-radius: {SMALL_RADIUS}px; padding: 1px 6px;
            }}
        """)
        self.setFixedHeight(18)


def _make_section_header(text: str, count: int = -1) -> QWidget:
    """详情段落标题, 可选 count 角标"""
    row = QFrame()
    h = QHBoxLayout(row)
    h.setContentsMargins(0, 0, 0, 0)
    h.setSpacing(8)
    lbl = QLabel(text)
    lbl.setFont(_make_font(get_font(), 14, bold=True))
    lbl.setStyleSheet(f"color: {C_AMBER}; background: transparent;")
    h.addWidget(lbl)
    if count >= 0:
        badge = QLabel(f"({count})")
        badge.setFont(_make_font(get_font(), 12))
        badge.setStyleSheet("color: #888; background: transparent;")
        h.addWidget(badge)
    h.addStretch()
    return row


def _make_kv_label(key: str, value: str, value_color: str = "#E0E0E0") -> QWidget:
    """key: value 一行"""
    row = QFrame()
    h = QHBoxLayout(row)
    h.setContentsMargins(12, 0, 0, 0)
    h.setSpacing(8)
    k = QLabel(key)
    k.setFont(_make_font(get_font(), 13))
    k.setStyleSheet("color: #888; background: transparent;")
    k.setMinimumWidth(80)
    h.addWidget(k)
    v = QLabel(str(value))
    v.setFont(_make_font(get_font(), 13))
    v.setStyleSheet(f"color: {value_color}; background: transparent;")
    h.addWidget(v, 1)
    return row


# 动作 chip 颜色 (按动作种类区分)
_ACTION_COLORS = {
    'Hover': '#0284C7',   # 悬停 蓝
    'L':     '#3B82F6',   # 左键 主蓝
    'R':     '#EF4444',   # 右键 红
    'M':     '#A855F7',   # 中键 紫
    'X1':    '#14B8A6',   # 侧键1 青
    'X2':    '#14B8A6',
    '↑滚':   '#F59E0B',   # 滚轮 橙
    '↓滚':   '#F59E0B',
}


def _summarize_button_actions(btn: dict) -> list:
    """从一个按钮 dict 提取非空动作, 返回 [(label, value)] 列表; 全空返回 []"""
    pairs = [
        ('Hover',  btn.get('hover', '')),
        ('L',      btn.get('lclick', '')),
        ('R',      btn.get('rclick', '')),
        ('M',      btn.get('mclick', '')),
        ('X1',     btn.get('xbutton1', '')),
        ('X2',     btn.get('xbutton2', '')),
        ('↑滚',    btn.get('wheelup', '')),
        ('↓滚',    btn.get('wheeldown', '')),
    ]
    return [(lbl, v) for lbl, v in pairs if v]


def _chip_text(label: str) -> str:
    """动作 chip 显示文本 (label 本身是 _ACTION_COLORS 的 key, 不改)"""
    if label == '↑滚':
        return ui_text('↑滚', '↑W')
    if label == '↓滚':
        return ui_text('↓滚', '↓W')
    return label


def _make_button_row(name: str, actions: list) -> QWidget:
    """按钮一行: 名称 + 动作 chips (chip 显示动作类型, tooltip 显示值)"""
    row = QFrame()
    h = QHBoxLayout(row)
    h.setContentsMargins(12, 4, 8, 4)
    h.setSpacing(8)
    n = QLabel(name or ui_text("(未命名)", "(unnamed)"))
    n.setFont(_make_font(get_font(), 13))
    n.setStyleSheet("color: #E0E0E0; background: transparent;")
    n.setMinimumWidth(120)
    h.addWidget(n)
    chip_box = QHBoxLayout()
    chip_box.setSpacing(4)
    for label, value in actions:
        chip_label = _chip_text(label)
        chip = _Chip(chip_label, _ACTION_COLORS.get(label, '#666'))
        chip.setToolTip(f"{chip_label} → {value}")
        chip_box.addWidget(chip)
    chip_box.addStretch()
    h.addLayout(chip_box, 1)
    return row


# ═══════════════════════════════════════════════════════════════
#  方案复制 — 分类选择 + 新建/覆盖到已有
# ═══════════════════════════════════════════════════════════════

from core import profile_merge

_CAT_KB, _CAT_GP, _CAT_VOICE = profile_merge.KB, profile_merge.GP, profile_merge.VOICE
_CAT_REMAP, _CAT_PAD, _CAT_CAM = profile_merge.REMAP, profile_merge.PAD, profile_merge.CAM
_CAT_GLOBAL = profile_merge.GLOBAL
_ALL_CATEGORIES = profile_merge.ALL
_CAT_LABELS = {
    _CAT_KB: ('鼠标辅助 · 键盘按键', 'Mouse · keyboard keys'),
    _CAT_GP: ('鼠标辅助 · 手柄按键', 'Mouse · gamepad keys'),
    _CAT_VOICE: ('语音辅助', 'Voice'),
    _CAT_REMAP: ('键盘辅助', 'Keyboard Assist'),
    _CAT_PAD: ('手柄辅助', 'Gamepad Assist'),
    _CAT_CAM: ('摄像头辅助', 'Camera Assist'),
    _CAT_GLOBAL: ('全局', 'Global'),
}
# 详情页分类: 和编辑工具栏「你的硬件是」一致
_DETAIL_TABS = (('mouse', ('鼠标辅助', 'Mouse')), ('voice', ('语音辅助', 'Voice')),
                ('remap', ('键盘辅助', 'Keyboard')), ('pad', ('手柄辅助', 'Gamepad')),
                ('cam', ('摄像头辅助', 'Camera')), ('global', ('全局', 'Global')))


def _cat_label(cat: str) -> str:
    return ui_text(*_CAT_LABELS[cat])


def _merge_profiles(src: dict, dst: dict, categories: set, mode: str) -> dict:
    """复制选中类别 (core/profile_merge.merge): 用到的宏一起带过去, 同名不同内容自动改名。"""
    return profile_merge.merge(src, dst, categories, mode)


class _ProfileCopyDialog(QDialog):
    """方案复制弹窗 — 左:复制内容 (按工具栏分组的 7 个 checkbox + 全部) / 右:目标 (新建 or 已有 + 模式)"""

    def __init__(self, src_name: str, all_profiles: list, parent=None):
        super().__init__(parent)
        self._src_name = src_name
        self._other_profiles = [p for p in all_profiles if p != src_name]
        self._result = None
        self._drag_pos = None

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint |
            Qt.WindowType.WindowStaysOnTopHint |
            Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFixedSize(820, 760)
        self._target_kind = 'new'    # 'new' | 'existing'
        self._init_ui()
        from views.ui_components import finish_dialog
        finish_dialog(self, (880, 760), actions=[self._cancel_text, self._ok_text], columns=False, guidance=None)
        self._center_on_screen()
        # 给两张卡片及其所有子部件装事件过滤器, 这样卡片内部的 QListWidget/QLineEdit
        # 也能触发卡片切换 (而不被它们 eat 掉 click)
        self._install_card_event_filter(self._card_new)
        self._install_card_event_filter(self._card_existing)
        self._select_target_card('new')

    def _install_card_event_filter(self, card_widget):
        card_widget.installEventFilter(self)
        for child in card_widget.findChildren(QWidget):
            child.installEventFilter(self)

    def eventFilter(self, obj, event):
        """卡片或其子部件被点击 → 若该卡片未选中, 切到它"""
        if event.type() == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
            # 找到 obj 属于哪张卡片
            w = obj
            while w is not None:
                if w is self._card_new and self._target_kind != 'new':
                    self._select_target_card('new')
                    break
                if w is self._card_existing and self._target_kind != 'existing':
                    self._select_target_card('existing')
                    break
                w = w.parentWidget()
        return super().eventFilter(obj, event)

    def _init_ui(self):
        _detect_icon_font()
        from views.edit_toolbar import _ICON_FONT
        fn = get_font()

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        container = QFrame()
        container.setObjectName("pc_container")
        container.setStyleSheet(f"""
            QFrame#pc_container {{
                background: {C_PM_BG};
                border-radius: 6px;
                border: 1px solid #444;
            }}
        """)
        outer.addWidget(container)

        root = QVBoxLayout(container)
        root.setContentsMargins(20, 20, 20, 20)
        root.setSpacing(12)

        # 标题
        hdr = QHBoxLayout()
        title = QLabel(ui_text("复制方案", "Copy Profile"))
        title.setFont(_make_font(fn, 18, bold=True))
        title.setStyleSheet("color: white; background: transparent;")
        hdr.addWidget(title)
        hdr.addStretch()
        close_btn = QPushButton()
        close_btn.setFixedSize(40, 40)
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        if _ICON_FONT:
            close_btn.setText("\uE711")
            close_btn.setFont(_make_font(_ICON_FONT, 20))
        else:
            close_btn.setText("\u2715")
            close_btn.setFont(_make_font(fn, 16, bold=True))
        close_btn.setStyleSheet(f"""
            QPushButton {{
                background: {C_CLOSE}; color: #FFF;
                border: none; border-radius: 6px;
            }}
            QPushButton:hover {{ background: {C_CLOSE_H}; }}
        """)
        close_btn.clicked.connect(self.reject)
        hdr.addWidget(close_btn)
        root.addLayout(hdr)

        # 源
        src_lbl = QLabel(ui_text(f"源方案: 「{self._src_name}」",
                                 f"Source profile: '{self._src_name}'"))
        src_lbl.setFont(_make_font(fn, 14))
        src_lbl.setStyleSheet("color: #888; background: transparent;")
        root.addWidget(src_lbl)

        # 两列 body
        cols = QHBoxLayout()
        cols.setSpacing(20)

        # ── 左: 复制内容 (固定 240w, 几个 checkbox 够用) ──
        left_frame = QFrame()
        left_frame.setFixedWidth(240)
        left_frame.setObjectName("pc_card")
        left_frame.setStyleSheet(
            "QFrame#pc_card { background: #232323; border: 1px solid #3A3A3A; border-radius: 6px; }")
        left = QVBoxLayout(left_frame)
        left.setContentsMargins(16, 14, 16, 14)
        left.setSpacing(8)
        left_title = QLabel(ui_text("复制内容", "Content to Copy"))
        left_title.setFont(_make_font(fn, 14, bold=True))
        left_title.setStyleSheet(f"color: {C_AMBER}; background: transparent; border: none;")
        left.addWidget(left_title)
        left.addSpacing(4)

        self._cb_all = self._make_checkbox(fn, ui_text("全部 (一键全选)", "Select All"))
        self._cb_all.setChecked(True)
        self._cb_all.stateChanged.connect(self._on_all_toggled)
        left.addWidget(self._cb_all)
        sep = QFrame(); sep.setFixedHeight(1)
        sep.setStyleSheet("background: #3A3A3A;")
        left.addWidget(sep)

        self._cb_cats = {}
        for cat in _ALL_CATEGORIES:
            cb = self._make_checkbox(fn, _cat_label(cat))
            cb.setChecked(True)
            cb.stateChanged.connect(self._on_cat_toggled)
            self._cb_cats[cat] = cb
            left.addWidget(cb)
        left.addStretch()
        # 底对齐的提示 (用 1/2/3/4 序号代替 ⓘ)
        hint = QLabel(ui_text(
            "1. 手柄辅助、摄像头辅助、全局总是整套覆盖\n\n"
            "2. 追加的按键按原位置贴入，可能与已有按键重叠，需要时手动拖开\n\n"
            "3. 追加时中心轮盘不动；键盘映射只补目标还没映射的键，区域只补还没分区的键；语音V2 只补目标还没配的口令\n\n"
            "4. 用到的宏会一起复制；目标里有同名但内容不同的宏时，复制过去的改名为 _2、_3",
            "1. Gamepad Assist, Camera Assist and global settings always replace\n\n"
            "2. Appended keys keep their positions; drag apart if they overlap\n\n"
            "3. Append keeps the target's wheel; mappings, zones and Voice V2 phrases only add what the target lacks\n\n"
            "4. Macros in use come along; a clashing name gets _2, _3"
        ))
        hint.setFont(_make_font(fn, 13))
        hint.setStyleSheet("color: #999; background: transparent; border: none;")
        hint.setWordWrap(True)
        left.addWidget(hint)
        cols.addWidget(left_frame)

        # ── 右: 粘贴目标 (撑满剩余) — 上下两张大可点击卡片 ──
        right_wrap = QVBoxLayout()
        right_wrap.setContentsMargins(0, 0, 0, 0)
        right_wrap.setSpacing(12)

        # 粘贴目标标题
        target_title = QLabel(ui_text("粘贴目标 (点卡片切换)", "Paste Target (click a card to switch)"))
        target_title.setFont(_make_font(fn, 14, bold=True))
        target_title.setStyleSheet(f"color: {C_AMBER}; background: transparent;")
        right_wrap.addWidget(target_title)

        # 新建卡片
        self._card_new = self._build_target_card_new(fn)
        right_wrap.addWidget(self._card_new)

        # 已有卡片 (撑满剩余高度)
        self._card_existing = self._build_target_card_existing(fn)
        right_wrap.addWidget(self._card_existing, 1)
        cols.addLayout(right_wrap, 1)
        root.addLayout(cols, 1)

        # 默认选中"新建"卡片
        self._target_kind = 'new'

        # 底部按钮
        btn_row = QHBoxLayout()
        btn_row.addStretch()
        self._cancel_text = ui_text("取消", "Cancel")
        self._ok_text = ui_text("复制确认", "Copy")
        cancel_btn = QPushButton(self._cancel_text)
        cancel_btn.setFixedSize(140, 44)
        cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        cancel_btn.setFont(_make_font(fn, 16))
        cancel_btn.setStyleSheet(f"""
            QPushButton {{
                background: {C_GRAY}; color: #E0E0E0;
                border: none; border-radius: 6px;
            }}
            QPushButton:hover {{ background: {C_GRAY_H}; }}
        """)
        cancel_btn.clicked.connect(self.reject)
        btn_row.addWidget(cancel_btn)
        btn_row.addSpacing(10)
        ok_btn = QPushButton(self._ok_text)
        ok_btn.setFixedSize(160, 44)
        ok_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        ok_btn.setFont(_make_font(fn, 16, bold=True))
        ok_btn.setStyleSheet(f"""
            QPushButton {{
                background: {C_AMBER}; color: black;
                border: none; border-radius: 6px;
            }}
            QPushButton:hover {{ background: {C_AMBER_D}; color: white; }}
        """)
        ok_btn.clicked.connect(self._on_confirm)
        btn_row.addWidget(ok_btn)
        root.addLayout(btn_row)

    # ── 卡片构造 ──

    def _make_clickable_card(self, on_click) -> QFrame:
        """带 amber 边框 (选中) / 灰边 (未选) 的卡片; 鼠标 pointer 提示可点
        实际切换走 eventFilter (覆盖卡片自身 + 所有子部件), 在 _install_card_event_filter 中安装"""
        card = QFrame()
        card.setObjectName("pc_target_card")
        card.setCursor(Qt.CursorShape.PointingHandCursor)
        return card

    def _apply_card_style(self, card: QFrame, selected: bool):
        border = C_AMBER if selected else "#3A3A3A"
        bg = "#262220" if selected else "#222222"
        card.setStyleSheet(
            f"QFrame#pc_target_card {{ background: {bg}; "
            f"border: 2px solid {border}; border-radius: 6px; }}")

    def _build_target_card_new(self, fn) -> QFrame:
        card = self._make_clickable_card(lambda: self._select_target_card('new'))
        v = QVBoxLayout(card)
        v.setContentsMargins(20, 16, 20, 16)
        v.setSpacing(10)
        title = QLabel(ui_text("新建方案", "New Profile"))
        title.setFont(_make_font(fn, 15, bold=True))
        title.setStyleSheet(f"color: {C_AMBER}; background: transparent; border: none;")
        v.addWidget(title)
        # 内容容器 (单独 widget, setEnabled 切置灰)
        self._new_content = QWidget()
        self._new_content.setStyleSheet("background: transparent;")
        cv = QHBoxLayout(self._new_content)
        cv.setContentsMargins(0, 0, 0, 0)
        cv.setSpacing(8)
        name_lbl = QLabel(ui_text("名称:", "Name:"))
        name_lbl.setFont(_make_font(fn, 13))
        name_lbl.setStyleSheet("color: #CCC; background: transparent; border: none;")
        cv.addWidget(name_lbl)
        self._new_name_edit = QLineEdit(f"{self._src_name}-copy")
        self._new_name_edit.setFont(_make_font(fn, 13))
        self._new_name_edit.setFixedHeight(32)
        self._new_name_edit.setStyleSheet(f"""
            QLineEdit {{
                background: {C_GRAY}; color: white;
                border: none; border-radius: 6px; padding: 4px 10px;
            }}
            QLineEdit:disabled {{ background: #2A2A2A; color: #555; }}
        """)
        cv.addWidget(self._new_name_edit, 1)
        v.addWidget(self._new_content)
        return card

    def _build_target_card_existing(self, fn) -> QFrame:
        card = self._make_clickable_card(lambda: self._select_target_card('existing'))
        v = QVBoxLayout(card)
        v.setContentsMargins(20, 16, 20, 16)
        v.setSpacing(10)
        title = QLabel(ui_text("粘贴到已有方案", "Paste into Existing Profile"))
        title.setFont(_make_font(fn, 15, bold=True))
        title.setStyleSheet(f"color: {C_AMBER}; background: transparent; border: none;")
        v.addWidget(title)
        # 内容容器
        self._existing_content = QWidget()
        self._existing_content.setStyleSheet("background: transparent;")
        cv = QVBoxLayout(self._existing_content)
        cv.setContentsMargins(0, 0, 0, 0)
        cv.setSpacing(10)
        self._target_list = QListWidget()
        self._target_list.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self._target_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._apply_target_list_style(active=True)   # 初始按 active 写一份, _select_target_card 会再覆盖
        for name in self._other_profiles:
            self._target_list.addItem(name)
        if self._target_list.count() > 0:
            self._target_list.setCurrentRow(0)
        cv.addWidget(self._target_list, 1)   # 撑满卡片剩余空间
        # 粘贴方式 radio
        mode_lbl = QLabel(ui_text("粘贴方式:", "Paste mode:"))
        mode_lbl.setFont(_make_font(fn, 13))
        mode_lbl.setStyleSheet("color: #CCC; background: transparent; border: none;")
        cv.addWidget(mode_lbl)
        mode_row = QHBoxLayout()
        self._mode_group = QButtonGroup(self)
        self._rb_append = self._make_radio(fn, ui_text("追加", "Append"))
        self._rb_overwrite = self._make_radio(fn, ui_text("覆盖", "Overwrite"))
        self._rb_overwrite.setChecked(True)
        self._mode_group.addButton(self._rb_append)
        self._mode_group.addButton(self._rb_overwrite)
        mode_row.addWidget(self._rb_append)
        mode_row.addSpacing(24)
        mode_row.addWidget(self._rb_overwrite)
        mode_row.addStretch()
        self._paste_segments = segmented_row(mode_row)
        cv.addLayout(mode_row)
        v.addWidget(self._existing_content, 1)
        return card

    def _select_target_card(self, kind: str):
        """切换两张卡片的选中态: kind ∈ {'new', 'existing'}"""
        self._target_kind = kind
        is_new = (kind == 'new')
        self._apply_card_style(self._card_new, is_new)
        self._apply_card_style(self._card_existing, not is_new)
        # 未选中卡片的内容 setEnabled(False) → Qt 自动置灰
        self._new_content.setEnabled(is_new)
        self._existing_content.setEnabled(not is_new)
        # 手动换 list 样式: 已有卡片选中时 selected 高亮 = amber; 否则 = 亮灰
        # (Qt 的 :disabled::item:selected chain selector 不可靠, 手动控制更稳)
        self._apply_target_list_style(active=(not is_new))

    def _apply_target_list_style(self, active: bool):
        """active=True → 选中项 amber; active=False → 选中项亮灰 (卡片未选中态)"""
        sel_bg = C_AMBER if active else "#6A6A6A"
        sel_fg = "black" if active else "#CCC"
        self._target_list.setStyleSheet(f"""
            QListWidget {{
                background: {C_PM_BG}; border: 1px solid #3A3A3A; border-radius: 6px;
                color: #E0E0E0; padding: 4px;
                outline: none;
            }}
            QListWidget::item {{ padding: 6px 8px; border-radius: 6px; }}
            QListWidget::item:hover {{ background: rgba(255,255,255,0.06); }}
            QListWidget::item:selected {{
                background: {sel_bg}; color: {sel_fg};
            }}
            /* 自定义窄滚动条 (跟 profile_manager 主列表一致) */
            QScrollBar:vertical {{
                background: transparent; width: 8px; border: none; margin: 0;
            }}
            QScrollBar::handle:vertical {{
                background: #404040; border-radius: 6px; min-height: 30px;
            }}
            QScrollBar::handle:vertical:hover {{ background: #555; }}
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
            QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}
            QScrollBar:horizontal {{ height: 0; }}
        """)

    def _make_checkbox(self, fn, text):
        """amber 实底 (checked) + 深灰 ✓ — 跟 cursor 那种 amber 满底视觉一致"""
        cb = QCheckBox(text)
        cb.setFont(_make_font(fn, 14))
        cb.setStyleSheet(f"""
            QCheckBox {{ color: #E0E0E0; background: transparent; border: none; spacing: 8px; }}
            QCheckBox:disabled {{ color: #666; }}
            QCheckBox::indicator {{
                width: 16px; height: 16px; border-radius: {SMALL_RADIUS}px;
                border: 2px solid #555; background: {C_GRAY};
            }}
            QCheckBox::indicator:hover {{ border-color: {C_AMBER}; }}
            QCheckBox::indicator:checked {{
                background: {C_AMBER}; border: 2px solid {C_AMBER};
                image: url({_CHECK_DARK_URL});
            }}
            QCheckBox::indicator:checked:hover {{
                background: {C_AMBER_D}; border-color: {C_AMBER_D};
            }}
        """)
        return cb

    def _make_radio(self, fn, text):
        """复刻 gp_stick_editor._build_radio 的样式: 选中带圆点 SVG"""
        rb = QRadioButton(text)
        rb.setFont(_make_font(fn, 14))
        rb.setStyleSheet(f"""
            QRadioButton {{ color: #E0E0E0; background: transparent; border: none; spacing: 8px; }}
            QRadioButton::indicator {{
                width: 16px; height: 16px; border-radius: 8px;
                border: 2px solid #666; background: {C_PM_BG};
            }}
            QRadioButton::indicator:hover {{ border-color: {C_AMBER}; }}
            QRadioButton::indicator:checked {{
                border: 2px solid {C_AMBER}; background: {C_PM_BG};
                image: url({_RADIO_DOT_URL});
            }}
            QRadioButton::indicator:checked:hover {{
                border: 2px solid {C_AMBER_D};
            }}
        """)
        return rb

    def _on_all_toggled(self, state):
        if self.sender() is not self._cb_all:
            return
        checked = self._cb_all.isChecked()
        for cb in self._cb_cats.values():
            cb.blockSignals(True)
            cb.setChecked(checked)
            cb.blockSignals(False)

    def _on_cat_toggled(self, state):
        all_checked = all(cb.isChecked() for cb in self._cb_cats.values())
        self._cb_all.blockSignals(True)
        self._cb_all.setChecked(all_checked)
        self._cb_all.blockSignals(False)

    def _on_confirm(self):
        cats = {cat for cat, cb in self._cb_cats.items() if cb.isChecked()}
        if not cats:
            _StyledMessageDialog(ui_text("无效", "Invalid"),
                                 ui_text("请至少选择一个类别复制", "Select at least one category to copy"), self).exec()
            return
        if self._target_kind == 'new':
            target_name = self._new_name_edit.text().strip()
            if not target_name:
                _StyledMessageDialog(ui_text("无效", "Invalid"),
                                     ui_text("请填写新方案名称", "Enter a name for the new profile"), self).exec()
                return
            mode = 'overwrite'    # 新建对模板覆盖
        else:
            cur_item = self._target_list.currentItem()
            if not cur_item:
                _StyledMessageDialog(ui_text("无效", "Invalid"),
                                     ui_text("请选一个目标方案", "Select a target profile"), self).exec()
                return
            target_name = cur_item.text()
            mode = 'append' if self._rb_append.isChecked() else 'overwrite'
        self._result = (cats, self._target_kind, target_name, mode)
        self.accept()

    def get_result(self):
        return self._result

    def _center_on_screen(self):
        from PyQt6.QtWidgets import QApplication
        from PyQt6.QtCore import QRect
        _ps = QApplication.primaryScreen()
        screen = _ps.geometry() if _ps else QRect(0, 0, 1920, 1080)
        self.move((screen.width() - self.width()) // 2,
                  (screen.height() - self.height()) // 2)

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


class _ProfileDetailPanel(QFrame):
    """右侧方案详情面板 — 顶部方案名 + 5 个 tab (同工具栏「你的硬件是」) + 对应详情页"""

    apply_clicked = pyqtSignal(str)   # 点「应用此方案」时发出 (传方案名)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._cur_name: str = ""
        self._cur_cfg: dict = {}
        self._cur_is_active: bool = False
        self._init_ui()

    def _init_ui(self):
        fn = get_font()
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(12)

        # 顶部: 方案名 + 应用按钮
        hdr = QHBoxLayout()
        self._name_lbl = QLabel("—")
        self._name_lbl.setFont(_make_font(fn, 18, bold=True))
        self._name_lbl.setStyleSheet("color: white; background: transparent;")
        hdr.addWidget(self._name_lbl, 1)
        self._apply_btn = QPushButton(ui_text("应用此方案", "Apply Profile"))
        self._apply_btn.setFixedHeight(36)
        self._apply_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._apply_btn.setFont(_make_font(fn, 13, bold=True))
        self._apply_btn.setStyleSheet(f"""
            QPushButton {{
                background: {C_AMBER}; color: black;
                border: none; border-radius: 6px; padding: 0 16px;
            }}
            QPushButton:hover {{ background: {C_AMBER_D}; color: white; }}
            QPushButton:disabled {{ background: #404040; color: #888; }}
        """)
        self._apply_btn.clicked.connect(lambda: self.apply_clicked.emit(self._cur_name))
        hdr.addWidget(self._apply_btn)
        v.addLayout(hdr)

        # tab 按钮行 (6 个等宽, 与编辑工具栏「你的硬件是」+ 全局一致)
        tab_row = QHBoxLayout()
        tab_row.setSpacing(6)
        self._tab_btns: dict = {}
        self._tab_count_lbls: dict = {}
        self._cur_tab = 'mouse'
        for key, names in _DETAIL_TABS:
            b = QPushButton(ui_text(*names))
            b.setFixedHeight(36)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setFont(_make_font(fn, 13, bold=True))
            b.clicked.connect(lambda _, k=key: self._on_tab_clicked(k))
            tab_row.addWidget(b, 1)
            self._tab_btns[key] = b
        self._segments = segmented_row(tab_row, self._tab_btns)
        v.addLayout(tab_row)

        # stacked 详情 (每个 tab 一页, 每页一个 QScrollArea)
        from PyQt6.QtWidgets import QStackedWidget, QScrollArea
        self._stack = QStackedWidget()
        self._stack.setStyleSheet("background: transparent;")
        self._pages: dict = {}
        for key, _names in _DETAIL_TABS:
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            scroll.setStyleSheet("""
                QScrollArea { background: transparent; border: none; }
                QScrollBar:vertical { background: transparent; width: 8px; border: none; }
                QScrollBar::handle:vertical { background: #404040; border-radius: 6px; min-height: 30px; }
                QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
            """)
            body = QWidget()
            body.setStyleSheet("background: transparent;")
            QVBoxLayout(body)   # 占位 layout, set_profile 时清空重建
            scroll.setWidget(body)
            self._stack.addWidget(scroll)
            self._pages[key] = body
        v.addWidget(self._stack, 1)
        self._refresh_tab_styles()

    def _on_tab_clicked(self, key: str):
        if key == self._cur_tab:
            return
        self._cur_tab = key
        self._stack.setCurrentIndex([k for k, _n in _DETAIL_TABS].index(key))
        self._refresh_tab_styles()

    def _refresh_tab_styles(self):
        self._segments.set_selected(self._cur_tab)

    def set_profile(self, name: str, cfg: dict, is_active: bool):
        """从外部刷新: 改方案名 + 重渲染各页 + 切回第一个 tab + 更新 apply 按钮状态"""
        self._cur_name = name
        self._cur_cfg = cfg or {}
        self._cur_is_active = is_active
        self._name_lbl.setText(name or "—")
        self._apply_btn.setEnabled(bool(name) and not is_active)
        self._apply_btn.setText(ui_text("当前已是激活方案", "Already Active") if is_active
                                else ui_text("应用此方案", "Apply Profile"))
        # 重渲染所有页
        self._render_mouse_page()
        self._render_voice_page()
        self._render_remap_page()
        self._render_pad_page()
        self._render_cam_page()
        self._render_global_page()
        # 回到第一个 tab
        self._cur_tab = 'mouse'
        self._stack.setCurrentIndex(0)
        self._refresh_tab_styles()

    # ── 各页渲染 ──

    def _clear_layout(self, layout):
        while layout.count():
            item = layout.takeAt(0)
            if item.widget():
                item.widget().setParent(None)
            elif item.layout():
                self._clear_layout(item.layout())

    def _page_layout(self, key: str) -> QVBoxLayout:
        body = self._pages[key]
        lay = body.layout()
        self._clear_layout(lay)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(10)
        return lay

    def _render_kb_sections(self, lay):
        cfg = self._cur_cfg
        # 1. 普通按钮 (含 center_band)
        buttons = cfg.get('buttons', []) or []
        kb_btns = [b for b in buttons
                   if b.get('type') in ('normal', 'center_band', None)
                   and b.get('type') not in ('gp_button', 'gp_stick', 'gp_wheel')]
        kb_btns_with_actions = []
        for b in kb_btns:
            actions = _summarize_button_actions(b)
            if actions or b.get('type') == 'center_band':
                kb_btns_with_actions.append((b, actions))
        lay.addWidget(_make_section_header(ui_text("虚拟按键（键盘）", "Virtual keys (keyboard)"), len(kb_btns_with_actions)))
        if kb_btns_with_actions:
            for b, actions in kb_btns_with_actions[:30]:
                lay.addWidget(_make_button_row(b.get('name', ''), actions))
            if len(kb_btns_with_actions) > 30:
                more = QLabel(ui_text(f"  ...还有 {len(kb_btns_with_actions) - 30} 个",
                                      f"  ...{len(kb_btns_with_actions) - 30} more"))
                more.setStyleSheet("color: #888; background: transparent;")
                more.setFont(_make_font(get_font(), 12))
                lay.addWidget(more)
        else:
            empty = QLabel(ui_text("  (无)", "  (none)"))
            empty.setStyleSheet("color: #666; background: transparent;")
            lay.addWidget(empty)
        # 2. 中心轮盘
        if cfg.get('wheel_visible'):
            sectors = cfg.get('wheel_sectors', []) or []
            sectors_with = [s for s in sectors if _summarize_button_actions(s)]
            lay.addSpacing(8)
            lay.addWidget(_make_section_header(ui_text("中心轮盘", "Center Wheel"), len(sectors_with)))
            lay.addWidget(_make_kv_label(ui_text("模式", "Mode"),
                                         cfg.get('wheel_mode') or ui_text("默认", "Default")))
            lay.addWidget(_make_kv_label(ui_text("放大", "Enlarged"),
                                         ui_text("是", "Yes") if cfg.get('wheel_enlarged') else ui_text("否", "No")))
            lay.addWidget(_make_kv_label(ui_text("偏移", "Offset"), str(cfg.get('wheel_offset', 0))))
            for s in sectors_with[:8]:
                actions = _summarize_button_actions(s)
                lay.addWidget(_make_button_row(s.get('name', ui_text('扇区', 'Sector')), actions))

    def _render_gp_sections(self, lay):
        cfg = self._cur_cfg
        buttons = cfg.get('buttons', []) or []
        gp_btns = [b for b in buttons if b.get('type') == 'gp_button']
        gp_sticks = [b for b in buttons if b.get('type') == 'gp_stick']
        gp_wheels = [b for b in buttons if b.get('type') == 'gp_wheel']
        # 手柄键
        gp_btns_with = []
        for b in gp_btns:
            actions = _summarize_button_actions(b)
            if actions:
                gp_btns_with.append((b, actions))
        lay.addSpacing(8)
        lay.addWidget(_make_section_header(ui_text("虚拟按键（手柄）", "Virtual keys (gamepad)"), len(gp_btns_with)))
        if gp_btns_with:
            for b, actions in gp_btns_with[:30]:
                lay.addWidget(_make_button_row(b.get('name', ''), actions))
        else:
            empty = QLabel(ui_text("  (无)", "  (none)"))
            empty.setStyleSheet("color: #666; background: transparent;")
            lay.addWidget(empty)
        # 摇杆
        if gp_sticks:
            lay.addSpacing(8)
            lay.addWidget(_make_section_header(ui_text("摇杆", "Sticks"), len(gp_sticks)))
            for s in gp_sticks:
                sid = (ui_text("左摇杆 (L)", "Left Stick (L)") if s.get('stick_id') == 'L'
                       else ui_text("右摇杆 (R)", "Right Stick (R)"))
                curve = (ui_text('平方', 'Square') if s.get('sensitivity_curve') == 'square'
                         else ui_text('线性', 'Linear'))
                dz = int((s.get('dead_zone', 0.1)) * 100)
                summary = ui_text(f"死区 {dz}% / {curve}", f"Dead zone {dz}% / {curve}")
                if s.get('eight_way'):
                    summary += ui_text(" / 八方向", " / 8-way")
                lay.addWidget(_make_kv_label(sid, summary))
        # 方向盘
        if gp_wheels:
            lay.addSpacing(8)
            lay.addWidget(_make_section_header(ui_text("方向盘", "Steering Wheel"), len(gp_wheels)))
            for w in gp_wheels:
                mode_label = {'scroll': ui_text('滚轮', 'Scroll'),
                              'vertical': ui_text('垂直位移', 'Vertical'),
                              'buttons': ui_text('左右键', 'L/R Buttons')}
                lay.addWidget(_make_kv_label(
                    ui_text("释放阈值", "Release Threshold"),
                    f"{int(w.get('release_threshold_ratio', 1.5) * 100)}%"))
                lay.addWidget(_make_kv_label(
                    ui_text("视觉旋转", "Visual Rotation"), f"±{int(w.get('max_rotation_deg', 180))}°"))
                lay.addWidget(_make_kv_label(
                    ui_text("灵敏度", "Sensitivity"),
                    ui_text('平方', 'Square') if w.get('sensitivity_curve') == 'square'
                    else ui_text('线性', 'Linear')))
                lt = mode_label.get(w.get('lt_mode', ''), w.get('lt_mode', ''))
                rt = mode_label.get(w.get('rt_mode', ''), w.get('rt_mode', ''))
                lay.addWidget(_make_kv_label("LT", lt))
                lay.addWidget(_make_kv_label("RT", rt))

    def _render_voice_page(self):
        """语音辅助: the version in use (语音 / 语音V2) first; the other one only as a one-line note."""
        lay = self._page_layout('voice')
        cfg = self._cur_cfg
        from core import voice_library as vl
        v2 = vl.voice_mode(cfg) == 'v2'
        cmds = cfg.get('voice_commands', []) or []
        lay.addWidget(_make_section_header(ui_text("设置", "Settings"), -1))
        lay.addWidget(_make_kv_label(ui_text("当前使用", "In use"),
                                     ui_text("语音V2（推荐）", "Voice V2 (recommended)") if v2 else ui_text("语音", "Voice")))
        lay.addWidget(_make_kv_label(
            ui_text("运行时启用", "Enable on run"),
            ui_text("是", "Yes") if cfg.get('voice_auto_start', True) else ui_text("否", "No")))
        if v2:
            self._render_voice2_sections(lay, cfg, vl)
            if cmds:
                lay.addSpacing(8)
                self._empty(lay, ui_text(f"  语音（另一个版本）里还有 {len(cmds)} 条指令，当前没有使用",
                                         f"  Voice (the other version) still has {len(cmds)} commands, not in use"))
            lay.addStretch()
            return
        lay.addWidget(_make_kv_label(ui_text("识别语言", "Language"), cfg.get('voice_language') or "zh-CN"))
        lay.addWidget(_make_kv_label(ui_text("麦克风", "Microphone"),
                                     cfg.get('voice_mic_device') or ui_text("默认", "Default")))
        lay.addSpacing(8)
        lay.addWidget(_make_section_header(ui_text("语音指令", "Voice Commands"), len(cmds)))
        if not cmds:
            self._empty(lay, ui_text("  (未配置)", "  (not configured)"))
        from views.voice2_dialogs import binding_text
        for c in cmds[:50]:
            lay.addWidget(_make_kv_label(f'"{c.get("phrase", "")}"', binding_text(c.get('keys', ''), c.get('action', 'click'))))
        if len(cmds) > 50:
            self._empty(lay, ui_text(f"  ...还有 {len(cmds) - 50} 条", f"  ...{len(cmds) - 50} more"))
        mapped = sum(1 for b in vl.bindings(cfg).values() if vl.is_mapped(b))
        if mapped:
            lay.addSpacing(8)
            self._empty(lay, ui_text(f"  语音V2 里还有 {mapped} 句口令，当前没有使用",
                                     f"  Voice V2 still has {mapped} phrases, not in use"))
        lay.addStretch()

    def _render_voice2_sections(self, lay, cfg, vl):
        """语音V2 口令: 口令文字 → 按键 · 动作; 录音不在这台电脑上的标「待补录」。"""
        from views.voice2_dialogs import binding_text
        try:
            lib = vl.load()
        except Exception:
            lib = {'entries': []}
        known = vl.phrases_of(cfg)
        rows = []
        for eid, b in vl.bindings(cfg).items():
            if not vl.is_mapped(b):
                continue
            e = vl.entry_for(lib, eid, known)
            word = (e or known.get(eid) or {}).get('text') or ui_text('（未知口令）', '(unknown phrase)')
            lang = (e or known.get(eid) or {}).get('lang', 'zh')
            rows.append((word, lang, binding_text(b.get('keys'), b.get('action', 'click'), b.get('hold')), e is None))
        lay.addSpacing(8)
        lay.addWidget(_make_section_header(ui_text("语音V2 口令", "Voice V2 phrases"), len(rows)))
        if not rows:
            self._empty(lay, ui_text("  (未配置)", "  (not configured)"))
        for word, lang, what, missing in rows[:60]:
            tag = '' if lang == 'zh' else '  EN'
            if missing:
                lay.addWidget(_make_kv_label(f'"{word}"{tag}', what + ui_text('  · 待补录', '  · needs recording'),
                                             value_color=C_AMBER))
            else:
                lay.addWidget(_make_kv_label(f'"{word}"{tag}', what))
        if len(rows) > 60:
            self._empty(lay, ui_text(f"  ...还有 {len(rows) - 60} 句", f"  ...{len(rows) - 60} more"))

    # ── 鼠标辅助 / 语音辅助 / 键盘辅助 / 手柄辅助 / 摄像头辅助 / 全局 ──
    def _empty(self, lay, text=None):
        empty = QLabel(text or ui_text("  (无)", "  (none)"))
        empty.setStyleSheet("color: #666; background: transparent;")
        empty.setFont(_make_font(get_font(), 13))
        lay.addWidget(empty)

    def _render_mouse_page(self):
        lay = self._page_layout('mouse')
        self._render_kb_sections(lay)
        self._render_gp_sections(lay)
        lay.addStretch()

    def _render_remap_page(self):
        lay = self._page_layout('remap')
        cfg = self._cur_cfg
        on = ui_text("开", "On") if cfg.get('key_remap_enabled') else ui_text("关", "Off")
        mode = ui_text("区域映射", "Zones") if cfg.get('key_remap_mode') == 'zone' else ui_text("键盘映射", "Key mapping")
        lay.addWidget(_make_section_header(ui_text("设置", "Settings"), -1))
        lay.addWidget(_make_kv_label(ui_text("键盘辅助", "Keyboard Assist"), on))
        lay.addWidget(_make_kv_label(ui_text("当前使用", "In use"), mode))
        remaps = cfg.get('key_remaps', []) or []
        lay.addSpacing(8)
        lay.addWidget(_make_section_header(ui_text("键盘映射", "Key mapping"), len(remaps)))
        if not remaps:
            self._empty(lay)
        for r in remaps[:40]:
            mark = '' if r.get('enabled', True) else ui_text('（已停用）', ' (off)')
            lay.addWidget(_make_kv_label(str(r.get('src', '')), f"→ {r.get('dst', '')}{mark}",
                                         value_color="#E0E0E0" if r.get('enabled', True) else "#777"))
        zones = cfg.get('key_zones', []) or []
        lay.addSpacing(8)
        lay.addWidget(_make_section_header(ui_text("区域映射", "Zones"), len(zones)))
        if not zones:
            self._empty(lay)
        for z in zones:
            keys = z.get('keys', []) or []
            color = z.get('color', '#E0E0E0')
            lay.addWidget(_make_kv_label(ui_text(f"区域 {z.get('id', '')}", f"Zone {z.get('id', '')}"),
                                         ui_text(f"{len(keys)} 个键 → {z.get('dst', '')}", f"{len(keys)} keys → {z.get('dst', '')}"),
                                         value_color=color))
        lay.addStretch()

    def _render_pad_page(self):
        lay = self._page_layout('pad')
        cfg = self._cur_cfg.get('gamepad_mapping') or {}
        modes = {'pass': ui_text('直通', 'Pass'), 'dir8': ui_text('8 方向', '8-way'), 'dir4': ui_text('4 方向', '4-way'),
                 'mouse': ui_text('鼠标指针', 'Mouse'), 'off': ui_text('关闭', 'Off')}
        uses = {'aim': ui_text('陀螺仪→鼠标', 'Gyro → Mouse'), 'stick': ui_text('陀螺仪→摇杆', 'Gyro → Stick')}
        lay.addWidget(_make_section_header(ui_text("设置", "Settings"), -1))
        lay.addWidget(_make_kv_label(ui_text("手柄辅助", "Gamepad Assist"),
                                     ui_text("开", "On") if cfg.get('enabled') else ui_text("关", "Off")))
        controllers = cfg.get('controllers') or {}
        if not controllers:
            lay.addSpacing(8)
            self._empty(lay, ui_text("  (还没有设置任何手柄)", "  (no controller set up)"))
        for index, (key, c) in enumerate(controllers.items(), 1):
            c = c or {}
            lay.addSpacing(8)
            name = ui_text(f"手柄 {index}", f"Controller {index}") if str(key).isdigit() else ui_text(f"手柄 {index}（{key[:9]}…）", f"Controller {index} ({key[:9]}…)")
            buttons = {k: v for k, v in (c.get('buttons') or {}).items() if v}
            lay.addWidget(_make_section_header(name, -1))
            for stick, label in (('left_stick', ui_text('左摇杆', 'Left stick')), ('right_stick', ui_text('右摇杆', 'Right stick'))):
                sc = c.get(stick) or {}
                lay.addWidget(_make_kv_label(label, modes.get(sc.get('mode'), sc.get('mode', '—'))))
            lay.addWidget(_make_kv_label(ui_text('按键映射', 'Buttons'),
                                         '  '.join(f'{k}→{v}' for k, v in list(buttons.items())[:8]) or ui_text('无', 'None')))
            gyro = c.get('gyro') or {}
            lay.addWidget(_make_kv_label(ui_text('陀螺仪', 'Gyro'), uses.get(gyro.get('mode'), '—') if gyro.get('configured')
                                         else ui_text('未设置', 'Not set')))
            lay.addWidget(_make_kv_label(ui_text('未设置的按键', 'Other inputs'),
                                         ui_text('原样转发', 'Forwarded') if c.get('unmapped', 'forward') == 'forward' else ui_text('禁用', 'Disabled')))
        lay.addStretch()

    def _render_cam_page(self):
        lay = self._page_layout('cam')
        cfg = self._cur_cfg.get('camera_assist') or {}
        roles = {'gestures': ui_text('手势→按键', 'Gestures'), 'air_mouse': ui_text('空气鼠标', 'Air Mouse'), 'move': ui_text('移动', 'Move')}
        shapes = {'Closed_Fist': ui_text('握拳', 'Fist'), 'Open_Palm': ui_text('张开手掌', 'Open palm'),
                  'Pointing_Up': ui_text('竖食指', 'Point up'), 'Thumb_Up': ui_text('竖大拇指', 'Thumb up'),
                  'Thumb_Down': ui_text('大拇指朝下', 'Thumb down'), 'Victory': ui_text('比 V', 'Victory'),
                  'ILoveYou': ui_text('我爱你手势', 'I love you')}
        outputs = {'dir8': ui_text('8 方向', '8-way'), 'dir4': ui_text('4 方向', '4-way'), 'stick': ui_text('左摇杆', 'Stick')}
        lay.addWidget(_make_section_header(ui_text("设置", "Settings"), -1))
        lay.addWidget(_make_kv_label(ui_text("摄像头辅助", "Camera Assist"),
                                     ui_text("开", "On") if cfg.get('enabled') else ui_text("关", "Off")))
        lay.addWidget(_make_kv_label(ui_text("模式", "Mode"),
                                     ui_text("一直响应", "Always on") if cfg.get('mode') == 'always'
                                     else ui_text("复合操作（真鼠标优先）", "Combined (real mouse first)")))
        hands = cfg.get('hands') or {}
        if not hands:
            lay.addSpacing(8)
            self._empty(lay, ui_text("  (还没有设置)", "  (not set up)"))
        for slot, label, color in (('left', ui_text('左手', 'Left hand'), '#38BDF8'), ('right', ui_text('右手', 'Right hand'), '#F43F5E')):
            hand = hands.get(slot)
            if not hand:
                continue
            lay.addSpacing(8)
            lay.addWidget(_make_section_header(label, -1))
            enabled = hand.get('enabled', True)
            lay.addWidget(_make_kv_label(ui_text('启用', 'Enabled'), ui_text('是', 'Yes') if enabled else ui_text('否', 'No'),
                                         value_color=color if enabled else "#777"))
            role = hand.get('role', 'gestures')
            lay.addWidget(_make_kv_label(ui_text('用途', 'Use'), roles.get(role, role)))
            if role == 'gestures':
                disabled = set(hand.get('disabled') or [])
                for shape, key in (hand.get('gestures') or {}).items():
                    name = shapes.get(shape, ui_text('自定义手势', 'Custom gesture') if str(shape).startswith('custom:') else shape)
                    off = ui_text('（已禁用）', ' (off)') if shape in disabled else ''
                    lay.addWidget(_make_kv_label(name, f"→ {key}{off}", value_color="#777" if off else "#E0E0E0"))
            elif role == 'air_mouse':
                lay.addWidget(_make_kv_label(ui_text('灵敏度', 'Speed'), f"{hand.get('sensitivity', 50)}%"))
            else:
                lay.addWidget(_make_kv_label(ui_text('输出', 'Output'), outputs.get(hand.get('output'), hand.get('output', '—'))))
                actions = hand.get('actions') or {}
                if hand.get('output') != 'stick':
                    lay.addWidget(_make_kv_label(ui_text('方向键', 'Keys'), '  '.join(str(v) for v in actions.values() if v) or '—'))
        lay.addStretch()

    def _render_global_page(self):
        lay = self._page_layout('global')
        cfg = self._cur_cfg
        lay.addWidget(_make_section_header(ui_text("窗口", "Window"), -1))
        geo = cfg.get('geometry', '')
        if geo:
            try:
                wh = geo.split('+')[0]
                lay.addWidget(_make_kv_label(ui_text("分辨率", "Resolution"), wh))
            except Exception:
                lay.addWidget(_make_kv_label("Geometry", geo))
        lay.addWidget(_make_kv_label(
            ui_text("透明度", "Opacity"), f"{int((cfg.get('transparency', 0.5)) * 100)}%"))
        ct_map = {'pt_on': ui_text('开启', 'On'), 'pt_off': ui_text('关闭', 'Off'),
                  'pt_block': ui_text('开启（旧模式已移除）', 'On (legacy mode removed)')}
        lay.addWidget(_make_kv_label(
            ui_text("穿透模式", "Pass-Through"), ct_map.get(cfg.get('click_through', ''), str(cfg.get('click_through', '')))))
        lay.addWidget(_make_kv_label(ui_text("网格", "Grid"),
                                     f"{cfg.get('grid_size') or ui_text('默认', 'Default')}px"))
        sc = cfg.get('scene_scale', 1.0)
        try:
            sc_pct = int(round(float(sc) * 100))
        except (TypeError, ValueError):
            sc_pct = 100
        lay.addWidget(_make_kv_label(ui_text("缩放", "Scale"), f"{sc_pct}%"))
        lay.addSpacing(8)
        lay.addWidget(_make_section_header(ui_text("模拟", "Simulation"), -1))
        sm = cfg.get('sim_mode')
        sm_label = (ui_text('手柄', 'Gamepad') if sm == 'gamepad' else
                    (ui_text('键盘', 'Keyboard') if sm == 'keyboard'
                     else ui_text('未设置 (按全局默认)', 'Not set (global default)')))
        lay.addWidget(_make_kv_label(ui_text("模式", "Mode"), sm_label))
        # 运行工具栏位置
        rtx = cfg.get('run_toolbar_x')
        rty = cfg.get('run_toolbar_y')
        if rtx is not None and rty is not None:
            lay.addSpacing(8)
            lay.addWidget(_make_section_header(ui_text("布局记忆", "Saved Layout"), -1))
            lay.addWidget(_make_kv_label(ui_text("运行工具栏", "Run Toolbar"), f"({rtx}, {rty})"))
        # 外观 (wheel_style + cursor_styles)
        ws = cfg.get('wheel_style')
        cs = cfg.get('cursor_styles')
        if ws or cs:
            lay.addSpacing(8)
            lay.addWidget(_make_section_header(ui_text("外观", "Appearance"), -1))
            if isinstance(ws, dict):
                color = ws.get('color', '?')
                lay.addWidget(_make_kv_label(ui_text("方向盘描边", "Wheel Outline"), color, value_color=color))
            if isinstance(cs, dict):
                for ct, label in (('cursor', ui_text('光标-默认', 'Cursor - Default')),
                                  ('cursor_off', ui_text('光标-关闭', 'Cursor - Off'))):
                    sty = cs.get(ct, {}) or {}
                    fill = sty.get('fill', '?')
                    scale = sty.get('scale', 1.0)
                    lay.addWidget(_make_kv_label(
                        label, ui_text(f"底色 {fill} / {int(round(float(scale) * 100))}%",
                                       f"Fill {fill} / {int(round(float(scale) * 100))}%"),
                        value_color=fill if fill.startswith('#') else "#E0E0E0"))
        macros = cfg.get('xmacros', []) or []
        lay.addSpacing(8)
        lay.addWidget(_make_section_header(ui_text("宏（各种输入方式共用）", "Macros (shared)"), len(macros)))
        if not macros:
            self._empty(lay)
        for m in macros[:20]:
            steps = len(m.get('steps', []))
            lay.addWidget(_make_kv_label(m.get('name') or ui_text('(未命名)', '(unnamed)'),
                                         ui_text(f"{steps} 步", f"{steps} steps")))
        if len(macros) > 20:
            self._empty(lay, ui_text(f"  ...还有 {len(macros) - 20} 个", f"  ...{len(macros) - 20} more"))
        lay.addStretch()


class _ProfileRowWidget(QFrame):
    """方案列表行 — 名称 + 行内操作按钮 (编辑/删除/导出)。
    视觉解耦: is_active (金色底, 当前激活方案) vs is_viewed (蓝色描边, 右侧详情正在查看)
    点击行 = 只查看 (view_clicked); 应用切换走右侧详情面板的按钮。"""

    rename_clicked = pyqtSignal(str)
    delete_clicked = pyqtSignal(str)
    export_clicked = pyqtSignal(str)
    view_clicked = pyqtSignal(str)     # 单击行 → 只切换右侧查看, 不切换 active

    ROW_H = 40
    VIEW_OUTLINE_COLOR = "#F59E0B"     # 查看选中态黄描边 (跟项目主色 amber 一致)

    def __init__(self, name, is_active, is_viewed,
                 icon_font_name, font_name, parent=None):
        super().__init__(parent)
        self._name = name
        self._is_active = is_active
        self._is_viewed = is_viewed
        self.setFixedHeight(self.ROW_H)

        bg = C_PM_SEL if is_active else C_PM_ITEM
        fg = "black" if is_active else "white"
        fg_dim = "rgba(0,0,0,0.35)" if is_active else "white"
        hover_bg = "#D97706" if is_active else "rgba(255,255,255,0.15)"
        # 蓝色描边只在 viewed 时显示, 跟金底/灰底叠加
        border = (f"2px solid {self.VIEW_OUTLINE_COLOR}" if is_viewed else "2px solid transparent")

        self.setObjectName("profile_row")
        self.setStyleSheet(f"""
            QFrame#profile_row {{
                background: {bg}; border-radius: 6px; border: {border};
            }}
        """)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(15, 0, 10, 0)
        layout.setSpacing(6)

        # ✓ 图标 (仅活跃方案)
        if is_active:
            check = QLabel()
            if icon_font_name:
                check.setText("\uE73E")
                check.setFont(_make_font(icon_font_name, 16))
            else:
                check.setText("\u2713")
                check.setFont(_make_font(font_name, 14, bold=True))
            check.setStyleSheet(f"color: {fg}; background: transparent;")
            layout.addWidget(check)

        # 方案名 (点击 = 查看, 不再触发 switch)
        name_lbl = QLabel(name)
        name_lbl.setFont(_make_font(font_name, 16))
        name_lbl.setStyleSheet(f"color: {fg}; background: transparent;")
        name_lbl.setCursor(Qt.CursorShape.PointingHandCursor)
        name_lbl.mousePressEvent = lambda e: self.view_clicked.emit(self._name)
        layout.addWidget(name_lbl, 1)

        # 行内按钮: 编辑(重命名) | 删除 | 导出
        btn_size = 30

        # 编辑
        edit_btn = QPushButton()
        edit_btn.setFixedSize(btn_size, btn_size)
        edit_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        if icon_font_name:
            edit_btn.setText("\uE70F")
            edit_btn.setFont(_make_font(icon_font_name, 14))
        else:
            edit_btn.setText("\u270E")
            edit_btn.setFont(_make_font(font_name, 14))
        edit_btn.setStyleSheet(f"""
            QPushButton {{
                color: {fg}; background: transparent; border: none;
            }}
            QPushButton:hover {{ background: {hover_bg}; border-radius: 6px; }}
        """)
        edit_btn.clicked.connect(lambda: self.rename_clicked.emit(self._name))
        layout.addWidget(edit_btn)

        # 删除
        del_btn = QPushButton()
        del_btn.setFixedSize(btn_size, btn_size)
        if icon_font_name:
            del_btn.setText("\uE74D")
            del_btn.setFont(_make_font(icon_font_name, 14))
        else:
            del_btn.setText("\u2715")
            del_btn.setFont(_make_font(font_name, 12))
        if is_active:
            del_btn.setEnabled(False)
            del_btn.setStyleSheet(f"""
                QPushButton {{
                    color: {fg_dim}; background: transparent; border: none;
                }}
            """)
        else:
            del_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            del_btn.setStyleSheet(f"""
                QPushButton {{
                    color: {fg}; background: transparent; border: none;
                }}
                QPushButton:hover {{ background: {hover_bg}; border-radius: 6px; }}
            """)
            del_btn.clicked.connect(lambda: self.delete_clicked.emit(self._name))
        layout.addWidget(del_btn)

        # 导出
        exp_btn = QPushButton()
        exp_btn.setFixedSize(btn_size, btn_size)
        exp_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        if icon_font_name:
            exp_btn.setText("\uE896")
            exp_btn.setFont(_make_font(icon_font_name, 14))
        else:
            exp_btn.setText("\u2193")
            exp_btn.setFont(_make_font(font_name, 14))
        exp_btn.setStyleSheet(f"""
            QPushButton {{
                color: {fg}; background: transparent; border: none;
            }}
            QPushButton:hover {{ background: {hover_bg}; border-radius: 6px; }}
        """)
        exp_btn.clicked.connect(lambda: self.export_clicked.emit(self._name))
        layout.addWidget(exp_btn)

    def mousePressEvent(self, event):
        """点击行空白区域 = 查看 (不再切换 active)"""
        self.view_clicked.emit(self._name)
        super().mousePressEvent(event)


class ProfileManagerDialog(QDialog):
    """方案管理弹窗 — 对齐原版 Tkinter 布局"""

    profile_switched = pyqtSignal(str)
    profile_renamed = pyqtSignal(str, str)     # old, new

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint |
            Qt.WindowType.WindowStaysOnTopHint |
            Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFixedSize(960, 960)
        self._viewed_name: str = ""   # 右侧详情正在查看的方案 (跟 active 解耦)
        self._init_ui()
        from views.ui_components import finish_dialog
        finish_dialog(self, (1200, 820), actions=[self._ui_pack_btn, self._ui_unpack_btn, self._ui_new_btn, self._ui_copy_btn, self._ui_import_btn, self._detail_panel._apply_btn], columns=True, guidance=('① 左侧选择方案查看 → ② 右侧确认内容 → ③ 应用此方案', '1 Select a profile to inspect → 2 Review details → 3 Apply the profile'))
        self._refresh()
        self._center_on_screen()
        self._drag_pos = None

    def _init_ui(self):
        self._font_name = get_font()
        _detect_icon_font()
        from views.edit_toolbar import _ICON_FONT
        self._icon_font = _ICON_FONT

        # ── 外层透明, 内层 QFrame 容器 ──
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        container = QFrame()
        container.setObjectName("pm_container")
        container.setStyleSheet(f"""
            QFrame#pm_container {{
                background: {C_PM_BG};
                border-radius: 6px;
                border: 1px solid #444;
            }}
        """)
        outer.addWidget(container)

        layout = QVBoxLayout(container)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(12)
        self._layout = layout

        # ── 标题栏 (跨两列) ──
        header = QHBoxLayout()
        title = QLabel(t("profile.manager_title"))
        title.setFont(_make_font(self._font_name, 18, bold=True))
        title.setStyleSheet("color: white; background: transparent;")
        header.addWidget(title)
        header.addStretch()

        close_btn = QPushButton()
        close_btn.setFixedSize(40, 40)
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        if self._icon_font:
            close_btn.setText("\uE711")
            close_btn.setFont(_make_font(self._icon_font, 20))
        else:
            close_btn.setText("\u2715")
            close_btn.setFont(_make_font(self._font_name, 16, bold=True))
        close_btn.setStyleSheet(f"""
            QPushButton {{
                background: {C_CLOSE}; color: #FFF;
                border: none; border-radius: 6px;
            }}
            QPushButton:hover {{ background: {C_CLOSE_H}; }}
        """)
        close_btn.clicked.connect(self.close)
        header.addWidget(close_btn)
        layout.addLayout(header)

        # ── 两列 (左 380w 列表+按钮, 右 540w 详情) ──
        columns = QHBoxLayout()
        columns.setSpacing(20)

        left = QVBoxLayout()
        left.setContentsMargins(0, 0, 0, 0)
        left.setSpacing(10)
        left_wrap = QFrame()
        left_wrap.setFixedWidth(340)
        left_wrap.setLayout(left)
        columns.addWidget(left_wrap)

        # 中间分隔线
        sep = QFrame()
        sep.setFixedWidth(1)
        sep.setStyleSheet("background: #444;")
        columns.addWidget(sep)

        right = QVBoxLayout()
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(0)
        right_wrap = QFrame()
        right_wrap.setLayout(right)
        columns.addWidget(right_wrap, 1)

        layout.addLayout(columns, 1)

        # ── 左列: 方案列表 ──
        self._list = QListWidget()
        self._list.setStyleSheet(f"""
            QListWidget {{
                background: {C_PM_BG};
                border: none;
                outline: none;
            }}
            QListWidget::item {{
                background: transparent;
                padding: 0px;
                border: none;
                margin-right: 0px;
            }}
            QListWidget::item:selected {{
                background: transparent;
            }}
            QListWidget::item:hover {{
                background: transparent;
            }}
            QScrollBar:vertical {{
                background: transparent; width: 18px; border: none;
                padding-left: 10px;
            }}
            QScrollBar::handle:vertical {{
                background: #404040; border-radius: 6px; min-height: 30px;
            }}
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
                height: 0;
            }}
            QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
                background: transparent;
            }}
        """)
        self._list.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self._list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        left.addWidget(self._list, 1)

        # ── 左列底部按钮: 新建 | 复制 | 导入 ──
        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)

        btn_style = f"""
            QPushButton {{
                background: {C_GRAY}; color: #E0E0E0;
                border: none; border-radius: 6px;
                padding: 8px 0px; font-size: 16px;
            }}
            QPushButton:hover {{ background: {C_GRAY_H}; }}
        """

        # 「打包全部配置」: 纯文字链接, 放在「新建」左边
        pack_btn = QPushButton(ui_text('打包全部配置', 'Pack all settings'))
        pack_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        pack_btn.setFont(_make_font(get_font(), 14))
        pack_btn.setToolTip(ui_text('把所有方案和快捷键、外观、快捷切换、摄像头手势等全局设置打成一个压缩包',
                                    'Pack every profile plus hotkeys, appearance, quick switch and camera gestures into one zip'))
        pack_btn.setStyleSheet(f'QPushButton {{ color: {C_AMBER}; background: transparent; border: none; '
                               f'text-decoration: underline; padding: 0 6px; }}')
        pack_btn.clicked.connect(self._on_pack_all)
        self._ui_pack_btn = pack_btn
        btn_row.addWidget(pack_btn)
        unpack_btn = QPushButton(ui_text('导入配置包', 'Import pack'))
        unpack_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        unpack_btn.setFont(_make_font(get_font(), 14))
        unpack_btn.setToolTip(ui_text('从「打包全部配置」得到的压缩包恢复方案和全局设置；导入前会自动备份现在的配置',
                                      'Restore profiles and global settings from a pack; the current settings are backed up first'))
        unpack_btn.setStyleSheet(pack_btn.styleSheet())
        unpack_btn.clicked.connect(self._on_import_pack)
        self._ui_unpack_btn = unpack_btn
        btn_row.addWidget(unpack_btn)

        new_btn = self._build_bottom_btn("\uE710", "\uff0b", t("profile.new"))
        new_btn.setStyleSheet(btn_style)
        new_btn.clicked.connect(self._on_new)
        self._ui_new_btn = new_btn
        btn_row.addWidget(new_btn, 1)

        copy_btn = self._build_bottom_btn("\uE8C8", "\u2398", t("profile.copy"))
        copy_btn.setStyleSheet(btn_style)
        copy_btn.clicked.connect(self._on_copy)
        self._ui_copy_btn = copy_btn
        btn_row.addWidget(copy_btn, 1)

        import_btn = self._build_bottom_btn("\uE898", "\u2193", t("profile.import_btn"))
        import_btn.setStyleSheet(btn_style)
        import_btn.clicked.connect(self._on_import)
        self._ui_import_btn = import_btn
        btn_row.addWidget(import_btn, 1)

        left.addLayout(btn_row)

        # ── 右列: 方案详情面板 ──
        self._detail_panel = _ProfileDetailPanel()
        self._detail_panel.apply_clicked.connect(self._on_apply_viewed)
        right.addWidget(self._detail_panel)

    def _build_bottom_btn(self, icon_char, fallback, label):
        """底部按钮: icon font 图标 + 文字 (与工具栏同方案)"""
        btn = QPushButton()
        btn.setFixedHeight(40)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)

        lay = QHBoxLayout(btn)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        lay.setAlignment(Qt.AlignmentFlag.AlignCenter)

        icon_lbl = QLabel()
        if self._icon_font:
            icon_lbl.setText(icon_char)
            icon_lbl.setFont(_make_font(self._icon_font, 20))
        else:
            icon_lbl.setText(fallback)
            icon_lbl.setFont(_make_font(self._font_name, 16, bold=True))
        icon_lbl.setStyleSheet("color: #E0E0E0; background: transparent;")
        icon_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        lay.addWidget(icon_lbl)

        text_lbl = QLabel(label)
        text_lbl.setFont(_make_font(self._font_name, 16))
        text_lbl.setStyleSheet("color: #E0E0E0; background: transparent;")
        text_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        lay.addWidget(text_lbl)

        return btn

    def _center_on_screen(self):
        from PyQt6.QtWidgets import QApplication
        from PyQt6.QtCore import QRect
        _ps = QApplication.primaryScreen()
        screen = _ps.geometry() if _ps else QRect(0, 0, 1920, 1080)
        x = (screen.width() - self.width()) // 2
        y = (screen.height() - self.height()) // 2
        self.move(x, y)

    def _refresh(self):
        self._list.clear()
        profiles = list_profiles()
        active = get_active_profile_name()
        # 默认 viewed = active (首次或 viewed 被删时回退)
        if not self._viewed_name or self._viewed_name not in profiles:
            self._viewed_name = active
        for name in profiles:
            row = _ProfileRowWidget(
                name, name == active, name == self._viewed_name,
                self._icon_font, self._font_name)
            row.view_clicked.connect(self._on_view_clicked)
            row.rename_clicked.connect(self._on_rename)
            row.delete_clicked.connect(self._on_delete)
            row.export_clicked.connect(self._on_export)

            item = QListWidgetItem()
            item.setSizeHint(QSize(0, _ProfileRowWidget.ROW_H + 10))
            self._list.addItem(item)
            self._list.setItemWidget(item, row)
        # 同步右侧详情
        self._refresh_detail()

    def _refresh_detail(self):
        """刷新右侧详情面板, 根据 _viewed_name 拉 config"""
        name = self._viewed_name
        if not name:
            self._detail_panel.set_profile("", {}, False)
            return
        try:
            cfg = load_profile(name) or {}
        except Exception:
            cfg = {}
        is_active = (name == get_active_profile_name())
        self._detail_panel.set_profile(name, cfg, is_active)

    def _on_view_clicked(self, name: str):
        """用户单击行 → 只更新 viewed (不切换 active), 刷新右侧详情和列表高亮"""
        if name == self._viewed_name:
            return
        self._viewed_name = name
        self._refresh()   # 重建行让 viewed 蓝边框更新

    def _on_apply_viewed(self, name: str):
        """右侧详情「应用此方案」→ 切换 active"""
        if not name:
            return
        self.profile_switched.emit(name)
        self._refresh()

    # ── 操作回调 ──

    def _on_new(self):
        dlg = _StyledInputDialog(
            t("profile.new_title"), t("profile.new_name_label"), parent=self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            name = dlg.result_text()
            if name:
                if create_profile(name, from_template=True):
                    self._viewed_name = name
                    self.profile_switched.emit(name)
                    self._refresh()
                else:
                    _StyledMessageDialog(t("dialog.error"), t("profile.error_exists"), self).exec()

    def _on_copy(self):
        """复制方案 — 弹出 _ProfileCopyDialog (分类选择 + 新建/已有 + 追加/覆盖)"""
        src = self._viewed_name or get_active_profile_name()
        if not src:
            return
        dlg = _ProfileCopyDialog(src, list_profiles(), parent=self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        cats, target_kind, target_name, mode = dlg.get_result()
        src_cfg = load_profile(src) or {}
        if target_kind == 'new':
            # 1) 创建新 profile (用模板填充默认字段)
            if not create_profile(target_name, from_template=True):
                _StyledMessageDialog(t("dialog.error"), t("profile.error_exists"), self).exec()
                return
            template_cfg = load_profile(target_name) or {}
            # 2) 选中类别 overwrite 到模板, 其他保留模板默认
            merged = _merge_profiles(src_cfg, template_cfg, cats, mode='overwrite')
            save_profile(target_name, merged)
            self._viewed_name = target_name
            self.profile_switched.emit(target_name)
        else:
            # 粘贴到已有
            dst_cfg = load_profile(target_name) or {}
            merged = _merge_profiles(src_cfg, dst_cfg, cats, mode)
            save_profile(target_name, merged)
            self._viewed_name = target_name
            # 若目标 == active, 通知 overlay 重载
            if target_name == get_active_profile_name():
                self.profile_switched.emit(target_name)
        self._refresh()

    def _on_rename(self, old_name):
        dlg = _StyledInputDialog(
            t("profile.rename_title"),
            t("profile.rename_label", name=old_name),
            initial_value=old_name, parent=self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            new_name = dlg.result_text()
            if new_name and new_name != old_name:
                if rename_profile(old_name, new_name):
                    self.profile_renamed.emit(old_name, new_name)
                    self._refresh()
                else:
                    _StyledMessageDialog(t("dialog.error"), t("profile.error_rename_exists"), self).exec()

    def _on_delete(self, name):
        dlg = _StyledConfirmDialog(
            t("dialog.confirm"), t("profile.confirm_delete", name=name), self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            if not delete_profile(name):
                _StyledMessageDialog(t("dialog.error"), t("profile.error_delete_active"), self).exec()
            else:
                # 删了 viewed → 回退到 active
                if name == self._viewed_name:
                    self._viewed_name = get_active_profile_name()
            self._refresh()

    def _on_import(self):
        path, _ = QFileDialog.getOpenFileName(
            self, t("profile.import_title"), "",
            "JSON (*.json);;All (*.*)")
        if not path:
            return
        new_name = import_profile(path)
        if new_name:
            self._viewed_name = new_name
            self.profile_switched.emit(new_name)
            self._refresh()
            self._tell_pending_voice(new_name)
        else:
            _StyledMessageDialog(t("dialog.error"), t("profile.error_import_invalid"), self).exec()

    def _tell_pending_voice(self, name):
        """Imported profile maps 语音V2 phrases with no recordings here: say which, and how to fix it."""
        from core.config_manager import pending_voice_phrases
        waiting = pending_voice_phrases(name)
        if not waiting:
            return
        words = '、'.join(p['text'] for p in waiting[:8]) + (ui_text(' 等', ' …') if len(waiting) > 8 else '')
        _StyledMessageDialog(ui_text('语音口令待补录', 'Voice phrases need recording'), ui_text(
            f'方案「{name}」用到 {len(waiting)} 句语音V2口令，本机还没有它们的录音：\n{words}\n\n'
            f'按键设置已经导入。请在「语音映射」里选中标着「待补录」的口令点「补录」录 3 遍；'
            f'或者先在「语音库」里导入原来那台电脑导出的语音库，就不用重录。',
            f'Profile "{name}" maps {len(waiting)} Voice V2 phrases with no recordings on this computer:\n{words}\n\n'
            f'Their keys were imported. In Voice Mapping, pick each phrase marked "Needs recording" and press Record '
            f'(3 takes), or first import the voice library exported on the other computer.'), self).exec()

    def _on_pack_all(self):
        """打包全部配置: 让用户选保存位置, 把所有方案 + 全局设置打成一个 zip。"""
        import os
        import time
        from core.config_manager import export_all
        default = os.path.join(os.path.expanduser('~'), 'Desktop',
                               ui_text('蛋挞配置备份', 'TEGGTouch-settings') + time.strftime('-%Y%m%d') + '.zip')
        path, _ = QFileDialog.getSaveFileName(self, ui_text('选择打包保存位置', 'Save the pack as'), default, 'Zip (*.zip)')
        if not path:
            return
        if not path.lower().endswith('.zip'):
            path += '.zip'
        try:
            count = export_all(path)
        except Exception as e:
            _StyledMessageDialog(t("dialog.error"), ui_text(f'打包失败：{e}', f'Packing failed: {e}'), self).exec()
            return
        _StyledMessageDialog(t("dialog.success"),
                             ui_text(f'已打包 {count} 个方案和全局设置（含语音库）：\n{path}',
                                     f'Packed {count} profiles and global settings (with the voice library):\n{path}'),
                             self).exec()

    def _on_import_pack(self):
        """导入配置包: pick the zip, show what is in it, confirm, back up, import, reload."""
        import os
        from core.config_manager import get_active_profile_name, import_all, read_pack
        path, _ = QFileDialog.getOpenFileName(self, ui_text('选择配置包', 'Choose a pack'),
                                              os.path.join(os.path.expanduser('~'), 'Desktop'), 'Zip (*.zip)')
        if not path:
            return
        try:
            info = read_pack(path)
        except ValueError as e:
            _StyledMessageDialog(t("dialog.error"), str(e), self).exec()
            return
        names = '、'.join(info['profiles'][:6]) + (ui_text(f' 等 {len(info["profiles"])} 个', f' and more ({len(info["profiles"])})')
                                                  if len(info['profiles']) > 6 else '')
        message = ui_text(f'包里有 {len(info["profiles"])} 个方案：{names}\n同名方案会被替换，其他方案保留；'
                          f'快捷键、摄像头手势和录制等全局设置也会换成包里的；'
                          f'语音库里的口令会合并进来（本机已有的保留）。\n导入前会自动备份现在的配置。',
                          f'{len(info["profiles"])} profiles. Same-name profiles and global settings are replaced; '
                          f'the current settings are backed up first.')
        if _StyledConfirmDialog(ui_text('导入配置包', 'Import pack'), message, self).exec() != QDialog.DialogCode.Accepted:
            return
        try:
            result = import_all(path)
        except Exception as e:
            _StyledMessageDialog(t("dialog.error"), ui_text(f'导入失败：{e}', f'Import failed: {e}'), self).exec()
            return
        self.profile_switched.emit(get_active_profile_name())          # 重新加载当前方案
        self._refresh()
        voice = result.get('voice') or {}
        voice_note = ui_text(f'\n语音库新增 {voice["added"]} 句口令。', f'\nVoice library: {voice["added"]} phrases added.') \
            if voice.get('added') else ''
        _StyledMessageDialog(t("dialog.success"),
                             ui_text(f'已导入 {result["profiles"]} 个方案和全局设置。快捷键等部分设置重启蛋挞后生效。{voice_note}\n'
                                     f'之前的配置备份在：\n{result["backup"]}',
                                     f'Imported {result["profiles"]} profiles. Some settings apply after a restart.\n'
                                     f'Backup: {result["backup"]}'), self).exec()

    def _on_export(self, name):
        path, _ = QFileDialog.getSaveFileName(
            self, t("profile.export_title", name=name),
            f"{name}.json", "JSON (*.json);;All (*.*)")
        if not path:
            return
        if export_profile(name, path):
            _StyledMessageDialog(t("dialog.success"), t("profile.export_success", name=name), self).exec()
        else:
            _StyledMessageDialog(t("dialog.error"), t("profile.error_export"), self).exec()

    # ── 拖拽 ──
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
