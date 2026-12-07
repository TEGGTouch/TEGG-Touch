"""
TEGG Touch 蛋挞 (PyQt6) - wheel_sector_item.py
轮盘扇面 — QPainterPath 绘制环形扇区。
"""

import math

from PyQt6.QtWidgets import QGraphicsObject, QGraphicsItem
from PyQt6.QtCore import Qt, QRectF, QTimer, pyqtSignal, pyqtProperty
from PyQt6.QtGui import QPainter, QPainterPath, QPen, QBrush, QColor, QFont

from core.i18n import get_font
from core import button_theme
from core.constants import WHEEL_GAP_PX, WHEEL_VISUAL_INSET
from models.wheel_model import WheelSectorData
from engine.hover_state_machine import HoverStateMachine
from scene.tooltip_item import build_edit_tooltip


# 状态配色: (fill, border)
_SECTOR_COLORS = {
    'normal':           ("#111111", "#555"),
    'hover':            ("#0284C7", "#026AA2"),
    'active_left':      ("#F59E0B", "#D97706"),
    'active_right':     ("#10B981", "#059669"),
    'active_middle':    ("#A855F7", "#9333EA"),
    'active_wheelup':   ("#EC4899", "#DB2777"),
    'active_wheeldown': ("#F43F5E", "#E11D48"),
    'active_xbutton1':  ("#06B6D4", "#0891B2"),
    'active_xbutton2':  ("#8B5CF6", "#7C3AED"),
}


class WheelSectorItem(QGraphicsObject):
    """轮盘扇面 — QPainterPath 绘制环形扇区

    旧版: 40+ 个三角函数计算多边形点
    新版: QPainterPath arcTo 自动弧线
    """

    # 信号
    doubleClicked = pyqtSignal(object)
    hoverActivated = pyqtSignal(object)
    hoverDeactivated = pyqtSignal(object)
    hoverRepeat = pyqtSignal(object)
    actionTriggered = pyqtSignal(object, str, str)

    def __init__(self, data: WheelSectorData, cx, cy,
                 r_inner, r_outer, start_angle, span_angle):
        super().__init__()
        self.data = data
        self._cx = cx
        self._cy = cy
        self._r_inner = r_inner
        self._r_outer = r_outer
        self._start_angle = start_angle
        self._span_angle = span_angle
        self._visual_state = 'normal'
        self._mode = 'edit'
        self._charge_progress = 0.0

        # 视觉半径（碰撞半径各方向缩进 VISUAL_INSET）
        self._v_inner = r_inner + WHEEL_VISUAL_INSET
        self._v_outer = r_outer - WHEEL_VISUAL_INSET

        # 预计算路径：碰撞路径(hit, 无间隙) + 视觉路径(visual, 有间隙+缩进半径)
        self._hit_path = self._build_sector_path(r_inner, r_outer, gap_px=0)
        self._visual_path = self._build_sector_path(self._v_inner, self._v_outer, gap_px=WHEEL_GAP_PX)

        # 充能路径缓存 (key = (r_in, r_out))
        self._charge_path_cache = {}
        # 文字 QFont 缓存
        self._text_font_cache = None
        self._text_font_name = None

        self.setAcceptHoverEvents(True)
        self.setAcceptedMouseButtons(
            Qt.MouseButton.LeftButton |
            Qt.MouseButton.RightButton |
            Qt.MouseButton.MiddleButton
        )

        # 编辑模式持久化光标（不依赖 hover enter/leave）
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        # 悬停状态机 — 按 hover_mode 选 delay 字段
        _is_toggle = getattr(data, 'hover_mode', 'trigger') == 'toggle'
        _hd = data.hover_toggle_delay if _is_toggle else data.hover_delay
        _rd = (getattr(data, 'hover_toggle_release_delay', 0) if _is_toggle
               else data.hover_release_delay)
        _ri = (getattr(data, 'hover_toggle_repeat_interval', 0) if _is_toggle
               else getattr(data, 'hover_repeat_interval', 0))
        self._hover_sm = HoverStateMachine(
            _hd, _rd, mode=getattr(data, 'hover_mode', 'trigger'),
            repeat_interval_ms=_ri)
        self._hover_sm.setParent(self)
        self._hover_sm.activated.connect(self._on_hover_activated)
        self._hover_sm.deactivated.connect(self._on_hover_deactivated)
        self._hover_sm.repeat.connect(self._on_hover_repeat)
        self._hover_sm.charge_progress.connect(self._on_charge_progress)
        self._hover_sm.release_progress.connect(self._on_release_progress)

    @staticmethod
    def _half_gap_angle(radius, gap_px):
        """将像素间隔转换为该半径处的角度偏移"""
        if radius <= 0 or gap_px <= 0:
            return 0
        return math.degrees(math.atan2(gap_px / 2, radius))

    def _build_sector_path(self, r_inner, r_outer, gap_px=0) -> QPainterPath:
        """构建环形扇区路径

        Args:
            r_inner: 内圆半径
            r_outer: 外圆半径
            gap_px: 扇面间视觉间距(像素), 0=无间隙(碰撞路径)
        """
        gap_outer = self._half_gap_angle(r_outer, gap_px)
        gap_inner = self._half_gap_angle(r_inner, gap_px)

        outer_start = self._start_angle + gap_outer
        outer_span = self._span_angle - 2 * gap_outer
        inner_start = self._start_angle + gap_inner
        inner_span = self._span_angle - 2 * gap_inner

        outer_rect = QRectF(
            self._cx - r_outer, self._cy - r_outer,
            r_outer * 2, r_outer * 2)
        inner_rect = QRectF(
            self._cx - r_inner, self._cy - r_inner,
            r_inner * 2, r_inner * 2)

        # 外弧
        path = QPainterPath()
        path.arcMoveTo(outer_rect, outer_start)
        path.arcTo(outer_rect, outer_start, outer_span)

        # 连接到内弧终点
        inner_end_angle = math.radians(inner_start + inner_span)
        ix = self._cx + r_inner * math.cos(inner_end_angle)
        iy = self._cy - r_inner * math.sin(inner_end_angle)
        path.lineTo(ix, iy)

        # 内弧（反向）
        path.arcTo(inner_rect, inner_start + inner_span, -inner_span)

        path.closeSubpath()
        return path

    def _build_charge_path(self, r_in, r_out) -> QPainterPath:
        """构建充能层扇区路径 — 从 r_in 到 r_out 的环形扇区（视觉间隙）"""
        gap_outer = self._half_gap_angle(r_out, WHEEL_GAP_PX)
        gap_inner = self._half_gap_angle(r_in, WHEEL_GAP_PX)

        outer_start = self._start_angle + gap_outer
        outer_span = self._span_angle - 2 * gap_outer
        inner_start = self._start_angle + gap_inner
        inner_span = self._span_angle - 2 * gap_inner

        outer_rect = QRectF(
            self._cx - r_out, self._cy - r_out,
            r_out * 2, r_out * 2)
        inner_rect = QRectF(
            self._cx - r_in, self._cy - r_in,
            r_in * 2, r_in * 2)

        path = QPainterPath()
        path.arcMoveTo(outer_rect, outer_start)
        path.arcTo(outer_rect, outer_start, outer_span)

        inner_end_angle = math.radians(inner_start + inner_span)
        ix = self._cx + r_in * math.cos(inner_end_angle)
        iy = self._cy - r_in * math.sin(inner_end_angle)
        path.lineTo(ix, iy)

        path.arcTo(inner_rect, inner_start + inner_span, -inner_span)
        path.closeSubpath()
        return path

    def boundingRect(self) -> QRectF:
        return self._hit_path.boundingRect().adjusted(-2, -2, 2, 2)

    def selection_path(self) -> QPainterPath:
        """选中 / 配置刷发光用: 实际画出来的形状 (比命中区域缩进 VISUAL_INSET, 扇区之间有缝)。"""
        return self._visual_path

    def shape(self) -> QPainterPath:
        """精确碰撞检测 — 使用碰撞路径（无间隙，比视觉区域大 VISUAL_INSET）"""
        return self._hit_path

    def paint(self, painter: QPainter, option, widget=None):
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        if self._visual_state == 'normal':
            # 中心轮盘 normal 跟「按键」组同配色 (用户可调); active 走反馈色
            fam = button_theme.keyboard()
            fill_str, border_str = fam['fill'], fam['border']
        else:
            fill_str, border_str = _SECTOR_COLORS.get(
                self._visual_state, _SECTOR_COLORS['normal'])

        painter.setPen(QPen(QColor(border_str), 2))
        painter.setBrush(QBrush(QColor(fill_str)))
        painter.drawPath(self._visual_path)

        # 充能进度 — 径向扩展（在视觉区域内从内圆向外圆扩展）
        if self._charge_progress > 0.01:
            charge_r = self._v_inner + (self._v_outer - self._v_inner) * self._charge_progress
            r_in = self._v_inner + 2
            r_out = max(self._v_inner + 3, charge_r - 2)
            cache_key = (round(r_in, 1), round(r_out, 1))
            charge_path = self._charge_path_cache.get(cache_key)
            if charge_path is None:
                charge_path = self._build_charge_path(r_in, r_out)
                self._charge_path_cache[cache_key] = charge_path
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QBrush(QColor("#0284C7")))
            painter.drawPath(charge_path)

        # 扇面文字（沿半径方向居中 — 基于视觉半径）
        mid_angle_deg = self._start_angle + self._span_angle / 2
        mid_angle = math.radians(mid_angle_deg)
        mid_r = (self._v_inner + self._v_outer) / 2
        tx = self._cx + mid_r * math.cos(mid_angle)
        ty = self._cy - mid_r * math.sin(mid_angle)

        font_name = get_font()
        if font_name != self._text_font_name:
            self._text_font_name = font_name
            self._text_font_cache = QFont(font_name, 10, QFont.Weight.Bold)
        painter.setFont(self._text_font_cache)
        painter.setPen(QColor(button_theme.keyboard()['text']))
        # 中文名沿用前 4 字; 英文名按宽度省略, 避免把单词截成半截
        name = self.data.name
        if name.isascii():
            name = painter.fontMetrics().elidedText(name, Qt.TextElideMode.ElideRight, 64)
        else:
            name = name[:4]
        text_rect = QRectF(tx - 32, ty - 12, 64, 24)
        painter.drawText(text_rect, Qt.AlignmentFlag.AlignCenter, name)

    # ── 充能进度属性 ──

    @pyqtProperty(float)
    def chargeProgress(self):
        return self._charge_progress

    @chargeProgress.setter
    def chargeProgress(self, val):
        self._charge_progress = val
        self.update()

    # ── 状态 ──

    def set_visual_state(self, state: str):
        if self._visual_state != state:
            self._visual_state = state
            self.update()

    def set_mode(self, mode: str):
        self._mode = mode
        # 编辑模式持久化手型光标
        if mode == 'edit':
            self.setCursor(Qt.CursorShape.PointingHandCursor)
        else:
            self.unsetCursor()
        self._hover_sm.reset()
        self._visual_state = 'normal'
        self._charge_progress = 0.0
        self.update()

    # ── 鼠标事件 ──

    def mousePressEvent(self, event):
        if self._mode == 'run':
            btn = event.button()
            if btn == Qt.MouseButton.LeftButton and self.data.lclick:
                self.actionTriggered.emit(self.data, self.data.lclick, 'p')
                self.set_visual_state('active_left')
            elif btn == Qt.MouseButton.RightButton and self.data.rclick:
                self.actionTriggered.emit(self.data, self.data.rclick, 'p')
                self.set_visual_state('active_right')
            elif btn == Qt.MouseButton.MiddleButton and self.data.mclick:
                self.actionTriggered.emit(self.data, self.data.mclick, 'p')
                self.set_visual_state('active_middle')
            event.accept()
        else:
            # 编辑模式: 左键拖动 → 整盘移动 (委托 scene 整组移动)
            if (event.button() == Qt.MouseButton.LeftButton
                    and self.scene() is not None):
                self.scene().begin_wheel_drag(event.scenePos())
                event.accept()
            else:
                super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if (self._mode == 'edit' and self.scene() is not None
                and getattr(self.scene(), '_wheel_drag_anchor', None) is not None):
            self.scene().update_wheel_drag(event.scenePos())
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self._mode == 'run':
            key_map = {
                Qt.MouseButton.LeftButton: self.data.lclick,
                Qt.MouseButton.RightButton: self.data.rclick,
                Qt.MouseButton.MiddleButton: self.data.mclick,
            }
            key = key_map.get(event.button(), '')
            if key:
                self.actionTriggered.emit(self.data, key, 'r')
            self.set_visual_state('hover' if self._hover_sm.is_active else 'normal')
            event.accept()
        else:
            if self.scene() is not None:
                self.scene().end_wheel_drag()
            event.accept()

    def mouseDoubleClickEvent(self, event):
        """双击 → 打开编辑弹窗"""
        if self._mode == 'edit':
            self.doubleClicked.emit(self)

    # ── Hover 事件 ──

    # 运行模式的 hover 状态机只由 RunController._poll_hover_and_click 驱动,
    # 不在 Qt 事件里碰 —— 原因见 touch_button_item.hoverEnterEvent 上方注释
    # (过期的 hoverLeaveEvent 会把轮询刚起的充能打回 IDLE, 悬浮就不触发了)。
    def hoverEnterEvent(self, event):
        if self._mode == 'edit':
            scene = self.scene()
            if scene:
                scene.show_tooltip(build_edit_tooltip(self.data), event.scenePos())
        super().hoverEnterEvent(event)

    def hoverMoveEvent(self, event):
        if self._mode == 'edit':
            scene = self.scene()
            if scene:
                scene.move_tooltip(event.scenePos())
        super().hoverMoveEvent(event)

    def hoverLeaveEvent(self, event):
        if self._mode == 'edit':
            scene = self.scene()
            if scene:
                scene.hide_tooltip()
        super().hoverLeaveEvent(event)

    # ── 滚轮 ──

    def on_wheel(self, direction):
        key = self.data.wheelup if direction == 'up' else self.data.wheeldown
        if key:
            self.actionTriggered.emit(self.data, key, 'c')
            state = 'active_wheelup' if direction == 'up' else 'active_wheeldown'
            self.set_visual_state(state)
            from PyQt6 import sip
            QTimer.singleShot(150, lambda: self.set_visual_state(
                'hover' if self._hover_sm.is_active else 'normal') if not sip.isdeleted(self) else None)

    # ── 状态机回调 ──

    def _on_hover_activated(self):
        self.hoverActivated.emit(self.data)
        self._charge_progress = 0.0  # 充能完成，清除进度条
        self.set_visual_state('hover')

    def _on_hover_deactivated(self):
        self.hoverDeactivated.emit(self.data)
        self._charge_progress = 0.0  # 释放完成，清除进度条
        self.set_visual_state('normal')

    def _on_hover_repeat(self):
        self.hoverRepeat.emit(self.data)

    def _on_charge_progress(self, progress):
        """充能进度回调 — 径向从内向外扩展 (0→1)"""
        self._charge_progress = progress
        self.update()

    def _on_release_progress(self, progress):
        """释放倒计时进度回调 — 径向从外向内收缩 (1→0)"""
        self._charge_progress = progress
        self.update()
