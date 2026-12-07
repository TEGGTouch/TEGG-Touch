"""
TEGG Touch - scene/selection_visuals.py
编辑模式框选 / 多选的样子 (2026-12-04, 借鉴 FKB 1.7 的批量拖动)。

选中效果 (2026-12-04 用户定): 贴着按钮实际外轮廓向外发光, 颜色 = 这个按钮的主题色,
亮度不随按钮透明度变 (编辑模式下都一样亮)。配置刷移到能刷的按钮上也用同一个发光。
  - 每个选中的按钮: 子 item, 跟着按钮一起移动; 忽略父级透明度;
  - 外轮廓: 有 selection_path() 的用它 (普通按钮 = 实际圆角矩形, 方向盘 = 方形 + 扳机), 否则命中形状;
  - 中心轮盘作为一个整体参与: 外圈同样的发光 (键盘主题色), 计 1 个;
  - 选中 2 个以上: 虚线外框把它们框起来, 右上角「已选 N 个」;
  - 框选过程中: 半透明白色矩形 + 虚线边。
普通单击也算选中 (和轮盘一致)。拖动 / Ctrl+点击 / 网格吸附都是 Qt 自带的
ItemIsMovable + ItemIsSelectable, 这里只管画。
"""

from __future__ import annotations

from PyQt6.QtCore import QRectF, Qt
from PyQt6.QtGui import QBrush, QColor, QFont, QPainterPath, QPen
from PyQt6.QtWidgets import QGraphicsItem, QGraphicsRectItem

from core.i18n import get_font, t

HALO_PAD = 16
Z_BOX = 900_000
_GLOW_STEPS = ((22, 34), (15, 60), (9, 100), (5, 150))     # (笔宽, 透明度): 由外到内越来越实


def theme_color(item) -> QColor:
    """按钮的主题色 (边框色): 有 theme_color() 的用它, 否则键盘主题色。"""
    custom = getattr(item, 'theme_color', None)
    if callable(custom):
        return QColor(custom())
    from core import button_theme
    return QColor(button_theme.keyboard()['border'])


def selection_path(item) -> QPainterPath:
    """选中轮廓: 有 selection_path() 的用它 (方向盘: 方形 + 两侧扳机), 否则用命中形状。"""
    custom = getattr(item, 'selection_path', None)
    return custom() if callable(custom) else item.shape()


def selection_rect(item) -> QRectF:
    """选中轮廓在 scene 里的矩形 (不含看不见的释放区等)。框选判断 / 整组外框都用它。"""
    return item.mapToScene(selection_path(item)).boundingRect()


def draw_glow(painter, path: QPainterPath, color: QColor):
    """贴着外轮廓向外发光: 发光只画在轮廓外面 (裁掉内部), 轮廓线本身一条主题色实线。"""
    painter.save()
    painter.setRenderHint(painter.RenderHint.Antialiasing)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    outside = QPainterPath()
    outside.addRect(path.boundingRect().adjusted(-HALO_PAD * 2, -HALO_PAD * 2, HALO_PAD * 2, HALO_PAD * 2))
    painter.setClipPath(outside.subtracted(path))
    for width, alpha in _GLOW_STEPS:
        glow = QColor(color)
        glow.setAlpha(alpha)
        painter.setPen(QPen(glow, width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                            Qt.PenJoinStyle.RoundJoin))
        painter.drawPath(path)
    painter.setClipping(False)
    painter.setPen(QPen(color, 2.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    painter.drawPath(path)
    painter.restore()


class GlowOutline(QGraphicsItem):
    """scene 级的发光轮廓 (配置刷的目标高亮、整个轮盘): 给定 scene 坐标的轮廓和颜色。"""

    def __init__(self, z=Z_BOX - 1):
        super().__init__()
        self.setZValue(z)
        self.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
        self.setAcceptHoverEvents(False)
        self._path = QPainterPath()
        self._color = QColor('#3B82F6')

    def set_outline(self, path: QPainterPath, color: QColor):
        self.prepareGeometryChange()
        self._path = QPainterPath(path)
        self._color = QColor(color)
        self.update()

    def boundingRect(self) -> QRectF:
        return self._path.boundingRect().adjusted(-HALO_PAD, -HALO_PAD, HALO_PAD, HALO_PAD)

    def shape(self) -> QPainterPath:
        return QPainterPath()          # never hit-tested

    def paint(self, painter, option, widget=None):
        if not self._path.isEmpty():
            draw_glow(painter, self._path, self._color)


class SelectionHalo(QGraphicsItem):
    """Child of a selected button: drawn around the parent's own shape."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
        self.setAcceptHoverEvents(False)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable, False)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsMovable, False)
        # 按钮透明度 (编辑模式滑块) 不影响发光亮度
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIgnoresParentOpacity, True)

    def boundingRect(self) -> QRectF:
        parent = self.parentItem()
        if parent is None:
            return QRectF()
        return parent.boundingRect().united(selection_path(parent).boundingRect()).adjusted(
            -HALO_PAD, -HALO_PAD, HALO_PAD, HALO_PAD)

    def shape(self) -> QPainterPath:
        return QPainterPath()          # never hit-tested

    def paint(self, painter, option, widget=None):
        parent = self.parentItem()
        if parent is not None:
            draw_glow(painter, selection_path(parent), theme_color(parent))


class SelectionBox(QGraphicsItem):
    """Dashed box around the whole selection with an 「已选 N 个」 badge (2 or more selected)."""

    def __init__(self):
        super().__init__()
        self.setZValue(Z_BOX)
        self.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
        self.setAcceptHoverEvents(False)
        self._rect = QRectF()
        self._count = 0

    def set_rect(self, rect: QRectF, count: int):
        self.prepareGeometryChange()
        self._rect = rect.adjusted(-14, -14, 14, 14)
        self._count = count
        self.update()

    def boundingRect(self) -> QRectF:
        return self._rect.adjusted(-4, -36, 4, 4)

    def shape(self) -> QPainterPath:
        return QPainterPath()

    def paint(self, painter, option, widget=None):
        if self._rect.isNull():
            return
        painter.setRenderHint(painter.RenderHint.Antialiasing)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(0, 0, 0, 160), 3))
        painter.drawRoundedRect(self._rect, 8, 8)
        pen = QPen(QColor(255, 255, 255, 230), 1.5, Qt.PenStyle.DashLine)
        pen.setDashPattern([5, 4])
        painter.setPen(pen)
        painter.drawRoundedRect(self._rect, 8, 8)
        text = t('selection.count', n=self._count)
        font = QFont(get_font())
        font.setPixelSize(13)
        font.setWeight(QFont.Weight.Bold)
        painter.setFont(font)
        w = painter.fontMetrics().horizontalAdvance(text) + 16
        badge = QRectF(self._rect.right() - w, self._rect.top() - 30, w, 24)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(255, 255, 255, 235))
        painter.drawRoundedRect(badge, 6, 6)
        painter.setPen(QColor('#111111'))
        painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, text)


class MarqueeRect(QGraphicsRectItem):
    """The rectangle being dragged out on empty space."""

    def __init__(self):
        super().__init__()
        self.setZValue(Z_BOX + 1)
        self.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
        pen = QPen(QColor(255, 255, 255, 220), 1.5, Qt.PenStyle.DashLine)
        pen.setDashPattern([5, 4])
        self.setPen(pen)
        self.setBrush(QBrush(QColor(255, 255, 255, 38)))


class SelectionVisuals:
    """Keeps halos and the group box in step with the scene's selection."""

    def __init__(self, scene):
        self._scene = scene
        self._box = None
        self._wheel_halo = None
        scene.selectionChanged.connect(self.sync)
        if hasattr(scene, 'selection_moved'):
            scene.selection_moved.connect(self.update_box)

    def _live_buttons(self) -> list:
        """button_items 里还活着、还在本场景里的。删除按钮 / 切换方案时 Qt 会发 selectionChanged,
        那时列表里可能还留着已删的 item —— 碰它就抛异常, PyQt 会直接中止程序。"""
        from PyQt6 import sip
        return [it for it in list(self._scene.button_items)
                if not sip.isdeleted(it) and it.scene() is self._scene]

    def selected_buttons(self) -> list:
        return [it for it in self._live_buttons() if it.isSelected()]

    def sync(self):
        selected = set(self.selected_buttons())
        for item in self._live_buttons():
            halo = getattr(item, '_sel_halo', None)
            if item in selected and halo is None:
                item._sel_halo = SelectionHalo(item)
            elif item not in selected and halo is not None:
                halo.setParentItem(None)
                if halo.scene() is not None:
                    halo.scene().removeItem(halo)
                item._sel_halo = None
        self.update_box()

    def _sync_wheel_halo(self):
        rect = self._scene.wheel_rect() if getattr(self._scene, 'wheel_selected', False) else None
        if rect is None:
            if self._wheel_halo is not None:
                try:
                    self._scene.removeItem(self._wheel_halo)
                except RuntimeError:
                    pass
                self._wheel_halo = None
            return None
        if self._wheel_halo is None:
            self._wheel_halo = GlowOutline()
            self._scene.addItem(self._wheel_halo)
        from core import button_theme
        circle = self._scene.wheel_outline_path() if hasattr(self._scene, 'wheel_outline_path') else None
        if circle is None:
            circle = QPainterPath()
            circle.addEllipse(rect)
        self._wheel_halo.set_outline(circle, QColor(button_theme.keyboard()['border']))
        return circle.boundingRect()

    def update_box(self):
        selected = self.selected_buttons()
        wheel = self._sync_wheel_halo()
        rects = [selection_rect(it) for it in selected] + ([wheel] if wheel is not None else [])
        if len(rects) < 2:
            if self._box is not None:
                try:
                    self._scene.removeItem(self._box)
                except RuntimeError:
                    pass
                self._box = None
            return
        rect = QRectF()
        for r in rects:
            rect = rect.united(r)
        if self._box is None:
            self._box = SelectionBox()
            self._scene.addItem(self._box)
        self._box.set_rect(rect, len(rects))
