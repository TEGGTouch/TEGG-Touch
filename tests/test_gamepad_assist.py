"""Gamepad Assist: mapping rules, profile config, HidHide session safety, driver setup,
run-mode integration and the UI. No real controller or driver is touched."""

import json
import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from PyQt6.QtCore import QPoint
from PyQt6.QtTest import QSignalSpy
from PyQt6.QtWidgets import QApplication

from core import config_manager as config
from core import gamepad_assist, hidhide
from core.i18n import load_locale
from core.xinput import PadState
from engine.gamepad_assist_runtime import GamepadAssistRuntime
from engine.gamepad_mapper import GamepadMapper, normalize_config, split_target

app = QApplication.instance() or QApplication([])

_bindings_dir = None


def setUpModule():
    """Controller bindings go to a temp file, never the developer's settings/."""
    global _bindings_dir
    from core import pad_bindings
    _bindings_dir = tempfile.TemporaryDirectory()
    pad_bindings.use_file(os.path.join(_bindings_dir.name, 'pad_bindings.json'))


def tearDownModule():
    from core import pad_bindings
    pad_bindings.use_file(None)
    _bindings_dir.cleanup()


def fresh_bindings():
    from core import pad_bindings
    path = os.path.join(_bindings_dir.name, 'pad_bindings.json')
    if os.path.exists(path):
        os.remove(path)
    pad_bindings.use_file(path)
    return pad_bindings


def pad(**kw):
    return PadState(connected=True, **kw)


def mapper(controllers, enabled=True):
    return GamepadMapper({'enabled': enabled, 'controllers': controllers})


class MapperTests(unittest.TestCase):
    def test_stick_direction_holds_key_until_centre_and_switches_sectors(self):
        m = mapper({'2': {'right_stick': {'mode': 'dir8', 'actions': {
            'up': 'gp:A', 'right': 'space', 'up_right': 'q'}}}})
        out = m.update({'2': pad(ry=0.9)})
        self.assertEqual(out.buttons, {'A'})
        self.assertEqual(out.actions, [])
        # 72° stays "up" thanks to sector hysteresis
        self.assertEqual(m.update({'2': pad(ry=0.9, rx=0.3)}).buttons, {'A'})
        out = m.update({'2': pad(rx=0.95)})
        self.assertEqual((out.buttons, out.actions), (set(), [('space', 'p')]))
        out = m.update({'2': pad(rx=0.95, ry=0.95)})
        self.assertEqual(out.actions, [('space', 'r'), ('q', 'p')])
        self.assertEqual(m.update({'2': pad(rx=0.1)}).actions, [('q', 'r')])

    def test_deadzone_has_an_exit_margin_and_four_way_mode(self):
        m = mapper({'1': {'left_stick': {'mode': 'dir4', 'deadzone': 40, 'actions': {
            'up': 'gp:Y', 'right': 'gp:B'}}}})
        self.assertEqual(m.update({'1': pad(ly=0.38)}).buttons, set())
        self.assertEqual(m.update({'1': pad(ly=0.41)}).buttons, {'Y'})
        self.assertEqual(m.update({'1': pad(ly=0.37)}).buttons, {'Y'})     # 40 - 5 margin
        self.assertEqual(m.update({'1': pad(ly=0.30)}).buttons, set())
        self.assertEqual(m.update({'1': pad(lx=0.7, ly=0.6)}).buttons, {'B'})   # 41° → right in 4-way

    def test_unmapped_inputs_forward_or_block_and_buttons_can_remap(self):
        forward = mapper({'1': {'buttons': {'X': 'q', 'LB': 'gp:RB'}}})
        out = forward.update({'1': pad(buttons=frozenset({'A', 'X', 'LB'}), lt=0.5, lx=0.4)})
        self.assertEqual(out.buttons, {'A', 'RB'})
        self.assertEqual(out.actions, [('q', 'p')])
        self.assertEqual(out.triggers['L'], 0.5)
        self.assertEqual(out.sticks['L'], (0.4, 0.0))
        block = mapper({'1': {'unmapped': 'block', 'buttons': {'X': 'gp:A'}}})
        out = block.update({'1': pad(buttons=frozenset({'A', 'X'}), lt=0.5)})
        self.assertEqual(out.buttons, {'A'})        # only the explicit mapping
        self.assertNotIn('L', out.triggers)
        self.assertIn('L', out.sticks)              # sticks keep their own "pass" mode

    def test_triggers_as_buttons_use_threshold_with_hysteresis(self):
        m = mapper({'1': {'buttons': {'RT': 'gp:A'}}})
        self.assertEqual(m.update({'1': pad(rt=0.10)}).buttons, set())
        self.assertEqual(m.update({'1': pad(rt=0.13)}).buttons, {'A'})
        self.assertEqual(m.update({'1': pad(rt=0.09)}).buttons, {'A'})
        self.assertEqual(m.update({'1': pad(rt=0.07)}).buttons, set())

    def test_two_controllers_merge_into_one_virtual_pad(self):
        m = mapper({'1': {'right_stick': {'mode': 'off'}},
                    '2': {'left_stick': {'mode': 'off'}, 'right_stick': {'mode': 'dir8',
                          'actions': {'down': 'gp:LT'}}}})
        out = m.update({'1': pad(lx=0.2, buttons=frozenset({'B'})),
                        '2': pad(ry=-0.9, buttons=frozenset({'Y'}))})
        self.assertEqual(out.sticks['L'], (0.2, 0.0))
        self.assertEqual(out.buttons, {'B', 'Y'})
        self.assertEqual(out.triggers['L'], 1.0)

    def test_unconfigured_controller_forwards_and_disconnect_releases(self):
        m = mapper({'3': {'buttons': {'A': 'space'}}})
        out = m.update({'1': pad(buttons=frozenset({'A'})), '3': pad(buttons=frozenset({'A'}))})
        self.assertEqual(out.buttons, {'A'})                 # controller 1 forwards by default
        self.assertEqual(out.actions, [('space', 'p')])
        out = m.update({'1': pad(), '3': PadState()})
        self.assertEqual(out.actions, [('space', 'r')])
        m.update({'3': pad(buttons=frozenset({'A'}))})
        self.assertEqual(m.release_all(), [('space', 'r')])

    def test_mouse_mode_moves_pointer_with_curve_and_sensitivity(self):
        m = mapper({'1': {'left_stick': {'mode': 'mouse', 'sensitivity': 50}},
                   '2': {'right_stick': {'mode': 'mouse', 'sensitivity': 100}}})
        self.assertEqual(m.update({'1': pad(lx=0.1)}).mouse, (0.0, 0.0))          # drift ignored
        half = m.update({'1': pad(lx=0.5)}).mouse[0]
        full = m.update({'1': pad(lx=1.0)}).mouse[0]
        self.assertLess(half, full / 3)                                          # squared curve
        self.assertAlmostEqual(full, 1650.0)
        self.assertAlmostEqual(m.update({'1': pad(ly=1.0)}).mouse[1], -1650.0)  # up = screen up
        out = m.update({'1': pad(), '2': pad(rx=1.0)})
        self.assertAlmostEqual(out.mouse[0], 3150.0)
        self.assertEqual(out.sticks['R'], (0.0, 0.0))   # pad 2's mouse stick is not forwarded (R is pad 1's idle pass stick)

    def test_split_target_and_normalize(self):
        self.assertEqual(split_target('gp:A+gp:LT+ctrl+c'), ({'A'}, {'L'}, 'ctrl+c'))
        cfg = normalize_config({'enabled': 1, 'controllers': {'7': {}, 2: {
            'unmapped': 'nope', 'left_stick': {'mode': 'dir8', 'deadzone': 999, 'to': 'X',
                                               'actions': {'up': 'gp:A', 'north': 'x', 'down': ''}},
            'buttons': {'A': 'q', 'Z': 'w'}}}})
        self.assertTrue(cfg['enabled'])
        self.assertEqual(list(cfg['controllers']), ['2'])
        c = cfg['controllers']['2']
        self.assertEqual((c['unmapped'], c['left_stick']['deadzone'], c['left_stick']['to']),
                         ('forward', 90, 'L'))
        self.assertEqual(c['left_stick']['actions'], {'up': 'gp:A'})
        self.assertEqual(c['buttons'], {'A': 'q'})
        self.assertEqual(normalize_config(None), {'enabled': False, 'controllers': {}})


class XInputTests(unittest.TestCase):
    def test_model_names(self):
        from core import xinput
        self.assertEqual(xinput.model_name({'vid': 0x045E, 'pid': 0x0B13, 'subtype': 1}), 'Xbox Series 手柄')
        self.assertEqual(xinput.model_name({'vid': 0x045E, 'pid': 0x0B13}, chinese=False), 'Xbox Series Controller')
        self.assertIn('2DC8:3106', xinput.model_name({'vid': 0x2DC8, 'pid': 0x3106, 'subtype': 1}))
        self.assertEqual(xinput.model_name({'vid': 0, 'pid': 0, 'subtype': 2}), 'XInput 兼容方向盘')
        self.assertIsNone(xinput.device_info(None))

    def test_raw_state_conversion(self):
        state = PadState.from_raw(5, 0x1000 | 0x0100 | 0x0001, 255, 0, 32767, -32768, 0, 16384)
        self.assertEqual(state.buttons, frozenset({'A', 'LB', 'D-Up'}))
        self.assertEqual((state.lx, state.ly, state.lt, state.rt), (1.0, -1.0, 1.0, 0.0))
        self.assertAlmostEqual(state.ry, 0.5, places=3)


class ProfileConfigTests(unittest.TestCase):
    def test_mapping_roundtrips_per_profile_and_defaults_off(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.multiple(config, PROFILES_DIR=os.path.join(directory, 'profiles'),
                                HOTKEYS_FILE=os.path.join(directory, 'hotkeys.json'),
                                CONFIG_FILE=os.path.join(directory, 'config.json')):
                config.init_profiles()
                config.create_profile('A', from_template=False)
                self.assertEqual(config.load_profile('A')['gamepad_mapping'],
                                 {'enabled': False, 'controllers': {}})
                cfg = config.load_profile('A')
                cfg['gamepad_mapping'] = {'enabled': True, 'controllers': {'2': {
                    'right_stick': {'mode': 'dir8', 'actions': {'up': 'gp:A'}}}}}
                config.save_profile('A', cfg)
                loaded = config.load_profile('A')['gamepad_mapping']
                self.assertTrue(loaded['enabled'])
                self.assertEqual(loaded['controllers']['2']['right_stick']['actions'], {'up': 'gp:A'})


class FakeHidHide:
    """In-memory HidHideCLI."""

    def __init__(self, cloak=False, apps=(), hidden=()):
        self.cloak, self.apps, self.hidden = cloak, list(apps), list(hidden)
        self.calls = []
        self.refuse_cloak = False

    def __call__(self, *args, timeout=8.0):
        self.calls.append(args)
        cmd = args[0]
        if cmd == '--cloak-state':
            return 0, '--cloak-on' if self.cloak else '--cloak-off'
        if cmd == '--cloak-on':
            self.cloak = not self.refuse_cloak
        elif cmd == '--cloak-off':
            self.cloak = False
        elif cmd == '--app-list':
            return 0, '\n'.join(f'--app-reg "{a}"' for a in self.apps)
        elif cmd == '--dev-list':
            return 0, '\n'.join(f'--dev-hide "{d}"' for d in self.hidden)
        elif cmd == '--app-reg':
            self.apps.append(args[1])
        elif cmd == '--app-unreg':
            self.apps.remove(args[1])
        elif cmd == '--dev-hide':
            self.hidden.append(args[1])
        elif cmd == '--dev-unhide':
            self.hidden.remove(args[1])
        return 0, ''


class HidHideTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.session = os.path.join(self.directory.name, 'settings', 'hidhide_session.json')
        self.patches = [patch('core.hidhide._session_file', return_value=self.session),
                        patch('core.hidhide.status', return_value='ok'),
                        patch('core.hidhide.cli_path', return_value='HidHideCLI.exe'),
                        patch('core.hidhide._ensure_watchdog')]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.directory.cleanup()

    def test_session_records_and_undoes_only_our_changes(self):
        fake = FakeHidHide(cloak=False, apps=[r'C:\Tools\DS4Windows.exe'], hidden=['HID\\OTHER'])
        with patch('core.hidhide.run_cli', fake):
            ok, _ = hidhide.begin_session([r'C:\Apps\TEGGTouch.exe'], ['HID\\PAD1', 'HID\\OTHER'])
            self.assertTrue(ok)
            self.assertTrue(fake.cloak)
            with open(self.session, encoding='utf-8') as source:
                record = json.load(source)
            self.assertEqual(record['devices'], ['HID\\PAD1'])     # OTHER was already hidden
            self.assertTrue(record['cloak_on'])
            self.assertTrue(hidhide.end_session())
        self.assertFalse(fake.cloak)
        self.assertEqual(fake.hidden, ['HID\\OTHER'])
        self.assertEqual(fake.apps, [r'C:\Tools\DS4Windows.exe'])
        self.assertFalse(os.path.exists(self.session))

    def test_existing_cloak_is_left_on_and_crash_is_recovered_next_start(self):
        fake = FakeHidHide(cloak=True)
        with patch('core.hidhide.run_cli', fake):
            hidhide.begin_session([r'C:\Apps\TEGGTouch.exe'], ['HID\\PAD1'])
            # simulate a crash: nothing calls end_session; the next start recovers
            self.assertTrue(hidhide.session_active())
            self.assertTrue(hidhide.recover_if_needed())
            self.assertFalse(hidhide.recover_if_needed())
        self.assertTrue(fake.cloak)
        self.assertEqual((fake.hidden, fake.apps), ([], []))

    def test_watchdog_restores_after_a_crash_but_not_after_a_clean_exit(self):
        from core import hidhide_watchdog
        fake = FakeHidHide(cloak=False)
        with patch('core.hidhide.run_cli', fake), \
                patch('core.hidhide_watchdog.wait_for_exit'), patch('core.hidhide_watchdog.time.sleep'), \
                patch('core.hidhide.os.getpid', return_value=4242):
            hidhide.begin_session([r'C:\Apps\TEGGTouch.exe'], [r'HID\PAD1'])
            hidhide_watchdog.run(9999)                    # some other process: not ours to undo
            self.assertTrue(fake.cloak)
            hidhide_watchdog.run(4242)                    # TEGG died while hiding
            self.assertFalse(fake.cloak)
            self.assertEqual((fake.hidden, fake.apps), ([], []))
            self.assertFalse(hidhide.session_active())
            hidhide_watchdog.run(4242)                    # clean exit: record already gone, nothing to do
        self.assertFalse(fake.cloak)

    def test_watchdog_command_line(self):
        from core import hidhide_watchdog
        with patch('core.hidhide_watchdog.run', return_value=0) as run:
            self.assertEqual(hidhide_watchdog.main(['main.py', '--hidhide-watchdog', '123']), 0)
            run.assert_called_once_with(123)
        self.assertEqual(hidhide_watchdog.main(['main.py', '--hidhide-watchdog']), 2)

    def test_absent_controllers_can_be_listed_and_newcomers_join_the_session(self):
        output = json.dumps([{'friendlyName': 'pads', 'devices': [
            {'deviceInstancePath': 'HID' + chr(92) + 'XBOX', 'present': False,
             'baseContainerDeviceInstancePath': 'BTHLE' + chr(92) + 'X'},
            {'deviceInstancePath': 'HID' + chr(92) + 'DS', 'present': True,
             'baseContainerDeviceInstancePath': 'USB' + chr(92) + 'Y'}]}])
        with patch('core.hidhide.is_virtual', return_value=False):
            self.assertEqual([d['deviceInstancePath'] for d in hidhide.gaming_devices(output)], ['HID' + chr(92) + 'DS'])
            self.assertEqual(len(hidhide.gaming_devices(output, include_absent=True)), 2)
        fake = FakeHidHide(cloak=False)
        pad1, pad2 = 'HID' + chr(92) + 'PAD1', 'HID' + chr(92) + 'PAD2'
        with patch('core.hidhide.run_cli', fake):
            self.assertEqual(hidhide.hide_more([pad2]), 0)          # no session: nothing to extend
            hidhide.begin_session(['C:' + chr(92) + 'a.exe'], [pad1])
            self.assertEqual(hidhide.hide_more([pad1, pad2]), 1)    # PAD1 already hidden
            self.assertEqual(fake.hidden, [pad1, pad2])
            hidhide.end_session()
        self.assertEqual(fake.hidden, [])                           # both undone

    def test_failed_cloak_rolls_back(self):
        fake = FakeHidHide()
        fake.refuse_cloak = True
        with patch('core.hidhide.run_cli', fake):
            ok, _ = hidhide.begin_session(['C:\\a.exe'], ['HID\\PAD1'])
        self.assertFalse(ok)
        self.assertEqual((fake.hidden, fake.apps), ([], []))
        self.assertFalse(os.path.exists(self.session))

    def test_gaming_device_list_skips_virtual_and_absent(self):
        output = 'noise\n' + json.dumps([
            {'friendlyName': 'Xbox Controller', 'devices': [
                {'deviceInstancePath': 'HID\\VID_045E&PID_02EA&IG_00\\1', 'present': True,
                 'baseContainerDeviceInstancePath': 'USB\\VID_045E&PID_02EA\\X'},
                {'deviceInstancePath': 'HID\\VID_045E&PID_028E&IG_00\\2', 'present': True,
                 'baseContainerDeviceInstancePath': 'ROOT\\SYSTEM\\0001'},
                {'deviceInstancePath': 'HID\\OLD', 'present': False}]}])
        paths = [d['deviceInstancePath'] for d in hidhide.gaming_devices(output)]
        self.assertEqual(paths, ['HID\\VID_045E&PID_02EA&IG_00\\1'])
        self.assertEqual(hidhide._quoted_values('--app-reg "C:\\x y.exe"\n', '--app-reg'), ['C:\\x y.exe'])

    def test_our_vigem_pad_is_recognised_by_its_parent_bus(self):
        # real data, 2026-12-01: the ViGEm pad's base container looks like a real 360 pad
        tree = {'USB\\VID_045E&PID_028E\\01': ('ROOT\\SYSTEM\\0001', 'ViGEmBus'),
                'USB\\VID_054C&PID_0CE6\\6&1': ('USB\\VID_05E3&PID_0610\\5&1', 'USBHUB3'),
                'BTHLE\\DEV_98\\7&1': ('BTH\\MS_BTHLE\\6&2', 'BthLEEnum')}
        output = json.dumps([{'devices': [
            {'deviceInstancePath': 'HID\\VID_045E&PID_028E&IG_01\\3&1', 'present': True,
             'description': 'HID-compliant game controller',
             'baseContainerDeviceInstancePath': 'USB\\VID_045E&PID_028E\\01'},
            {'deviceInstancePath': 'HID\\VID_054C&PID_0CE6&MI_03\\8&2', 'present': True,
             'baseContainerDeviceInstancePath': 'USB\\VID_054C&PID_0CE6\\6&1'},
            {'deviceInstancePath': 'HID\\{00001812}&Dev&VID_045e&PID_0b13\\9&2', 'present': True,
             'baseContainerDeviceInstancePath': 'BTHLE\\DEV_98\\7&1'}]}])
        with patch('core.hidhide._parent_of', side_effect=lambda p: tree.get(p, ('', ''))):
            paths = [d['deviceInstancePath'] for d in hidhide.gaming_devices(output)]
        self.assertEqual(paths, ['HID\\VID_054C&PID_0CE6&MI_03\\8&2',
                                 'HID\\{00001812}&Dev&VID_045e&PID_0b13\\9&2'])

    def test_unknown_parent_does_not_make_a_pad_virtual(self):
        with patch('core.hidhide._parent_of', return_value=('', '')):
            self.assertFalse(hidhide.is_virtual({'deviceInstancePath': 'HID\\PAD',
                                                 'baseContainerDeviceInstancePath': 'USB\\PAD'}))


class DriverSetupTests(unittest.TestCase):
    def test_bundled_installers_match_pinned_official_hashes(self):
        self.assertTrue(gamepad_assist.bundled_ok('vigem'))
        self.assertTrue(gamepad_assist.bundled_ok('hidhide'))

    def test_one_elevated_script_installs_both_silently(self):
        script = gamepad_assist.build_install_script(['vigem', 'hidhide'], 'C:\\t\\r.txt')
        self.assertEqual(script.count('/qn /norestart'), 2)
        self.assertIn('echo vigem=%errorlevel%>> "C:\\t\\r.txt"', script)
        self.assertIn('HidHide_Setup.exe', script)
        self.assertEqual(gamepad_assist.parse_results('vigem=0\r\nhidhide=3010\n'), {'vigem': 0, 'hidhide': 3010})
        self.assertEqual([gamepad_assist.classify(c) for c in (0, 3010, 1641, 1223, 1602, 5, None)],
                         ['ok', 'reboot', 'reboot', 'cancelled', 'cancelled', 'failed', 'failed'])

    def _install(self, elevated, winget='failed', final=None):
        with patch('core.gamepad_assist.driver_status', return_value={'vigem': 'ok', 'hidhide': 'missing'}), \
                patch('core.gamepad_assist._install_bundled', side_effect=elevated) as bundled, \
                patch('core.gamepad_assist._install_winget', return_value=winget) as wg, \
                patch('core.gamepad_assist.verify', return_value=final or {'vigem': 'ok', 'hidhide': 'missing'}):
            return gamepad_assist.install(), bundled, wg

    def test_install_only_missing_driver_and_report_reboot(self):
        result, bundled, wg = self._install(lambda keys, progress: ({k: 'reboot' for k in keys}, ''))
        self.assertEqual(bundled.call_args.args[0], ['hidhide'])
        self.assertEqual(result['result'], 'reboot')
        wg.assert_not_called()

    def test_cancel_stops_and_failure_falls_back_to_winget(self):
        result, _, wg = self._install(lambda keys, progress: ({k: 'cancelled' for k in keys}, 'cancel'))
        self.assertEqual(result['result'], 'cancelled')
        wg.assert_not_called()
        result, _, wg = self._install(lambda keys, progress: ({k: 'failed' for k in keys}, ''),
                                      winget='ok', final={'vigem': 'ok', 'hidhide': 'ok'})
        wg.assert_called_once_with('hidhide')
        self.assertEqual(result['result'], 'ready')

    def test_overall_and_simulation(self):
        self.assertEqual(gamepad_assist.overall({'vigem': 'ok', 'hidhide': 'ok'}), 'ready')
        self.assertEqual(gamepad_assist.overall({'vigem': 'ok', 'hidhide': 'reboot'}), 'reboot')
        self.assertEqual(gamepad_assist.overall({'vigem': 'missing', 'hidhide': 'reboot'}), 'missing')
        with patch.dict(os.environ, {gamepad_assist.SIMULATE_ENV: 'reboot'}):
            self.assertEqual(gamepad_assist.overall(gamepad_assist.driver_status()), 'reboot')


class FakeEngine:
    def __init__(self):
        self.pressed, self.sticks, self.triggers, self.flushes = set(), {}, {}, 0

    def probe_virtual_key(self, timeout=2.0):
        return 'virtual'

    def press_button(self, label, source='mouse'):
        self.pressed.add(label)

    def release_button(self, label, source='mouse'):
        self.pressed.discard(label)

    def set_stick(self, side, x, y, source='mouse'):
        self.sticks[side] = (x, y)

    def set_trigger(self, side, value, source='mouse'):
        self.triggers[side] = value

    def flush(self):
        self.flushes += 1


class FakeReader:
    backend = 'fake'

    def __init__(self, states):
        self.states = dict(states)

    def poll(self):
        return dict(self.states)

    def info(self, key):
        return None

    def infos(self):
        return {}


class RuntimeTests(unittest.TestCase):
    def test_config_by_card_position_and_overflow_still_forwards(self):
        fresh_bindings()
        from core.pads import SlotBoard
        from engine.gamepad_mapper import config_key, normalize_config
        # old device keys move onto free positions; profiles only ever hold "1".."6"
        cfg = normalize_config({'controllers': {'2': {}, '054c:0ce6:ab': {}, 'bogus': {}, '7': {}}})
        self.assertEqual(set(cfg['controllers']), {'1', '2'})
        self.assertEqual(config_key(cfg['controllers'], '054c:0ce6:ab', 2), '2')
        self.assertEqual(config_key(cfg['controllers'], 'x:y#1', 3), '3')
        self.assertEqual(config_key(cfg['controllers'], 'x:y#1', None), 'x:y#1')   # no card
        board = SlotBoard()
        board.update(['a', 'b', 'v'], exclude='v')
        self.assertEqual(board.slots, {1: 'a', 2: 'b'})
        board.update(['b', 'c'])                    # 'a' unplugged: 'b' keeps card 2, 'c' takes card 1
        self.assertEqual(board.slots, {1: 'c', 2: 'b'})
        self.assertEqual(board.visible_count(), 4)
        board.update(list('bcdefgh'))
        self.assertEqual((board.visible_count(), board.overflow), (6, 1))

    def test_runtime_skips_virtual_slot_applies_state_and_releases_on_stop(self):
        engine = FakeEngine()
        cfg = {'enabled': True, 'controllers': {'2': {'right_stick': {'mode': 'dir8', 'actions': {
            'up': 'gp:A', 'down': 'space'}}}}}
        runtime = GamepadAssistRuntime(cfg, engine, hide=False)
        # card 1: a pad without config (forwards), card 2: configured by position
        reader = FakeReader({'virtual': pad(buttons=frozenset({'B'})), 'aaa:1#1': pad(),
                             'bbb:2#1': pad(ry=0.9, lx=0.5)})
        with patch('core.pads.reader', return_value=reader):
            self.assertTrue(runtime.start()[0])
            runtime.tick()
        self.assertEqual(engine.pressed, {'A'})             # 'B' from our own virtual pad is ignored
        self.assertEqual(engine.sticks['L'], (0.5, 0.0))
        actions = runtime.tick({'2': pad(ry=-0.9)})
        self.assertEqual((engine.pressed, actions), (set(), [('space', 'p')]))
        self.assertEqual(runtime.stop(), [('space', 'r')])
        # card 2's right stick was in direction mode; card 1 (unconfigured) forwarded both sticks
        self.assertEqual(engine.sticks, {'L': (0.0, 0.0), 'R': (0.0, 0.0)})

    def test_runtime_turns_pointer_speed_into_smooth_pixel_moves(self):
        runtime = GamepadAssistRuntime({'enabled': True, 'controllers': {'2': {
            'left_stick': {'mode': 'mouse', 'sensitivity': 50}}}}, FakeEngine(), hide=False)
        now = [10.0]
        runtime._clock = lambda: now[0]
        moves = []
        with patch('core.input_engine.mouse_move', side_effect=lambda dx, dy: moves.append((dx, dy))):
            runtime.tick({'2': pad(lx=1.0)})              # first tick: no elapsed time yet
            for _ in range(10):
                now[0] += 0.01
                runtime.tick({'2': pad(lx=1.0)})
            runtime.tick({'2': pad()})
        self.assertAlmostEqual(sum(dx for dx, _ in moves), 165, delta=1)  # 1650 px/s for 0.1 s
        self.assertTrue(all(dy == 0 for _, dy in moves))

    def test_runtime_refuses_to_start_without_finding_its_own_virtual_pad(self):
        engine = FakeEngine()
        engine.probe_virtual_key = lambda: None
        with patch('core.hidhide.gaming_devices', return_value=[{'deviceInstancePath': r'HID\P'}]), \
                patch('core.hidhide.begin_session', return_value=(True, '')), \
                patch('core.hidhide.end_session') as end:
            runtime = GamepadAssistRuntime({'enabled': True}, engine)
            ok, message = runtime.start()
        self.assertFalse(ok)
        self.assertIn('virtual pad', message)
        end.assert_called_once()           # never leaves controllers hidden that it cannot safely read
        self.assertFalse(runtime.hidden)

    def test_runtime_hides_real_pads_before_plugging_the_virtual_one(self):
        order = []
        engine = FakeEngine()

        def plug():
            order.append('plug virtual')
            return engine
        with patch('core.hidhide.gaming_devices', return_value=[{'deviceInstancePath': r'HID\P'}]), \
                patch('core.hidhide.begin_session', side_effect=lambda *a: order.append('hide') or (True, '')), \
                patch('core.hidhide.end_session'):
            runtime = GamepadAssistRuntime({'enabled': True}, plug)
            self.assertTrue(runtime.start()[0])
        self.assertEqual(order, ['hide', 'plug virtual'])
        self.assertIs(runtime.engine, engine)

    def test_runtime_replugs_the_virtual_pad_when_a_hidden_pad_comes_back(self):
        engine = FakeEngine()
        engine.replugs = 0

        def replug():
            engine.replugs += 1
            return True
        engine.replug = replug
        reader = FakeReader({'virtual': pad(), 'xbox#1': pad()})
        with patch('core.pads.reader', return_value=reader), \
                patch('core.hidhide.gaming_devices', return_value=[{'deviceInstancePath': r'HID\P'}]), \
                patch('core.hidhide.begin_session', return_value=(True, '')), \
                patch('core.hidhide.end_session'), \
                patch('core.hidhide.hide_more', return_value=1) as hide_more:
            runtime = GamepadAssistRuntime({'enabled': True}, engine)
            self.assertTrue(runtime.start()[0])
            runtime.read_states()
            runtime.read_states()
            self.assertEqual(engine.replugs, 0)          # nothing changed
            del reader.states['xbox#1']                   # Bluetooth pad switched off ...
            runtime.read_states()
            self.assertEqual(engine.replugs, 0)
            reader.states['xbox#1'] = pad()               # ... and on again
            runtime.read_states()
            self.assertEqual((engine.replugs, runtime.virtual_replugs), (1, 1))
            hide_more.assert_called_once()               # a newcomer is hidden before the re-plug
            runtime.read_states()
            self.assertEqual(engine.replugs, 1)          # once per return, not every frame
            runtime.stop()

    def test_runtime_does_not_replug_when_not_hiding(self):
        engine = FakeEngine()
        engine.replug = lambda: self.fail('must not re-plug without hiding')
        reader = FakeReader({'virtual': pad()})
        with patch('core.pads.reader', return_value=reader):
            runtime = GamepadAssistRuntime({'enabled': True}, engine, hide=False)
            self.assertTrue(runtime.start()[0])
            runtime.read_states()
            reader.states['new#1'] = pad()
            runtime.read_states()

    def test_reading_pauses_while_own_virtual_pad_is_unknown(self):
        engine = FakeEngine()
        engine.replug = lambda: True
        reader = FakeReader({'virtual': pad(), 'xbox#1': pad()})
        with patch('core.pads.reader', return_value=reader), \
                patch('core.hidhide.gaming_devices', return_value=[]), \
                patch('core.hidhide.begin_session', return_value=(True, '')), \
                patch('core.hidhide.end_session'), \
                patch('core.hidhide.hide_more', return_value=1) as hide_more:
            runtime = GamepadAssistRuntime({'enabled': True}, engine)
            self.assertTrue(runtime.start()[0])
            runtime.read_states()
            engine.probe_virtual_key = lambda timeout=2.0: None   # re-plugged pad not found
            reader.states['xbox#2'] = pad()
            self.assertEqual(runtime.read_states(), {})
            self.assertEqual(runtime.read_states(), {})           # still paused, no re-plug storm
            engine.probe_virtual_key = lambda timeout=2.0: 'virtual'
            runtime._last_probe = 0.0                              # retry interval elapsed
            self.assertEqual(set(runtime.read_states()), {'1', '2'})

    def test_runtime_starts_a_hiding_session_and_ends_it(self):
        engine = FakeEngine()
        with patch('core.hidhide.gaming_devices', return_value=[{'deviceInstancePath': 'HID\\P'}]), \
                patch('core.hidhide.begin_session', return_value=(True, '')) as begin, \
                patch('core.hidhide.end_session') as end:
            runtime = GamepadAssistRuntime({'enabled': True}, engine)
            self.assertTrue(runtime.start()[0])
            self.assertEqual(begin.call_args.args[1], ['HID\\P'])
            self.assertEqual(runtime.hidden_count, 1)
            runtime.stop()
            end.assert_called_once()

    def test_replug_hint_once_per_foreground_process_and_only_when_hiding(self):
        from engine.run_controller import RunController
        messages = []
        fake = SimpleNamespace(_gp_replug_hinted=set(),
                               gamepad_assist_message=SimpleNamespace(emit=messages.append))
        hiding, nothing_hidden = SimpleNamespace(hidden_count=2), SimpleNamespace(hidden_count=0)
        with patch('core.focus_debug.get_foreground_pid', return_value=111) as fg:
            RunController._hint_replug(fake, nothing_hidden)
            self.assertEqual(messages, [])
            RunController._hint_replug(fake, hiding)
            RunController._hint_replug(fake, hiding)      # same game again: quiet
            self.assertEqual(messages, ['replug'])
            fg.return_value = 222                         # another game
            RunController._hint_replug(fake, hiding)
        self.assertEqual(messages, ['replug', 'replug'])


class FakePad:
    def __init__(self):
        self.calls = []

    def __getattr__(self, name):
        return lambda *args, **kw: self.calls.append((name, args))


class EngineMergeTests(unittest.TestCase):
    """Mouse-driven overlay controls and Gamepad Assist share one virtual pad."""

    def engine(self):
        from engine.gamepad_engine import GamepadEngine
        engine = GamepadEngine.__new__(GamepadEngine)
        engine._pad = FakePad()
        engine._button_map = {'A': 'ENUM_A', 'B': 'ENUM_B'}
        engine._pressed_buttons = set()
        engine._lstick = engine._rstick = (0.0, 0.0)
        engine._ltrigger = engine._rtrigger = 0.0
        engine._dirty = False
        engine._src_buttons, engine._src_sticks, engine._src_triggers = {}, {}, {}
        return engine

    def test_button_held_until_every_source_releases(self):
        e = self.engine()
        e.press_button('A')                         # mouse
        e.press_button('A', source='assist')
        e.release_button('A', source='assist')
        self.assertIn('A', e._pressed_buttons)      # mouse still holds it
        e.release_button('A')
        self.assertNotIn('A', e._pressed_buttons)
        self.assertEqual([c[0] for c in e._pad.calls], ['press_button', 'release_button'])

    def test_sticks_take_largest_and_idle_source_does_not_pull_back(self):
        e = self.engine()
        e.set_stick('L', 0.8, 0.0)                  # mouse drags the on-screen stick
        e.set_stick('L', 0.0, 0.0, source='assist')  # physical stick idle (pass-through writes 0)
        self.assertEqual(e._lstick, (0.8, 0.0))
        e.set_stick('L', 0.0, -0.9, source='assist')
        self.assertEqual(e._lstick, (0.0, -0.9))
        e.set_stick('L', 0.0, 0.0, source='assist')
        self.assertEqual(e._lstick, (0.8, 0.0))

    def test_triggers_take_max_and_release_all_by_source(self):
        e = self.engine()
        e.set_trigger('R', 0.6)                     # easy steering RT from the mouse
        e.set_trigger('R', 0.0, source='assist')    # forwarded physical RT = 0
        self.assertEqual(e._rtrigger, 0.6)
        e.press_button('B', source='assist')
        e.release_all(source='assist')
        self.assertEqual((e._rtrigger, e._pressed_buttons), (0.6, set()))


class RunControllerIntegrationTests(unittest.TestCase):
    def controller(self, mapping, running=True):
        from engine.run_controller import RunController
        self.config = {'gamepad_mapping': mapping, 'buttons': []}
        scene = SimpleNamespace(get_config=lambda: self.config, button_items=[])
        ctrl = RunController(scene, None)
        ctrl._active = running            # run mode (the assist itself is always on, see sync_gamepad_assist)
        self.messages = []
        ctrl.gamepad_assist_message.connect(self.messages.append)
        return ctrl

    def test_disabled_or_unready_does_not_start_and_explains(self):
        ctrl = self.controller({'enabled': False})
        ctrl._start_gamepad_assist()
        self.assertIsNone(ctrl._gp_assist)
        self.assertFalse(ctrl._profile_uses_gamepad())
        ctrl = self.controller({'enabled': True})
        self.assertTrue(ctrl._profile_uses_gamepad())
        with patch('core.gamepad_assist.driver_status', return_value={'vigem': 'ok', 'hidhide': 'missing'}):
            ctrl._start_gamepad_assist()
        self.assertIsNone(ctrl._gp_assist)
        self.assertEqual(self.messages, ['drivers'])

    def test_running_mapping_routes_actions_and_stops_cleanly(self):
        # the virtual pad is recognised by key and skipped, so the physical pad sits on card 1
        ctrl = self.controller({'enabled': True, 'controllers': {'1': {'buttons': {'A': 'space'}}}})
        reader = FakeReader({'virtual': PadState(connected=True), 'p:1#1': pad(buttons=frozenset({'A'}))})
        engine = FakeEngine()
        with patch('core.gamepad_assist.driver_status', return_value={'vigem': 'ok', 'hidhide': 'ok'}), \
                patch('engine.run_controller.GamepadEngine.get', return_value=engine), \
                patch('core.hidhide.gaming_devices', return_value=[]), \
                patch('core.hidhide.begin_session', return_value=(True, '')), \
                patch('core.hidhide.end_session') as end, \
                patch('core.pads.reader', return_value=reader), \
                patch.object(type(ctrl), '_smart_trigger') as smart:
            ctrl._start_gamepad_assist()
            self.assertIsNotNone(ctrl._gp_assist)
            ctrl._poll_gamepad_assist()
            smart.assert_called_with('space', 'p')
            ctrl._stop_gamepad_assist()
            smart.assert_called_with('space', 'r')
            end.assert_called_once()
            self.assertIsNone(ctrl._gp_assist)

    def test_assist_stays_on_across_run_mode_switches(self):
        # edit mode forwards everything; run mode maps; switching never unhides or re-plugs
        ctrl = self.controller({'enabled': True, 'controllers': {'1': {'buttons': {'A': 'space'}}}}, running=False)
        reader = FakeReader({'virtual': PadState(connected=True), 'p:1#1': pad(buttons=frozenset({'A'}))})
        engine = FakeEngine()
        with patch('core.gamepad_assist.driver_status', return_value={'vigem': 'ok', 'hidhide': 'ok'}), \
                patch('engine.run_controller.GamepadEngine.get', return_value=engine), \
                patch('engine.run_controller.GamepadEngine.shutdown_singleton') as unplug, \
                patch('core.hidhide.gaming_devices', return_value=[]), \
                patch('core.hidhide.begin_session', return_value=(True, '')) as begin, \
                patch('core.hidhide.end_session') as end, \
                patch('core.pads.reader', return_value=reader), \
                patch.object(type(ctrl), '_smart_trigger') as smart:
            ctrl.sync_gamepad_assist()                    # app start / profile loaded, edit mode
            runtime = ctrl._gp_assist
            self.assertEqual((runtime.mode, ctrl._gp_idle_timer.isActive()), ('pass', True))
            ctrl._idle_gamepad_tick()
            self.assertEqual(engine.pressed, {'A'})        # forwarded unchanged
            smart.assert_not_called()                      # and no key action in edit mode
            ctrl._active = True                            # enter run mode
            ctrl._start_gamepad_assist()
            self.assertIs(ctrl._gp_assist, runtime)
            self.assertEqual((runtime.mode, ctrl._gp_idle_timer.isActive()), ('map', False))
            ctrl._poll_gamepad_assist()
            smart.assert_called_with('space', 'p')
            self.assertEqual(engine.pressed, set())        # A is mapped to a key now, not forwarded
            ctrl.stop()                                    # back to edit mode
            smart.assert_called_with('space', 'r')
            self.assertIs(ctrl._gp_assist, runtime)
            self.assertEqual(runtime.mode, 'pass')
            self.assertTrue(ctrl._gp_idle_timer.isActive())
            self.assertEqual((begin.call_count, end.call_count, unplug.call_count), (1, 0, 0))
            self.config = {'gamepad_mapping': {'enabled': False}, 'buttons': []}
            ctrl.sync_gamepad_assist()                    # switched off in the dialog
            self.assertIsNone(ctrl._gp_assist)
            end.assert_called_once()
            self.assertFalse(ctrl._gp_idle_timer.isActive())

    def test_no_toasts_while_editing(self):
        ctrl = self.controller({'enabled': True}, running=False)
        with patch('core.gamepad_assist.driver_status', return_value={'vigem': 'ok', 'hidhide': 'missing'}):
            ctrl.sync_gamepad_assist()
        self.assertEqual((ctrl._gp_assist, self.messages), (None, []))


class UiTests(unittest.TestCase):
    def setUp(self):
        load_locale('zh-CN')
        self.windows = []

    def tearDown(self):
        for window in self.windows:
            window.close()
        app.processEvents()

    def show(self, window):
        self.windows.append(window)
        window.show()
        app.processEvents()
        return window

    def test_toolbar_entry_follows_driver_state(self):
        from views.edit_toolbar import EditToolbar
        bar = self.show(EditToolbar())
        spy = QSignalSpy(bar.gamepad_assist_clicked)
        for state, label in (('missing', '开启'), ('reboot', '重新检测'), ('ready', '手柄设置')):
            bar.set_gamepad_assist_state(state, enabled=True)
            self.assertEqual(bar._gp_map_btn._text_lbl.text(), label)
            bar._gp_map_btn.click()
        self.assertEqual([list(a) for a in spy], [['missing'], ['reboot'], ['ready']])
        self.assertIn('已启用', bar._gp_status_lbl.text())
        # 陀螺仪设置: only once the drivers are ready
        self.assertFalse(bar._gyro_btn.isHidden())
        gyro = QSignalSpy(bar.gyro_settings_clicked)
        bar._gyro_btn.click()
        self.assertEqual(len(gyro), 1)
        bar.set_gamepad_assist_state('missing')
        self.assertTrue(bar._gyro_btn.isHidden())

    def test_setup_dialog_states_and_results(self):
        from views.gamepad_assist_setup_dialog import GamepadAssistSetupDialog
        dialog = self.show(GamepadAssistSetupDialog(statuses={'vigem': 'ok', 'hidhide': 'missing'}))
        self.assertEqual(dialog._install_btn.text(), '一键安装')
        self.assertTrue(dialog._install_btn.property('ui_primary'))
        self.assertEqual(dialog._rows['hidhide'].text(), '●  未安装')   # dot + text, no box
        spy = QSignalSpy(dialog.status_changed)
        dialog._on_finished({'result': 'reboot', 'status': {'vigem': 'ok', 'hidhide': 'reboot'}})
        self.assertEqual(dialog._install_btn.text(), '完成')
        self.assertIn('如果未生效，需要重启电脑', dialog._message.text())
        dialog._on_finished({'result': 'cancelled', 'status': {'vigem': 'ok', 'hidhide': 'missing'}})
        self.assertIn('取消', dialog._message.text())
        self.assertEqual([list(a) for a in spy], [['reboot'], ['missing']])

    def test_mapping_dialog_edits_selected_source_and_saves(self):
        from views.gamepad_mapping_dialog import GamepadMappingDialog, short_label
        bindings = fresh_bindings()
        # settings stay on the card; saving binds the controller on it to that card (this PC only)
        dialog = self.show(GamepadMappingDialog({'enabled': False, 'controllers': {'2': {'buttons': {'Y': 'e'}}}},
                                                virtual_key='virtual', live=False, xmacros=[{'name': '连招'}]))
        states = {'virtual': pad(), 'aaa:1#1': pad(), 'bbb:2:s1': pad(ry=0.9)}
        dialog._poll(states)
        dialog._select_slot('2')
        dialog._set_mode('right_stick', 'dir8')
        dialog._select_source(('right_stick', 'up'))
        dialog._on_gp_clicked('A')
        dialog._select_source(('button', 'X'))
        dialog._on_key_clicked('q')
        dialog._set_policy('block')
        dialog._enable.setChecked(True)
        dialog._on_enable_toggled()
        dialog._poll(states)
        self.assertIn(('right_stick', 'up'), dialog._diagram.active)
        self.assertEqual(dialog._diagram.labels[('right_stick', 'up')], 'A')
        self.assertTrue(dialog._slot_btns['1'].connected)          # virtual pad never takes a card
        card = dialog._slot_btns['2']
        self.assertTrue(card.connected and card.configured)
        self.assertTrue(card.active)                                 # being moved → amber outline + 正在操作
        self.assertFalse(dialog._slot_btns['3'].connected)
        self.assertFalse(dialog._slot_btns['5'].isVisibleTo(dialog))  # 4 cards until a 5th pad arrives
        dialog._select_slot('5')                                      # ignored: not shown
        self.assertEqual(dialog._slot, '2')
        saved = QSignalSpy(dialog.saved)
        dialog._on_save()
        cfg = saved[0][0]
        self.assertTrue(cfg['enabled'])
        self.assertEqual(set(cfg['controllers']), {'2'})
        self.assertEqual((bindings.position('bbb:2:s1'), bindings.position('aaa:1#1')), (2, None))
        c = cfg['controllers']['2']
        self.assertEqual((c['unmapped'], c['right_stick']['actions'], c['buttons']),
                         ('block', {'up': 'gp:A'}, {'X': 'q', 'Y': 'e'}))
        # five / six / seven controllers: cards grow to 6, the rest is reported
        many = {f'k:{i}#1': pad() for i in range(7)}
        dialog._poll(many)
        self.assertTrue(dialog._slot_btns['6'].isVisibleTo(dialog))
        self.assertTrue(dialog._overflow_lbl.isVisibleTo(dialog))
        dialog._poll(states)
        # stick click and mouse mode
        dialog._select_source(('button', 'R3'))
        self.assertEqual(dialog._source, ('button', 'R3'))
        dialog._on_gp_clicked('A')
        dialog._set_mode('left_stick', 'mouse')
        self.assertTrue(dialog._stick_rows['left_stick']['sens'].isVisibleTo(dialog))
        self.assertFalse(dialog._stick_rows['left_stick']['slider'].isVisibleTo(dialog))
        dialog._set_sensitivity('left_stick', 80)
        cfg2 = dialog.result_config()['controllers']['2']
        self.assertEqual((cfg2['left_stick']['mode'], cfg2['left_stick']['sensitivity']), ('mouse', 80))
        self.assertEqual(cfg2['buttons']['R3'], 'gp:A')
        # hover text shows the full value
        tip = dialog._diagram.tooltip_for(('button', 'R3'))
        self.assertIn('R3', tip)
        self.assertIn('A', tip)
        self.assertIn('未设置', dialog._diagram.tooltip_for(('button', 'B')))
        self.assertEqual(short_label('gp:D-Up+gp:A'), '↑+')
        self.assertEqual(short_label('xmacro:连招'), '连招')

    def test_gyro_dialog_only_offers_gyro_pads_and_saves_motion_settings(self):
        from core.sdl_gamepad import DeviceInfo
        from engine.gyro import G
        from views.gyro_dialog import GyroSettingsDialog
        infos = {'xbox#1': DeviceInfo('xbox#1', 'Xbox', 3),
                 'ds:1:s': DeviceInfo('ds:1:s', 'DualSense', 6, has_gyro=True, has_accel=True)}

        class Reader(FakeReader):
            def info(self, key):
                return infos.get(key)

            def set_motion(self, key, on):
                return infos[key].has_gyro

            def motion(self, key):
                return ((0.0, -0.3, 0.0), (0.0, G, 0.0)) if infos[key].has_gyro else None

        bindings = fresh_bindings()
        reader = Reader({'xbox#1': pad(), 'ds:1:s': pad()})
        dialog = self.show(GyroSettingsDialog({'enabled': True}, live=False, reader=reader))
        dialog._poll()
        self.assertFalse(dialog._slot_btns['1'].isEnabled())       # Xbox: 无陀螺仪
        self.assertEqual(dialog._slot_btns['1'].disabled_text, '无陀螺仪')
        dialog._select_slot('2')
        self.assertEqual(dialog._gyro()['mode'], 'aim')                 # default: 陀螺仪→鼠标 (first tab)
        self.assertTrue(dialog._gyro()['configured'])                   # seen here → saved as shown
        self.assertEqual(dialog._use_seg.selected() if hasattr(dialog._use_seg, 'selected') else 'aim', 'aim')
        dialog._set_gyro('mode', 'aim')
        dialog._set_gyro('activation', 'hold')
        dialog._set_gyro('button', 'LT')
        dialog._select_source(('gyro', 'left'))
        self.assertIsNone(dialog._source)                              # aim needs no target
        reader.states['ds:1:s'] = pad(lt=1.0)
        dialog._poll()
        self.assertTrue(dialog._preview.output.active)
        self.assertGreater(dialog._preview.output.mouse[0], 0)         # yaw right → pointer right
        self.assertFalse(dialog._right_panel.isEnabled())               # no target needed → greyed out
        dialog._set_gyro('mode', 'tilt_keys')
        self.assertTrue(dialog._right_panel.isEnabled())
        self.assertEqual(dialog._source, ('gyro', 'left'))              # first sector preselected
        dialog._preview.target_clicked.emit('up')                       # click a sector in Output
        self.assertEqual(dialog._source, ('gyro', 'up'))
        dialog._on_key_clicked('w')
        c, r = dialog._preview._circle(dialog._preview._boxes()[1])
        self.assertEqual(dialog._preview.target_at(QPoint(int(c.x() - r * 0.6), int(c.y()))), 'left')
        dialog._preview.target_clicked.emit('left')
        dialog._on_key_clicked('a')
        dialog._start_calibration()
        dialog._poll()
        dialog._finish_calibration()
        saved = QSignalSpy(dialog.saved)
        dialog._on_save()
        self.assertEqual(set(saved[0][0]['controllers']), {'2'})     # card 2, bound to the DualSense
        self.assertEqual(bindings.position('ds:1:s'), 2)
        g = saved[0][0]['controllers']['2']['gyro']
        self.assertEqual((g['mode'], g['activation'], g['button'], g['actions']),
                         ('tilt_keys', 'hold', 'LT', {'left': 'a', 'up': 'w'}))

    def test_diagram_hit_testing(self):
        from views.controller_diagram import ControllerDiagram
        diagram = self.show(ControllerDiagram())
        diagram.resize(750, 630)
        diagram.set_config({'left_stick': 'pass', 'right_stick': 'dir8'}, {})
        app.processEvents()
        t = diagram._transform()
        def at(x, y):
            p = t.map(QPoint(int(x), int(y)))
            return diagram.source_at(p)
        self.assertEqual(at(473, 394 - 57), ('right_stick', 'up'))
        self.assertEqual(at(473 + 57, 394), ('right_stick', 'right'))
        self.assertEqual(at(185, 280), ('button', 'L3'))           # stick centre = stick click
        self.assertEqual(at(473, 394), ('button', 'R3'))           # centre of a direction ring too
        self.assertEqual(at(566, 329), ('button', 'A'))
        self.assertEqual(at(277, 360), ('button', 'D-Up'))
        self.assertEqual(at(198, 150), ('button', 'LB'))


if __name__ == '__main__':
    unittest.main()
