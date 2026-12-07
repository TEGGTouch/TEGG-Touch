"""
TEGG Touch - 编辑模式框选 + 批量拖动 (2026-12-04, 借鉴 FKB 1.7)
"""

import os
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if project_root not in sys.path:
    sys.path.insert(0, project_root)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QPoint, Qt  # noqa: E402
from PyQt6.QtTest import QTest  # noqa: E402
from PyQt6.QtWidgets import QApplication, QGraphicsView  # noqa: E402

from core.i18n import load_locale  # noqa: E402
from models.button_model import ButtonData  # noqa: E402
from scene.overlay_scene import OverlayScene  # noqa: E402
from views.overlay_window import OverlayWindow  # noqa: E402

app = QApplication.instance() or QApplication([])


class _Overlay(OverlayWindow):
    """The real overlay's mouse / key handling without its heavy start-up (toolbars, hooks, drivers).
    Overrides that need that start-up fall back to plain QGraphicsView."""

    def __init__(self, scene):
        QGraphicsView.__init__(self, scene)

    def showEvent(self, event):
        QGraphicsView.showEvent(self, event)

    def hideEvent(self, event):
        QGraphicsView.hideEvent(self, event)

    def changeEvent(self, event):
        QGraphicsView.changeEvent(self, event)

    def closeEvent(self, event):
        QGraphicsView.closeEvent(self, event)

    def drawForeground(self, painter, rect):
        QGraphicsView.drawForeground(self, painter, rect)

    def eventFilter(self, obj, event):
        return False


class MarqueeTests(unittest.TestCase):
    def setUp(self):
        load_locale('zh-CN')
        self.scene = OverlayScene()
        self.scene.setSceneRect(0, 0, 1600, 1000)
        self.scene.save_config = Mock()
        self.scene.load_from_config(self.config())
        self.scene.set_mode('edit')
        self.view = _Overlay(self.scene)
        self.view.resize(1602, 1002)
        self.view._scene = self.scene
        self.view._current_mode = 'edit'
        self.view._marquee = None
        self.view._selection_visuals = None
        self.view._pt_manager = Mock()
        self.view._cursor_input = SimpleNamespace(independent=False)
        self.view.show()
        add = lambda **kw: self.scene.add_button(ButtonData(w=100, h=100, **kw), _toast=False)
        self.a = add(name='Q', x=-600, y=-300)
        self.b = add(name='W', x=-400, y=-300)
        self.c = add(name='E', x=300, y=200)
        app.processEvents()

    def tearDown(self):
        self.view.close()
        self.scene.clear()
        app.processEvents()

    def config(self):
        return {'buttons': [], 'wheel_visible': False}

    def vp(self, scene_x, scene_y):
        return self.view.mapFromScene(scene_x, scene_y)

    def corner(self, item, dx, dy):
        r = item.sceneBoundingRect()
        return self.vp(r.left() + dx, r.top() + dy)

    def test_ctrl_dragging_on_empty_space_selects_what_it_touches(self):
        start = self.corner(self.a, -30, -30)
        end = self.corner(self.b, 60, 60)
        QTest.mousePress(self.view.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ControlModifier, start)
        QTest.mouseMove(self.view.viewport(), start + QPoint(20, 20))
        self.assertIsNotNone(self.view._marquee['rect'])          # the dashed rectangle is up
        QTest.mouseMove(self.view.viewport(), end)
        QTest.mouseRelease(self.view.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ControlModifier, end)
        self.assertEqual({self.a.isSelected(), self.b.isSelected(), self.c.isSelected()}, {True, False})
        self.assertTrue(self.a.isSelected() and self.b.isSelected() and not self.c.isSelected())
        self.view._pt_manager.forward_click_to_game.assert_not_called()
        visuals = self.view._selection_visuals
        self.assertIsNotNone(self.a._sel_halo)
        self.assertIsNone(getattr(self.c, '_sel_halo', None))
        self.assertEqual(visuals._box._count, 2)

    def test_plain_click_on_empty_space_goes_to_the_game_straight_away(self):
        spot = self.corner(self.c, -150, -150)
        QTest.mousePress(self.view.viewport(), Qt.MouseButton.LeftButton, pos=spot)
        self.view._pt_manager.forward_click_to_game.assert_called_once()       # on press, no waiting
        QTest.mouseRelease(self.view.viewport(), Qt.MouseButton.LeftButton, pos=spot)
        self.assertIsNone(self.view._marquee)

    def test_ctrl_short_click_on_empty_space_clears_without_reaching_the_game(self):
        self.a.setSelected(True)
        spot = self.corner(self.c, -150, -150)
        QTest.mouseClick(self.view.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ControlModifier, spot)
        self.view._pt_manager.forward_click_to_game.assert_not_called()
        self.assertFalse(self.a.isSelected())

    def test_holding_ctrl_stops_empty_space_passing_through_in_edit_mode(self):
        from unittest.mock import patch
        blank = self.view.mapToGlobal(self.corner(self.c, -150, -150))
        self.view._cursor_input = SimpleNamespace(independent=False, position=lambda: blank)
        for mode, ctrl, expected in (('edit', False, False), ('edit', True, True), ('run', True, False)):
            self.view._current_mode = mode
            with patch.object(OverlayWindow, '_ctrl_held', staticmethod(lambda c=ctrl: c)):
                self.view._poll_smart_passthrough()
            self.assertEqual(self.view._pt_manager.update_smart_passthrough.call_args.args[0], expected,
                             (mode, ctrl))

    def test_dragging_one_selected_button_moves_the_group_on_the_grid(self):
        self.a.setSelected(True)
        self.b.setSelected(True)
        gs = self.scene.grid_size
        before = [(it.data.x, it.data.y) for it in (self.a, self.b, self.c)]
        grab = self.corner(self.a, 50, 50)
        QTest.mousePress(self.view.viewport(), Qt.MouseButton.LeftButton, pos=grab)
        for step in range(1, 6):
            QTest.mouseMove(self.view.viewport(), grab + QPoint(step * gs // 5 * 2, step * gs // 5))
        QTest.mouseRelease(self.view.viewport(), Qt.MouseButton.LeftButton, pos=grab + QPoint(gs * 2, gs))
        after = [(it.data.x, it.data.y) for it in (self.a, self.b, self.c)]
        dx = after[0][0] - before[0][0]
        dy = after[0][1] - before[0][1]
        self.assertNotEqual((dx, dy), (0, 0))
        self.assertEqual((after[1][0] - before[1][0], after[1][1] - before[1][1]), (dx, dy))   # moved together
        self.assertEqual(after[2], before[2])                                                # not selected
        self.assertEqual((after[0][0] % gs, after[1][1] % gs), (0, 0))                        # still on the grid

    def test_a_new_marquee_replaces_the_selection_and_escape_clears(self):
        self.a.setSelected(True)
        start = self.corner(self.c, -20, -20)
        end = self.corner(self.c, 60, 60)
        QTest.mousePress(self.view.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ControlModifier, start)
        QTest.mouseMove(self.view.viewport(), end)
        QTest.mouseRelease(self.view.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ControlModifier, end)
        self.assertTrue(self.c.isSelected() and not self.a.isSelected())
        self.a.setSelected(True)
        QTest.keyClick(self.view.viewport(), Qt.Key.Key_Escape)
        self.assertEqual(self.scene.selectedItems(), [])
        self.assertIsNone(self.a._sel_halo)

    def test_run_mode_keeps_forwarding_immediately(self):
        self.view._current_mode = 'run'
        spot = self.corner(self.c, -150, -150)
        QTest.mousePress(self.view.viewport(), Qt.MouseButton.LeftButton, pos=spot)
        self.view._pt_manager.forward_click_to_game.assert_called_once()
        QTest.mouseRelease(self.view.viewport(), Qt.MouseButton.LeftButton, pos=spot)
        self.assertIsNone(self.view._marquee)


class WheelAndOutlineTests(MarqueeTests):
    """中心轮盘作为整体参与选择; 方向盘的选中轮廓包含两侧扳机; Esc 靠轮询。"""

    def config(self):
        from core.constants import default_wheel_sectors
        return {'buttons': [], 'wheel_visible': True, 'wheel_mode': 'small',
                'wheel_sectors': default_wheel_sectors()}

    def wheel_point(self):
        r = self.scene.wheel_rect()
        return self.view.mapFromScene(r.center().x() + r.width() * 0.4, r.center().y())

    def test_marquee_over_the_wheel_selects_it_as_one(self):
        r = self.scene.wheel_rect()
        start = self.view.mapFromScene(r.left() - 30, r.top() - 30)
        end = self.view.mapFromScene(r.left() + 20, r.top() + 20)
        QTest.mousePress(self.view.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ControlModifier, start)
        QTest.mouseMove(self.view.viewport(), end)
        QTest.mouseRelease(self.view.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ControlModifier, end)
        self.assertTrue(self.scene.wheel_selected)
        self.assertIsNotNone(self.view._selection_visuals._wheel_halo)

    def test_ctrl_click_toggles_the_wheel(self):
        QTest.mouseClick(self.view.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ControlModifier,
                         self.wheel_point())
        self.assertTrue(self.scene.wheel_selected)
        QTest.mouseClick(self.view.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ControlModifier,
                         self.wheel_point())
        self.assertFalse(self.scene.wheel_selected)

    def test_dragging_the_selected_wheel_brings_the_selected_buttons(self):
        self.a.setSelected(True)
        self.scene.set_wheel_selected(True)
        gs = self.scene.grid_size
        before = (self.a.data.x, self.a.data.y, self.scene._wheel_x)
        grab = self.wheel_point()
        QTest.mousePress(self.view.viewport(), Qt.MouseButton.LeftButton, pos=grab)
        for step in range(1, 5):
            QTest.mouseMove(self.view.viewport(), grab + QPoint(step * gs // 2, 0))
        QTest.mouseRelease(self.view.viewport(), Qt.MouseButton.LeftButton, pos=grab + QPoint(gs * 2, 0))
        moved = self.scene._wheel_x - before[2]
        self.assertNotEqual(moved, 0)
        self.assertEqual(self.a.data.x - before[0], moved)          # same distance as the wheel
        self.assertEqual(self.b.data.x, -400)                        # not selected: stays

    def test_dragging_a_selected_button_brings_the_selected_wheel(self):
        self.a.setSelected(True)
        self.scene.set_wheel_selected(True)
        gs = self.scene.grid_size
        before = (self.a.data.x, self.scene._wheel_x)
        grab = self.corner(self.a, 50, 50)
        QTest.mousePress(self.view.viewport(), Qt.MouseButton.LeftButton, pos=grab)
        for step in range(1, 5):
            QTest.mouseMove(self.view.viewport(), grab + QPoint(step * gs // 2, 0))
        QTest.mouseRelease(self.view.viewport(), Qt.MouseButton.LeftButton, pos=grab + QPoint(gs * 2, 0))
        self.assertNotEqual(self.a.data.x, before[0])
        self.assertEqual(self.scene._wheel_x - before[1], self.a.data.x - before[0])

    def test_clicking_an_unselected_wheel_selects_only_it_like_a_button(self):
        self.a.setSelected(True)
        gs = self.scene.grid_size
        grab = self.wheel_point()
        QTest.mousePress(self.view.viewport(), Qt.MouseButton.LeftButton, pos=grab)
        self.assertTrue(self.scene.wheel_selected)                  # plain click selects (glows) too
        self.assertFalse(self.a.isSelected())
        QTest.mouseMove(self.view.viewport(), grab + QPoint(gs, 0))
        QTest.mouseRelease(self.view.viewport(), Qt.MouseButton.LeftButton, pos=grab + QPoint(gs, 0))
        self.assertEqual(self.a.data.x, -600)                       # only the wheel moved

    def test_plain_click_on_a_button_selects_it_and_drops_the_wheel(self):
        self.scene.set_wheel_selected(True)
        QTest.mouseClick(self.view.viewport(), Qt.MouseButton.LeftButton, pos=self.corner(self.b, 50, 50))
        self.assertTrue(self.b.isSelected())
        self.assertFalse(self.scene.wheel_selected)

    def test_escape_is_polled_because_the_overlay_never_has_focus(self):
        import ctypes
        from unittest.mock import patch
        self.a.setSelected(True)
        self.scene.set_wheel_selected(True)
        state = {'down': False}
        with patch.object(ctypes.windll.user32, 'GetAsyncKeyState',
                          side_effect=lambda vk: 0x8000 if (vk == 0x1B and state['down']) else 0):
            self.view._poll_escape()
            self.assertTrue(self.a.isSelected())
            state['down'] = True
            self.view._poll_escape()
        self.assertFalse(self.a.isSelected() or self.scene.wheel_selected)

    def test_rebuilding_a_selected_wheel_does_not_crash(self):
        self.scene.set_wheel_selected(True)
        self.view._selection()
        self.scene.apply_wheel_style({'wheel_mode': 'large'})       # style change rebuilds every wheel item
        app.processEvents()
        self.view._selection().sync()
        self.assertIsNotNone(self.scene.wheel_rect())

    def test_steering_wheel_outline_includes_both_triggers(self):
        from scene.selection_visuals import selection_rect
        wheel = self.scene.add_gp_wheel() if hasattr(self.scene, 'add_gp_wheel') else None
        if wheel is None:
            self.skipTest('no steering wheel factory')
        r = selection_rect(wheel)
        square = wheel.mapToScene(wheel.shape()).boundingRect()
        bar = self.scene.grid_size
        self.assertLess(r.left(), square.left() - bar / 2)          # LT inside the outline
        self.assertGreater(r.right(), square.right() + bar / 2)     # RT too
        self.assertAlmostEqual(r.height(), square.height(), delta=1)  # not the invisible release zone


if __name__ == '__main__':
    unittest.main()


class GlowLookTests(unittest.TestCase):
    """发光贴着实际外轮廓, 用主题色, 不随按钮透明度变; 配置刷用同一个发光。"""

    def setUp(self):
        load_locale('zh-CN')
        self.scene = OverlayScene()
        self.scene.setSceneRect(0, 0, 1600, 1000)
        self.scene.save_config = Mock()
        self.scene.load_from_config({'buttons': [], 'wheel_visible': False})
        self.scene.set_mode('edit')

    def tearDown(self):
        self.scene.clear()
        app.processEvents()

    def test_normal_button_outline_is_the_drawn_rounded_rect_not_the_grid_cell(self):
        from scene.selection_visuals import selection_rect
        item = self.scene.add_button(ButtonData(w=100, h=100, x=0, y=0), _toast=False)
        cell = item.sceneBoundingRect()
        outline = selection_rect(item)
        self.assertAlmostEqual(outline.left() - cell.left(), item.MARGIN, delta=1)
        self.assertAlmostEqual(cell.right() - outline.right(), item.MARGIN, delta=1)

    def test_glow_uses_each_type_theme_colour(self):
        from core import button_theme
        from scene.selection_visuals import theme_color
        kb = self.scene.add_button(ButtonData(), _toast=False)
        gp = self.scene.add_button(ButtonData(btn_type='gp_button'), _toast=False)
        self.assertEqual(theme_color(kb).name(), button_theme.keyboard()['border'].lower())
        self.assertEqual(theme_color(gp).name(), button_theme.gamepad()['border'].lower())

    def test_glow_ignores_the_button_transparency(self):
        from PyQt6.QtWidgets import QGraphicsItem
        from scene.selection_visuals import SelectionVisuals
        visuals = SelectionVisuals(self.scene)
        item = self.scene.add_button(ButtonData(), _toast=False)
        item.setOpacity(0.2)
        item.setSelected(True)
        visuals.sync()
        halo = item._sel_halo
        self.assertTrue(halo.flags() & QGraphicsItem.GraphicsItemFlag.ItemIgnoresParentOpacity)
        self.assertAlmostEqual(halo.effectiveOpacity(), 1.0)


class SelectionTipTests(MarqueeTests):
    """选中时在编辑工具栏上方说明选中了什么, 末尾提示 Ctrl 多选 / 框选、Esc 取消; 没选中不显示。"""

    def setUp(self):
        super().setUp()
        self.view._edit_toolbar = Mock()
        self.scene.selectionChanged.connect(self.view._update_selection_tip)

    def last_tip(self):
        return self.view._edit_toolbar.set_status_tip.call_args.args[0]

    def test_texts_for_one_many_and_none(self):
        self.a.setSelected(True)
        self.assertEqual(self.last_tip(), '已选中「Q」 · 按住 Ctrl 可以多选和框选 · Esc 取消')
        self.b.setSelected(True)
        self.assertTrue(self.last_tip().startswith('已选中 2 个 · '))
        self.scene.clearSelection()
        self.assertEqual(self.last_tip(), '')

    def test_run_mode_shows_nothing(self):
        self.view._current_mode = 'run'
        self.a.setSelected(True)
        self.assertEqual(self.last_tip(), '')


class ToolbarStatusTipTests(unittest.TestCase):
    def setUp(self):
        load_locale('zh-CN')
        from views.edit_toolbar import EditToolbar
        self.bar = EditToolbar()
        self.bar.show()
        app.processEvents()

    def tearDown(self):
        self.bar.close()
        self.bar.deleteLater()
        app.processEvents()

    def test_status_tip_stays_and_yields_to_button_hover(self):
        from PyQt6.QtCore import QEvent
        self.bar.set_status_tip('已选中「Q」')
        self.assertTrue(self.bar._tip.isVisible())
        self.assertEqual(self.bar._tip.text(), '已选中「Q」')
        from PyQt6.QtWidgets import QPushButton
        target = QPushButton(self.bar)
        target.setToolTip('添加按钮')
        self.bar.eventFilter(target, QEvent(QEvent.Type.Enter))
        self.assertEqual(self.bar._tip.text(), '添加按钮')          # hover wins while over a button
        self.bar.eventFilter(target, QEvent(QEvent.Type.Leave))
        self.assertEqual(self.bar._tip.text(), '已选中「Q」')       # and the status comes back
        self.bar.set_status_tip('')
        self.assertFalse(self.bar._tip.isVisible())
