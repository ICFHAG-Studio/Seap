"""Disposable resource queue and coordination stores; no Hermes or Git writes."""
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from integrations.hermes.coordination.resources import QUEUE_PRINCIPAL, ResourceBinding, ResourceWake
from pipeline import flow, resource_queue
from pipeline.coordination import Coordination, HoldRef, Identity, ResumeReceipt, Snapshot, Wait


class DeterministicHost:
    def __init__(self, wait):
        self.view = Snapshot('rev-1', wait.identity, (wait.ref,), True, False, False)
        self.wait = wait
        self.receipts = {}
        self.applied = []
        self.allowed = True
        self.observe = None
        self.condition = None
        self.deliveries = set()

    def delivery_status(self, key):
        return key in self.deliveries

    def deliver(self, key, wait):
        assert wait == self.wait
        self.deliveries.add(key)

    def authorize(self, action, source, scope, topic, choice, wait):
        return (self.allowed and action == 'answer' and source.principal == QUEUE_PRINCIPAL
                and wait == self.wait and scope == wait.identity.scope and topic == wait.topic
                and choice == 'ready' and (self.condition is None or (
                    (answer := self.condition()) is not None and answer.source == source)))

    def snapshot(self, ref):
        if self.observe:
            self.observe()
        return self.view

    def resume_receipt(self, key):
        return self.receipts.get(key)

    def compare_and_resume(self, expected, request):
        assert expected == self.view and request.wait == self.wait
        assert self.authorize('answer', request.source, request.wait.identity.scope,
                              request.wait.topic, request.choice, request.wait)
        assert request.key not in self.receipts
        if self.condition is not None:
            answer = self.condition()
            assert answer is not None and request.answer_event == answer.event
        self.applied.append(request)
        actual = replace(expected.identity, run='resumed-run')
        self.view = Snapshot('rev-2', actual, (), False, False, True)
        self.receipts[request.key] = ResumeReceipt('STARTED', actual)


class ResourceWakeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.shared = root / 'shared.db'
        self.holder = root / 'holder'
        self.local = self.holder / '.seap/state/claims.db'
        self.local.parent.mkdir(parents=True)
        workspace = str(root / 'waiting-checkout')
        self.identity = Identity('project', 'board', 'task', 'parked-run', workspace,
                                 'commit', 'tree', 'remaining-build')
        self.ref = HoldRef('project', 'board', 'task', 'resource-hold', 1)
        self.wait = Wait(self.ref, self.identity, 'infrastructure', 'build-slot', ('ready',))
        self.host = DeterministicHost(self.wait)
        self.coordination = Coordination(root / 'coordination.db', self.host)
        self.assertEqual(self.coordination.park(self.wait), 'PARKED')

    def request(self, *, checkout=None, cancel=False):
        return resource_queue.request(self.shared, 'ticket-1', 'waiter', 'build',
                                      checkout or self.identity.workspace, apply=True, cancel=cancel)

    def test_queue_control_occupied_then_released(self):
        self.occupy()
        self.assertFalse(self.request()['ready'])
        self.assertEqual(resource_queue.events(self.shared), [])
        self.release()
        event, = resource_queue.events(self.shared)
        self.assertEqual(event['kind'], 'head-ready')
        self.assertTrue(resource_queue.ready(self.shared, 'ticket-1', 'waiter', 'build'))

    def occupy(self):
        flow.reserve(self.local, 'holder', ['build'], ['Assets'], ['build'], 2,
                     base='base', run='holder-run', shared=self.shared)

    def release(self):
        # Keep real attached SQLite release and outbox; substitute only Git audit evidence.
        with patch('pipeline.candidate.audit', return_value={'actual': [], 'unexpected': []}):
            flow.release(self.local, 'holder', 'holder-run', self.shared, project=self.holder,
                         process_exit='fixture: process exited')

    def wake_for(self, request):
        return (ResourceWake(self.shared, self.coordination),
                ResourceBinding(self.wait, request['ticket'], request['generation'],
                                'waiter', 'build', 'ready'))

    def test_release_wakes_once_without_consuming_queue_ticket(self):
        self.occupy()
        wake, binding = self.wake_for(self.request())
        self.assertEqual(wake.wake(1, binding), 'NO_MATCH')
        self.assertFalse(self.coordination.status(self.ref).answered)
        self.release()
        event, = resource_queue.events(self.shared)
        before = self.shared.read_bytes()
        self.assertTrue(wake.ready(event['id'], binding))
        self.host.condition = lambda: wake.condition_answer(event['id'], binding)
        self.assertEqual(wake.wake(event['id'], binding), 'RESUMED')
        self.assertEqual(wake.wake(event['id'], binding), 'STALE')
        self.assertEqual(len(self.host.applied), 1)
        self.assertEqual(self.host.applied[0].wait, self.wait)
        self.assertEqual(self.coordination.status(self.ref).actual.remaining_check, 'remaining-build')
        self.assertTrue(wake.ready(event['id'], binding))
        self.assertEqual(self.shared.read_bytes(), before)

    def test_mismatches_are_not_authorization(self):
        wake, binding = self.wake_for(self.request())
        event, = resource_queue.events(self.shared)
        for mismatch in (replace(binding, generation=2), replace(binding, ticket='other-ticket'),
                         replace(binding, owner='other-owner'), replace(binding, resource='other-slot'),
                         replace(binding, wait=replace(self.wait, identity=replace(
                             self.identity, workspace=self.identity.workspace + '-other')))):
            with self.subTest(mismatch=mismatch):
                self.assertFalse(wake.ready(event['id'], mismatch))
                self.assertEqual(wake.wake(event['id'], mismatch), 'NO_MATCH')
        self.assertFalse(self.coordination.status(self.ref).answered)
        self.assertEqual(self.host.applied, [])

    def test_cancellation_invalidates_retained_event(self):
        wake, binding = self.wake_for(self.request())
        event, = resource_queue.events(self.shared)
        self.request(cancel=True)
        self.assertEqual(resource_queue.events(self.shared), [event])
        self.assertIsNone(wake.condition_answer(event['id'], binding))
        self.assertEqual(wake.wake(event['id'], binding), 'NOT_READY')
        self.assertFalse(self.coordination.status(self.ref).answered)
        self.assertEqual(self.host.applied, [])

    def test_consumed_ticket_is_not_ready_even_with_a_retained_event(self):
        wake, binding = self.wake_for(self.request())
        event, = resource_queue.events(self.shared)
        flow.reserve(self.local, binding.owner, ['build'], ['Assets'], [binding.resource], 2,
                     base='base', run='claimer-run', shared=self.shared,
                     tickets=(binding.ticket,), checkout=self.identity.workspace)
        self.assertEqual(resource_queue.events(self.shared), [event])
        self.assertEqual(wake.wake(event['id'], binding), 'NOT_READY')
        self.assertFalse(self.coordination.status(self.ref).answered)
        self.assertEqual(self.host.applied, [])

    def test_old_park_cannot_wake_new_park(self):
        wake, binding = self.wake_for(self.request())
        new = replace(self.wait, ref=replace(self.ref, version=2))
        self.assertEqual(self.coordination.park(new), 'PARKED')
        self.host.view = replace(self.host.view, holds=(new.ref,))
        self.assertEqual(wake.wake(1, binding), 'STALE')
        self.assertFalse(self.coordination.status(new.ref).answered)
        self.assertEqual(self.host.applied, [])

    def test_changed_host_identity_does_not_answer_or_resume(self):
        wake, binding = self.wake_for(self.request())
        self.host.view = replace(self.host.view, identity=replace(self.identity, remaining_check='other'))
        self.assertEqual(wake.wake(1, binding), 'HOST_CHANGED')
        self.assertFalse(self.coordination.status(self.ref).answered)
        self.assertEqual(self.host.applied, [])

    def test_cancel_during_resume_snapshot_prevents_cas(self):
        wake, binding = self.wake_for(self.request())

        def observe():
            if self.coordination.status(self.ref).answered:
                self.request(cancel=True)

        self.host.observe = observe
        self.assertEqual(wake.wake(1, binding), 'HOST_NOT_READY')
        self.assertTrue(self.coordination.status(self.ref).answered)
        self.assertEqual(self.host.applied, [])
        self.assertEqual(wake.wake(1, binding), 'NOT_READY')

    def test_required_delivery_defers_ingestion_but_not_queue_validation(self):
        wake, binding = self.wake_for(self.request())
        self.host.allowed = False
        self.assertEqual(wake.wake(2, binding, require_delivery=True), 'NO_MATCH')
        self.assertEqual(wake.wake(1, binding, require_delivery=True), 'DELIVERY_PENDING')
        self.assertFalse(self.coordination.status(self.ref).answered)
        self.assertEqual(self.host.applied, [])
        reopened = Coordination(self.coordination.database, self.host)
        self.assertEqual(reopened.deliver(self.ref), 'DELIVERED')
        self.host.allowed = True
        self.assertEqual(ResourceWake(self.shared, reopened).wake(1, binding, require_delivery=True), 'RESUMED')
        self.assertEqual(len(self.host.applied), 1)

    def test_host_policy_is_required(self):
        wake, binding = self.wake_for(self.request())
        self.host.allowed = False
        self.assertEqual(wake.wake(1, binding), 'DENIED')
        self.host.allowed = True
        self.assertEqual(wake.wake(1, binding), 'DUPLICATE')
        self.assertFalse(self.coordination.status(self.ref).answered)
        self.assertEqual(self.host.applied, [])

    def test_same_ref_with_different_parked_payload_cannot_be_answered(self):
        wake, binding = self.wake_for(self.request())
        other = replace(self.wait, identity=replace(self.identity, remaining_check='other'))
        self.host.wait = other
        self.host.view = replace(self.host.view, identity=other.identity)
        self.assertEqual(wake.wake(1, replace(binding, wait=other)), 'DENIED')
        self.assertFalse(self.coordination.status(self.ref).answered)
        self.assertEqual(self.host.applied, [])

    def test_blocked_host_can_retry_same_answer_after_restart(self):
        wake, binding = self.wake_for(self.request())
        self.host.view = replace(self.host.view, blocked=True)
        self.assertEqual(wake.wake(1, binding), 'HOST_NOT_READY')
        self.assertTrue(self.coordination.status(self.ref).answered)
        self.assertEqual(self.host.applied, [])
        self.host.view = replace(self.host.view, token='unblocked', blocked=False)
        reopened = Coordination(self.coordination.database, self.host)
        self.assertEqual(ResourceWake(self.shared, reopened).wake(1, binding), 'RESUMED')
        self.assertEqual(len(self.host.applied), 1)

    def test_ready_resource_does_not_clear_another_hold(self):
        wake, binding = self.wake_for(self.request())
        other = replace(self.wait, ref=replace(self.ref, hold='evidence-hold'),
                        reason='evidence', topic='evidence')
        self.assertEqual(self.coordination.park(other), 'PARKED')
        self.host.view = replace(self.host.view, holds=(self.ref, other.ref))
        self.assertTrue(wake.ready(1, binding))
        self.assertEqual(wake.wake(1, binding), 'MULTIPLE_WAITS')
        self.assertFalse(self.coordination.status(other.ref).answered)
        self.assertEqual(self.host.applied, [])

    def test_other_registry_same_event_number_does_not_match_checkout(self):
        _, binding = self.wake_for(self.request())
        foreign = self.shared.with_name('foreign.db')
        resource_queue.request(foreign, binding.ticket, binding.owner, binding.resource,
                               self.identity.workspace + '-other', apply=True)
        self.assertTrue(resource_queue.ready(foreign, binding.ticket, binding.owner, binding.resource))
        self.assertEqual(ResourceWake(foreign, self.coordination).wake(1, binding), 'NO_MATCH')
        self.assertFalse(self.coordination.status(self.ref).answered)
        self.assertEqual(self.host.applied, [])


if __name__ == '__main__':
    unittest.main()
