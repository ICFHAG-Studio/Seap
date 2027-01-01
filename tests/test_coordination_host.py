"""Disposable, subprocess-safe Host for coordination integration tests only."""
import json
import os
from dataclasses import asdict, replace
from pathlib import Path

from pipeline.coordination import HoldRef, Identity, ResumeReceipt, Snapshot


class FileHost:
    # A single controller DB serializes writers. Tests simulate independent
    # host changes explicitly; this is not a production adapter.
    def __init__(self, path):
        self.path = Path(path)

    def read(self):
        return json.loads(self.path.read_text(encoding='utf-8'))

    def write(self, data):
        tmp = self.path.with_suffix('.new')
        tmp.write_text(json.dumps(data), encoding='utf-8')
        tmp.replace(self.path)

    def authorize(self, action, source, scope, topic, choice, wait):
        if choice not in ('standard', 'alternate') or not source.reference.startswith('signed:'):
            return False
        if action == 'answer':
            return source.principal == wait.owner
        # Example: task principal cannot authorize a project-wide decision.
        return source.principal == 'project_owner' or (scope.task == 'T' and source.principal == 'task_owner')

    def delivery_status(self, key):
        return key in self.read()['deliveries']

    def deliver(self, key, wait):
        data = self.read()
        if key in data['deliveries'] or asdict(wait.ref) not in data['holds'] or asdict(wait.identity) != data['identity']:
            return
        data['deliveries'][key] = {'owner': wait.owner, 'ref': asdict(wait.ref)}
        self.write(data)
        if os.environ.get('COORDINATION_CRASH') == 'deliver':
            os._exit(73)

    def snapshot(self, ref):
        data = self.read()
        return Snapshot(data['token'], Identity(**data['identity']), tuple(HoldRef(**h) for h in data['holds']),
                        data['eligible'], data['blocked'], data['active'])

    def resume_receipt(self, key):
        result = self.read()['receipts'].get(key)
        if result is not None:
            return ResumeReceipt(result['state'], Identity(**result['actual']) if result['actual'] else None)
        return None

    def compare_and_resume(self, expected, request):
        data = self.read()
        if request.key in data['receipts']:
            return
        if self.snapshot(request.wait.ref) != expected:
            data['receipts'][request.key] = {'state': 'REJECTED', 'actual': None}
        else:
            assert expected.holds == (request.wait.ref,) and expected.eligible and not expected.blocked and not expected.active
            actual = replace(request.wait.identity, run='later')
            state = data.get('result', 'STARTED')
            data['receipts'][request.key] = {'state': state, 'actual': asdict(actual) if state == 'STARTED' else None}
            data['landed_answers'].append(asdict(request))
            data.update(eligible=False, active=True, holds=[], token=data['token'] + '+')
        self.write(data)
        if os.environ.get('COORDINATION_CRASH') == 'resume':
            os._exit(74)


def host_factory():
    return FileHost(os.environ['COORDINATION_TEST_HOST'])
