import json
import os
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import asdict, replace
from pathlib import Path
from threading import Barrier
from unittest.mock import Mock

from pipeline.coordination import (
    Answer, Coordination, Decision, HoldRef, Identity, ResumeReceipt, Scope, Source, Wait, owner_for,
)
from test_coordination_host import FileHost


class CoordinationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.database = self.root / 'coordination.db'
        self.host = FileHost(self.root / 'host.json')
        self.ref = HoldRef('P', 'B', 'T', 'hold', 1)
        self.identity = Identity('P', 'B', 'T', 'R', 'W', 'C', 'tree', 'remaining', epic='E')
        self.wait = Wait(self.ref, self.identity, 'design', 'strategy', ('standard', 'alternate'))
        self.response = Answer('answer1', self.ref, Source('architect', 'signed:reply'), 'standard')
        self.source = Source('project_owner', 'signed:record')
        self.now = 10
        self.controller = self.restart()
        self.host.write(dict(token='0', identity=asdict(self.identity), holds=[asdict(self.ref)],
                             eligible=True, active=False, blocked=False, deliveries={}, receipts={}, landed_answers=[]))

    def restart(self):
        return Coordination(self.database, self.host, clock=lambda: self.now)

    def mutate_host(self, **changes):
        data = self.host.read()
        data.update(changes)
        data['token'] += '+'
        self.host.write(data)

    def ready(self):
        self.assertEqual(self.controller.park(self.wait), 'PARKED')
        self.assertEqual(self.controller.answer(self.response), 'ANSWERED')

    def cli(self, command, value=None, *, apply=False, crash=None, valid_host=True):
        env = os.environ.copy()
        env['PYTHONPATH'] = str(Path(__file__).parent) + os.pathsep + env.get('PYTHONPATH', '')
        env['COORDINATION_TEST_HOST'] = str(self.host.path)
        env.pop('COORDINATION_CRASH', None)
        if crash:
            env['COORDINATION_CRASH'] = crash
        args = [sys.executable, '-B', '-m', 'pipeline.coordination', '--db', str(self.database),
                '--host', 'test_coordination_host:host_factory' if valid_host else 'nonexistent:factory']
        if apply:
            args.append('--apply')
        args.append(command)
        if value is not None:
            event = self.root / 'event.json'
            event.write_text(json.dumps(asdict(value)), encoding='utf-8')
            args.append(str(event))
        return subprocess.run(args, cwd=Path(__file__).resolve().parents[1], env=env,
                              capture_output=True, text=True, timeout=20)

    def result(self, command, value=None, **kwargs):
        completed = self.cli(command, value, **kwargs)
        self.assertEqual(completed.returncode, 0, (completed.stdout, completed.stderr))
        return json.loads(completed.stdout)

    def test_technical_waits_route_to_specialists(self):
        self.assertEqual(owner_for('dependency'), 'orchestrator')
        self.assertEqual(owner_for('design'), 'architect')
        self.assertEqual(owner_for('evidence'), 'qa_engineer')
        self.assertEqual(owner_for('infrastructure'), 'dev_ops')
        self.assertEqual(owner_for('operator_choice'), 'human')
        with self.assertRaises(ValueError):
            owner_for('unknown')

    def test_idle_and_read_only_do_not_call_host(self):
        host = Mock()
        manager = Coordination(self.database, host)
        self.assertEqual(manager.pending(), {'delivery': (), 'resume': ()})
        self.assertIsNone(manager.status(self.ref))
        self.assertEqual(manager.resume(self.ref), 'STALE')
        self.assertFalse(self.database.exists())
        self.assertEqual(manager.park(self.wait), 'PARKED')
        self.assertEqual(manager.resume(self.ref), 'UNANSWERED')
        self.assertEqual(manager.pending(), {'delivery': (self.ref,), 'resume': ()})
        self.assertEqual(host.mock_calls, [])

    def test_cli_preview_apply_and_restart_after_real_process_death(self):
        self.assertEqual(self.result('park', self.wait, valid_host=False),
                         {'status': 'PREVIEW', 'operation': 'park', 'owner': 'architect'})
        self.assertFalse(self.database.exists())
        self.assertEqual(self.result('park', self.wait, apply=True), {'status': 'PARKED'})
        self.assertEqual(self.cli('deliver', self.ref, apply=True, crash='deliver').returncode, 73)
        self.assertFalse(self.restart().status(self.ref).delivered)
        self.assertEqual(self.result('deliver', self.ref, apply=True, crash='deliver'), {'status': 'DELIVERED'})
        self.assertEqual(list(self.host.read()['deliveries'].values()),
                         [{'owner': 'architect', 'ref': asdict(self.ref)}])
        self.assertEqual(self.result('answer', self.response, apply=True), {'status': 'ANSWERED'})
        self.assertEqual(self.result('resume', self.ref, valid_host=False)['status'], 'PREVIEW')
        self.assertEqual(self.host.read()['landed_answers'], [])
        self.assertEqual(self.cli('resume', self.ref, apply=True, crash='resume').returncode, 74)
        self.assertEqual(self.restart().status(self.ref).state, 'open')
        self.assertEqual(self.restart().pending()['resume'], (self.ref,))
        self.assertEqual(self.result('resume', self.ref, apply=True, crash='resume'), {'status': 'RESUMED'})
        status = self.result('status', self.ref, valid_host=False)
        self.assertEqual((status['state'], status['receipt'], status['actual']['run']), ('resumed', 'STARTED', 'later'))
        self.assertEqual(self.result('pending', valid_host=False), {'delivery': [], 'resume': []})
        landed, = self.host.read()['landed_answers']
        self.assertEqual((landed['answer_event'], landed['choice']), (self.response.event, 'standard'))
        self.assertEqual(status['operation'], landed['key'])

    def test_duplicate_answers_stale_generations_and_tombstones(self):
        self.ready()
        c = self.restart()
        self.assertEqual(c.park(self.wait), 'DUPLICATE')
        self.assertEqual(c.answer(self.response), 'DUPLICATE')
        with self.assertRaisesRegex(ValueError, 'event reused'):
            c.answer(replace(self.response, choice='alternate'))
        self.assertEqual(c.answer(replace(self.response, event='other')), 'ALREADY_ANSWERED')
        with self.assertRaisesRegex(ValueError, 'version reused'):
            c.park(replace(self.wait, topic='elsewhere'))
        next_ref = replace(self.ref, version=2)
        self.assertEqual(c.park(replace(self.wait, ref=next_ref)), 'PARKED')
        self.assertEqual(c.resume(self.ref), 'STALE')
        self.assertEqual(c.deliver(self.ref), 'STALE')
        self.assertEqual(c.answer(replace(self.response, event='late-answer')), 'STALE')
        self.assertEqual(c.resume(next_ref), 'UNANSWERED')
        future = replace(self.ref, version=4)
        self.assertEqual(c.retire(future), 'RETIRED')
        self.assertEqual(c.park(replace(self.wait, ref=future)), 'STALE')
        self.assertEqual(c.park(replace(self.wait, ref=replace(self.ref, version=3))), 'STALE')
        self.assertEqual(c.park(self.wait), 'STALE')
        self.assertEqual(c.pending(), {'delivery': (), 'resume': ()})

    def test_denies_wrong_owner_and_unapproved_choice(self):
        c = self.controller
        c.park(self.wait)
        self.assertEqual(c.answer(replace(self.response, source=Source('human', 'signed:reply'))), 'DENIED')
        self.assertEqual(c.answer(replace(self.response, event='bad-choice', choice='skip-evidence')), 'DENIED')
        self.assertEqual(c.resume(self.ref), 'UNANSWERED')
        self.assertEqual(c.answer(replace(self.response, event='valid')), 'ANSWERED')
        self.assertEqual(c.resume(self.ref), 'RESUMED')

    def test_multiple_local_or_host_holds_refuse_resume(self):
        self.ready()
        other = replace(self.ref, hold='other')
        c = self.controller
        c.park(replace(self.wait, ref=other))
        self.assertEqual(c.resume(self.ref), 'MULTIPLE_WAITS')
        c.retire(other)
        self.mutate_host(holds=[asdict(self.ref), asdict(other)])
        self.assertEqual(c.resume(self.ref), 'HOST_CHANGED')
        self.assertEqual(self.host.read()['landed_answers'], [])
        self.mutate_host(holds=[asdict(self.ref)])
        self.assertEqual(c.resume(self.ref), 'RESUMED')

    def test_host_blockers_active_ineligible_or_drift(self):
        self.ready()
        for field, changed, original in [('active', True, False), ('blocked', True, False), ('eligible', False, True)]:
            with self.subTest(field=field):
                self.mutate_host(**{field: changed})
                self.assertEqual(self.restart().resume(self.ref), 'HOST_NOT_READY')
                self.mutate_host(**{field: original})
        for field in ('workspace', 'commit', 'tree', 'run', 'remaining_check', 'epic'):
            with self.subTest(field=field):
                self.mutate_host(identity=asdict(replace(self.identity, **{field: 'changed'})))
                self.assertEqual(self.restart().resume(self.ref), 'HOST_CHANGED')
        self.assertEqual(self.host.read()['landed_answers'], [])
        self.mutate_host(identity=asdict(self.identity))
        self.assertEqual(self.restart().resume(self.ref), 'RESUMED')

    def test_delivery_unconfirmed_is_retried_using_original_key(self):
        self.controller.park(self.wait)
        original = self.host.deliver
        self.host.deliver = Mock()
        self.assertEqual(self.controller.deliver(self.ref), 'DELIVERY_PENDING')
        key, wait = self.host.deliver.call_args.args
        self.host.deliver = Mock(side_effect=original)
        self.assertEqual(self.restart().deliver(self.ref), 'DELIVERED')
        self.host.deliver.assert_called_once_with(key, wait)
        self.assertEqual(self.restart().deliver(self.ref), 'DELIVERED')
        self.host.deliver.assert_called_once()

    def test_stale_delivery_is_suppressed_even_before_repark_event_arrives(self):
        self.controller.park(self.wait)
        next_ref = replace(self.ref, version=2)
        self.mutate_host(holds=[asdict(next_ref)])
        self.assertEqual(self.controller.deliver(self.ref), 'DELIVERY_PENDING')
        self.assertEqual(self.host.read()['deliveries'], {})
        self.controller.park(replace(self.wait, ref=next_ref))
        self.assertEqual(self.controller.deliver(self.ref), 'STALE')
        self.assertEqual(self.controller.deliver(next_ref), 'DELIVERED')
        delivery, = self.host.read()['deliveries'].values()
        self.assertEqual(delivery['ref'], asdict(next_ref))

    def test_cas_refuses_race_between_snapshot_and_write(self):
        self.ready()
        original = self.host.compare_and_resume

        def race(expected, request):
            self.mutate_host(active=True)
            original(expected, request)

        self.host.compare_and_resume = race
        self.assertEqual(self.controller.resume(self.ref), 'CAS_REJECTED')
        self.assertEqual(self.host.read()['landed_answers'], [])
        self.host.compare_and_resume = original
        self.mutate_host(active=False)
        self.assertEqual(self.restart().resume(self.ref), 'RESUMED')
        self.assertEqual(len(self.host.read()['receipts']), 2)

    def test_landing_is_not_later_run_and_old_intent_reconciles_after_repark(self):
        self.ready()
        self.mutate_host(result='LANDED')
        self.assertEqual(self.controller.resume(self.ref), 'AWAITING_RUN')
        op = self.controller.status(self.ref).operation
        next_ref = replace(self.ref, version=2)
        next_identity = replace(self.identity, run='claimed-not-started')
        self.controller.park(replace(self.wait, ref=next_ref, identity=next_identity))
        self.controller.answer(replace(self.response, event='second', ref=next_ref))
        self.mutate_host(identity=asdict(next_identity), holds=[asdict(next_ref)], eligible=True, active=False)
        self.assertEqual(self.restart().resume(next_ref), 'AWAITING_RUN')
        self.assertEqual(self.restart().resume(self.ref), 'AWAITING_RUN')
        before = self.restart().status(self.ref)
        self.assertEqual((before.state, before.operation, before.receipt, before.actual),
                         ('superseded', op, 'LANDED', None))
        self.assertIn(self.ref, self.restart().pending()['resume'])
        self.assertEqual(len(self.host.read()['landed_answers']), 2)
        data = self.host.read()
        data['receipts'][op] = dict(state='REJECTED', actual=None)
        self.host.write(data)
        with self.assertRaisesRegex(ValueError, 'regressed'):
            self.restart().resume(self.ref)
        data['receipts'][op] = dict(state='STARTED', actual=asdict(replace(self.identity, run='R-invalid', tree='bad')))
        self.host.write(data)
        with self.assertRaisesRegex(ValueError, 'unrelated'):
            self.restart().resume(self.ref)
        data['receipts'][op]['actual'] = asdict(replace(self.identity, run='later'))
        self.host.write(data)
        self.assertEqual(self.restart().resume(self.ref), 'RESUMED')
        self.assertEqual(self.restart().status(self.ref).state, 'superseded')
        self.assertEqual(self.restart().resume(next_ref), 'AWAITING_RUN')

    def test_pending_or_missing_receipt_is_not_new_dispatch(self):
        self.ready()
        self.mutate_host(result='PENDING')
        self.assertEqual(self.controller.resume(self.ref), 'AWAITING_RECEIPT')
        next_ref = replace(self.ref, version=2)
        next_identity = replace(self.identity, run='later-claim')
        self.controller.park(replace(self.wait, ref=next_ref, identity=next_identity))
        self.controller.answer(replace(self.response, event='second', ref=next_ref))
        self.mutate_host(identity=asdict(next_identity), holds=[asdict(next_ref)], eligible=True, active=False)
        self.assertEqual(self.restart().resume(next_ref), 'MULTIPLE_WAITS')
        self.assertEqual(self.restart().resume(self.ref), 'AWAITING_RECEIPT')
        self.mutate_host(receipts={})
        self.assertEqual(self.restart().resume(self.ref), 'RECEIPT_LOST')
        self.assertEqual(self.restart().resume(next_ref), 'MULTIPLE_WAITS')
        self.assertEqual(len(self.host.read()['landed_answers']), 1)

    def test_repark_between_preparation_and_resume_io(self):
        self.ready()
        original = self.controller._db
        next_ref = replace(self.ref, version=2)
        calls = 0

        @contextmanager
        def interleave(write=False):
            nonlocal calls
            calls += 1
            if calls == 2:
                self.restart().park(replace(self.wait, ref=next_ref))
                self.mutate_host(holds=[asdict(next_ref)])
            with original(write) as con:
                yield con

        self.controller._db = interleave
        self.assertEqual(self.controller.resume(self.ref), 'STALE')
        self.assertEqual(self.host.read()['landed_answers'], [])

    def test_concurrent_controllers_only_deliver_and_resume_once(self):
        self.ready()
        for method, expected in [('deliver', 'DELIVERED'), ('resume', 'RESUMED')]:
            barrier = Barrier(6)

            def invoke(_):
                barrier.wait(timeout=10)
                return getattr(self.restart(), method)(self.ref)

            with ThreadPoolExecutor(max_workers=6) as pool:
                self.assertEqual(list(pool.map(invoke, range(6))), [expected] * 6)
        self.assertEqual(len(self.host.read()['deliveries']), 1)
        self.assertEqual(len(self.host.read()['landed_answers']), 1)

    def decision(self, scope=None, **changes):
        value = Decision('d1', scope or self.identity.scope, self.source, self.wait.topic, 'standard', 20)
        return replace(value, **changes)

    def test_decision_authority_and_scope(self):
        c = self.controller
        broad = self.decision(Scope('P'), source=Source('task_owner', 'signed:reply'))
        self.assertEqual(c.record_decision(broad), 'DENIED')
        scopes = [Scope('P'), Scope('P', epic='E'), Scope('P', 'E', 'B', 'T'),
                  replace(self.identity.scope, run=None), self.identity.scope]
        for idx, scope in enumerate(scopes):
            self.assertEqual(c.record_decision(self.decision(scope, id=str(idx))), 'RECORDED')
        self.assertEqual([d.scope for d in c.applicable_decisions(self.wait)], scopes)
        for field, expected in [('project', scopes[:0]), ('epic', scopes[:1]), ('task', scopes[:2]),
                                ('board', scopes[:2]), ('tree', scopes[:3]), ('commit', scopes[:3]), ('run', scopes[:4])]:
            ident = replace(self.identity, **{field: 'other'})
            ref = replace(self.ref, project=ident.project, board=ident.board, task=ident.task)
            self.assertEqual([d.scope for d in c.applicable_decisions(replace(self.wait, ref=ref, identity=ident))], expected)
        self.assertEqual(c.applicable_decisions(replace(self.wait, topic='different')), ())
        self.assertEqual(c.applicable_decisions(replace(self.wait, choices=('alternate',))), ())
        c.park(self.wait)
        self.assertEqual(self.restart().resume(self.ref), 'RESUMED')
        landed, = self.host.read()['landed_answers']
        self.assertEqual(landed['decision']['id'], '0')
        self.assertIsNone(landed['answer_event'])
        self.assertEqual(landed['wait']['identity']['remaining_check'], 'remaining')

    def test_decision_conflict_revocation_expiry_and_current_authorization(self):
        c = self.controller
        c.park(self.wait)
        d = self.decision()
        self.assertEqual(c.record_decision(d), 'RECORDED')
        self.assertEqual(c.record_decision(d), 'DUPLICATE')
        with self.assertRaisesRegex(ValueError, 'ID reused'):
            c.record_decision(replace(d, choice='alternate'))
        self.assertEqual(c.record_decision(replace(d, id='d2', choice='alternate')), 'RECORDED')
        self.assertEqual(c.resume(self.ref), 'DECISION_CONFLICT')
        self.assertEqual(c.revoke_decision('d2', Source('architect', 'signed:reply')), 'DENIED')
        self.assertEqual(c.revoke_decision('d2', self.source), 'REVOKED')
        original = self.host.authorize
        self.host.authorize = lambda action, *args: False if action == 'reuse' else original(action, *args)
        self.assertEqual(c.resume(self.ref), 'DENIED')
        self.host.authorize = original
        self.mutate_host(blocked=True)
        self.assertEqual(c.resume(self.ref), 'HOST_NOT_READY')
        self.now = d.expires_at
        self.mutate_host(blocked=False)
        self.assertEqual(self.restart().resume(self.ref), 'RESOLUTION_CHANGED')
        self.assertEqual(self.restart().resume(self.ref), 'UNANSWERED')
        self.assertEqual(c.record_decision(replace(d, id='expired')), 'EXPIRED')
        self.assertEqual(self.host.read()['landed_answers'], [])

    def test_revocation_or_answer_invalidates_prepared_reuse(self):
        c = self.controller
        c.park(self.wait)
        d = self.decision()
        c.record_decision(d)
        self.mutate_host(blocked=True)
        self.assertEqual(c.resume(self.ref), 'HOST_NOT_READY')
        self.assertEqual(self.restart().revoke_decision(d.id, self.source), 'REVOKED')
        self.assertEqual(c.record_decision(d), 'DUPLICATE')
        self.mutate_host(blocked=False)
        self.assertEqual(c.resume(self.ref), 'RESOLUTION_CHANGED')
        c.record_decision(replace(d, id='new'))
        self.mutate_host(blocked=True)
        self.assertEqual(c.resume(self.ref), 'HOST_NOT_READY')
        self.assertEqual(self.restart().answer(replace(self.response, choice='alternate')), 'ANSWERED')
        self.mutate_host(blocked=False)
        self.assertEqual(c.resume(self.ref), 'RESOLUTION_CHANGED')
        self.assertEqual(c.resume(self.ref), 'RESUMED')
        landed, = self.host.read()['landed_answers']
        self.assertEqual(landed['choice'], 'alternate')
        self.assertIsNone(landed['decision'])
