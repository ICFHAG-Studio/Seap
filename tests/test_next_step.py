import json
from pathlib import Path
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
