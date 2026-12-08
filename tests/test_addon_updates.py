"""0.6.2: add-on updates on the same terms as app updates (core/addon_updates.py, views/addon_update_dialog.py).
Minimum add-on version per app, which add-ons are offered, the daily check, the 'after restart' flag of
「一键更新」, one download per add-on, the 组件更新 window flow, and voice telling the player why it is off."""

import json
import os
import shutil
import tempfile
import time
import unittest
import zipfile
from unittest.mock import patch

from PyQt6.QtWidgets import QApplication

from core import addon_updates, addons

app = QApplication.instance() or QApplication([])


def voice_zip(path, version):
    info = {'id': 'voice-model', 'version': version, 'addonApi': 1, 'python': addons.PYTHON_TAG,
            'module': 'voice_v2', 'site': 'site', 'model': 'models/m.onnx'}
    with zipfile.ZipFile(path, 'w') as z:
        z.writestr('addon.json', json.dumps(info))
        z.writestr('site/voice_v2/__init__.py', 'ADDON_API = 1\n')
        z.writestr('models/m.onnx', version.encode())
    return path


def release(addon_id, version, min_app='', notes=''):
    return addons.AddonRelease(addon_id, version, addons.package_url(addon_id, version), 1000, 'a' * 64, min_app, notes)


def wait_for(cond, timeout=10.0):
    end = time.time() + timeout
    while time.time() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.01)
    return False


class AddonTemp(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self._patches = [patch.object(addons, '_app_dir', lambda: self.tmp),
                         patch.object(addons, '_dev_dir', lambda addon_id: None),
                         patch.dict(os.environ, {'TEGG_ADDON_DIR_VOICE_MODEL': '', 'TEGG_ADDON_DIR_VOICE_MODEL_EN': '',
                                                 'TEGG_ADDON_DIR_VIDEO_ASSIST': ''}),
                         patch.object(addon_updates, '_CHECK_FILE', os.path.join(self.tmp, 'last_addon_check.json')),
                         patch.object(addon_updates, '_AFTER_RESTART_FILE', os.path.join(self.tmp, 'after_restart.json')),
                         patch('core.mcp_skills.version', lambda: '1.1.0')]
        for p in self._patches:
            p.start()

    def tearDown(self):
        for p in reversed(self._patches):
            p.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def install_voice(self, version):
        addons.install_archive('voice-model', voice_zip(os.path.join(self.tmp, f'v{version}.zip'), version))


class MinimumVersionTests(AddonTemp):
    def test_voice_model_below_minimum(self):
        self.assertEqual(addons.REGISTRY['voice-model']['min_version'], '1.0.3')
        self.assertFalse(addons.below_minimum('voice-model'))            # not installed
        self.install_voice('1.0.2')
        self.assertTrue(addons.below_minimum('voice-model'))
        self.assertEqual(addon_updates.required_ids(), ['voice-model'])
        self.install_voice('1.0.3')
        self.assertFalse(addons.below_minimum('voice-model'))
        self.assertEqual(addon_updates.required_ids(), [])

    def test_development_copy_never_counts(self):
        self.install_voice('1.0.0')
        with patch.object(addons, 'is_dev', lambda addon_id: True):
            self.assertFalse(addons.below_minimum('voice-model'))
            self.assertIsNone(addon_updates.installed_version('voice-model'))

    def test_staged_update_is_not_required_again(self):
        self.install_voice('1.0.2')
        with patch.dict(addons._loaded, {'voice-model': object()}):
            addons.install_archive('voice-model', voice_zip(os.path.join(self.tmp, 'n.zip'), '1.0.3'))
        self.assertEqual(addon_updates.required_ids(), [])                 # waiting for the restart


class FolderPermissionTests(AddonTemp):
    @unittest.skipUnless(os.name == 'nt', 'Windows ACLs')
    def test_installed_add_on_inherits_the_install_folder_permissions(self):
        """tempfile.mkdtemp (Python 3.13+) gives an owner-only ACL; installed by the elevated app, the player's
        normal processes could not read or delete the add-on. Installed / staged folders must inherit."""
        import secrets
        import subprocess
        root = os.path.join(tempfile.gettempdir(), 'tegg-acl-' + secrets.token_hex(4))
        os.mkdir(root)                           # a plain folder: the test root itself must not be owner-only
        self.addCleanup(shutil.rmtree, root, True)
        p = patch.object(addons, '_app_dir', lambda: root)
        p.start()
        self.addCleanup(p.stop)
        self.install_voice('1.0.2')
        with patch.dict(addons._loaded, {'voice-model': object()}):
            addons.install_archive('voice-model', voice_zip(os.path.join(self.tmp, 'st.zip'), '1.0.3'))
        for path in (addons.install_dir('voice-model'), addons.update_dir('voice-model')):
            acl = subprocess.run(['icacls', path], capture_output=True, text=True, encoding='mbcs').stdout
            self.assertNotIn('OWNER RIGHTS', acl, acl)
            self.assertIn('(I)', acl, acl)                                # inherited entries


class CheckTests(AddonTemp):
    def fetch(self, table):
        def f(addon_id):
            value = table.get(addon_id)
            if isinstance(value, Exception):
                raise value
            if value is None:
                raise addons.AddonError('HTTP Error 404')
            return value
        return f

    def test_newer_installed_add_ons_only(self):
        self.install_voice('1.0.2')
        pending = addon_updates.check(self.fetch({'voice-model': release('voice-model', '1.0.3', notes='fix'),
                                                  'teggtouch-skill': release('teggtouch-skill', '1.1.0')}))
        self.assertEqual([(p.addon_id, p.installed, p.release.version, p.required) for p in pending],
                         [('voice-model', '1.0.2', '1.0.3', True)])

    def test_up_to_date_too_new_for_the_app_or_staged_are_left_out(self):
        self.install_voice('1.0.3')
        self.assertEqual(addon_updates.check(self.fetch({'voice-model': release('voice-model', '1.0.3')})), [])
        self.assertEqual(addon_updates.check(self.fetch({'voice-model': release('voice-model', '1.0.4', min_app='99.0.0')})), [])
        with patch.dict(addons._loaded, {'voice-model': object()}):
            addons.install_archive('voice-model', voice_zip(os.path.join(self.tmp, 's.zip'), '1.0.4'))
        self.assertEqual(addon_updates.check(self.fetch({'voice-model': release('voice-model', '1.0.5')})), [])

    def test_one_server_error_does_not_hide_the_others(self):
        self.install_voice('1.0.2')
        pending = addon_updates.check(self.fetch({'voice-model': release('voice-model', '1.0.3'),
                                                  'teggtouch-skill': OSError('timeout')}))
        self.assertEqual([p.addon_id for p in pending], ['voice-model'])

    def test_skill_counts_as_installed(self):
        pending = addon_updates.check(self.fetch({'teggtouch-skill': release('teggtouch-skill', '1.2.0')}))
        self.assertEqual([(p.addon_id, p.installed) for p in pending], [('teggtouch-skill', '1.1.0')])


class ScheduleTests(AddonTemp):
    def test_daily_check(self):
        self.assertTrue(addon_updates.should_check())
        addon_updates.save_check(now=1000.0)
        self.assertFalse(addon_updates.should_check(now=1000.0 + 3600))
        self.assertTrue(addon_updates.should_check(now=1000.0 + 25 * 3600))

    def test_after_restart_flag_is_taken_once(self):
        self.assertFalse(addon_updates.take_after_restart())
        addon_updates.request_after_restart()
        self.assertTrue(addon_updates.take_after_restart())
        self.assertFalse(addon_updates.take_after_restart())
        addon_updates.request_after_restart()
        addon_updates.cancel_after_restart()                              # the app download failed
        self.assertFalse(addon_updates.take_after_restart())

    def test_one_download_per_add_on(self):
        self.assertTrue(addon_updates.claim('voice-model'))
        self.assertFalse(addon_updates.claim('voice-model'))
        self.assertTrue(addon_updates.busy('voice-model'))
        self.assertTrue(addon_updates.claim('video-assist'))
        addon_updates.release('voice-model')
        addon_updates.release('video-assist')
        self.assertTrue(addon_updates.claim('voice-model'))
        addon_updates.release('voice-model')

    def test_update_one_refreshes_the_skill_in_ai_apps(self):
        with patch.object(addons, 'install', return_value={'version': '1.2.0', 'staged': False}) as inst, \
                patch('core.mcp_skills.refresh_installed', return_value=['Claude Code']) as sync:
            result = addon_updates.update_one('teggtouch-skill')
        inst.assert_called_once()
        sync.assert_called_once()
        self.assertEqual(result['synced'], ['Claude Code'])


class DialogTests(AddonTemp):
    def pending(self, *ids):
        return [addon_updates.Pending(a, '1.0.0', release(a, '1.0.1', notes='notes'), a == 'voice-model') for a in ids]

    def run_dialog(self, results):
        from views.addon_update_dialog import AddonUpdateDialog

        def fake_update(addon_id, progress=None, cancelled=None):
            progress('download', 500, 1000)
            value = results[addon_id]
            if isinstance(value, Exception):
                raise value
            return value
        with patch.object(addon_updates, 'update_one', side_effect=fake_update):
            dlg = AddonUpdateDialog(self.pending(*results), auto_start=True)
            self.assertTrue(wait_for(lambda: dlg._finished))
        return dlg

    def test_update_all_in_order(self):
        dlg = self.run_dialog({'voice-model': {'staged': False}, 'video-assist': {'staged': False}})
        self.assertEqual([r.state.text() for r in dlg._rows.values()], ['已更新', '已更新'] if '已更新' in
                         dlg._rows['voice-model'].state.text() else ['Updated', 'Updated'])
        self.assertIn(dlg._main_btn.text(), ('完成', 'Done'))
        self.assertFalse(addon_updates.busy('voice-model'))
        dlg.close()

    def test_in_use_offers_restart_and_failure_does_not_stop_the_rest(self):
        dlg = self.run_dialog({'voice-model': addons.AddonError('download failed'), 'video-assist': {'staged': True}})
        self.assertEqual(dlg._failed, ['voice-model'])
        self.assertTrue(dlg._staged)
        self.assertIn(dlg._main_btn.text(), ('重新下载', 'Download again'))     # retry the failed one
        self.assertIn(dlg._later_btn.text(), ('立即重启', 'Restart Now'))      # or restart for the staged one
        restarted = []
        dlg._on_restart = lambda: restarted.append(True)
        dlg._later_btn.click()
        self.assertEqual(restarted, [True])

    def test_busy_add_on_is_skipped(self):
        addon_updates.claim('voice-model')
        try:
            dlg = self.run_dialog({'voice-model': {'staged': False}})
            self.assertIn(dlg._rows['voice-model'].state.text(), ('正在别处更新', 'Already updating elsewhere'))
        finally:
            addon_updates.release('voice-model')
        dlg.close()

    def test_closing_while_running_only_hides(self):
        from views.addon_update_dialog import AddonUpdateDialog
        dlg = AddonUpdateDialog(self.pending('voice-model'))
        dlg._running = True
        dlg.show()
        dlg.close()
        self.assertFalse(dlg.isVisible())
        dlg._running = False
        dlg.close()


class CancelTests(AddonTemp):
    """A slow download (e.g. through a VPN) can be cancelled and started again."""

    def test_download_stops_at_once_and_drops_the_part_file(self):
        import io
        rel = addons.AddonRelease('voice-model', '1.0.3', addons.package_url('voice-model', '1.0.3'), 10 * 1024 * 1024, 'a' * 64)
        reads = []

        class Slow(io.RawIOBase):
            headers = {}

            def read1(self, n):                  # a slow line: a few KB at a time
                reads.append(n)
                return b'x' * 4096

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False
        dest = os.path.join(self.tmp, 'v.zip')
        stop = []
        with self.assertRaises(addons.AddonError) as ctx:
            addons.download(rel, dest, progress=lambda done, total: stop.append(1) if done >= 3 * 4096 else None,
                            cancelled=lambda: bool(stop), opener=lambda url: Slow())
        self.assertIn('cancelled', str(ctx.exception))
        self.assertEqual(len(reads), 3)                                  # stopped right after the request
        self.assertFalse(os.path.exists(dest + '.part'))

    def test_request_cancel_reaches_the_download(self):
        seen = []

        def fake_install(addon_id, progress=None, cancelled=None):
            seen.append(cancelled())
            addon_updates.request_cancel(addon_id)
            seen.append(cancelled())
            raise addons.AddonError('cancelled')
        addon_updates.claim('voice-model')
        try:
            with patch.object(addons, 'install', side_effect=fake_install), self.assertRaises(addons.AddonError):
                addon_updates.update_one('voice-model')
        finally:
            addon_updates.release('voice-model')
        self.assertEqual(seen, [False, True])
        self.assertFalse(addon_updates.cancel_requested('voice-model'))   # cleared with the claim

    def test_window_cancel_then_download_again(self):
        from views.addon_update_dialog import AddonUpdateDialog
        attempts = {'n': 0}

        def fake_update(addon_id, progress=None, cancelled=None):
            attempts['n'] += 1
            if attempts['n'] == 1:                                        # first try: slow until cancelled
                while not cancelled():
                    progress('download', 1, 10)
                    time.sleep(0.01)
                raise addons.AddonError('cancelled')
            return {'staged': False}
        pending = [addon_updates.Pending('voice-model', '1.0.2', release('voice-model', '1.0.3'), True),
                   addon_updates.Pending('video-assist', '1.0.0', release('video-assist', '1.0.1'))]
        with patch.object(addon_updates, 'update_one', side_effect=fake_update):
            dlg = AddonUpdateDialog(pending, auto_start=True)
            self.assertTrue(wait_for(lambda: addon_updates.busy('voice-model')))
            self.assertTrue(dlg._cancel_btn.isVisibleTo(dlg))
            dlg._cancel_btn.click()
            self.assertTrue(wait_for(lambda: dlg._finished))
            self.assertEqual(sorted(dlg._retry), ['video-assist', 'voice-model'])   # running one + the skipped rest
            self.assertIn(dlg._main_btn.text(), ('重新下载', 'Download again'))
            self.assertFalse(dlg._cancel_btn.isVisibleTo(dlg))
            dlg._main_btn.click()                                         # start again
            self.assertTrue(wait_for(lambda: dlg._finished and not dlg._running))
        self.assertEqual(dlg._retry, [])
        self.assertIn(dlg._main_btn.text(), ('完成', 'Done'))
        self.assertIn(dlg._rows['voice-model'].state.text(), ('已更新', 'Updated'))
        dlg.close()


class ComponentsPageSyncTests(AddonTemp):
    """The 组件更新 window may be hidden while it works: 驱动和组件 shows its progress on the card."""

    def test_progress_registry(self):
        self.assertIsNone(addon_updates.progress('voice-model'))
        addon_updates.claim('voice-model')
        self.assertEqual(addon_updates.progress('voice-model'), (0, 0))
        addon_updates.set_progress('voice-model', 5, 10)
        self.assertEqual(addon_updates.progress('voice-model'), (5, 10))
        addon_updates.release('voice-model')
        self.assertIsNone(addon_updates.progress('voice-model'))
        addon_updates.set_progress('voice-model', 1, 2)                  # not claimed: ignored
        self.assertIsNone(addon_updates.progress('voice-model'))

    def test_card_follows_a_background_update(self):
        from PyQt6.QtCore import Qt
        from PyQt6.QtWidgets import QWidget
        from views.components_page import ComponentsPage
        with patch.object(ComponentsPage, 'check_latest', lambda self: None):
            page = ComponentsPage(QWidget())
            page.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
            page.show()
            addon_updates.claim('voice-model')
            try:
                addon_updates.set_progress('voice-model', 40 * 1048576, 90 * 1048576)
                page._sync_background()
                card = page._voice
                self.assertIn(card, page._bg)
                self.assertTrue(card.progress.isVisible())
                self.assertIn('40.0 / 90.0 MB', card.message.text())
                self.assertIn(page._all_btn.text(), ('查看更新进度', 'Show progress'))
                buttons = [card.buttons.itemAt(i).widget().text() for i in range(card.buttons.count())]
                self.assertTrue(any(b in ('查看更新窗口', 'Show update window') for b in buttons), buttons)
                self.assertTrue(any(b in ('取消', 'Cancel') for b in buttons), buttons)
                card.buttons.itemAt(1).widget().click()                   # cancel from the card
                self.assertTrue(addon_updates.cancel_requested('voice-model'))
                page.refresh()                                            # a refresh keeps the progress view
                self.assertIn('40.0 / 90.0 MB', card.message.text())
            finally:
                addon_updates.release('voice-model')
            page._sync_background()
            self.assertNotIn(card, page._bg)
            self.assertFalse(card.progress.isVisible())
            page.close()


class VoiceMessageTests(AddonTemp):
    def run_engine(self):
        from engine.voice2_engine import _Voice2Thread
        thread = _Voice2Thread([{'id': 'a', 'text': '跳', 'takes': []}], '', 'normal', None, False)
        errors = []
        thread.error_occurred.connect(errors.append)
        with patch('core.msvc_runtime.runtime_ok', lambda: True), patch.dict(addons._loaded, {}, clear=False):
            addons._loaded.pop('voice-model', None)
            thread.run()                          # synchronous; the fake module has no model -> load fails
        addons._loaded.pop('voice-model', None)
        import sys
        sys.modules.pop('voice_v2', None)         # the fake package must not leak into other tests
        sys.path[:] = [p for p in sys.path if not p.startswith(self.tmp)]
        return errors

    def test_old_module_is_still_tried_and_a_failure_says_update(self):
        self.install_voice('1.0.2')
        self.assertEqual(self.run_engine(), ['voice2.error_addon_old'])

    def test_current_module_failure_is_a_load_error(self):
        self.install_voice('1.0.3')
        errors = self.run_engine()
        self.assertEqual(len(errors), 1)
        self.assertTrue(errors[0].startswith('voice.error_model_load:'), errors)

    def test_error_texts_point_to_components(self):
        from views.voice2_dialogs import voice_error_text
        for key in ('voice2.error_addon_old', 'voice.error_model_load:Not found: "D:\\蛋挞\\bbpe.model"'):
            text = voice_error_text(key)
            self.assertTrue('驱动和组件' in text or 'Components' in text, text)
        self.assertIn('voice.error_whatever', voice_error_text('voice.error_whatever'))


if __name__ == '__main__':
    unittest.main()
