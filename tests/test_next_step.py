import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

from pipeline.next_step import decide
from integrations.hermes.coordination.routing import handoff


def sample(run='1', cause='resource', **kwargs):
    event = dict(identity=dict(project='app', board='team', task='job', run=run,
                               workspace='checkout', commit='a'*40, tree='b'*40,
                               remaining_check='cancel'), criteria={'build': 'PASS', 'cancel': 'NOT RUN'},
                 cause=cause, condition='slot released', method='desktop', mode='AGENT_DRIVEN',
                 missing=[], evidence='report')
    return {**event, **kwargs}


class Routing(unittest.TestCase):
    def test_closed_cannot_park_and_normalized_replay(self):
        event = sample(criteria={'build': 'PASS', 'cancel': 'PASS'})
        for mode in ('worker', 'managed'):
            self.assertEqual(handoff(event, decide(event), mode)['operation'], 'NO_TRANSITION')
        old = sample('1', 'work', missing=['input'])
        new = sample('2', 'evidence', missing=['input'])
        self.assertEqual(decide(new, [old])['action'], 'ESCALATE')

    def test_replay(self):
        first = sample()
        for cause, action in [('resource', 'WAIT_RESOURCE'), ('quota', 'WAIT_COOLDOWN'),
                              ('design', 'REQUEST_TECHNICAL_DECISION'), ('environment', 'PREPARE_ENVIRONMENT'),
                              ('fixture', 'PREPARE_TEST'), ('evidence', 'VERIFY'), ('work', 'CONTINUE'),
                              ('defect', 'REWORK'), ('unknown', 'ESCALATE')]:
            with self.subTest(cause=cause):
                self.assertEqual(decide(sample(cause=cause))['action'], action)
        self.assertEqual(decide(sample('2'), [first])['action'], 'ESCALATE')
        other = sample('2', 'design')
        self.assertEqual(decide(other, [first])['owner'], 'architect')
        self.assertEqual(decide(sample('3'), [first, other])['action'], 'ESCALATE')
        self.assertEqual(decide(sample('2', method='other'), [first])['action'], 'WAIT_RESOURCE')
        with self.assertRaises(ValueError):
            decide(first, [first])

    def test_closed_and_changed(self):
        closed = sample('2', 'work', criteria={'build': 'PASS', 'cancel': 'PASS'})
        self.assertEqual(decide(closed)['action'], 'HANDOFF')
        closed['identity']['tree'] = 'c'*40
        result = decide(closed, [sample()])
        self.assertEqual((result['action'], result['passed']), ('REVALIDATE', 0))
        del closed['criteria']['build']
        with self.assertRaises(ValueError):
            decide(closed, [sample()])

    def test_inputs(self):
        for kwargs in [dict(missing=['input']), dict(mode='UNAVAILABLE')]:
            self.assertEqual(decide(sample(cause='work', **kwargs))['action'], 'PREPARE_TEST')
        for event in [sample(cause='invalid'), sample(criteria={}), sample(missing=[1]), sample(identity={})]:
            with self.assertRaises(ValueError):
                decide(event)
        user = sample(cause='authority')
        self.assertEqual(decide(user)['owner'], 'human')
        self.assertEqual(decide(sample('2', 'authority'), [user])['action'], 'AWAIT_DECISION')

    def test_host_boundaries(self):
        for mode, cause, expected in [('unsupported', 'resource', 'KEEP_HOLD'),
                                      ('worker', 'dependency', 'CHECK_PARENT_EDGE'),
                                      ('worker', 'work', 'NO_TRANSITION'),
                                      ('managed', 'design', 'REQUEST_AUTHENTICATED_PARK')]:
            e = sample(cause=cause)
            self.assertEqual(handoff(e, decide(e), mode)['operation'], expected)

    def test_technical_receipt(self):
        e = sample(cause='fixture')
        route = decide(e)
        manual = handoff(e, route, 'unsupported')
        self.assertFalse(manual['block_allowed'])
        request = manual['request']
        self.assertEqual(request['resolver'], 'orchestrator')
        obs = dict(identity=e['identity'], running=True, ready_origin=True, non_goal=True,
                   policy_allows=True, schedule_available=True, resources_accounted=True,
                   worker_owned=True, unmanaged=True)

        def preview(**changes):
            return handoff(e, route, 'worker', {**obs, **changes})

        self.assertEqual(preview()['reason'], 'DELIVER_REQUEST')
        receipt = dict(request=request, reference='run:9', accepted=True,
                       channel='independent_run', task='epic')
        obs.update(receipt=receipt, parents={'epic': ['other'], 'other': ['job']})
        self.assertEqual(preview()['reason'], 'ROUTE_INDEPENDENTLY')
        for graph in ({}, {'epic': ['epic']}, {'epic': ['unknown']}):
            self.assertNotIn('args', preview(parents=graph))
        chain = {str(i): [str(i + 1)] for i in range(1600)}
        chain.update({'epic': ['0', '1'], '1600': []})
        self.assertEqual(preview(parents=chain)['operation'], 'kanban_schedule')
        for invalid in ('job', '0'):
            chain['1600'] = [invalid]
            self.assertEqual(preview(parents=chain)['reason'], 'ROUTE_INDEPENDENTLY')
        obs['parents'] = {'epic': []}
        self.assertEqual(preview()['operation'], 'kanban_schedule')
        for key in list(obs):
            self.assertNotIn('args', preview(**{key: None}))
        for change in (dict(channel='comment'), dict(accepted=1), dict(reference=''),
                       dict(request=dict(request, identity=dict(e['identity'], run='2')))):
            self.assertNotIn('args', preview(receipt=dict(receipt, **change)))
        direct = dict(request=request, reference='ack:1', accepted=True, channel='direct_ack')
        self.assertIn('owner=orchestrator', preview(receipt=direct)['args']['reason'])
        self.assertNotIn('args', handoff(e, route, 'unsupported', obs))
        self.assertEqual(handoff(e, route, 'managed')['operation'], 'REQUEST_AUTHENTICATED_PARK')

    def test_worker_commands_in_skills(self):
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as folder:
            checkpoint = Path(folder) / 'current.json'
            checkpoint.write_text(json.dumps(sample()), encoding='utf-8')
            for skill in ('seap-context', 'seap-kanban'):
                with self.subTest(skill=skill):
                    text = (root / 'skills' / skill / 'SKILL.md').read_text(encoding='utf-8')
                    match = re.search(r'`python (-B -m pipeline\.next_step[^`]*)`', text)
                    self.assertIsNotNone(match)
                    args = [str(checkpoint) if arg == 'current.json' else arg for arg in match[1].split()]
                    run = subprocess.run([sys.executable, *args], cwd=root, text=True, capture_output=True)
                    self.assertEqual(run.returncode, 0, run.stderr)
                    self.assertEqual(json.loads(run.stdout)['handoff']['operation'], 'kanban_schedule')

    def test_cli(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'checkpoint.json'
            path.write_text(json.dumps(sample()), encoding='utf-8')
            p = subprocess.run([sys.executable, '-B', '-m', 'pipeline.next_step', str(path),
                                '--hermes', 'worker'], capture_output=True, text=True, check=True)
            op = json.loads(p.stdout)['handoff']
            self.assertEqual(op['operation'], 'kanban_schedule')
            self.assertEqual(set(op['args']), {'task_id', 'reason'})
            self.assertIn('owner=dev_ops', op['args']['reason'])
