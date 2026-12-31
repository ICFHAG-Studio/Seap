"""Opt-in bridge tests on disposable Hermes and SEAP SQLite stores."""
from contextlib import closing, redirect_stdout
from dataclasses import asdict, replace
import importlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from integrations.hermes.coordination import bridge, native
from pipeline import resource_queue
from pipeline.coordination import Answer, HoldRef, Identity, Source


ROOT = os.environ.get('SEAP_TEST_HERMES_ROOT')
SCRATCH = os.environ.get('SEAP_TEST_SCRATCH')


class FixturePolicy:
    def __init__(self):
        self.orders = {}
        self.answers = {}
        self.resolver_id = 'authenticated-reviewer'
        self.work = None
        self.actual = None

    def park_order(self, reference):
        return self.orders.get(reference)

    def current(self, task):
        return self.work

    def resolver(self, wait):
        return self.resolver_id

    def authenticated_answer(self, inbox, reference):
        record = self.answers.get(reference)
        if record and record[0] == inbox:
            return record[1]
        return None

    def attest_run(self, park, run):
        return self.actual

    def prior_worker_exited(self, park):
        # Synthetic claim-only runs never spawn except where explicitly registered.
        return True


@unittest.skipUnless(ROOT, 'opt in with SEAP_TEST_HERMES_ROOT')
class HermesBridgeTests(unittest.TestCase):
    def setUp(self):
        self.assertTrue(SCRATCH and Path(SCRATCH).is_dir(), 'set disposable SEAP_TEST_SCRATCH')
        self.lab = Path(self.enterContext(tempfile.TemporaryDirectory(dir=SCRATCH))).resolve()
        env = {key: value for key, value in os.environ.items()
               if not key.startswith(('HERMES_', 'SEAP_'))}
        env['HERMES_HOME'] = str(self.lab / 'home')
        self.enterContext(patch.dict(os.environ, env, clear=True))
        self.kb = importlib.import_module('hermes_cli.kanban_db')
        self.assertEqual(Path(self.kb.__file__).resolve(),
                         Path(ROOT).resolve() / 'hermes_cli' / 'kanban_db.py')
        self.db = self.lab / 'fixture.db'
        connect = importlib.import_module('hermes_cli.kanban_db_connect').connect
        self.conn = self.enterContext(closing(connect(self.db)))
        self.workspace = self.lab / 'workspace'
        self.workspace.mkdir()
        self.assignment = native.Assignment('worker', str(self.workspace))
        self.task = self.kb.create_task(self.conn, title='synthetic', assignee='worker',
                                       workspace_kind='dir', workspace_path=str(self.workspace))
        self.target = native.BoardTarget('fixture-instance', self.db)
        self.policy = FixturePolicy()
        self.shared = self.lab / 'shared.db'
        self.host = self.restart()

    def restart(self):
        board = native.NativeBoard(hermes_root=Path(ROOT), board='fixture',
                                   resolve_board=lambda _: self.target)
        return bridge.HermesHost(board, self.lab / 'waits.db', self.lab / 'bridge.db',
                                 self.policy, shared=self.shared)

    def claim(self):
        return self.kb.claim_task(self.conn, self.task, claimer='fixture',
                                  expect_assignee='worker').current_run_id

    def order(self, ticket=None, reference='park-event'):
        started = self.claim()
        identity = Identity('project', 'fixture', self.task, str(started), str(self.workspace),
                            'candidate-commit', 'candidate-tree', 'remaining-check')
        self.policy.work = bridge.Work('rev-1', identity, self.assignment, (), False)
        self.policy.orders[reference] = bridge.ParkOrder(
            identity, self.assignment, 'infrastructure' if ticket else 'design',
            'fixture-topic', ('continue',), ticket)

    def park(self, ticket=None, reference='park-event'):
        self.order(ticket, reference)
        result = self.host.park(reference)
        self.assertEqual(result.status, 'DELIVERED')
        return result.ref

    def answer(self, ref, reference='auth-answer', event='answer-event', choice='continue'):
        inbox = self.host.inbox(ref)
        self.assertIsNotNone(inbox)
        answer = Answer(event, ref, Source(inbox.resolver, reference), choice)
        self.policy.answers[reference] = (inbox, answer)
        return answer

    def transitions(self):
        return [ev[0] for ev in self.conn.execute(
            "SELECT kind FROM task_events WHERE task_id=? AND kind IN ('scheduled', 'unblocked') ORDER BY id",
            (self.task,))]

    def test_route_after_recurrent_input_preserves_history(self):
        from integrations.hermes.coordination.routing import park_checkpoint
        self.order()
        identity = replace(self.policy.work.identity, commit='a'*40, tree='b'*40)
        self.policy.work = replace(self.policy.work, identity=identity)
        self.policy.orders['park-event'] = replace(self.policy.orders['park-event'],
                                                   identity=identity, topic=identity.remaining_check)
        self.conn.execute("UPDATE tasks SET block_kind='needs_input', block_recurrences=25 WHERE id=?",
                          (self.task,))
        self.conn.commit()
        self.assertEqual(self.kb._route_block('needs_input', 'different issue', 'ready',
                                              prev_kind='needs_input', prev_recurrences=25)[0], 'triage')
        event = dict(identity=asdict(identity), criteria={identity.remaining_check: 'BLOCKED'},
                     condition='ruling', method='control', evidence='report', mode='AUTOMATED',
                     missing=[], cause='environment')
        self.assertEqual(park_checkpoint(self.host, 'park-event', event).status, 'DENIED')
        event['cause'] = 'design'
        self.assertEqual(park_checkpoint(self.host, 'park-event', event).status, 'DELIVERED')
        self.assertEqual(self.transitions(), ['scheduled'])
        self.assertEqual(tuple(self.conn.execute('SELECT status, block_recurrences FROM tasks WHERE id=?',
                                                 (self.task,)).fetchone()), ('scheduled', 25))

    def test_parked_worker_must_exit_before_release(self):
        self.order()
        run = int(self.policy.work.identity.run)
        with subprocess.Popen([sys.executable, '-B', '-c', 'import sys; sys.stdin.read()'],
                              stdin=subprocess.PIPE, cwd=self.lab) as worker:
            dispatch = importlib.import_module('hermes_cli.kanban_db_dispatch')
            dispatch._set_worker_pid(self.conn, self.task, worker.pid, run_id=run, claim_lock='fixture')
            ref = self.host.park('park-event').ref
            self.assertIsNotNone(ref)
            self.assertIsNone(self.kb.get_task(self.conn, self.task).worker_pid)
            self.host = self.restart()

            def exited(park):
                self.assertEqual((park.task_id, park.run_id), (self.task, run))
                return worker.poll() == 0

            self.policy.prior_worker_exited = lambda park: None
            self.answer(ref)
            self.assertTrue(self.host.snapshot(ref).active)
            self.assertEqual(self.host.answer(ref, 'auth-answer'), 'HOST_NOT_READY')
            self.policy.prior_worker_exited = exited
            self.assertIsNone(worker.poll())
            self.assertEqual(self.host.recover(ref), 'HOST_NOT_READY')
            self.assertEqual(self.transitions(), ['scheduled'])
            self.assertIsNone(self.kb.claim_task(self.conn, self.task, claimer='fixture'))
            worker.communicate(timeout=5)
            self.assertEqual(worker.returncode, 0)
            self.assertEqual(self.host.recover(ref), 'AWAITING_RUN')
            self.assertEqual(self.transitions(), ['scheduled', 'unblocked'])

    def test_prior_exit_observation_is_rechecked_at_native_veto(self):
        ref = self.park()
        self.answer(ref)
        release = self.host.board.release

        def lose_exit_evidence(receipt, *, authorize):
            self.policy.prior_worker_exited = lambda park: None
            return release(receipt, authorize=authorize)

        with patch.object(self.host.board, 'release', side_effect=lose_exit_evidence):
            self.assertEqual(self.host.answer(ref, 'auth-answer'), 'AWAITING_RECEIPT')
        self.assertEqual(self.transitions(), ['scheduled'])
        self.policy.prior_worker_exited = lambda park: True
        self.assertEqual(self.restart().recover(ref), 'AWAITING_RECEIPT')

    def test_landed_predecessor_without_spawn_does_not_block_next_park(self):
        old = self.park()
        self.answer(old)
        self.assertEqual(self.host.answer(old, 'auth-answer'), 'AWAITING_RUN')
        prior = self.host.coordination.status(old)
        new = self.park(reference='park-B')  # Native claim, no worker registered or spawned.
        self.host = self.restart()
        self.answer(new, reference='answer-B', event='event-B')
        self.assertEqual(self.host.answer(new, 'answer-B'), 'AWAITING_RUN')
        self.assertEqual(self.host.observe_run(old), 'AWAITING_RUN')
        self.assertEqual(self.host.coordination.status(old), replace(prior, state='superseded'))
        self.assertEqual(self.transitions(), ['scheduled', 'unblocked', 'scheduled', 'unblocked'])

    def test_trusted_answer_lands_once_and_restart_attests_distinct_run(self):
        ref = self.park()
        self.assertEqual(self.host.answer(ref, 'unverified-board-comment'), 'DENIED')
        self.assertEqual(self.transitions(), ['scheduled'])
        inbox = self.host.inbox(ref)
        self.host = self.restart()
        self.assertEqual(self.host.inbox(ref), inbox)
        self.answer(ref)
        self.assertEqual(self.host.answer(ref, 'auth-answer'), 'AWAITING_RUN')
        self.assertEqual(self.transitions(), ['scheduled', 'unblocked'])
        self.assertEqual(self.host.answer(ref, 'auth-answer'), 'DUPLICATE')
        self.assertEqual(self.host.observe_run(ref), 'AWAITING_RUN')
        run = self.claim()
        self.assertEqual(self.host.observe_run(ref), 'AWAITING_RUN')
        dispatch = importlib.import_module('hermes_cli.kanban_db_dispatch')
        dispatch._set_worker_pid(self.conn, self.task, os.getpid(), run_id=run, claim_lock='fixture')
        self.host = self.restart()
        expected = replace(inbox.wait.identity, run=str(run))
        self.policy.actual = replace(expected, remaining_check='wrong-check')
        self.assertEqual(self.host.observe_run(ref), 'AWAITING_RUN')
        self.policy.actual = expected
        self.assertEqual(self.host.observe_run(ref), 'RESUMED')
        self.assertEqual(self.host.coordination.status(ref).actual, expected)
        self.assertEqual(self.transitions(), ['scheduled', 'unblocked'])
        self.assertEqual(self.restart().observe_run(ref), 'RESUMED')

    def test_lost_native_acknowledgement_stays_pending_without_retry(self):
        ref = self.park()
        self.answer(ref)
        release = self.host.board.release

        def lose_ack(*args, **kwargs):
            release(*args, **kwargs)
            raise native.Unconfirmed('synthetic lost release acknowledgement')

        with patch.object(self.host.board, 'release', side_effect=lose_ack):
            self.assertEqual(self.host.answer(ref, 'auth-answer'), 'AWAITING_RECEIPT')
        before = self.host.coordination.status(ref)
        self.assertEqual(before.receipt, 'PENDING')
        self.host = self.restart()
        with patch.object(self.host.board, 'release', side_effect=AssertionError('unexpected retry')):
            self.assertEqual(self.host.recover(ref), 'AWAITING_RECEIPT')
            self.assertEqual(self.host.observe_run(ref), 'AWAITING_RECEIPT')
        self.assertEqual(self.host.coordination.status(ref), before)
        self.assertEqual(self.transitions(), ['scheduled', 'unblocked'])
        self.order(reference='next-park')
        self.assertEqual(self.host.park('next-park'), bridge.ParkResult('PARK_PENDING'))
        self.assertEqual(self.host.coordination.status(ref), before)
        self.assertEqual(self.transitions(), ['scheduled', 'unblocked'])

    def test_lost_park_acknowledgement_is_not_replayed_or_adopted(self):
        self.order()
        park = self.host.board.park

        def lose_ack(*args, **kwargs):
            park(*args, **kwargs)
            raise native.Unconfirmed('synthetic lost park acknowledgement')

        with patch.object(self.host.board, 'park', side_effect=lose_ack):
            self.assertEqual(self.host.park('park-event'), bridge.ParkResult('PARK_PENDING'))
        self.host = self.restart()
        with patch.object(self.host.board, 'park', side_effect=AssertionError('unexpected retry')):
            self.assertEqual(self.host.park('park-event'), bridge.ParkResult('PARK_PENDING'))
        self.assertEqual(self.transitions(), ['scheduled'])
        self.assertEqual(self.host.coordination.pending(), {'delivery': (), 'resume': ()})

    def test_resource_condition_is_rechecked_and_does_not_claim(self):
        request = resource_queue.request(self.shared, 'ticket', 'waiter', 'build',
                                         str(self.workspace), apply=True)
        ticket = bridge.ResourceTicket('ticket', request['generation'], 'waiter', 'build', 'continue')
        ref = self.park(ticket)
        event, = resource_queue.events(self.shared)
        self.answer(ref)
        self.assertEqual(self.host.answer(ref, 'auth-answer'), 'DENIED')
        self.assertEqual(self.host.resource_ready(ref, event['id'] + 1), 'NO_MATCH')
        self.assertEqual(self.host.resource_ready(ref, event['id']), 'AWAITING_RUN')
        self.assertTrue(resource_queue.ready(self.shared, 'ticket', 'waiter', 'build'))
        self.assertEqual(self.transitions(), ['scheduled', 'unblocked'])

    def test_ready_event_before_resolver_delivery_can_be_replayed(self):
        request = resource_queue.request(self.shared, 'ticket', 'waiter', 'build',
                                         str(self.workspace), apply=True)
        self.order(bridge.ResourceTicket('ticket', request['generation'], 'waiter', 'build', 'continue'))
        self.policy.resolver_id = None
        result = self.host.park('park-event')
        self.assertEqual(result.status, 'DELIVERY_PENDING')
        ref = result.ref
        event, = resource_queue.events(self.shared)
        self.assertEqual(self.host.resource_ready(ref, event['id']), 'DELIVERY_PENDING')
        self.assertFalse(self.host.coordination.status(ref).answered)
        self.assertEqual(self.transitions(), ['scheduled'])
        self.host = self.restart()
        self.policy.resolver_id = 'devops-fixture'
        self.assertEqual(self.host.recover(ref), 'DELIVERED')
        self.assertEqual(self.host.resource_ready(ref, event['id']), 'AWAITING_RUN')
        self.assertEqual(self.host.resource_ready(ref, event['id']), 'AWAITING_RUN')
        self.assertEqual(resource_queue.events(self.shared), [event])
        self.assertTrue(resource_queue.ready(self.shared, 'ticket', 'waiter', 'build'))
        self.assertEqual(self.transitions(), ['scheduled', 'unblocked'])

    def test_retained_answer_for_old_inbox_cannot_resume_a_new_generation(self):
        old = self.park()
        answer = self.answer(old)
        old_inbox = self.host.inbox(old)
        self.assertTrue(self.kb.unblock_task(self.conn, self.task))  # foreign/manual transition
        new = self.park(reference='new-park-event')
        inbox = self.host.inbox(new)
        self.assertGreater(new.version, old.version)
        self.assertNotEqual(inbox.key, old_inbox.key)
        self.assertEqual(self.host.answer(new, answer.source.reference), 'DENIED')
        self.assertEqual(self.host.answer(old, answer.source.reference), 'STALE')
        self.assertEqual(self.host.park('park-event').status, 'HOST_CHANGED')
        self.assertEqual(self.transitions(), ['scheduled', 'unblocked', 'scheduled'])

    def test_external_holds_candidate_and_resolver_are_rechecked(self):
        ref = self.park()
        self.answer(ref)
        work = self.policy.work
        self.policy.work = replace(work, other_holds=(replace(ref, hold='operator-hold'),))
        self.assertEqual(self.host.answer(ref, 'auth-answer'), 'HOST_CHANGED')
        self.policy.work = replace(work, identity=replace(work.identity, tree='other-tree'))
        self.assertEqual(self.host.recover(ref), 'RESOLUTION_CHANGED')
        self.policy.work = work
        self.policy.resolver_id = 'unrelated-reviewer'
        self.assertEqual(self.host.recover(ref), 'RESOLUTION_CHANGED')
        self.policy.resolver_id = 'authenticated-reviewer'
        self.assertEqual(self.host.recover(ref), 'AWAITING_RUN')
        self.assertEqual(self.transitions(), ['scheduled', 'unblocked'])

    def test_cancelled_resource_at_native_veto_stays_parked(self):
        request = resource_queue.request(self.shared, 'ticket', 'waiter', 'build',
                                         str(self.workspace), apply=True)
        ref = self.park(bridge.ResourceTicket('ticket', request['generation'], 'waiter', 'build', 'continue'))
        event, = resource_queue.events(self.shared)
        release = self.host.board.release

        def cancel_before_native_cas(receipt, *, authorize):
            resource_queue.request(self.shared, 'ticket', 'waiter', 'build', str(self.workspace),
                                   apply=True, cancel=True)
            return release(receipt, authorize=authorize)

        with patch.object(self.host.board, 'release', side_effect=cancel_before_native_cas):
            self.assertEqual(self.host.resource_ready(ref, event['id']), 'AWAITING_RECEIPT')
        self.assertEqual(self.restart().recover(ref), 'AWAITING_RECEIPT')
        self.assertIsNotNone(self.host.board.observe(self.task).park)
        self.assertEqual(self.transitions(), ['scheduled'])

    def test_cli_consumes_only_an_opaque_reference_and_preview_loads_no_factory(self):
        ref = self.park()
        self.answer(ref)
        path = self.lab / 'event.json'
        factory = type('FactoryModule', (), {'create': lambda: self.host})

        def invoke(*args):
            with redirect_stdout(io.StringIO()) as output:
                result = bridge.main([*args, 'answer', str(path)])
            return result, json.loads(output.getvalue())['status']

        with patch.object(bridge.importlib, 'import_module', return_value=factory) as load:
            self.assertEqual(invoke('--factory', 'operator:create'), (0, 'PREVIEW'))
            load.assert_not_called()
            path.write_text(json.dumps({'ref': asdict(ref), 'reference': 'auth-answer',
                                        'choice': 'continue'}), encoding='utf-8')
            self.assertEqual(invoke('--apply', '--factory', 'operator:create'), (2, 'ERROR'))
            load.assert_not_called()
            path.write_text(json.dumps({'ref': asdict(ref), 'reference': 'auth-answer'}), encoding='utf-8')
            self.assertEqual(invoke('--apply', '--factory', 'operator:create'), (0, 'AWAITING_RUN'))
        self.assertEqual(self.transitions(), ['scheduled', 'unblocked'])


if __name__ == '__main__':
    unittest.main()
