"""Run toolbar: assist capsules (pause for this run only) and collapsing into the bubble."""

import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PyQt6.QtCore import QPoint, QRect, Qt
from PyQt6.QtTest import QSignalSpy, QTest
from PyQt6.QtWidgets import QApplication

from core.i18n import load_locale
from engine.run_controller import RunController
from views.overlay_window import OverlayWindow
from views.run_toolbar import CollapsedBubble, RunToolbar

app = QApplication.instance() or QApplication([])


class AssistChipTests(unittest.TestCase):
    def setUp(self):
        load_locale('zh-CN')
        self.bar = RunToolbar()
        self.bar.show()
        app.processEvents()

    def tearDown(self):
        self.bar.close()
        app.processEvents()

    def test_old_f2_f4_f5_buttons_are_gone(self):
        from views.edit_toolbar import _IconTextBtn
        labels = [b._text_lbl.text() for b in self.bar.findChildren(_IconTextBtn) if hasattr(b, '_text_lbl')]
        self.assertFalse(any(k in ' '.join(labels) for k in ('键盘辅助', '悬浮球', '语音')))

    def test_available_chip_clicks_unavailable_does_not(self):
        spy = QSignalSpy(self.bar.assist_clicked)
        self.bar.set_assist('gamepad', True, True)
        self.bar.set_assist('camera', False, False, '本方案没有启用摄像头辅助')
        for key in ('gamepad', 'camera'):
            chip = self.bar._chips[key]
            QTest.mouseClick(chip, Qt.MouseButton.LeftButton, pos=chip.rect().center())
        self.assertEqual([list(a) for a in spy], [['gamepad']])
        self.assertIn('点击切换', self.bar._chips['gamepad'].toolTip())
        self.assertEqual(self.bar._chips['camera'].toolTip(), '本方案没有启用摄像头辅助')
        self.assertFalse(self.bar._chips['camera'].on)

    def test_hover_outline_only_when_available(self):
        chip = self.bar._chips['voice']
        self.bar.set_assist('voice', False, True)
        chip._hover = True
        chip._restyle()
        self.assertIn('#777', chip.styleSheet())
        self.bar.set_assist('voice', False, False, 'x')
        self.assertNotIn('#777', chip.styleSheet())

    def test_keyboard_chip_shows_mode_and_hotkey(self):
        self.bar.set_assist('keyboard', True, True, '', 'zone')
        self.assertIn('区域模式', self.bar._chips['keyboard'].text())
        self.assertIn('[F2]', self.bar._chips['keyboard'].toolTip())

    def test_auto_centre_button_gone_and_passthrough_is_a_grey_segment(self):
        from core.constants import PT_OFF, PT_ON
        from views.edit_toolbar import _IconTextBtn
        labels = ' '.join(b._text_lbl.text() for b in self.bar.findChildren(_IconTextBtn) if hasattr(b, '_text_lbl'))
        self.assertNotIn('回中', labels)
        self.assertEqual(self.bar._pt_seg._accent, '#555555')
        spy = QSignalSpy(self.bar.pt_clicked)
        self.bar.update_pt_mode(PT_OFF)
        self.bar._pt_btns[PT_OFF].click()                      # already selected: nothing
        self.bar._pt_btns[PT_ON].click()
        self.assertEqual([list(a) for a in spy], [[PT_ON]])
        self.bar.update_pt_mode(PT_ON)                          # F9 / elsewhere
        self.assertEqual(self.bar._pt_seg._selected, PT_ON)
        self.assertIn('完全穿透', self.bar._pt_btns[PT_ON].text())
        self.assertIn('按钮拦截', self.bar._pt_btns[PT_OFF].text())

    def test_collapse_button_emits(self):
        spy = QSignalSpy(self.bar.collapse_clicked)
        self.bar._collapse_btn.click()
        self.assertEqual(len(spy), 1)


class PauseTests(unittest.TestCase):
    def controller(self):
        rc = RunController.__new__(RunController)
        rc._paused = set()
        rc._smart_trigger = Mock()
        rc._gp_assist = Mock(release=Mock(return_value=[('gp:A', 'r')]), tick=Mock(return_value=[]))
        rc._cam_assist = Mock(release=Mock(return_value=[('w', 'r')]), tick=Mock(return_value=[]))
        rc._voice_held = ['shift']
        rc._voice_taps, rc._voice_stops, rc._voice_repeats = {}, {}, {}
        rc._active = True
        rc._profile_transition = False
        return rc

    def test_pause_releases_and_stops_output_keeps_runtimes(self):
        rc = self.controller()
        for name in ('gamepad', 'camera', 'voice'):
            rc.set_assist_paused(name, True)
        calls = [c.args for c in rc._smart_trigger.call_args_list]
        self.assertEqual(calls, [('gp:A', 'r'), ('w', 'r'), ('shift', 'r')])
        rc._poll_gamepad_assist()
        rc._poll_camera_assist()
        rc._gp_assist.tick.assert_not_called()
        rc._cam_assist.tick.assert_not_called()
        rc._gp_assist.stop.assert_not_called()                 # virtual pad stays plugged in
        rc._cam_assist.stop.assert_not_called()                # camera stays open
        rc._smart_trigger.reset_mock()
        rc._on_voice_command('跳', 'space', 'click')
        rc._smart_trigger.assert_not_called()

    def test_resume_ticks_again(self):
        rc = self.controller()
        rc.set_assist_paused('gamepad', True)
        rc.set_assist_paused('gamepad', False)
        rc._poll_gamepad_assist()
        rc._gp_assist.tick.assert_called_once()
        self.assertFalse(rc.assist_paused('gamepad'))


class CollapseTests(unittest.TestCase):
    def setUp(self):
        load_locale('zh-CN')
        self.screen = QRect(0, 0, 1920, 1080)
        self.screen_patch = patch('PyQt6.QtWidgets.QApplication.primaryScreen',
                                  return_value=SimpleNamespace(geometry=lambda: self.screen))
        self.screen_patch.start()
        self.saved = {}
        self.win = SimpleNamespace(
            _current_mode='run', _run_collapsed=False,
            _run_toolbar=RunToolbar(), _collapsed_bubble=CollapsedBubble(),
            _scene=SimpleNamespace(get_config=lambda: self.saved, save_config=Mock()))
        self.win._persist_view_state = lambda key, value: self.saved.__setitem__(key, value)
        self.win._on_run_toolbar_moved = lambda x, y: OverlayWindow._on_run_toolbar_moved(self.win, x, y)
        self.win._run_toolbar.setGeometry(300, 900, 880, 106)
        self.win._run_toolbar.show()

    def tearDown(self):
        self.screen_patch.stop()
        self.win._run_toolbar.close()
        self.win._collapsed_bubble.close()
        app.processEvents()

    def test_collapse_puts_bubble_on_toolbar_top_left_and_expand_grows_from_it(self):
        OverlayWindow._collapse_run_toolbar(self.win)
        self.assertFalse(self.win._run_toolbar.isVisible())
        self.assertTrue(self.win._collapsed_bubble.isVisible())
        self.assertEqual(self.win._collapsed_bubble.pos(), self.win._run_toolbar.frameGeometry().topLeft())
        self.assertTrue(self.saved['bubble_collapsed'])
        self.win._collapsed_bubble.move(500, 200)               # dragged
        OverlayWindow._on_bubble_moved(self.win, 500, 200)
        self.assertEqual((self.saved['run_toolbar_x'], self.saved['run_toolbar_y']), (500, 200))
        OverlayWindow._expand_run_toolbar(self.win)
        self.assertFalse(self.win._collapsed_bubble.isVisible())
        self.assertTrue(self.win._run_toolbar.isVisible())
        self.assertEqual(self.win._run_toolbar.pos(), QPoint(500, 200))
        self.assertFalse(self.saved['bubble_collapsed'])

    def test_expand_near_the_right_edge_stays_on_screen(self):
        OverlayWindow._collapse_run_toolbar(self.win)
        screen = self.screen
        self.win._collapsed_bubble.move(screen.right() - 70, 200)
        OverlayWindow._expand_run_toolbar(self.win)
        self.assertLessEqual(self.win._run_toolbar.frameGeometry().right(), screen.right())


if __name__ == '__main__':
    unittest.main()
