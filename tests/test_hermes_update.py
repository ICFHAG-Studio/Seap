import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from hashlib import sha256
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOUL = 'profiles/reviewer/SOUL.md'
WORKSPACE = 'skills/seap-workspace/SKILL.md'
LEGACY_WORKSPACE = 'integrations/hermes/legacy/seap-workspace.md'


def workspace(role):
    return f'profiles/{role}/{WORKSPACE}'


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
        if code is None:
            return proc
        self.assertEqual(proc.returncode, code, (proc.stdout, proc.stderr))
        return json.loads(proc.stdout) if code == 0 else proc.stderr

    def snapshot(self):
        return {p.relative_to(self.home).as_posix(): (p.stat().st_mtime_ns, p.read_bytes())
                for p in self.home.rglob('*') if p.is_file()}

    def legacy_workspace(self, *roles, base=None):
        source = self.toolkit / WORKSPACE
        incoming = source.read_bytes()
        legacy = (self.toolkit / LEGACY_WORKSPACE).read_bytes() if base is None else base
        source.write_bytes(legacy)
        self.dedicated('install', '--roles', *roles, '--apply')
        self.assertNotIn('upstream', json.loads(self.marker.read_bytes()))
        source.write_bytes(incoming)
        return source, legacy, incoming

    def test_legacy_coder_merge_and_doctor(self):
        _, legacy, incoming = self.legacy_workspace('coder')
        name = workspace('coder')
        note = b'\nSynthetic local coder note.\n'
        (self.home / name).write_bytes(legacy + note)
        before = self.snapshot()
        plan = self.call('--diff')
        self.assertEqual(self.snapshot(), before)
        applied = self.call('--apply')
        doctor = subprocess.run([sys.executable, '-B', self.toolkit / 'installers/install_hermes.py',
                                 'doctor', '--home', self.home], cwd=self.root, text=True, capture_output=True)
        status = [line for line in applied.splitlines()
                  if line.startswith(('KEEP_LOCAL ', 'NEEDS_MERGE ')) and line.endswith(' ' + name)]
        self.assertEqual((status, (self.home / name).read_bytes() == incoming + note, doctor.returncode),
                         (['NEEDS_MERGE ' + name], True, 0), doctor.stderr)
        self.assertIn('NEEDS_MERGE ' + name, plan)

    def test_legacy_workspace_team_migration_and_second_update(self):
        defaults = self.toolkit / 'pipeline/defaults/seap.toml'
        defaults.write_bytes(defaults.read_bytes().replace(b'= "en"', b'= "ru"'))
        clean = ('architect', 'hard_architect', 'coder', 'hard_coder', 'qa_engineer',
                 'documentation_engineer', 'hermes_steward')
        source, legacy, incoming = self.legacy_workspace(*clean, 'dev_ops', 'orchestrator', 'reviewer', 'researcher')
        notes = {'dev_ops': b'\nSynthetic DevOps note.\n', 'orchestrator': b'\nSynthetic coordinator note.\n'}
        (self.home / workspace('dev_ops')).write_bytes(legacy + notes['dev_ops'])
        (self.home / workspace('orchestrator')).write_bytes(incoming + notes['orchestrator'])
        local_skills = {}
        for role in ('coder', 'orchestrator', 'researcher'):
            skill = self.home / f'profiles/{role}/skills/local-fixture/SKILL.md'
            skill.parent.mkdir()
            skill.write_bytes(b'# Local fixture\n')
            local_skills[skill] = skill.read_bytes()
        routes = {route: route.read_bytes() for route in self.home.glob(
            'profiles/*/skills/seap-context/references/routes.md')}
        self.assertEqual(len(routes), 11)
        for data in routes.values():
            self.assertIn(b'conversation in ru; card text in ru.', data)
        before = self.snapshot()
        plan = self.call('--diff')
        self.assertEqual(self.snapshot(), before)
        for role in clean:
            self.assertIn('FAST_FORWARD ' + workspace(role), plan)
        for role in notes:
            self.assertIn('NEEDS_MERGE ' + workspace(role), plan)
        self.call('--apply')
        for base in (incoming, incoming.replace(b'Check destination space', b'Recheck destination space', 1)):
            if base != incoming:
                source.write_bytes(base)
                self.call('--apply')
            self.assertEqual(self.dedicated('doctor')['preserved_text'], sorted(map(workspace, notes)))
            for role in clean:
                self.assertEqual((self.home / workspace(role)).read_bytes(), base)
            for role, note in notes.items():
                self.assertEqual((self.home / workspace(role)).read_bytes(), base + note)
            for path, data in (routes | local_skills).items():
                self.assertEqual(path.read_bytes(), data)
            before = self.snapshot()
            self.assertIn('NO_OP', self.call())
            self.assertEqual(self.snapshot(), before)
        preserved = {self.home / workspace(role): (self.home / workspace(role)).read_bytes() for role in notes}
        self.dedicated('uninstall', '--apply')
        self.assertFalse(self.marker.exists())
        for role in clean:
            self.assertFalse((self.home / workspace(role)).exists())
        for path, data in (preserved | local_skills).items():
            self.assertEqual(path.read_bytes(), data)

    def test_legacy_workspace_conflict_abort_and_continue(self):
        _, legacy, _ = self.legacy_workspace('coder')
        target = self.home / workspace('coder')
        target.write_bytes(legacy.replace(b'For board writers', b'For local writers', 1))
        before = self.snapshot()
        state = self.home / '.seap-hermes-update'
        for action in ('--abort', '--continue'):
            self.assertIn('CONFLICT', self.call('--apply', code=1))
            self.assertEqual({n: v for n, v in self.snapshot().items() if not n.startswith(state.name)}, before)
            result, = state.rglob('*.result')
            self.assertIn(b'<<<<<<< LOCAL', result.read_bytes())
            if action == '--continue':
                self.assertIn('Unresolved', self.call('--continue', code=2))
                result.write_bytes(b'# Resolved fixture\n')
            self.call(action)
        self.assertEqual(target.read_bytes(), b'# Resolved fixture\n')
        self.assertIn(workspace('coder'), self.dedicated('doctor')['preserved_text'])

    def test_converged_workspace_records_exact_bytes_without_claiming_ownership(self):
        source, legacy, incoming = self.legacy_workspace('coder')
        name = workspace('coder')
        target = self.home / name
        self.assertNotEqual(legacy, incoming)
        for data, ending in ((incoming, b'\n'), (incoming + b'\n# Next upstream revision\n', b'\r\n')):
            source.write_bytes(data)
            local = data.replace(b'\n', ending)
            target.write_bytes(local)
            before = self.snapshot()[name]
            self.assertIn('NO_OP ' + name, self.call('--apply'))
            self.assertEqual(self.snapshot()[name], before)
            receipt = json.loads(self.marker.read_bytes())
            doctor = self.dedicated('doctor', code=None)
            uninstall = self.dedicated('uninstall', code=None)
            self.assertEqual((receipt['accepted'].get(name), doctor.returncode, uninstall.returncode),
                             (sha256(local).hexdigest(), 0, 0))
            self.assertNotIn(name, receipt['hashes'] | receipt['restore'])
        before = self.snapshot()
        self.assertIn('NO_OP', self.call())
        self.assertEqual(self.snapshot(), before)
        self.dedicated('uninstall', '--apply')
        self.assertFalse(self.marker.exists())
        self.assertEqual(self.snapshot()[name], before[name])

    def test_converged_workspace_still_rejects_later_drift(self):
        _, _, incoming = self.legacy_workspace('coder')
        name = workspace('coder')
        target = self.home / name
        target.write_bytes(incoming)
        self.call('--apply')
        target.write_bytes(incoming + b'\n# Unreviewed local drift\n')
        before = self.snapshot()[name]
        soul = self.toolkit / 'integrations/hermes/profiles/coder/SOUL.md'
        soul.write_bytes(soul.read_bytes() + b'\n# Unrelated upstream edit\n')
        self.call('--apply')
        receipt = json.loads(self.marker.read_bytes())
        self.assertEqual(receipt['accepted'][name], sha256(incoming).hexdigest())
        self.assertEqual(self.snapshot()[name], before)
        before = self.snapshot()
        for action, options in (('doctor', ()), ('uninstall', ('--apply',))):
            self.assertIn('Missing or modified:', self.dedicated(action, *options, code=2))
            self.assertEqual(self.snapshot(), before)

    def test_converged_workspace_without_base_is_rejected_without_writes(self):
        _, _, incoming = self.legacy_workspace('coder', base=b'---\nname: seap-workspace\ndescription: Fixture\n---\n')
        (self.home / workspace('coder')).write_bytes(incoming)
        before = self.snapshot()
        self.assertIn('without a proven seap-workspace base', self.call('--apply', code=2))
        self.assertEqual(self.snapshot(), before)
        self.assertFalse((self.home / '.seap-hermes-update').exists())

    def test_rework_legacy_workspace_rejects_unknown_base_even_when_clean(self):
        self.legacy_workspace('coder', base=b'---\nname: seap-workspace\ndescription: Fixture\n---\n')
        before = self.snapshot()
        self.assertIn('without a proven seap-workspace base', self.call('--apply', code=2))
        self.assertEqual(self.snapshot(), before)
        self.assertFalse((self.home / '.seap-hermes-update').exists())

    def test_rework_format2_workspace_without_base_is_not_updated(self):
        from pipeline.config import digest
        from pipeline.hermes import CopyUpdate, _copy_engine

        source, legacy, incoming = self.legacy_workspace('coder')
        path = workspace('coder')
        target = self.home / path
        fixture = CopyUpdate(self.home)
        # Reproduce the old receipt/ledger pair: accepted legacy bytes,
        # a new recorded source, and no base for that path in the ledger.
        record = fixture.record
        accepted = record['hashes'].pop(path)
        record['sources'][path] = digest(incoming)
        record.update(format=2, accepted={path: accepted})
        engine = _copy_engine(self.home, fixture.selection, fixture.stamp, fixture.text, refresh=True)
        engine.apply(engine.preview(), lambda _: json.dumps(record).encode())
        self.assertEqual(target.read_bytes(), legacy)
        target.write_bytes(legacy + b'\nSynthetic later local edit.\n')
        source.write_bytes(incoming + b'\nSynthetic later upstream edit.\n')
        before = self.snapshot()
        for mode in ('--preview', '--apply'):
            self.assertIn('without a proven seap-workspace base', self.call(mode, code=2))
            self.assertEqual(self.snapshot(), before)

    def test_rework_custom_config_preserves_routes_and_workspace(self):
        config = self.root / 'team-settings'
        shutil.copytree(self.toolkit / 'pipeline/defaults', config)
        settings = config / 'seap.toml'
        settings.write_bytes(settings.read_bytes().replace(b'tasks = "en"', b'tasks = "ru"'))
        options = ('--config-dir', config)
        source = self.toolkit / WORKSPACE
        incoming = source.read_bytes()
        legacy = (self.toolkit / LEGACY_WORKSPACE).read_bytes()
        source.write_bytes(legacy)
        self.dedicated('install', *options, '--apply')
        self.dedicated('doctor', *options)
        source.write_bytes(incoming)
        workspace_file = self.home / workspace('coder')
        workspace_note = b'\nSynthetic workspace note.\n'
        workspace_file.write_bytes(legacy + workspace_note)
        routes = {p: p.read_bytes() for p in self.home.glob('profiles/*/skills/seap-context/references/routes.md')}
        self.assertEqual(len(routes), 11)
        for data in routes.values():
            self.assertIn(b'conversation in en; card text in ru.', data)
        edited = self.home / 'profiles/coder/skills/seap-context/references/routes.md'
        routes[edited] += b'\nSynthetic local route.\n'
        edited.write_bytes(routes[edited])
        before = self.snapshot()
        for config_args in ((), ('--config-dir', self.toolkit / 'pipeline/defaults'),
                            ('--config-dir', self.root / 'missing-settings')):
            for mode in ('--diff', '--apply'):
                self.assertIn('--config-dir', self.call(*config_args, mode, code=2))
                self.assertEqual(self.snapshot(), before)
        self.assertFalse((self.home / '.seap-hermes-update').exists())
        self.assertIn('NEEDS_MERGE ' + workspace('coder'), self.call(*options, '--diff'))
        self.assertEqual(self.snapshot(), before)
        self.call(*options, '--apply')
        self.assertEqual(workspace_file.read_bytes(), incoming + workspace_note)
        self.assertEqual({p: p.read_bytes() for p in routes}, routes)
        self.assertEqual(set(self.dedicated('doctor', *options)['preserved_text']),
                         {workspace('coder'), edited.relative_to(self.home).as_posix()})
        before = self.snapshot()
        self.assertIn('NO_OP', self.call(*options))
        self.assertEqual(self.snapshot(), before)
        # A pending transaction must use the same configuration on continue.
        local_soul = self.home / 'profiles/coder/SOUL.md'
        upstream_soul = self.toolkit / 'integrations/hermes/profiles/coder/SOUL.md'
        local_soul.write_bytes(b'# Local conflict fixture\n')
        upstream_soul.write_bytes(b'# Incoming conflict fixture\n')
        self.assertIn('CONFLICT', self.call(*options, '--apply', code=1))
        result, = (self.home / '.seap-hermes-update').rglob('*.result')
        result.write_bytes(b'# Resolved conflict fixture\n')
        before = self.snapshot()
        for wrong_args in ((), ('--config-dir', self.toolkit / 'pipeline/defaults')):
            self.assertIn('--config-dir', self.call(*wrong_args, '--continue', code=2))
            self.assertEqual(self.snapshot(), before)
        self.call(*options, '--continue')
        self.assertEqual(local_soul.read_bytes(), b'# Resolved conflict fixture\n')
        self.dedicated('doctor', *options)
        self.dedicated('uninstall', *options, '--apply')
        self.assertFalse(self.marker.exists())
        self.assertEqual(edited.read_bytes(), routes[edited])
        self.assertEqual(workspace_file.read_bytes(), incoming + workspace_note)

    def test_legacy_workspace_rejects_unproven_two_sided_change(self):
        self.legacy_workspace('coder', base=b'---\nname: seap-workspace\ndescription: Fixture\n---\n')
        (self.home / workspace('coder')).write_bytes(b'# Local edit without a proven base\n')
        before = self.snapshot()
        for mode in ('--diff', '--apply'):
            self.assertIn('without a proven seap-workspace base', self.call(mode, code=2))
            self.assertEqual(self.snapshot(), before)
        self.assertFalse((self.home / '.seap-hermes-update').exists())

    def test_legacy_workspace_rejects_changed_bundled_bytes(self):
        self.legacy_workspace('coder')
        base = self.toolkit / LEGACY_WORKSPACE
        base.write_bytes(base.read_bytes().replace(b'\n', b'\r\n'))
        before = self.snapshot()
        self.assertIn('Invalid bundled legacy seap-workspace base', self.call('--apply', code=2))
        self.assertEqual(self.snapshot(), before)
        self.assertFalse((self.home / '.seap-hermes-update').exists())

    def test_legacy_workspace_does_not_claim_preexisting_file(self):
        target = self.home / workspace('coder')
        target.parent.mkdir(parents=True)
        legacy = (self.toolkit / LEGACY_WORKSPACE).read_bytes()
        target.write_bytes(legacy)
        self.legacy_workspace('coder')
        self.assertNotIn(workspace('coder'), json.loads(self.marker.read_bytes())['hashes'])
        self.assertIn('KEEP_LOCAL ' + workspace('coder'), self.call('--apply'))
        record = json.loads(self.marker.read_bytes())
        self.assertNotIn(workspace('coder'), record['hashes'] | record['accepted'])
        self.dedicated('doctor')
        self.dedicated('uninstall', '--apply')
        self.assertEqual(target.read_bytes(), legacy)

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
