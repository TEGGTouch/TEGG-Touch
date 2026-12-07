"""
TEGG Touch - 配置刷 / 清空轮盘 / 编辑器两个复制按钮 (用户反馈 SmYGPNlvgUjr1Bio, 2026-12-03)
"""

import os
import sys
import unittest
from unittest.mock import Mock

project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if project_root not in sys.path:
    sys.path.insert(0, project_root)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication  # noqa: E402

from core import button_config  # noqa: E402
from core.constants import default_wheel_sectors, default_wheel_outer_sectors  # noqa: E402
from core.i18n import load_locale  # noqa: E402
from models.button_model import ButtonData  # noqa: E402
from models.wheel_model import WheelSectorData, WheelRingData  # noqa: E402
from scene.overlay_scene import OverlayScene  # noqa: E402

app = QApplication.instance() or QApplication([])


def make_scene(mode='dual'):
    scene = OverlayScene()
    scene.setSceneRect(0, 0, 1600, 1000)
    scene.save_config = Mock()
    scene.load_from_config({'buttons': [], 'wheel_visible': True, 'wheel_mode': mode,
                            'wheel_sectors': default_wheel_sectors(),
                            'wheel_outer_sectors': default_wheel_outer_sectors()})
    return scene


class ButtonConfigTests(unittest.TestCase):
    def test_config_moves_between_buttons_and_wheel_parts_but_not_position_or_type(self):
        button = ButtonData(name='技能1', x=10, y=20, w=100, h=80, hover='q', lclick='mouse:left',
                            hover_delay=350)
        sector = WheelSectorData(name='↑', angle=90, hover='w')
        button_config.apply(sector, button_config.extract(button))
        self.assertEqual((sector.name, sector.hover, sector.lclick, sector.hover_delay, sector.angle),
                         ('技能1', 'q', 'mouse:left', 350, 90))
        ring = WheelRingData(name='环')
        button_config.apply(button, button_config.extract(ring))
        self.assertEqual((button.name, button.hover, button.x, button.w, button.btn_type),
                         ('环', '', 10, 100, 'normal'))

    def test_only_normal_buttons_and_wheel_parts_are_brushable(self):
        self.assertTrue(button_config.is_brushable(ButtonData()))
        self.assertTrue(button_config.is_brushable(WheelSectorData()))
        self.assertTrue(button_config.is_brushable(WheelRingData()))
        self.assertTrue(button_config.is_brushable(ButtonData(btn_type='gp_button')))   # same fields, other colour
        for btn_type in ('center_band', 'profile_switch'):
            self.assertFalse(button_config.is_brushable(ButtonData(btn_type=btn_type)))
        from models.gamepad_model import GamepadStickData
        self.assertFalse(button_config.is_brushable(GamepadStickData()))

    def test_clear_actions_keeps_names_and_timing(self):
        sector = WheelSectorData(name='↑', hover='w', lclick='q', hover_delay=500)
        button_config.clear_actions(sector)
        self.assertEqual((sector.name, sector.hover, sector.lclick, sector.hover_delay), ('↑', '', '', 500))


class ClearWheelTests(unittest.TestCase):
    def setUp(self):
        load_locale('zh-CN')

    def test_clear_wheel_leaves_every_part_blank_and_saves(self):
        scene = make_scene('dual')
        toasts = []
        scene.toast_requested.connect(toasts.append)
        parts = scene.wheel_part_items()
        self.assertGreaterEqual(len(parts), 16)                       # inner + outer 8-way (+ rings)
        self.assertTrue(any(p.data.hover for p in parts))
        scene.apply_wheel_style({'wheel_mode': 'dual', 'clear_actions': True})
        parts = scene.wheel_part_items()
        self.assertFalse(any(button_config.has_actions(button_config.extract(p.data)) for p in parts))
        self.assertFalse(any(p.data.name for p in parts))              # names go too: a blank wheel
        self.assertTrue(all(p.data.hover_delay == 200 for p in parts))  # timing back to defaults
        self.assertEqual(sorted(p.data.angle for p in scene.wheel_items)[:2], [0, 45])   # geometry stays
        scene.save_config.assert_called()
        self.assertEqual(toasts, ['✓ 轮盘已清空'])

    def test_clear_asks_in_our_confirm_dialog_first(self):
        from unittest.mock import patch
        from views.wheel_style_dialog import WheelStyleDialog
        dialog = WheelStyleDialog('dual')
        self.addCleanup(dialog.deleteLater)
        results = []
        dialog.settings_changed.connect(results.append)
        shown = []

        class FakeConfirm:
            def __init__(self, title, message, parent=None, accent_color=None):
                shown.append((title, message))

            def exec(self):
                return answer[0]
        from PyQt6.QtWidgets import QDialog
        answer = [QDialog.DialogCode.Rejected]
        with patch('views.profile_manager_dialog._StyledConfirmDialog', FakeConfirm):
            dialog._clear_btn.click()                  # 否: nothing happens
            self.assertEqual(results, [])
            answer[0] = QDialog.DialogCode.Accepted
            dialog._clear_btn.click()
        self.assertEqual(shown[0][0], '清空轮盘？')
        self.assertIn('名称', shown[0][1])              # the dialog says names go too
        self.assertEqual(len(results), 1)
        self.assertTrue(results[0]['clear_actions'])
        self.assertEqual(results[0]['wheel_mode'], 'dual')

class EditorCopyButtonsTests(unittest.TestCase):
    def setUp(self):
        load_locale('zh-CN')

    def editor(self, data):
        from types import SimpleNamespace
        from views.button_editor_dialog import ButtonEditorDialog
        item = SimpleNamespace(data=data, update=lambda: None)
        dialog = ButtonEditorDialog(item, None, xmacros=[], apps=[])
        self.addCleanup(dialog.deleteLater)
        return dialog, item

    def test_wheel_parts_cannot_copy_an_instance_but_can_copy_settings(self):
        dialog, item = self.editor(WheelSectorData(name='↑', hover='w'))
        self.assertFalse(dialog._copy_btn.isEnabled())
        self.assertTrue(dialog._copy_config_btn.isEnabled())
        copied, brush = [], []
        dialog.copied.connect(copied.append)
        dialog.config_brush_requested.connect(brush.append)
        dialog._on_copy()                                   # the old bug: a stray canvas button
        self.assertEqual(copied, [])
        dialog._copy_config_btn.click()
        self.assertEqual(brush, [item])

    def test_normal_and_gamepad_buttons_have_both_copy_buttons(self):
        dialog, _ = self.editor(ButtonData(name='技能', hover='q'))
        self.assertTrue(dialog._copy_btn.isEnabled() and dialog._copy_config_btn.isEnabled())
        self.assertEqual((dialog._copy_btn.text(), dialog._copy_config_btn.text()), ('复制按钮', '复制配置'))
        dialog, _ = self.editor(ButtonData(name='A', btn_type='gp_button'))
        self.assertTrue(dialog._copy_btn.isEnabled() and dialog._copy_config_btn.isEnabled())


class ConfigBrushPanelTests(unittest.TestCase):
    def setUp(self):
        load_locale('zh-CN')
        from PyQt6.QtWidgets import QGraphicsView
        self.scene = make_scene('small')
        self.view = QGraphicsView(self.scene)
        self.view.resize(1602, 1002)
        self.view.show()
        add = lambda **kw: self.scene.add_button(ButtonData(**kw), _toast=False)
        self.a = add(name='技能', hover='q', x=-700, y=-400, w=100, h=100)
        self.b = add(name='技能', hover='q', x=-550, y=-400, w=100, h=100)     # same name + settings: merged
        self.c = add(name='闪现', hover='q', x=-400, y=-400, w=100, h=100)     # same settings, other name
        self.gp = add(name='A', btn_type='gp_button', x=-250, y=-400, w=100, h=100)
        self.band = add(name='回中', btn_type='center_band', x=-100, y=-400, w=100, h=100)
        app.processEvents()

    def tearDown(self):
        if getattr(self, 'panel', None) is not None:
            self.panel.close()
        self.view.close()
        self.scene.clear()
        app.processEvents()

    def open(self, source=None):
        from views.config_brush_panel import ConfigBrushPanel
        self.panel = ConfigBrushPanel(self.view, self.scene, preselect=source)
        return self.panel

    def click(self, item, button=None):
        from PyQt6.QtCore import Qt
        from PyQt6.QtTest import QTest
        point = self.view.mapFromScene(item.sceneBoundingRect().center())
        QTest.mouseClick(self.view.viewport(), button or Qt.MouseButton.LeftButton, pos=point)
        app.processEvents()

    def test_list_merges_only_identical_name_and_settings(self):
        from views.config_brush_panel import config_key
        panel = self.open()
        rows = panel._rows
        key_ab = config_key(button_config.extract(self.a.data))
        self.assertIn(key_ab, rows)
        self.assertIn(config_key(button_config.extract(self.c.data)), rows)
        self.assertIn(config_key(button_config.extract(self.gp.data)), rows)      # gamepad button: brushable
        self.assertNotIn(config_key(button_config.extract(self.band.data)), rows) # centre band: not
        self.assertEqual(sum(1 for k in rows if json_name(k) == '技能'), 1)       # a + b merged (×2)
        self.assertEqual(len(rows), 3 + len(self.scene.wheel_part_items()) - self.wheel_duplicates())

    def wheel_duplicates(self):
        from views.config_brush_panel import config_key
        keys = [config_key(button_config.extract(p.data)) for p in self.scene.wheel_part_items()]
        return len(keys) - len(set(keys))

    def test_brush_paints_on_click_and_undo_walks_back(self):
        sector = self.scene.wheel_items[0]
        panel = self.open(source=self.c)                        # opened from 闪现's editor: already armed
        self.assertIsNotNone(panel.armed)
        self.click(self.a)
        self.click(sector)
        self.assertEqual((self.a.data.name, sector.data.name, sector.data.hover), ('闪现', '闪现', 'q'))
        self.assertEqual(self.scene.save_config.call_count >= 2, True)
        self.click(self.band)                                   # centre band: refused
        self.assertEqual(self.band.data.name, '回中')
        self.click(self.gp)                                     # gamepad button: painted, stays a gamepad button
        self.assertEqual((self.gp.data.name, self.gp.data.btn_type), ('闪现', 'gp_button'))
        panel.undo()
        panel.undo()
        self.assertNotEqual(sector.data.name, '闪现')           # last paint undone first
        self.assertEqual(self.a.data.name, '闪现')
        panel.undo()
        self.assertEqual(self.a.data.name, '技能')
        self.assertFalse(panel._undo_btn.isEnabled())

    def test_escape_and_right_click_stop_the_brush(self):
        from PyQt6.QtCore import Qt
        from PyQt6.QtTest import QTest
        panel = self.open(source=self.a)
        QTest.keyClick(self.view.viewport(), Qt.Key.Key_Escape)
        self.assertIsNone(panel.armed)
        panel.arm(next(iter(panel._entries)))
        self.click(self.c, Qt.MouseButton.RightButton)
        self.assertIsNone(panel.armed)
        self.click(self.c)                                      # brush off: nothing painted
        self.assertEqual(self.c.data.name, '闪现')

    def test_dragging_a_setting_onto_a_button(self):
        from PyQt6.QtCore import QMimeData, Qt, QPointF
        from PyQt6.QtGui import QDragEnterEvent, QDropEvent
        from views.config_brush_panel import MIME, config_key
        panel = self.open()
        key = config_key(button_config.extract(self.c.data))
        mime = QMimeData()
        mime.setData(MIME, key.encode('utf-8'))
        point = QPointF(self.view.mapFromScene(self.a.sceneBoundingRect().center()))
        enter = QDragEnterEvent(point.toPoint(), Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton,
                                Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(self.view.viewport(), enter)     # a real drag always enters first
        self.assertTrue(enter.isAccepted())
        drop = QDropEvent(point, Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton,
                          Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(self.view.viewport(), drop)
        self.assertEqual(self.a.data.name, '闪现')
        self.assertEqual(len(panel._undo), 1)

    def move_to(self, item):
        from PyQt6.QtCore import QEvent, QPointF, Qt
        from PyQt6.QtGui import QMouseEvent
        local = QPointF(self.view.mapFromScene(item.sceneBoundingRect().center()))
        event = QMouseEvent(QEvent.Type.MouseMove, local, QPointF(self.view.viewport().mapToGlobal(local.toPoint())),
                            Qt.MouseButton.NoButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(self.view.viewport(), event)

    def test_hovering_with_the_brush_highlights_targets_and_shows_the_brush_cursor(self):
        from PyQt6.QtCore import Qt
        panel = self.open(source=self.c)
        self.move_to(self.a)
        self.assertIs(panel._highlight.target, self.a)
        self.assertEqual(panel._cursor_kind, 'brush')
        self.assertIsNotNone(QApplication.overrideCursor())
        self.move_to(self.band)
        self.assertIsNone(panel._highlight.target)              # centre band: no highlight
        self.assertEqual(panel._cursor_kind, 'no')
        self.assertEqual(QApplication.overrideCursor().shape(), Qt.CursorShape.ForbiddenCursor)
        panel.disarm()
        self.assertIsNone(QApplication.overrideCursor())        # cursor handed back

    def test_dragging_over_a_target_highlights_it(self):
        from PyQt6.QtCore import QMimeData, Qt, QPoint
        from PyQt6.QtGui import QDragEnterEvent, QDragMoveEvent, QDragLeaveEvent
        from views.config_brush_panel import MIME, config_key
        panel = self.open()
        mime = QMimeData()
        mime.setData(MIME, config_key(button_config.extract(self.c.data)).encode('utf-8'))
        point = self.view.mapFromScene(self.a.sceneBoundingRect().center())
        args = (Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(self.view.viewport(), QDragEnterEvent(point, *args))
        QApplication.sendEvent(self.view.viewport(), QDragMoveEvent(point, *args))
        self.assertIs(panel._highlight.target, self.a)
        QApplication.sendEvent(self.view.viewport(), QDragLeaveEvent())
        self.assertIsNone(panel._highlight.target)

    def test_clicking_a_row_selects_it(self):
        from PyQt6.QtCore import Qt
        from PyQt6.QtTest import QTest
        from views.config_brush_panel import config_key
        panel = self.open(source=self.a)
        key_c = config_key(button_config.extract(self.c.data))
        panel.show()
        app.processEvents()
        QTest.mouseClick(panel._rows[key_c], Qt.MouseButton.LeftButton)
        self.assertEqual(panel.armed, key_c)
        self.assertTrue(panel._rows[key_c].armed)
        self.assertFalse(panel._rows[config_key(button_config.extract(self.a.data))].armed)

    def test_height_follows_the_content_up_to_the_dialog_height(self):
        from views.config_brush_panel import MAX_H, MIN_H
        panel = self.open()
        self.assertGreaterEqual(panel.height(), MIN_H)
        self.assertLessEqual(panel.height(), MAX_H)
        for i in range(40):                                     # a long list: capped, the list scrolls
            self.scene.add_button(ButtonData(name=f'b{i}', hover=str(i % 10), x=-700 + 30 * i, y=200, w=20, h=20),
                                  _toast=False)
        panel.refresh()
        panel.fit_height()
        self.assertEqual(panel.height(), panel._max_height())

    def test_panel_collapses_to_its_title_bar_and_keeps_the_brush(self):
        from views.config_brush_panel import HEADER_H
        panel = self.open(source=self.a)
        full = panel.height()
        panel.toggle_collapsed()
        self.assertTrue(panel.collapsed)
        self.assertEqual(panel.height(), HEADER_H)
        self.assertIsNotNone(panel.armed)
        panel.toggle_collapsed()
        self.assertEqual(panel.height(), full)

    def test_drag_image_carries_a_brush_next_to_the_cursor(self):
        from PyQt6.QtGui import QPixmap
        from views.config_brush_panel import drag_pixmap
        row = QPixmap(300, 60)
        pm, hot = drag_pixmap(row)
        self.assertEqual((hot.x(), hot.y()), (0, 0))
        self.assertGreater(pm.width(), 220)
        image = pm.toImage()
        self.assertTrue(any(image.pixelColor(x, y).alpha() > 0 for x in range(10, 40) for y in range(14, 42)))


def json_name(key):
    import json
    return json.loads(key).get('name')


if __name__ == '__main__':
    unittest.main()
