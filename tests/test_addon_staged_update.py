"""Updating an add-on that is in use (its DLLs cannot be unloaded): the new version is downloaded and
verified now, put in place at the next start (addons.apply_staged, before anything loads it), and
驱动和组件 offers 「立即重启」 instead of asking the user to guess. 语音映射 measures phrase lengths in
pure Python, so opening it never loads (and locks) the voice model pack."""

import json
import math
import os
import random
import shutil
import struct
import sys
import tempfile
import unittest
import wave
import zipfile
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PyQt6.QtWidgets import QApplication

from core import addons

app = QApplication.instance() or QApplication([])


def voice_zip(path, version):
    info = {'id': 'voice-model', 'version': version, 'addonApi': 1, 'python': addons.PYTHON_TAG,
            'module': 'voice_v2', 'site': 'site', 'model': 'models/m.onnx'}
    with zipfile.ZipFile(path, 'w') as z:
        z.writestr('addon.json', json.dumps(info))
        z.writestr('site/voice_v2/__init__.py', 'ADDON_API = 1\n')
        z.writestr('models/m.onnx', version.encode())
    return path


class AddonTemp(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self._patches = [patch.object(addons, '_app_dir', lambda: self.tmp),
                         patch.object(addons, '_dev_dir', lambda addon_id: None),
                         patch.dict(os.environ, {'TEGG_ADDON_DIR_VOICE_MODEL': ''})]
        for p in self._patches:
            p.start()

    def tearDown(self):
        for p in reversed(self._patches):
            p.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def model_text(self):
        with open(addons.model_path('voice-model'), encoding='utf-8') as f:
            return f.read()


class StagedUpdateTests(AddonTemp):
    def test_update_in_use_waits_for_restart(self):
        addons.install_archive('voice-model', voice_zip(os.path.join(self.tmp, 'a.zip'), '1.0.0'))
        new = voice_zip(os.path.join(self.tmp, 'b.zip'), '1.0.2')
        with patch.dict(addons._loaded, {'voice-model': object()}):          # used in this run
            path = addons.install_archive('voice-model', new)
        self.assertEqual(path, addons.update_dir('voice-model'))
        self.assertEqual(addons.installed_version('voice-model'), '1.0.0')      # still the loaded one
        self.assertEqual(addons.staged_version('voice-model'), '1.0.2')
        addons.cleanup_pending()                                                 # never drops the update
        self.assertEqual(addons.staged_version('voice-model'), '1.0.2')
        self.assertEqual(addons.apply_staged(addons.addons_root()), [('voice-model', '1.0.2')])   # next start
        self.assertEqual(addons.installed_version('voice-model'), '1.0.2')
        self.assertEqual(self.model_text(), '1.0.2')
        self.assertIsNone(addons.staged_version('voice-model'))
        self.assertEqual(addons.apply_staged(addons.addons_root()), [])

    def test_not_in_use_installs_now_and_drops_an_older_staged_copy(self):
        addons.install_archive('voice-model', voice_zip(os.path.join(self.tmp, 'a.zip'), '1.0.0'))
        with patch.dict(addons._loaded, {'voice-model': object()}):
            addons.install_archive('voice-model', voice_zip(os.path.join(self.tmp, 'b.zip'), '1.0.1'))
        addons.install_archive('voice-model', voice_zip(os.path.join(self.tmp, 'c.zip'), '1.0.2'))
        self.assertEqual(addons.installed_version('voice-model'), '1.0.2')
        self.assertIsNone(addons.staged_version('voice-model'))                # 1.0.1 must not win later

    def test_uninstall_and_incompatible_updates(self):
        addons.install_archive('voice-model', voice_zip(os.path.join(self.tmp, 'a.zip'), '1.0.0'))
        with patch.dict(addons._loaded, {'voice-model': object()}):
            addons.install_archive('voice-model', voice_zip(os.path.join(self.tmp, 'b.zip'), '1.0.2'))
            self.assertEqual(addons.uninstall('voice-model'), 'pending')
        self.assertIsNone(addons.staged_version('voice-model'))                # uninstall wins
        os.makedirs(addons.update_dir('voice-model'))
        with open(os.path.join(addons.update_dir('voice-model'), 'addon.json'), 'w', encoding='utf-8') as f:
            json.dump({'id': 'voice-model', 'version': '9.0.0', 'addonApi': 1, 'python': 'cp27',
                       'module': 'voice_v2', 'site': 'site', 'model': 'models/m.onnx'}, f)
        result = addons.apply_staged(addons.addons_root())
        self.assertEqual(result, [('voice-model', 'incompatible, dropped')])
        self.assertFalse(os.path.isdir(addons.update_dir('voice-model')))

    def test_install_reports_staged(self):
        addons.install_archive('voice-model', voice_zip(os.path.join(self.tmp, 'a.zip'), '1.0.0'))
        release = SimpleNamespace(version='1.0.2', size=1, min_app='0.0.1')
        fake_download = lambda rel, dest, *a, **k: voice_zip(dest, '1.0.2')       # noqa: E731
        with patch.object(addons, 'fetch_release', return_value=release), \
                patch.object(addons, 'app_too_old', return_value=False), \
                patch.object(addons, 'download', fake_download), \
                patch.dict(addons._loaded, {'voice-model': object()}):
            self.assertTrue(addons.install('voice-model')['staged'])


class ComponentsPageTests(AddonTemp):
    def test_staged_card_offers_restart_now(self):
        from views.components_page import ComponentsPage
        addons.install_archive('voice-model', voice_zip(os.path.join(self.tmp, 'a.zip'), '1.0.0'))
        with patch.dict(addons._loaded, {'voice-model': object()}):
            addons.install_archive('voice-model', voice_zip(os.path.join(self.tmp, 'b.zip'), '1.0.2'))
        page = ComponentsPage(None)
        page._latest['voice-model'] = '1.0.2'
        page._busy.discard(page._voice)
        page._refresh_addon(page._voice, 'voice-model')
        card = page._voice
        labels = [card.buttons.itemAt(i).widget().text() for i in range(card.buttons.count())
                  if card.buttons.itemAt(i).widget() is not None]
        self.assertIn(card.chip.text(), ('待重启', 'Restart needed'))
        self.assertTrue(any(t in ('立即重启', 'Restart Now') for t in labels))
        self.assertIn('1.0.2', card.version.text())
        page.host = SimpleNamespace(restart_requested=Mock())
        page._restart_now()
        page.host.restart_requested.emit.assert_called_once()
        page.deleteLater()


def write_wav(path, samples):
    with wave.open(path, 'wb') as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(struct.pack(f'<{len(samples)}h', *samples))


def tone(seconds, amp, freq=220):
    return [int(amp * math.sin(2 * math.pi * freq * i / 16000)) for i in range(int(seconds * 16000))]


class SpeechSecondsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_matches_the_model_pack(self):
        """Same lengths as addon_src/voice_v2 (numpy) on noise + one or two words."""
        try:
            import numpy as np
        except ImportError:
            self.skipTest('numpy not installed')
        from core import voice_library as vl
        src = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'addon_src', 'voice_v2')
        if not os.path.isdir(src):
            self.skipTest('the closed-source voice_v2 is not in this tree (GitHub edition)')
        sys.path.insert(0, src)
        try:
            import segmenter
        finally:
            sys.path.remove(src)
        rng = random.Random(3)

        def reference(x):                       # library.speech_seconds without importing the whole pack
            s = segmenter.EnergySeg()
            y = np.concatenate([np.zeros(16000, np.float32), x, np.zeros(int(0.8 * 16000), np.float32)])
            y = y + np.random.default_rng(0).normal(0, 3e-4, len(y)).astype(np.float32)
            for i in range(0, len(y), 1600):
                s.accept(y[i:i + 1600])
            return max((b - a for a, b, _ in s.pop()), default=0.0)

        clips = {
            'one word': [rng.randint(-30, 30) for _ in range(4000)] + tone(0.42, 9000) + [0] * 6000,
            'two words': tone(0.3, 8000) + [0] * 4000 + tone(0.7, 6000, 330) + [0] * 3000,
            'quiet room': [rng.randint(-200, 200) for _ in range(16000)],
        }
        for name, samples in clips.items():
            path = os.path.join(self.tmp, name + '.wav')
            write_wav(path, samples)
            ref = reference(np.array(samples, np.float32) / 32768)
            self.assertAlmostEqual(vl.speech_seconds(path), ref, delta=0.011, msg=name)
        self.assertEqual(vl.speech_seconds(os.path.join(self.tmp, 'missing.wav')), 0.0)


class MappingDoesNotLoadThePackTests(unittest.TestCase):
    def test_long_sound_info_without_loading(self):
        from core import voice_library as vl
        from core.i18n import load_locale
        from views.voice2_mapping_dialog import Voice2MappingDialog
        load_locale('zh-CN')
        tmp = tempfile.mkdtemp()
        try:
            with patch.object(vl, '_settings_dir', lambda: tmp), \
                    patch.object(addons, 'load', side_effect=AssertionError('model pack loaded')):
                lib = vl.load()
                vl.set_ambient(lib, b'\x00\x00' * 16000)
                e = vl.new_entry('跳')
                lib['entries'].append(e)
                pcm = struct.pack(f'<{16000}h', *([0] * 4000 + tone(0.5, 9000) + [0] * 4000))
                for _ in range(vl.TAKES):
                    vl.add_take(lib, e['id'], pcm)
                vl.save(lib)
                cfg = {'voice2_bindings': {e['id']: {'keys': 'space', 'action': 'auto'}}}
                d = Voice2MappingDialog(cfg, {'A': cfg})
                d._cmd_list.setCurrentRow(0)
                text = d._long_info_text(d._commands[0])
                self.assertIn('秒', text)
                self.assertIn('0.5', text)
                d.close()
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == '__main__':
    unittest.main()
