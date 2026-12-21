#!/usr/bin/env python3
"""Installer tests use isolated fake IDEs; never mutate the installed Studio."""
import hashlib
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest import mock
import zipfile

import setup_studio as setup


class SetupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name).resolve()
        self.app = self.base / 'Android Studio.app'
        resources = self.app / 'Contents/Resources'
        resources.mkdir(parents=True)
        (resources / 'product-info.json').write_text(json.dumps({
            'buildNumber': 'AI-262.1', 'dataDirectoryName': 'AndroidStudio2026.2'}))
        runtime = self.app / 'Contents/jbr/Contents/Home'
        runtime.mkdir(parents=True)
        (runtime / 'release').write_text('JAVA_VERSION="25.0.1"')
        self.plugins = self.base / 'plugins'
        self.disabled = self.base / 'disabled_plugins.txt'
        self.cache = self.base / 'cache'
        self.cache.mkdir()
        self.original_current_app = setup.current_app
        self.patches = [mock.patch.object(setup, 'CACHE', self.cache),
                        mock.patch.object(setup, 'current_app', return_value=self.app),
                        mock.patch.object(setup, 'plugin_config', return_value=(self.plugins, self.disabled)),
                        mock.patch.object(setup, 'studio_pids', return_value=[]),
                        mock.patch.object(setup.debugger, 'studio_installation', return_value={
                            'present': True, 'path': str(self.app), 'plugin': {'installed': False}})]
        for patch in self.patches:
            patch.start()
        self.addCleanup(self.temp.cleanup)
        for patch in self.patches:
            self.addCleanup(patch.stop)

    def fake_zip(self, name='plugin.zip', ident=setup.PLUGIN_ID, version='5.5.2', unsafe=None):
        jar = self.base / 'metadata.jar'
        with zipfile.ZipFile(jar, 'w') as archive:
            archive.writestr('META-INF/plugin.xml', f'<idea-plugin><id>{ident}</id><version>{version}</version><idea-version since-build="252"/></idea-plugin>')
        target = self.base / name
        with zipfile.ZipFile(target, 'w') as archive:
            if unsafe:
                archive.writestr(unsafe, 'bad')
            else:
                archive.writestr(f'{setup.PLUGIN_ROOT}/lib/{setup.PLUGIN_ROOT}-5.5.2.jar', jar.read_bytes())
        return target

    def plugin_plan(self, original=False, official=False):
        archive = Path('/tmp/android-debugger-official-plugin-5.5.2.zip') if official else self.fake_zip()
        if official and not archive.is_file():
            self.skipTest('Official archive is not cached; pass --official-zip by caching the documented fixed URL')
        if official:
            self.assertEqual(setup.sha(archive), setup.PLUGIN_SHA)
        checksum = setup.sha(archive)
        patch = mock.patch.object(setup, 'PLUGIN_SHA', checksum)
        patch.start()
        self.addCleanup(patch.stop)
        if original:
            old = self.plugins / setup.PLUGIN_ROOT
            old.mkdir(parents=True)
            (old / 'old.txt').write_text('retain original')
        def download(url, expected, destination, limit):
            shutil.copy2(archive, destination)
        with mock.patch.object(setup, 'checked_download', side_effect=download):
            return setup.make_plan('plugin-install')

    def apply(self, plan):
        return setup.apply_plan(plan['plan'], plan['approvalDigest'])

    def test_official_install_readback_rollback(self):
        plan = self.plugin_plan(official=True)
        result = self.apply(plan)
        self.assertEqual(result['status'], 'installed')
        setup.verify_plugin(self.plugins / setup.PLUGIN_ROOT)
        result = setup.rollback(result['transaction'], plan['approvalDigest'])
        self.assertEqual(result['status'], 'rolled_back')
        self.assertFalse((self.plugins / setup.PLUGIN_ROOT).exists())

    def test_replace_original_and_backup_not_scanned(self):
        plan = self.plugin_plan(original=True)
        result = self.apply(plan)
        transaction = json.loads(Path(result['transaction']).read_text())
        self.assertTrue((Path(transaction['backup']) / 'old.txt').exists())
        self.assertEqual(len(list(self.plugins.glob('*debugger*/lib/*.jar'))), 1)
        setup.rollback(result['transaction'], plan['approvalDigest'])
        self.assertEqual((self.plugins / setup.PLUGIN_ROOT / 'old.txt').read_text(), 'retain original')

    def test_approval_missing_or_wrong(self):
        plan = self.plugin_plan()
        for value in ('', 'bad'):
            with self.assertRaisesRegex(RuntimeError, 'Approval digest'):
                setup.apply_plan(plan['plan'], value)
        self.assertFalse(self.plugins.exists())

    def test_plan_tampering(self):
        plan = self.plugin_plan()
        contents = json.loads(Path(plan['plan']).read_text())
        contents['closeStudio'] = True
        setup.write_json(plan['plan'], contents)
        with self.assertRaisesRegex(RuntimeError, 'Approval digest'):
            self.apply(plan)

    def test_expired_plan(self):
        plan = self.plugin_plan()
        with mock.patch.object(setup.time, 'time', return_value=plan['details']['expiresAt'] + 1):
            with self.assertRaisesRegex(RuntimeError, 'expired'):
                self.apply(plan)

    def test_studio_drift(self):
        plan = self.plugin_plan()
        (self.app / 'Contents/Resources/product-info.json').write_text('{}')
        with self.assertRaisesRegex(RuntimeError, 'Studio changed'):
            self.apply(plan)

    def test_target_drift(self):
        plan = self.plugin_plan(original=True)
        (self.plugins / setup.PLUGIN_ROOT / 'old.txt').write_text('changed')
        with self.assertRaisesRegex(RuntimeError, 'Target changed'):
            self.apply(plan)

    def test_stage_drift(self):
        plan = self.plugin_plan()
        (Path(plan['details']['staged']) / 'unexpected').write_text('bad')
        with self.assertRaisesRegex(RuntimeError, 'Staged content'):
            self.apply(plan)

    def test_archive_hash_drift(self):
        plan = self.plugin_plan()
        (Path(plan['plan']).parent / 'plugin.zip').write_text('corrupt')
        with self.assertRaisesRegex(RuntimeError, 'provenance/hash'):
            self.apply(plan)

    def test_zip_traversal(self):
        for name in ('../escape', '/absolute', setup.PLUGIN_ROOT + '/../../escape', 'wrong/lib/a.jar', setup.PLUGIN_ROOT + '\\escape'):
            with self.assertRaisesRegex(RuntimeError, 'Unsafe plugin'):
                setup.extract_plugin(self.fake_zip(unsafe=name), self.base / 'out')
        self.assertFalse((self.base / 'escape').exists())

    def test_zip_symlink(self):
        archive = self.base / 'symlink.zip'
        with zipfile.ZipFile(archive, 'w') as bundle:
            entry = zipfile.ZipInfo(setup.PLUGIN_ROOT + '/link')
            entry.create_system = 3
            entry.external_attr = 0o120777 << 16
            bundle.writestr(entry, '/tmp')
        with self.assertRaisesRegex(RuntimeError, 'Unsafe plugin'):
            setup.extract_plugin(archive, self.base / 'out')

    def test_wrong_plugin_or_version(self):
        for ident, version in (('wrong', '5.5.2'), (setup.PLUGIN_ID, '4.0')):
            with self.assertRaisesRegex(RuntimeError, 'identity/version'):
                setup.extract_plugin(self.fake_zip(ident=ident, version=version), self.base / 'out')

    def test_copy_failure_restores_original(self):
        plan = self.plugin_plan(original=True)
        with mock.patch.object(setup, 'copy_content', side_effect=OSError('injected copy failure')):
            with self.assertRaisesRegex(OSError, 'injected'):
                self.apply(plan)
        self.assertEqual((self.plugins / setup.PLUGIN_ROOT / 'old.txt').read_text(), 'retain original')

    def test_post_install_failure_restores_original(self):
        plan = self.plugin_plan(original=True)
        verify = setup.verify_plugin
        def injected(root):
            if Path(root) == self.plugins / setup.PLUGIN_ROOT:
                raise RuntimeError('injected verification failure')
            return verify(root)
        with mock.patch.object(setup, 'verify_plugin', side_effect=injected):
            with self.assertRaisesRegex(RuntimeError, 'injected'):
                self.apply(plan)
        self.assertEqual((self.plugins / setup.PLUGIN_ROOT / 'old.txt').read_text(), 'retain original')

    def test_running_studio_requires_permission(self):
        plan = self.plugin_plan()
        with mock.patch.object(setup, 'studio_pids', return_value=[12345]):
            with self.assertRaisesRegex(RuntimeError, 'Studio is running'):
                self.apply(plan)
        self.assertFalse(self.plugins.exists())

    def test_close_timeout_no_forced_kill(self):
        with mock.patch.object(setup, 'studio_pids', return_value=[12345]), \
                mock.patch.object(setup.os, 'kill') as kill, \
                mock.patch.object(setup.time, 'monotonic', side_effect=[0, 31]):
            with self.assertRaisesRegex(RuntimeError, 'did not close'):
                setup.stop_studio(self.app, True)
            kill.assert_called_once_with(12345, setup.signal.SIGTERM)

    def test_rollback_rejects_later_changes(self):
        plan = self.plugin_plan()
        result = self.apply(plan)
        (self.plugins / setup.PLUGIN_ROOT / 'later').write_text('user change')
        with self.assertRaisesRegex(RuntimeError, 'changed'):
            setup.rollback(result['transaction'], plan['approvalDigest'])

    def test_backup_corruption_preserves_installed(self):
        plan = self.plugin_plan(original=True)
        result = self.apply(plan)
        journal = json.loads(Path(result['transaction']).read_text())
        (Path(journal['backup']) / 'old.txt').write_text('corrupt')
        with self.assertRaisesRegex(RuntimeError, 'Backup changed'):
            setup.rollback(result['transaction'], plan['approvalDigest'])
        setup.verify_plugin(self.plugins / setup.PLUGIN_ROOT)

    def test_noop_upgrade_does_not_download_or_close(self):
        with mock.patch.object(setup, 'studio_artifact') as download, mock.patch.object(setup, 'stop_studio') as stop:
            plan = setup.make_plan('studio-upgrade')
            self.assertEqual(self.apply(plan)['status'], 'noop')
            download.assert_not_called()
            stop.assert_not_called()

    def test_enable_only_removes_our_id_and_rolls_back(self):
        self.disabled.write_text('other.plugin\n' + setup.PLUGIN_ID + '\n')
        with mock.patch.object(setup.debugger, 'studio_installation', return_value={'plugin': {'installed': True}}):
            plan = setup.make_plan('plugin-enable')
        result = self.apply(plan)
        self.assertEqual(self.disabled.read_text(), 'other.plugin\n')
        setup.rollback(result['transaction'], plan['approvalDigest'])
        self.assertIn(setup.PLUGIN_ID, self.disabled.read_text())

    def test_lock_exclusion(self):
        with setup.locked():
            with self.assertRaisesRegex(RuntimeError, 'Another setup'):
                with setup.locked():
                    pass

    def test_download_hash_failure(self):
        class Response:
            def __enter__(self):
                return self
            def __exit__(self, *args):
                pass
            def read(self, size):
                if getattr(self, 'done', False):
                    return b''
                self.done = True
                return b'corrupt'
        opener = mock.Mock()
        opener.open.return_value = Response()
        target = self.base / 'download.zip'
        with mock.patch.object(setup.urllib.request, 'build_opener', return_value=opener):
            with self.assertRaisesRegex(RuntimeError, 'SHA-256 mismatch'):
                setup.checked_download(setup.PLUGIN_URL, '0' * 64, target, 1024)
        self.assertFalse(target.exists())
        self.assertFalse(target.with_suffix('.partial').exists())

    def test_no_studio_refuses_install(self):
        with mock.patch.object(setup.debugger, 'studio_installation', return_value={'present': False}):
            with self.assertRaisesRegex(RuntimeError, 'No Studio detected'):
                self.original_current_app()

    def test_google_signature_required(self):
        with mock.patch.object(setup, 'run', side_effect=['', 'TeamIdentifier=OTHER']):
            with self.assertRaisesRegex(RuntimeError, 'Google team'):
                setup.verify_app(self.app)

    def test_start_with_existing_project(self):
        project = self.base / 'workspace'
        (project / '.idea').mkdir(parents=True)
        plan = setup.make_plan('studio-start', project=str(project))
        with mock.patch.object(setup, 'run') as run:
            self.assertEqual(self.apply(plan)['status'], 'start_requested')
            run.assert_called_once_with(['/usr/bin/open', '-a', str(self.app), str(project)])

    def test_start_rejects_unrecognized_project(self):
        with self.assertRaisesRegex(RuntimeError, 'existing directory'):
            setup.make_plan('studio-start', project=str(self.base))

    def test_project_requires_launch_action(self):
        with self.assertRaisesRegex(RuntimeError, 'requires studio-start'):
            setup.make_plan('plugin-install', project=str(self.base))

    def test_studio_upgrade_and_rollback_simulated_artifact(self):
        info_file = self.app / 'Contents/Resources/product-info.json'
        original = info_file.read_text()
        info_file.write_text(original.replace('262.1', '251.1'))
        def artifact(directory):
            staged = directory / 'Android Studio.app'
            shutil.copytree(self.app, staged)
            (staged / 'Contents/Resources/product-info.json').write_text(original)
            dmg = directory / 'studio.dmg'
            dmg.write_bytes(b'simulated signed installer')
            return staged, {'url': 'https://dl.google.com/android/studio/install/test.dmg',
                            'sha256': setup.sha(dmg), 'version': 'test', 'info': setup.app_info(staged)}
        with mock.patch.object(setup, 'studio_artifact', side_effect=artifact), \
                mock.patch.object(setup, 'verify_app', side_effect=setup.app_info):
            plan = setup.make_plan('studio-upgrade')
            result = self.apply(plan)
            self.assertEqual(setup.app_info(self.app)['platform'], 262)
            setup.rollback(result['transaction'], plan['approvalDigest'])
            self.assertEqual(setup.app_info(self.app)['platform'], 251)


if __name__ == '__main__':
    unittest.main(verbosity=2)
