"""Edit toolbar input-form tabs: grouping, switching, and remembering the last tab."""

import json
import os
import tempfile
import unittest
from unittest.mock import patch

from PyQt6.QtCore import QPoint
from PyQt6.QtTest import QSignalSpy
from PyQt6.QtWidgets import QApplication

from core import config_manager as config
from core.i18n import load_locale
from views.edit_toolbar import EditToolbar

app = QApplication.instance() or QApplication([])


class ToolbarInputTabTests(unittest.TestCase):
    def setUp(self):
        load_locale('zh-CN')
        self.toolbar = EditToolbar()
        self.toolbar.resize(1070, self.toolbar.height())
        self.toolbar.show()
        app.processEvents()

    def tearDown(self):
        self.toolbar.close()
        app.processEvents()

    def page_of(self, widget):
        stack = self.toolbar._input_stack
        return next(i for i in range(stack.count()) if stack.widget(i).isAncestorOf(widget))

    def test_buttons_are_grouped_by_input_form(self):
        bar = self.toolbar
        for widget in (bar._mode_switch, bar._add_kb_btn, bar._voice_btn,
                       bar._keyboard_btn, bar._switch_btn):
            self.assertEqual(self.page_of(widget), 0)
        self.assertEqual(self.page_of(bar._remap_btn), 1)
        self.assertEqual(self.page_of(bar._gp_map_btn), 2)
        self.assertTrue(bar._gp_map_btn.isEnabled())   # state-driven entry, see test_gamepad_assist
        # Row 1 keeps profile, sliders and window buttons; the switch entry moved below it.
        header_y = bar._profile_btn.mapTo(bar, QPoint()).y()
        self.assertGreater(bar._input_tabs.mapTo(bar, QPoint()).y(), header_y)
        self.assertGreater(bar._switch_btn.mapTo(bar, QPoint()).y(),
                           bar._input_tabs.mapTo(bar, QPoint()).y())
        # Start stays outside the tab pages and wider than component entries.
        self.assertFalse(bar._input_stack.isAncestorOf(bar._run_btn))
        self.assertGreater(bar._run_btn.width(), bar._remap_btn.width())

    def test_clicking_a_tab_switches_page_and_reports_it_once(self):
        bar = self.toolbar
        spy = QSignalSpy(bar.input_tab_changed)
        bar._input_tabs.buttons['keyboard'].click()
        self.assertEqual(bar._input_stack.currentIndex(), 1)
        self.assertTrue(bar._input_tabs.buttons['keyboard'].isChecked())
        self.assertFalse(bar._input_tabs.buttons['mouse'].isChecked())
        bar._input_tabs.buttons['keyboard'].click()
        self.assertEqual([list(args) for args in spy], [['keyboard']])

    def test_restoring_a_tab_is_silent_and_rejects_unknown_values(self):
        bar = self.toolbar
        spy = QSignalSpy(bar.input_tab_changed)
        bar.set_input_tab('gamepad')
        self.assertEqual(bar._input_stack.currentIndex(), 2)
        bar.set_input_tab('camera')
        self.assertEqual(bar._input_stack.currentIndex(), 3)
        bar.set_input_tab('bogus')
        self.assertEqual(bar._input_stack.currentIndex(), 0)
        self.assertEqual(len(spy), 0)

    def test_switching_tabs_keeps_toolbar_geometry(self):
        bar = self.toolbar
        geometry = bar.geometry()
        for tab in ('keyboard', 'gamepad', 'camera', 'mouse'):
            bar._input_tabs.buttons[tab].click()
            app.processEvents()
            self.assertEqual(bar.geometry(), geometry)


class InputTabSettingTests(unittest.TestCase):
    def test_last_tab_is_saved_globally_and_invalid_values_are_ignored(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, 'hotkeys.json')
            with patch.object(config, 'HOTKEYS_FILE', path):
                self.assertNotIn('toolbar_input_tab', config.load_hotkeys())
                config.save_hotkeys({'toolbar_input_tab': 'keyboard'})
                self.assertEqual(config.load_hotkeys()['toolbar_input_tab'], 'keyboard')
                with open(path, 'w', encoding='utf-8') as target:
                    json.dump({'toolbar_input_tab': 'bogus'}, target)
                self.assertNotIn('toolbar_input_tab', config.load_hotkeys())


if __name__ == '__main__':
    unittest.main()
