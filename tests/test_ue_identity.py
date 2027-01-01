import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from pipeline.flow import assess, pin


class UnrealIdentity(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / 'candidate'
        self.root.mkdir()
        self.plan_file = self.root.parent / 'plan.json'
        self.report_file = self.root.parent / 'report.json'
        self.plan: dict = dict(schema=1, commit='a'*40, tree='b'*40, engine='5.9.1+1234',
                               target='ExampleEditor', tasks={'join': ['Join']}, interactions=[])

    def cli(self, *args, code=0):
        result = subprocess.run([sys.executable, '-B', '-m', 'pipeline', '--project', self.root, *args],
                                text=True, capture_output=True)
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        return result.stderr if code == 2 else result.stdout

    def git(self, *args):
        return subprocess.check_output(['git', '-C', self.root, '-c', 'user.name=Fixture',
                                        '-c', 'user.email=fixture@example.org', *args], text=True).strip()

    def descriptor(self, name='Games/Example Game.uproject', *, raw=b'{"EngineAssociation":"{source-id}"}',
                   association='{source-id}'):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
        return dict(descriptor=name, descriptor_sha256=hashlib.sha256(raw).hexdigest(),
                    engine_association=association)

    def freeze(self):
        self.cli('init', '--apply')
        self.git('init', '-q')
        self.git('config', 'core.autocrlf', 'false')
        self.git('add', '.')
        self.git('commit', '-qm', 'fixture')
        self.plan.update(commit=self.git('rev-parse', 'HEAD'), tree=self.git('rev-parse', 'HEAD^{tree}'))

    def write_plan(self):
        self.plan_file.write_text(json.dumps(self.plan), encoding='utf-8')

    def report(self, key):
        binary = 'c'*64
        observed = {name: self.plan[name] for name in ('engine', 'target', 'ue') if name in self.plan}
        qa = {name: self.plan[name] for name in ('engine', 'target', 'ue')} if 'ue' in self.plan else {}
        return dict(ready=['join'], review=dict(plan=key, verdict='APPROVE'),
                    build=dict(plan=key, binary=binary, status='PASS', **observed),
                    qa=dict(plan=key, binary=binary, **qa), incidents=[], results={'Join': 'PASS'})

    def test_pin_and_verify_bind_descriptor_from_candidate(self):
        first = self.descriptor()
        second = self.descriptor('Games/Second.uproject')  # same bytes, different project
        self.freeze()
        self.write_plan()
        self.assertIn('UE identity', self.cli('pin', self.plan_file, code=2))
        for change in ({'descriptor': 'Games/Missing.uproject'}, {'descriptor_sha256': 'd'*64},
                       {'engine_association': self.plan['engine']}):
            with self.subTest(change=change):
                self.plan['ue'] = first | change
                self.write_plan()
                self.assertIn('descriptor', self.cli('pin', self.plan_file, code=2))
        self.plan['ue'] = first
        self.write_plan()
        key = self.cli('pin', self.plan_file).strip()
        command = ['verify', '--plan', self.plan_file, '--report', self.report_file, '--approved-pin', key]
        data = self.report(key)
        self.report_file.write_text(json.dumps(data), encoding='utf-8')
        self.assertEqual(json.loads(self.cli(*command))['status'], 'PASS')
        for phase in ('build', 'qa'):
            with self.subTest(phase=phase):
                wrong = data | {phase: data[phase] | {'ue': second}}
                self.report_file.write_text(json.dumps(wrong), encoding='utf-8')
                self.assertEqual(json.loads(self.cli(*command, code=1))['status'], 'BLOCKED')
        self.plan['ue'] = second
        self.write_plan()
        new_key = self.cli('pin', self.plan_file).strip()
        self.assertNotEqual(key, new_key)
        self.report_file.write_text(json.dumps(self.report(new_key)), encoding='utf-8')
        self.assertIn('approved fingerprint', self.cli(*command, code=1))
        self.plan['ue'] = second | {'descriptor_sha256': 'd'*64}
        self.write_plan()
        self.assertIn('descriptor', self.cli(*command, code=2))

    def test_generic_candidate_cannot_claim_ue_identity(self):
        (self.root / '.gitignore').write_text('*.uproject\n', encoding='utf-8')
        ignored = self.descriptor('Game.uproject')
        self.freeze()
        self.write_plan()
        self.assertEqual(len(self.cli('pin', self.plan_file).strip()), 64)
        self.plan['ue'] = ignored
        self.write_plan()
        self.assertIn('descriptor', self.cli('pin', self.plan_file, code=2))

    def test_build_preview_requires_selection_when_ambiguous(self):
        first = self.descriptor('Example Game.uproject', raw=b'\xef\xbb\xbf{"EngineAssociation":""}\r\n',
                                association='')
        args = ['ue-build', '--target', 'ExampleEditor']
        self.descriptor('Games/Example Game.uproject', raw=b'{"EngineAssociation":"{source-id}"}')
        preview = json.loads(self.cli(*args))
        self.assertEqual(preview['ue'], first)
        self.assertEqual(preview['engine'], '')
        self.assertEqual(preview['argv'], ['Engine/Build/BatchFiles/Build.bat', 'ExampleEditor',
                                          'Win64', 'Development',
                                          '-Project=' + str((self.root / first['descriptor']).resolve()),
                                          '-WaitMutex'])
        second = self.descriptor('Second.uproject', raw=b'{}', association=None)
        self.assertIn('descriptor', self.cli(*args, code=2))
        self.assertEqual(json.loads(self.cli(*args, '--descriptor', second['descriptor']))['ue'], second)
        for wrong in ('../Second.uproject', './Second.uproject', 'C:/Second.uproject', 'Missing.uproject'):
            self.assertIn('descriptor', self.cli(*args, '--descriptor', wrong, code=2))

    def test_bound_failures_take_precedence_only_after_identity(self):
        self.plan['ue'] = self.descriptor()
        data = self.report(pin(self.plan))
        failed_build = {k: v for k, v in data['build'].items() if k != 'binary'} | {'status': 'FAIL'}
        self.assertEqual(assess(self.plan, data | {'build': failed_build, 'qa': None})[0], 'FAIL')
        self.assertEqual(assess(self.plan, data | {'build': failed_build | {'ue': None}})[0], 'BLOCKED')
        runtime = data | {'incidents': [None, 'Crash'], 'results': {'Join': 'FAIL', 'Unknown': None}}
        status, reason = assess(self.plan, runtime)
        self.assertEqual(status, 'FAIL')
        self.assertIn('incomplete', reason)
        for field in ('ue', 'engine', 'target', 'binary', 'plan'):
            with self.subTest(field=field):
                qa = {k: v for k, v in data['qa'].items() if k != field}
                self.assertEqual(assess(self.plan, runtime | {'qa': qa})[0], 'BLOCKED')

    def test_preview_rejects_malformed_descriptors(self):
        for raw in (b'[]', b'{"EngineAssociation":null}',
                    b'{"EngineAssociation":"5.8","EngineAssociation":"5.9"}'):
            with self.subTest(raw=raw):
                self.descriptor('Game.uproject', raw=raw)
                self.assertIn('descriptor', self.cli('ue-build', '--target', 'ExampleEditor', code=2))

    def test_candidate_rejects_git_symlink_even_when_checkout_has_plain_file(self):
        identity = self.descriptor('Game.uproject')
        self.freeze()
        self.git('config', 'core.symlinks', 'false')
        blob = self.git('rev-parse', 'HEAD:Game.uproject')
        self.git('update-index', '--cacheinfo', f'120000,{blob},Game.uproject')
        self.git('commit', '-qm', 'descriptor stored as a symlink')
        self.assertEqual(self.git('status', '--porcelain'), '')
        self.plan.update(commit=self.git('rev-parse', 'HEAD'), tree=self.git('rev-parse', 'HEAD^{tree}'),
                         ue=identity)
        self.write_plan()
        self.assertIn('regular', self.cli('pin', self.plan_file, code=2))

    def test_documented_ue_example_is_incomplete(self):
        spec = json.loads(Path('docs/examples/ue-plan.json').read_bytes())
        data = json.loads(Path('docs/examples/ue-report.json').read_bytes())
        identity = self.descriptor(spec['ue']['descriptor'], raw=b'{"EngineAssociation":"5.9"}\n',
                                   association='5.9')
        self.assertEqual(spec['ue'], identity)
        self.assertEqual(assess(spec, data), ('NOT RUN', 'JoinThenMove'))
