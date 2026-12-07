"""「我的键盘」: highlights, tooltips, editing a key through the key-remap dialog."""

import unittest
from unittest.mock import patch

from PyQt6.QtTest import QSignalSpy
from PyQt6.QtWidgets import QApplication

from core.i18n import load_locale
from views.keyboard_overview_dialog import KeyboardOverviewDialog, action_text, key_label

app = QApplication.instance() or QApplication([])

REMAPS = [
    {'src': 'w', 'dst': 'mouse:left', 'mode': 'hold', 'enabled': True},
    {'src': 'x', 'dst': 'gp:LB', 'mode': 'hold', 'enabled': False},
    {'src': 'f3', 'dst': 'q', 'mode': 'hold', 'enabled': True},
    {'src': 'num 5', 'dst': 'space', 'mode': 'toggle', 'enabled': True},
    {'src': 'k', 'dst': '', 'mode': 'hold', 'enabled': True},          # incomplete: ignored
]


class KeyboardOverviewTests(unittest.TestCase):
    def setUp(self):
        load_locale('zh-CN')
        self.dialog = KeyboardOverviewDialog(REMAPS, True, {'f3'})
        self.dialog.show()
        app.processEvents()
        self.keys = self.dialog._keyboard.keys

    def tearDown(self):
        self.dialog.close()
        app.processEvents()

    def test_every_capturable_key_is_on_the_board(self):
        from core.keyboard_hook import _CAPTURE_NAME_POOL
        self.assertEqual(set(_CAPTURE_NAME_POOL) - set(self.keys), set())

    def test_active_disabled_reserved_and_plain_keys(self):
        self.assertTrue(self.keys['w'].property('active'))
        self.assertTrue(self.keys['num 5'].property('active'))
        for name in ('x', 'f3'):          # switched off / clashes with a hotkey
            self.assertTrue(self.keys[name].property('mapped'))
            self.assertFalse(self.keys[name].property('active'))
        self.assertFalse(self.keys['k'].property('mapped'))
        self.assertIn('鼠标左键', self.keys['w'].toolTip())
        self.assertIn('按住', self.keys['w'].toolTip())
        self.assertIn('已停用', self.keys['x'].toolTip())
        self.assertIn('快捷键冲突', self.keys['f3'].toolTip())
        self.assertIn('锁定', self.keys['num 5'].toolTip())
        self.assertTrue(self.dialog._enable.isChecked())

    def test_global_switch_off_unticks_the_footer_toggle_and_dims_all(self):
        self.dialog.set_remaps(REMAPS, False, set())
        self.assertFalse(self.dialog._enable.isChecked())
        self.assertFalse(self.keys['w'].property('active'))
        self.assertIn('已关闭', self.keys['w'].toolTip())

    def test_footer_toggle_sits_beside_the_button_and_emits(self):
        footer = self.dialog._ui_footer.layout()
        self.assertLess(footer.indexOf(self.dialog._enable), footer.indexOf(self.dialog._remap_btn))
        spy = QSignalSpy(self.dialog.enabled_changed)
        self.dialog._enable.mousePressEvent(None)
        self.assertEqual([list(a) for a in spy], [[False]])
        self.assertFalse(self.keys['w'].property('active'))
        self.dialog._enable.mousePressEvent(None)
        self.assertEqual([list(a) for a in spy], [[False], [True]])
        self.assertTrue(self.keys['w'].property('active'))

    def test_clicking_a_key_and_opening_remap_emit(self):
        clicked = QSignalSpy(self.dialog.key_clicked)
        opened = QSignalSpy(self.dialog.open_remap)
        self.keys['caps lock'].click()
        self.dialog._remap_btn.click()
        self.assertEqual([list(a) for a in clicked], [['caps lock']])
        self.assertEqual(len(opened), 1)

    def test_labels(self):
        self.assertEqual((key_label('num 7'), key_label('a'), key_label('pageup')), ('7', 'A', 'PgUp'))
        self.assertEqual(action_text('mouse:left+ctrl'), '鼠标左键 + Ctrl')
        self.assertIn('LB', action_text('gp:LB'))


class FocusKeyTests(unittest.TestCase):
    def setUp(self):
        load_locale('zh-CN')
        from views.key_remap_dialog import KeyRemapDialog
        with patch('views.ui_components.dialog_size', side_effect=lambda d, p: p):
            self.dialog = KeyRemapDialog(key_remaps=[dict(r) for r in REMAPS[:2]])
        self.dialog.show()
        app.processEvents()

    def tearDown(self):
        self.dialog.close()
        app.processEvents()

    def test_existing_key_is_selected_and_new_key_is_prefilled(self):
        self.dialog.focus_key('x')
        self.assertEqual(self.dialog._current_idx, 1)
        self.dialog.focus_key('caps lock')
        self.assertEqual(len(self.dialog._remaps), 3)
        self.assertEqual(self.dialog._remaps[-1]['src'], 'caps lock')
        self.assertEqual(self.dialog._current_idx, 2)
        self.assertFalse(self.dialog._capturing)


class ToolbarEntryTests(unittest.TestCase):
    def test_my_keyboard_button_sits_before_key_remap(self):
        load_locale('zh-CN')
        from views.edit_toolbar import EditToolbar
        bar = EditToolbar()
        bar.show()
        bar.set_input_tab('keyboard')
        app.processEvents()
        spy = QSignalSpy(bar.my_keyboard_clicked)
        bar._my_keyboard_btn.click()
        self.assertEqual(len(spy), 1)
        self.assertLess(bar._my_keyboard_btn.x(), bar._remap_btn.x())
        bar.close()


if __name__ == '__main__':
    unittest.main()
