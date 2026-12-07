"""
TEGG Touch - 连点 (2026-12-04, 借鉴 FKB 1.7): 按住鼠标键期间按间隔反复点击该字段的动作。
"""

import os
import sys
import time
import unittest
from unittest.mock import patch

project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if project_root not in sys.path:
    sys.path.insert(0, project_root)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QEventLoop, QTimer  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

from core import click_repeat  # noqa: E402
from core.i18n import load_locale  # noqa: E402
from models.button_model import ButtonData  # noqa: E402
from models.wheel_model import WheelSectorData  # noqa: E402

app = QApplication.instance() or QApplication([])


def wait(ms):
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


class RepeatRulesTests(unittest.TestCase):
    def test_normalize_and_clamp(self):
        self.assertEqual(click_repeat.normalize({'lclick': {'interval': 3, 'press': 50},
                                                 'wheelup': {'interval': 80}, 'rclick': 'x'}),
                         {'lclick': {'interval': 10, 'press': 8}})        # min interval, press ends early
        self.assertEqual(click_repeat.timing({'mclick': {'interval': 100, 'press': 95}}, 'mclick'), (100, 92))
        self.assertIsNone(click_repeat.timing({}, 'lclick'))
        self.assertIsNone(click_repeat.timing(None, 'lclick'))


class RepeatRuntimeTests(unittest.TestCase):
    def setUp(self):
        from engine.run_controller import RunController
        from types import SimpleNamespace
        self.ctrl = RunController(SimpleNamespace(button_items=[]), None)
        self.calls = []
        patcher = patch.object(type(self.ctrl), '_smart_trigger',
                               lambda _self, key, action: self.calls.append((key, action, time.perf_counter())))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_holding_clicks_repeatedly_and_releasing_stops_with_the_key_up(self):
        data = ButtonData(lclick='q', click_repeat={'lclick': {'interval': 40, 'press': 15}})
        self.ctrl._press_click_slot('lclick', data, 'q')
        self.assertEqual(self.calls[0][:2], ('q', 'p'))                # first click straight away
        wait(230)
        self.ctrl._release_click_slot('lclick', data, 'q')
        downs = [c for c in self.calls if c[1] == 'p']
        ups = [c for c in self.calls if c[1] == 'r']
        self.assertGreaterEqual(len(downs), 2)                         # repeats (exact count depends on load)
        self.assertEqual(len(downs), len(ups))                         # every click is let go
        self.assertEqual(self.ctrl._click_repeats, {})
        self.assertEqual(self.ctrl._active_key_count, 0)
        count = len(self.calls)
        wait(100)
        self.assertEqual(len(self.calls), count)                       # nothing after release

    def test_fields_without_repeat_keep_press_and_release(self):
        data = ButtonData(rclick='e')
        with patch.object(self.ctrl, 'on_action_triggered') as action:
            self.ctrl._press_click_slot('rclick', data, 'e')
            self.ctrl._release_click_slot('rclick', data, 'e')
        self.assertEqual([c.args[2] for c in action.call_args_list], ['p', 'r'])
        self.assertEqual(self.calls, [])

    def test_moba_and_profile_switch_never_repeat(self):
        for btn_type in ('moba', 'profile_switch'):
            data = ButtonData(btn_type=btn_type, click_repeat={'lclick': {'interval': 40}})
            self.assertIsNone(self.ctrl._click_repeat_timing(data, 'lclick'))

    def test_stopping_run_mode_lets_go(self):
        data = ButtonData(lclick='q', click_repeat={'lclick': {'interval': 500, 'press': 300}})
        self.ctrl._press_click_slot('lclick', data, 'q')
        self.ctrl._stop_click_repeats()
        self.assertEqual([c[1] for c in self.calls], ['p', 'r'])


class RepeatEditorTests(unittest.TestCase):
    def setUp(self):
        load_locale('zh-CN')

    def editor(self, data):
        from types import SimpleNamespace
        from views.button_editor_dialog import ButtonEditorDialog
        dialog = ButtonEditorDialog(SimpleNamespace(data=data, update=lambda: None), None, xmacros=[], apps=[])

        def cleanup():
            dialog.close()
            dialog.deleteLater()
            app.processEvents()
        self.addCleanup(cleanup)
        return dialog

    def test_chip_per_click_field_and_saving(self):
        data = ButtonData(lclick='q', click_repeat={'rclick': {'interval': 120, 'press': 40}})
        dialog = self.editor(data)
        self.assertEqual(set(dialog._click_repeat_ui), set(click_repeat.FIELDS))   # no wheel / hover
        chip, interval, press = dialog._click_repeat_ui['rclick']
        self.assertTrue(chip.isChecked())
        self.assertEqual((interval.text(), press.text()), ('120', '40'))
        lchip, linterval, lpress = dialog._click_repeat_ui['lclick']
        self.assertFalse(lchip.isChecked())
        lchip.click()
        linterval.setText('60')
        lpress.setText('20')
        chip.click()                                                    # rclick off again
        dialog._on_save()
        self.assertEqual(data.click_repeat, {'lclick': {'interval': 60, 'press': 20}})

    def test_wheel_sectors_get_it_too_and_the_brush_copies_it(self):
        from core import button_config
        sector = WheelSectorData(name='↑', click_repeat={'lclick': {'interval': 50, 'press': 20}})
        dialog = self.editor(sector)
        self.assertTrue(dialog._click_repeat_ui['lclick'][0].isChecked())
        target = ButtonData()
        button_config.apply(target, button_config.extract(sector))
        self.assertEqual(target.click_repeat, {'lclick': {'interval': 50, 'press': 20}})
        target.click_repeat['lclick']['interval'] = 999
        self.assertEqual(sector.click_repeat['lclick']['interval'], 50)  # copied, not shared


if __name__ == '__main__':
    unittest.main()
