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

    def interrupt_exclusions(self, *, unreal=False, after_append=False):
        if unreal:
            (self.project / 'Game.uproject').write_bytes(b'{}')
        subprocess.run(['git', 'init', '-q', self.project], check=True)
        exclude = self.project / '.git/info/exclude'
        exclude.parent.mkdir(exist_ok=True)
        exclude.write_bytes(b'# unrelated\n/private/\n')
        launcher = self.toolkit / 'interrupt_exclusions.py'
        launcher.write_text(
            'import os, sys\nimport install\n'
            'after = sys.argv.pop() == "after"\n'
            'original = install.append_exclusions\n'
            'def interrupt(plan):\n'
            '    if after:\n        original(plan)\n'
            '    os._exit(42)\n'
            'install.append_exclusions = interrupt\ninstall.main()\n',
            encoding='utf-8')
        result = subprocess.run([sys.executable, '-B', launcher, self.project, '--apply',
                                 'after' if after_append else 'before'], cwd=self.root, capture_output=True)
        self.assertEqual(result.returncode, 42, (result.stdout, result.stderr))
        name = 'unreal-install.json' if unreal else 'project-install.json'
        self.assertIn('pending_excludes', json.loads((self.project / '.seap' / name).read_bytes()))
        return exclude

    def test_pending_exclusions_rejects_changed_toolkit_before_validation_or_write(self):
        exclude = self.interrupt_exclusions()
        defaults = self.toolkit / 'pipeline/defaults/features.toml'
        original = defaults.read_bytes()
        self.assertIn('PENDING_EXCLUSIONS', self.run_install('--preview'))
        for changed in (original.replace(b'parallel_writes', b'new_required_flag'),
                        original + b'\n# compatible fingerprint change\n'):
            with self.subTest(changed=changed):
                self.assertNotEqual(changed, original)
                defaults.write_bytes(changed)
                before = self.tree()
                for args in (('--apply',), ('--preview',), ('--diff',), (), ('--no-local-ignore', '--apply')):
                    with self.subTest(args=args):
                        out = self.run_install(*args, code=2)
                        self.assertEqual(self.tree(), before)
                        self.assertIn('matching toolkit', out)
                        self.assertNotIn('Invalid features settings', out)
                        self.assertNotIn('Finish local Git exclusions?', out)
        defaults.write_bytes(original)
        self.assertIn('Local Git exclusions complete', self.run_install('--apply'))
        self.assertIn(b'/.seap/**', exclude.read_bytes())
        self.assertIn('NO_OP', self.run_install())

    def test_pending_exclusions_validates_live_inputs_without_writing(self):
        self.interrupt_exclusions()
        for name, bad, error in (('.seap/features.toml', b'[features]\n', 'Invalid features settings'),
                                 ('docs/task-compass.md', b'not a compass', 'Invalid docs/task-compass.md')):
            with self.subTest(name=name):
                path = self.project / name
                original = path.read_bytes()
                path.write_bytes(bad)
                before = self.tree()
                for args in (('--preview',), ('--diff',), ('--apply',), ()):
                    out = self.run_install(*args, code=2)
                    self.assertIn(error, out)
                    self.assertNotIn('Finish local Git exclusions?', out)
                    self.assertEqual(self.tree(), before)
                path.write_bytes(original)
        features = self.project / '.seap/features.toml'
        edited = features.read_bytes().replace(b'parallel_writes = true', b'parallel_writes = false')
        features.write_bytes(edited)
        self.assertIn('PENDING_EXCLUSIONS', self.run_install('--diff'))
        self.assertIn('Local Git exclusions complete', self.run_install(answer='y\n'))
        self.assertEqual(features.read_bytes(), edited)
        self.assertIn('NO_OP', self.run_install())

    def test_unreal_doctor_reports_pending_exclusions_after_append_until_receipt_completes(self):
        exclude = self.interrupt_exclusions(unreal=True, after_append=True)
        already_written = exclude.read_bytes(), exclude.stat().st_mtime_ns
        self.assertIn(b'/.seap/**', already_written[0])
        # Doctor and the opt-out do not need Git metadata to be accessible.
        git = self.project / '.git'
        git.rename(self.root / 'saved-git')
        before = self.tree()
        report = self.unreal_tool('doctor', '--apply')
        self.assertEqual(report['status'], 'PENDING_EXCLUSIONS')
        self.assertIn('install.py PROJECT --preview', report['next_step'])
        self.assertIn('matching toolkit', report['next_step'])
        self.assertFalse(report['changed'])
        self.assertIn('PENDING_EXCLUSIONS', self.run_install('--apply', '--no-local-ignore'))
        self.assertIn('private Git directory missing', self.run_install('--preview', code=2))
        self.assertEqual(self.tree(), before)
        for name, bad, error in (('.seap/features.toml', b'[features]\n', 'Invalid features settings'),
                                 ('docs/task-compass.md', b'not a compass', 'Invalid docs/task-compass.md')):
            path = self.project / name
            original = path.read_bytes()
            path.write_bytes(bad)
            snapshot = self.tree()
            self.assertIn(error, self.unreal_tool('doctor', code=2))
            self.assertEqual(self.tree(), snapshot)
            path.write_bytes(original)
        (self.root / 'saved-git').rename(git)
        self.assertIn('Local Git exclusions complete', self.run_install('--apply'))
        self.assertEqual((exclude.read_bytes(), exclude.stat().st_mtime_ns), already_written)
        self.assertNotIn('status', self.unreal_tool('doctor'))
        self.assertIn('NO_OP', self.run_install())

    def test_pending_exclusions_rechecks_project_and_git_plan_after_prompt(self):
        exclude = self.interrupt_exclusions()
        features = self.project / '.seap/features.toml'
        defaults = self.toolkit / 'pipeline/defaults/features.toml'
        launcher = self.toolkit / 'drift_exclusions.py'
        launcher.write_text(
            'import builtins, sys\nfrom pathlib import Path\nimport install\n'
            'path = Path(sys.argv.pop())\n'
            'def confirm(prompt):\n'
            '    assert "Finish local Git exclusions?" in prompt\n'
            '    path.write_bytes(path.read_bytes() + b"\\n# drift\\n")\n'
            '    print(prompt)\n    return "y"\n'
            'builtins.input = confirm\nraise SystemExit(install.main())\n', encoding='utf-8')
        for path, error in ((features, 'Project or local exclusions changed'),
                            (exclude, 'Project or local exclusions changed'),
                            (defaults, 'matching toolkit')):
            with self.subTest(path=path.name):
                original = path.read_bytes()
                before = self.tree()
                result = subprocess.run([sys.executable, '-B', launcher, self.project, path],
                                        cwd=self.root, capture_output=True, text=True)
                self.assertEqual(result.returncode, 2, (result.stdout, result.stderr))
                self.assertIn('Finish local Git exclusions?', result.stdout)
                self.assertIn(error, result.stderr)
                self.assertEqual(path.read_bytes(), original + b'\n# drift\n')
                if path.is_relative_to(self.project):
                    before[path.relative_to(self.project).as_posix()] = (path.read_bytes(), path.stat().st_mtime_ns)
                self.assertEqual(self.tree(), before)
                path.write_bytes(original)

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

    def unreal_tool(self, action, *args, code=0):
        command = [sys.executable, '-B', self.toolkit / 'installers/install_unreal_project.py',
                   action, '--project', self.project, *args]
        result = subprocess.run(command, cwd=self.root, capture_output=True, text=True)
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        return json.loads(result.stdout) if code == 0 else result.stderr

    def test_unreal_delivers_report_rule_on_first_install(self):
        name = 'docs/seap-unreal-verification.md'
        source = self.toolkit / 'integrations/unreal/templates/verification.md'
        (self.project / 'Game.uproject').write_bytes(b'{}')
        compass = self.project / 'docs/task-compass.md'
        compass.parent.mkdir()
        custom = (self.toolkit / 'docs/examples/task-compass.md').read_bytes() + b'\n<!-- local routes -->\n'
        compass.write_bytes(custom)
        self.run_install('--apply')
        installed = self.project / name
        self.assertIn(b'Saved/Reports/<task-id>/run-<run-id>/', installed.read_bytes())
        self.assertEqual(installed.read_bytes(), source.read_bytes())
        self.assertEqual(compass.read_bytes(), custom)
        self.assertIn(name, self.unreal_tool('doctor')['managed'])

    def test_unreal_adds_report_rule_without_replacing_local_docs(self):
        name = 'docs/seap-unreal-verification.md'
        source = self.toolkit / 'integrations/unreal/templates/verification.md'
        delivered = source.read_bytes()
        project_py = self.toolkit / 'pipeline/project.py'
        adapter = project_py.read_bytes()
        old_adapter = adapter.replace(b'    UNREAL_VERIFICATION: \'integrations/unreal/templates/verification.md\',\n', b'')
        self.assertNotEqual(old_adapter, adapter)
        for scenario in ('transactional', 'legacy', 'occupied'):
            with self.subTest(scenario=scenario):
                self.project = self.root / scenario
                self.project.mkdir()
                (self.project / 'Game.uproject').write_bytes(b'{}')
                project_py.write_bytes(old_adapter)
                if scenario == 'legacy':
                    self.unreal_tool('install', '--apply')
                else:
                    self.run_install('--apply')
                installed = self.project / name
                self.assertFalse(installed.exists())
                compass = self.project / 'docs/task-compass.md'
                edited = compass.read_bytes() + b'\n<!-- local routes -->\n'
                compass.write_bytes(edited)
                if scenario == 'occupied':
                    installed.write_bytes(b'Local handoff policy\n')
                project_py.write_bytes(adapter)
                before = self.tree()
                self.assertIn(name, self.run_install('--diff'))
                self.assertEqual(self.tree(), before)
                self.assertIn('UPDATE', self.run_install('--apply'))
                self.assertEqual(compass.read_bytes(), edited)
                expected = b'Local handoff policy\n' if scenario == 'occupied' else delivered
                self.assertEqual(installed.read_bytes(), expected)
                key = 'preserved' if scenario == 'occupied' else 'managed'
                self.assertIn(name, self.unreal_tool('doctor')[key])
                self.assertIn('NO_OP', self.run_install('--apply'))
                if scenario == 'transactional':
                    # A later toolkit update must not recreate deliberately removed files.
                    installed.unlink()
                    source.write_bytes(delivered + b'\n<!-- newer rule -->\n')
                    self.assertIn('UPDATE', self.run_install('--apply'))
                    self.assertFalse(installed.exists())
                    source.write_bytes(delivered)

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
