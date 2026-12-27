import json
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class InstallUpdate(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.project = self.root / 'project'
        self.project.mkdir()
        self.toolkit = self.root / 'toolkit'
        self.toolkit.mkdir()
        shutil.copyfile(ROOT / 'install.py', self.toolkit / 'install.py')
        for name in ('pipeline', 'installers', 'integrations', 'skills', 'docs/examples'):
            shutil.copytree(ROOT / name, self.toolkit / name, ignore=shutil.ignore_patterns('__pycache__'))

    def run_install(self, *args, answer=None, code=0):
        result = subprocess.run([sys.executable, '-B', self.toolkit / 'install.py', self.project, *args],
                                stdin=subprocess.DEVNULL if answer is None else None, input=answer,
                                cwd=self.root, text=True, capture_output=True)
        self.assertEqual(result.returncode, code, (result.stdout, result.stderr))
        return result.stdout + result.stderr

    def tree(self):
        return {p.relative_to(self.project).as_posix(): (p.read_bytes(), p.stat().st_mtime_ns) if p.is_file() else None
                for p in self.project.rglob('*')}

    def test_generic_install_refuse_noop_and_update_twice(self):
        source = self.toolkit / 'pipeline/defaults/README.md'
        source.write_bytes(b'first\ngap\nkeep\nlast\n')
        self.assertIn('INSTALL', self.run_install('--preview'))
        self.assertIn('Cancelled', self.run_install(answer='n\n'))
        self.assertEqual(self.tree(), {})
        self.run_install(answer='y\n')
        local = self.project / '.seap/README.md'
        local.write_bytes(b'local\ngap\nkeep\nlast\n')
        before = self.tree()
        self.assertIn('NO_OP', self.run_install('--apply'))
        self.assertEqual(self.tree(), before)
        source.write_bytes(b'first\ngap\nkeep\nv2\n')
        out = self.run_install('--diff')
        self.assertIn('UPDATE', out)
        self.assertIn('+v2', out)
        self.assertEqual(self.tree(), before)
        self.assertIn('Cancelled', self.run_install(answer='n\n'))
        self.assertEqual(self.tree(), before)
        self.run_install('--apply')
        self.assertEqual(local.read_bytes(), b'local\ngap\nkeep\nv2\n')
        source.write_bytes(b'first\ngap\nv3\nv2\n')
        self.run_install('--apply')
        self.assertEqual(local.read_bytes(), b'local\ngap\nv3\nv2\n')
        before = self.tree()
        self.assertIn('NO_OP', self.run_install('--apply'))
        self.assertEqual(self.tree(), before)

    def unreal_tool(self, action, *args):
        command = [sys.executable, '-B', self.toolkit / 'installers/install_unreal_project.py',
                   action, '--project', self.project, *args]
        result = subprocess.run(command, cwd=self.root, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_unreal_doctor_rejects_invalid_unowned_compass(self):
        (self.project / 'Game.uproject').write_bytes(b'{}')
        compass = self.project / 'docs/task-compass.md'
        compass.parent.mkdir()
        compass.write_bytes((self.toolkit / 'docs/examples/task-compass.md').read_bytes())
        self.run_install('--apply')
        self.assertIn('docs/task-compass.md', self.unreal_tool('doctor')['preserved'])
        compass.write_bytes(b'not a Task Compass')
        before = self.tree()
        self.assertIn('Invalid docs/task-compass.md', self.run_install('--preview', code=2))
        command = [sys.executable, '-B', self.toolkit / 'installers/install_unreal_project.py',
                   'doctor', '--project', self.project]
        result = subprocess.run(command, cwd=self.root, capture_output=True, text=True)
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn('Invalid docs/task-compass.md', result.stderr)
        self.assertEqual(self.tree(), before)
        self.unreal_tool('uninstall', '--apply')
        self.assertEqual(compass.read_bytes(), b'not a Task Compass')

    def test_unreal_conflict_abort_continue_and_uninstall(self):
        (self.project / 'Game.uproject').write_bytes(b'{}')
        source = self.toolkit / 'pipeline/defaults/README.md'
        source.write_bytes(b'base\n')
        self.run_install('--apply')
        local = self.project / '.seap/README.md'
        actor = self.project / '.seap/templates/Actor.h.in'
        local.write_bytes(b'local\n')
        source.write_bytes(b'upstream\n')
        actor_source = self.toolkit / 'integrations/unreal/templates/Actor.h.in'
        actor_source.write_bytes(actor_source.read_bytes() + b'\n// updated\n')
        before = self.tree()
        receipt = self.project / '.seap/unreal-install.json'
        state = self.project / '.seap/state/update'
        self.assertIn('CONFLICT', self.run_install('--apply', code=1))
        self.assertEqual({k: v for k, v in self.tree().items() if not k.startswith('.seap/state')},
                         {k: v for k, v in before.items() if not k.startswith('.seap/state')})
        self.assertIn('CONFLICT', self.run_install('--preview', code=1))
        self.run_install('--abort')
        self.assertFalse(list(state.rglob('*.result')))
        self.assertIn('CONFLICT', self.run_install('--apply', code=1))
        resolution, = state.rglob('*.result')
        self.assertIn('Unresolved', self.run_install('--continue', code=2))
        resolution.write_bytes(b'resolved\n')
        old_actor = actor.read_bytes()
        actor.write_bytes(b'drift')
        self.assertIn('drift', self.run_install('--continue', code=2))
        actor.write_bytes(old_actor)
        self.run_install('--continue')
        self.assertEqual(local.read_bytes(), b'resolved\n')
        self.assertEqual(actor.read_bytes(), actor_source.read_bytes())
        self.assertNotIn('.seap/README.md', json.loads(receipt.read_bytes())['files'])
        self.unreal_tool('doctor')
        self.unreal_tool('uninstall', '--apply')
        self.assertEqual(local.read_bytes(), b'resolved\n')
        self.assertFalse(actor.exists())
        self.assertFalse(receipt.exists())
        self.assertIn('INSTALL', self.run_install('--apply'))

    def test_preserves_unreceipted_and_unproven_legacy_paths(self):
        (self.project / 'Game.uproject').write_bytes(b'{}')
        cfg = self.project / '.seap'
        cfg.mkdir()
        seap = cfg / 'seap.toml'
        seap.write_bytes((self.toolkit / 'pipeline/defaults/seap.toml').read_bytes())
        self.unreal_tool('install', '--apply')
        receipt = cfg / 'unreal-install.json'
        self.assertNotIn('.seap/seap.toml', json.loads(receipt.read_bytes())['files'])
        original = (cfg / 'README.md').read_bytes()
        source = self.toolkit / 'pipeline/defaults/README.md'
        source.write_bytes(b'new upstream without matching old digest\n')
        before = self.tree()
        self.assertIn('without a proven base', self.run_install('--preview'))
        self.assertEqual(self.tree(), before)
        self.run_install('--apply')
        self.assertEqual((cfg / 'README.md').read_bytes(), original)
        self.assertNotIn('.seap/README.md', self.unreal_tool('doctor')['managed'])
        self.unreal_tool('uninstall', '--apply')
        self.assertTrue(seap.exists())
        self.assertEqual((cfg / 'README.md').read_bytes(), original)

    def test_validation_and_claims_veto_before_live_writes(self):
        self.run_install('--apply')
        before = self.tree()
        fixture = self.toolkit / 'docs/examples/task-compass.md'
        valid = fixture.read_bytes()
        fixture.write_bytes(b'not a compass')
        self.assertIn('Invalid docs/task-compass.md', self.run_install('--apply', code=2))
        self.assertEqual(self.tree(), before)
        fixture.write_bytes(valid + b'\nExtra notes\n')
        settings = self.toolkit / 'pipeline/defaults/seap.toml'
        original = settings.read_bytes()
        settings.write_bytes(original.replace(b'"en"', b'"bad_language"'))
        self.assertIn('Expected language code', self.run_install('--apply', code=2))
        self.assertEqual(self.tree(), before)
        settings.write_bytes(original)
        db = self.project / '.seap/state/claims.db'
        with sqlite3.connect(db) as conn:
            conn.execute('CREATE TABLE claims (owner TEXT PRIMARY KEY, payload TEXT)')
            conn.execute('INSERT INTO claims VALUES (?, ?)', ('worker', '[]'))
        conn.close()
        before = self.tree()
        self.assertIn('release active claims', self.run_install('--apply', code=2))
        self.assertEqual(self.tree(), before)

    def test_update_switch_removed(self):
        before = self.tree()
        self.assertIn('unrecognized arguments: --update', self.run_install('--update', code=2))
        self.assertEqual(self.tree(), before)

    def test_recover_project_update_before_receipt_commit(self):
        (self.project / 'Game.uproject').write_bytes(b'{}')
        self.run_install('--apply')
        source = self.toolkit / 'pipeline/defaults/README.md'
        source.write_bytes(source.read_bytes() + b'\nUpstream notes.\n')
        before = self.tree()
        # Disposable launcher uses the same installer and leaves its real
        # journal on disk, without changing the fingerprinted distribution.
        launcher = self.toolkit / 'interrupt_test.py'
        launcher.write_text(
            'import os\nfrom install import main\nfrom pipeline.update_session import UpdateSession\n'
            'original = UpdateSession._install\n'
            'def interrupt(self, folder, i, name, data):\n'
            '    if name == self.receipt:\n        os._exit(42)\n'
            '    original(self, folder, i, name, data)\n'
            'UpdateSession._install = interrupt\nmain()\n', encoding='utf-8')
        result = subprocess.run([sys.executable, '-B', launcher, self.project, '--apply'],
                                cwd=self.root, capture_output=True)
        self.assertEqual(result.returncode, 42, result.stderr)
        interrupted = self.tree()
        self.assertIn('RECOVER', self.run_install('--diff', code=1))
        self.assertEqual(self.tree(), interrupted)
        self.assertIn('rolled_back', self.run_install('--apply'))
        self.assertEqual({k: v[0] for k, v in self.tree().items() if v},
                         {k: v[0] for k, v in before.items() if v})
        self.assertIn('UPDATE', self.run_install('--apply'))
        self.unreal_tool('doctor')
