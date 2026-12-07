"""
TEGG Touch - views/config_brush_panel.py
配置刷 (2026-12-03, 用户反馈 SmYGPNlvgUjr1Bio): 把一个按钮的名称和动作刷到别的按钮上。

入口: 按钮编辑器底栏「复制配置」(编辑器先保存再关闭, 面板打开时这个按钮的配置已点亮成刷子)。
屏幕左侧一列配置 (名称 + 动作摘要; 名称和配置都相同才合并, 显示 ×N)。两种用法:
  - 从列表拖一项到按钮上松手 (拖动时光标旁带刷子);
  - 点一项右侧的刷子 → 光标变刷子, 连续点按钮染色; 再点刷子 / Esc / 右键退出。
鼠标 / 拖动经过能刷的按钮时用和选中一样的主题色发光高亮它; 不能刷的 (摇杆、方向盘、回中带、方案切换)
显示禁止光标。每刷一次立即保存; 撤销 (按钮或 Ctrl+Z) 按顺序回退本次打开面板期间的操作。

窗口: 以覆盖层为父窗口 (总在画布之上), 和编辑工具栏一样置顶、不抢焦点; 每次显示 / 展开后把
工具栏抬到它上面 (工具栏 ≥ 面板 > 其他)。标题栏可拖动, 可最小化成只剩标题栏。
光标用应用级覆盖光标: 画布上的按钮各自设了手形光标, 只设画布光标会被它们盖掉。
"""

from __future__ import annotations

import json

from PyQt6.QtCore import QEvent, QMimeData, QPoint, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QCursor, QDrag, QFont, QFontDatabase, QPainter, QPainterPath, QPen, QPixmap
from PyQt6.QtWidgets import (
    QApplication, QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea,
    QVBoxLayout, QWidget,
)

from core import button_config
from core.i18n import get_font, t
from views.ui_components import _SCROLL_STYLE, dialog_size, AMBER_BG, AMBER_HOVER, CONTROL_BG, OUTER_RADIUS, PANEL_BG, RECESSED_BG

MIME = 'application/x-tegg-button-config'
ICON_BRUSH = ('\uE771', '\u270E')  # Segoe 刷子 / 降级: ✎ (非 emoji)
ICON_UNDO = ('\uE7A7', '\u21B6')   # Segoe 撤销 / 降级: ↶
ICON_CLOSE = ('\uE711', '\u2715')  # Segoe 关闭 / 降级: ✕
ICON_MIN = ('\uE921', '\u2013')    # Segoe 最小化 / 降级: –
ICON_RESTORE = ('\uE923', '\u25A1') # Segoe 还原 / 降级: □
C_ARMED = '#F59E0B'
C_TEXT = '#E0E0E0'
C_SUB = '#9CA3AF'
PANEL_W = 320
HEADER_H = 56
MIN_H = 360
MAX_H = 820          # 和其他弹窗一致 (finish_dialog 的 820, 屏幕放不下再缩)

_ICON_FONT = None


def _icon_font() -> str:
    global _ICON_FONT
    if _ICON_FONT is None:
        families = QFontDatabase.families()
        _ICON_FONT = next((f for f in ('Segoe Fluent Icons', 'Segoe MDL2 Assets') if f in families), '')
    return _ICON_FONT


def _font(name, px, bold=False):
    f = QFont(name)
    f.setPixelSize(px)
    if bold:
        f.setWeight(QFont.Weight.Bold)
    return f


def _icon_text(icon):
    return icon[0] if _icon_font() else icon[1]


def _set_icon(btn, icon, px):
    btn.setText(_icon_text(icon))
    btn.setFont(_font(_icon_font() or get_font(), px))


def _icon_button(icon, px=16, size=32, tip=''):
    btn = QPushButton()
    btn.setFixedSize(size, size)
    btn.setCursor(Qt.CursorShape.PointingHandCursor)
    _set_icon(btn, icon, px)
    if tip:
        btn.setToolTip(tip)
    return btn


_HEADER_BTN_QSS = ("QPushButton { color: #E0E0E0; background: transparent; border: none; border-radius: 6px; }"
                   "QPushButton:hover { background: rgba(255,255,255,0.15); }")


def summary(config: dict) -> str:
    """动作摘要, 如「悬停 W · 左键 Q」。"""
    labels = (('hover', 'btn_tooltip.hover'), ('hover_toggle', 'btn_tooltip.hover'),
              ('lclick', 'btn_tooltip.lclick'), ('rclick', 'btn_tooltip.rclick'),
              ('mclick', 'btn_tooltip.mclick'), ('wheelup', 'btn_tooltip.wheelup'),
              ('wheeldown', 'btn_tooltip.wheeldown'), ('xbutton1', 'btn_tooltip.xbutton1'),
              ('xbutton2', 'btn_tooltip.xbutton2'))
    parts = [f"{t(key)} {config[f]}" for f, key in labels if config.get(f)]
    return ' · '.join(parts) if parts else t('config_brush.no_actions')


def config_key(config: dict) -> str:
    return json.dumps(config, ensure_ascii=False, sort_keys=True)


def _paint_brush(p: QPainter, x: float, y: float, px: int = 24):
    """在 (x, y) (字形基线左端) 画琥珀色刷子, 黑色描边让它在任何背景上都看得见。"""
    path = QPainterPath()
    path.addText(x, y, _font(_icon_font() or get_font(), px), _icon_text(ICON_BRUSH))
    p.setPen(QPen(QColor('#000000'), 3))
    p.drawPath(path)
    p.fillPath(path, QColor(C_ARMED))


def brush_cursor() -> QCursor:
    """刷子光标, 热点在刷尖 (左下)。"""
    pm = QPixmap(32, 32)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    _paint_brush(p, 3, 27)
    p.end()
    return QCursor(pm, 3, 28)


def drag_pixmap(row_pixmap: QPixmap) -> tuple[QPixmap, QPoint]:
    """拖动时跟着光标的图: 光标右下方一个刷子, 再往右是这条配置的缩略图。"""
    thumb = row_pixmap.scaledToWidth(min(220, row_pixmap.width()), Qt.TransformationMode.SmoothTransformation)
    w, h = 44 + thumb.width(), 16 + max(32, thumb.height())
    pm = QPixmap(w, h)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    _paint_brush(p, 14, 38)
    p.setOpacity(0.85)
    p.drawPixmap(44, 16, thumb)
    p.end()
    return pm, QPoint(0, 0)          # 光标尖在左上角, 刷子和缩略图在它右下方


class _Highlight:
    """能刷的目标: 和选中一样的发光 (贴着实际外轮廓, 目标按钮的主题色), 见 scene/selection_visuals.py。"""

    def __init__(self, scene):
        self._scene = scene
        self.target = None
        self._item = None

    def show(self, target):
        if target is self.target:
            return
        self.clear()
        if target is None:
            return
        from scene.selection_visuals import GlowOutline, selection_path, theme_color
        self.target = target
        self._item = GlowOutline(z=1_000_000)
        self._item.set_outline(target.mapToScene(selection_path(target)), theme_color(target))
        self._scene.addItem(self._item)

    def clear(self):
        if self._item is not None:
            try:
                self._scene.removeItem(self._item)
            except RuntimeError:
                pass
        self._item = None
        self.target = None


class _EntryRow(QFrame):
    """列表里的一项: 名称 + 动作摘要 + 刷子按钮。点整行 = 选中它当刷子; 刷子按钮 = 开 / 关; 整行可以拖。
    选中样式和方案列表的当前项一致: 琥珀底、黑字、行内图标反色。"""

    brush_clicked = pyqtSignal(str)
    selected = pyqtSignal(str)

    def __init__(self, key: str, config: dict, count: int, parent=None):
        super().__init__(parent)
        self.key = key
        self._press = None
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 8, 8, 8)
        lay.setSpacing(8)
        text = QVBoxLayout()
        text.setSpacing(2)
        name = config.get('name') or t('config_brush.unnamed')
        title = QLabel(f"{name}  ×{count}" if count > 1 else name)
        title.setFont(_font(get_font(), 14, bold=True))
        title.setStyleSheet(f"color: {C_TEXT}; background: transparent;")
        sub = QLabel(summary(config))
        sub.setFont(_font(get_font(), 12))
        sub.setStyleSheet(f"color: {C_SUB}; background: transparent;")
        sub.setWordWrap(True)
        for w in (title, sub):
            w.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            text.addWidget(w)
        self._title, self._sub = title, sub
        lay.addLayout(text, 1)
        self.brush = _icon_button(ICON_BRUSH, 16, 34, t('config_brush.brush_tip'))
        self.brush.clicked.connect(lambda: self.brush_clicked.emit(self.key))
        lay.addWidget(self.brush, 0, Qt.AlignmentFlag.AlignVCenter)
        self.set_armed(False)

    def set_armed(self, armed: bool):
        self.armed = armed
        if armed:
            self.setStyleSheet(f"_EntryRow {{ background: {AMBER_BG}; border-radius: 8px; }}"
                               f"_EntryRow:hover {{ background: {AMBER_HOVER}; }}")
            self._title.setStyleSheet("color: #000000; background: transparent;")
            self._sub.setStyleSheet("color: rgba(0,0,0,0.72); background: transparent;")
            self.brush.setStyleSheet("QPushButton { color: #F59E0B; background: #000000; border: none;"
                                     " border-radius: 6px; } QPushButton:hover { background: #262626; }")
        else:
            self.setStyleSheet(f"_EntryRow {{ background: {CONTROL_BG}; border-radius: 8px; }}"
                               f"_EntryRow:hover {{ background: #454545; }}")
            self._title.setStyleSheet(f"color: {C_TEXT}; background: transparent;")
            self._sub.setStyleSheet(f"color: {C_SUB}; background: transparent;")
            self.brush.setStyleSheet(f"QPushButton {{ color: {C_TEXT}; background: transparent; border: none;"
                                     f" border-radius: 6px; }} QPushButton:hover {{ background: rgba(255,255,255,0.15); }}")

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._press = event.position().toPoint()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._press is None or not (event.buttons() & Qt.MouseButton.LeftButton):
            return
        if (event.position().toPoint() - self._press).manhattanLength() < QApplication.startDragDistance():
            return
        self._press = None
        drag = QDrag(self)
        mime = QMimeData()
        mime.setData(MIME, self.key.encode('utf-8'))
        drag.setMimeData(mime)
        pm, hot = drag_pixmap(self.grab())
        drag.setPixmap(pm)
        drag.setHotSpot(hot)
        drag.exec(Qt.DropAction.CopyAction)

    def mouseReleaseEvent(self, event):
        clicked = self._press is not None and event.button() == Qt.MouseButton.LeftButton
        self._press = None
        super().mouseReleaseEvent(event)
        if clicked:                       # 没拖起来 = 点击: 选中这一项
            self.selected.emit(self.key)


class ConfigBrushPanel(QWidget):
    closed = pyqtSignal()

    def __init__(self, view, scene, preselect=None, keep_below=None):
        super().__init__(view)
        self._view = view
        self._scene = scene
        self._viewport = view.viewport()
        self._keep_below = keep_below          # 编辑工具栏: 始终在面板之上
        self._entries = {}                     # key -> config
        self._rows = {}                        # key -> _EntryRow
        self._armed = None                     # key of the config being painted, or None
        self._undo = []                        # [(item, previous config)] this session
        self._cursor_kind = None               # None | 'brush' | 'no' (application override cursor)
        self._was_drawn = False
        self._collapsed = False
        self._drag_from = None
        self._highlight = _Highlight(scene)
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
                            | Qt.WindowType.Tool)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self._build()
        self._place()
        self._drops_before = self._viewport.acceptDrops()
        self._viewport.setAcceptDrops(True)
        self._viewport.installEventFilter(self)
        QApplication.instance().installEventFilter(self)
        self.refresh()
        self.fit_height()
        if preselect is not None and button_config.is_brushable(getattr(preselect, 'data', None)):
            self.arm(config_key(button_config.extract(preselect.data)))

    # ── 界面 ──
    def _build(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        box = QFrame()
        box.setObjectName('brush_panel')
        box.setStyleSheet(f"QFrame#brush_panel {{ background: {PANEL_BG}; border: 1px solid #444;"
                          f" border-radius: {OUTER_RADIUS}px; }}")
        outer.addWidget(box)
        lay = QVBoxLayout(box)
        lay.setContentsMargins(16, 10, 10, 14)
        lay.setSpacing(10)

        head = QHBoxLayout()
        head.setSpacing(4)
        title = QLabel(t('config_brush.title'))
        title.setFont(_font(get_font(), 18, bold=True))
        title.setStyleSheet(f"color: {C_TEXT}; background: transparent;")
        title.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)   # 标题栏拖动
        head.addWidget(title, 1)
        self._min_btn = _icon_button(ICON_MIN, 14, 32, t('config_brush.minimize'))
        self._min_btn.setStyleSheet(_HEADER_BTN_QSS)
        self._min_btn.clicked.connect(self.toggle_collapsed)
        head.addWidget(self._min_btn)
        close = _icon_button(ICON_CLOSE, 14, 32, t('config_brush.close'))
        close.setStyleSheet(_HEADER_BTN_QSS)
        close.clicked.connect(self.close)
        head.addWidget(close)
        lay.addLayout(head)

        self._body = QWidget()
        self._body.setStyleSheet("background: transparent;")
        body = QVBoxLayout(self._body)
        body.setContentsMargins(0, 0, 6, 0)
        body.setSpacing(10)
        lay.addWidget(self._body, 1)

        hint = QLabel(t('config_brush.hint'))
        hint.setWordWrap(True)
        hint.setFont(_font(get_font(), 12))
        hint.setStyleSheet(f"color: {C_SUB}; background: transparent;")
        body.addWidget(hint)

        self._list = QWidget()
        self._list.setStyleSheet("background: transparent;")
        self._list_lay = QVBoxLayout(self._list)
        self._list_lay.setContentsMargins(0, 0, 0, 0)
        self._list_lay.setSpacing(8)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setStyleSheet(f"QScrollArea {{ background: {RECESSED_BG}; border-radius: 8px; }}")
        scroll.verticalScrollBar().setStyleSheet(_SCROLL_STYLE)      # 项目统一的细滚动条
        self._scroll = scroll
        holder = QWidget()
        holder.setStyleSheet(f"background: {RECESSED_BG};")
        hl = QVBoxLayout(holder)
        hl.setContentsMargins(8, 8, 8, 8)
        hl.addWidget(self._list)
        hl.addStretch()
        scroll.setWidget(holder)
        body.addWidget(scroll, 1)

        self._status = QLabel('')
        self._status.setWordWrap(True)
        self._status.setFont(_font(get_font(), 12))
        self._status.setStyleSheet(f"color: {C_ARMED}; background: transparent;")
        body.addWidget(self._status)

        self._undo_btn = QPushButton()
        self._undo_btn.setFixedHeight(40)
        self._undo_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        ul = QHBoxLayout(self._undo_btn)
        ul.setContentsMargins(0, 0, 0, 0)
        ul.setSpacing(8)
        ul.setAlignment(Qt.AlignmentFlag.AlignCenter)
        icon = QLabel(_icon_text(ICON_UNDO))
        icon.setFont(_font(_icon_font() or get_font(), 16))
        self._undo_text = QLabel(t('config_brush.undo'))
        self._undo_text.setFont(_font(get_font(), 14))
        for w in (icon, self._undo_text):
            w.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            ul.addWidget(w)
        self._undo_btn.clicked.connect(self.undo)
        body.addWidget(self._undo_btn)
        self._sync_undo()

    def _place(self):
        """左侧、竖直居中; 高度先按上限放, refresh 之后按内容收 (fit_height)。"""
        screen = self._view.screen() or QApplication.primaryScreen()
        geo = screen.availableGeometry()
        self._expanded_h = self._max_height()
        self.setFixedSize(PANEL_W, self._expanded_h)
        self.move(geo.left() + 16, geo.top() + (geo.height() - self._expanded_h) // 2)

    def _max_height(self) -> int:
        return dialog_size(self, (PANEL_W, MAX_H))[1]

    def fit_height(self):
        """高度跟内容走: 最矮 MIN_H, 最高和其他弹窗一样; 超出在列表里滚动。
        只在打开和展开时算, 刷的过程中列表变长变短不跟着跳。"""
        if self._collapsed:
            return
        rows = sum(self._list_lay.itemAt(i).widget().sizeHint().height()
                   for i in range(self._list_lay.count()) if self._list_lay.itemAt(i).widget())
        rows += max(0, self._list_lay.count() - 1) * self._list_lay.spacing() + 16     # 列表内边距
        chrome = self.sizeHint().height() - self._scroll.sizeHint().height()            # 标题、说明、状态、撤销
        want = max(MIN_H, min(self._max_height(), chrome + rows + 8))
        if want != self.height():
            centre = self.geometry().center().y()
            self._expanded_h = want
            self.setFixedSize(PANEL_W, want)
            self.move(self.x(), centre - want // 2)

    def _sync_undo(self):
        on = bool(self._undo)
        self._undo_btn.setEnabled(on)
        color = C_TEXT if on else '#666666'
        self._undo_btn.setStyleSheet(f"""
            QPushButton {{ background: {CONTROL_BG if on else '#2F2F2F'}; border: none; border-radius: 6px; }}
            QPushButton:hover {{ background: {'#4A4A4A' if on else '#2F2F2F'}; }}
        """)
        for w in self._undo_btn.findChildren(QLabel):
            w.setStyleSheet(f"color: {color}; background: transparent;")
        self._undo_text.setText(t('config_brush.undo_n', n=len(self._undo)) if on else t('config_brush.undo'))

    # ── 窗口: 最小化 / 拖动 / 层级 ──
    def toggle_collapsed(self):
        self._collapsed = not self._collapsed
        self._body.setVisible(not self._collapsed)
        self.setFixedSize(PANEL_W, HEADER_H if self._collapsed else self._expanded_h)
        self.fit_height()
        _set_icon(self._min_btn, ICON_RESTORE if self._collapsed else ICON_MIN, 14)
        self._min_btn.setToolTip(t('config_brush.restore' if self._collapsed else 'config_brush.minimize'))
        self._keep_toolbar_on_top()

    @property
    def collapsed(self):
        return self._collapsed

    def _keep_toolbar_on_top(self):
        if self._keep_below is not None:
            try:
                if self._keep_below.isVisible():
                    self._keep_below.raise_()
            except RuntimeError:
                pass

    def showEvent(self, event):
        super().showEvent(event)
        self._no_activate()
        self._keep_toolbar_on_top()

    def _no_activate(self):
        """WS_EX_NOACTIVATE: 点面板不抢焦点, 也就不会把它顶到工具栏上面。"""
        try:
            import ctypes
            hwnd = int(self.winId())
            user32 = ctypes.windll.user32
            style = user32.GetWindowLongW(hwnd, -20)
            if not style & 0x08000000:
                user32.SetWindowLongW(hwnd, -20, style | 0x08000000)
        except Exception:
            pass

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and event.position().y() <= HEADER_H:
            self._drag_from = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._drag_from is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_from)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self._drag_from is not None:
            self._drag_from = None
            self._keep_toolbar_on_top()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    # ── 列表 ──
    def brushable_items(self) -> list:
        items = [it for it in self._scene.button_items if button_config.is_brushable(it.data)]
        items += self._scene.wheel_part_items()
        return [it for it in items if it.isVisible()]

    def refresh(self):
        entries = {}
        order = []
        for item in self.brushable_items():
            cfg = button_config.extract(item.data)
            key = config_key(cfg)
            if key not in entries:
                entries[key] = [cfg, 0]
                order.append(key)
            entries[key][1] += 1
        if self._armed is not None and self._armed not in entries:
            entries[self._armed] = [json.loads(self._armed), 0]   # keep painting even if no button has it any more
            order.append(self._armed)
        while self._list_lay.count():
            w = self._list_lay.takeAt(0).widget()
            if w:
                w.deleteLater()
        self._entries = {k: entries[k][0] for k in order}
        self._rows = {}
        for key in order:
            row = _EntryRow(key, entries[key][0], entries[key][1])
            row.brush_clicked.connect(self._on_brush_clicked)
            row.selected.connect(self.arm)
            row.set_armed(key == self._armed)
            self._list_lay.addWidget(row)
            self._rows[key] = row

    # ── 刷子 ──
    def _on_brush_clicked(self, key):
        if self._armed == key:
            self.disarm()
        else:
            self.arm(key)

    def arm(self, key):
        if key not in self._entries:
            return
        if self._armed is None:
            self._was_drawn = self._viewport.cursor().shape() == Qt.CursorShape.BlankCursor
            if self._was_drawn and hasattr(self._view, '_set_drawn_cursor'):
                self._view._set_drawn_cursor(False)          # 自绘光标会盖住刷子
        self._armed = key
        for k, row in self._rows.items():
            row.set_armed(k == key)
        if QApplication.widgetAt(QCursor.pos()) is self._viewport:
            self._set_cursor('brush')
        self._status.setText(t('config_brush.armed', name=self._entries[key].get('name') or ''))

    def disarm(self):
        if self._armed is None:
            return
        self._armed = None
        self._set_cursor(None)
        self._highlight.clear()
        for row in self._rows.values():
            row.set_armed(False)
        if self._was_drawn and hasattr(self._view, '_set_drawn_cursor'):
            self._view._set_drawn_cursor(True)
        self._status.setText('')

    @property
    def armed(self):
        return self._armed

    def _set_cursor(self, kind):
        """应用级覆盖光标 (按钮自己的手形光标盖不掉它): None 还原 / 'brush' / 'no'。"""
        if kind == self._cursor_kind:
            return
        if kind is None:
            QApplication.restoreOverrideCursor()
        else:
            cursor = brush_cursor() if kind == 'brush' else QCursor(Qt.CursorShape.ForbiddenCursor)
            if self._cursor_kind is None:
                QApplication.setOverrideCursor(cursor)
            else:
                QApplication.changeOverrideCursor(cursor)
        self._cursor_kind = kind

    # ── 刷到按钮上 ──
    def target_at(self, scene_pos):
        """(item, ok): 鼠标下最上层的按钮 / 轮盘部分; ok=False 表示它不能刷。没有返回 (None, False)。"""
        candidates = set(self._scene.button_items) | set(self._scene.wheel_part_items())
        for hit in self._scene.items(scene_pos):
            node = hit
            while node is not None and node not in candidates:
                node = node.parentItem()
            if node is not None:
                return node, button_config.is_brushable(node.data)
        return None, False

    def _track(self, pos):
        """光标 / 拖动经过时: 能刷的高亮, 不能刷的禁止光标。返回 (item, ok)。"""
        item, ok = self.target_at(self._view.mapToScene(pos))
        self._highlight.show(item if ok else None)
        return item, ok

    def paint(self, item, config: dict) -> bool:
        before = button_config.extract(item.data)
        if before == {k: config.get(k, v) for k, v in before.items()}:
            return False
        button_config.apply(item.data, config)
        item.update()
        self._undo.append((item, before))
        self._scene.save_config()
        self._status.setText(t('config_brush.painted', name=config.get('name') or ''))
        self._sync_undo()
        self.refresh()
        return True

    def undo(self):
        while self._undo:
            item, before = self._undo.pop()
            try:
                button_config.apply(item.data, before)
                item.update()
            except RuntimeError:            # item deleted (wheel rebuilt): skip it
                continue
            self._scene.save_config()
            self._status.setText(t('config_brush.undone'))
            break
        self._sync_undo()
        self.refresh()

    # ── 事件 ──
    def eventFilter(self, obj, event):
        et = event.type()
        if et == QEvent.Type.KeyPress:
            if event.key() == Qt.Key.Key_Escape and self._armed is not None:
                self.disarm()
                return True
            if (event.key() == Qt.Key.Key_Z and event.modifiers() & Qt.KeyboardModifier.ControlModifier
                    and self._undo):
                self.undo()
                return True
            return False
        if obj is not self._viewport:
            return False
        if et in (QEvent.Type.DragEnter, QEvent.Type.DragMove):
            if not event.mimeData().hasFormat(MIME):
                return False
            item, ok = self._track(event.position().toPoint())
            if et == QEvent.Type.DragEnter or ok:
                event.acceptProposedAction()
            else:
                event.ignore()
            return True
        if et == QEvent.Type.DragLeave:
            self._highlight.clear()
            return False
        if et == QEvent.Type.Drop:
            if not event.mimeData().hasFormat(MIME):
                return False
            self._highlight.clear()
            key = bytes(event.mimeData().data(MIME)).decode('utf-8')
            item, ok = self.target_at(self._view.mapToScene(event.position().toPoint()))
            if ok and key in self._entries:
                self.paint(item, self._entries[key])
                event.acceptProposedAction()
            return True
        if self._armed is None:
            return False
        if et == QEvent.Type.Enter:
            self._set_cursor('brush')
            return False
        if et == QEvent.Type.Leave:
            self._set_cursor(None)
            self._highlight.clear()
            return False
        if et == QEvent.Type.MouseButtonPress:
            if event.button() == Qt.MouseButton.RightButton:
                self.disarm()
            elif event.button() == Qt.MouseButton.LeftButton:
                item, ok = self.target_at(self._view.mapToScene(event.position().toPoint()))
                if ok:
                    self.paint(item, self._entries[self._armed])
                    self._highlight.clear()
                    self._track(event.position().toPoint())
            return True                      # 刷子模式下不拖动、不选中按钮
        if et in (QEvent.Type.MouseButtonRelease, QEvent.Type.MouseButtonDblClick):
            return True
        if et == QEvent.Type.MouseMove:
            item, ok = self._track(event.position().toPoint())
            self._set_cursor('no' if (item is not None and not ok) else 'brush')
            return False
        return False

    def closeEvent(self, event):
        self.disarm()
        self._highlight.clear()
        try:
            self._viewport.removeEventFilter(self)
            self._viewport.setAcceptDrops(self._drops_before)
        except RuntimeError:
            pass
        app = QApplication.instance()
        if app is not None:
            app.removeEventFilter(self)
        self.closed.emit()
        super().closeEvent(event)
