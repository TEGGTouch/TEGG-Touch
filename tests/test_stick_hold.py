"""
TEGG Touch - 摇杆「按住按键」激活 (用户反馈 xCsIxAlfUSsHWdbJ, 2026-12-03)

流放2里鼠标停在 WASD 摇杆圈里, 手一抖就走进技能范围。新增激活方式「按住按键」:
在圆圈里按住指定键 (键盘键或鼠标左/右/中/侧键, 可组合) 拖动才工作, 松开就停;
圆心固定、光标不拉回; 按住时拖出圈也保持边缘方向。所有摇杆模式通用。
"""

import os
import sys
import unittest
from unittest.mock import patch

project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if project_root not in sys.path:
    sys.path.insert(0, project_root)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QRect  # noqa: E402
from PyQt6.QtWidgets import QApplication, QGraphicsScene, QGraphicsView  # noqa: E402

from core import held_keys  # noqa: E402
from core.cursor_input import AdaptivePointer  # noqa: E402
from core.i18n import load_locale  # noqa: E402
from models.gamepad_model import GamepadStickData  # noqa: E402

app = QApplication.instance() or QApplication([])


class HeldKeysTests(unittest.TestCase):
    def state(self, *down):
        return lambda vk: 0x8000 if vk in down else 0

    def test_mouse_buttons_keys_and_combinations(self):
        self.assertTrue(held_keys.all_held('mouse:left', self.state(0x01)))
        self.assertFalse(held_keys.all_held('mouse:left', self.state(0x02)))
        self.assertTrue(held_keys.all_held('shift+mouse:x1', self.state(0xA0, 0x05)))
        self.assertFalse(held_keys.all_held('shift+mouse:x1', self.state(0x05)))     # combination: all of it
        self.assertFalse(held_keys.all_held('right shift', self.state(0xA0)))        # left shift is another key
        self.assertTrue(held_keys.all_held('num 1', self.state(0x61)))               # NumLock on
        self.assertTrue(held_keys.all_held('num 1', self.state(0x23)))               # NumLock off (End)
        self.assertFalse(held_keys.all_held('', self.state(0x01)))

    def test_only_keys_you_can_hold(self):
        for tag in ('mouse:left', 'mouse:x2', 'space', 'a', 'f1', 'right ctrl'):
            self.assertTrue(held_keys.is_holdable(tag), tag)
        for tag in ('mouse:wheelup', 'gp:A', 'xmacro:combo', 'app:Steam', ''):
            self.assertFalse(held_keys.is_holdable(tag), tag)
        self.assertEqual(held_keys.mouse_fields('shift+mouse:left+mouse:middle'), {'lclick', 'mclick'})


class StickHoldRuntimeTests(unittest.TestCase):
    def setUp(self):
        from engine.run_controller import RunController
        from scene.gp_stick_item import GpStickItem
        self.scene = QGraphicsScene()
        self.scene.setSceneRect(0, 0, 1920, 1080)
        self.view = QGraphicsView(self.scene)
        self.view.resize(1920, 1080)
        self.stick = GpStickItem(GamepadStickData(x=400, y=300, mode='wasd', activation='hold',
                                                  activation_keys='mouse:left', lclick='q'))
        self.scene.addItem(self.stick)
        self.scene.button_items = [self.stick]
        self.ctrl = RunController(self.scene, self.view)
        self.ctrl.cursor_input._model = AdaptivePointer(QRect(-10000, -10000, 20000, 20000))
        self.ctrl.cursor_input._model.independent = True
        self.held = [False]
        self.centre = self.view.mapToGlobal(self.view.mapFromScene(self.stick.circle_center_scene()))
        self.r = self.stick.circle_radius_scene()
        patches = [patch('core.held_keys.all_held', side_effect=lambda keys: self.held[0]),
                   patch('core.cursor_input._user32'),
                   patch('engine.run_controller.user32')]
        mocks = [p.start() for p in patches]
        self.cursor_api, self.key_api = mocks[1], mocks[2]
        self.key_api.GetAsyncKeyState.side_effect = lambda vk: 0x8000 if (vk == 0x01 and self.held[0]) else 0
        self.trigger = patch.object(self.ctrl, '_smart_trigger').start()
        self.addCleanup(patch.stopall)

    def tearDown(self):
        self.scene.clear()

    def at(self, dx, dy):
        self.ctrl.cursor_input._model.position = (self.centre.x() + dx, self.centre.y() + dy)
        self.ctrl._poll_gp_sticks()

    def pressed(self):
        return [c.args[0] for c in self.trigger.call_args_list if c.args[1] == 'p']

    def test_moving_in_the_circle_without_holding_does_nothing(self):
        for dx, dy in ((0, 0), (40, 0), (-30, 20), (self.r * 0.8, 0)):
            self.at(dx, dy)
        self.assertIsNone(self.ctrl._active_gp_stick)
        self.trigger.assert_not_called()

    def test_press_inside_drags_from_the_fixed_centre_and_release_stops(self):
        self.at(self.r * 0.6, 0)                      # hovering to the right, not held: nothing
        self.held[0] = True
        self.at(self.r * 0.6, 0)                      # press here: walks right straight away
        self.assertIs(self.ctrl._active_gp_stick, self.stick)
        self.assertIn('d', self.pressed())
        self.cursor_api.SetCursorPos.assert_not_called()   # cursor stays where you pressed
        self.at(0, -self.r * 3)                       # dragged far out of the circle, still held: keeps going
        self.assertIs(self.ctrl._active_gp_stick, self.stick)
        self.assertIn('w', self.pressed())
        self.held[0] = False
        self.at(0, -self.r * 3)                       # let go: stops at once
        self.assertIsNone(self.ctrl._active_gp_stick)
        self.trigger.assert_any_call('w', 'r')
        self.assertNotIn('q', self.pressed())         # left button is the hold key, not the lclick action

    def test_cursor_stays_on_the_circle_edge_while_held(self):
        import math
        self.held[0] = True
        self.at(self.r * 0.5, 0)
        self.at(self.r * 3, 0)                        # dragged far to the right
        x, y = self.ctrl.cursor_input._model.position
        self.assertAlmostEqual(math.hypot(x - self.centre.x(), y - self.centre.y()), self.r, delta=2)
        self.assertIn('d', self.pressed())
        self.held[0] = False
        self.at(self.r * 3, 0)                        # let go: free again, nothing pulls it back
        self.assertEqual(self.ctrl.cursor_input._model.position[0], self.centre.x() + self.r * 3)

    def test_confinement_can_be_turned_off(self):
        self.stick.data.confine_cursor = False
        self.held[0] = True
        self.at(self.r * 0.5, 0)
        self.at(self.r * 3, 0)
        self.assertEqual(self.ctrl.cursor_input._model.position[0], self.centre.x() + self.r * 3)
        self.assertIs(self.ctrl._active_gp_stick, self.stick)  # still walking, just not confined

    def test_holding_before_entering_the_circle_does_not_start_it(self):
        self.held[0] = True
        self.at(self.r * 4, 0)                        # held outside
        self.at(self.r * 0.6, 0)                      # moved in while still held
        self.assertIsNone(self.ctrl._active_gp_stick)
        self.held[0] = False
        self.at(self.r * 0.6, 0)
        self.held[0] = True
        self.at(self.r * 0.6, 0)                      # a fresh press inside does
        self.assertIs(self.ctrl._active_gp_stick, self.stick)

    def test_press_in_the_dead_zone_does_not_walk(self):
        self.held[0] = True
        self.at(1, 1)
        self.assertIs(self.ctrl._active_gp_stick, self.stick)
        self.assertEqual(self.pressed(), [])

    def test_hover_sticks_keep_the_old_behaviour(self):
        self.stick.data.activation = 'hover'
        self.at(0, 0)
        self.assertIs(self.ctrl._active_gp_stick, self.stick)


class StickEditorActivationTests(unittest.TestCase):
    def setUp(self):
        load_locale('zh-CN')

    def editor(self, **kw):
        from types import SimpleNamespace
        from views.gp_stick_editor_dialog import GpStickEditorDialog
        data = GamepadStickData(mode='wasd', **kw)
        dialog = GpStickEditorDialog(SimpleNamespace(data=data, update=lambda: None), None, xmacros=[], apps=[])

        def cleanup():
            dialog.close()
            dialog.deleteLater()
            app.processEvents()
        self.addCleanup(cleanup)
        return dialog, data

    def test_activation_is_its_own_section_and_hover_is_the_default(self):
        dialog, _ = self.editor()
        self.assertTrue(dialog._rb_hover.isChecked())
        self.assertFalse(dialog._act_keys_box.isVisibleTo(dialog))
        self.assertTrue(dialog._release_slider.isEnabled())
        self.assertTrue(dialog._tag_inputs['lclick'].isEnabled())

    def test_hold_mode_shows_the_key_greys_release_and_the_taken_mouse_field(self):
        dialog, data = self.editor()
        dialog._rb_hold.click()
        self.assertTrue(dialog._act_keys_box.isVisibleTo(dialog))
        self.assertEqual(dialog._act_keys_input.get_value(), 'mouse:left')
        self.assertFalse(dialog._release_slider.isEnabled())
        self.assertFalse(dialog._tag_inputs['lclick'].isEnabled())
        self.assertTrue(dialog._tag_inputs['rclick'].isEnabled())
        dialog._focus_widget = dialog._act_keys_input
        dialog._insert_to_focused('gp:A')                       # not something you can hold
        self.assertEqual(dialog._act_keys_input.get_value(), 'mouse:left')
        self.assertTrue(dialog._act_keys_error.isVisibleTo(dialog))
        dialog._act_keys_input.set_value('')
        dialog._insert_to_focused('mouse:middle')
        self.assertTrue(dialog._tag_inputs['lclick'].isEnabled())
        self.assertFalse(dialog._tag_inputs['mclick'].isEnabled())
        self.assertTrue(dialog._confine_chk.isChecked())          # on by default
        dialog._confine_chk.setChecked(False)
        dialog._apply_to_data()
        self.assertEqual((data.activation, data.activation_keys, data.confine_cursor),
                         ('hold', 'mouse:middle', False))

    def test_saved_hold_settings_come_back(self):
        dialog, _ = self.editor(activation='hold', activation_keys='shift+mouse:x1')
        self.assertTrue(dialog._rb_hold.isChecked())
        self.assertEqual(dialog._act_keys_input.get_value(), 'shift+mouse:x1')
        self.assertFalse(dialog._tag_inputs['xbutton1'].isEnabled())
        dialog._rb_hover.click()
        self.assertTrue(dialog._tag_inputs['xbutton1'].isEnabled())

    def test_old_profiles_load_as_hover(self):
        data = GamepadStickData.from_dict({'type': 'gp_stick', 'x': 0, 'y': 0, 'mode': 'wasd'})
        self.assertEqual((data.activation, data.activation_keys), ('hover', 'mouse:left'))


if __name__ == '__main__':
    unittest.main()
