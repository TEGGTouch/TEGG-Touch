"""Zone key mapping: rules, hook reference counting, run-mode selection, profile data, UI."""

import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from PyQt6.QtCore import QRect
from PyQt6.QtTest import QSignalSpy
from PyQt6.QtWidgets import QApplication

from core import config_manager as config
from core import key_zones, keyboard_hook
from core.i18n import load_locale

app = QApplication.instance() or QApplication([])


class ZoneRuleTests(unittest.TestCase):
    def test_f_row_and_hotkeys_are_skipped_and_keys_move_between_zones(self):
        zones, skipped = key_zones.assign([], ['q', 'w', 'f1', 'f12', 'esc'], 'w', reserved={'esc'})
        self.assertEqual(zones[0]['keys'], ['q', 'w'])
        self.assertEqual(skipped, ['f1', 'f12', 'esc'])
        zones, _ = key_zones.assign(zones, ['w', 'a'], 'a')
        self.assertEqual([z['keys'] for z in zones], [['q'], ['w', 'a']])
        zones, _ = key_zones.assign(zones, ['q'], 'up')      # zone 1 keeps colour, new target
        self.assertEqual((zones[0]['dst'], zones[0]['color']), ('up', key_zones.ZONE_COLORS[0]))
        zones = key_zones.remove_keys(zones, ['q'])
        self.assertEqual(len(zones), 1)                       # emptied zone is dropped

    def test_colours_are_distinct_and_reuse_freed_colours_in_order(self):
        zones = []
        for i, key in enumerate('abcd'):
            zones, _ = key_zones.assign(zones, [key], key)
        colours = [z['color'] for z in zones]
        self.assertEqual(colours, list(key_zones.ZONE_COLORS[:4]))
        zones = key_zones.remove_keys(zones, ['b'])            # frees the 2nd colour
        zones, _ = key_zones.assign(zones, ['e'], 'e')
        self.assertEqual(zones[-1]['color'], key_zones.ZONE_COLORS[1])
        self.assertEqual(len({z['color'] for z in zones}), len(zones))

    def test_normalize_repairs_bad_data_and_converts_to_hold_remaps(self):
        zones = key_zones.normalize_zones([
            {'id': 1, 'color': '#38BDF8', 'keys': ['Q', 'f3', 'w'], 'dst': 'w'},
            {'id': 1, 'color': '#38BDF8', 'keys': ['w', 'a'], 'dst': 'a'},     # dup id/colour/key
            {'keys': ['s'], 'dst': ''}, 'junk'])
        self.assertEqual([z['keys'] for z in zones], [['q', 'w'], ['a']])
        self.assertEqual(len({z['id'] for z in zones}), 2)
        self.assertEqual(len({z['color'] for z in zones}), 2)
        remaps = key_zones.zones_to_remaps(zones, reserved={'a'})
        self.assertEqual(remaps, [{'src': 'q', 'dst': 'w', 'mode': 'hold', 'enabled': True},
                                  {'src': 'w', 'dst': 'w', 'mode': 'hold', 'enabled': True}])


class HookRefcountTests(unittest.TestCase):
    def setUp(self):
        self.events = []
        self.patches = [patch('core.keyboard_hook.press_key', side_effect=lambda sc, ext: self.events.append(('p', sc))),
                        patch('core.keyboard_hook.release_key', side_effect=lambda sc, ext: self.events.append(('r', sc)))]
        for p in self.patches:
            p.start()
        keyboard_hook.set_remaps(key_zones.zones_to_remaps(
            [{'keys': ['q', 'w', 'e'], 'dst': 'up'}]), True)
        self.k = {n: keyboard_hook._resolve_scan(n) for n in ('q', 'w', 'e')}

    def tearDown(self):
        keyboard_hook.release_all()
        keyboard_hook.set_remaps([], False)
        for p in self.patches:
            p.stop()

    def test_target_held_until_last_key_of_zone_released(self):
        up = keyboard_hook._resolve_scan('up')[0]
        self.assertTrue(keyboard_hook._on_key_down(self.k['q']))
        keyboard_hook._on_key_down(self.k['w'])
        keyboard_hook._on_key_down(self.k['q'])               # auto-repeat is swallowed
        keyboard_hook._on_key_up(self.k['q'])
        self.assertEqual(self.events, [('p', up)])           # still held by W
        keyboard_hook._on_key_up(self.k['w'])
        self.assertEqual(self.events, [('p', up), ('r', up)])

    def test_release_all_releases_each_target_once(self):
        up = keyboard_hook._resolve_scan('up')[0]
        for name in ('q', 'w', 'e'):
            keyboard_hook._on_key_down(self.k[name])
        keyboard_hook.release_all()
        self.assertEqual(self.events, [('p', up), ('r', up)])
        self.assertEqual(keyboard_hook._hold_count, {})


class RunSelectionTests(unittest.TestCase):
    def remaps_for(self, cfg):
        from engine.run_controller import RunController
        ctrl = RunController(SimpleNamespace(get_config=lambda: cfg), None)
        ctrl._hotkeys = {'quit': 'f12'}
        with patch('engine.run_controller.keyboard_hook.set_remaps') as set_remaps, \
                patch('engine.run_controller.keyboard_hook.has_remaps', return_value=False), \
                patch('engine.run_controller.keyboard_hook.uninstall_hook'):
            ctrl._start_key_remap()
        return set_remaps.call_args.args[0]

    def test_only_the_selected_mode_is_used(self):
        cfg = {'key_remaps': [{'src': 'a', 'dst': 'b'}],
               'key_zones': [{'keys': ['q', 'w'], 'dst': 'up'}], 'key_remap_mode': 'single'}
        self.assertEqual([r['src'] for r in self.remaps_for(cfg)], ['a'])
        cfg['key_remap_mode'] = 'zone'
        self.assertEqual(sorted(r['src'] for r in self.remaps_for(cfg)), ['q', 'w'])

    def test_profile_switch_off_installs_nothing(self):
        """「我的键盘」底栏「运行时启用键盘辅助」关掉: 两种模式都不装映射"""
        for mode in ('single', 'zone'):
            cfg = {'key_remaps': [{'src': 'a', 'dst': 'b'}], 'key_zones': [{'keys': ['q'], 'dst': 'up'}],
                   'key_remap_mode': mode, 'key_remap_enabled': False}
            self.assertEqual(self.remaps_for(cfg), [])


class ProfileDataTests(unittest.TestCase):
    def test_mode_and_zones_roundtrip_per_profile(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.multiple(config, PROFILES_DIR=os.path.join(directory, 'profiles'),
                                HOTKEYS_FILE=os.path.join(directory, 'hotkeys.json'),
                                CONFIG_FILE=os.path.join(directory, 'config.json')):
                config.init_profiles()
                config.create_profile('A', from_template=False)
                cfg = config.load_profile('A')
                self.assertEqual(cfg['key_remap_mode'], 'single')
                self.assertEqual(cfg['key_zones'], key_zones.default_zones())   # untouched profile gets the default board
                cfg['key_remap_mode'] = 'zone'
                cfg['key_zones'], _ = key_zones.assign([], ['q', 'f1'], 'w')
                config.save_profile('A', cfg)
                loaded = config.load_profile('A')
                self.assertEqual(loaded['key_remap_mode'], 'zone')
                self.assertEqual(loaded['key_zones'][0]['keys'], ['q'])


class ZoneUiTests(unittest.TestCase):
    def setUp(self):
        load_locale('zh-CN')
        from views.keyboard_overview_dialog import KeyboardOverviewDialog
        self.dialog = KeyboardOverviewDialog([], True, {'esc'}, zones=[], mode='single')
        self.dialog.show()
        app.processEvents()
        self.board = self.dialog._keyboard
        self.saved = QSignalSpy(self.dialog.zones_changed)

    def tearDown(self):
        self.dialog.close()
        app.processEvents()

    def test_mode_switch_emits_and_changes_controls(self):
        modes = QSignalSpy(self.dialog.mode_changed)
        self.assertTrue(self.dialog._remap_btn.isVisibleTo(self.dialog))
        self.dialog._mode_btns['zone'].click()
        self.assertEqual([list(a) for a in modes], [['zone']])
        self.assertTrue(self.dialog._zone_bar.isVisibleTo(self.dialog))
        self.assertEqual(self.dialog._remap_btn.text(), '打开区域映射')
        zone_open = QSignalSpy(self.dialog.open_zone_remap)
        self.dialog._remap_btn.click()
        self.assertEqual(len(zone_open), 1)
        self.assertIn('F1~F12', self.dialog._hint.text())

    def test_select_set_and_delete_zones(self):
        self.dialog._on_mode('zone')
        geo = lambda n: self.board.keys[n].geometry()
        self.board.select_rect(geo('q').united(geo('e')))
        self.assertEqual(self.board.selection, ['q', 'w', 'e'])
        self.board.toggle_key('f5')
        self.assertIn('不能加入', self.dialog._zone_status.text())
        with patch.object(self.dialog, 'pick_target', return_value='up') as pick:
            self.dialog._set_btn.click()
        self.assertEqual(pick.call_args.args, ('', 3))
        zones = self.saved[-1][0]
        self.assertEqual((zones[0]['keys'], zones[0]['dst']), (['q', 'w', 'e'], 'up'))
        self.assertEqual(self.board.selection, [])
        self.assertEqual(self.board.keys['w'].property('zone'), zones[0]['id'])
        self.assertIn('区域', self.board.zone_tooltip('w'))
        # editing exactly that zone pre-fills its target and keeps the colour
        self.board.set_selection(['q', 'w', 'e'])
        with patch.object(self.dialog, 'pick_target', return_value='w') as pick:
            self.dialog._set_selected()
        self.assertEqual(pick.call_args.args, ('up', 3))
        self.assertEqual(self.saved[-1][0][0]['color'], zones[0]['color'])
        self.board.set_selection(['w'])
        self.dialog._delete_btn.click()
        self.assertEqual(self.saved[-1][0][0]['keys'], ['q', 'e'])

    def test_reserved_and_f_keys_cannot_be_set(self):
        self.dialog._on_mode('zone')
        self.board.set_selection(['esc', 'f3'])
        self.assertFalse(self.dialog._set_btn.isEnabled())

    def test_single_mode_f_key_advice(self):
        self.assertIn('建议不改 F1~F12', self.board.keys['f6'].toolTip())


class DefaultBoardTests(unittest.TestCase):
    def test_frame_layout(self):
        zones = {z['dst']: set(z['keys']) for z in key_zones.default_zones()}
        self.assertEqual(set(zones), {'a', 'w', 's', 'd'})
        self.assertTrue({'`', 'tab', 'caps lock', 'shift'} <= zones['a'])
        self.assertTrue({'3', 'e', 'o'} <= zones['w'])
        self.assertTrue({'d', 'l', 'x', ','} <= zones['s'])
        self.assertTrue({'backspace', '\\', 'enter', 'right shift'} <= zones['d'])
        bottom_row = {'ctrl', 'windows', 'alt', 'space', 'right alt', 'right windows', 'menu', 'right ctrl'}
        self.assertFalse(bottom_row & set().union(*zones.values()))     # bottom row keeps its function
        every = [k for z in key_zones.default_zones() for k in z['keys']]
        self.assertEqual(len(every), len(set(every)))          # one zone per key
        self.assertFalse(set(every) & key_zones.F_ROW)


class ZoneDialogTests(unittest.TestCase):
    def setUp(self):
        load_locale('zh-CN')
        from views.zone_remap_dialog import ZoneRemapDialog
        with patch('views.ui_components.dialog_size', side_effect=lambda d, p: p):
            self.dialog = ZoneRemapDialog(zones=key_zones.default_zones(), active=True, reserved={'esc'})
        self.dialog.show()
        app.processEvents()

    def tearDown(self):
        self.dialog.close()
        app.processEvents()

    def test_status_list_and_save(self):
        self.assertIn('启用中', self.dialog._status_lbl.text())
        self.assertEqual(self.dialog._list.count(), 4)
        self.assertIn('→ A', self.dialog._list.item(0).text())
        saved = QSignalSpy(self.dialog.settings_saved)
        self.dialog._on_save()
        self.assertEqual(len(saved), 1)
        self.assertEqual(self.dialog.get_result()['key_zones'], key_zones.default_zones())

    def test_picked_keys_move_between_zones_and_skip_f_row(self):
        self.dialog._list.setCurrentRow(1)                   # the W zone
        self.dialog.apply_picked(['a', 'q', 'f4', 'esc', 'up'])
        zones = self.dialog._remaps
        self.assertEqual(zones[1]['keys'], ['a', 'q', 'up'])
        self.assertNotIn('a', zones[0]['keys'])               # moved out of the A zone
        self.assertNotIn('q', zones[0]['keys'])

    def test_capture_toggles_keys_and_stays_on(self):
        self.dialog._list.setCurrentRow(2)
        self.dialog._capturing = True
        with patch('core.keyboard_hook.poll_captured', side_effect=['num 5', 'num 5', 'f1', 'num 6']):
            for _ in range(4):
                self.dialog._poll_capture()
        self.assertTrue(self.dialog._capturing)
        self.assertIn('num 6', self.dialog._remaps[2]['keys'])
        self.assertNotIn('num 5', self.dialog._remaps[2]['keys'])
        self.assertNotIn('f1', self.dialog._remaps[2]['keys'])
        self.dialog._capturing = False

    def test_reset_default_and_inactive_status(self):
        self.dialog._remaps = [{'keys': ['q'], 'dst': 'x'}]
        self.dialog._reset_default()
        self.assertEqual(len(self.dialog._remaps), 4)
        from views.zone_remap_dialog import ZoneRemapDialog
        with patch('views.ui_components.dialog_size', side_effect=lambda d, p: p):
            other = ZoneRemapDialog(zones=[], active=False)
        self.assertIn('未启用', other._status_lbl.text())
        other.close()


class SingleDialogStatusTests(unittest.TestCase):
    def test_no_enable_checkbox_only_status_and_always_enabled_result(self):
        load_locale('zh-CN')
        from views.key_remap_dialog import KeyRemapDialog
        with patch('views.ui_components.dialog_size', side_effect=lambda d, p: p):
            dialog = KeyRemapDialog(key_remaps=[{'src': 'a', 'dst': 'b'}], enabled=False, active=False)
        self.assertFalse(hasattr(dialog, '_enable_cb'))
        self.assertIn('未启用', dialog._status_lbl.text())
        dialog._on_save()
        self.assertTrue(dialog.get_result()['key_remap_enabled'])
        dialog.close()

    def test_toolbar_has_zone_button_right_of_single(self):
        from views.edit_toolbar import EditToolbar
        bar = EditToolbar()
        bar.show()
        bar.set_input_tab('keyboard')
        app.processEvents()
        spy = QSignalSpy(bar.zone_remap_clicked)
        bar._zone_remap_btn.click()
        self.assertEqual(len(spy), 1)
        self.assertGreater(bar._zone_remap_btn.x(), bar._remap_btn.x())
        bar.close()


if __name__ == '__main__':
    unittest.main()
