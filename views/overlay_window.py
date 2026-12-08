"""
TEGG Touch 蛋挞 (PyQt6) - overlay_window.py
全屏透明覆盖窗口 — 替代旧版 FloatingApp。
"""

import ctypes
import logging
import os

from PyQt6.QtWidgets import QGraphicsView, QApplication
from PyQt6.QtCore import Qt, QTimer, QEvent
from PyQt6.QtGui import QPainter, QIcon

from core.i18n import t, load_locale
from core.constants import (
    APP_VERSION, APP_DIR, PT_ON, PT_OFF,
    DEFAULT_TRANSPARENCY, DEFAULT_GRID_SIZE,
    DEFAULT_SCENE_SCALE, SCENE_SCALE_MIN, SCENE_SCALE_MAX,
)
from core.system_tuning import frame_interval_ms
from core.cursor_input import CursorInput
from core.config_manager import (
    init_profiles, load_hotkeys, get_active_profile_name,
    load_profile, save_profile, set_active_profile,
)
from core.input_engine import install_wheel_hook, uninstall_wheel_hook, release_all_keys
from scene.overlay_scene import OverlayScene
from engine.run_controller import RunController
from engine.passthrough_manager import PassthroughManager
from engine.ui_pointer import UiPointerController

from views.edit_toolbar import EditToolbar
from views.run_toolbar import RunToolbar, CollapsedBubble
from views.button_editor_dialog import ButtonEditorDialog
from views.center_band_dialog import CenterBandDialog
from views.profile_manager_dialog import ProfileManagerDialog
from views.hotkey_settings_dialog import HotkeySettingsDialog
from views.virtual_keyboard import VirtualKeyboard
from views.voice_settings_dialog import VoiceSettingsDialog
from views.toast_widget import ToastWidget
from views.ui_components import ui_text
from core import telemetry
from views.voice_hud_widget import VoiceHudWidget
from scene.virtual_cursor_item import VirtualCursorItem
from core.constants import BTN_TYPE_CENTER_BAND

logger = logging.getLogger(__name__)


class OverlayWindow(QGraphicsView):
    """全屏透明覆盖窗口 — 替代旧版 FloatingApp"""

    def __init__(self):
        self._scene = OverlayScene()
        super().__init__(self._scene)

        self._current_mode = 'edit'  # 'edit' | 'run'
        self._voice_active = False   # 运行模式中语音开关状态
        self._buttons_hidden = False
        self._profile_name = ''
        self._marquee = None             # 编辑模式框选进行中的状态
        self._wheel_follow = False       # 拖选中的按钮时, 选中的轮盘跟着走
        self._selection_visuals = None   # 选中效果 (首次用到时创建)
        self._current_opacity = DEFAULT_TRANSPARENCY
        self._moba_lock_item = None   # MOBA 施法锁定中的按钮 (驱动变暗 + 蓝框)
        self._scene_scale = DEFAULT_SCENE_SCALE

        # 弹窗单例引用 — 防止重复打开
        self._dlg_profile = None
        self._dlg_voice = None
        self._dlg_voice_test = None
        self._dlg_voice2 = None
        self._dlg_hotkey = None
        self._dlg_key_remap = None
        self._dlg_gp_setup = None
        self._dlg_gp_mapping = None
        self._dlg_cam_setup = None
        self._dlg_cam_addon = None
        self._dlg_keyboard = None
        self._dlg_zone_remap = None

        # ── 窗口属性 ──
        self.setWindowTitle(f"{t('app.title')} v{APP_VERSION}")
        _icon_path = os.path.join(APP_DIR, "assets", "icon.ico")
        if os.path.exists(_icon_path):
            self.setWindowIcon(QIcon(_icon_path))

        # 不含 Qt.WindowType.Tool: 让窗口在任务栏出现, 可被最小化
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint |
            Qt.WindowType.WindowStaysOnTopHint
        )

        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)

        self.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)

        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        self.setStyleSheet("background: transparent; border: none;")
        self.setFrameShape(QGraphicsView.Shape.NoFrame)

        # ── 全屏尺寸 ──
        from PyQt6.QtCore import QRect
        _ps = QApplication.primaryScreen()
        screen = _ps.geometry() if _ps else QRect(0, 0, 1920, 1080)
        self.setGeometry(screen)
        self._scene.setSceneRect(0, 0, screen.width(), screen.height())

        # ── 引擎初始化 ──
        self._pt_manager = PassthroughManager(self)
        self._cursor_input = CursorInput(self)
        self._run_controller = RunController(self._scene, self, self._cursor_input)

        # 连接运行控制器信号
        self._run_controller.request_edit_mode.connect(self.to_edit)
        self._run_controller.request_toggle_buttons.connect(self._toggle_buttons_visibility)
        self._run_controller.request_toggle_auto_center.connect(self._toggle_auto_center)
        self._run_controller.request_soft_keyboard.connect(self._toggle_soft_keyboard)
        self._run_controller.passthrough_changed.connect(self._on_pt_clicked)
        self._run_controller.auto_center_progress.connect(
            self._scene.update_auto_center_bar)
        self._run_controller.cursor_on_ui.connect(
            self._pt_manager.update_smart_passthrough)
        self._run_controller.request_toggle_voice.connect(self._toggle_voice)
        self._run_controller.request_toggle_collapse.connect(self._toggle_collapse_run_toolbar)
        self._run_controller.request_toggle_cursor.connect(self._toggle_cursor_visibility)
        self._run_controller.request_profile_switch.connect(self._on_quick_profile_switch)
        self._run_controller.moba_lock_changed.connect(self._on_moba_lock_changed)

        # ── 工具栏 (parent=self ensures Z-order above overlay) ──
        self._edit_toolbar = EditToolbar(parent=self)
        self._run_toolbar = RunToolbar(parent=self)
        self._run_toolbar.hide()

        # 连接编辑工具栏信号
        self._edit_toolbar.add_button_clicked.connect(self._on_add_button)
        self._edit_toolbar.add_profile_switch_clicked.connect(self._on_add_profile_switch)
        self._edit_toolbar.add_center_band_clicked.connect(self._on_add_center_band)
        self._edit_toolbar.voice_clicked.connect(self._open_voice_settings)
        self._edit_toolbar.voice_mode_change_requested.connect(self._on_voice_mode_requested)
        self._edit_toolbar.voice_test_clicked.connect(self._open_voice_test)
        self._edit_toolbar.voice2_mapping_clicked.connect(self._open_voice2_mapping)
        self._edit_toolbar.voice2_library_clicked.connect(self._open_voice2_library)
        self._edit_toolbar.voice2_download_clicked.connect(self._open_voice2_download)
        self._edit_toolbar.voice_mic_changed.connect(self._on_toolbar_mic_changed)
        self._edit_toolbar.keyboard_clicked.connect(self._toggle_soft_keyboard)
        self._edit_toolbar.key_remap_clicked.connect(self._open_key_remap)
        self._edit_toolbar.my_keyboard_clicked.connect(self._open_keyboard_overview)
        self._edit_toolbar.zone_remap_clicked.connect(self._open_zone_remap)
        self._edit_toolbar.run_clicked.connect(self.to_run)
        self._edit_toolbar.wheel_clicked.connect(self._on_toggle_wheel)
        self._edit_toolbar.opacity_changed.connect(self._on_opacity_changed)
        self._edit_toolbar.scene_scale_changed.connect(self._on_scene_scale_changed)
        self._edit_toolbar.profile_clicked.connect(self._open_profile_manager)
        self._edit_toolbar.settings_clicked.connect(self._open_hotkey_settings)
        self._edit_toolbar.quit_clicked.connect(self.close)
        self._edit_toolbar.minimize_clicked.connect(self.minimize_to_taskbar)
        self._edit_toolbar.sim_mode_change_requested.connect(self._on_sim_mode_change_requested)
        self._edit_toolbar.input_tab_changed.connect(self._on_input_tab_changed)
        self._edit_toolbar.gamepad_assist_clicked.connect(self._on_gamepad_assist_clicked)
        self._edit_toolbar.gyro_settings_clicked.connect(lambda: self._open_gamepad_mapping(gyro=True))
        self._run_controller.gamepad_assist_message.connect(self._on_gamepad_assist_message)
        self._edit_toolbar.camera_assist_clicked.connect(self._on_camera_assist_clicked)
        self._run_controller.camera_assist_message.connect(self._on_camera_assist_message)
        self._run_controller.voice_message.connect(self._on_voice_message)
        self._edit_toolbar.camera_mode_changed.connect(self._on_camera_mode_changed)
        self._edit_toolbar.camera_mode_help_clicked.connect(self._open_camera_mode_help)
        # 问题反馈 → 设置 → 问题反馈; 圆圈数字 = 有新回复的反馈条数 (启动后 8 秒查一次, 之后每 6 小时)
        self._edit_toolbar.feedback_clicked.connect(lambda: self._open_hotkey_settings(page='feedback'))
        self._edit_toolbar.ai_clicked.connect(lambda: self._open_hotkey_settings(page='ai'))
        self._feedback_timer = QTimer(self)
        self._feedback_timer.timeout.connect(self._check_feedback_replies)
        self._feedback_timer.start(6 * 3600 * 1000)
        QTimer.singleShot(8000, self._check_feedback_replies)
        # 使用统计: 这次运行用到了哪些输入方式
        self._run_inputs = set()
        self._run_controller.key_remap_state_changed.connect(lambda on: self._run_inputs.add('keyboard') if on else None)
        self._run_controller.gamepad_assist_state_changed.connect(lambda on: self._run_inputs.add('gamepad') if on else None)
        self._run_controller.camera_assist_state_changed.connect(lambda on: self._run_inputs.add('camera') if on else None)
        self._edit_toolbar.add_gp_button_clicked.connect(self._on_add_gp_button)
        self._edit_toolbar.add_gp_stick_clicked.connect(self._on_add_gp_stick)
        self._edit_toolbar.gp_wheel_toggle_clicked.connect(self._on_gp_wheel_toggle)

        # 连接运行工具栏信号
        self._run_toolbar.stop_clicked.connect(self.to_edit)
        self._run_toolbar.voice_toggle_clicked.connect(self._toggle_voice)
        self._run_toolbar.auto_center_clicked.connect(self._toggle_auto_center)
        self._run_toolbar.toggle_buttons_clicked.connect(self._toggle_buttons_visibility)
        self._run_toolbar.soft_keyboard_clicked.connect(self._toggle_soft_keyboard)
        self._run_toolbar.pt_clicked.connect(self._on_pt_clicked)
        self._run_toolbar.collapse_clicked.connect(self._toggle_collapse_run_toolbar)
        self._run_toolbar.key_remap_clicked.connect(self._toggle_key_remap_from_toolbar)
        self._run_toolbar.assist_clicked.connect(self._on_assist_clicked)
        # 第一行状态: 键盘辅助 (F2 / 启动 / 切方案) 与手柄辅助 (启动成功 / 停止) 变化时刷新
        self._run_controller.key_remap_state_changed.connect(lambda _on: self._sync_run_status())
        self._run_controller.gamepad_assist_state_changed.connect(lambda _on: self._sync_run_status())
        self._run_controller.camera_assist_state_changed.connect(lambda _on: self._sync_run_status())

        # 悬浮球 = 收起后的运行工具栏 (左键展开 / 右键切按键 / 中键停止 / 拖动 = 移动工具栏)
        self._collapsed_bubble = CollapsedBubble(parent=self)
        self._collapsed_bubble.hide()
        self._collapsed_bubble.toggle_toolbar_requested.connect(self._expand_run_toolbar)
        self._collapsed_bubble.toggle_buttons_requested.connect(
            self._toggle_buttons_visibility)
        self._collapsed_bubble.stop_requested.connect(self.to_edit)
        self._collapsed_bubble.moved.connect(self._on_bubble_moved)
        self._run_toolbar.cursor_toggle_clicked.connect(self._toggle_cursor_visibility)
        self._run_collapsed = False                 # 运行工具栏是否收起成悬浮球
        self._cursor_visible = True                 # 自绘光标是否显示 (F3, per-profile)

        # 工具栏拖拽时同步软键盘位置 (匹配原版 _dm 中的 _position_above_toolbar 调用)
        self._edit_toolbar.moved.connect(self._sync_keyboard_to_toolbar)
        self._run_toolbar.moved.connect(self._sync_keyboard_to_toolbar)

        # 运行工具栏位置持久化
        self._run_toolbar.position_changed.connect(self._on_run_toolbar_moved)

        # 连接穿透变化到运行工具栏更新
        self._run_controller.passthrough_changed.connect(
            self._run_toolbar.update_pt_mode)

        # ── 软键盘 (parent=self ensures Z-order above overlay) ──
        self._virtual_keyboard = VirtualKeyboard(parent=self)
        self._virtual_keyboard.hide()
        self._virtual_keyboard.installEventFilter(self)

        # ── Toast 通知 ──
        self._toast = ToastWidget(parent=self)
        self._scene.toast_requested.connect(self._toast.show_toast)

        # ── 语音指令 HUD ──
        self._voice_hud = VoiceHudWidget(parent=self)
        self._run_controller.voice_command_triggered.connect(
            self._voice_hud.show_command)

        # ── 虚拟光标 + 方向盘样式 (per-profile, _load_profile 之后用 _resolve_*_from_profile 更新) ──
        # 这里先用全局默认建虚拟光标 item; profile 加载后 _on_settings_saved-style flow 会重设
        from core.constants import (DEFAULT_CURSOR_STYLES, DEFAULT_WHEEL_STYLE,
                                     DEFAULT_BALL_STYLES, DEFAULT_CURSOR_SHAPE)
        self._cursor_styles = dict(DEFAULT_CURSOR_STYLES)
        self._ball_styles = {k: dict(v) for k, v in DEFAULT_BALL_STYLES.items()}
        self._cursor_shape = DEFAULT_CURSOR_SHAPE
        self._button_colors = None   # {group: 基色} or None(默认)
        self._wheel_style = dict(DEFAULT_WHEEL_STYLE)
        _initial_style = self._cursor_styles.get(
            'cursor', DEFAULT_CURSOR_STYLES['cursor'])
        self._virtual_cursor = VirtualCursorItem(
            'cursor', _initial_style, self._run_controller.cursor_input.position)
        self._virtual_cursor.setVisible(False)
        self._scene.addItem(self._virtual_cursor)

        # ── 智能穿透轮询定时器 (编辑模式, 跟随显示器刷新率) ──
        self._smart_pt_timer = QTimer(self)
        self._smart_pt_timer.setInterval(frame_interval_ms())
        self._smart_pt_timer.timeout.connect(self._poll_smart_passthrough)
        self._pointer_controller = UiPointerController(
            self, self._cursor_input, self._run_controller, self._virtual_cursor)

        # 连接场景信号
        self._scene.button_double_clicked.connect(self._open_button_editor)
        self._scene.selectionChanged.connect(self._update_selection_tip)   # 选中状态 → 工具栏上方提示
        self._scene.wheel_rebuilt.connect(self._on_wheel_rebuilt)

        # ── 默认透明度 (与工具栏滑块初始值一致) ──
        self._apply_item_opacity(DEFAULT_TRANSPARENCY)

        # ── 加载配置 ──
        self._load_profile()

        # 连接按钮信号到运行控制器
        self._wire_button_signals()

        # ── 模拟模式 (键盘 / 手柄) 初始化 ──
        # sim_mode 现在 per-profile, 从当前 profile 读; 若 profile 未设置则回退老的全局 hotkeys (一次性迁移)
        _hk = load_hotkeys() or {}
        self._gamepad_install_seen = bool(_hk.get('gamepad_install_seen', False))
        self._sim_mode = self._resolve_sim_mode_from_profile(_hk)
        self._edit_toolbar.set_sim_mode(self._sim_mode)
        # 编辑工具栏输入形态标签: 全局记住上次选择 (仅界面归类, 不影响运行)
        self._edit_toolbar.set_input_tab(_hk.get('toolbar_input_tab', 'mouse'))
        if _hk.get('toolbar_input_tab') == 'camera':          # 上次停在摄像头辅助: 启动后稍等再预先准备
            from engine.camera_prewarm import prewarm
            QTimer.singleShot(4000, prewarm)
        # 手柄辅助输入: 上次异常退出时仍隐藏着的真手柄, 启动时先还原
        self._recover_hidden_controllers()
        self._refresh_gamepad_assist_state()
        self._refresh_camera_assist_state()
        self._refresh_voice_state()
        # ── 外观 (wheel_style + cursor_styles) per-profile, 启动同时按 profile 配置应用 ──
        self._resolve_appearance_from_profile(_hk)
        self._apply_appearance_to_items()
        self._set_drawn_cursor(True)

    def _load_profile(self):
        """加载方案配置，创建场景中的按钮"""
        profile_name, config = init_profiles()
        self._profile_name = profile_name
        # grid_size 仅是吸附粒度, 默认 100; 旧字段值在 config_manager 迁移时已规范化
        saved_grid = config.get('grid_size', DEFAULT_GRID_SIZE)
        if not isinstance(saved_grid, (int, float)):
            saved_grid = DEFAULT_GRID_SIZE
        self._scene.grid_size = int(saved_grid)
        self._scene.profile_name = profile_name
        self._scene.load_from_config(config)
        # scene_scale: view 层缩放; load_from_config 后再 set, 保证写入正确的 _config
        saved_scale = config.get('scene_scale', DEFAULT_SCENE_SCALE)
        if not isinstance(saved_scale, (int, float)):
            saved_scale = DEFAULT_SCENE_SCALE
        self.set_scene_scale(float(saved_scale))
        self._edit_toolbar.set_profile_name(profile_name)
        self._run_toolbar.set_profile_name(profile_name)
        self._edit_toolbar.set_scene_scale(int(round(self._scene_scale * 100)))
        # 同步轮盘按钮状态到工具栏
        self._edit_toolbar.set_wheel_state(self._scene.wheel_visible)
        # 同步方向盘 toggle 状态 (profile 加载后, 若已存在 gp_wheel item 则显玫红)
        self._edit_toolbar.set_gp_wheel_state(self._scene.get_gp_wheel_item() is not None)
        # 把当前 wheel_style 应用到 (可能存在的) gp_wheel item
        self._apply_wheel_style_to_current_item()
        # 恢复透明度 (从 profile 读取)
        saved_opacity = config.get('transparency', DEFAULT_TRANSPARENCY)
        if isinstance(saved_opacity, (int, float)):
            saved_opacity = max(0.1, min(0.9, float(saved_opacity)))
        else:
            saved_opacity = DEFAULT_TRANSPARENCY
        self._apply_item_opacity(saved_opacity)
        self._edit_toolbar.set_opacity(saved_opacity)

    def _wire_button_signals(self):
        """将所有按钮的信号连接到运行控制器"""
        for item in self._scene.button_items:
            self._wire_single_item(item)
        self._wire_wheel_signals()

    def _wire_wheel_signals(self):
        """将轮盘扇面和圆环的信号连接到运行控制器"""
        for item in self._scene.wheel_items:
            self._wire_single_item(item)
        for item in self._scene.outer_wheel_items:
            self._wire_single_item(item)
        if self._scene.ring_item:
            self._wire_single_item(self._scene.ring_item)
        if self._scene.inner_ring_item:
            self._wire_single_item(self._scene.inner_ring_item)
        # 中心环/中二环切分模式下的扇区
        for item in self._scene.center_ring_sector_items:
            self._wire_single_item(item)
        for item in self._scene.inner_ring_sector_items:
            self._wire_single_item(item)

    def _wire_single_item(self, item):
        """将单个 Item 的信号连接到运行控制器 (gp_stick 等无 hover 信号的 item 跳过)"""
        if not hasattr(item, 'hoverActivated'):
            return
        item.hoverActivated.connect(self._run_controller.on_hover_activated)
        item.hoverDeactivated.connect(self._run_controller.on_hover_deactivated)
        if hasattr(item, 'hoverRepeat'):
            item.hoverRepeat.connect(self._run_controller.on_hover_repeat)
        item.actionTriggered.connect(self._run_controller.on_action_triggered)

    def _on_wheel_rebuilt(self):
        """轮盘重建后:重新连接新 sector/ring item 的信号 + 同步透明度与模式
        修 bug:中心环/中二环切换 mode 时 _rebuild_wheel 会销毁旧 item 重建新 item,
        若不重连信号,新 item 的 actionTriggered 无人接收,视觉触发但按键不发送。"""
        self._wire_wheel_signals()
        self._scene.set_mode(self._current_mode)
        self._apply_item_opacity(self._current_opacity)

    # ── 模式切换 ──

    def to_run(self):
        """切换到运行模式"""
        self._close_config_brush()
        self._marquee = None
        self._clear_selection()
        self._edit_toolbar.set_status_tip('')
        # 幂等: 已在运行态则跳过, 避免重复 save_config/install_wheel_hook/重启语音引擎
        # (重复进入会孤儿化语音引擎并泄漏虚拟盘符 → 语音失灵)
        if self._current_mode == 'run':
            return
        self._pointer_controller.cancel()
        self._run_controller.set_pointer_ui_active(False)
        # 关闭所有编辑模式弹窗
        from PyQt6.QtWidgets import QDialog
        for dlg in self.findChildren(QDialog):
            dlg.close()
        self._smart_pt_timer.stop()
        self._current_mode = 'run'
        self._scene.save_config()
        self._scene.set_mode('run')
        self._pt_manager.set_mode(PT_ON)
        install_wheel_hook()
        self._run_controller.start()
        self._sync_run_status()
        self._run_inputs = {'mouse'}
        for flag, name in ((self._run_controller.key_remap_active, 'keyboard'),
                           (self._run_controller.gamepad_assist_active, 'gamepad'),
                           (self._run_controller.camera_assist_active, 'camera')):
            if flag:
                self._run_inputs.add(name)
        telemetry.run_started()

        self._edit_toolbar.hide()
        # 恢复运行工具栏保存的位置
        cfg = self._scene.get_config()
        saved_x = cfg.get('run_toolbar_x') if cfg else None
        saved_y = cfg.get('run_toolbar_y') if cfg else None
        self._run_toolbar.set_saved_position(saved_x, saved_y)
        self._run_toolbar.show()
        self._voice_active = False

        # 自动启用语音（如果用户在设置中勾选了"运行时启用音频"）
        cfg_voice = self._scene.get_config() or {}
        from core import voice_library
        if (cfg_voice.get('voice_auto_start', True)
                and voice_library.has_commands(cfg_voice)):
            if not self._voice2_lang_ok(cfg_voice):
                pass
            elif self._check_microphone():
                voice_config = voice_library.runtime_config(cfg_voice)
                self._run_controller._start_voice(voice_config)
                self._voice_active = True
                self._run_inputs.add('voice')
            else:
                self._toast.show_toast(t("voice_dialog.mic_not_found"))
        self._sync_run_status()

        self._run_toolbar.update_auto_center(False)
        self._run_toolbar.update_buttons_visibility(False)
        self._run_toolbar.update_pt_mode(PT_ON)

        # 切换工具栏后，重新吸附软键盘到运行工具栏
        if self._virtual_keyboard.isVisible():
            self._virtual_keyboard.position_above_toolbar(self._run_toolbar)

        # 启动虚拟光标跟踪 (按 per-profile cursor_visible 决定是否显示)
        cfg_cur = self._scene.get_config() or {}
        self._cursor_visible = cfg_cur.get('cursor_visible', True)
        self._set_drawn_cursor(self._cursor_visible)
        self._run_toolbar.update_cursor_state(self._cursor_visible)

        # 恢复保存的运行时界面状态 (per-profile): 按键隐藏 / 工具栏收起成悬浮球
        cfg_view = self._scene.get_config() or {}
        if cfg_view.get('buttons_hidden', False):
            self._toggle_buttons_visibility()   # _buttons_hidden False→True
        # 旧版的「工具栏隐藏, 只剩悬浮球」(run_toolbar_hidden) 也按收起处理
        if cfg_view.get('bubble_collapsed', False) or cfg_view.get('run_toolbar_hidden', False):
            if cfg_view.get('run_toolbar_hidden', False):
                self._persist_view_state('run_toolbar_hidden', False)
            self._collapse_run_toolbar()

        from core.focus_debug import format_foreground
        logger.info("Entered run mode | %s", format_foreground())

    def to_edit(self):
        """切换到编辑模式"""
        self._pointer_controller.cancel()
        self._current_mode = 'edit'
        if getattr(self, '_voice_active', False):
            self._run_inputs.add('voice')
        telemetry.run_stopped(getattr(self, '_run_inputs', ()))
        self._run_controller.stop()
        uninstall_wheel_hook()
        self._pt_manager.set_mode(PT_OFF)
        self._scene.set_mode('edit')
        self._buttons_hidden = False
        for item in self._scene.button_items:
            item.setVisible(True)
        # 恢复轮盘可见性 (原版 toggle_buttons_visibility 隐藏的轮盘需要恢复)
        for item in self._scene.wheel_items:
            item.setVisible(self._scene.wheel_visible)
        for item in self._scene.outer_wheel_items:
            item.setVisible(self._scene.wheel_visible)
        self._scene._update_ring_visibility()

        self._run_toolbar.hide()
        self._collapsed_bubble.hide()
        self._run_collapsed = False
        self._edit_toolbar.show()
        self._smart_pt_timer.start()

        # 编辑模式也显示自绘光标 (并藏掉真实箭头, 让自绘光标盖在最上层)
        self._set_drawn_cursor(True)
        self._virtual_keyboard.hide()

        from core.focus_debug import format_foreground
        logger.info("Entered edit mode | %s", format_foreground())

    # PT 模式 → 光标类型映射
    _PT_CURSOR_MAP = {
        PT_ON: 'cursor',
        PT_OFF: 'cursor_off',
    }

    def _collapse_run_toolbar(self):
        """「‹」/ F4: 工具栏收起成悬浮球, 悬浮球放在工具栏左上角。"""
        if self._current_mode != 'run' or self._run_collapsed:
            return
        corner = self._run_toolbar.frameGeometry().topLeft()
        self._run_toolbar.hide()
        self._collapsed_bubble.show_at(corner.x(), corner.y())
        self._run_collapsed = True
        self._persist_view_state('bubble_collapsed', True)

    def _expand_run_toolbar(self):
        """点悬浮球 / F4: 从悬浮球的位置展开 (工具栏左上角 = 悬浮球左上角, 超出屏幕就整体挪回来)。"""
        if not self._run_collapsed:
            return
        corner = self._collapsed_bubble.pos()
        self._collapsed_bubble.hide()
        self._run_collapsed = False
        if self._current_mode == 'run':
            self._run_toolbar.set_saved_position(corner.x(), corner.y())
            self._run_toolbar.show()
            self._run_toolbar.raise_()
            pos = self._run_toolbar.pos()
            self._on_run_toolbar_moved(pos.x(), pos.y())
        self._persist_view_state('bubble_collapsed', False)

    def _toggle_collapse_run_toolbar(self):
        """F4: 收起 / 展开"""
        if self._current_mode != 'run':
            return
        if self._run_collapsed:
            self._expand_run_toolbar()
        else:
            self._collapse_run_toolbar()

    def _on_bubble_moved(self, x: int, y: int):
        """拖动悬浮球 = 移动工具栏: 记成工具栏左上角"""
        cfg = self._scene.get_config()
        if cfg is not None:
            cfg['run_toolbar_x'] = x
            cfg['run_toolbar_y'] = y
            self._scene.save_config()

    def _on_input_tab_changed(self, tab: str):
        from core.config_manager import save_hotkeys
        save_hotkeys({'toolbar_input_tab': tab})
        if tab == 'gamepad':
            self._refresh_gamepad_assist_state()
        elif tab == 'camera':
            self._refresh_camera_assist_state()
            from engine.camera_prewarm import prewarm
            prewarm()                     # 模型和图标先准备好, 打开摄像头设置时就是齐全的

    # ── 手柄辅助输入 ──

    def _recover_hidden_controllers(self):
        try:
            from core import hidhide
            if hidhide.recover_if_needed():
                QTimer.singleShot(1200, lambda: self._toast.show_toast(
                    ui_text('已恢复上次未还原的手柄', 'Controllers left hidden last time were restored')))
        except Exception:
            logger.exception("HidHide recovery failed")

    def _gamepad_mapping_config(self) -> dict:
        from engine.gamepad_mapper import normalize_config
        cfg = self._scene.get_config() or {}
        return normalize_config(cfg.get('gamepad_mapping'))

    def _refresh_gamepad_assist_state(self):
        try:
            from core import gamepad_assist
            state = gamepad_assist.overall(gamepad_assist.driver_status())
        except Exception:
            logger.exception("Gamepad Assist status check failed")
            state = 'missing'
        self._edit_toolbar.set_gamepad_assist_state(state, self._gamepad_mapping_config()['enabled'])
        if self._current_mode != 'run':
            # 手柄辅助常驻: 编辑模式下也按当前方案开始 / 更新 / 停止接管 (运行模式由 RunController 自己同步)
            try:
                self._run_controller.sync_gamepad_assist()
            except Exception:
                logger.exception("Gamepad Assist sync failed")
        return state

    def _on_gamepad_assist_clicked(self, state: str):
        if state == 'ready':
            self._open_gamepad_mapping()
            return
        if state == 'reboot':
            from core import gamepad_install
            gamepad_install.invalidate_status_cache()
            if self._refresh_gamepad_assist_state() == 'ready':
                self._toast.show_toast(ui_text('驱动已生效，可以设置手柄映射了', 'Drivers are ready; you can map your controllers now'))
                return
        self._open_gamepad_setup()

    def _open_gamepad_setup(self):
        telemetry.feature('gamepad.setup')
        if self._dlg_gp_setup and self._dlg_gp_setup.isVisible():
            self._dlg_gp_setup.raise_()
            return
        from views.gamepad_assist_setup_dialog import GamepadAssistSetupDialog
        dialog = GamepadAssistSetupDialog(self)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.destroyed.connect(lambda: self._on_dialog_destroyed('_dlg_gp_setup'))
        dialog.status_changed.connect(lambda _state: self._refresh_gamepad_assist_state())
        self._dlg_gp_setup = dialog
        dialog.show()

    def _open_gamepad_mapping(self, gyro: bool = False):
        """手柄设置 / 陀螺仪设置: 同一份 gamepad_mapping, 同一时间只开一个, 避免互相覆盖。"""
        telemetry.feature('gamepad.gyro' if gyro else 'gamepad.mapping')
        from views.gamepad_mapping_dialog import GamepadMappingDialog
        from views.gyro_dialog import GyroSettingsDialog
        cls = GyroSettingsDialog if gyro else GamepadMappingDialog
        current = self._dlg_gp_mapping
        if current and current.isVisible():
            if type(current) is cls:
                current.raise_()
                return
            current.reject()
        from engine.gamepad_engine import GamepadEngine
        engine = GamepadEngine._instance
        virtual_key = engine.probe_virtual_key() if engine is not None else None
        cfg = self._scene.get_config() or {}
        dialog = cls(self._gamepad_mapping_config(), self,
                     xmacros=cfg.get('xmacros', []), virtual_key=virtual_key)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.destroyed.connect(lambda: self._on_dialog_destroyed('_dlg_gp_mapping'))
        dialog.saved.connect(self._on_gamepad_mapping_saved)
        self._dlg_gp_mapping = dialog
        dialog.show()

    def _on_gamepad_mapping_saved(self, mapping: dict):
        cfg = self._scene.get_config()
        if cfg is None:
            return
        cfg['gamepad_mapping'] = mapping
        self._scene.save_config()
        self._refresh_gamepad_assist_state()
        logger.info("Gamepad mapping saved: enabled=%s, %d controller(s)",
                    mapping.get('enabled'), len(mapping.get('controllers', {})))

    def _sync_run_status(self):
        """运行工具栏第一行四个胶囊: 本方案没设置 → 灰色 (提示原因); 否则 开 = 本次运行在输出。"""
        cfg = self._scene.get_config() or {}
        rc = self._run_controller
        bar = self._run_toolbar
        from core import keyboard_hook, voice_library
        # 语音: 有口令就可用; 开 = 引擎在跑且没暂停 (没在跑时点一下会启动)
        has_voice = voice_library.has_commands(cfg)
        bar.set_assist('voice', self._voice_active and not rc.assist_paused('voice'), has_voice,
                       ui_text('本方案还没有配语音口令（在编辑模式的「语音」里设置）',
                               'This profile has no voice phrases yet (set them up in edit mode)'))
        # 键盘辅助: 方案启用且有映射; 开 = 没被 F2 / 胶囊临时关掉
        mode = 'zone' if cfg.get('key_remap_mode') == 'zone' else 'single'
        if not cfg.get('key_remap_enabled', True):
            reason = ui_text('本方案没有启用键盘辅助（在「我的键盘」里打开）',
                             'Keyboard Assist is off for this profile (turn it on in My Keyboard)')
        else:
            reason = ui_text('本方案还没有设置键盘映射（单键 / 区域映射）',
                             'This profile has no key mapping yet (single-key / zone)')
        bar.set_assist('keyboard', rc.key_remap_active, keyboard_hook.has_remaps(), reason, mode)
        # 手柄 / 摄像头辅助: 本次运行真的在工作才可用; 开 = 没暂停
        from engine.camera_assist_runtime import CameraAssistRuntime
        from engine.gamepad_assist_runtime import GamepadAssistRuntime
        if GamepadAssistRuntime.wanted(cfg.get('gamepad_mapping')):
            reason = ui_text('手柄辅助没有启动（驱动没装好或启动失败）',
                             'Gamepad Assist did not start (drivers missing or start failed)')
        else:
            reason = ui_text('本方案没有启用手柄辅助（在「手柄设置」里打开）',
                             'Gamepad Assist is off for this profile (turn it on in Gamepad Settings)')
        bar.set_assist('gamepad', not rc.assist_paused('gamepad'), rc.gamepad_assist_active, reason)
        if CameraAssistRuntime.wanted(cfg.get('camera_assist')):
            reason = ui_text('摄像头辅助没有启动（组件没装或摄像头打不开）',
                             'Camera Assist did not start (add-on missing or camera unavailable)')
        else:
            reason = ui_text('本方案没有启用摄像头辅助（在「摄像头设置」里打开）',
                             'Camera Assist is off for this profile (turn it on in Camera Setup)')
        bar.set_assist('camera', not rc.assist_paused('camera'), rc.camera_assist_active, reason)

    def _on_assist_clicked(self, name: str):
        """运行工具栏胶囊: 本次运行暂停 / 恢复 (只切断输出, 不改方案设置)"""
        if self._current_mode != 'run':
            return
        if name == 'voice':
            self._toggle_voice()
            return
        if name == 'keyboard':
            self._toggle_key_remap_from_toolbar()
            return
        paused = not self._run_controller.assist_paused(name)
        self._run_controller.set_assist_paused(name, paused)
        logger.info("Assist %s %s for this run", name, 'paused' if paused else 'resumed')
        self._sync_run_status()

    def _toggle_key_remap_from_toolbar(self):
        """运行工具栏「键盘辅助 [F2]」: 与 F2 快捷键相同; 方案里没有映射时给个提示。"""
        from core import keyboard_hook
        if not keyboard_hook.has_remaps():
            if not (self._scene.get_config() or {}).get('key_remap_enabled', True):
                self._toast.show_toast(ui_text('当前方案没有启用键盘辅助（在「我的键盘」里打开）',
                                               'Keyboard Assist is off for this profile (turn it on in My Keyboard)'))
            else:
                self._toast.show_toast(ui_text('当前方案还没有设置键盘辅助（单键 / 区域映射）',
                                               'This profile has no Keyboard Assist mapping yet'))
            return
        self._run_controller.toggle_key_remap()

    def _on_gamepad_assist_message(self, reason: str):
        text = {
            'drivers': ui_text('手柄辅助输入需要先安装驱动，本次运行未启用',
                               'Gamepad Assist needs its drivers; it is off for this run'),
            'failed': ui_text('手柄辅助输入未能启动，真手柄保持原样',
                              'Gamepad Assist could not start; your controllers are unchanged'),
            'replug': ui_text('真手柄已隐藏。如果游戏是在进入运行模式之前打开的，\n'
                              '请重新插拔手柄（蓝牙手柄关机再开）或重启游戏，否则摇杆会重复输入',
                              'Controllers are hidden. If the game was opened before run mode,\n'
                              're-plug the controller (or switch a wireless one off and on) or '
                              'restart the game, otherwise the stick acts twice'),
        }.get(reason)
        if text:
            # 重新插拔的提示较长, 多留几秒
            self._toast.show_toast(text, 5000 if reason == 'replug' else 1500)

    # ── 摄像头辅助 ──

    def _camera_assist_config(self) -> dict:
        from engine.camera_mapper import normalize_config
        cfg = self._scene.get_config() or {}
        return normalize_config(cfg.get('camera_assist'))

    def _refresh_camera_assist_state(self):
        try:
            from core import addons
            state = addons.status('video-assist')
        except Exception:
            logger.exception("Camera Assist status check failed")
            state = 'missing'
        camera = self._camera_assist_config()
        self._edit_toolbar.set_camera_assist_state(state, camera['enabled'])
        self._edit_toolbar.set_camera_mode(camera['mode'])
        return state

    def _on_camera_mode_changed(self, mode: str):
        """工具栏「一直响应 | 复合操作」: 写进当前方案的 camera_assist.mode。"""
        cfg = self._scene.get_config()
        if cfg is None:
            return
        camera = dict(cfg.get('camera_assist') or {})
        camera['mode'] = mode
        cfg['camera_assist'] = camera
        self._scene.save_config()
        telemetry.feature(f'camera.mode.{mode}')
        logger.info("Camera Assist mode: %s", mode)

    def _open_camera_mode_help(self):
        from views.camera_mode_help import CameraModeHelp
        CameraModeHelp(self).show()

    def _on_camera_assist_clicked(self, state: str):
        if self._refresh_camera_assist_state() == 'ready':
            self._open_camera_setup()
        else:
            self._open_camera_addon()

    def _open_camera_addon(self):
        """下载 / 更新摄像头辅助组件 (补充包)。"""
        telemetry.feature('camera.addon')
        if self._dlg_cam_addon and self._dlg_cam_addon.isVisible():
            self._dlg_cam_addon.raise_()
            return
        from views.camera_addon_dialog import CameraAddonDialog
        dialog = CameraAddonDialog(self)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.destroyed.connect(lambda: self._on_dialog_destroyed('_dlg_cam_addon'))
        dialog.installed.connect(self._on_camera_addon_installed)
        self._dlg_cam_addon = dialog
        dialog.show()

    def _on_camera_addon_installed(self):
        if self._refresh_camera_assist_state() == 'ready':
            self._open_camera_setup()

    def _open_camera_setup(self):
        telemetry.feature('camera.setup')
        if self._dlg_cam_setup and self._dlg_cam_setup.isVisible():
            self._dlg_cam_setup.raise_()
            return
        from views.camera_assist_dialog import CameraAssistDialog
        cfg = self._scene.get_config() or {}
        dialog = CameraAssistDialog(self._camera_assist_config(), self, xmacros=cfg.get('xmacros', []))
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.destroyed.connect(lambda: self._on_dialog_destroyed('_dlg_cam_setup'))
        dialog.saved.connect(self._on_camera_assist_saved)
        dialog.manage_requested.connect(lambda: self._open_hotkey_settings(components=True))
        self._dlg_cam_setup = dialog
        dialog.show()

    def _on_camera_assist_saved(self, settings: dict):
        cfg = self._scene.get_config()
        if cfg is None:
            return
        # 模式由工具栏开关管: 弹窗打开期间若切换过, 保留方案里当前的值
        settings = dict(settings)
        settings['mode'] = (cfg.get('camera_assist') or {}).get('mode', settings.get('mode', 'combo'))
        cfg['camera_assist'] = settings
        self._scene.save_config()
        self._refresh_camera_assist_state()
        logger.info("Camera Assist saved: enabled=%s, left=%s, right=%s", settings.get('enabled'),
                    settings.get('hands', {}).get('left', {}).get('role'),
                    settings.get('hands', {}).get('right', {}).get('role'))

    def _on_voice_message(self, key: str):
        """语音引擎没能启动 / 出错: 提示原因和去哪里处理 (以前只写日志)。"""
        from views.voice2_dialogs import voice_error_text
        self._toast.show_toast(voice_error_text(key), 6000)

    def _on_camera_assist_message(self, reason: str):
        text = {
            'addon': ui_text('摄像头辅助需要先下载组件，本次运行未启用',
                             'Camera Assist needs its component; it is off for this run'),
            'camera': ui_text('摄像头打不开（可能被别的程序占用），摄像头辅助本次未启用',
                              'The camera could not be opened (maybe another app uses it); Camera Assist is off'),
            'camera-error': ui_text('摄像头出错，摄像头辅助可能已停止工作',
                                    'Camera error; Camera Assist may have stopped working'),
            'failed': ui_text('摄像头辅助未能启动', 'Camera Assist could not start'),
        }.get(reason)
        if text:
            self._toast.show_toast(text)

    def _persist_view_state(self, key: str, value):
        """持久化单个运行时界面状态 (折叠/工具栏隐/按键隐) 到当前 profile。"""
        cfg = self._scene.get_config()
        if cfg is not None:
            cfg[key] = value
            self._scene.save_config()

    def _set_drawn_cursor(self, on: bool):
        """on=True: 显示自绘光标 + 把真实 OS 箭头设为 BlankCursor 藏掉 (自绘光标盖在最上层);
        on=False: 停掉自绘光标 + 恢复真实箭头。
        注: 穿透(click-through)模式下光标属于下层游戏, 这里藏不掉 — 仅对非穿透/编辑模式生效。
        """
        if on:
            self.viewport().setCursor(Qt.CursorShape.BlankCursor)
        else:
            self.viewport().setCursor(Qt.CursorShape.ArrowCursor)
        self._pointer_controller.set_drawn(on)

    def _toggle_cursor_visibility(self):
        """F3 / 光标按钮 → 切换自绘光标显隐 (per-profile 持久化)。"""
        if self._current_mode != 'run':
            return
        self._cursor_visible = not self._cursor_visible
        self._set_drawn_cursor(self._cursor_visible)
        self._run_toolbar.update_cursor_state(self._cursor_visible)
        self._persist_view_state('cursor_visible', self._cursor_visible)

    def _on_pt_clicked(self, mode):
        """工具栏穿透按钮点击 → 同步 manager + toolbar + 光标"""
        self._pt_manager.set_mode(mode)
        self._run_toolbar.update_pt_mode(mode)
        # 同步虚拟光标类型 + 应用当前形状对应类型的 style
        cursor_type = self._PT_CURSOR_MAP.get(mode, 'cursor')
        self._virtual_cursor.apply_shape_and_style(
            self._cursor_shape, self._active_cursor_map(), cursor_type)

    def _toggle_buttons_visibility(self):
        """隐藏/显示所有按钮（含轮盘扇区和圆环 — 匹配原版 toggle_buttons_visibility）"""
        self._buttons_hidden = not self._buttons_hidden
        for item in self._scene.button_items:
            item.setVisible(not self._buttons_hidden)
        # 轮盘扇区也参与隐藏 (原版: self.buttons_hidden 影响整个 handle_run_interaction)
        for item in self._scene.wheel_items:
            if self._buttons_hidden:
                item.setVisible(False)
            else:
                item.setVisible(self._scene.wheel_visible)
        for item in self._scene.outer_wheel_items:
            if self._buttons_hidden:
                item.setVisible(False)
            else:
                item.setVisible(self._scene.wheel_visible)
        if self._buttons_hidden:
            if self._scene.ring_item:
                self._scene.ring_item.setVisible(False)
            if self._scene.inner_ring_item:
                self._scene.inner_ring_item.setVisible(False)
            for it in self._scene.center_ring_sector_items:
                it.setVisible(False)
            for it in self._scene.inner_ring_sector_items:
                it.setVisible(False)
        else:
            self._scene._update_ring_visibility()
        # F7 只藏按键, 光标只听 F3 (cursor_visible): 游戏藏起/锁住系统光标时自绘光标是唯一能看到的
        # 指针, 跟着藏掉就找不到鼠标、也够不到运行工具栏 (锁中心的游戏由独立指针处理, 不再抖)。
        self._run_toolbar.update_buttons_visibility(self._buttons_hidden)
        self._persist_view_state('buttons_hidden', self._buttons_hidden)

    @staticmethod
    def _check_microphone() -> bool:
        """检测是否有可用的麦克风输入设备（sounddevice 优先，pyaudio 回退）"""
        try:
            import sounddevice as sd
            devs = sd.query_devices()
            return any(d.get('max_input_channels', 0) > 0 for d in devs)
        except ImportError:
            pass
        try:
            import pyaudio
            pa = pyaudio.PyAudio()
            for i in range(pa.get_device_count()):
                if pa.get_device_info_by_index(i).get('maxInputChannels', 0) > 0:
                    pa.terminate()
                    return True
            pa.terminate()
            return False
        except Exception:
            return False

    def _toggle_voice(self):
        """运行模式中切换语音识别开关"""
        config = self._scene.get_config() or {}
        from core import voice_library
        has_commands = voice_library.has_commands(config)

        if self._voice_active:
            # 语音在跑: 只暂停 / 恢复输出 (麦克风照常听, 不重启引擎)
            paused = not self._run_controller.assist_paused('voice')
            self._run_controller.set_assist_paused('voice', paused)
            self._sync_run_status()
            from core.focus_debug import format_foreground
            logger.info("Voice %s | %s", 'paused' if paused else 'resumed', format_foreground())
        else:
            # 开启语音 — 检查是否有配置指令
            if not has_commands:
                self._toast.show_toast(t("voice.error_no_commands"))
                logger.warning("Voice toggle: no commands configured")
                return
            # 检查麦克风
            if not self._check_microphone():
                self._toast.show_toast(t("voice_dialog.mic_not_found"))
                logger.warning("Voice toggle: no microphone detected")
                return
            if not self._voice2_lang_ok(config):
                return
            voice_config = voice_library.runtime_config(config)
            self._run_controller._start_voice(voice_config)
            self._run_controller.set_assist_paused('voice', False)
            self._voice_active = True
            self._run_inputs.add('voice')
            self._sync_run_status()
            from core.focus_debug import format_foreground
            logger.info("Voice ON | %s | %d commands | %s", voice_config.get('voice_mode'),
                        len(voice_config.get('voice_commands', [])), format_foreground())

    def _toggle_auto_center(self):
        """切换自动回中"""
        self._run_controller.auto_center = not self._run_controller.auto_center
        self._run_toolbar.update_auto_center(self._run_controller.auto_center)

    def eventFilter(self, obj, event):
        if obj is getattr(self, '_virtual_keyboard', None):
            if event.type() in (QEvent.Type.Show, QEvent.Type.Hide):
                self._edit_toolbar.set_keyboard_visible(event.type() == QEvent.Type.Show)
        return super().eventFilter(obj, event)

    def _toggle_soft_keyboard(self):
        """切换软键盘 — 吸附在当前活动工具栏上方 (匹配原版 toggle_soft_keyboard)"""
        if self._virtual_keyboard.isVisible():
            self._virtual_keyboard.hide()
        else:
            # 绑定到当前可见的工具栏
            toolbar = (self._run_toolbar if self._current_mode == 'run'
                       else self._edit_toolbar)
            self._virtual_keyboard.position_above_toolbar(toolbar)
            self._virtual_keyboard.show()

    def _sync_keyboard_to_toolbar(self):
        """工具栏拖拽时同步软键盘位置"""
        if self._virtual_keyboard.isVisible():
            self._virtual_keyboard.position_above_toolbar()

    def _on_run_toolbar_moved(self, x, y):
        """运行工具栏拖拽结束 → 将位置持久化到 config"""
        if self._scene.get_config():
            self._scene.get_config()['run_toolbar_x'] = x
            self._scene.get_config()['run_toolbar_y'] = y

    # ── 模拟模式 (键盘 / 手柄) ──

    def _on_sim_mode_change_requested(self, mode: str):
        """工具栏请求切换模式。切到 gamepad 时:
           - READY_OK → 静默切换 (无弹窗)
           - 任何需要用户决策的状态 (要装/更新/损坏/需重启) → 弹窗
        """
        if mode == self._sim_mode:
            return
        if mode == 'gamepad':
            from core.gamepad_install import detect_status, Status
            st, _ = detect_status()
            if st != Status.READY_OK:
                from views.gamepad_install_dialog import GamepadInstallDialog
                dlg = GamepadInstallDialog(self)
                ok = (dlg.exec() == dlg.DialogCode.Accepted)
                self._gamepad_install_seen = True
                if not ok:
                    self._persist_sim_mode_flags()
                    return
                # 安装/检测期间 app 进程一直跑, 之前 import 失败的缓存要清掉
                # 否则 GamepadEngine.get() 直接返回 None, 用户得重启 app 才能用
                from engine.gamepad_engine import retry_import
                retry_import()
            else:
                self._gamepad_install_seen = True
        # 应用并持久化
        self._sim_mode = mode
        self._edit_toolbar.set_sim_mode(mode)
        self._persist_sim_mode_flags()

    # ── 手柄模式三类按钮添加 ──

    def _on_add_gp_button(self):
        """添加手柄键 — 调 scene factory, 创建 TouchButtonItem (btn_type=gp_button)"""
        item = self._scene.add_gp_button()
        if item:
            item.setOpacity(self._current_opacity)
            self._wire_single_item(item)

    def _on_add_gp_stick(self):
        """添加摇杆 — 调 scene factory, 创建 GpStickItem"""
        item = self._scene.add_gp_stick()
        if item:
            item.setOpacity(self._current_opacity)

    def _on_gp_wheel_toggle(self):
        """方向盘 toggle (单例) — 有就删, 没就建; 同步 toolbar 状态"""
        visible = self._scene.toggle_gp_wheel()
        # toggle 操作刚翻了 toolbar 状态, 但 scene 才是真相, 这里用 set_xxx_state 强同步
        self._edit_toolbar.set_gp_wheel_state(visible)
        if visible:
            wheel = self._scene.get_gp_wheel_item()
            if wheel:
                wheel.setOpacity(self._current_opacity)
                wheel.apply_style(self._wheel_style)
        self._scene.save_config()

    def _apply_wheel_style_to_current_item(self):
        """把当前 wheel_style 应用到 (可能存在的) gp_wheel item; 设置改动 & profile 加载后调"""
        wheel = self._scene.get_gp_wheel_item()
        if wheel:
            wheel.apply_style(self._wheel_style)

    def _resolve_sim_mode_from_profile(self, hotkeys: dict) -> str:
        """从当前 profile 读 sim_mode; 无则回退老 hotkeys (迁移), 仍无则 'keyboard'。
        若走了迁移, 顺手写回 profile config, 下次 save 即落盘。"""
        cfg = self._scene.get_config() or {}
        sm = cfg.get('sim_mode')
        if sm in ('keyboard', 'gamepad'):
            return sm
        legacy = (hotkeys or {}).get('sim_mode')
        if legacy in ('keyboard', 'gamepad'):
            cfg['sim_mode'] = legacy  # 写回, 后续保存到 profile
            return legacy
        return 'keyboard'

    def _active_cursor_map(self):
        """当前激活形状对应的样式集 (ball → ball_styles, 否则 cursor_styles)。"""
        return self._ball_styles if self._cursor_shape == 'ball' else self._cursor_styles

    def _resolve_appearance_from_profile(self, hotkeys: dict):
        """从当前 profile 读 wheel_style + cursor_styles; 无则回退老 hotkeys (一次性迁移),
        若迁移了就写回 profile config, 下次 save 落盘。"""
        from core.constants import (DEFAULT_CURSOR_STYLES, DEFAULT_WHEEL_STYLE,
                                     DEFAULT_BALL_STYLES, DEFAULT_CURSOR_SHAPE)
        cfg = self._scene.get_config() or {}
        # wheel_style
        ws = cfg.get('wheel_style')
        if not isinstance(ws, dict):
            legacy = (hotkeys or {}).get('wheel_style')
            if isinstance(legacy, dict):
                ws = legacy
                cfg['wheel_style'] = ws
            else:
                ws = dict(DEFAULT_WHEEL_STYLE)
        self._wheel_style = ws
        # cursor_styles
        cs = cfg.get('cursor_styles')
        if not isinstance(cs, dict):
            legacy = (hotkeys or {}).get('cursor_styles')
            if isinstance(legacy, dict):
                cs = legacy
                cfg['cursor_styles'] = cs
            else:
                cs = dict(DEFAULT_CURSOR_STYLES)
        self._cursor_styles = cs
        # ball_styles (圆球配色) — 同 cursor_styles 的 profile→全局→默认 解析
        bs = cfg.get('ball_styles')
        if not isinstance(bs, dict):
            legacy = (hotkeys or {}).get('ball_styles')
            if isinstance(legacy, dict):
                bs = legacy
                cfg['ball_styles'] = bs
            else:
                bs = {k: dict(v) for k, v in DEFAULT_BALL_STYLES.items()}
        self._ball_styles = bs
        # cursor_shape (激活形状)
        sh = cfg.get('cursor_shape')
        if sh not in ('arrow', 'ball'):
            legacy = (hotkeys or {}).get('cursor_shape')
            sh = legacy if legacy in ('arrow', 'ball') else DEFAULT_CURSOR_SHAPE
            cfg['cursor_shape'] = sh
        self._cursor_shape = sh
        # button_colors (各组按钮基色) — profile→全局→None(默认)
        bc = cfg.get('button_colors')
        if not isinstance(bc, dict):
            legacy = (hotkeys or {}).get('button_colors')
            bc = legacy if isinstance(legacy, dict) else None
            if bc is not None:
                cfg['button_colors'] = bc
        self._button_colors = bc

    def _apply_appearance_to_items(self):
        """把当前 _wheel_style / _cursor_styles 推给场景里的 item (清缓存 + apply);
        顺手镜像到 hotkeys.json, 让设置弹窗下次打开能看到当前 profile 的真值"""
        from scene.virtual_cursor_item import clear_cursor_render_cache
        from scene.gp_wheel_item import clear_wheel_render_cache
        clear_cursor_render_cache()
        clear_wheel_render_cache()
        cur_type = getattr(self._virtual_cursor, '_cursor_type', 'cursor')
        try:
            self._virtual_cursor.apply_shape_and_style(
                self._cursor_shape, self._active_cursor_map(), cur_type)
        except Exception as e:
            logger.warning(f"apply cursor styles 失败: {e}")
        self._apply_wheel_style_to_current_item()
        # 按钮配色: 设进运行时主题 + 重绘所有场景 item
        try:
            from core import button_theme
            button_theme.set_button_colors(self._button_colors)
            button_theme.set_wheel_color((self._wheel_style or {}).get('color'))
            self._scene.update()
        except Exception as e:
            logger.warning(f"apply button colors 失败: {e}")
        # 镜像到 hotkeys (设置弹窗读 hotkeys)
        try:
            from core.config_manager import save_hotkeys
            save_hotkeys({
                'cursor_styles': self._cursor_styles,
                'ball_styles': self._ball_styles,
                'cursor_shape': self._cursor_shape,
                'wheel_style': self._wheel_style,
                'button_colors': self._button_colors,
            })
        except Exception as e:
            logger.warning(f"mirror 外观到 hotkeys 失败: {e}")

    def _persist_appearance_to_profile(self):
        """改了 wheel_style / cursor_styles 后写回 active profile"""
        try:
            cfg = self._scene.get_config()
            if cfg is not None:
                cfg['wheel_style'] = self._wheel_style
                cfg['cursor_styles'] = self._cursor_styles
                cfg['ball_styles'] = self._ball_styles
                cfg['cursor_shape'] = self._cursor_shape
                cfg['button_colors'] = self._button_colors
                self._scene.save_config()
        except Exception as e:
            logger.warning(f"保存外观到 profile 失败: {e}")

    def _persist_sim_mode_flags(self):
        """sim_mode 写到当前 profile, gamepad_install_seen 仍走全局 hotkeys。"""
        try:
            cfg = self._scene.get_config()
            if cfg is not None:
                cfg['sim_mode'] = self._sim_mode
                self._scene.save_config()
        except Exception as e:
            logger.warning(f"保存 sim_mode 到 profile 失败: {e}")
        try:
            from core.config_manager import save_hotkeys
            save_hotkeys({'gamepad_install_seen': self._gamepad_install_seen})
        except Exception as e:
            logger.warning(f"保存 gamepad_install_seen 失败: {e}")

    # ── 编辑操作 ──

    def _on_add_button(self):
        """工具栏添加按钮"""
        item = self._scene.add_button()
        if item:
            item.setOpacity(self._current_opacity)
            self._wire_single_item(item)

    def _on_add_center_band(self):
        """工具栏添加回中带"""
        item = self._scene.add_center_band()
        if item:
            item.setOpacity(self._current_opacity)
            self._wire_single_item(item)

    def _on_add_profile_switch(self):
        item = self._scene.add_profile_switch()
        item.setOpacity(self._current_opacity)
        self._wire_single_item(item)
        self._scene.save_config()

    def _on_toggle_wheel(self):
        """切换轮盘显示"""
        visible = self._scene.toggle_wheel()
        # Bug 8 fix: 同步工具栏轮盘按钮状态
        self._edit_toolbar.set_wheel_state(visible)

    def _on_scene_scale_changed(self, percent: int):
        """场景缩放滑块回调 — view.setTransform, 不动按钮数据"""
        self.set_scene_scale(percent / 100.0)

    def set_scene_scale(self, scale: float):
        """应用场景缩放: view 层 transform + 持久化到 config"""
        from PyQt6.QtGui import QTransform
        scale = max(SCENE_SCALE_MIN, min(SCENE_SCALE_MAX, float(scale)))
        self._scene_scale = scale
        self.setTransform(QTransform().scale(scale, scale))
        # setTransform 从原点缩放, 需手动把场景中心对齐到视口中心,
        # 否则 <100% 时场景偏左上、>100% 时中心十字偏移到右下
        self.centerOn(self._scene.sceneRect().center())
        if self._scene.get_config():
            self._scene.get_config()['scene_scale'] = scale

    def _on_opacity_changed(self, value):
        """编辑模式背景透明度调整 — 仅影响按钮/轮盘，不影响虚拟光标"""
        # value: 0.1 ~ 0.9 (来自滑块 10%-90%)
        self._apply_item_opacity(value)
        # 持久化到 config（下次 save_config 时写入文件）
        if self._scene.get_config():
            self._scene.get_config()['transparency'] = value

    def _iter_interactive_items(self):
        """按钮 + 轮盘全部可交互 item (不含虚拟光标/进度条)"""
        scene = self._scene
        yield from scene.button_items
        yield from scene.wheel_items
        yield from scene.outer_wheel_items
        if scene.ring_item:
            yield scene.ring_item
        if scene.inner_ring_item:
            yield scene.inner_ring_item
        yield from scene.center_ring_sector_items
        yield from scene.inner_ring_sector_items

    def _on_moba_lock_changed(self, item):
        """MOBA 施法锁定: 其他按钮按该按钮设定的亮度变暗 + 屏幕边缘蓝框; 解除时恢复。"""
        self._moba_lock_item = item
        if item is None:
            self._apply_item_opacity(self._current_opacity)
        else:
            dim = max(0, min(100, getattr(item.data, 'moba_dim', 20))) / 100.0
            for other in self._iter_interactive_items():
                other.setOpacity(self._current_opacity if other is item
                                 else self._current_opacity * dim)
        self.viewport().update()

    def drawForeground(self, painter, rect):
        super().drawForeground(painter, rect)
        if self._moba_lock_item is None:
            return
        from PyQt6.QtGui import QPen, QColor
        painter.save()
        painter.resetTransform()
        painter.setPen(QPen(QColor('#0284C7'), 4))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(self.viewport().rect().adjusted(2, 2, -3, -3))
        painter.restore()

    def _apply_item_opacity(self, value):
        """对按钮和轮盘设置透明度，虚拟光标和进度条保持完全不透明"""
        self._current_opacity = value
        for item in self._scene.button_items:
            item.setOpacity(value)
        for item in self._scene.wheel_items:
            item.setOpacity(value)
        for item in self._scene.outer_wheel_items:
            item.setOpacity(value)
        if self._scene.ring_item:
            self._scene.ring_item.setOpacity(value)
        if self._scene.inner_ring_item:
            self._scene.inner_ring_item.setOpacity(value)
        for it in self._scene.center_ring_sector_items:
            it.setOpacity(value)
        for it in self._scene.inner_ring_sector_items:
            it.setOpacity(value)

    # ── 弹窗 ──

    def _open_button_editor(self, item):
        """打开按钮编辑弹窗 — 按 btn_type 派发: 回中带 / 摇杆 / 方向盘 / 其他 (kb + gp_btn)
        防重复: 每个 item 已有未关闭的编辑弹窗 → 直接 raise 不新建"""
        telemetry.feature('button.editor')
        # 重复打开保护 (双击多次/事件 race 都会触发)
        existing = getattr(item, '_editor_dialog', None)
        if existing is not None:
            try:
                if existing.isVisible():
                    existing.raise_()
                    existing.activateWindow()
                    return
            except (RuntimeError, AttributeError):
                # 弹窗 C++ 侧已删, attr 还在; 继续走新建流程
                pass

        def _register(dialog):
            """把新建的 dialog 绑到 item, 关闭时自动清空"""
            item._editor_dialog = dialog
            dialog.destroyed.connect(
                lambda _=None, _it=item: setattr(_it, '_editor_dialog', None))

        if getattr(item.data, 'btn_type', '') == 'profile_switch':
            from core.config_manager import list_profiles
            from views.profile_switch_dialog import ProfileSwitchDialog
            dialog = ProfileSwitchDialog(item, self, profiles=list_profiles())
            dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
            dialog.saved.connect(self._on_button_saved)
            dialog.deleted.connect(self._on_button_deleted)
            dialog.copied.connect(self._on_button_copied)
            _register(dialog)
            dialog.show()
            return

        if hasattr(item.data, 'btn_type') and item.data.btn_type == BTN_TYPE_CENTER_BAND:
            targets = self._scene.list_recenter_targets()
            dialog = CenterBandDialog(item, self, recenter_targets=targets)
            dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
            dialog.deleted.connect(lambda it: self._on_button_deleted(it))
            dialog.copied.connect(lambda it: self._on_button_copied(it))
            dialog.saved.connect(lambda it: self._on_button_saved(it))
            _register(dialog)
            dialog.show()
            return
        # 摇杆: 左右双栏编辑器 (参数 + 鼠标动作; 右栏 gp 键 + gp 宏)
        from core.constants import BTN_TYPE_GP_STICK, BTN_TYPE_GP_WHEEL
        if hasattr(item.data, 'btn_type') and item.data.btn_type == BTN_TYPE_GP_STICK:
            from views.gp_stick_editor_dialog import GpStickEditorDialog
            cfg = self._scene.get_config()
            xmacros = cfg.get('xmacros', [])
            apps = cfg.get('apps', [])
            dialog = GpStickEditorDialog(item, self, xmacros=xmacros, apps=apps)
            dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
            dialog.xmacros_changed.connect(self._on_xmacros_changed)
            dialog.apps_changed.connect(self._on_apps_changed)
            dialog.saved.connect(lambda it: self._on_button_saved(it))
            dialog.deleted.connect(lambda it: self._on_button_deleted(it))
            dialog.copied.connect(lambda it: self._on_button_copied(it))
            _register(dialog)
            dialog.show()
            return
        # 方向盘: 单栏编辑器 (参数 + LT/RT 模式), 删除时同步 toolbar toggle
        if hasattr(item.data, 'btn_type') and item.data.btn_type == BTN_TYPE_GP_WHEEL:
            from views.gp_wheel_editor_dialog import GpWheelEditorDialog
            dialog = GpWheelEditorDialog(item, self)
            dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
            dialog.saved.connect(lambda it: self._on_button_saved(it))
            dialog.deleted.connect(lambda it: self._on_gp_wheel_deleted(it))
            _register(dialog)
            dialog.show()
            return
        cfg = self._scene.get_config()
        xmacros = cfg.get('xmacros', [])
        apps = cfg.get('apps', [])
        dialog = ButtonEditorDialog(item, self, xmacros=xmacros, apps=apps)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.xmacros_changed.connect(self._on_xmacros_changed)
        dialog.apps_changed.connect(self._on_apps_changed)
        dialog.saved.connect(lambda data: self._on_button_saved(item))
        dialog.deleted.connect(lambda it: self._on_button_deleted(it))
        dialog.copied.connect(lambda it: self._on_button_copied(it))
        dialog.config_brush_requested.connect(self._open_config_brush)
        _register(dialog)
        dialog.show()

    # ── 配置刷 (编辑器「复制配置」) ──
    def _open_config_brush(self, source_item=None):
        if self._current_mode != 'edit':
            return
        self._close_config_brush()
        from views.config_brush_panel import ConfigBrushPanel
        telemetry.feature('button.config_brush')
        panel = ConfigBrushPanel(self, self._scene, preselect=source_item, keep_below=self._edit_toolbar)
        panel.closed.connect(lambda: setattr(self, '_config_brush', None))
        self._config_brush = panel
        panel.show()

    def _close_config_brush(self):
        panel = getattr(self, '_config_brush', None)
        self._config_brush = None
        if panel is not None:
            try:
                panel.close()
            except RuntimeError:
                pass

    def _on_button_saved(self, item):
        """按钮编辑保存后"""
        item.update()
        self._scene.save_config()

    def _on_button_deleted(self, item):
        """按钮删除后 (方案切换按钮: 所有方案里都删掉, 编辑弹窗里已确认过)"""
        if getattr(item.data, 'btn_type', '') == 'profile_switch':
            from core.profile_switch import delete_switch
            delete_switch(item.data.switch_id)
        self._scene.delete_button(item)
        self._scene.save_config()

    def _on_gp_wheel_deleted(self, item):
        """方向盘从编辑器删除 — 同步 toolbar toggle 灰回去"""
        self._scene.delete_button(item)
        self._edit_toolbar.set_gp_wheel_state(False)
        self._scene.save_config()

    def _on_button_copied(self, item):
        """按钮复制后"""
        new_item = self._scene.copy_button(item)
        if new_item:
            self._wire_single_item(new_item)
            self._scene.save_config()

    def _on_macros_changed(self, macros_list):
        """键盘宏列表变更 → 写入 config 并保存"""
        if self._scene.get_config() is not None:
            self._scene.get_config()['macros'] = macros_list
            self._scene.save_config()
            logger.info("Macros updated: %d macros", len(macros_list))

    def _on_gp_macros_changed(self, gp_macros_list):
        """手柄宏列表变更 → 写入 config 并保存"""
        if self._scene.get_config() is not None:
            self._scene.get_config()['gp_macros'] = gp_macros_list
            self._scene.save_config()
            logger.info("GP Macros updated: %d macros", len(gp_macros_list))

    def _on_xmacros_changed(self, xmacros_list):
        """统一混合宏池变更 → 写入 config 并保存"""
        if self._scene.get_config() is not None:
            self._scene.get_config()['xmacros'] = xmacros_list
            self._scene.save_config()
            logger.info("XMacros updated: %d macros", len(xmacros_list))

    def _on_apps_changed(self, apps_list):
        """应用池变更 → 写入 config 并保存"""
        if self._scene.get_config() is not None:
            self._scene.get_config()['apps'] = apps_list
            self._scene.save_config()
            logger.info("Apps updated: %d apps", len(apps_list))

    def _on_dialog_destroyed(self, attr_name):
        """弹窗销毁时清理引用的统一槽方法"""
        setattr(self, attr_name, None)

    def _open_profile_manager(self):
        """打开方案管理弹窗"""
        telemetry.feature('profiles')
        if self._dlg_profile and self._dlg_profile.isVisible():
            self._dlg_profile.raise_()
            self._dlg_profile.activateWindow()
            return
        dialog = ProfileManagerDialog(self)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.destroyed.connect(lambda: self._on_dialog_destroyed('_dlg_profile'))
        dialog.profile_switched.connect(self._on_profile_switched)
        dialog.profile_renamed.connect(self._on_profile_renamed)
        self._dlg_profile = dialog
        dialog.show()

    def _on_profile_renamed(self, old, new):
        """当前方案被改名: 名字跟上 (方案切换按钮按方案名决定在哪里显示)。"""
        if old != self._profile_name:
            return
        self._profile_name = new
        self._scene.profile_name = new
        self._edit_toolbar.set_profile_name(new)
        self._run_toolbar.set_profile_name(new)

    def _on_profile_switched(self, name, config=None, save_current=True):
        """方案切换"""
        self._close_config_brush()
        # 保存当前方案
        if save_current:
            self._scene.save_config()
        # Bug 1 fix: 更新索引文件中的活跃方案名（必须在保存旧方案之后、加载新方案之前）
        set_active_profile(name)
        # 清空场景中的按钮
        for item in list(self._scene.button_items):
            if hasattr(item, '_hover_sm'):
                item._hover_sm.reset()
            self._scene.removeItem(item)
            item.deleteLater()
        self._scene.button_items.clear()
        # 清空轮盘
        for item in list(self._scene.wheel_items):
            item._hover_sm.reset()
            self._scene.removeItem(item)
            item.deleteLater()
        self._scene.wheel_items.clear()
        for item in list(self._scene.outer_wheel_items):
            item._hover_sm.reset()
            self._scene.removeItem(item)
            item.deleteLater()
        self._scene.outer_wheel_items.clear()
        if self._scene.ring_item:
            self._scene.ring_item._hover_sm.reset()
            self._scene.removeItem(self._scene.ring_item)
            self._scene.ring_item.deleteLater()
            self._scene.ring_item = None
        if self._scene.inner_ring_item:
            self._scene.inner_ring_item._hover_sm.reset()
            self._scene.removeItem(self._scene.inner_ring_item)
            self._scene.inner_ring_item.deleteLater()
            self._scene.inner_ring_item = None
        for it in list(self._scene.center_ring_sector_items):
            it._hover_sm.reset()
            self._scene.removeItem(it)
            it.deleteLater()
        self._scene.center_ring_sector_items.clear()
        for it in list(self._scene.inner_ring_sector_items):
            it._hover_sm.reset()
            self._scene.removeItem(it)
            it.deleteLater()
        self._scene.inner_ring_sector_items.clear()
        # 加载新方案
        if config is None:
            config = load_profile(name)
        self._profile_name = name
        saved_grid = config.get('grid_size', DEFAULT_GRID_SIZE)
        if not isinstance(saved_grid, (int, float)):
            saved_grid = DEFAULT_GRID_SIZE
        self._scene.grid_size = int(saved_grid)
        self._scene.profile_name = name
        self._scene.load_from_config(config)
        saved_scale = config.get('scene_scale', DEFAULT_SCENE_SCALE)
        if not isinstance(saved_scale, (int, float)):
            saved_scale = DEFAULT_SCENE_SCALE
        self.set_scene_scale(float(saved_scale))
        self._wire_button_signals()
        self._edit_toolbar.set_scene_scale(int(round(self._scene_scale * 100)))
        # 恢复新方案的透明度
        saved_opacity = config.get('transparency', DEFAULT_TRANSPARENCY)
        if isinstance(saved_opacity, (int, float)):
            saved_opacity = max(0.1, min(0.9, float(saved_opacity)))
        else:
            saved_opacity = DEFAULT_TRANSPARENCY
        self._apply_item_opacity(saved_opacity)
        self._edit_toolbar.set_opacity(saved_opacity)
        self._edit_toolbar.set_profile_name(name)
        self._refresh_gamepad_assist_state()
        self._refresh_camera_assist_state()
        self._refresh_voice_state()
        self._run_toolbar.set_profile_name(name)
        # 同步轮盘按钮状态到工具栏
        self._edit_toolbar.set_wheel_state(self._scene.wheel_visible)
        # 同步方向盘 toggle 状态 (profile 加载后, 若已存在 gp_wheel item 则显玫红)
        self._edit_toolbar.set_gp_wheel_state(self._scene.get_gp_wheel_item() is not None)
        # 恢复新 profile 的模拟模式 + 外观 (wheel_style + cursor_styles)
        from core.config_manager import load_hotkeys
        _hk = load_hotkeys() or {}
        new_mode = self._resolve_sim_mode_from_profile(_hk)
        if new_mode != self._sim_mode:
            self._sim_mode = new_mode
        self._edit_toolbar.set_sim_mode(self._sim_mode)
        self._resolve_appearance_from_profile(_hk)
        self._apply_appearance_to_items()
        self._scene.set_mode(self._current_mode)

    def _on_quick_profile_switch(self, data, field):
        """Switch the running layout after the input frame has finished."""
        if self._current_mode != 'run':
            return
        from copy import deepcopy
        from core.config_manager import list_profiles, _profile_path
        from core.profile_switch import select_destination
        import json
        target = select_destination(data.profile_actions.get(field),
                                    self._profile_name, list_profiles())
        if target is None:
            self._toast.show_toast(t('profile_switch.missing'))
            return
        if target == self._profile_name:
            return
        # Validate before releasing inputs or removing the current scene.
        try:
            with open(_profile_path(target), encoding='utf-8') as source:
                raw = json.load(source)
            if not isinstance(raw, dict) or not isinstance(raw.get('buttons', []), list):
                raise ValueError('Invalid profile')
            target_config = load_profile(target)
            self._scene.save_config()
        except (OSError, ValueError, TypeError):
            logger.exception('Cannot prepare profile switch to %s', target)
            self._toast.show_toast(t('profile_switch.missing'))
            return
        old_name = self._profile_name
        old_config = deepcopy(self._scene.get_config())
        buttons_hidden = self._buttons_hidden
        self._run_controller.begin_profile_switch()
        success = False
        try:
            self._on_profile_switched(target, target_config, save_current=False)
            success = True
        except Exception:
            logger.exception('Profile switch to %s failed; restoring %s', target, old_name)
            self._on_profile_switched(old_name, old_config, save_current=False)
        finally:
            self._buttons_hidden = False
            if buttons_hidden:
                self._toggle_buttons_visibility()
            cfg = self._scene.get_config()
            # Keep the current running controls; refresh commands for the destination.
            from core import voice_library
            voice_config = voice_library.runtime_config(cfg, enabled=self._voice_active)
            self._run_controller.finish_profile_switch(voice_config)
            self._sync_run_status()
            self._voice_active = bool(self._run_controller._voice_engine)
            self._sync_run_status()
            self._run_toolbar.update_buttons_visibility(self._buttons_hidden)
            self._set_drawn_cursor(self._cursor_visible)          # F7 never hides the cursor (F3 does)
        self._toast.show_toast(t('profile_switch.switched', name=self._profile_name)
                              if success else t('profile_switch.failed'))

    def _open_voice_settings(self):
        """打开语音指令设置弹窗"""
        telemetry.feature('voice.settings')
        if self._dlg_voice and self._dlg_voice.isVisible():
            self._dlg_voice.raise_()
            self._dlg_voice.activateWindow()
            return
        config = self._scene.get_config() or {}
        voice_commands = config.get('voice_commands', [])
        voice_language = config.get('voice_language', None)
        voice_mic_device = config.get('voice_mic_device', None)
        voice_auto_start = config.get('voice_auto_start', True)
        voice_chunk_size = config.get('voice_chunk_size', None)
        xmacros = config.get('xmacros', [])
        apps = config.get('apps', [])
        recenter_targets = self._scene.list_recenter_targets()
        dialog = VoiceSettingsDialog(voice_commands, voice_language, voice_mic_device, self, xmacros=xmacros, voice_auto_start=voice_auto_start, voice_chunk_size=voice_chunk_size, apps=apps, recenter_targets=recenter_targets)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.destroyed.connect(lambda: self._on_dialog_destroyed('_dlg_voice'))
        dialog.xmacros_changed.connect(self._on_xmacros_changed)
        dialog.apps_changed.connect(self._on_apps_changed)
        dialog.settings_saved.connect(self._on_voice_settings_saved)
        self._dlg_voice = dialog
        dialog.show()

    # ── 语音V2 / 语音「测试」 (2026-12-05) ──

    def _refresh_voice_state(self):
        """工具栏语音页: 当前方案用哪个版本 + 语音V2 模型包是否就绪。"""
        from core import voice_library
        try:
            from core import addons
            state = addons.status('voice-model')
        except Exception:
            logger.exception("Voice V2 status check failed")
            state = 'missing'
        cfg = self._scene.get_config() or {}
        mode = voice_library.voice_mode(cfg)
        self._edit_toolbar.set_voice_mode(mode)
        self._edit_toolbar.set_voice2_state(state)
        self._edit_toolbar.set_voice_mic(self._voice_mic_for(cfg, mode))
        return state

    @staticmethod
    def _voice_mic_for(cfg, mode):
        """语音 (v1): 本方案的 voice_mic_device; 语音V2: 语音库里的 mic (全局)。None = 系统默认。"""
        if mode == 'v2':
            from core import voice_library
            return voice_library.load().get('mic') or None
        return cfg.get('voice_mic_device') or None

    def _on_toolbar_mic_changed(self, name):
        """工具栏语音页选了麦克风: 两个版本一起改 (本方案 voice_mic_device + 语音库 mic)。"""
        from core import voice_library
        cfg = self._scene.get_config()
        if cfg is not None:
            cfg['voice_mic_device'] = name or None
            self._scene.save_config()
        lib = voice_library.load()
        lib['mic'] = name or ''
        voice_library.save(lib)
        dlg = self._dlg_voice_test
        if dlg is not None and hasattr(dlg, 'set_mic'):        # 旧版「测试」弹窗开着: 换麦克风重新开始听
            try:
                dlg.set_mic(name)
            except RuntimeError:
                pass
        logger.info("Voice microphone: %s", name or 'system default')

    def _voice2_lang_ok(self, cfg) -> bool:
        """语音V2 + 录音语言英文 + 英文包没装: 不开语音, 提示一下 (编辑模式打开语音映射时会引导下载)。"""
        from core import voice_library
        if voice_library.voice_mode(cfg or {}) != 'v2':
            return True
        lang = voice_library.current_lang()
        if voice_library.lang_ready(lang):
            return True
        self._toast.show_toast(ui_text('语音V2 英文包还没装，语音没有开启。在语音映射里可以下载。',
                                       'The Voice V2 English pack is not installed, so voice is off. Get it in Voice Mapping.'))
        logger.warning("Voice V2: recording language %s but its pack is missing; voice not started", lang)
        return False

    def _voice_share_allowed(self):
        """Official builds only: the open-source build has no server address."""
        from core import cloud
        return bool(getattr(cloud, 'BASE_URL', ''))

    def _on_voice_mode_requested(self, mode: str):
        cfg = self._scene.get_config()
        if cfg is None:
            return
        if mode == 'v2' and cfg.get('voice_mode') != 'v2':
            from core import voice_share
            if voice_share.consent() is None and self._voice_share_allowed():
                from views.voice2_dialogs import ConsentDialog
                from PyQt6.QtWidgets import QDialog
                agreed = ConsentDialog(self).exec() == QDialog.DialogCode.Accepted
                voice_share.set_consent(agreed)
                telemetry.feature('voice2.share_' + ('yes' if agreed else 'no'))
        cfg['voice_mode'] = 'v2' if mode == 'v2' else 'v1'
        self._scene.save_config()
        telemetry.feature('voice.mode_' + cfg['voice_mode'])
        if cfg['voice_mode'] != 'v2':
            self._refresh_voice_state()
            return
        if self._refresh_voice_state() != 'ready':
            self._open_voice2_download()
        if self._refresh_voice_state() == 'ready':
            from core import voice_library
            from views.voice2_dialogs import ensure_lang_pack
            lang = voice_library.current_lang()
            if lang == 'en' and not voice_library.lang_ready(lang):
                ensure_lang_pack(self, lang)          # 英文: 模组下完接着下英文包
            if not voice_library.entries_of(voice_library.load(), lang) and self._voice2_guide():
                self._open_voice2_mapping()

    def _voice2_guide(self) -> bool:
        """语音V2 新手引导 (语音库还没有口令时): 环境音 → 口令 → 批量录音。True = 接着去语音映射。"""
        from views.voice2_dialogs import VoiceOnboardingDialog
        dialog = VoiceOnboardingDialog(self)
        dialog.exec()
        telemetry.feature('voice2.guide_' + ('done' if dialog.go_mapping else 'closed'))
        return dialog.go_mapping

    def _open_voice2_download(self):
        from views.camera_addon_dialog import Voice2AddonDialog
        dialog = Voice2AddonDialog(self)
        dialog.installed.connect(self._refresh_voice_state)
        dialog.exec()
        self._refresh_voice_state()

    def _all_profile_configs(self) -> dict:
        from core.config_manager import list_profiles, load_profile, get_active_profile_name
        out = {}
        active = get_active_profile_name()
        for name in list_profiles():
            try:
                out[name] = self._scene.get_config() if name == active else load_profile(name)
            except Exception:
                logger.exception('load profile %s failed', name)
        return out

    def _open_voice_test(self, mode: str):
        telemetry.feature('voice.test_' + mode)
        if self._dlg_voice_test and self._dlg_voice_test.isVisible():
            self._dlg_voice_test.close()
        cfg = self._scene.get_config() or {}
        if mode == 'v2':
            from views.voice2_dialogs import Voice2TestDialog
            from core import voice_share
            dialog = Voice2TestDialog(cfg, self, share=voice_share.enabled() and self._voice_share_allowed())
        else:
            from views.voice_test_settings_dialog import VoiceTestSettingsDialog
            dialog = VoiceTestSettingsDialog(cfg, self)
            dialog.settings_changed.connect(self._on_voice_test_settings)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.destroyed.connect(lambda: self._on_dialog_destroyed('_dlg_voice_test'))
        self._dlg_voice_test = dialog
        dialog.show()

    def _on_voice_test_settings(self, values: dict):
        cfg = self._scene.get_config()
        if cfg is None:
            return
        for key in ('voice_mic_device', 'voice_chunk_size', 'voice_language'):
            cfg[key] = values.get(key)
        cfg['voice_language'] = cfg['voice_language'] or 'zh-CN'
        self._scene.save_config()
        self._refresh_voice_state()                 # 工具栏语音页的麦克风跟着变

    def _open_voice2_mapping(self):
        telemetry.feature('voice2.mapping')
        if self._dlg_voice2 and self._dlg_voice2.isVisible():
            self._dlg_voice2.raise_()
            return
        from core import voice_library
        from views.voice2_dialogs import ensure_lang_pack
        lang = voice_library.current_lang()           # 界面换成英文后第一次进来也会走到这里
        if lang == 'en' and not voice_library.lang_ready(lang) and not ensure_lang_pack(self, lang):
            pass                                        # 没装英文包: 直接打开, 用户可以在顶部切回中文
        elif not voice_library.entries_of(voice_library.load(), lang) and not self._voice2_guide():
            return                                      # 这个语言还没有口令: 先走新手引导
        cfg = self._scene.get_config() or {}
        from views.voice2_mapping_dialog import Voice2MappingDialog
        dialog = Voice2MappingDialog(cfg, self._all_profile_configs(), self, xmacros=cfg.get('xmacros', []),
                                     apps=cfg.get('apps', []), recenter_targets=self._scene.list_recenter_targets())
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.destroyed.connect(lambda: self._on_dialog_destroyed('_dlg_voice2'))
        dialog.xmacros_changed.connect(self._on_xmacros_changed)
        dialog.apps_changed.connect(self._on_apps_changed)
        dialog.settings_saved.connect(self._on_voice2_mapping_saved)
        self._dlg_voice2 = dialog
        dialog.show()

    def _on_voice2_mapping_saved(self):
        dialog = self.sender()
        cfg = self._scene.get_config()
        if not dialog or cfg is None:
            return
        result = dialog.get_result()
        cfg['voice2_bindings'] = result.get('voice2_bindings', {})
        cfg['voice2_phrases'] = result.get('voice2_phrases', {})            # 口令文字: 换电脑后可补录
        cfg['voice_auto_start'] = bool(result.get('voice_auto_start', True))   # 底栏「运行时启用语音」
        self._scene.save_config()
        logger.info("Voice V2 mapping saved: %d phrases", len(cfg['voice2_bindings']))

    def _open_voice2_library(self):
        telemetry.feature('voice2.library')
        from views.voice2_dialogs import LibraryDialog
        dialog = LibraryDialog(self._all_profile_configs(), self)
        dialog.exec()

    def _on_voice_settings_saved(self):
        """语音设置保存后 → 写入 config"""
        dialog = self.sender()
        if dialog and hasattr(dialog, 'get_result'):
            result = dialog.get_result()
            if self._scene.get_config():
                # 麦克风 / 识别延迟 在「测试」弹窗 (_on_voice_test_settings); 运行时启用语音 在本弹窗底栏
                self._scene.get_config()['voice_commands'] = result.get('voice_commands', [])
                self._scene.get_config()['voice_auto_start'] = bool(result.get('voice_auto_start', True))
                self._scene.get_config()['voice_enabled'] = result.get('voice_enabled', False)
                if result.get('voice_language'):          # 编辑器右上角的「识别语言」
                    self._scene.get_config()['voice_language'] = result['voice_language']
            self._scene.save_config()
            logger.info("Voice settings saved: %d commands", len(result.get('voice_commands', [])))

    def _open_key_remap(self, focus_key=None):
        """打开键盘映射弹窗 (per-profile); focus_key: 从「我的键盘」点进来的键"""
        telemetry.feature('keyboard.remap')
        if self._dlg_key_remap and self._dlg_key_remap.isVisible():
            self._dlg_key_remap.raise_()
            self._dlg_key_remap.activateWindow()
            if isinstance(focus_key, str):
                self._dlg_key_remap.focus_key(focus_key)
            return
        from views.key_remap_dialog import KeyRemapDialog
        config = self._scene.get_config() or {}
        dialog = KeyRemapDialog(
            key_remaps=config.get('key_remaps', []),
            enabled=config.get('key_remap_enabled', True),
            parent=self,
            xmacros=config.get('xmacros', []),
            apps=config.get('apps', []),
            recenter_targets=self._scene.list_recenter_targets(),
            active=config.get('key_remap_mode', 'single') != 'zone',
        )
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.destroyed.connect(lambda: self._on_dialog_destroyed('_dlg_key_remap'))
        dialog.xmacros_changed.connect(self._on_xmacros_changed)
        dialog.apps_changed.connect(self._on_apps_changed)
        dialog.settings_saved.connect(self._on_key_remap_saved)
        self._dlg_key_remap = dialog
        dialog.show()
        if isinstance(focus_key, str):
            dialog.focus_key(focus_key)

    def _keyboard_overview_args(self):
        config = self._scene.get_config() or {}
        from core.config_manager import load_hotkeys
        reserved = {str(v).strip().lower() for v in (load_hotkeys() or {}).values()
                    if isinstance(v, str) and v.strip()}
        # 「我的键盘」底栏「运行时启用键盘辅助」(运行时 F2 仍可临时关闭)
        return config.get('key_remaps', []), bool(config.get('key_remap_enabled', True)), reserved

    def _refresh_keyboard_overview(self):
        if self._dlg_keyboard and self._dlg_keyboard.isVisible():
            config = self._scene.get_config() or {}
            remaps, enabled, reserved = self._keyboard_overview_args()
            self._dlg_keyboard.set_data(remaps, enabled, reserved, config.get('key_zones', []),
                                        config.get('key_remap_mode', 'single'))

    def _open_zone_remap(self):
        """键盘辅助输入 → 区域映射 (与单键映射同款弹窗, 多键为源, 固定按住)"""
        telemetry.feature('keyboard.zones')
        if self._dlg_zone_remap and self._dlg_zone_remap.isVisible():
            self._dlg_zone_remap.raise_()
            self._dlg_zone_remap.activateWindow()
            return
        from views.zone_remap_dialog import ZoneRemapDialog
        config = self._scene.get_config() or {}
        _remaps, _enabled, reserved = self._keyboard_overview_args()
        dialog = ZoneRemapDialog(
            zones=config.get('key_zones', []), parent=self,
            xmacros=config.get('xmacros', []), apps=config.get('apps', []),
            recenter_targets=self._scene.list_recenter_targets(),
            active=config.get('key_remap_mode', 'single') == 'zone', reserved=reserved)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.destroyed.connect(lambda: self._on_dialog_destroyed('_dlg_zone_remap'))
        dialog.xmacros_changed.connect(self._on_xmacros_changed)
        dialog.apps_changed.connect(self._on_apps_changed)
        dialog.settings_saved.connect(self._on_zone_remap_saved)
        self._dlg_zone_remap = dialog
        dialog.show()

    def _on_zone_remap_saved(self):
        dialog = self.sender()
        if not (dialog and hasattr(dialog, 'get_result')):
            return
        self._on_key_zones_changed(dialog.get_result().get('key_zones', []))
        self._refresh_keyboard_overview()

    def _open_keyboard_overview(self):
        """键盘辅助输入 →「我的键盘」: 物理键盘总览, 标出运行时会改变的键"""
        telemetry.feature('keyboard.overview')
        if self._dlg_keyboard and self._dlg_keyboard.isVisible():
            self._dlg_keyboard.raise_()
            return
        from views.keyboard_overview_dialog import KeyboardOverviewDialog
        remaps, enabled, reserved = self._keyboard_overview_args()
        config = self._scene.get_config() or {}
        dialog = KeyboardOverviewDialog(remaps, enabled, reserved, parent=self,
                                        zones=config.get('key_zones', []),
                                        mode=config.get('key_remap_mode', 'single'),
                                        xmacros=config.get('xmacros', []))
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.destroyed.connect(lambda: self._on_dialog_destroyed('_dlg_keyboard'))
        dialog.key_clicked.connect(lambda name: self._open_key_remap(focus_key=name))
        dialog.open_remap.connect(lambda: self._open_key_remap())
        dialog.open_zone_remap.connect(self._open_zone_remap)
        dialog.mode_changed.connect(self._on_key_remap_mode_changed)
        dialog.enabled_changed.connect(self._on_key_remap_enabled_changed)
        dialog.zones_changed.connect(self._on_key_zones_changed)
        self._dlg_keyboard = dialog
        dialog.show()

    def _on_key_remap_mode_changed(self, mode: str):
        """我的键盘: 单键映射 / 区域映射 二选一, 按方案立即保存"""
        config = self._scene.get_config()
        if config is not None:
            config['key_remap_mode'] = mode
            self._scene.save_config()
        logger.info("Key remap mode: %s", mode)

    def _on_key_remap_enabled_changed(self, enabled: bool):
        """我的键盘: 运行时启用键盘辅助, 按方案立即保存"""
        config = self._scene.get_config()
        if config is not None:
            config['key_remap_enabled'] = bool(enabled)
            self._scene.save_config()
        logger.info("Key remap enabled: %s", enabled)

    def _on_key_zones_changed(self, zones: list):
        config = self._scene.get_config()
        if config is not None:
            config['key_zones'] = zones
            self._scene.save_config()
        logger.info("Key zones saved: %d zone(s)", len(zones))

    def _on_key_remap_saved(self):
        """键盘映射保存 → 写入当前 profile"""
        dialog = self.sender()
        if not (dialog and hasattr(dialog, 'get_result')):
            return
        result = dialog.get_result()
        config = self._scene.get_config()
        if config is not None:
            config['key_remaps'] = result.get('key_remaps', [])
        self._scene.save_config()
        logger.info("Key remaps saved: %d entries", len(result.get('key_remaps', [])))
        self._refresh_keyboard_overview()

    def _open_hotkey_settings(self, components=False, page=None):
        """打开设置弹窗; components=True 时直接到「驱动和组件」页, page='feedback' | 'privacy' 到对应页"""
        if components:
            page = 'components'
        telemetry.feature(f'settings.{page or "open"}')
        if self._dlg_hotkey and self._dlg_hotkey.isVisible():
            if page:
                self._dlg_hotkey.open_page(page)
            self._dlg_hotkey.raise_()
            self._dlg_hotkey.activateWindow()
            return
        dialog = HotkeySettingsDialog(self)
        dialog.feedback_unread_changed.connect(self._edit_toolbar.set_feedback_unread)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.destroyed.connect(lambda: self._on_dialog_destroyed('_dlg_hotkey'))
        dialog.settings_saved.connect(self._on_settings_saved)
        dialog.defaults_reset.connect(self._on_defaults_reset)
        dialog.language_changed.connect(self._on_language_changed)
        dialog.restart_requested.connect(self._restart_app)
        self._dlg_hotkey = dialog
        if page:
            dialog.open_page(page)
        dialog.show()

    def _check_feedback_replies(self):
        """后台查「有新回复的反馈条数」, 更新工具栏「问题反馈」的圆圈数字 (没发过反馈就不联网)。"""
        from core import feedback
        if not feedback.has_device():
            return
        from views.components_page import _Task
        from PyQt6 import sip
        toolbar = self._edit_toolbar

        def done(count, error):
            if not error and not sip.isdeleted(toolbar):
                toolbar.set_feedback_unread(count or 0)
        task = _Task(lambda _p: feedback.unread_count())
        task.done.connect(done)
        task.start()

    def _on_settings_saved(self):
        """设置保存后: 热键读 hotkeys; 外观 (cursor + wheel_style) 从 hotkeys 拿了写回 active profile"""
        # 运行控制器重新读取热键
        self._run_controller.reload_hotkeys()
        from core.constants import (DEFAULT_CURSOR_STYLES, DEFAULT_WHEEL_STYLE,
                                     DEFAULT_BALL_STYLES, DEFAULT_CURSOR_SHAPE)
        hk = load_hotkeys() or {}
        # 外观: 设置弹窗刚把新值写到 hotkeys, 这里拷到 active profile (per-profile 的真源头)
        new_cursor = hk.get('cursor_styles', None) or dict(DEFAULT_CURSOR_STYLES)
        new_wheel = hk.get('wheel_style', None) or dict(DEFAULT_WHEEL_STYLE)
        self._cursor_styles = new_cursor
        self._wheel_style = new_wheel
        new_ball = hk.get('ball_styles', None)
        self._ball_styles = new_ball if isinstance(new_ball, dict) else \
            {k: dict(v) for k, v in DEFAULT_BALL_STYLES.items()}
        sh = hk.get('cursor_shape')
        self._cursor_shape = sh if sh in ('arrow', 'ball') else DEFAULT_CURSOR_SHAPE
        bc = hk.get('button_colors')
        self._button_colors = bc if isinstance(bc, dict) else None
        self._persist_appearance_to_profile()
        self._apply_appearance_to_items()

    def _on_defaults_reset(self):
        """设置面板重置默认 → 重置透明度 + 清除运行工具栏保存的位置"""
        from core.constants import (DEFAULT_CURSOR_STYLES, DEFAULT_WHEEL_STYLE,
                                     DEFAULT_BALL_STYLES, DEFAULT_CURSOR_SHAPE)
        self._cursor_styles = dict(DEFAULT_CURSOR_STYLES)
        self._ball_styles = {k: dict(v) for k, v in DEFAULT_BALL_STYLES.items()}
        self._cursor_shape = DEFAULT_CURSOR_SHAPE
        self._wheel_style = dict(DEFAULT_WHEEL_STYLE)
        self._button_colors = None
        self._persist_appearance_to_profile()
        self._apply_appearance_to_items()
        default_opacity = DEFAULT_TRANSPARENCY
        # 重置透明度
        self._apply_item_opacity(default_opacity)
        self._edit_toolbar.set_opacity(default_opacity)
        if self._scene.get_config():
            self._scene.get_config()['transparency'] = default_opacity
        # 清除运行工具栏位置（下次进入运行模式将使用居中默认位置）
        if self._scene.get_config():
            self._scene.get_config()['run_toolbar_x'] = None
            self._scene.get_config()['run_toolbar_y'] = None
        # 重置网格 + 场景缩放
        self._scene.set_grid_size(DEFAULT_GRID_SIZE)
        if self._scene.get_config():
            self._scene.get_config()['grid_size'] = DEFAULT_GRID_SIZE
        self.set_scene_scale(DEFAULT_SCENE_SCALE)
        self._edit_toolbar.set_scene_scale(int(round(DEFAULT_SCENE_SCALE * 100)))
        # 重置运行工具栏到默认居中位置
        self._run_toolbar._position_toolbar()
        logger.info("Defaults reset: transparency=%.2f, grid=%d, scene_scale=%.2f, run_toolbar position cleared",
                     default_opacity, DEFAULT_GRID_SIZE, DEFAULT_SCENE_SCALE)

    def _on_language_changed(self, lang):
        """语言切换后刷新 UI"""
        # 重建工具栏（语言变更影响所有文字）
        # 简单方式：关闭重新打开
        logger.info(f"Language changed to {lang}")

    def _restart_app(self):
        """走正常关闭流程 (保存配置 / 释放输入), 进程退出后由 main 重新启动"""
        logger.info("Restart requested")
        QApplication.instance().setProperty('restart_requested', True)
        self.close()

    # ── 最小化 / 恢复 ──

    def minimize_to_taskbar(self):
        """最小化到任务栏: 隐藏所有独立工具栏窗口 + 主窗口最小化"""
        for w in (self._edit_toolbar, self._run_toolbar, self._virtual_keyboard):
            if w and w.isVisible():
                w.hide()
        for attr in ('_dlg_profile', '_dlg_voice', '_dlg_hotkey'):
            dlg = getattr(self, attr, None)
            if dlg and dlg.isVisible():
                dlg.hide()
        self.showMinimized()

    def changeEvent(self, event):
        if event.type() == QEvent.Type.WindowStateChange:
            # 从最小化恢复 → 重新显示当前模式的工具栏
            if not (self.windowState() & Qt.WindowState.WindowMinimized):
                self._restore_toolbars_for_mode()
        super().changeEvent(event)

    def _restore_toolbars_for_mode(self):
        """从最小化 / Win+D 隐藏桌面恢复后, 按当前模式还原工具栏显示。
        运行模式需尊重已保存的隐藏/折叠状态, 否则 Win+D 恢复后会错误地
        冒出编辑工具栏, 或把用户已隐藏的运行工具栏/悬浮球弹回来。"""
        if self._current_mode == 'edit':
            self._edit_toolbar.show()
            return
        # 运行模式: 收起着就只显示悬浮球, 否则显示工具栏
        if self._run_collapsed:
            self._collapsed_bubble.show()
        else:
            self._run_toolbar.show()

    # ── 事件处理 ──

    def _force_taskbar_visible(self):
        """强制让窗口在 Windows 任务栏显示 (透明 frameless 窗口默认会被识别为 layered, 不进任务栏)"""
        import sys
        if sys.platform != 'win32':
            return
        try:
            import ctypes
            GWL_EXSTYLE = -20
            WS_EX_APPWINDOW = 0x00040000
            WS_EX_TOOLWINDOW = 0x00000080
            SWP_NOMOVE = 0x0002
            SWP_NOSIZE = 0x0001
            SWP_NOZORDER = 0x0004
            SWP_FRAMECHANGED = 0x0020
            SWP_NOACTIVATE = 0x0010
            user32 = ctypes.windll.user32
            hwnd = int(self.winId())
            ex = user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
            new_ex = (ex & ~WS_EX_TOOLWINDOW) | WS_EX_APPWINDOW
            if new_ex != ex:
                user32.SetWindowLongPtrW(hwnd, GWL_EXSTYLE, new_ex)
                user32.SetWindowPos(
                    hwnd, 0, 0, 0, 0, 0,
                    SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER
                    | SWP_FRAMECHANGED | SWP_NOACTIVATE)
        except Exception as e:
            logger.warning("Force taskbar visible failed: %s", e)

    def showEvent(self, event):
        super().showEvent(event)
        self._pt_manager.init_hwnd()
        self._force_taskbar_visible()
        # 按当前模式显示对应工具栏 — 修 bug: Win+D 隐藏桌面后恢复时,
        # 不能无条件显示编辑工具栏,否则运行模式下会错误地冒出编辑工具栏。
        self._restore_toolbars_for_mode()
        if self._current_mode == 'edit':
            self._smart_pt_timer.start()
        self._pointer_controller.start()

    def hideEvent(self, event):
        if hasattr(self, '_pointer_controller'):
            self._pointer_controller.stop()
            self._run_controller.set_pointer_ui_active(True)
        super().hideEvent(event)

    def _poll_smart_passthrough(self):
        """每帧检查光标位置，切换 WS_EX_TRANSPARENT — 对齐原版 update_loop"""
        global_pos = self._cursor_input.position()
        view_pos = self.mapFromGlobal(global_pos)
        scene_pos = self.mapToScene(view_pos)
        item = self._scene.itemAt(scene_pos, self.transform())
        # 编辑模式按住 Ctrl (或框选拖到一半): 空白处暂时不穿透, 才接得到框选的拖动
        capture = self._current_mode == 'edit' and (self._marquee is not None or self._ctrl_held())
        self._pt_manager.update_smart_passthrough(item is not None or capture)
        self._poll_escape()

    def _poll_escape(self):
        """编辑模式下覆盖层不抢焦点 (WS_EX_NOACTIVATE), 收不到按键事件; 有选中时轮询 Esc 来取消。"""
        down = bool(ctypes.windll.user32.GetAsyncKeyState(0x1B) & 0x8000)     # VK_ESCAPE
        was, self._esc_was_down = getattr(self, '_esc_was_down', False), down
        if down and not was and self._current_mode == 'edit' and self._has_selection():
            self._clear_selection()

    def _update_selection_tip(self):
        """有选中时在编辑工具栏上方说明: 选中了什么 + 怎么多选 / 取消; 没选中就不显示。"""
        if self._current_mode != 'edit':
            self._edit_toolbar.set_status_tip('')
            return
        from PyQt6 import sip
        buttons = [it for it in self._scene.button_items
                   if not sip.isdeleted(it) and it.scene() is self._scene and it.isSelected()]
        wheel = getattr(self._scene, 'wheel_selected', False)
        count = len(buttons) + (1 if wheel else 0)
        if count == 0:
            self._edit_toolbar.set_status_tip('')
            return
        if count > 1:
            main = t('selection.tip_many', n=count)
        elif wheel:
            main = t('selection.tip_wheel')
        else:
            main = t('selection.tip_one', name=getattr(buttons[0].data, 'name', '') or t('selection.unnamed'))
        self._edit_toolbar.set_status_tip(f"{main} · {t('selection.tip_help')}")

    def _has_selection(self) -> bool:
        return bool(self._scene.selectedItems()) or getattr(self._scene, 'wheel_selected', False)

    def _clear_selection(self):
        self._scene.clearSelection()
        if hasattr(self._scene, 'set_wheel_selected'):
            self._scene.set_wheel_selected(False)

    @staticmethod
    def _ctrl_held() -> bool:
        return bool(ctypes.windll.user32.GetAsyncKeyState(0x11) & 0x8000)     # VK_CONTROL

    # ── 编辑模式框选 (scene/selection_visuals.py) ──
    # 编辑模式下空白处是穿透的 (编辑时还能直接点游戏), 按下到不了蛋挞; 所以框选要按住 Ctrl:
    # Ctrl + 空白处拖动 > 5px = 框选 (替换原选中); Ctrl + 空白处轻点 = 取消选中, 不转发给游戏。
    MARQUEE_DRAG_PX = 5

    def _selection(self):
        if getattr(self, '_selection_visuals', None) is None:
            from scene.selection_visuals import SelectionVisuals
            self._selection_visuals = SelectionVisuals(self._scene)
        return self._selection_visuals

    def _marquee_update(self, view_pos):
        from PyQt6.QtCore import QRectF
        m = self._marquee
        if not m['dragging']:
            if (view_pos - m['origin']).manhattanLength() < self.MARQUEE_DRAG_PX:
                return
            from scene.selection_visuals import MarqueeRect
            m['dragging'] = True
            m['rect'] = MarqueeRect()
            self._scene.addItem(m['rect'])
        a, b = self.mapToScene(m['origin']), self.mapToScene(view_pos)
        rect = QRectF(a, b).normalized()
        m['rect'].setRect(rect)
        from scene.selection_visuals import selection_rect
        for item in self._scene.button_items:
            hit = rect.intersects(selection_rect(item))
            item.setSelected(hit or item in m['keep'])
        wheel = self._scene.wheel_rect() if hasattr(self._scene, 'wheel_rect') else None
        if wheel is not None:
            self._scene.set_wheel_selected(rect.intersects(wheel))

    def _marquee_finish(self, event):
        m, self._marquee = self._marquee, None
        if m['dragging']:
            if m['rect'] is not None:
                self._scene.removeItem(m['rect'])
            return
        self._clear_selection()                # Ctrl + 轻点空白: 取消选中

    def mouseMoveEvent(self, event):
        if getattr(self, '_marquee', None) is not None:
            self._marquee_update(event.pos())
            event.accept()
            return
        super().mouseMoveEvent(event)
        if self._current_mode == 'edit' and event.buttons() & Qt.MouseButton.LeftButton:
            if getattr(self, '_wheel_follow', False):
                self._scene.update_wheel_drag(self.mapToScene(event.pos()))   # 选中的轮盘跟着按钮走
            self._selection().update_box()          # 整组拖动时外框跟着走

    def mouseReleaseEvent(self, event):
        if getattr(self, '_marquee', None) is not None and event.button() == Qt.MouseButton.LeftButton:
            self._marquee_finish(event)
            event.accept()
            return
        super().mouseReleaseEvent(event)
        if getattr(self, '_wheel_follow', False):
            self._wheel_follow = False
            self._scene.end_wheel_drag()
        if self._current_mode == 'edit':
            self._selection().update_box()

    def mousePressEvent(self, event):
        """智能穿透: 空白区域的点击转发到底层窗口（轮询间隙兜底）"""
        scene_pos = self.mapToScene(event.pos())
        item = self._scene.itemAt(scene_pos, self.transform())

        if (item is None and self._current_mode == 'edit' and event.button() == Qt.MouseButton.LeftButton
                and event.modifiers() & Qt.KeyboardModifier.ControlModifier):
            self._selection()
            self._marquee = {'origin': event.pos(), 'global': event.globalPosition().toPoint(),
                             'dragging': False, 'rect': None, 'keep': set()}
            event.accept()
            return
        if item is not None and self._current_mode == 'edit' and event.button() == Qt.MouseButton.LeftButton:
            self._selection()
            ctrl = bool(event.modifiers() & Qt.KeyboardModifier.ControlModifier)
            if self._scene.is_wheel_part(item):
                if ctrl:                                   # Ctrl + 点轮盘: 加选 / 取消整个轮盘
                    self._scene.set_wheel_selected(not self._scene.wheel_selected)
                    event.accept()
                    return
                if not self._scene.wheel_selected:         # 单击没选中的轮盘 = 只选它 (和按钮一致), 再拖就是移动
                    self._scene.clearSelection()
                    self._scene.set_wheel_selected(True)
            else:
                button = item
                while button is not None and button not in self._scene.button_items:
                    button = button.parentItem()
                if button is not None:
                    if not ctrl and not button.isSelected():
                        self._scene.set_wheel_selected(False)      # 点没选中的按钮 = 只选它 (Qt 清其他按钮)
                    elif not ctrl and self._scene.wheel_selected:
                        # 拖选中的按钮: Qt 带着其他选中按钮走, 轮盘由这里带
                        self._scene.begin_wheel_drag(scene_pos, move_buttons=False)
                        self._wheel_follow = True
        if item is None:
            if self._cursor_input.independent:
                # A logical empty-space click must not be reinjected at the
                # game's locked physical position. Native input already reaches it.
                event.accept()
                return
            # 空白区域 — 无论编辑/运行模式都转发点击
            self._pt_manager.forward_click_to_game(
                event.globalPosition().toPoint(), event.button())
            event.ignore()
            return
        super().mousePressEvent(event)

    def closeEvent(self, event):
        """关闭时保存配置并退出进程"""
        self._close_config_brush()
        self._smart_pt_timer.stop()
        self._pointer_controller.stop()
        self._run_controller.stop()
        self._run_controller.shutdown_gamepad_assist()   # 还原真手柄 (常驻接管到退出为止)
        release_all_keys()  # 兜底释放所有残留按键，防止卡键
        uninstall_wheel_hook()
        # 显式拔出虚拟手柄 (防止下次启动 ViGEmBus bus 累积 ghost 设备)
        try:
            from engine.gamepad_engine import GamepadEngine
            GamepadEngine.shutdown_singleton()
        except Exception as _e:
            logger.warning(f"GamepadEngine shutdown 失败: {_e}")
        self._scene.save_config()
        # 关闭所有非模态弹窗
        from PyQt6.QtWidgets import QDialog
        for child in self.findChildren(QDialog):
            child.close()
        # 显式清理弹窗引用
        self._dlg_profile = None
        self._dlg_voice = None
        self._dlg_hotkey = None
        self._dlg_key_remap = None
        self._dlg_gp_setup = None
        self._dlg_gp_mapping = None
        self._dlg_cam_setup = None
        self._dlg_cam_addon = None
        self._dlg_keyboard = None
        self._dlg_zone_remap = None
        self._edit_toolbar.close()
        self._run_toolbar.close()
        self._virtual_keyboard.close()
        self._toast.close()
        self._virtual_cursor.stop_tracking()
        telemetry.shutdown()
        event.accept()
        QApplication.quit()

    def keyPressEvent(self, event):
        if (event.key() == Qt.Key.Key_Escape and self._current_mode == 'edit'
                and self._has_selection()):
            self._clear_selection()
            event.accept()
            return
        super().keyPressEvent(event)
