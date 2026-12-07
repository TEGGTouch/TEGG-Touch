"""方案复制 (core/profile_merge.py): categories, append / overwrite, macros travelling along."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import profile_merge as pm  # noqa: E402


def src_profile():
    return {
        'buttons': [
            {'name': 'Jump', 'type': 'normal', 'lclick': 'xmacro:Combo'},
            {'name': 'A', 'type': 'gp_button', 'lclick': 'gp:A'},
        ],
        'wheel_visible': True, 'wheel_sectors': [{'name': 'S1', 'lclick': 'q'}],
        'voice_commands': [{'phrase': '跳', 'keys': 'space'}], 'voice_enabled': True,
        'key_remap_enabled': True, 'key_remap_mode': 'single',
        'key_remaps': [{'src': 'a', 'dst': 'xmacro:Dash', 'mode': 'hold', 'enabled': True},
                       {'src': 'q', 'dst': 'e', 'mode': 'hold', 'enabled': True}],
        'key_zones': [{'id': 1, 'color': '#38BDF8', 'keys': ['w', 'a', 's'], 'dst': 'a', 'mode': 'hold'}],
        'gamepad_mapping': {'enabled': True, 'controllers': {'0': {'buttons': {'A': 'xmacro:Combo'}}}},
        'camera_assist': {'enabled': True, 'hands': {'left': {'role': 'gestures', 'gestures': {'Victory': 'e'}}}},
        'transparency': 0.4,
        'xmacros': [
            {'name': 'Combo', 'steps': [{'keys': 'a'}, {'keys': 'xmacro:Inner'}]},
            {'name': 'Inner', 'steps': [{'keys': 'b'}]},
            {'name': 'Dash', 'steps': [{'keys': 'shift+w'}]},
            {'name': 'Unused', 'steps': [{'keys': 'z'}]},
        ],
    }


def dst_profile():
    return {
        'buttons': [{'name': 'Old', 'type': 'normal', 'lclick': 'x'}, {'name': 'B', 'type': 'gp_button', 'lclick': 'gp:B'}],
        'wheel_visible': False,
        'key_remaps': [{'src': 'q', 'dst': 'r', 'mode': 'hold', 'enabled': True}],
        'key_zones': [{'id': 3, 'color': '#4ADE80', 'keys': ['a', 'd'], 'dst': 'd', 'mode': 'hold'}],
        'transparency': 0.75,
        'xmacros': [{'name': 'Combo', 'steps': [{'keys': 'different'}]}],
    }


class MergeTests(unittest.TestCase):
    def test_overwrite_keyboard_keys_brings_macros_and_renames_on_conflict(self):
        out = pm.merge(src_profile(), dst_profile(), {pm.KB}, 'overwrite')
        names = [b['name'] for b in out['buttons']]
        self.assertEqual(names, ['B', 'Jump'])                     # gp kept, kb replaced
        self.assertTrue(out['wheel_visible'])
        pool = {m['name']: m for m in out['xmacros']}
        self.assertEqual(pool['Combo']['steps'], [{'keys': 'different'}])   # target's own kept
        self.assertIn('Combo_2', pool)
        self.assertIn('Inner', pool)                               # called by Combo → brought too
        self.assertNotIn('Unused', pool)
        self.assertEqual(out['buttons'][1]['lclick'], 'xmacro:Combo_2')

    def test_append_keeps_target_wheel_and_adds_buttons(self):
        out = pm.merge(src_profile(), dst_profile(), {pm.KB, pm.GP}, 'append')
        self.assertEqual([b['name'] for b in out['buttons']], ['Old', 'B', 'Jump', 'A'])
        self.assertFalse(out['wheel_visible'])

    def test_keyboard_assist_append_and_overwrite(self):
        out = pm.merge(src_profile(), dst_profile(), {pm.REMAP}, 'append')
        self.assertEqual([r['src'] for r in out['key_remaps']], ['q', 'a'])     # q already mapped → kept
        self.assertEqual(out['key_remaps'][0]['dst'], 'r')
        self.assertIn('Dash', {m['name'] for m in out['xmacros']})
        self.assertEqual([z['keys'] for z in out['key_zones']], [['a', 'd'], ['w', 's']])
        self.assertEqual(out['key_zones'][1]['id'], 4)
        out = pm.merge(src_profile(), dst_profile(), {pm.REMAP}, 'overwrite')
        self.assertEqual(out['key_remaps'], src_profile()['key_remaps'])
        self.assertTrue(out['key_remap_enabled'])

    def test_gamepad_and_camera_assist_always_replace(self):
        out = pm.merge(src_profile(), dst_profile(), {pm.PAD, pm.CAM}, 'append')
        self.assertEqual(out['camera_assist'], src_profile()['camera_assist'])
        self.assertEqual(out['gamepad_mapping']['controllers']['0']['buttons']['A'], 'xmacro:Combo_2')

    def test_unselected_parts_untouched_and_source_unchanged(self):
        src = src_profile()
        out = pm.merge(src, dst_profile(), {pm.VOICE}, 'overwrite')
        self.assertEqual(out['transparency'], 0.75)
        self.assertNotIn('camera_assist', out)
        self.assertEqual(out['voice_commands'], src['voice_commands'])
        self.assertEqual(src, src_profile())

    def test_voice2_mapping_travels(self):
        src = src_profile()
        src.update({'voice_mode': 'v2',
                    'voice2_bindings': {'p1': {'keys': 'xmacro:Dash', 'action': 'auto'}, 'p2': {'keys': 'f'},
                                        'p3': {'keys': ''}},
                    'voice2_phrases': {'p1': {'text': '冲刺', 'lang': 'zh'}, 'p2': {'text': '交互', 'lang': 'zh'}}})
        out = pm.merge(src, dst_profile(), {pm.VOICE}, 'overwrite')
        self.assertEqual(out['voice_mode'], 'v2')
        self.assertEqual(set(out['voice2_bindings']), {'p1', 'p2', 'p3'})
        self.assertEqual(out['voice2_phrases'], src['voice2_phrases'])
        self.assertIn('Dash', [m['name'] for m in out['xmacros']])        # macro used by a phrase comes along
        # append: the target keeps its version and its own phrase settings, gains only what it lacks
        dst = dst_profile()
        dst.update({'voice_mode': 'v1', 'voice2_bindings': {'p2': {'keys': 'g'}}})
        out = pm.merge(src, dst, {pm.VOICE}, 'append')
        self.assertEqual(out['voice_mode'], 'v1')
        self.assertEqual(out['voice2_bindings']['p2'], {'keys': 'g'})
        self.assertEqual(out['voice2_bindings']['p1']['keys'], 'xmacro:Dash')
        self.assertNotIn('p3', out['voice2_bindings'])                    # unmapped phrases are not copied
        self.assertEqual(out['voice2_phrases'], {'p1': {'text': '冲刺', 'lang': 'zh'}})

    def test_global_always_overwrites(self):
        out = pm.merge(src_profile(), dst_profile(), {pm.GLOBAL}, 'append')
        self.assertEqual(out['transparency'], 0.4)

    def test_identical_macro_is_not_duplicated(self):
        dst = dst_profile()
        dst['xmacros'] = [{'name': 'Dash', 'steps': [{'keys': 'shift+w'}]}]
        out = pm.merge(src_profile(), dst, {pm.REMAP}, 'overwrite')
        self.assertEqual([m['name'] for m in out['xmacros']], ['Dash'])
        self.assertEqual(out['key_remaps'][0]['dst'], 'xmacro:Dash')


class CopyFlowTests(unittest.TestCase):
    """方案管理 → 复制方案 → 新建: the same calls ProfileManagerDialog._on_copy makes, on real files."""

    def test_copy_to_new_profile_keeps_new_input_settings(self):
        import tempfile
        from unittest.mock import patch
        from core import config_manager as config
        from views.profile_manager_dialog import _merge_profiles
        with tempfile.TemporaryDirectory() as d, patch.multiple(
                config, PROFILES_DIR=os.path.join(d, 'profiles'), HOTKEYS_FILE=os.path.join(d, 'hotkeys.json'),
                CONFIG_FILE=os.path.join(d, 'config.json')):
            config.init_profiles()
            config.create_profile('src', from_template=False)
            src = src_profile()
            config.save_profile('src', geometry='1200x800+0+0', transparency=0.5, buttons=src['buttons'],
                                key_remap_enabled=True, key_remap_mode='single', key_remaps=src['key_remaps'],
                                key_zones=src['key_zones'], gamepad_mapping=src['gamepad_mapping'],
                                camera_assist=src['camera_assist'], xmacros=src['xmacros'])
            config.create_profile('copy', from_template=True)
            merged = _merge_profiles(config.load_profile('src'), config.load_profile('copy'), set(pm.ALL), 'overwrite')
            config.save_profile('copy', merged)
            out = config.load_profile('copy')
            self.assertEqual([r['src'] for r in out['key_remaps']], ['a', 'q'])
            self.assertEqual(len(out['key_zones']), 1)
            self.assertTrue(out['camera_assist']['enabled'])
            self.assertTrue(out['gamepad_mapping']['enabled'])
            self.assertEqual({m['name'] for m in out['xmacros']}, {'Combo', 'Inner', 'Dash'})
            self.assertIn('Jump', [b.get('name') for b in out['buttons']])


    def test_pack_all_profiles_and_settings(self):
        import tempfile
        import zipfile
        from unittest.mock import patch
        from core import config_manager as config
        with tempfile.TemporaryDirectory() as d, patch.multiple(
                config, PROFILES_DIR=os.path.join(d, 'profiles'), HOTKEYS_FILE=os.path.join(d, 'settings', 'hotkeys.json'),
                CONFIG_FILE=os.path.join(d, 'config.json')):
            config.init_profiles()
            config.create_profile('A', from_template=False)
            config.create_profile('B', from_template=False)
            os.makedirs(os.path.join(d, 'settings'), exist_ok=True)
            for name in ('hotkeys.json', 'camera_gestures.json', 'cloud.json', 'apps_cache.json'):
                with open(os.path.join(d, 'settings', name), 'w', encoding='utf-8') as f:
                    f.write('{}')
            dest = os.path.join(d, 'out.zip')
            count = config.export_all(dest)
            names = set(zipfile.ZipFile(dest).namelist())
            self.assertGreaterEqual(count, 2)
            self.assertIn('profiles/A.json', names)
            self.assertIn('profiles/B.json', names)
            self.assertIn('settings/hotkeys.json', names)
            self.assertIn('settings/camera_gestures.json', names)
            self.assertIn('teggtouch-pack.json', names)
            self.assertNotIn('settings/cloud.json', names)          # feedback key never leaves the computer
            self.assertNotIn('settings/apps_cache.json', names)


    def _env(self, d):
        from unittest.mock import patch
        from core import camera_profile
        from core import config_manager as config
        settings = os.path.join(d, 'settings')
        os.makedirs(settings, exist_ok=True)
        return [patch.multiple(config, PROFILES_DIR=os.path.join(d, 'profiles'), HOTKEYS_FILE=os.path.join(settings, 'hotkeys.json'),
                               CONFIG_FILE=os.path.join(d, 'config.json')),
                patch.object(camera_profile, '_settings_dir', lambda: settings)]

    def test_import_pack_restores_profiles_settings_and_recordings(self):
        import json
        import tempfile
        import zipfile
        from contextlib import ExitStack
        from core import config_manager as config
        with tempfile.TemporaryDirectory() as src, tempfile.TemporaryDirectory() as dst:
            pack = os.path.join(src, 'pack.zip')
            with ExitStack() as stack:                                     # computer 1: two profiles + recordings
                for p in self._env(src):
                    stack.enter_context(p)
                config.init_profiles()
                config.create_profile('Game', from_template=False)
                config.save_profile('Game', geometry='1920x1080+0+0', transparency=0.5, buttons=[{'name': 'Jump'}])
                os.makedirs(os.path.join(src, 'settings', 'camera_motion'))
                for name, text in (('camera_gestures.json', '{"g": 1}'), ('camera_motion/fingers-right.json', '{"rest": []}')):
                    with open(os.path.join(src, 'settings', *name.split('/')), 'w', encoding='utf-8') as f:
                        f.write(text)
                config.export_all(pack)
            self.assertIn('settings/camera_motion/fingers-right.json', zipfile.ZipFile(pack).namelist())
            with ExitStack() as stack:                                     # computer 2: its own profiles
                for p in self._env(dst):
                    stack.enter_context(p)
                config.init_profiles()
                config.create_profile('Mine', from_template=False)
                config.create_profile('Game', from_template=False)          # same name: replaced
                info = config.read_pack(pack)
                self.assertIn('Game', info['profiles'])
                result = config.import_all(pack)
                self.assertTrue(os.path.isfile(result['backup']))           # backed up before writing
                self.assertIn('Mine', config.list_profiles())               # others stay
                self.assertEqual(config.load_profile('Game')['transparency'], 0.5)
                with open(os.path.join(dst, 'settings', 'camera_motion', 'fingers-right.json'), encoding='utf-8') as f:
                    self.assertEqual(json.load(f), {'rest': []})
                bad = os.path.join(dst, 'bad.zip')
                with zipfile.ZipFile(bad, 'w') as zf:
                    zf.writestr('hello.txt', 'x')
                with self.assertRaises(ValueError):
                    config.read_pack(bad)
                evil = os.path.join(dst, 'evil.zip')
                with zipfile.ZipFile(evil, 'w') as zf:
                    zf.writestr('teggtouch-pack.json', json.dumps({'format': config.PACK_FORMAT}))
                    zf.writestr('profiles/../../x.json', '{"buttons": []}')
                    zf.writestr('settings/other.json', '{}')
                self.assertEqual(config.read_pack(evil)['profiles'], [])  # unsafe / unknown paths are ignored
                self.assertEqual(config.read_pack(evil)['settings'], [])

    def test_exported_profile_carries_its_custom_gestures(self):
        import json
        import tempfile
        from contextlib import ExitStack
        from core import camera_profile
        from core import config_manager as config
        gesture = {'id': 'g1', 'name': '我的手势', 'samples': [[0.0] * 63], 'created': '', 'updated': ''}
        with tempfile.TemporaryDirectory() as src, tempfile.TemporaryDirectory() as dst:
            out = os.path.join(src, 'Game.json')
            with ExitStack() as stack:
                for p in self._env(src):
                    stack.enter_context(p)
                config.init_profiles()
                config.create_profile('Game', from_template=False)
                config.save_profile('Game', geometry='1920x1080+0+0', transparency=0.75, buttons=[],
                                    camera_assist={'enabled': True, 'hands': {'left': {'role': 'gestures', 'gestures': {'custom:g1': 'e'}}}})
                lib = camera_profile.default_library()
                lib['hands']['left']['gestures'].append(gesture)
                camera_profile.save_library(lib)
                self.assertTrue(config.export_profile('Game', out))
            with open(out, encoding='utf-8') as f:
                self.assertEqual(json.load(f)[config.CAMERA_GESTURES_KEY]['left'][0]['id'], 'g1')
            with ExitStack() as stack:
                for p in self._env(dst):
                    stack.enter_context(p)
                config.init_profiles()
                name = config.import_profile(out)
                self.assertEqual(name, 'Game')
                self.assertNotIn(config.CAMERA_GESTURES_KEY, config.load_profile(name))
                self.assertEqual([g['id'] for g in camera_profile.load_library()['hands']['left']['gestures']], ['g1'])
                config.import_profile(out)                                  # again: the gesture is not doubled
                self.assertEqual(len(camera_profile.load_library()['hands']['left']['gestures']), 1)


if __name__ == '__main__':
    unittest.main()
