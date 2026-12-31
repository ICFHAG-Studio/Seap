import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path

from pipeline import evidence_plan
from test_evidence_plan import request


class EvidencePlanCLI(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.project = folder / 'project'
        self.project.mkdir()
        self.spec = folder / 'request.json'
        self.plan = folder / 'plan.json'
        self.report = folder / 'report.json'
        self.call('pipeline', '--project', self.project, 'init', '--apply')
        self.git('init', '-q')
        self.git('add', '.')
        self.commit('fixture')
        self.data = request()
        self.data['candidate'].update(commit=self.git('rev-parse', 'HEAD'), tree=self.git('rev-parse', 'HEAD^{tree}'))

    def git(self, *args):
        return subprocess.check_output(['git', '-C', self.project, *args], text=True).strip()

    def commit(self, message, *args):
        self.git('-c', 'user.name=Test', '-c', 'user.email=test@example.org', 'commit', '-qm', message, *args)

    def call(self, module, *args, code=0, cwd=None):
        p = subprocess.run([sys.executable, '-B', '-m', module, *map(str, args)], capture_output=True, text=True,
                           cwd=cwd, timeout=30)
        self.assertEqual(p.returncode, code, (p.stdout, p.stderr))
        self.assertEqual(p.stderr, '')
        return p.stdout.strip()

    def preview(self, *controller_args, code=0, project=True):
        self.spec.write_text(json.dumps(self.data), encoding='utf-8')
        args = ('--project', self.project) if project else ()
        return json.loads(self.call('pipeline.evidence_plan', self.spec, *args, *controller_args, code=code))

    def repeat_request(self, *, controller=None, harness=()):
        full = self.preview()
        self.plan.write_text(json.dumps(full['plan']), encoding='utf-8')
        approved = self.call('pipeline', '--project', self.project, *harness, 'pin', self.plan, cwd=controller)
        runtime = {key: self.data['candidate'][key] for key in ('engine', 'target')}
        if 'ue' in self.data['candidate']:
            runtime['ue'] = self.data['candidate']['ue']
        binary = 'c'*64
        qa = dict(runtime) if 'ue' in runtime else {}
        report = dict(ready=['import', 'export'], review=dict(plan=approved, verdict='APPROVE'),
                      build=dict(runtime, plan=approved, status='PASS', binary=binary),
                      qa=dict(qa, plan=approved, binary=binary), incidents=[],
                      results={'Import': 'PASS', 'Export': 'PASS'})
        observation = dict(self.data['candidate'], source='observed', binary=binary)
        self.data['repeat'] = dict(approved_pin=approved, execution_fingerprint=full['execution_fingerprint'],
                                   report=report, build=dict(observation), qa=dict(observation),
                                   artifact=dict(observation))
        return full, approved

    def controller_fixture(self):
        controller = self.project.with_name('controller')
        source = Path(evidence_plan.__file__).resolve().parents[1]
        shutil.copytree(source / 'pipeline', controller / 'pipeline', ignore=shutil.ignore_patterns('__pycache__'))
        shutil.copyfile(source / 'install.py', controller / 'install.py')
        for folder in ('installers', 'integrations', 'skills', 'docs/examples'):
            (controller / folder).mkdir(parents=True)

        hermes = controller / 'integrations/hermes'
        hermes.mkdir()
        shutil.copyfile(source / 'integrations/hermes/providers.toml', hermes / 'providers.toml')

        def git(*args):
            return self.git('-C', controller, *args)
        git('init', '-q', '--template=')
        git('-c', 'core.autocrlf=false', 'add', '.')
        git('-c', 'user.name=Test', '-c', 'user.email=test@example.org', 'commit', '-qm', 'controller fixture')
        return controller, git('rev-parse', 'HEAD'), git('rev-parse', 'HEAD^{tree}')

    def independent_repeat(self, controller, commit, tree):
        self.data['tasks']['export']['checks'].append('Documentation')
        harness = ('--harness', 'hermes')
        full, approved = self.repeat_request(controller=controller, harness=harness)
        self.data['repeat']['report']['results']['RoundTrip'] = 'PASS'
        args = ('--controller', controller, '--controller-commit', commit, '--controller-tree', tree)
        self.assertIn('approved pin', self.preview(*harness, code=1)['reason'])
        actual = self.preview(*harness, *args)
        self.assertEqual(actual['mode'], 'EVIDENCE_ONLY')
        self.assertEqual(actual['selected_checks'], ['Documentation'])
        self.assertEqual(actual['plan'], full['plan'])
        self.assertIn('approved pin', self.preview(*args, code=1)['reason'])
        self.assertEqual(self.preview(*harness, *args[:-1], 'f'*len(tree), code=1)['selected_checks'], [])
        pair = self.data['candidate']
        same_checkout = ('--controller', self.project, '--controller-commit', pair['commit'],
                         '--controller-tree', pair['tree'])
        refused = self.preview(*harness, *same_checkout, code=1)
        self.assertIn('must be independent', refused['reason'])
        self.assertEqual(refused['plan'], full['plan'])
        self.assertEqual(refused['selected_checks'], [])
        self.report.write_text(json.dumps(self.data['repeat']['report']), encoding='utf-8')
        verify = ('--project', self.project, *harness, 'verify', '--plan', self.plan,
                  '--report', self.report, '--approved-pin', approved)
        self.assertEqual(json.loads(self.call('pipeline', *verify, code=1, cwd=controller))['status'], 'NOT RUN')
        self.data['repeat']['report']['results']['Documentation'] = 'PASS'
        self.report.write_text(json.dumps(self.data['repeat']['report']), encoding='utf-8')
        self.assertEqual(json.loads(self.call('pipeline', *verify, cwd=controller))['status'], 'PASS')
        self.assertEqual(self.git('-C', controller, '--no-optional-locks', 'status', '--porcelain=v1'), '')
        self.assertEqual(self.git('--no-optional-locks', 'status', '--porcelain=v1'), '')

    def test_independent_controller_repeat(self):
        self.independent_repeat(*self.controller_fixture())

    @unittest.skipUnless(os.environ.get('SEAP_TEST_APPROVED_CONTROLLER'), 'no approved prior controller supplied')
    def test_approved_prior_controller_repeat(self):
        self.independent_repeat(Path(os.environ['SEAP_TEST_APPROVED_CONTROLLER']),
                                os.environ['SEAP_TEST_CONTROLLER_COMMIT'], os.environ['SEAP_TEST_CONTROLLER_TREE'])

    def verify(self, approved, *, code):
        self.report.write_text(json.dumps(self.data['repeat']['report']), encoding='utf-8')
        return json.loads(self.call('pipeline', '--project', self.project, 'verify', '--plan', self.plan,
                                    '--report', self.report, '--approved-pin', approved, code=code))

    def test_repeat_only_probes_outstanding_check(self):
        task = self.data['tasks']['import']
        flags = ['input-probed', 'target-confirmed']
        task.update(method='AGENT_DRIVEN', checks=['Import', 'Cancel'], conditions=flags)
        available = self.data['available']
        available['conditions'].update(dict.fromkeys(flags, True))
        available['roles'][task['role']]['methods'].append(task['method'])
        probes = self.preview(code=1)['preflight']['import']['blockers']['probes']
        available['probes'] = {p['key']: flags for p in probes.values()}
        self.repeat_request()
        self.data['repeat']['report']['results']['RoundTrip'] = 'PASS'
        available['probes'] = {}
        self.assertEqual(self.preview(code=1)['status'], 'BLOCKED')
        available['probes'][probes['Cancel']['key']] = flags
        self.assertEqual(self.preview()['selected_checks'], ['Cancel'])

    def test_full_pin_verify_and_evidence_only_repeat(self):
        index = (self.project / '.git/index').read_bytes()
        full, approved = self.repeat_request()
        self.assertEqual(full['selected_checks'], ['Import', 'Export', 'RoundTrip'])
        self.assertEqual(self.verify(approved, code=1)['status'], 'NOT RUN')
        repeat = self.preview()
        self.assertEqual(repeat, evidence_plan.plan_verification(self.data, project=self.project))
        self.assertEqual(repeat['mode'], 'EVIDENCE_ONLY')
        self.assertEqual(repeat['selected_checks'], ['RoundTrip'])
        self.assertEqual(repeat['plan'], full['plan'])
        self.data['repeat']['report']['results']['RoundTrip'] = 'NOT RUN'
        self.assertEqual(self.preview()['selected_checks'], ['RoundTrip'])
        self.data['repeat']['report']['results']['RoundTrip'] = 'PASS'
        self.assertEqual(self.verify(approved, code=0)['status'], 'PASS')
        self.assertEqual(self.preview(code=1)['selected_checks'], [])
        self.assertEqual((self.project / '.git/index').read_bytes(), index)
        self.assertEqual(self.git('status', '--porcelain=v1'), '')

    def test_repeat_refuses_stale_or_unobserved_inputs(self):
        self.repeat_request()
        original = deepcopy(self.data)
        for stage, key, value in (
            ('build', 'tree', 'd'*40), ('qa', 'commit', 'e'*40),
            ('qa', 'engine', 'Other'), ('artifact', 'target', 'Other'),
            ('artifact', 'binary', 'e'*64), ('artifact', 'source', 'expected'), ('build', 'binary', None),
        ):
            with self.subTest(stage=stage, key=key):
                self.data = deepcopy(original)
                self.data['repeat'][stage][key] = value
                result = evidence_plan.plan_verification(self.data, project=self.project)
                self.assertEqual(result['status'], 'BLOCKED')
                self.assertIn(f'{stage} observation', result['reason'])
                self.assertEqual(result['selected_checks'], [])
        self.data = deepcopy(original)
        self.assertIn('project candidate', self.preview(code=1, project=False)['reason'])
        self.data['repeat']['approved_pin'] = 'f'*64
        self.assertIn('approved pin', self.preview(code=1)['reason'])
        self.data = deepcopy(original)
        self.data['interactions']['RoundTrip']['method'] = 'ci'
        self.data['available']['roles']['qa_engineer']['methods'].append('ci')
        self.assertIn('execution requirements changed', self.preview(code=1)['reason'])
        self.data = deepcopy(original)
        self.data['available']['conditions']['fixture-ready'] = False
        self.assertIn('unresolved execution prerequisites', self.preview(code=1)['reason'])

    def test_failures_cannot_be_reclassified_as_missing(self):
        self.repeat_request()
        original = deepcopy(self.data)
        for update in (dict(incidents=['crash']), dict(results={'Import': 'FAIL'}),
                       dict(build=self.data['repeat']['report']['build'] | {'status': 'FAIL'})):
            with self.subTest(update=update):
                self.data = deepcopy(original)
                self.data['repeat']['report'].update(update)
                result = evidence_plan.plan_verification(self.data, project=self.project)
                self.assertIn('prior report: FAIL', result['reason'])
                self.assertEqual(result['selected_checks'], [])
        self.data = deepcopy(original)
        self.data['repeat']['report']['qa']['binary'] = 'd'*64
        self.assertIn('prior report: BLOCKED', self.preview(code=1)['reason'])

    def test_snapshot_rejects_dirty_and_moved_candidate(self):
        self.repeat_request()
        extra = self.project / 'other.txt'
        extra.write_text('Untracked work', encoding='utf-8')
        self.assertIn('Dirty candidate', self.preview(code=1)['reason'])
        extra.unlink()
        tree = self.git('rev-parse', 'HEAD^{tree}')
        self.commit('identical tree, new commit', '--allow-empty')
        self.assertEqual(self.git('rev-parse', 'HEAD^{tree}'), tree)
        self.assertIn('Stale candidate', self.preview(code=1)['reason'])

    def test_descriptor_identity_matches_pin(self):
        descriptor = self.project / 'Records.uproject'
        descriptor.write_bytes(b'{"EngineAssociation":"5.8"}')
        self.git('add', 'Records.uproject')
        self.commit('descriptor')
        self.data['candidate'].update(commit=self.git('rev-parse', 'HEAD'), tree=self.git('rev-parse', 'HEAD^{tree}'))
        self.assertIn('requires explicit UE identity', self.preview(code=1)['reason'])
        from pipeline.ue_identity import read_descriptor
        self.data['candidate']['ue'] = read_descriptor(self.project, 'Records.uproject')[1]
        self.repeat_request()
        self.assertEqual(self.preview()['selected_checks'], ['RoundTrip'])
        self.data['repeat']['qa']['ue'] = None
        self.assertIn('qa observation', self.preview(code=1)['reason'])

    def test_cli_invalid_json_and_blocked_preflight(self):
        self.spec.write_text('{"schema": 1, "schema": 1}', encoding='utf-8')
        malformed = json.loads(self.call('pipeline.evidence_plan', self.spec, code=2))
        self.assertEqual(malformed, dict(status='ERROR', reason='Duplicate JSON key'))
        self.data['available']['resources'] = []
        blocked = self.preview(code=1, project=False)
        self.assertEqual(blocked['preflight']['RoundTrip']['blockers'], {'resources': ['test-slot']})
        self.assertEqual(blocked['selected_checks'], [])
