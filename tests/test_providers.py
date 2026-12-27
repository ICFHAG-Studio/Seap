import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from pipeline import __main__ as cli
from pipeline.config import distribution, settings
from pipeline.flow import pin


class Providers(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.project = Path(tmp.name) / 'project'
        self.project.mkdir()
        self.override = self.project / '.seap/providers.toml'

    def call(self, *args, code=0, global_args=(), project=None):
        result = subprocess.run([sys.executable, '-B', '-m', 'pipeline', '--project',
                                 str(project or self.project), *global_args, *args],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        return result.stderr if code == 2 else result.stdout

    def config(self, text):
        self.override.parent.mkdir(exist_ok=True)
        self.override.write_text(text, encoding='utf-8')

    def git(self, *args):
        return subprocess.check_output(['git', '-C', str(self.project), '-c', 'user.name=Fixture',
                                        '-c', 'user.email=fixture@example.org', *args], text=True).strip()

    def init_git(self):
        self.assertFalse(self.override.exists())
        self.git('init', '-q')
        self.git('config', 'core.autocrlf', 'false')
        with (self.project / '.git/info/exclude').open('a', encoding='utf-8') as exclude:
            exclude.write('\n/.seap/providers.toml\n')
        self.git('add', '.')
        self.git('commit', '-qm', 'fixture')

    def test_read_only_defaults_and_precedence(self):
        with patch('subprocess.run', side_effect=AssertionError('No discovery processes')), \
                patch.object(sys, 'argv', ['pipeline', '--project', str(self.project), 'providers']), \
                redirect_stdout(StringIO()):
            self.assertEqual(cli.main(), 0)
        result = json.loads(self.call('providers'))
        self.assertEqual(list(self.project.iterdir()), [])
        self.assertEqual(result['version'], 1)
        self.assertIsNone(result['harness'])
        for item in result['providers'].values():
            self.assertEqual((item['value'], item['source']), ('seap', 'pipeline/defaults/providers.toml'))
        self.assertIn('docs/handoff.md', result['providers']['delegation']['action'])
        result = json.loads(self.call('providers', '--harness', 'hermes', '--check', 'delegation', code=1))
        self.assertEqual(result['providers']['delegation']['status'], 'BLOCKED')
        self.assertIn('delegate_task', result['providers']['delegation']['action'])
        self.config('harness = "hermes"\n[providers]\ndelegation = "seap"\n')
        result = json.loads(self.call('providers', '--harness', 'hermes', '--check', 'delegation'))
        self.assertEqual(result, json.loads(self.call('providers', '--check', 'delegation')))
        areas = result['providers']
        self.assertEqual(areas['delegation']['source'], '.seap/providers.toml')
        self.assertEqual(areas['task_management']['source'], 'integrations/hermes/providers.toml')
        self.assertEqual(areas['task_management']['value'], 'native')
        self.assertEqual(areas['workspace']['value'], 'seap')
        self.call('providers', '--check', 'task_management', code=1)

    def test_invalid_config_and_paths(self):
        for text in ('harness = "unknown"', 'harness = "../hermes"', 'harness = true',
                     'path = "../outside"', 'providers = []', '[providers]\nother = "seap"',
                     '[providers]\nworkspace = 1', '[providers]\nworkspace = "auto"',
                     '[providers]\nverification = "disabled"', '[providers]\ndelegation = "../native"',
                     '[providers', '[providers]\nworkspace = "seap"\nworkspace = "native"'):
            with self.subTest(text=text):
                self.config(text)
                self.call('providers', code=2)
        self.call('providers', '--harness', '../hermes', code=2)
        self.call('providers', '--check', 'other', code=2)
        self.config('harness = "hermes"\n')
        self.call('providers', '--harness', 'other', code=2)
        self.override.unlink()
        self.override.mkdir()
        self.call('providers', code=2)
        self.override.rmdir()
        self.override.parent.rmdir()
        self.override.parent.write_text('not a directory')
        self.call('providers', code=2)

    def test_redirects_are_not_read(self):
        outside = self.project.parent / 'outside'
        outside.mkdir()
        (outside / 'providers.toml').write_text('[providers]\nworkspace = "seap"')
        self.override.parent.mkdir()
        try:
            self.override.symlink_to(outside / 'providers.toml')
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f'Symlink unavailable: {exc}')
        self.assertIn('Redirected path', self.call('providers', code=2))
        (outside / 'providers.toml').unlink()
        self.assertIn('Redirected path', self.call('providers', code=2))
        self.override.unlink()
        self.override.parent.rmdir()
        self.override.parent.symlink_to(outside, target_is_directory=True)
        self.assertIn('Redirected path', self.call('providers', code=2))
        alias = outside / 'project-alias'
        alias.symlink_to(self.project, target_is_directory=True)
        self.assertIn('Redirected path', self.call('providers', code=2, project=alias))

    @unittest.skipUnless(sys.platform == 'win32', 'Windows junctions only')
    def test_junction_is_not_read(self):
        outside = self.project.parent / 'outside'
        outside.mkdir()
        (outside / 'providers.toml').write_text('[providers]\nworkspace = "seap"')
        subprocess.run(['cmd.exe', '/d', '/c', 'mklink', '/J', str(self.override.parent), str(outside)],
                       check=True, capture_output=True)
        self.assertIn('Redirected path', self.call('providers', code=2))

    def test_workspace_gate_and_claim_recovery(self):
        self.call('init', '--apply')
        self.init_git()
        claim = ('claim', 'writer', '--domains', 'Record import', '--paths', 'src/Input', '--resources', 'build')
        workspace = ('workspace', 'read', '--active', '0')
        self.assertIn('decision', json.loads(self.call(*workspace)))
        self.config('[providers]\nworkspace = "native"\n')
        self.assertIn('workspace', self.call(*claim, code=1))
        self.assertIn('workspace', self.call(*workspace, '--volume', 'missing', code=1))
        self.assertFalse((self.project / '.seap/state').exists())
        self.assertFalse((self.project / '.git/seap-resources.db').exists())
        # Batch is only a supplied snapshot, not a workspace operation or host queue.
        self.assertIn('FREEZE', self.call('batch', '--tasks', 'a', '--ready', 'a', global_args=('--harness', 'hermes')))
        self.config('harness = "hermes"\n')
        run = json.loads(self.call(*claim))['run']
        self.config('[providers\n')
        (self.project / '.seap/features.toml').write_text('broken settings')
        self.assertEqual(json.loads(self.call('audit', 'writer', '--run', run, code=1))['unexpected'],
                         ['.seap/features.toml'])
        self.call('release', 'writer', '--run', run)
        self.call('audit', 'writer', '--run', run, code=2)

    def test_claim_rechecks_workspace_route_after_write_lock(self):
        self.call('init', '--apply')
        self.assertTrue(settings(self.override.parent)['features']['parallel_writes'])
        self.init_git()
        build = ('claim', 'first', '--domains', 'Record import', '--paths', 'src/Input', '--resources', 'build')
        runtime = ('claim', 'second', '--domains', 'Record export', '--paths', 'src/Export', '--resources', 'runtime')
        first = json.loads(self.call(*build))['run']
        connect = sqlite3.connect
        locks = []

        class SwitchOnLock(sqlite3.Connection):
            def execute(con, sql, *args):
                cursor = super().execute(sql, *args)
                if sql == 'BEGIN IMMEDIATE':
                    locks.append(sql)
                    if len(locks) == 2:
                        self.config('[providers]\nworkspace = "native"\n')
                return cursor

        argv = ['pipeline', '--project', str(self.project), *runtime]
        with patch.object(sqlite3, 'connect', side_effect=lambda db: connect(db, factory=SwitchOnLock)), \
                patch.object(sys, 'argv', argv), redirect_stdout(StringIO()) as output:
            code = cli.main()

        self.assertEqual(locks, ['BEGIN IMMEDIATE'] * 2)
        with closing(connect(self.override.parent / 'state/claims.db')) as local, \
                closing(connect(self.project / '.git/seap-resources.db')) as shared:
            self.assertEqual(local.execute('SELECT owner FROM claims ORDER BY owner').fetchall(), [('first',)])
            self.assertEqual(shared.execute('SELECT owner, run FROM active_claims ORDER BY owner').fetchall(),
                             [('first', first)])
            self.assertEqual(shared.execute('SELECT name, run FROM slots ORDER BY name').fetchall(), [('build', first)])
        self.assertEqual(code, 1, output.getvalue())
        self.assertEqual(json.loads(output.getvalue())['status'], 'BLOCKED')
        self.call('audit', 'first', '--run', first)

        self.config('[providers]\nworkspace = "seap"\n')
        second = json.loads(self.call(*runtime))['run']
        with closing(connect(self.project / '.git/seap-resources.db')) as shared:
            self.assertEqual(shared.execute('SELECT name, run FROM slots ORDER BY name').fetchall(),
                             [('build', first), ('runtime', second)])
        self.call('release', 'second', '--run', second)
        self.call('release', 'first', '--run', first)

    def test_blocked_first_unreal_claim_allows_uninstall_preview(self):
        (self.project / 'Fixture.uproject').write_text('{}', encoding='utf-8')
        installer = [sys.executable, '-B', 'installers/install_unreal_project.py']

        def install(*args):
            return subprocess.run([*installer, *args, '--project', str(self.project)],
                                  capture_output=True, text=True, timeout=30)

        result = install('--apply')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.init_git()
        local = self.override.parent / 'state/claims.db'
        shared = self.project / '.git/seap-resources.db'
        self.assertFalse(local.exists() or shared.exists())
        claim = ('claim', 'writer', '--domains', 'Record import', '--paths', 'src/Input', '--resources', 'build')
        connect = sqlite3.connect
        locks = []

        class SwitchOnGrantLock(sqlite3.Connection):
            def execute(con, sql, *args):
                cursor = super().execute(sql, *args)
                if sql == 'BEGIN IMMEDIATE':
                    locks.append(sql)
                    if len(locks) == 2:
                        self.config('[providers]\nworkspace = "native"\n')
                return cursor

        argv = ['pipeline', '--project', str(self.project), *claim]
        with patch.object(sqlite3, 'connect', side_effect=lambda db: connect(db, factory=SwitchOnGrantLock)), \
                patch.object(sys, 'argv', argv), redirect_stdout(StringIO()) as output:
            self.assertEqual(cli.main(), 1)
        self.assertEqual(json.loads(output.getvalue())['status'], 'BLOCKED')
        result = install('uninstall')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse(json.loads(result.stdout)['changed'])
        self.assertEqual(locks, ['BEGIN IMMEDIATE'] * 2)
        for db, tables in ((local, ['claims']), (shared, ['active_claims', 'slots'])):
            with closing(connect(db.as_uri() + '?mode=ro', uri=True)) as con:
                self.assertEqual(con.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name").fetchall(),
                                 [(table,) for table in tables])
                for table in tables:
                    self.assertEqual(con.execute(f'SELECT * FROM {table}').fetchall(), [])

        self.config('[providers]\nworkspace = "seap"\n')
        run = json.loads(self.call(*claim))['run']
        self.call('release', 'writer', '--run', run)

    def test_preview_settings_are_an_optional_pair(self):
        (self.project / 'Fixture.uproject').write_text('{"EngineAssociation": "5.8"}', encoding='utf-8')
        previews = (('workspace', 'read', '--active', '0'), ('ue-build', '--target', 'FixtureEditor'))
        bare = [json.loads(self.call(*args, global_args=('--harness', 'hermes'))) for args in previews]
        self.config('harness = "hermes"\n')
        for args, expected in zip(previews, bare):
            actual = json.loads(self.call(*args))
            if args[0] == 'workspace':
                actual.pop('free_gib')  # External disk usage can change between previews.
                expected.pop('free_gib')
            self.assertEqual(actual, expected)
        strict = (('claim', 'writer', '--domains', 'Record import', '--paths', 'src/Input'),
                  ('batch', '--tasks', 'a'), ('pin', 'missing.json'),
                  ('verify', '--plan', 'missing.json', '--report', 'missing.json', '--approved-pin', 'a' * 64))
        for args in strict:
            self.assertIn('Missing settings', self.call(*args, code=2))

        from pipeline.config import DEFAULTS
        features = self.override.parent / 'features.toml'
        seap = self.override.parent / 'seap.toml'
        for present, absent in ((features, seap), (seap, features)):
            present.write_bytes((DEFAULTS / present.name).read_bytes())
            for args in previews:
                self.assertIn(f'Missing settings: {absent}', self.call(*args, code=2))
            present.unlink()

        features.write_bytes((DEFAULTS / features.name).read_bytes())
        seap.write_bytes((DEFAULTS / seap.name).read_bytes().replace(b'timeout_seconds = 3600', b'timeout_seconds = 42'))
        self.assertEqual(json.loads(self.call(*previews[1]))['timeout_seconds'], 42)
        features.write_text('[features', encoding='utf-8')
        for args in previews:
            self.call(*args, code=2)

    def test_pin_verify_and_review_bind_effective_configuration(self):
        self.call('init', '--apply')
        flags = self.project / '.seap/features.toml'
        flags.write_bytes(flags.read_bytes().replace(b'workflow_review = false', b'workflow_review = true'))
        self.init_git()
        plan = self.project.parent / 'plan.json'
        report = self.project.parent / 'report.json'
        spec = json.loads(Path('docs/examples/plan.json').read_bytes())
        spec.update(commit=self.git('rev-parse', 'HEAD'), tree=self.git('rev-parse', 'HEAD^{tree}'))
        plan.write_text(json.dumps(spec))
        key = self.call('pin', plan).strip()
        data = json.loads(Path('docs/examples/report.json').read_bytes())
        for phase in ('review', 'build', 'qa'):
            data[phase]['plan'] = key
        data['results']['ImportThenExport'] = 'PASS'
        report.write_text(json.dumps(data))
        evidence = ('--plan', plan, '--report', report, '--approved-pin', key)
        legacy = pin(dict(plan=spec, toolkit=distribution(), settings=settings(self.override.parent)))
        self.assertIn('approved fingerprint', self.call('verify', *evidence[:-1], legacy, code=1))
        for text in ('# same defaults\n[providers]\nworkspace = "seap"\nverification = "seap"\n',
                     '[providers]\nverification = "seap" # same value\nworkspace = "seap"\n'):
            self.config(text)
            self.assertEqual(self.call('pin', plan).strip(), key)
            self.assertEqual(json.loads(self.call('verify', *evidence))['status'], 'PASS')
        self.assertEqual(json.loads(self.call('review-workflow', *evidence))['observation'], 'PASS')
        for phase in ('review', 'build', 'qa'):
            data[phase]['plan'] = pin(spec)
        report.write_text(json.dumps(data))
        self.assertEqual(json.loads(self.call('review-workflow', *evidence[:-2]))['observation'], 'BLOCKED')
        for phase in ('review', 'build', 'qa'):
            data[phase]['plan'] = key
        report.write_text(json.dumps(data))
        self.config('harness = "hermes"\n')
        hermes_key = self.call('pin', plan).strip()
        self.override.unlink()
        self.assertEqual(self.call('pin', plan, global_args=('--harness', 'hermes')).strip(), hermes_key)
        for text in ('[providers]\ndelegation = "native"\n',
                     'harness = "hermes"\n[providers]\ntask_management = "seap"\ndelegation = "seap"\n'):
            self.config(text)
            self.assertNotEqual(self.call('pin', plan).strip(), key)
            result = json.loads(self.call('verify', *evidence, code=1))
            self.assertEqual(result['status'], 'BLOCKED')
            self.assertIn('approved fingerprint', result['reason'])
            self.assertEqual(json.loads(self.call('review-workflow', *evidence))['observation'], 'BLOCKED')
        self.config('[providers]\nverification = "native"\n')
        for args in (('pin', 'missing.json'), ('verify', *evidence),
                     ('ue-build', '--target', 'FixtureEditor')):
            self.assertEqual(json.loads(self.call(*args, code=1))['status'], 'BLOCKED')
        blocked = json.loads(self.call('review-workflow', *evidence, code=1))
        self.assertTrue(blocked['advisory_only'])
        self.assertEqual(blocked['observation'], 'BLOCKED')

        self.override.unlink()
        assess = cli.assess

        def change_during_assessment(*args, **kwargs):
            self.config('[providers]\nverification = "native"\n')
            return assess(*args, **kwargs)

        argv = ['pipeline', '--project', str(self.project), 'verify', *map(str, evidence)]
        with patch.object(cli, 'assess', side_effect=change_during_assessment), \
                patch.object(sys, 'argv', argv), redirect_stdout(StringIO()) as output:
            self.assertEqual(cli.main(), 1)
        self.assertIn('changed during verification', json.loads(output.getvalue())['reason'])
