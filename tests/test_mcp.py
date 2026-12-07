"""User-facing MCP (core/mcp_tools.py, core/mcp_server.py, core/mcp_bridge.py)."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from core import config_manager as config  # noqa: E402
from core import mcp_server, mcp_tools  # noqa: E402


class _Collect:
    def __init__(self):
        self.messages = []

    def send(self, message):
        self.messages.append(message)


class _TempProfiles(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix='tt-mcp-')
        self.patch = patch.multiple(config, PROFILES_DIR=os.path.join(self.dir, 'profiles'),
                                    HOTKEYS_FILE=os.path.join(self.dir, 'settings', 'hotkeys.json'),
                                    CONFIG_FILE=os.path.join(self.dir, 'config.json'))
        self.patch.start()
        os.makedirs(os.path.join(self.dir, 'settings'), exist_ok=True)
        config.init_profiles()
        config.create_profile('A', from_template=False)
        config.save_profile('A', geometry='1920x1080+0+0', transparency=0.75, buttons=[])
        config.set_active_profile('A')
        # the bridge is never reachable in these tests: tools run here
        self.no_app = patch('core.mcp_bridge.request', return_value=None)
        self.no_app.start()

    def tearDown(self):
        self.no_app.stop()
        self.patch.stop()
        shutil.rmtree(self.dir, ignore_errors=True)

    def rpc(self, method, params=None, msg_id=1):
        out = _Collect()
        mcp_server.handle({'jsonrpc': '2.0', 'id': msg_id, 'method': method, 'params': params or {}}, out)
        return out.messages[-1]

    def call(self, tool, **arguments):
        reply = self.rpc('tools/call', {'name': tool, 'arguments': arguments})
        result = reply['result']
        text = result['content'][0]['text']
        try:
            data = json.loads(text)
        except ValueError:
            data = {'text': text}
        return data, result.get('isError', False)


class ProtocolTests(_TempProfiles):
    def test_initialize_and_tool_list(self):
        init = self.rpc('initialize', {'protocolVersion': '2025-06-18', 'capabilities': {}, 'clientInfo': {'name': 't'}})
        self.assertEqual(init['result']['serverInfo']['name'], 'teggtouch')
        self.assertIn('tools', init['result']['capabilities'])
        tools = {t['name']: t for t in self.rpc('tools/list')['result']['tools']}
        for name in ('describe_profile', 'add_button', 'set_camera_assist', 'undo_last_change', 'screenshot_layout'):
            self.assertIn(name, tools)
        for tool in tools.values():                     # plain JSON Schema for every client
            self.assertEqual(tool['inputSchema']['type'], 'object')
        self.assertEqual(self.rpc('bogus')['error']['code'], -32601)
        self.assertEqual(self.rpc('tools/call', {'name': 'nope'})['error']['code'], -32602)

    def test_status_and_screenshot_without_the_app(self):
        status, _ = self.call('get_status')
        self.assertFalse(status['running'])
        self.assertEqual(status['active_profile'], 'A')
        _, error = self.call('screenshot_layout')
        self.assertTrue(error)


class ToolTests(_TempProfiles):
    def test_add_button_with_bindings_and_undo_reverts_the_whole_call(self):
        result, error = self.call('add_button', type='normal', name='跳', x=-300, y=200, bindings={'hover': 'space', 'lclick': 'w'})
        self.assertFalse(error, result)
        buttons = config.load_profile('A')['buttons']
        self.assertEqual((buttons[0]['name'], buttons[0]['hover'], buttons[0]['lclick']), ('跳', 'space', 'w'))
        described, _ = self.call('describe_profile')
        self.assertEqual(described['buttons'][0]['name'], '跳')
        self.assertIn('keyboard_assist', described)
        self.assertEqual(len(self.call('recent_changes')[0]['changes']), 1)   # one backup for the whole call
        undone, _ = self.call('undo_last_change')
        self.assertEqual(undone['profile'], 'A')
        self.assertEqual(config.load_profile('A')['buttons'], [])

    def test_no_write_permission_explains_what_to_do(self):
        with patch('core.config_tools._save', side_effect=PermissionError(13, 'denied')):
            result, error = self.call('add_voice_command', phrase='跳', keys='space')
        self.assertTrue(error)
        self.assertIn('请先打开蛋挞', result['error'])

    def test_failed_call_leaves_no_undo_entry(self):
        _, error = self.call('remove_button', index=5)
        self.assertTrue(error)
        self.assertEqual(self.call('recent_changes')[0]['changes'], [])

    def test_voice_macro_keyboard_camera(self):
        self.call('add_macro', name='冲刺', steps=[{'type': 'key', 'key': 'shift', 'action': 'press'}, {'type': 'delay', 'ms': 50},
                                                   {'type': 'key', 'key': 'shift', 'action': 'release'}])
        self.call('add_voice_command', phrase='冲刺', keys='xmacro:冲刺')
        self.call('update_voice_command', index=0, action='press')
        cfg = config.load_profile('A')
        self.assertEqual(cfg['voice_commands'][0], {'phrase': '冲刺', 'keys': 'xmacro:冲刺', 'action': 'press'})
        self.assertEqual(cfg['xmacros'][0]['name'], '冲刺')
        result, error = self.call('set_keyboard_assist', enabled=True, mode='single',
                                  key_remaps=[{'src': 'a', 'dst': 'd', 'mode': 'hold', 'enabled': True}])
        self.assertFalse(error, result)
        self.assertTrue(config.load_profile('A')['key_remap_enabled'])
        result, error = self.call('set_camera_assist', config={'enabled': True, 'mode': 'always',
                                                               'hands': {'right': {'enabled': True, 'role': 'air_mouse'}}})
        self.assertFalse(error, result)
        camera = config.load_profile('A')['camera_assist']
        self.assertEqual((camera['enabled'], camera['mode'], camera['hands']['right']['role']), (True, 'always', 'air_mouse'))

    def test_profiles_and_settings(self):
        created, error = self.call('create_profile', name='原神', blank=True)
        self.assertFalse(error, created)
        _, error = self.call('create_profile', name='原神')
        self.assertTrue(error)
        self.call('set_setting', key='transparency', value='0.5', profile='原神')
        self.assertEqual(config.load_profile('原神')['transparency'], 0.5)       # string coerced to number
        switched, _ = self.call('switch_profile', name='原神')
        self.assertEqual(config.get_active_profile_name(), '原神')
        self.assertTrue(switched['ok'])
        syntax, _ = self.call('action_syntax')
        self.assertIn('gp:A', syntax['text'])


class BridgeTests(_TempProfiles):
    def test_app_side_saves_first_reloads_after_and_refuses_in_run_mode(self):
        from core import mcp_bridge
        calls = []

        class Scene:
            def save_config(self):
                calls.append('save')

        class Window:
            _current_mode = 'edit'
            _scene = Scene()

            def _on_profile_switched(self, name, config=None, save_current=True):
                calls.append(('reload', name, save_current))

            def geometry(self):
                from PyQt6.QtCore import QRect
                return QRect(0, 0, 1920, 1080)

        window = Window()
        result = mcp_bridge.handle_request(window, 'add_button', {'type': 'normal', 'x': 0, 'y': 0})
        self.assertTrue(result['ok'])
        self.assertEqual(calls, ['save', ('reload', 'A', False)])
        window._current_mode = 'run'
        refused = mcp_bridge.handle_request(window, 'remove_button', {'index': 0})
        self.assertFalse(refused['ok'])
        self.assertEqual(len(config.load_profile('A')['buttons']), 1)
        self.assertTrue(mcp_bridge.handle_request(window, 'get_status', {})['running'])


    def test_window_tools(self):
        from core import mcp_bridge, mcp_window
        # TEGG Touch closed: show / minimize explain launch_app; launch_app starts it once and waits for the pipe
        data, error = self.call('show_window')
        self.assertTrue(error)
        self.assertIn('launch_app', data['error'])
        replies = iter([None, {'ok': True, 'running': True, 'mode': 'edit', 'active_profile': 'A'}])
        self.no_app.stop()
        try:
            with patch('core.mcp_bridge.request', side_effect=lambda *a, **k: next(replies)), \
                    patch.object(mcp_window, '_shell_open', return_value=42) as shell_open, \
                    patch('core.mcp_window.time.sleep'):
                data, error = self.call('launch_app')
        finally:
            self.no_app.start()
        self.assertFalse(error)
        self.assertTrue(data['started'])
        self.assertEqual(shell_open.call_count, 1)
        with patch.object(mcp_window, '_shell_open', return_value=5):
            data, error = self.call('launch_app')
        self.assertTrue(error)
        self.assertIn('没有允许', data['error'])
        with patch.object(sys, 'frozen', True, create=True), patch.object(sys, 'executable', r'C:\Apps\TEGG\TEGGTouch-mcp.exe'):
            program, params, folder = mcp_window.app_command()
        self.assertEqual((program, params, folder), (r'C:\Apps\TEGG\TEGGTouch.exe', '', r'C:\Apps\TEGG'))

        # TEGG Touch running: launch_app does not start a second copy, it brings the window up
        calls = []

        class Window:
            _current_mode = 'edit'
            minimized = True

            def isMinimized(self):
                return self.minimized

            def windowState(self):
                from PyQt6.QtCore import Qt
                return Qt.WindowState.WindowMinimized if self.minimized else Qt.WindowState.WindowNoState

            def setWindowState(self, state):
                self.minimized = False
                calls.append('restore')

            def show(self):
                calls.append('show')

            def minimize_to_taskbar(self):
                self.minimized = True
                calls.append('minimize')

        window = Window()
        with patch.object(mcp_window, '_raise_topmost', lambda w: calls.append('raise')), \
                patch.object(mcp_window, '_shell_open') as shell_open:
            result = mcp_bridge.handle_request(window, 'launch_app', {})
            self.assertTrue(result['ok'])
            self.assertFalse(result['started'])
            self.assertTrue(result['restored'])
            self.assertEqual(calls, ['restore', 'show', 'raise'])
            self.assertTrue(mcp_bridge.handle_request(window, 'minimize_window', {})['ok'])
            self.assertTrue(window.minimized)
            self.assertIn('已经是最小化', mcp_bridge.handle_request(window, 'minimize_window', {})['note'])
            shell_open.assert_not_called()


    def test_status_reports_versions(self):
        from core import mcp_skills
        data, _ = self.call('get_status')
        self.assertEqual(data['mcp_api'], mcp_tools.MCP_API)
        self.assertEqual(data['skill_version'], mcp_skills.version())
        self.assertRegex(data['skill_version'], r'^\d+\.\d+\.\d+$')


    def test_arguments_are_checked_with_messages_an_ai_can_act_on(self):
        data, error = self.call('remove_button')
        self.assertTrue(error)
        self.assertIn('缺少参数：index', data['error'])
        data, error = self.call('remove_button', index='abc')
        self.assertIn('应该是整数', data['error'])
        data, error = self.call('add_voice_command', phrase='跳', keys='space', action='hold')
        self.assertIn('只能是', data['error'])
        data, error = self.call('list_profiles', verbose=True)
        self.assertIn('不认识的参数：verbose', data['error'])
        data, error = self.call('describe_profile', profile='没有的方案')       # read tools too
        self.assertTrue(error)
        self.assertIn('没有这个方案', data['error'])

    def test_voice_command_warns_when_the_voice_switch_is_off(self):
        self.call('set_setting', key='voice_auto_start', value=False)      # 运行时启用语音
        data, error = self.call('add_voice_command', phrase='冲刺', keys='shift')
        self.assertFalse(error)
        self.assertFalse(data['run_enabled'])
        self.assertIn('voice_auto_start', data['note'])
        self.call('set_setting', key='voice_auto_start', value=True)
        data, _ = self.call('add_voice_command', phrase='大招', keys='q')
        self.assertNotIn('run_enabled', data)
        self.assertNotIn('note', data)
        # a profile on 语音V2: old commands are added but would not work — say so
        self.call('set_voice_mode', mode='v2')
        data, _ = self.call('add_voice_command', phrase='闪避', keys='ctrl')
        self.assertEqual(data['voice_mode'], 'v2')
        self.assertIn('map_voice_phrases', data['note'])

    def test_history_says_what_each_change_was(self):
        self.call('add_button', type='normal', name='W', x=0, y=0)
        self.call('update_button', index=0, w=220, h=220)
        data, _ = self.call('recent_changes')
        self.assertEqual(data['changes'][0]['what'], '修改按键 #0：w、h')
        self.assertTrue(data['changes'][1]['what'].startswith('添加按键「W」'))
        data, _ = self.call('undo_last_change')
        self.assertEqual(data['undone'], '修改按键 #0：w、h')

    def test_gamepad_and_camera_entries_in_the_wrong_format_are_refused_not_dropped(self):
        wrong = {'enabled': True, 'controllers': {'default': {'buttons': {'A': {'dst': 'space'}}}}}
        data, error = self.call('set_gamepad_assist', config=wrong)
        self.assertTrue(error)
        self.assertIn('controllers.default', data['error'])
        self.assertIn('"1"-"6"', data['error'])
        self.assertFalse(config.load_profile('A').get('gamepad_mapping', {}).get('enabled'))     # nothing saved
        data, error = self.call('set_gamepad_assist', config={'enabled': True, 'controllers': {'1': {'buttons': {'A': 'space'}}}})
        self.assertFalse(error)
        self.assertEqual(config.load_profile('A')['gamepad_mapping']['controllers']['1']['buttons'], {'A': 'space'})
        data, error = self.call('set_camera_assist', config={'enabled': True, 'hands': {'left': {'role': 'gestures', 'gesturez': {'Closed_Fist': 'space'}}}})
        self.assertTrue(error)
        self.assertIn('hands.left.gesturez', data['error'])
        # what is stored reads back and writes back unchanged
        section, _ = self.call('get_profile_section', section='gamepad_mapping')
        data, error = self.call('set_gamepad_assist', config=section['value'])
        self.assertFalse(error)

    def test_hover_timing_fields_can_be_set(self):
        self.call('add_button', type='normal', name='潜行', x=0, y=0)
        data, error = self.call('update_button', index=0, bindings={'hover_mode': 'toggle', 'hover_toggle': 'shift',
                                                                    'hover_toggle_delay': 400})
        self.assertFalse(error, data)
        self.assertEqual(config.load_profile('A')['buttons'][0]['hover_toggle_delay'], 400)


    def test_batch_add_is_one_undo_step_and_all_or_nothing(self):
        data, error = self.call('add_buttons', buttons=[
            {'type': 'normal', 'name': 'W', 'x': -300, 'y': 0, 'bindings': {'hover': 'w'}},
            {'type': 'normal', 'name': 'A', 'x': -460, 'y': 160, 'bindings': {'hover': 'a'}}])
        self.assertFalse(error, data)
        self.assertEqual([b['name'] for b in data['added']], ['W', 'A'])
        self.assertEqual(len(config.load_profile('A')['buttons']), 2)
        data, _ = self.call('recent_changes')
        self.assertEqual(data['changes'][0]['what'], '添加按键 ×2：W、A')
        # one bad item: nothing is added, and the message says which one
        data, error = self.call('add_buttons', buttons=[{'type': 'normal', 'name': 'S', 'x': 0, 'y': 0},
                                                        {'type': 'normal', 'name': 'D', 'x': '右边', 'y': 0}])
        self.assertTrue(error)
        self.assertIn('第 2 个按键', data['error'])
        self.assertEqual(len(config.load_profile('A')['buttons']), 2)
        # a failure halfway (a binding field that does not exist) rolls back what was already added
        data, error = self.call('add_buttons', buttons=[{'type': 'normal', 'name': 'S', 'x': 0, 'y': 0},
                                                        {'type': 'normal', 'name': 'D', 'x': 160, 'y': 0, 'bindings': {'hoverr': 'd'}}])
        self.assertTrue(error)
        self.assertEqual(len(config.load_profile('A')['buttons']), 2)
        data, _ = self.call('recent_changes')
        self.assertEqual(data['changes'][0]['what'], '添加按键 ×2：W、A')             # the failed calls left no undo entry
        self.call('undo_last_change')
        self.assertEqual(config.load_profile('A')['buttons'], [])

    def test_batch_voice_commands(self):
        self.call('set_setting', key='voice_auto_start', value=False)
        data, error = self.call('add_voice_commands', commands=[{'phrase': '冲刺', 'keys': 'shift', 'action': 'press'},
                                                                {'phrase': '停', 'keys': 'shift', 'action': 'release'},
                                                                {'phrase': '跳', 'keys': 'space'}])
        self.assertFalse(error, data)
        self.assertEqual(data['count'], 3)
        self.assertFalse(data['run_enabled'])                   # one warning for the whole batch
        self.assertEqual([v['phrase'] for v in config.load_profile('A')['voice_commands']], ['冲刺', '停', '跳'])
        data, error = self.call('add_voice_commands', commands=[{'phrase': '蹲'}])
        self.assertIn('缺少参数：keys', data['error'])
        data, error = self.call('add_voice_commands', commands=[{'phrase': str(i), 'keys': 'a'} for i in range(51)])
        self.assertTrue(error)


class Voice2ToolTests(_TempProfiles):
    """语音V2 over MCP: phrases are found by words or id; words not recorded yet become 待补录."""

    def setUp(self):
        super().setUp()
        from core import voice_library as vl
        self.vl = vl
        self.lib_dir = os.path.join(self.dir, 'settings')
        self.vpatch = patch.object(vl, '_settings_dir', lambda: self.lib_dir)
        self.vpatch.start()
        lib = vl.default_library()
        lib['lang'] = 'zh'
        lib['entries'] = [{'id': 'jump01', 'text': '跳', 'lang': 'zh', 'takes': ['a.wav', 'b.wav', 'c.wav']},
                          {'id': 'run001', 'text': 'run', 'lang': 'en', 'takes': ['d.wav', 'e.wav', 'f.wav']}]
        vl.save(lib)

    def tearDown(self):
        self.vpatch.stop()
        super().tearDown()

    def test_tools_listed_and_api_2(self):
        names = [t['name'] for t in self.rpc('tools/list')['result']['tools']]
        for name in ('list_voice_phrases', 'set_voice_mode', 'map_voice_phrases', 'unmap_voice_phrase'):
            self.assertIn(name, names)
        self.assertEqual(mcp_tools.MCP_API, 2)

    def test_map_recorded_and_pending_then_unmap_and_undo(self):
        data, _ = self.call('list_voice_phrases')
        self.assertEqual(data['voice_mode'], 'v1')
        self.assertEqual([p['text'] for p in data['phrases']], ['跳'])           # recording language only
        self.assertIsNone(data['phrases'][0]['mapping'])
        self.assertTrue(any('set_voice_mode' in n for n in data['notes']))
        data, error = self.call('set_voice_mode', mode='v2')
        self.assertFalse(error, data)
        data, error = self.call('map_voice_phrases', mappings=[
            {'phrase': '跳', 'keys': 'space'},
            {'phrase': '冲刺', 'keys': 'shift', 'action': 'auto', 'hold': 'cancel'},
            {'phrase': '停', 'keys': 'cancel:all'},
            {'phrase': '回来', 'keys': 'recenter'}])
        self.assertFalse(error, data)
        self.assertEqual(data['new_pending'], 3)
        self.assertTrue(any('补录' in n for n in data['notes']))
        c = config.load_profile('A')
        self.assertEqual(c['voice2_bindings']['jump01'], {'keys': 'space', 'action': 'click', 'mode': 'key'})
        dash = next(k for k, p in c['voice2_phrases'].items() if p['text'] == '冲刺')
        self.assertEqual(c['voice2_bindings'][dash]['hold'], 'cancel')
        stop = next(k for k, p in c['voice2_phrases'].items() if p['text'] == '停')
        self.assertEqual((c['voice2_bindings'][stop]['keys'], c['voice2_bindings'][stop]['mode']), ('cancel:all', 'cancel'))
        back = next(k for k, p in c['voice2_phrases'].items() if p['text'] == '回来')
        self.assertEqual(c['voice2_bindings'][back]['keys'], 'recenter:screen')
        # the app sees them as 待补录, and mapping the same words again reuses the id
        self.assertEqual(sorted(p['text'] for p in self.vl.pending(c)), sorted(['冲刺', '停', '回来']))
        data, _ = self.call('map_voice_phrases', mappings=[{'phrase': '冲刺', 'keys': 'shift', 'action': 'press'}])
        self.assertEqual(data['new_pending'], 0)
        self.assertEqual(config.load_profile('A')['voice2_bindings'][dash]['action'], 'press')
        data, _ = self.call('list_voice_phrases')
        self.assertEqual(data['phrases'][0]['mapping']['keys'], 'space')
        self.assertEqual(len(data['pending']), 3)
        desc, _ = self.call('describe_profile')
        self.assertEqual(desc['voice']['voice_mode'], 'v2')
        self.assertEqual(desc['voice2']['mapped_count'], 4)
        data, error = self.call('unmap_voice_phrase', phrase='跳')
        self.assertFalse(error, data)
        self.assertNotIn('jump01', config.load_profile('A')['voice2_bindings'])
        data, _ = self.call('recent_changes')
        self.assertEqual(data['changes'][0]['what'], '清除语音V2 口令「跳」')
        self.call('undo_last_change')
        self.assertIn('jump01', config.load_profile('A')['voice2_bindings'])

    def test_bad_items_change_nothing(self):
        for item, word in (({'phrase': '跳', 'keys': 'space', 'action': 'hold'}, 'action'),
                           ({'phrase': 'jump', 'keys': 'space'}, '录音语言'),
                           ({'phrase': '跳', 'keys': 'cancel:some'}, 'cancel:last'),
                           ({'phrase': '跳', 'keys': 'q', 'action': 'auto', 'long': 'repeat', 'repeat_ms': 5}, 'repeat_ms'),
                           ({'phrase': '跳', 'keys': 'q', 'colour': 'red'}, 'colour')):
            data, error = self.call('map_voice_phrases', mappings=[{'phrase': '蹲', 'keys': 'ctrl'}, item])
            self.assertTrue(error, item)
            self.assertIn(word, data['error'])
            self.assertIn('第 2 项', data['error'])
        self.assertFalse(config.load_profile('A').get('voice2_bindings'))
        data, error = self.call('unmap_voice_phrase', phrase='跳')
        self.assertTrue(error)


class SkillComponentTests(unittest.TestCase):
    """The skill as a downloadable component: tag 'any', newer copy wins, installed copies refresh."""

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix='tt-skill-')
        self.root = patch('core.addons.addons_root', return_value=os.path.join(self.dir, 'addons'))
        self.root.start()
        self.home = patch('os.path.expanduser', lambda p: p.replace('~', os.path.join(self.dir, 'home'), 1))
        self.home.start()

    def tearDown(self):
        self.home.stop()
        self.root.stop()
        shutil.rmtree(self.dir, ignore_errors=True)

    def package(self, version):
        import zipfile
        from core import mcp_skills
        text = open(os.path.join(mcp_skills.builtin_dir(), 'SKILL.md'), encoding='utf-8').read()
        text = text.replace(f'version: "{mcp_skills.version_of(mcp_skills.builtin_dir())}"', f'version: "{version}"', 1)
        path = os.path.join(self.dir, f'skill-{version}.zip')
        with zipfile.ZipFile(path, 'w') as z:
            z.writestr('addon.json', json.dumps({'id': 'teggtouch-skill', 'version': version, 'addonApi': 1,
                                                 'python': 'any', 'skill': 'teggtouch-setup'}))
            z.writestr('teggtouch-setup/SKILL.md', text)
        return path

    def test_download_newer_skill_and_refresh_installed_copies(self):
        from core import addons, components, mcp_skills
        builtin = mcp_skills.version()
        self.assertEqual(mcp_skills.origin(), 'builtin')
        self.assertTrue(addons.manifest_url('teggtouch-skill').endswith('/addons/teggtouch-skill/latest-any.json'))
        self.assertEqual(components.skill_info('99.0.0')['state'], 'update')
        self.assertEqual(components.skill_info(builtin)['state'], 'installed')
        mcp_skills.install('claude_code')                    # the user installed it for Claude Code only
        addons.install_archive('teggtouch-skill', self.package('99.0.0'))
        self.assertEqual((mcp_skills.version(), mcp_skills.origin()), ('99.0.0', 'downloaded'))
        self.assertEqual(mcp_skills.status('claude_code'), 'outdated')
        self.assertEqual(mcp_skills.refresh_installed(), ['Claude Code'])
        self.assertEqual(mcp_skills.status('claude_code'), 'installed')
        self.assertEqual(mcp_skills.status('agents'), 'missing')   # never installed: left alone
        self.assertIn('version: "99.0.0"', open(os.path.join(mcp_skills.TARGETS['claude_code'][1](), 'teggtouch-setup', 'SKILL.md'),
                                                encoding='utf-8').read())

    def test_older_download_never_replaces_the_built_in_skill(self):
        from core import addons, mcp_skills
        builtin = mcp_skills.version()
        addons.install_archive('teggtouch-skill', self.package('0.0.1'))
        self.assertEqual((mcp_skills.version(), mcp_skills.origin()), (builtin, 'builtin'))

    def test_manifest_must_be_the_any_package(self):
        from core import addons
        data = {'product': 'TEGGTouch-addon', 'schema': 1, 'id': 'teggtouch-skill', 'version': '1.1.0', 'addonApi': 1,
                'python': 'any', 'minAppVersion': '0.5.4',
                'package': {'name': 'teggtouch-skill-1.1.0-any.zip', 'url': addons.package_url('teggtouch-skill', '1.1.0'),
                            'size': 3000, 'sha256': 'a' * 64}}
        self.assertEqual(addons.parse_manifest('teggtouch-skill', data).version, '1.1.0')
        with self.assertRaises(addons.AddonError):
            addons.parse_manifest('teggtouch-skill', {**data, 'python': addons.PYTHON_TAG})


class ClientConfigTests(unittest.TestCase):
    """One-click connect edits only our own entry, backs the file up and refuses broken JSON."""

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix='tt-mcpc-')
        self.env = patch.dict(os.environ, {'APPDATA': os.path.join(self.dir, 'Roaming'), 'USERPROFILE': self.dir, 'HOME': self.dir})
        self.env.start()
        self.home = patch('os.path.expanduser', lambda p: p.replace('~', self.dir, 1))
        self.home.start()

    def tearDown(self):
        self.home.stop()
        self.env.stop()
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_claude_connect_keeps_other_servers_and_disconnect_removes_only_ours(self):
        from core import mcp_clients
        folder = os.path.join(self.dir, 'Roaming', 'Claude')
        os.makedirs(folder)
        path = os.path.join(folder, 'claude_desktop_config.json')
        with open(path, 'w', encoding='utf-8') as f:
            json.dump({'mcpServers': {'other': {'command': 'x'}}, 'theme': 'dark'}, f)
        self.assertEqual(mcp_clients.status('claude')['state'], 'missing')
        self.assertEqual(mcp_clients.connect('claude')['state'], 'connected')
        data = json.load(open(path, encoding='utf-8'))
        self.assertEqual(set(data['mcpServers']), {'other', 'teggtouch'})
        self.assertEqual(data['theme'], 'dark')
        self.assertEqual(data['mcpServers']['teggtouch']['args'][-1], '--mcp')
        self.assertTrue(any(n.startswith('claude_desktop_config.json.teggtouch-backup-') for n in os.listdir(folder)))
        self.assertEqual(mcp_clients.disconnect('claude')['state'], 'missing')
        self.assertEqual(set(json.load(open(path, encoding='utf-8'))['mcpServers']), {'other'})

    def test_broken_config_is_left_alone_and_vscode_uses_its_format(self):
        from core import mcp_clients
        folder = os.path.join(self.dir, '.cursor')
        os.makedirs(folder)
        with open(os.path.join(folder, 'mcp.json'), 'w', encoding='utf-8') as f:
            f.write('{ not json')
        self.assertEqual(mcp_clients.status('cursor')['state'], 'broken')
        with self.assertRaises(ValueError):
            mcp_clients.connect('cursor')
        os.makedirs(os.path.join(self.dir, 'Roaming', 'Code', 'User'))
        mcp_clients.connect('vscode')
        entry = json.load(open(os.path.join(self.dir, 'Roaming', 'Code', 'User', 'mcp.json'), encoding='utf-8'))['servers']['teggtouch']
        self.assertEqual(entry['type'], 'stdio')
        self.assertIn('"mcpServers"', mcp_clients.snippet())


    def test_workbuddy_and_dsh(self):
        from core import mcp_clients
        os.makedirs(os.path.join(self.dir, '.workbuddy'))
        self.assertEqual(mcp_clients.connect('workbuddy')['state'], 'connected')
        data = json.load(open(os.path.join(self.dir, '.workbuddy', 'mcp.json'), encoding='utf-8'))
        self.assertIn('teggtouch', data['mcpServers'])
        self.assertIn('workbuddy', mcp_clients.AFTER_CONNECT)
        yaml = mcp_clients.dsh_snippet()
        self.assertIn("name: '@deepseek-ai/dsh-mcp-client'", yaml)
        self.assertIn('transport: stdio', yaml)
        self.assertIn('serverName: teggtouch', yaml)

    def test_packaged_build_launches_the_helper_exe(self):
        from core import mcp_clients
        folder = os.path.join(self.dir, 'app')
        os.makedirs(folder)
        open(os.path.join(folder, 'TEGGTouch-mcp.exe'), 'w').close()
        with patch.object(sys, 'frozen', True, create=True), patch.object(sys, 'executable', os.path.join(folder, 'TEGGTouch.exe')):
            command, args = mcp_clients.launch()
        self.assertEqual((os.path.basename(command), args), ('TEGGTouch-mcp.exe', []))

    def test_skill_install_status_export(self):
        import zipfile
        from core import mcp_skills
        self.assertTrue(os.path.isfile(os.path.join(mcp_skills.source_dir(), 'SKILL.md')))
        self.assertEqual(mcp_skills.status('agents'), 'missing')
        self.assertEqual(mcp_skills.install('agents'), 'installed')
        installed = os.path.join(self.dir, '.agents', 'skills', 'teggtouch-setup', 'SKILL.md')
        text = open(installed, encoding='utf-8').read()
        self.assertTrue(text.startswith('---\nname: teggtouch-setup\n'))
        with open(installed, 'a', encoding='utf-8') as f:
            f.write('old')
        self.assertEqual(mcp_skills.status('agents'), 'outdated')
        self.assertEqual(mcp_skills.uninstall('agents'), 'missing')
        out = mcp_skills.export_zip(os.path.join(self.dir, 'skill.zip'))
        self.assertEqual(zipfile.ZipFile(out).namelist(), ['teggtouch-setup/SKILL.md'])


    def test_self_install_prompt_and_notes(self):
        from core import mcp_setup
        with patch.object(config, 'HOTKEYS_FILE', os.path.join(self.dir, 'settings', 'hotkeys.json')):
            text = mcp_setup.prompt(zh=True)
            path = mcp_setup.doc_path()
            self.assertIn(path, text)
            doc = open(path, encoding='utf-8').read()
        for needle in ('teggtouch', 'mcpServers', 'get_status', 'teggtouch-setup', 'cordis.patch.yml',
                       '[mcp_servers.teggtouch]', '先告诉用户', '.bak'):
            self.assertIn(needle, doc)


class StdioTests(unittest.TestCase):
    """Real `main.py --mcp` processes, console and windowed (pythonw = what the packaged exe is)."""

    def run_server(self, exe):
        lines = [{'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {'protocolVersion': '2025-06-18', 'capabilities': {}}},
                 {'jsonrpc': '2.0', 'method': 'notifications/initialized'},
                 {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list'},
                 {'jsonrpc': '2.0', 'id': 3, 'method': 'tools/call', 'params': {'name': 'action_syntax', 'arguments': {}}}]
        data = ''.join(json.dumps(m) + '\n' for m in lines).encode()
        done = subprocess.run([exe, os.path.join(ROOT, 'main.py'), '--mcp'], input=data, capture_output=True, timeout=60, cwd=ROOT)
        replies = [json.loads(line) for line in done.stdout.decode('utf-8').splitlines() if line.strip()]
        self.assertEqual([r['id'] for r in replies], [1, 2, 3], done.stderr.decode('utf-8', 'replace')[-500:])
        self.assertIn('gp:A', replies[2]['result']['content'][0]['text'])

    def test_console_python(self):
        self.run_server(sys.executable)

    @unittest.skipUnless(os.path.exists(os.path.join(os.path.dirname(sys.executable), 'pythonw.exe')), 'no pythonw')
    def test_windowed_python(self):
        self.run_server(os.path.join(os.path.dirname(sys.executable), 'pythonw.exe'))


if __name__ == '__main__':
    unittest.main()
