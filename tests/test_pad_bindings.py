"""Controllers are bound to cards on this PC only; profiles never carry a controller's
serial / Bluetooth address (core.pad_bindings)."""

import json
import os
import tempfile
import unittest
import zipfile
from unittest.mock import patch

from core import config_manager as config
from core import pad_bindings
from core.pads import SlotBoard

MAC = '10-18-49-26-01-bd'
OLD_KEY = f'054c:0ce6:{MAC}'          # how 0.6.0 development builds keyed a Bluetooth DualSense


class BindingTestCase(unittest.TestCase):
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self.dir = self._dir.name
        self.bindings_file = os.path.join(self.dir, 'settings', 'pad_bindings.json')
        pad_bindings.use_file(self.bindings_file)

    def tearDown(self):
        pad_bindings.use_file(None)
        self._dir.cleanup()


class PadBindingsTests(BindingTestCase):
    def test_device_key_hides_the_serial_and_old_keys_map_onto_it(self):
        key = pad_bindings.device_key(0x054c, 0x0ce6, MAC.upper())
        self.assertTrue(key.startswith('054c:0ce6:'))
        self.assertNotIn(MAC, key.lower())
        self.assertNotIn('10184926', key.replace('-', ''))
        self.assertEqual(key, pad_bindings.device_key(0x054c, 0x0ce6, MAC))
        self.assertEqual(pad_bindings.legacy_key(OLD_KEY), key)
        self.assertEqual(pad_bindings.legacy_key(OLD_KEY + '#7'), key)       # USB + BT duplicate
        self.assertIsNone(pad_bindings.legacy_key('045e:0b13#1'))
        self.assertIsNone(pad_bindings.legacy_key('xinput-2'))
        with open(self.bindings_file, encoding='utf-8') as f:
            self.assertNotIn(MAC, f.read())
        # another install has another salt: the same controller gets another key
        pad_bindings.use_file(os.path.join(self.dir, 'other.json'))
        self.assertNotEqual(pad_bindings.device_key(0x054c, 0x0ce6, MAC), key)

    def test_bind_one_controller_per_card_and_only_stable_keys(self):
        self.assertTrue(pad_bindings.bind('054c:0ce6:aaaa', 1))
        self.assertFalse(pad_bindings.bind('054c:0ce6:aaaa', '1'))          # unchanged
        self.assertTrue(pad_bindings.bind('057e:2009:bbbb', 1))             # takes card 1 over
        self.assertIsNone(pad_bindings.position('054c:0ce6:aaaa'))
        self.assertFalse(pad_bindings.bind('045e:0b13#1', 2))               # by connection order
        self.assertFalse(pad_bindings.bind('xinput-2', 2))
        self.assertFalse(pad_bindings.bind('054c:0ce6:aaaa#5', 2))          # duplicate instance
        self.assertFalse(pad_bindings.bind('054c:0ce6:aaaa', 7))
        pad_bindings.use_file(self.bindings_file)                           # re-read from disk
        self.assertEqual(pad_bindings.reserved(), {1: '057e:2009:bbbb'})

    def test_to_positions(self):
        self.assertEqual(pad_bindings.to_positions({'2': 'a', 'xinput-2': 'b', 'xinput-4': 'c'}),
                         {'1': 'b', '2': 'a', '4': 'c'})
        full = {str(i): i for i in range(1, 7)}
        self.assertEqual(pad_bindings.to_positions({**full, OLD_KEY: 'x'}), full)   # no card left
        # remember=True: a bound controller goes back to its card; an unbound one is bound
        bound = pad_bindings.legacy_key(OLD_KEY)
        pad_bindings.bind(bound, 3)
        self.assertEqual(pad_bindings.to_positions({OLD_KEY: 'x'}, remember=True), {'3': 'x'})
        self.assertEqual(pad_bindings.to_positions({'3': 'y', OLD_KEY: 'x'}, remember=True),
                         {'1': 'x', '3': 'y'})
        self.assertEqual(pad_bindings.position(bound), 3)                   # first one decides
        other = '057e:2009:aa-bb-cc-dd-ee-ff'
        self.assertEqual(pad_bindings.to_positions({'1': 'y', other: 'z'}, remember=True),
                         {'1': 'y', '2': 'z'})
        self.assertEqual(pad_bindings.position(pad_bindings.legacy_key(other)), 2)


class SlotBoardBindingTests(BindingTestCase):
    def test_bound_controller_returns_to_its_card(self):
        pad_bindings.bind('ds:1:aa', 2)
        board = SlotBoard()
        board.update(['x#1'])                       # card 2 is kept for the absent DualSense
        self.assertEqual(board.slots, {1: 'x#1'})
        board.update(['x#1', 'y#1'])
        self.assertEqual(board.slots, {1: 'x#1', 3: 'y#1'})
        board.update(['x#1', 'y#1', 'ds:1:aa'])
        self.assertEqual(board.slots, {1: 'x#1', 2: 'ds:1:aa', 3: 'y#1'})
        # bound controllers win the card even when they arrive with an unbound one
        board = SlotBoard()
        board.update(['z#1', 'ds:1:aa'])
        self.assertEqual(board.slots, {1: 'z#1', 2: 'ds:1:aa'})
        # card taken (the bound one connected late): it sits elsewhere
        board = SlotBoard()
        board.update(['a#1', 'b#1', 'c#1', 'd#1', 'e#1', 'f#1'])    # reserved card used last
        self.assertEqual(board.slots[2], 'f#1')
        board.update(['a#1', 'c#1', 'd#1', 'e#1', 'f#1', 'ds:1:aa'])
        self.assertEqual(board.position_of('ds:1:aa'), 3)          # 'b#1' left card 3


class ProfileFileTests(BindingTestCase):
    def patches(self):
        return patch.multiple(config, PROFILES_DIR=os.path.join(self.dir, 'profiles'),
                              HOTKEYS_FILE=os.path.join(self.dir, 'settings', 'hotkeys.json'),
                              CONFIG_FILE=os.path.join(self.dir, 'config.json'))

    def write_old_profile(self, name='Demo'):
        cfg = config.load_profile(name)
        cfg['gamepad_mapping'] = {'enabled': True, 'controllers': {
            '3': {'buttons': {'A': 'space'}}, OLD_KEY: {'buttons': {'B': 'e'}}}}
        config.save_profile(name, cfg)
        path = config._profile_path(name)
        with open(path, encoding='utf-8') as f:
            data = json.load(f)
        data['gamepad_mapping'] = cfg['gamepad_mapping']            # bypass normalize: old file
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False)
        return path

    def test_start_migrates_old_profiles_and_exports_never_carry_the_address(self):
        with self.patches():
            config.init_profiles()
            config.create_profile('Demo', from_template=False)
            path = self.write_old_profile()
            config.init_profiles()                                    # next start
            with open(path, encoding='utf-8') as f:
                text = f.read()
            self.assertNotIn(MAC, text)
            self.assertEqual(json.loads(text)['gamepad_mapping']['controllers'],
                             {'1': {'buttons': {'B': 'e'}}, '3': {'buttons': {'A': 'space'}}})
            device = pad_bindings.device_key(0x054c, 0x0ce6, MAC)
            self.assertEqual(pad_bindings.position(device), 1)       # the DualSense keeps its settings
            # an old file that slipped through is cleaned on export, pack and feedback
            self.write_old_profile()
            dest = os.path.join(self.dir, 'out.json')
            self.assertTrue(config.export_profile('Demo', dest))
            with open(dest, encoding='utf-8') as f:
                self.assertNotIn(MAC, f.read())
            pack = os.path.join(self.dir, 'pack.zip')
            config.export_all(pack)
            with zipfile.ZipFile(pack) as zf:
                for name in zf.namelist():
                    self.assertNotIn(MAC, zf.read(name).decode('utf-8', 'replace'), name)
                self.assertNotIn('settings/pad_bindings.json', zf.namelist())
            import gzip
            from core import feedback
            with patch.object(config, 'get_active_profile_name', return_value='Demo'):
                bundle = gzip.decompress(feedback.build_diag(include_profile=True)).decode('utf-8')
            self.assertNotIn(MAC, bundle)

    def test_import_drops_someone_elses_controller_ids(self):
        with self.patches():
            config.init_profiles()
            src = os.path.join(self.dir, 'Shared.json')
            data = {'buttons': [], 'gamepad_mapping': {'enabled': True, 'controllers': {
                OLD_KEY: {'buttons': {'A': 'q'}}}}}
            with open(src, 'w', encoding='utf-8') as f:
                json.dump(data, f)
            name = config.import_profile(src)
            with open(config._profile_path(name), encoding='utf-8') as f:
                text = f.read()
            self.assertNotIn(MAC, text)
            self.assertEqual(config.load_profile(name)['gamepad_mapping']['controllers']['1']['buttons'],
                             {'A': 'q'})
            self.assertEqual(pad_bindings.reserved(), {})            # not this PC's controller


class RedactTests(unittest.TestCase):
    def test_feedback_logs_hide_hardware_addresses(self):
        from core import feedback
        redact = feedback._redactor()
        self.assertEqual(redact(f'Controller connected: DualSense ({OLD_KEY})'),
                         'Controller connected: DualSense (054c:0ce6:<mac>)')
        self.assertEqual(redact('AA:BB:CC:DD:EE:FF'), '<mac>')
        for text in ('12:30:45', '2026-12-02 10:11:12', 'aa-bb:cc-dd-ee-ff', '054c:0ce6:3f9a0c1e7b2d'):
            self.assertEqual(redact(text), text)


if __name__ == '__main__':
    unittest.main()
