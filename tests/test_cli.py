import json
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path


class Cli(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.project = Path(tmp.name)

    def call(self, *args, code=0):
        p = subprocess.run([sys.executable, '-B', '-m', 'pipeline', '--project', str(self.project), *args],
                           capture_output=True, text=True)
        self.assertEqual(p.returncode, code, p.stderr)
        return p.stderr if code == 2 else p.stdout

    def test_init(self):
        self.call('init')
        self.assertFalse((self.project / '.seap').exists())
        self.call('init', '--apply')
        config = self.project / '.seap/features.toml'
        self.assertEqual(tomllib.loads(config.read_text())['features'], {
            'parallel_writes': True,
            'build_batching': True,
            'editor_integration': False,
            'workflow_review': False,
        })
        config.write_text('custom')
        self.call('init', '--apply')
        self.assertEqual(config.read_text(), 'custom')
        self.call('workspace', 'ordinary', code=2)

        side = config.with_name('features.toml.ToMerge')
        self.assertEqual(side.read_bytes(), Path('pipeline/defaults/features.toml').read_bytes())
        self.assertCountEqual(self.project.rglob('*.ToMerge'), [side, self.project / 'AGENTS.md.ToMerge'])

    def test_workflow_review_is_opt_in(self):
        self.call('init', '--apply')
        flags = self.project / '.seap/features.toml'
        args = ('review-workflow', '--plan', 'docs/examples/plan.json', '--report', 'docs/examples/report.json')
        self.assertIn('workflow_review', self.call(*args, code=2))
        flags.write_bytes(flags.read_bytes().replace(b'workflow_review = false', b'workflow_review = true'))
        result = json.loads(self.call(*args))
        self.assertEqual(result['observation'], 'NOT RUN')
        self.assertIn('ImportThenExport', result['reason'])
        self.assertIn('interaction', result['suggestion'])

    def test_workspace(self):
        self.assertIn('WAIT', self.call('workspace', 'experiment', '--estimate-gib', '500000', '--active', '0', code=1))

    def test_init_preflights_every_destination(self):
        (self.project / 'docs').write_text('keep')
        for args in (('init',), ('init', '--apply')):
            self.assertIn('Not a directory', self.call(*args, code=2))
            self.assertFalse((self.project / '.seap').exists())
        (self.project / 'docs').unlink()
        self.call('init', '--apply')
        self.assertTrue((self.project / 'docs/task-compass.md').is_file())

    def test_compass_claim(self):
        self.call('init', '--apply')
        settings = self.project / '.seap/seap.toml'
        settings.write_bytes(settings.read_bytes().replace(b'max_worktrees = 2', b'max_worktrees = 1'))
        self.assertEqual(tomllib.loads(settings.read_text())['workspace']['max_worktrees'], 1)
        # Make this project its own worktree root even when TEMP is inside another repo.
        git = ['git', '-C', self.project]
        subprocess.run([*git, 'init', '-q'], check=True)
        subprocess.run([*git, 'add', '.'], check=True, capture_output=True)
        subprocess.run([*git, '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.org',
                        'commit', '-qm', 'baseline'], check=True)
        head = subprocess.check_output([*git, 'rev-parse', 'HEAD'], text=True).strip()
        receipt = json.loads(self.call('claim', 'task1', '--domains', 'Record import', '--paths', 'src/Input'))
        self.assertEqual(receipt['base'], head)
        self.assertIn('import', receipt['tags'])
        # max_worktrees governs checkout planning, not claims in this checkout.
        export = json.loads(self.call('claim', 'export', '--domains', 'Record export', '--paths', 'src/Export'))
        validation = ('claim', 'task2', '--domains', 'Import validation', '--paths', 'src/Validation')
        self.assertIn('WAIT: held by task1', self.call(*validation, code=2))
        self.call('release', 'export', '--run', export['run'])
        self.call('release', 'task1', '--run', receipt['run'])
        run = json.loads(self.call(*validation))['run']
        self.call('release', 'task2', '--run', run)

    def test_batch_and_timeout(self):
        self.call('init', '--apply')
        self.assertIn('FREEZE', self.call('batch', '--tasks', 'x', 'y', '--ready', 'y', 'x'))
        self.assertIn('WAIT', self.call('batch', '--tasks', 'x', 'y', '--ready', 'x', code=1))
        self.assertIn('REPLAN', self.call('batch', '--tasks', 'x', 'y', '--ready', 'x', '--elapsed', '121', code=1))

    def test_template_override(self):
        self.assertIn('ADoor', self.call('actor', 'Door', '--module', 'Main'))
        folder = self.project / '.seap/templates'
        folder.mkdir(parents=True)
        (folder / 'Actor.h.in').write_text('custom $name')
        self.assertIn('custom Door', self.call('actor', 'Door', '--module', 'Main'))

    def test_build(self):
        (self.project / 'Example.uproject').write_text(json.dumps({'EngineAssociation': '5.9'}))
        self.assertIn('ExampleEditor', self.call('ue-build', '--target', 'ExampleEditor'))

    def test_pinned_evidence(self):
        with tempfile.TemporaryDirectory() as folder:
            plan = Path(folder) / 'plan.json'
            report = Path(folder) / 'report.json'
            self.call('init', '--apply')

            def git(*args):
                return subprocess.check_output(['git', '-C', self.project, *args], text=True).strip()

            git('init', '-q')
            git('add', '.')
            commit = ['-c', 'user.name=Test', '-c', 'user.email=test@example.org', 'commit', '-qm']
            git(*commit, 'baseline')
            spec = json.loads(Path('docs/examples/plan.json').read_text())
            spec.update(commit=git('rev-parse', 'HEAD'), tree=git('rev-parse', 'HEAD^{tree}'))
            plan.write_text(json.dumps(spec))
            key = self.call('pin', plan).strip()
            data = json.loads(Path('docs/examples/report.json').read_text())
            for field in ('review', 'build', 'qa'):
                data[field]['plan'] = key
            data['results']['ImportThenExport'] = 'PASS'
            command = ['verify', '--plan', plan, '--report', report, '--approved-pin', key]

            def check(case, status, reason):
                with self.subTest(status=status, reason=reason):
                    report.write_text(json.dumps(case))
                    result = json.loads(self.call(*command, code=int(status != 'PASS')))
                    self.assertEqual(result['status'], status)
                    self.assertIn(reason, result['reason'])

            check(data, 'PASS', 'matches')
            for field in ('engine', 'target'):
                wrong = data['build'] | {field: 'other'}
                absent = {k: v for k, v in data['build'].items() if k != field}
                for build in (wrong, absent):
                    check(data | {'build': build}, 'BLOCKED', 'engine or target')
            with self.subTest('replacement plan and self-consistent report cannot replace approval'):
                shortened = spec | {'interactions': ['OtherInteraction']}
                plan.write_text(json.dumps(shortened))
                replacement = self.call('pin', plan).strip()
                revised = data | {phase: data[phase] | {'plan': replacement}
                                  for phase in ('review', 'build', 'qa')}
                revised['results'] = {'Import': 'PASS', 'Export': 'PASS', 'OtherInteraction': 'PASS'}
                check(revised, 'BLOCKED', 'approved fingerprint')
                plan.write_text(json.dumps(spec))
            check(data | {'results': {'Import': 'PASS', 'Export': 'PASS'}}, 'NOT RUN', 'ImportThenExport')
            failed = data | {'results': data['results'] | {'Import': 'FAIL'}}
            check(failed, 'FAIL', 'failed check')
            check(data | {'results': {'Import': 'FAIL'}}, 'FAIL', 'not run: Export, ImportThenExport')
            check(data | {'results': None, 'incidents': [None]}, 'BLOCKED', 'incidents')
            check(data | {'incidents': ['  ', False]}, 'BLOCKED', 'incidents')
            check(data | {'results': None, 'incidents': ['Crash']}, 'FAIL', 'incomplete')
            check(data | {'incidents': [None, 'Crash']}, 'FAIL', 'incomplete')
            check(failed | {'incidents': [None]}, 'FAIL', 'incomplete')
            incomplete = data.copy()
            del incomplete['incidents']
            check(incomplete, 'BLOCKED', 'incidents')
            incomplete.update(results=failed['results'])
            check(incomplete, 'FAIL', 'incidents')
            for case in (data, incomplete):
                check(case | {'results': {'ImportTypo': 'FAIL'}}, 'BLOCKED', 'Unexpected scenario')
                check(case | {'results': {'ImportTypo': 'FAIL', 'Import': 'FAIL'}}, 'FAIL', 'failed check')
            check(data | {'results': data['results'] | {'Import': 'FAIL', 'Export': None}}, 'FAIL', 'incomplete')
            check(data | {'results': data['results'] | {'Export': None}}, 'BLOCKED', 'status')
            for mismatch in ({'binary': 'd'*64}, {'plan': 'b'*64}):
                check(incomplete | {'qa': data['qa'] | mismatch}, 'BLOCKED', 'mismatch')
            check(dict(ready=data['ready'], review=data['review'], build=dict(plan=key, status='FAIL', engine=spec['engine'], target=spec['target'])),
                  'FAIL', 'Build failed')
            report.write_text('{"results":{"Import":"FAIL","Import":"PASS"}}')
            self.assertIn('Duplicate JSON key', self.call(*command, code=2))
            report.write_text(json.dumps(failed))
            git(*commit, 'next', '--allow-empty')
            self.assertIn('Stale candidate', self.call(*command, code=2))
