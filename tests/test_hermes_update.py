import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOUL = 'profiles/reviewer/SOUL.md'


class HermesUpdate(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.home = self.root / 'home'
        self.home.mkdir()
        self.toolkit = self.root / 'toolkit'
        self.toolkit.mkdir()
        shutil.copyfile(ROOT / 'install.py', self.toolkit / 'install.py')
        for name in ('pipeline', 'installers', 'integrations', 'skills', 'docs/examples'):
            shutil.copytree(ROOT / name, self.toolkit / name, ignore=shutil.ignore_patterns('__pycache__'))
        self.source = self.toolkit / 'integrations/hermes' / SOUL
        self.marker = self.home / '.seap-install.json'
        self.soul = self.home / SOUL

    def call(self, *args, answer=None, code=0):
        result = subprocess.run([sys.executable, '-B', self.toolkit / 'install.py', self.home, *args],
                                input=answer, stdin=subprocess.DEVNULL if answer is None else None,
                                text=True, capture_output=True, cwd=self.root)
        self.assertEqual(result.returncode, code, (result.stdout, result.stderr))
        return result.stdout + result.stderr

    def initial(self):
        self.call('--hermes', '--roles', 'reviewer', '--packs', 'core', '--apply')

    def dedicated(self, action, *args, code=0):
        proc = subprocess.run([sys.executable, '-B', self.toolkit / 'installers/install_hermes.py',
                               action, '--home', self.home, *args], cwd=self.root, text=True, capture_output=True)
        self.assertEqual(proc.returncode, code, (proc.stdout, proc.stderr))
        return json.loads(proc.stdout) if code == 0 else proc.stderr

    def snapshot(self):
        return {p.relative_to(self.home).as_posix(): (p.stat().st_mtime_ns, p.read_bytes())
                for p in self.home.rglob('*') if p.is_file()}

    def test_two_updates_with_local_text_and_inherited_selection(self):
        self.source.write_bytes(b'first\ngap\nkeep\nlast\n')
        self.initial()
        self.soul.write_bytes(b'local\ngap\nkeep\nlast\n')
        self.source.write_bytes(b'first\ngap\nkeep\nv2\n')
        before = self.snapshot()
        out = self.call('--diff')
        self.assertIn('UPDATE', out)
        self.assertIn('+v2', out)
        self.assertIn('Cancelled', self.call(answer='n\n'))
        self.assertEqual(self.snapshot(), before)
        self.assertIn('Different Hermes selection', self.call('--packs', 'core', 'game', '--apply', code=2))
        self.assertIn('not an update fallback', self.call('--force', '--apply', code=2))
        self.call('--apply')
        self.assertEqual(self.soul.read_bytes(), b'local\ngap\nkeep\nv2\n')
        self.source.write_bytes(b'first\ngap\nv3\nv2\n')
        self.call('--apply')
        self.assertEqual(self.soul.read_bytes(), b'local\ngap\nv3\nv2\n')
        before = self.snapshot()
        self.assertIn('NO_OP', self.call())
        self.assertEqual(self.snapshot(), before)
        record = json.loads(self.marker.read_bytes())
        self.assertEqual((record['roles'], record['packs']), (['reviewer'], ['core']))
        self.assertEqual([p.name for p in (self.home / 'profiles').iterdir()], ['reviewer'])
        self.assertNotIn(b'seap-ue', (self.soul.parent / 'skills/seap-context/references/routes.md').read_bytes())
        self.dedicated('doctor')
        self.soul.write_bytes(b'unexpected edit')
        self.assertIn('Missing or modified', self.dedicated('doctor', code=2))
        self.assertIn('Missing or modified', self.dedicated('uninstall', '--apply', code=2))
        self.soul.write_bytes(b'local\ngap\nv3\nv2\n')
        self.dedicated('uninstall', '--apply')
        self.assertEqual(self.soul.read_bytes(), b'local\ngap\nv3\nv2\n')
        self.assertFalse(self.marker.exists())

    def test_conflict_abort_continue_and_drift_leave_live_unchanged(self):
        self.source.write_bytes(b'base\n')
        self.initial()
        self.soul.write_bytes(b'local\n')
        self.source.write_bytes(b'upstream\n')
        before = self.snapshot()
        state = self.home / '.seap-hermes-update'
        self.assertIn('CONFLICT', self.call('--apply', code=1))
        self.assertEqual({n: v for n, v in self.snapshot().items() if not n.startswith(state.name)}, before)
        self.assertIn('CONFLICT', self.call('--preview', code=1))
        self.call('--abort')
        self.assertFalse(list(state.rglob('*.result')))
        self.assertIn('CONFLICT', self.call('--apply', code=1))
        result, = state.rglob('*.result')
        self.assertIn('Unresolved', self.call('--continue', code=2))
        result.write_bytes(b'operator result\n')
        self.soul.write_bytes(b'drift\n')
        self.assertIn('drift', self.call('--continue', code=2))
        self.soul.write_bytes(b'local\n')
        self.call('--continue')
        self.assertEqual(self.soul.read_bytes(), b'operator result\n')
        self.dedicated('doctor')

    def test_keep_local_tracks_edit_and_absence_across_unrelated_updates(self):
        for removed in (False, True):
            with self.subTest(removed=removed):
                self.home = self.root / f'home-{removed}'
                self.home.mkdir()
                self.marker = self.home / '.seap-install.json'
                self.soul = self.home / SOUL
                self.soul.parent.mkdir(parents=True)
                self.soul.write_bytes(b'pre-install original')
                self.call('--hermes', '--roles', 'reviewer', '--packs', 'core', '--force', '--apply')
                saved = json.loads(self.marker.read_bytes())['restore'][SOUL]
                if removed:
                    self.soul.unlink()
                else:
                    self.soul.write_bytes(b'local decision')
                source = self.toolkit / 'skills/seap-context/SKILL.md'
                for revision in (1, 2):
                    source.write_bytes(source.read_bytes() + f'\nRevision {revision}.\n'.encode())
                    self.assertIn('KEEP_LOCAL ' + SOUL, self.call('--apply'))
                report = self.dedicated('doctor')
                self.assertIn(SOUL, report['preserved_text'])
                self.assertIn(SOUL, report['retained_backups'])
                receipt = json.loads(self.marker.read_bytes())
                self.assertNotIn(SOUL, receipt['hashes'])
                self.assertEqual(receipt['restore'][SOUL], saved)
                if removed:
                    self.assertFalse(self.soul.exists())
                else:
                    self.assertEqual(self.soul.read_bytes(), b'local decision')
                self.soul.write_bytes(b'new drift')
                before = self.snapshot()
                self.assertIn('Missing or modified', self.dedicated('doctor', code=2))
                self.assertIn('Missing or modified', self.dedicated('uninstall', '--apply', code=2))
                self.assertEqual(self.snapshot(), before)
                if removed:
                    self.soul.unlink()
                else:
                    self.soul.write_bytes(b'local decision')
                self.dedicated('uninstall', '--apply')
                self.assertEqual((self.home / '.seap-backups' / saved).read_bytes(), b'pre-install original')
                if removed:
                    self.assertFalse(self.soul.exists())
                else:
                    self.assertEqual(self.soul.read_bytes(), b'local decision')

    def test_legacy_unproven_and_linked_are_not_adopted(self):
        self.dedicated('install', '--roles', 'reviewer', '--packs', 'core', '--apply')
        old = self.soul.read_bytes()
        self.source.write_bytes(b'new without matching upstream\n')
        self.assertIn('without a proven base', self.call('--preview'))
        self.call('--apply')
        self.assertEqual(self.soul.read_bytes(), old)
        self.assertNotIn(SOUL, json.loads(self.marker.read_bytes())['hashes'])
        self.dedicated('uninstall', '--apply')
        self.assertEqual(self.soul.read_bytes(), old)
        self.dedicated('install', '--roles', 'reviewer', '--packs', 'core', '--linked', '--apply')
        before = self.snapshot()
        self.assertIn('linked Hermes installation', self.call('--apply', code=2))
        self.assertEqual(self.snapshot(), before)

    def test_recovery_preserves_restore_and_sidecar(self):
        self.soul.parent.mkdir(parents=True)
        self.soul.write_bytes(b'pre-existing prompt')
        config = self.soul.parent / 'config.yaml'
        config.write_bytes(b'private fixture\0')
        self.source.write_bytes(b'base\n')
        self.call('--hermes', '--roles', 'reviewer', '--packs', 'core', '--force', '--apply')
        side = self.soul.with_suffix('.md.ToMerge')
        side.write_bytes(b'local sidecar')
        original = json.loads(self.marker.read_bytes())
        self.source.write_bytes(b'next\n')
        launcher = self.toolkit / 'interrupt_test.py'
        launcher.write_text(
            'import os\nfrom install import main\nfrom pipeline.update_session import UpdateSession\n'
            'original = UpdateSession._install\n'
            'def interrupt(self, folder, i, name, data):\n'
            '    if name == self.receipt:\n        os._exit(42)\n'
            '    original(self, folder, i, name, data)\n'
            'UpdateSession._install = interrupt\nmain()\n', encoding='utf-8')
        proc = subprocess.run([sys.executable, '-B', launcher, self.home, '--apply'], capture_output=True, cwd=self.root)
        self.assertEqual(proc.returncode, 42, proc.stderr)
        before = self.snapshot()
        self.assertIn('RECOVER', self.call('--diff', code=1))
        self.assertEqual(self.snapshot(), before)
        self.assertIn('rolled_back', self.call('--apply'))
        self.assertEqual(self.soul.read_bytes(), b'base\n')
        self.assertEqual(json.loads(self.marker.read_bytes()), original)
        self.call('--apply')
        self.assertEqual(json.loads(self.marker.read_bytes())['restore'], original['restore'])
        self.dedicated('uninstall', '--apply')
        self.assertEqual(self.soul.read_bytes(), b'pre-existing prompt')
        self.assertEqual(config.read_bytes(), b'private fixture\0')
        self.assertEqual(side.read_bytes(), b'local sidecar')
