import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
import deploy


class Deployment(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.root = self.base / 'isolated game'
        self.root.mkdir()
        self.build = self.base / 'build'
        self.build.mkdir()
        self.dll = self.build / 'Mod.dll'
        self.dll.write_bytes(b'first')
        self.manifest = self.build / 'Mod.json'
        self.manifest.write_bytes(b'{}')
        self.live = self.root / 'mods' / 'Mod'
        self.sidecar = self.root / deploy.STATE_DIR
        self.record = self.sidecar / 'Mod' / 'state.json'

    def cli(self, command, *flags, root=None):
        args = [command, '--test-root', str(root or self.root), *map(str, flags), '--json']
        if command != 'init':
            args += ['--mod', 'Mod']
        out = io.StringIO()
        with redirect_stdout(out):
            code = deploy.main(args)
        data = json.loads(out.getvalue())
        self.assertEqual(data['schema'], 1)
        self.assertEqual(data['status'], {0: 'ok', 1: 'findings', 2: 'error'}[code])
        return code, data['result']

    def init_root(self):
        self.assertEqual(self.cli('init', '--confirm-isolated-test-root')[0], 0)

    def install(self, *flags):
        return self.cli('deploy', '--artifact', self.dll, '--artifact', self.manifest, *flags)

    def test_init_requires_explicit_opt_in_and_empty_directory(self):
        self.assertEqual(self.cli('init')[0], 2)
        self.assertEqual(self.install()[0], 2)
        existing = self.root / 'SlayTheSpire2.exe'
        existing.write_bytes(b'game')
        self.assertEqual(self.cli('init', '--confirm-isolated-test-root')[0], 2)
        self.assertEqual(list(self.root.iterdir()), [existing])

    def test_mods_directory_inside_the_macos_app(self):
        inside = 'SlayTheSpire2.app/Contents/MacOS/mods'
        self.assertEqual(self.cli('init', '--confirm-isolated-test-root', '--mods-dir', inside)[0], 0)
        self.assertEqual(self.install()[0], 0)
        self.assertEqual((self.root / inside / 'Mod/Mod.dll').read_bytes(), b'first')
        self.assertEqual(self.cli('verify')[0], 0)
        self.assertEqual(self.cli('rollback')[0], 0)
        self.assertFalse((self.root / inside / 'Mod').exists())

    def test_mods_directory_must_stay_inside_the_root(self):
        for bad in ('../mods', '/mods', '', 'a/../../b', deploy.STATE_DIR + '/mods', 'C:/mods'):
            with self.subTest(bad):
                self.assertEqual(self.cli('init', '--confirm-isolated-test-root', '--mods-dir', bad)[0], 2)
                self.assertEqual(list(self.root.iterdir()), [])

    def test_deploy_verify_upgrade_and_rollback(self):
        self.init_root()
        sibling = self.root / 'mods' / 'OtherMod'
        sibling.mkdir()
        self.assertEqual(self.install()[0], 0)
        self.assertEqual(self.cli('verify')[0], 0)
        self.assertEqual(self.install()[1]['action'], 'unchanged')
        self.dll.write_bytes(b'second')
        self.assertEqual(self.install()[0], 0)
        self.assertEqual((self.live / self.dll.name).read_bytes(), b'second')
        self.assertEqual(self.cli('rollback')[0], 0)
        self.assertEqual((self.live / self.dll.name).read_bytes(), b'first')
        self.assertEqual(self.cli('verify')[0], 0)
        self.assertEqual(self.cli('rollback')[0], 0)
        self.assertFalse(self.live.exists())
        self.assertTrue(sibling.is_dir())
        self.assertEqual(self.cli('verify')[0], 1)
        self.assertEqual(self.cli('rollback')[0], 1)
        self.assertEqual(self.install()[0], 0)

    def test_dry_runs_do_not_create_or_modify_files(self):
        self.init_root()
        self.assertEqual(self.install('--dry-run')[0], 0)
        self.assertFalse(self.live.exists())
        self.assertFalse(self.record.parent.exists())
        self.assertEqual(self.install()[0], 0)
        self.dll.write_bytes(b'changed')
        prior_record = self.record.read_bytes()
        prior_paths = sorted(self.record.parent.rglob('*'))
        self.assertEqual(self.install('--dry-run')[0], 0)
        self.assertEqual(self.cli('rollback', '--dry-run')[0], 0)
        self.assertEqual(self.record.read_bytes(), prior_record)
        self.assertEqual(sorted(self.record.parent.rglob('*')), prior_paths)
        self.assertEqual((self.live / self.dll.name).read_bytes(), b'first')

    def test_unknown_mod_and_later_drift_are_refused(self):
        self.init_root()
        self.live.mkdir()
        unmanaged = self.live / self.dll.name
        unmanaged.write_bytes(b'unknown')
        self.assertEqual(self.install()[0], 1)
        self.assertEqual(unmanaged.read_bytes(), b'unknown')
        unmanaged.unlink()
        self.live.rmdir()
        self.assertEqual(self.install()[0], 0)
        unmanaged.write_bytes(b'modified')
        self.assertEqual(self.cli('verify')[0], 1)
        self.assertEqual(self.install()[0], 1)
        self.assertEqual(self.cli('rollback')[0], 1)
        self.assertEqual(unmanaged.read_bytes(), b'modified')
        unmanaged.write_bytes(b'first')
        (self.live / 'config.json').write_bytes(b'external')
        self.assertEqual(self.cli('rollback')[0], 1)
        self.assertTrue((self.live / 'config.json').is_file())

    def test_bad_backup_is_refused(self):
        self.init_root()
        self.assertEqual(self.install()[0], 0)
        self.dll.write_bytes(b'second')
        self.assertEqual(self.install()[0], 0)
        previous = json.loads(self.record.read_text(encoding='utf-8'))['history'][-1]['id']
        backup = self.record.parent / previous / 'before' / self.dll.name
        backup.write_bytes(b'tampered')
        self.assertEqual(self.cli('rollback')[0], 1)
        self.assertEqual((self.live / self.dll.name).read_bytes(), b'second')

    def test_reject_aliases_and_wrong_root(self):
        self.init_root()
        self.assertEqual(self.cli('deploy', '--artifact', self.dll, '--artifact', self.dll)[0], 2)
        self.assertEqual(self.cli('deploy', '--artifact', self.dll, root=self.root / 'mods' / '..')[0], 2)
        other = self.base / 'other'
        self.root.rename(other)
        self.assertEqual(self.cli('deploy', '--artifact', self.dll, root=other)[0], 2)

    def test_reject_linked_paths(self):
        self.init_root()
        outside = self.base / 'outside'
        outside.mkdir()
        try:
            self.live.symlink_to(outside, target_is_directory=True)
        except OSError:
            self.skipTest('Creating symlinks requires extra privileges on this host')
        self.assertEqual(self.install()[0], 1)
        self.assertEqual(list(outside.iterdir()), [])
        self.live.unlink()
        original = self.dll.rename(self.build / 'actual.dll')
        self.dll.symlink_to(original)
        self.assertEqual(self.install()[0], 1)
        self.assertFalse(self.live.exists())

    @unittest.skipUnless(os.name == 'nt', 'Windows junctions')
    def test_reject_windows_junctions(self):
        self.init_root()
        outside = self.base / 'outside'
        outside.mkdir()
        subprocess.run(['cmd.exe', '/d', '/c', 'mklink', '/J', str(self.live), str(outside)],
                       capture_output=True, check=True)
        self.addCleanup(self.live.rmdir)
        self.assertEqual(self.install()[0], 1)
        self.assertEqual(list(outside.iterdir()), [])

    def test_refuses_hard_links(self):
        self.init_root()
        self.assertEqual(self.install()[0], 0)
        alias = self.base / 'alias.dll'
        os.link(self.live / self.dll.name, alias)
        self.assertEqual(self.cli('rollback')[0], 1)
        self.assertEqual(alias.read_bytes(), b'first')

    def test_automatically_recovers_failed_commit(self):
        self.init_root()
        self.assertEqual(self.install()[0], 0)
        self.dll.write_bytes(b'second')
        write = deploy.write_json

        def fail_commit(path, data):
            if path == self.record:
                raise OSError('simulated commit failure')
            write(path, data)

        with mock.patch.object(deploy, 'write_json', side_effect=fail_commit):
            code, result = self.install()
        self.assertEqual(code, 2)
        self.assertIn('prior deployment was restored', result['message'])
        self.assertEqual((self.live / self.dll.name).read_bytes(), b'first')
        self.assertEqual(self.cli('verify')[0], 0)
        self.assertEqual(self.install()[0], 0)

    def test_explicit_recover_handles_interrupted_install(self):
        self.init_root()
        self.assertEqual(self.install()[0], 0)
        self.dll.write_bytes(b'second')
        write = deploy.write_json

        def stop_before_commit(path, data):
            if path == self.record:
                raise SystemExit('simulated process exit')
            write(path, data)

        with mock.patch.object(deploy, 'write_json', side_effect=stop_before_commit):
            with self.assertRaises(SystemExit):
                self.install()
        self.assertEqual((self.live / self.dll.name).read_bytes(), b'second')
        self.assertEqual(self.cli('verify')[0], 1)
        self.assertEqual(self.cli('recover')[1]['action'], 'restored')
        self.assertEqual((self.live / self.dll.name).read_bytes(), b'first')
        self.assertEqual(self.cli('verify')[0], 0)


if __name__ == '__main__':
    unittest.main()
