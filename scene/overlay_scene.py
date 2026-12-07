"""
TEGG Touch 蛋挞 (PyQt6) - overlay_scene.py
主场景 — 管理所有 QGraphicsItem。
"""

from PyQt6.QtWidgets import QGraphicsScene
from PyQt6.QtGui import QPen, QColor, QPainter
from PyQt6.QtCore import QRectF, pyqtSignal

from PyQt6.QtWidgets import QGraphicsObject, QGraphicsItem
from PyQt6.QtCore import QRectF, Qt as _Qt
from PyQt6.QtGui import (QPainter as _QPainter, QColor as _QColor,
                         QFont as _QFont, QPen as _QPen,
                         QPainterPath as _QPainterPath)

from core.constants import (
    DEFAULT_GRID_SIZE, BTN_TYPE_WHEEL_SECTOR, BTN_TYPE_WHEEL_RING,
    BTN_TYPE_WHEEL_INNER_RING, BTN_TYPE_CENTER_BAND,
    WHEEL_INNER_RADIUS, WHEEL_OUTER_RADIUS,
    WHEEL_INNER_RADIUS_LARGE, WHEEL_OUTER_RADIUS_LARGE,
    WHEEL_RING_INNER, WHEEL_RING_OUTER,
    WHEEL_TRIPLE_INNER_RING_INNER, WHEEL_TRIPLE_INNER_RING_OUTER,
    WHEEL_TRIPLE_OUTER_RING_INNER, WHEEL_TRIPLE_OUTER_RING_OUTER,
    WHEEL_TRIPLE_SECTOR_INNER, WHEEL_TRIPLE_SECTOR_OUTER,
    WHEEL_DUAL_CENTER_RING_INNER, WHEEL_DUAL_CENTER_RING_OUTER,
    WHEEL_DUAL_INNER_SECTOR_INNER, WHEEL_DUAL_INNER_SECTOR_OUTER,
    WHEEL_DUAL_OUTER_SECTOR_INNER, WHEEL_DUAL_OUTER_SECTOR_OUTER,
    WHEEL_SECTOR_COUNT, WHEEL_MAX_OFFSET, WHEEL_RESIZE_BTN_SIZE,
)
from core.i18n import t


# ── 图标字体检测 (与 edit_toolbar 共用逻辑) ──
_ICON_FONT_NAME = None

def _detect_icon_font():
    global _ICON_FONT_NAME
    if _ICON_FONT_NAME is not None:
        return _ICON_FONT_NAME
    from PyQt6.QtGui import QFontDatabase
    families = QFontDatabase.families()
    if "Segoe Fluent Icons" in families:
        _ICON_FONT_NAME = "Segoe Fluent Icons"
    elif "Segoe MDL2 Assets" in families:
        _ICON_FONT_NAME = "Segoe MDL2 Assets"
    else:
        _ICON_FONT_NAME = ""
    return _ICON_FONT_NAME

# 轮盘样式按钮
_ICON_SETTINGS = "\uE713"   # Settings 齿轮
_STYLE_BTN_SIZE = 30
_STYLE_BTN_COLOR = "#F43F5E"      # 玫瑰红
_STYLE_BTN_HOVER = "#FB7185"      # 玫瑰红 lighter
# 轮盘编辑控件仅高于轮盘内容(5~10)，随轮盘位于普通按钮(15)下方。
_WHEEL_CONTROLS_Z = 11


class _WheelStyleBtn(QGraphicsObject):
    """轮盘样式管理按钮 — 玫瑰红圆角矩形 + 齿轮 icon"""

    def __init__(self, callback, parent=None):
        super().__init__(parent)
        self._callback = callback
        self._hover = False
        self.setAcceptHoverEvents(True)
        self.setCursor(_Qt.CursorShape.PointingHandCursor)
        self.setZValue(_WHEEL_CONTROLS_Z)

    def boundingRect(self):
        return QRectF(0, 0, _STYLE_BTN_SIZE, _STYLE_BTN_SIZE)

    def paint(self, painter: _QPainter, option, widget=None):
        painter.setRenderHint(_QPainter.RenderHint.Antialiasing)
        bg = _QColor(_STYLE_BTN_HOVER) if self._hover else _QColor(_STYLE_BTN_COLOR)
        painter.setPen(_Qt.PenStyle.NoPen)
        painter.setBrush(bg)
        painter.drawRoundedRect(self.boundingRect(), 6, 6)

        ifont = _detect_icon_font()
        if ifont:
            font = _QFont(ifont, 10)
            icon_text = _ICON_SETTINGS
        else:
            from core.i18n import get_font as _gf
            font = _QFont(_gf(), 10, _QFont.Weight.Bold)
            icon_text = "\u2699"
        # 字体的行高与左右留白不等于图形边界，按齿轮轮廓视觉居中。
        icon_path = _QPainterPath()
        icon_path.addText(0, 0, font, icon_text)
        painter.save()
        painter.translate(self.boundingRect().center() - icon_path.boundingRect().center())
        painter.fillPath(icon_path, _QColor("#FFFFFF"))
        painter.restore()

    def hoverEnterEvent(self, event):
        self._hover = True
        self.update()
        scene = self.scene()
        if scene and hasattr(scene, 'show_tooltip'):
            tip = getattr(self, '_tooltip_text', '')
            if tip:
                scene.show_tooltip(tip, event.scenePos())

    def hoverLeaveEvent(self, event):
        self._hover = False
        self.update()
        scene = self.scene()
        if scene and hasattr(scene, 'hide_tooltip'):
            scene.hide_tooltip()

    def mousePressEvent(self, event):
        if event.button() == _Qt.MouseButton.LeftButton:
            self._callback()
            event.accept()


# 轮盘缩放按钮
_RESIZE_BTN_COLOR = "#555555"     # 灰色（与普通按钮拖动手柄一致）
_RESIZE_BTN_HOVER = "#777777"
_ICON_RESIZE = "\uE740"          # ResizeMouseSmall 对角双箭头


class _WheelResizeBtn(QGraphicsObject):
    """轮盘缩放拖拽按钮 — 灰色圆角矩形 + 缩放 icon，拖拽改变轮盘半径"""

    def __init__(self, scene_ref, parent=None):
        super().__init__(parent)
        self._scene_ref = scene_ref
        self._hover = False
        self._dragging = False
        self._drag_start_x = 0
        self._drag_start_y = 0
        self._drag_start_offset = 0
        self.setAcceptHoverEvents(True)
        self.setCursor(_Qt.CursorShape.SizeFDiagCursor)
        self.setZValue(_WHEEL_CONTROLS_Z)

    def boundingRect(self):
        s = WHEEL_RESIZE_BTN_SIZE
        return QRectF(0, 0, s, s)

    def paint(self, painter: _QPainter, option, widget=None):
        painter.setRenderHint(_QPainter.RenderHint.Antialiasing)
        bg = _QColor(_RESIZE_BTN_HOVER) if self._hover else _QColor(_RESIZE_BTN_COLOR)
        painter.setPen(_Qt.PenStyle.NoPen)
        painter.setBrush(bg)
        s = WHEEL_RESIZE_BTN_SIZE
        painter.drawRoundedRect(QRectF(0, 0, s, s), 6, 6)

        ifont = _detect_icon_font()
        if ifont:
            painter.save()
            painter.translate(s, 0)
            painter.scale(-1, 1)  # 水平镜像翻转
            painter.setPen(_QColor("#FFFFFF"))
            painter.setFont(_QFont(ifont, 10))
            painter.drawText(QRectF(0, 0, s, s), _Qt.AlignmentFlag.AlignCenter, _ICON_RESIZE)
            painter.restore()
        else:
            from core.i18n import get_font as _gf
            painter.setPen(_QColor("#FFFFFF"))
            painter.setFont(_QFont(_gf(), 10, _QFont.Weight.Bold))
            painter.drawText(self.boundingRect(), _Qt.AlignmentFlag.AlignCenter, "\u2922")

    def hoverEnterEvent(self, event):
        self._hover = True
        self.update()

    def hoverLeaveEvent(self, event):
        self._hover = False
        self.update()

    def mousePressEvent(self, event):
        if event.button() == _Qt.MouseButton.LeftButton:
            self._dragging = True
            # 锚定抓取点 — 后续按位移增量缩放, 1:1 跟手、无死区
            p = event.scenePos()
            self._drag_start_x = p.x()
            self._drag_start_y = p.y()
            self._drag_start_offset = self._scene_ref._wheel_offset
            event.accept()

    def mouseMoveEvent(self, event):
        if not self._dragging:
            return
        scene = self._scene_ref
        p = event.scenePos()
        # 抓取点起算的位移增量 (按钮在右下角, 取较大单轴位移)
        delta = max(p.x() - self._drag_start_x, p.y() - self._drag_start_y)
        new_offset = int(max(0, min(WHEEL_MAX_OFFSET,
                                    self._drag_start_offset + delta)))
        if new_offset != scene._wheel_offset:
            scene.set_wheel_offset(new_offset)
        event.accept()

    def mouseReleaseEvent(self, event):
        self._dragging = False
        event.accept()


class _WheelDragDisk(QGraphicsObject):
    """编辑模式整盘拖动盘 — 覆盖整圆(含圆心空洞)，把拖动委托给 scene。

    Z 值压在所有按钮/扇面/环之下 (-1)，命中优先级最低；只有落在圆心空洞等
    无任何按钮处时才接到事件触发整盘拖动。仅编辑模式可见 (运行模式隐藏，
    圆心透传到底层程序)。
    """

    def __init__(self, scene_ref, parent=None):
        super().__init__(parent)
        self._scene_ref = scene_ref
        self._r = 0.0
        self.setZValue(-1)
        self.setAcceptedMouseButtons(_Qt.MouseButton.LeftButton)

    def set_radius(self, r):
        if r != self._r:
            self.prepareGeometryChange()
            self._r = r
            self.update()

    def boundingRect(self):
        return QRectF(-self._r, -self._r, self._r * 2, self._r * 2)

    def shape(self):
        path = _QPainterPath()
        path.addEllipse(self.boundingRect())
        return path

    def paint(self, painter, option, widget=None):
        pass  # 完全透明 — 仅作命中区域

    def mousePressEvent(self, event):
        if event.button() == _Qt.MouseButton.LeftButton and self._scene_ref:
            self._scene_ref.begin_wheel_drag(event.scenePos())
            event.accept()

    def mouseMoveEvent(self, event):
        if self._scene_ref:
            self._scene_ref.update_wheel_drag(event.scenePos())
            event.accept()

    def mouseReleaseEvent(self, event):
        if self._scene_ref:
            self._scene_ref.end_wheel_drag()
            event.accept()


class _AutoCenterBar(QGraphicsObject):
    """自动回中倒计时进度条 — 跟随光标位置 (匹配原版 50×6px 绿色条)"""

    BAR_W = 50
    BAR_H = 6

    def __init__(self):
        super().__init__()
        self._progress = 0.0
        self.setVisible(False)
        self.setZValue(100)

    def boundingRect(self):
        return QRectF(0, 0, self.BAR_W, self.BAR_H)

    def shape(self):
        from PyQt6.QtGui import QPainterPath
        return QPainterPath()  # 鼠标透明

    def paint(self, painter: _QPainter, option, widget=None):
        painter.setRenderHint(_QPainter.RenderHint.Antialiasing)
        # 灰色底
        painter.setPen(_Qt.PenStyle.NoPen)
        painter.setBrush(_QColor("#1A1A1A"))
        painter.drawRect(0, 0, self.BAR_W, self.BAR_H)
        # 绿色填充
        fill_w = int(self.BAR_W * self._progress)
        if fill_w > 0:
            painter.setBrush(_QColor("#176F2C"))
            painter.drawRect(0, 0, fill_w, self.BAR_H)

    def update_progress(self, progress, x, y):
        if progress < 0:
            self.setVisible(False)
            return
        self._progress = progress
        self.setPos(x, y)
        self.setVisible(True)
        self.update()


class OverlayScene(QGraphicsScene):
    """主场景 — 管理所有 QGraphicsItem"""

    # 信号
    button_double_clicked = pyqtSignal(object)  # TouchButtonItem
    toast_requested = pyqtSignal(str)           # toast 文字
    wheel_rebuilt = pyqtSignal()                # 轮盘重建完成（需要重新设置透明度等）
    selection_moved = pyqtSignal()              # 整盘拖动时轮盘 / 选中按钮位置变了 (选中外框要跟着走)

    def __init__(self):
        super().__init__()
        self.mode = 'edit'  # 'edit' | 'run'
        self.grid_size = DEFAULT_GRID_SIZE
        self.button_items = []
        self.wheel_items = []
        self.outer_wheel_items = []  # 外八向扇面（dual 模式）
        self.ring_item = None
        self.inner_ring_item = None
        # ring 切分模式 (mode != 'whole') 时, 中心环/中二环各自创建 N 个 sector item
        self.center_ring_sector_items = []
        self.inner_ring_sector_items = []
        self._config = {}           # 保存完整配置引用
        self._wheel_visible = False
        self._wheel_mode = 'small'  # 'small' | 'large' | 'double' | 'dual'
        self._wheel_enlarged = False  # 向后兼容
        self._wheel_center_ring_visible = True
        self._wheel_middle_ring_visible = True
        self._wheel_offset = 0          # 轮盘缩放偏移 (px)
        # 轮盘整体位置偏移 (相对屏幕中心, px) — 几何仍烘焙在屏幕中心,
        # 位移统一靠 setPos(_wheel_x,_wheel_y) 施加到所有轮盘 item
        self._wheel_x = 0
        self._wheel_y = 0
        # 整盘拖动状态 (编辑模式; item 转发 scenePos, scene 整组移动)
        self._wheel_drag_anchor = None   # 按下时的 scenePos
        self._wheel_drag_base = (0, 0)   # 按下时的 (_wheel_x,_wheel_y)
        self._wheel_dragged = False      # 本次是否真的拖动过 (决定要不要 save)
        self._wheel_style_btn = None
        self._wheel_resize_btn = None
        self._wheel_drag_disk = None     # 编辑模式整盘拖动盘 (覆盖圆心空洞)
        # 框选 / 多选: 轮盘作为一个整体参与 (它不走 Qt 的选中, 自己记一个开关)
        self.wheel_selected = False
        self._wheel_group = []           # 整盘拖动时跟着走的选中按钮 [(item, 按下时 pos)]

        # 场景内自定义 Tooltip（替代 Qt 原生 setToolTip）
        from scene.tooltip_item import TooltipItem
        self._tooltip = TooltipItem()
        self.addItem(self._tooltip)

        # 自动回中倒计时进度条
        self._ac_bar = _AutoCenterBar()
        self.addItem(self._ac_bar)

    def get_config(self) -> dict:
        """公开访问当前配置引用（替代直接访问 _config）"""
        return self._config

    def list_recenter_targets(self) -> list:
        """当前布局里可回中的目标 [{key,label}]: 屏幕中心 + (中心环) + (方向盘) + 各摇杆。"""
        from scene.gp_stick_item import GpStickItem, stick_display_name
        from scene.gp_wheel_item import GpWheelItem
        targets = [{'key': 'screen', 'label': t('recenter.screen')}]
        # 回中目标 = 中心轮盘几何中心 (任何环模式都成立, 只要轮盘可见且有扇面)
        if self._wheel_visible and self.wheel_items:
            targets.append({'key': 'center_ring', 'label': t('recenter.center_ring')})
        if any(isinstance(it, GpWheelItem) for it in self.button_items):
            targets.append({'key': 'wheel', 'label': t('recenter.wheel')})
        for it in self.button_items:
            if isinstance(it, GpStickItem):
                targets.append({'key': 'stick:' + (it.data.name or ''),
                                'label': stick_display_name(it.data)})
        return targets

    # ── 背景绘制 ──

    def drawBackground(self, painter: QPainter, rect: QRectF):
        """编辑模式下绘制网格背景 — 自动调用，无需手动管理

        使用传入的 expose `rect` (视口映射到场景的可见区域) 而非 sceneRect 作为
        绘制边界, 这样缩放 <100% (场景比视口小) 或 >100% (场景比视口大) 时,
        遮罩与网格都能正确覆盖到视口可见范围。
        """
        super().drawBackground(painter, rect)

        if self.mode != 'edit':
            return

        # 20% 黑色遮罩 — 覆盖整个可见视口区域
        painter.fillRect(rect, QColor(0, 0, 0, 50))

        import math
        scene_rect = self.sceneRect()
        cx = scene_rect.width() / 2
        cy = scene_rect.height() / 2
        gs = self.grid_size

        left = rect.left()
        right = rect.right()
        top = rect.top()
        bottom = rect.bottom()

        # 普通网格线 — 以中心为基准 (cx + k*gs), 覆盖整个 rect
        pen = QPen(QColor("#2A2A2A"), 1)
        painter.setPen(pen)

        k0 = math.floor((left - cx) / gs)
        x = cx + k0 * gs
        while x <= right:
            painter.drawLine(int(x), int(top), int(x), int(bottom))
            x += gs

        k0 = math.floor((top - cy) / gs)
        y = cy + k0 * gs
        while y <= bottom:
            painter.drawLine(int(left), int(y), int(right), int(y))
            y += gs

        # 中心十字线（稍亮）
        center_pen = QPen(QColor("#444444"), 2)
        painter.setPen(center_pen)
        painter.drawLine(int(cx), int(top), int(cx), int(bottom))
        painter.drawLine(int(left), int(cy), int(right), int(cy))

    # ── 配置加载/保存 ──

    profile_name = None          # 当前方案名, overlay_window 在 load_from_config 前设置

    def _switches_for_profile(self, config: dict) -> list:
        """本方案显示的方案切换按钮: 目标方案 + 放它的方案; 位置大小用本方案存的, 没有就用上次的。
        旧版共享按钮没有 home_profile: 记成当前方案 (它原本就出现在这里)。"""
        from core.profile_switch import GEOMETRY, load_switch_buttons, save_switch_buttons, visible_in
        shared = load_switch_buttons()
        if self.profile_name is not None and any(not b.get('home_profile') for b in shared):
            for b in shared:
                b.setdefault('home_profile', '')
                if not b['home_profile']:
                    b['home_profile'] = self.profile_name
            save_switch_buttons(shared)
        layouts = config.get('switch_layouts') or {}
        out = []
        for b in shared:
            if not visible_in(b, self.profile_name):
                continue
            geo = layouts.get(b.get('switch_id')) or {}
            out.append(dict(b, **{k: geo[k] for k in GEOMETRY if k in geo}))
        return out

    def load_from_config(self, config: dict):
        """从配置数据创建所有 Item — 替代旧版 redraw_all()

        x/y/w/h 存储的是像素坐标（以屏幕中心为原点）。
        grid_size 由 overlay_window 在调用本方法之前通过
        self.grid_size = saved_grid 直接赋值恢复。
        """
        from models.button_model import ButtonData
        from scene.touch_button_item import TouchButtonItem

        self._config = config
        buttons = config.get('buttons', [])
        buttons = [b for b in buttons if b.get('type') != 'profile_switch'] + self._switches_for_profile(config)
        offset_x = self.sceneRect().width() / 2
        offset_y = self.sceneRect().height() / 2

        from core.constants import BTN_TYPE_GP_STICK, BTN_TYPE_GP_WHEEL
        from models.gamepad_model import GamepadStickData, GamepadWheelData
        from scene.gp_stick_item import GpStickItem
        from scene.gp_wheel_item import GpWheelItem

        for btn_dict in buttons:
            if btn_dict.get('deleted'):
                continue
            # 跳过轮盘扇区和中心圆环（由 load_wheel 处理）
            btn_type = btn_dict.get('type', 'normal')
            if btn_type in (BTN_TYPE_WHEEL_SECTOR, BTN_TYPE_WHEEL_RING, BTN_TYPE_WHEEL_INNER_RING):
                continue

            # 手柄摇杆 (圆形 item)
            if btn_type == BTN_TYPE_GP_STICK:
                data = GamepadStickData.from_dict(btn_dict)
                item = GpStickItem(data, offset_x, offset_y)
                item.doubleClicked.connect(self._on_button_double_clicked)
                self.addItem(item)
                self.button_items.append(item)
                continue

            # 方向盘 (4×2 复合 item, 单例)
            if btn_type == BTN_TYPE_GP_WHEEL:
                data = GamepadWheelData.from_dict(btn_dict)
                item = GpWheelItem(data, offset_x, offset_y)
                item.doubleClicked.connect(self._on_button_double_clicked)
                self.addItem(item)
                self.button_items.append(item)
                continue

            data = ButtonData.from_dict(btn_dict)
            item = TouchButtonItem(data, offset_x, offset_y)
            item.doubleClicked.connect(self._on_button_double_clicked)
            self.addItem(item)
            self.button_items.append(item)

        # 加载轮盘
        self._wheel_visible = config.get('wheel_visible', False)
        # wheel_mode: 优先读取新字段，向后兼容旧 wheel_enlarged
        self._wheel_mode = config.get('wheel_mode', None)
        if self._wheel_mode is None:
            self._wheel_mode = 'large' if config.get('wheel_enlarged', False) else 'small'
        # 兼容旧 'triple' → 'double'
        if self._wheel_mode == 'triple':
            self._wheel_mode = 'double'
        self._wheel_enlarged = (self._wheel_mode in ('large', 'double'))
        self._wheel_center_ring_visible = config.get('wheel_center_ring_visible', True)
        self._wheel_middle_ring_visible = config.get('wheel_middle_ring_visible', True)
        self._wheel_offset = int(config.get('wheel_offset', 0))
        self._wheel_x = int(config.get('wheel_x', 0))
        self._wheel_y = int(config.get('wheel_y', 0))
        self._load_wheel(config)
        self._update_wheel_controls()

    def _load_wheel(self, config: dict):
        """从配置加载轮盘扇面和中心圆环"""
        from models.wheel_model import WheelSectorData, WheelRingData
        from scene.wheel_sector_item import WheelSectorItem
        from scene.wheel_ring_item import WheelRingItem

        sectors = config.get('wheel_sectors', [])
        if not sectors:
            return

        cx = self.sceneRect().width() / 2
        cy = self.sceneRect().height() / 2

        # 根据模式选择半径 + 应用缩放偏移
        ofs = self._wheel_offset
        if self._wheel_mode == 'dual':
            r_inner = WHEEL_DUAL_INNER_SECTOR_INNER + ofs
            r_outer = WHEEL_DUAL_INNER_SECTOR_OUTER + ofs
        elif self._wheel_mode == 'double':
            r_inner = WHEEL_TRIPLE_SECTOR_INNER + ofs
            r_outer = WHEEL_TRIPLE_SECTOR_OUTER + ofs
        elif self._wheel_mode == 'large':
            r_inner = WHEEL_INNER_RADIUS_LARGE + ofs
            r_outer = WHEEL_OUTER_RADIUS_LARGE + ofs
        else:
            r_inner = WHEEL_INNER_RADIUS + ofs
            r_outer = WHEEL_OUTER_RADIUS + ofs

        # 扇面角度：360° / 扇面数
        sector_count = len(sectors)
        span = 360.0 / sector_count

        for sec_dict in sectors:
            data = WheelSectorData.from_dict(sec_dict)
            # 从配置的 center_angle 计算 start_angle
            # Qt 角度: 0°=右, 逆时针; config angle 也是同样的约定
            center_angle = data.angle
            start_angle = center_angle - span / 2

            item = WheelSectorItem(data, cx, cy, r_inner, r_outer,
                                   start_angle, span)
            item.doubleClicked.connect(self._on_button_double_clicked)
            item.setZValue(5)
            item.setVisible(self._wheel_visible)
            self.addItem(item)
            self.wheel_items.append(item)

        # 中心圆环 / 中二环 — 支持 5 种 mode (whole/half_h/half_v/quad/octa)
        # large 模式:   中心环 = wheel_center_ring (大单环)
        # dual 模式:    中心环 = wheel_center_ring (双轮盘的中心)
        # double 模式:  中二环 = wheel_inner_ring  +  中心环 = wheel_center_ring
        if self._wheel_mode == 'double':
            # ── 中二环 (ring_item / inner_ring_sector_items) ──
            self._create_ring_by_mode(
                config, 'wheel_inner_ring',
                WHEEL_TRIPLE_OUTER_RING_INNER + ofs,
                WHEEL_TRIPLE_OUTER_RING_OUTER + ofs,
                cx, cy, is_inner=False,
                visible=self._wheel_visible and self._wheel_middle_ring_visible)

            # ── 中心环 (inner_ring_item / center_ring_sector_items) ──
            self._create_ring_by_mode(
                config, 'wheel_center_ring',
                WHEEL_TRIPLE_INNER_RING_INNER + ofs,
                WHEEL_TRIPLE_INNER_RING_OUTER + ofs,
                cx, cy, is_inner=True,
                visible=self._wheel_visible and self._wheel_center_ring_visible)

        elif self._wheel_mode == 'dual':
            # ── 外八向扇面 ──
            from core.constants import default_wheel_outer_sectors
            outer_sectors = config.get('wheel_outer_sectors', None)
            if not outer_sectors:
                outer_sectors = default_wheel_outer_sectors()
                config['wheel_outer_sectors'] = outer_sectors
            o_r_inner = WHEEL_DUAL_OUTER_SECTOR_INNER + ofs
            o_r_outer = WHEEL_DUAL_OUTER_SECTOR_OUTER + ofs
            o_count = len(outer_sectors)
            o_span = 360.0 / o_count
            for sec_dict in outer_sectors:
                data = WheelSectorData.from_dict(sec_dict)
                start_angle = data.angle - o_span / 2
                item = WheelSectorItem(data, cx, cy, o_r_inner, o_r_outer,
                                       start_angle, o_span)
                item.doubleClicked.connect(self._on_button_double_clicked)
                item.setZValue(5)
                item.setVisible(self._wheel_visible)
                self.addItem(item)
                self.outer_wheel_items.append(item)

            # ── 中心环 ──
            self._create_ring_by_mode(
                config, 'wheel_center_ring',
                WHEEL_DUAL_CENTER_RING_INNER + ofs,
                WHEEL_DUAL_CENTER_RING_OUTER + ofs,
                cx, cy, is_inner=False,
                visible=self._wheel_visible and self._wheel_center_ring_visible)

        elif self._wheel_mode == 'large':
            # ── 中心环 ──
            self._create_ring_by_mode(
                config, 'wheel_center_ring',
                WHEEL_RING_INNER + ofs, WHEEL_RING_OUTER + ofs,
                cx, cy, is_inner=False,
                visible=self._wheel_visible and self._wheel_center_ring_visible)

        # 几何烘焙在屏幕中心, 整盘位移统一在这里施加 (覆盖所有重建路径)
        self._apply_wheel_position()

    def _all_wheel_items(self):
        """当前所有轮盘 item (扇面+外圈+中心环+中二环, 含切分模式扇区)"""
        items = list(self.wheel_items) + list(self.outer_wheel_items)
        if self.ring_item:
            items.append(self.ring_item)
        if self.inner_ring_item:
            items.append(self.inner_ring_item)
        items += list(self.center_ring_sector_items)
        items += list(self.inner_ring_sector_items)
        return items

    def _live_wheel_items(self) -> list:
        """轮盘重建 / 清空场景时 Qt 会发 selectionChanged, 那时列表里可能还留着已删的 item。"""
        from PyQt6 import sip
        return [it for it in self._all_wheel_items() if not sip.isdeleted(it) and it.scene() is self]

    def is_wheel_part(self, item) -> bool:
        """item (或它的父级) 是不是中心轮盘的一部分 (扇区 / 圆环 / 整盘拖动盘)。"""
        parts = set(self._live_wheel_items())
        if self._wheel_drag_disk is not None:
            parts.add(self._wheel_drag_disk)
        node = item
        while node is not None:
            if node in parts:
                return True
            node = node.parentItem()
        return False

    def wheel_rect(self):
        """中心轮盘在 scene 里占的矩形; 没有轮盘 / 隐藏时返回 None。"""
        from PyQt6.QtCore import QRectF
        items = [it for it in self._live_wheel_items() if it.isVisible()]
        if not items:
            return None
        rect = QRectF()
        for it in items:
            rect = rect.united(it.sceneBoundingRect())
        return rect

    def wheel_outline_path(self):
        """整个轮盘的发光轮廓: 以圆心为中心、半径 = 最外圈实际画出来的外沿; 没有轮盘返回 None。"""
        from PyQt6.QtCore import QPointF
        from PyQt6.QtGui import QPainterPath
        items = [it for it in self._live_wheel_items() if it.isVisible() and hasattr(it, '_v_outer')]
        if not items:
            return None
        outer = max(items, key=lambda it: it._v_outer)
        centre = QPointF(outer._cx, outer._cy) + outer.pos()
        path = QPainterPath()
        path.addEllipse(centre, outer._v_outer, outer._v_outer)
        return path

    def set_wheel_selected(self, on: bool):
        on = bool(on) and self.wheel_rect() is not None
        if on != self.wheel_selected:
            self.wheel_selected = on
            self.selectionChanged.emit()

    def _apply_wheel_position(self):
        """把 (_wheel_x,_wheel_y) 作为统一 pos 偏移施加到所有轮盘 item。"""
        for it in self._all_wheel_items():
            it.setPos(self._wheel_x, self._wheel_y)

    def wheel_center_scene(self):
        """中心轮盘几何中心 (scene 坐标) = 烘焙圆心 + 拖动偏移; 无轮盘返回 None。"""
        it = None
        if self.wheel_items:
            it = self.wheel_items[0]
        elif self.ring_item is not None:
            it = self.ring_item
        elif self.inner_ring_item is not None:
            it = self.inner_ring_item
        elif self.center_ring_sector_items:
            it = self.center_ring_sector_items[0]
        if it is None:
            return None
        from PyQt6.QtCore import QPointF
        return QPointF(it._cx, it._cy) + it.pos()

    # ── 整盘拖动 (编辑模式; 轮盘 item 转发 scenePos) ──

    def begin_wheel_drag(self, scene_pos, move_buttons=True):
        """move_buttons: 轮盘选中时, 拖轮盘带着选中的按钮一起走 (拖按钮带轮盘时由 Qt 移按钮, 传 False)。"""
        self._wheel_drag_anchor = scene_pos
        self._wheel_drag_base = (self._wheel_x, self._wheel_y)
        self._wheel_dragged = False
        self._wheel_group = ([(it, it.pos()) for it in self.button_items if it.isSelected()]
                             if move_buttons and self.wheel_selected else [])

    def update_wheel_drag(self, scene_pos):
        if self._wheel_drag_anchor is None:
            return
        gs = self.grid_size or 1
        dx = scene_pos.x() - self._wheel_drag_anchor.x()
        dy = scene_pos.y() - self._wheel_drag_anchor.y()
        # 网格吸附 (沿用按钮: 相对屏幕中心原点 round)
        nx = round((self._wheel_drag_base[0] + dx) / gs) * gs
        ny = round((self._wheel_drag_base[1] + dy) / gs) * gs
        if nx == self._wheel_x and ny == self._wheel_y:
            return
        self._wheel_x, self._wheel_y = int(nx), int(ny)
        self._wheel_dragged = True
        self._apply_wheel_position()
        self._update_wheel_controls()
        if self._wheel_group:
            from PyQt6.QtCore import QPointF
            delta = QPointF(self._wheel_x - self._wheel_drag_base[0], self._wheel_y - self._wheel_drag_base[1])
            for item, base in self._wheel_group:
                item.setPos(base + delta)          # itemChange 照常吸附网格
        self.selection_moved.emit()

    def end_wheel_drag(self):
        moved = self._wheel_dragged
        self._wheel_drag_anchor = None
        self._wheel_dragged = False
        self._wheel_group = []
        if moved:
            self.save_config()

    def _writeback_ring_config(self, key: str, ring_item, sector_items: list):
        """根据当前 mode 把 ring 数据写回 config[key] 的对应 mode 槽位。

        mode='whole' → ring_item.data; 其他 → 每个 sector_item.data 列表
        """
        existing = self._config.get(key) or {}
        if 'mode' not in existing:
            # 兼容: 旧的平铺 dict 已被 normalize 时升级过, 这里防御性补默认
            from core.constants import (
                default_wheel_center_ring, default_wheel_inner_ring,
                normalize_ring_config,
            )
            factory = default_wheel_inner_ring if key == 'wheel_inner_ring' else default_wheel_center_ring
            existing = normalize_ring_config(existing, factory)

        mode = existing.get('mode', 'whole')
        if mode == 'whole':
            if ring_item:
                existing['whole'] = ring_item.data.to_dict()
        else:
            existing[mode] = [it.data.to_dict() for it in sector_items]
        self._config[key] = existing

    def _create_ring_by_mode(self, config: dict, key: str,
                              r_inner: float, r_outer: float,
                              cx: float, cy: float,
                              is_inner: bool, visible: bool):
        """按 ring config 的 mode 字段, 创建 1 个 WheelRingItem (whole) 或 N 个 WheelSectorItem。

        ring config (key='wheel_center_ring' 或 'wheel_inner_ring') 格式:
          { 'mode': 'whole'|'half_h'|'half_v'|'quad'|'octa',
            'whole': WheelRingData dict,
            'half_h': [WheelSectorData...], ... }
        老格式 (无 mode 字段的平铺 dict) 自动迁移到 mode='whole'。
        """
        from models.wheel_model import WheelSectorData, WheelRingData
        from scene.wheel_sector_item import WheelSectorItem
        from scene.wheel_ring_item import WheelRingItem
        from core.constants import (
            default_wheel_center_ring, default_wheel_inner_ring,
            normalize_ring_config,
        )

        factory = default_wheel_inner_ring if key == 'wheel_inner_ring' else default_wheel_center_ring
        cfg = normalize_ring_config(config.get(key), factory)
        config[key] = cfg   # 写回标准化后的结构

        mode = cfg.get('mode', 'whole')
        # sector 列表按 config key 选 (与 ring_item / inner_ring_item 的对应关系一致)
        target_list = (self.center_ring_sector_items if key == 'wheel_center_ring'
                       else self.inner_ring_sector_items)

        if mode == 'whole':
            ring_dict = cfg.get('whole', {})
            ring_data = WheelRingData.from_dict(ring_dict)
            item = WheelRingItem(ring_data, cx, cy, r_inner, r_outer)
            item.doubleClicked.connect(self._on_button_double_clicked)
            item.setVisible(visible)
            self.addItem(item)
            # 兼容旧引用: 设 ring_item / inner_ring_item
            if is_inner:
                self.inner_ring_item = item
            else:
                self.ring_item = item
        else:
            # N 个 sector
            sec_list = cfg.get(mode, [])
            n = max(1, len(sec_list))
            span = 360.0 / n
            for sec_dict in sec_list:
                data = WheelSectorData.from_dict(sec_dict)
                start = data.angle - span / 2
                sec_item = WheelSectorItem(
                    data, cx, cy, r_inner, r_outer, start, span)
                sec_item.doubleClicked.connect(self._on_button_double_clicked)
                sec_item.setZValue(8)   # 高于外环扇面(5), 低于 ring(10)
                sec_item.setVisible(visible)
                self.addItem(sec_item)
                target_list.append(sec_item)

    def save_config(self):
        """将当前场景中的按钮状态保存回配置

        x/y/w/h 以像素存储，grid_size 一起保存。
        加载时先恢复 grid_size 再加载像素坐标，保证一致。
        """
        from core.config_manager import get_active_profile_name, save_profile

        if not self._config:
            return

        # 从按钮 Item 收集最新数据（原始像素坐标）
        new_buttons = []
        shared_switches = []
        for item in self.button_items:
            if getattr(item.data, 'btn_type', '') == 'profile_switch':
                shared_switches.append(item.data.to_dict())
            else:
                new_buttons.append(item.data.to_dict())

        # 方案切换按钮: 定义共享 (合并写回, 本方案看不到的按钮不动), 位置大小存本方案
        from core.profile_switch import GEOMETRY, load_switch_buttons, merge_save
        if self.profile_name is None:
            from core.profile_switch import save_switch_buttons
            save_switch_buttons(shared_switches)        # 没有方案上下文 (旧调用 / 测试): 原样写
        else:
            merge_save(shared_switches)
            alive = {b.get('switch_id') for b in load_switch_buttons()}
            layouts = {sid: geo for sid, geo in (self._config.get('switch_layouts') or {}).items() if sid in alive}
            for d in shared_switches:
                layouts[d['switch_id']] = {k: d[k] for k in GEOMETRY}
            self._config['switch_layouts'] = layouts

        self._config['buttons'] = new_buttons
        # 清除旧的 coord_format 标记（如果残留）
        self._config.pop('coord_format', None)

        # 轮盘扇面数据（从 Item 回写）
        if self.wheel_items:
            wheel_sectors = []
            for item in self.wheel_items:
                wheel_sectors.append(item.data.to_dict())
            self._config['wheel_sectors'] = wheel_sectors

        # 外八向扇面数据（dual 模式）
        if self.outer_wheel_items:
            outer_sectors = []
            for item in self.outer_wheel_items:
                outer_sectors.append(item.data.to_dict())
            self._config['wheel_outer_sectors'] = outer_sectors

        # 圆环数据 — 按 mode 写回到对应嵌套 key (whole / half_h / ...)
        # double 模式: ring_item/center_ring_sector_items 属于中二环 (wheel_inner_ring);
        #              inner_ring_item/inner_ring_sector_items 属于中心环 (wheel_center_ring) ?
        # 注意: _create_ring_by_mode 调用时, key='wheel_inner_ring' is_inner=False (中二环),
        #       key='wheel_center_ring' is_inner=True (中心环);
        #       双环模式下 ring_item=中二环 (因为 key='wheel_inner_ring' 时 is_inner=False),
        #       inner_ring_item=中心环 (因为 key='wheel_center_ring' 时 is_inner=True)
        #       sector 列表按 key 分: wheel_center_ring → center_ring_sector_items
        if self._wheel_mode == 'double':
            self._writeback_ring_config('wheel_inner_ring',
                                        self.ring_item, self.inner_ring_sector_items)
            self._writeback_ring_config('wheel_center_ring',
                                        self.inner_ring_item, self.center_ring_sector_items)
        else:
            self._writeback_ring_config('wheel_center_ring',
                                        self.ring_item, self.center_ring_sector_items)

        # 轮盘显示状态
        self._config['wheel_visible'] = self._wheel_visible
        self._config['wheel_mode'] = self._wheel_mode
        self._config['wheel_enlarged'] = self._wheel_enlarged
        self._config['wheel_center_ring_visible'] = self._wheel_center_ring_visible
        self._config['wheel_middle_ring_visible'] = self._wheel_middle_ring_visible
        self._config['wheel_offset'] = self._wheel_offset
        self._config['wheel_x'] = self._wheel_x
        self._config['wheel_y'] = self._wheel_y
        # 网格大小 (吸附粒度)
        self._config['grid_size'] = self.grid_size
        # scene_scale 由 OverlayWindow.set_scene_scale 实时写入 _config, 这里不动
        # 语音配置透传（voice_commands 等字段已在 _config 中，无需额外处理）

        profile_name = get_active_profile_name()
        save_profile(profile_name, self._config)

    # ── 按钮 CRUD ──

    def add_button(self, data=None, _toast=True):
        """新增按钮，自动找空位"""
        from models.button_model import ButtonData
        from scene.touch_button_item import TouchButtonItem

        gs = self.grid_size
        if data is None:
            data = ButtonData(name=t("button_defaults.name"), w=gs, h=gs)

        # 空位查找
        pos = self._find_empty_slot(data.w, data.h, start_x=data.x, start_y=data.y)
        if pos:
            data.x, data.y = pos

        offset_x = self.sceneRect().width() / 2
        offset_y = self.sceneRect().height() / 2
        item = TouchButtonItem(data, offset_x, offset_y)
        item.doubleClicked.connect(self._on_button_double_clicked)
        self.addItem(item)
        self.button_items.append(item)
        if _toast:
            self.toast_requested.emit(t("toast.created"))
        return item

    def add_center_band(self):
        """新增回中带按钮"""
        from models.button_model import ButtonData
        data = ButtonData(
            name=t("button_defaults.center_band"),
            btn_type=BTN_TYPE_CENTER_BAND,
            hover_delay=0,
            hover_release_delay=0,
        )
        pos = self._find_empty_slot(data.w, data.h)
        if pos:
            data.x, data.y = pos
        item = self.add_button(data, _toast=False)
        self.toast_requested.emit(t("toast.center_band_created"))
        return item

    def add_profile_switch(self):
        from models.button_model import ButtonData
        return self.add_button(ButtonData(name=t('profile_switch.name'),
                                         btn_type='profile_switch',
                                         home_profile=self.profile_name or '',
                                         w=self.grid_size, h=self.grid_size))

    def add_gp_button(self):
        """新增手柄键按钮 — 视觉同普通按钮但配色蓝紫调, 编辑器面板显示手柄按键"""
        from models.button_model import ButtonData
        from core.constants import BTN_TYPE_GP_BUTTON
        gs = self.grid_size
        data = ButtonData(
            name=t("button_defaults.gp_button"),
            btn_type=BTN_TYPE_GP_BUTTON,
            w=gs, h=gs,
        )
        pos = self._find_empty_slot(data.w, data.h)
        if pos:
            data.x, data.y = pos
        item = self.add_button(data, _toast=False)
        self.toast_requested.emit(t("toast.gp_button_created"))
        return item

    def get_gp_wheel_item(self):
        """返回当前 profile 的 gp_wheel item (单例); 不存在返回 None"""
        from scene.gp_wheel_item import GpWheelItem
        for it in self.button_items:
            if isinstance(it, GpWheelItem):
                return it
        return None

    def add_gp_wheel(self):
        """新增方向盘 (单例; 已存在则返回现有)"""
        from models.gamepad_model import GamepadWheelData
        from scene.gp_wheel_item import GpWheelItem
        existing = self.get_gp_wheel_item()
        if existing is not None:
            return existing
        data = GamepadWheelData()
        pos = self._find_empty_slot(data.w, data.h)
        if pos:
            data.x, data.y = pos
        offset_x = self.sceneRect().width() / 2
        offset_y = self.sceneRect().height() / 2
        item = GpWheelItem(data, offset_x, offset_y)
        item.doubleClicked.connect(self._on_button_double_clicked)
        self.addItem(item)
        self.button_items.append(item)
        self.toast_requested.emit(t("toast.gp_wheel_created"))
        return item

    def toggle_gp_wheel(self) -> bool:
        """toggle 方向盘单例: 有就删, 没就建; 返回 True 表示现在显示, False 表示移除"""
        existing = self.get_gp_wheel_item()
        if existing is not None:
            self.delete_button(existing)
            return False
        self.add_gp_wheel()
        return True

    def add_gp_stick(self, stick_id: str = None):
        """新增摇杆 item — 圆形 ≥ 2×2 网格, 默认 L 摇杆 (若已存在 L 则建 R)"""
        from models.gamepad_model import GamepadStickData
        from scene.gp_stick_item import GpStickItem
        from core.constants import STICK_ID_LEFT, STICK_ID_RIGHT

        gs = self.grid_size
        size = gs * 2  # 默认 2×2 网格
        # 自动选 L / R: 若未指定且已有 L, 默认 R; 反之 L
        if stick_id is None:
            existing_ids = {it.data.stick_id for it in self.button_items
                            if isinstance(it, GpStickItem)}
            stick_id = STICK_ID_RIGHT if STICK_ID_LEFT in existing_ids else STICK_ID_LEFT

        # 自动命名 未命名NN (序号取现有未命名摇杆最大值+1, 保证唯一便于回中引用)
        import re
        nums = []
        for it in self.button_items:
            if isinstance(it, GpStickItem):
                m = re.match(r'^未命名(\d+)', (it.data.name or ''))
                if m:
                    nums.append(int(m.group(1)))
        nxt = (max(nums) + 1) if nums else 1
        data = GamepadStickData(w=size, h=size, stick_id=stick_id, name=f"未命名{nxt:02d}")
        pos = self._find_empty_slot(data.w, data.h)
        if pos:
            data.x, data.y = pos

        offset_x = self.sceneRect().width() / 2
        offset_y = self.sceneRect().height() / 2
        item = GpStickItem(data, offset_x, offset_y)
        item.doubleClicked.connect(self._on_button_double_clicked)
        self.addItem(item)
        self.button_items.append(item)
        self.toast_requested.emit(t("toast.gp_stick_created"))
        return item

    def delete_button(self, item):
        """删除按钮"""
        if hasattr(item, '_hover_sm'):
            item._hover_sm.reset()
        if item in self.button_items:
            self.button_items.remove(item)
        self.removeItem(item)

    def copy_button(self, source):
        """复制按钮 — 按类型 dispatch (kb / gp_btn / gp_stick / gp_wheel)"""
        from models.button_model import ButtonData
        from core.constants import BTN_TYPE_GP_STICK, BTN_TYPE_GP_WHEEL
        src_type = getattr(source.data, 'btn_type', 'normal')
        src_dict = source.data.to_dict()

        # 方向盘是单例, 不允许复制 (用户即使点了 copy 也忽略)
        if src_type == BTN_TYPE_GP_WHEEL:
            return None

        if src_type == BTN_TYPE_GP_STICK:
            from models.gamepad_model import GamepadStickData
            from scene.gp_stick_item import GpStickItem
            new_data = GamepadStickData.from_dict(src_dict)
            pos = self._find_empty_slot(new_data.w, new_data.h,
                                         start_x=new_data.x, start_y=new_data.y)
            if pos:
                new_data.x, new_data.y = pos
            offset_x = self.sceneRect().width() / 2
            offset_y = self.sceneRect().height() / 2
            item = GpStickItem(new_data, offset_x, offset_y)
            item.doubleClicked.connect(self._on_button_double_clicked)
            self.addItem(item)
            self.button_items.append(item)
            self.toast_requested.emit(t("toast.copy_success"))
            return item

        new_data = ButtonData.from_dict(src_dict)
        if new_data.btn_type == 'profile_switch':
            from uuid import uuid4
            new_data.switch_id = uuid4().hex
            new_data.home_profile = self.profile_name or new_data.home_profile
        pos = self._find_empty_slot(new_data.w, new_data.h,
                                     start_x=new_data.x, start_y=new_data.y)
        if pos:
            new_data.x, new_data.y = pos
        item = self.add_button(new_data, _toast=False)
        self.toast_requested.emit(t("toast.copy_success"))
        return item

    def get_all_button_data(self):
        """导出所有按钮数据（用于保存配置）"""
        return [item.data.to_dict() for item in self.button_items]

    # ── 轮盘操作 ──

    def _update_wheel_controls(self):
        """更新轮盘样式管理按钮的位置和可见性"""
        show = self._wheel_visible and self.mode == 'edit' and len(self.wheel_items) > 0
        # 控制按钮跟随整盘移动 (+ _wheel_x/_wheel_y)
        cx = self.sceneRect().width() / 2 + self._wheel_x
        cy = self.sceneRect().height() / 2 + self._wheel_y

        if self._wheel_style_btn is None:
            self._wheel_style_btn = _WheelStyleBtn(self._on_wheel_style_clicked)
            self._wheel_style_btn._tooltip_text = t("btn_tooltip.style_tooltip")
            self.addItem(self._wheel_style_btn)

        # 缩放按钮 — 懒创建
        if self._wheel_resize_btn is None:
            self._wheel_resize_btn = _WheelResizeBtn(self)
            self.addItem(self._wheel_resize_btn)

        # 按钮位置 — 基于外接正方形右下角
        eff_r = self._get_base_r_outer() + self._wheel_offset

        # 整盘拖动盘 — 懒创建，覆盖整圆(含圆心)供编辑模式整盘拖动
        if self._wheel_drag_disk is None:
            self._wheel_drag_disk = _WheelDragDisk(self)
            self.addItem(self._wheel_drag_disk)
        self._wheel_drag_disk.set_radius(eff_r)
        self._wheel_drag_disk.setPos(cx, cy)
        self._wheel_drag_disk.setVisible(show)

        s = WHEEL_RESIZE_BTN_SIZE
        resize_x = cx + eff_r - s
        resize_y = cy + eff_r - s
        style_x = resize_x - 10 - s   # 设置按钮在缩放按钮左侧，间距10px
        style_y = resize_y            # 垂直对齐

        self._wheel_resize_btn.setPos(resize_x, resize_y)
        self._wheel_resize_btn.setVisible(show)
        self._wheel_style_btn.setPos(style_x, style_y)
        self._wheel_style_btn.setVisible(show)

    def _on_wheel_style_clicked(self):
        """打开轮盘样式管理弹窗"""
        from views.wheel_style_dialog import WheelStyleDialog

        # 读取当前 ring mode (新嵌套结构 / 老平铺数据兜底)
        center_mode = ((self._config.get('wheel_center_ring') or {})
                       .get('mode', 'whole'))
        middle_mode = ((self._config.get('wheel_inner_ring') or {})
                       .get('mode', 'whole'))
        # 弹窗自带 WindowStaysOnTopHint，无需修改 overlay 的 flags（避免闪动）
        dlg = WheelStyleDialog(self._wheel_mode, self._wheel_center_ring_visible,
                               self._wheel_middle_ring_visible,
                               center_ring_mode=center_mode,
                               middle_ring_mode=middle_mode)
        dlg.raise_()
        dlg.activateWindow()
        if dlg.exec():
            result = dlg.get_result()
            if result:
                self.apply_wheel_style(result)

    def apply_wheel_style(self, settings: dict):
        """应用轮盘样式设置（从弹窗返回的结果）"""
        from core.constants import (
            default_wheel_center_ring, default_wheel_inner_ring,
            normalize_ring_config,
        )
        new_mode = settings.get('wheel_mode', self._wheel_mode)
        new_ring_vis = settings.get('wheel_center_ring_visible', self._wheel_center_ring_visible)
        new_mid_vis = settings.get('wheel_middle_ring_visible', self._wheel_middle_ring_visible)

        # 重置八方向扇区键值
        reset_sectors = settings.get('reset_sectors', None)
        if reset_sectors and isinstance(reset_sectors, list):
            self._config['wheel_sectors'] = reset_sectors

        # 重置外八向扇区键值（dual 模式）
        reset_outer = settings.get('reset_outer_sectors', None)
        if reset_outer and isinstance(reset_outer, list):
            self._config['wheel_outer_sectors'] = reset_outer

        # 中心环 / 中二环 mode 切换
        center_mode = settings.get('wheel_center_ring_mode', None)
        middle_mode = settings.get('wheel_inner_ring_mode', None)
        ring_mode_changed = False
        if center_mode is not None:
            cfg = normalize_ring_config(
                self._config.get('wheel_center_ring'), default_wheel_center_ring)
            if cfg.get('mode') != center_mode:
                cfg['mode'] = center_mode
                ring_mode_changed = True
            self._config['wheel_center_ring'] = cfg
        if middle_mode is not None:
            cfg = normalize_ring_config(
                self._config.get('wheel_inner_ring'), default_wheel_inner_ring)
            if cfg.get('mode') != middle_mode:
                cfg['mode'] = middle_mode
                ring_mode_changed = True
            self._config['wheel_inner_ring'] = cfg

        need_rebuild = ((new_mode != self._wheel_mode) or
                        (reset_sectors is not None) or
                        (reset_outer is not None) or
                        ring_mode_changed)
        self._wheel_mode = new_mode
        self._wheel_enlarged = (new_mode in ('large', 'double'))
        self._wheel_center_ring_visible = new_ring_vis
        self._wheel_middle_ring_visible = new_mid_vis

        if need_rebuild:
            self._rebuild_wheel()

        # 更新中心环可见性
        self._update_ring_visibility()
        self._update_wheel_controls()

        if settings.get('clear_actions'):
            self.clear_wheel_actions()

    def wheel_part_items(self) -> list:
        """轮盘上所有可编辑的部分: 内 / 外八向扇区, 中心环 / 中二环 (整环或其分区)。"""
        parts = list(self.wheel_items) + list(self.outer_wheel_items)
        parts += [it for it in (self.ring_item, self.inner_ring_item) if it is not None]
        parts += list(self.center_ring_sector_items) + list(self.inner_ring_sector_items)
        return parts

    def clear_wheel_actions(self):
        """清空轮盘: 所有部分变成空白 (名称、动作清空, 延迟回默认; 轮盘样式不变), 立即保存。"""
        from core.button_config import clear_all
        parts = self.wheel_part_items()
        for item in parts:
            clear_all(item.data)
            item.update()
        self.save_config()
        self.toast_requested.emit(t("toast.wheel_cleared"))

    def _update_ring_visibility(self):
        """更新中心环/中二环 (含切分模式下的扇区) 的可见性"""
        # 中二环 visible
        middle_vis = (self._wheel_visible and self._wheel_mode == 'double'
                      and self._wheel_middle_ring_visible)
        # 中心环 visible (large/dual/double 都用同一开关)
        center_vis = self._wheel_visible and self._wheel_center_ring_visible

        if self.ring_item:
            if self._wheel_mode == 'double':
                self.ring_item.setVisible(middle_vis)
            else:
                self.ring_item.setVisible(center_vis)
        if self.inner_ring_item:
            self.inner_ring_item.setVisible(center_vis)
        # 切分模式的扇区
        for it in self.center_ring_sector_items:
            it.setVisible(center_vis)
        for it in self.inner_ring_sector_items:
            # inner_ring_sector_items 仅 double 模式存在, 对应中二环
            it.setVisible(middle_vis if self._wheel_mode == 'double' else False)

    def toggle_wheel(self):
        """切换轮盘显示/隐藏"""
        self._wheel_visible = not self._wheel_visible
        for item in self.wheel_items:
            item.setVisible(self._wheel_visible)
        for item in self.outer_wheel_items:
            item.setVisible(self._wheel_visible)
        self._update_ring_visibility()
        self._update_wheel_controls()
        return self._wheel_visible

    def toggle_wheel_size(self):
        """切换轮盘大小模式 — 需要重建轮盘 Item"""
        self._wheel_enlarged = not self._wheel_enlarged
        self._rebuild_wheel()
        self._update_wheel_controls()
        return self._wheel_enlarged

    def toggle_wheel_center_ring(self):
        """切换中心圆环显示"""
        self._wheel_center_ring_visible = not self._wheel_center_ring_visible
        self._update_ring_visibility()
        self._update_wheel_controls()
        return self._wheel_center_ring_visible

    def _rebuild_wheel(self):
        """清除并重建轮盘 Item（切换模式时调用）"""
        # 移除旧 Item — 先重置状态机，防止定时器在删除后回调
        for item in self.wheel_items:
            if hasattr(item, '_hover_sm'):
                item._hover_sm.reset()
            self.removeItem(item)
        self.wheel_items.clear()
        for item in self.outer_wheel_items:
            if hasattr(item, '_hover_sm'):
                item._hover_sm.reset()
            self.removeItem(item)
        self.outer_wheel_items.clear()
        if self.ring_item:
            if hasattr(self.ring_item, '_hover_sm'):
                self.ring_item._hover_sm.reset()
            self.removeItem(self.ring_item)
            self.ring_item = None
        if self.inner_ring_item:
            if hasattr(self.inner_ring_item, '_hover_sm'):
                self.inner_ring_item._hover_sm.reset()
            self.removeItem(self.inner_ring_item)
            self.inner_ring_item = None
        # 中心环 / 中二环切分模式下的扇区
        for it in self.center_ring_sector_items:
            if hasattr(it, '_hover_sm'):
                it._hover_sm.reset()
            self.removeItem(it)
        self.center_ring_sector_items.clear()
        for it in self.inner_ring_sector_items:
            if hasattr(it, '_hover_sm'):
                it._hover_sm.reset()
            self.removeItem(it)
        self.inner_ring_sector_items.clear()
        # 重新加载
        self._load_wheel(self._config)
        # 通知外部重新应用透明度等属性
        self.wheel_rebuilt.emit()

    @property
    def wheel_visible(self):
        return self._wheel_visible

    # ── 模式切换 ──

    def set_mode(self, mode: str):
        """切换编辑/运行模式"""
        self.hide_tooltip()
        self.mode = mode
        for item in self.button_items:
            item.set_mode(mode)
        for item in self.wheel_items:
            item.set_mode(mode)
        for item in self.outer_wheel_items:
            item.set_mode(mode)
        if self.ring_item:
            self.ring_item.set_mode(mode)
        if self.inner_ring_item:
            self.inner_ring_item.set_mode(mode)
        for it in self.center_ring_sector_items:
            it.set_mode(mode)
        for it in self.inner_ring_sector_items:
            it.set_mode(mode)
        self._update_wheel_controls()
        self.invalidate()  # 触发重绘（更新网格背景）

    # ── Tooltip ──

    def show_tooltip(self, text: str, scene_pos):
        """显示场景内 Tooltip"""
        self._tooltip.show_text(text, scene_pos)

    def move_tooltip(self, scene_pos):
        """更新场景内 Tooltip 位置"""
        self._tooltip.move_to(scene_pos)

    def hide_tooltip(self):
        """隐藏场景内 Tooltip"""
        self._tooltip.hide_text()

    def update_auto_center_bar(self, progress, x, y):
        """更新自动回中倒计时进度条"""
        self._ac_bar.update_progress(progress, x, y)

    # ── 内部方法 ──

    def _get_base_r_outer(self):
        """获取当前轮盘模式的基础最大外径（不含 offset）"""
        if self._wheel_mode == 'dual':
            return WHEEL_DUAL_OUTER_SECTOR_OUTER
        elif self._wheel_mode == 'double':
            return WHEEL_TRIPLE_SECTOR_OUTER
        elif self._wheel_mode == 'large':
            return WHEEL_OUTER_RADIUS_LARGE
        else:
            return WHEEL_OUTER_RADIUS

    def set_wheel_offset(self, new_offset):
        """设置轮盘缩放偏移并重建轮盘"""
        new_offset = max(0, min(WHEEL_MAX_OFFSET, int(new_offset)))
        if new_offset == self._wheel_offset:
            return
        self._wheel_offset = new_offset
        self._rebuild_wheel()
        self._update_wheel_controls()

    def _on_button_double_clicked(self, item):
        """按钮双击 → 转发信号"""
        self.button_double_clicked.emit(item)

    def set_grid_size(self, new_gs: int):
        """动态修改网格吸附粒度 — 仅影响吸附与背景网格线, 不触动按钮数据。
        (旧版会遍历改 button.data.x/y/w/h 当缩放用; 现在缩放走 view.setTransform
        的 scene_scale, 数据保持不变。)"""
        if new_gs == self.grid_size:
            return
        self.grid_size = new_gs
        self.invalidate()

    def _find_empty_slot(self, w, h, start_x=0, start_y=0):
        """在网格上查找不与现有按钮重叠的空位（逻辑坐标，中心原点）。"""
        gs = self.grid_size
        scene_rect = self.sceneRect()
        ox = scene_rect.width() / 2
        oy = scene_rect.height() / 2
        screen_w = scene_rect.width()
        screen_h = scene_rect.height()

        min_lx = -ox
        min_ly = -oy
        max_lx = screen_w - w - ox
        max_ly = screen_h - h - oy

        occupied = [(item.data.x, item.data.y, item.data.w, item.data.h)
                    for item in self.button_items]

        def overlaps(nx, ny):
            for bx, by, bw, bh in occupied:
                if not (nx + w <= bx or nx >= bx + bw or ny + h <= by or ny >= by + bh):
                    return True
            return False

        def in_bounds(nx, ny):
            return min_lx <= nx <= max_lx and min_ly <= ny <= max_ly

        cx = round(start_x / gs) * gs
        cy = round(start_y / gs) * gs

        if in_bounds(cx, cy) and not overlaps(cx, cy):
            return (cx, cy)

        max_radius = max(int(screen_w), int(screen_h)) // gs
        for ring in range(1, max_radius + 1):
            for dx in range(-ring, ring + 1):
                for dy in [-ring, ring]:
                    nx, ny = cx + dx * gs, cy + dy * gs
                    if in_bounds(nx, ny) and not overlaps(nx, ny):
                        return (nx, ny)
            for dy in range(-ring + 1, ring):
                for dx in [-ring, ring]:
                    nx, ny = cx + dx * gs, cy + dy * gs
                    if in_bounds(nx, ny) and not overlaps(nx, ny):
                        return (nx, ny)

        return None
