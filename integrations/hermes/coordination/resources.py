"""Explicit bridge from retained queue events to exact coordination waits.

The caller owns the cursor, trusted bindings, and Host. A queue event is a
wake-up hint, not authorization, a reservation, or an instruction to dispatch.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Callable

from pipeline import resource_queue
from pipeline.coordination import Answer, Coordination, HoldRef, Host, ResumeRequest, Snapshot, Source, Wait

QUEUE_PRINCIPAL = 'seap-resource-queue'


@dataclass(frozen=True)
class ResourceBinding:
    """Trusted binding issued for one park, never reconstructed from event text.

    Wait pins the task, park version, checkout (identity.workspace), candidate,
    run and remaining check. Queue owner is distinct from the routed wait owner.
    Use a fresh ticket and hold version when rebinding work. Choice must resolve
    only the resource condition, not waive remaining work or grant permissions.
    """

    wait: Wait
    ticket: str
    generation: int
    owner: str
    resource: str
    choice: str

    def __post_init__(self):
        if type(self.generation) is not int or not 0 < self.generation < 2**63:
            raise ValueError('Expected a positive queue ticket generation')
        if self.choice not in self.wait.choices:
            raise ValueError('Resource condition choice is not allowed by the wait')


class ResourceWake:
    """Read one configured shared registry; apply only via Coordination and Host.

    The registry and coordination store must be pinned to the same trusted
    domain. The Host must authorize QUEUE_PRINCIPAL as a conditional answer for
    the exact wait, not as a general-purpose role. Use the same policy on every
    resume path, including receipt recovery. At CAS, the Host must still check
    live state and revalidate the condition; this helper supplies a predicate,
    not an atomic transaction across the queue and Host.
    """

    def __init__(self, shared: Path | str, coordination: Coordination):
        self.shared = Path(shared).resolve()
        self.coordination = coordination

    def _match(self, event_id: int, binding: ResourceBinding) -> bool:
        if type(event_id) is not int or not 0 < event_id < 2**63:
            raise ValueError('Expected a positive queue event ID')
        expected = dict(id=event_id, kind='head-ready', generation=binding.generation,
                        ticket=binding.ticket, owner=binding.owner, resource=binding.resource,
                        checkout=binding.wait.identity.workspace)
        return resource_queue.events(self.shared, after=event_id - 1, limit=1) == [expected]

    def _ready(self, binding: ResourceBinding) -> bool:
        return resource_queue.ready(self.shared, binding.ticket, binding.owner, binding.resource)

    def ready(self, event_id: int, binding: ResourceBinding) -> bool:
        """Read-only durable match and current readiness; suitable for Host checks.

        Registry errors propagate. The durable event pins checkout/generation;
        the readiness API checks pending FIFO head and unoccupied resource.
        """
        return self._match(event_id, binding) and self._ready(binding)

    def condition_answer(self, event_id: int, binding: ResourceBinding) -> Answer | None:
        """Read-only expected answer for a ready binding, not a grant of authority.

        A Host can compare this with the resource resolution it is authorizing,
        using its own trusted binding. Queue truth alone cannot authenticate a
        task or validate a Host snapshot.
        """
        if not self.ready(event_id, binding):
            return None
        return self._answer(event_id, binding)

    def _answer(self, event_id: int, binding: ResourceBinding) -> Answer:
        ref = binding.wait.ref
        reference = json.dumps([str(self.shared), event_id, binding.generation, binding.ticket],
                               separators=(',', ':'))
        event = 'resource-head-ready:' + json.dumps(
            [reference, ref.task, ref.hold, ref.version], separators=(',', ':'))
        return Answer(event, ref, Source(QUEUE_PRINCIPAL, reference), binding.choice)

    def wake(self, event_id: int, binding: ResourceBinding, *, require_delivery: bool = False) -> str:
        """Attempt one exact wake; return a guard or Coordination outcome.

        No cursor advancement, polling, reservation or host discovery. To retry
        a still-parked wait, call with the same trusted event and binding. If the
        hold is no longer applicable, reconcile outstanding operation receipts
        via Coordination, using a Host that enforces the same resource policy.
        Hosts requiring resolver delivery can defer ingestion until the durable
        delivery acknowledgement, without recording an answer event.
        """
        if not self._match(event_id, binding):
            return 'NO_MATCH'
        if not self._ready(binding):
            return 'NOT_READY'
        wait = binding.wait
        status = self.coordination.status(wait.ref)
        if status is None or status.state != 'open':
            return 'STALE'
        if require_delivery and not status.delivered:
            return 'DELIVERY_PENDING'
        host = self.coordination.host
        if host is None:
            raise ValueError('Resource wake requires an authorized Host adapter')
        snapshot = host.snapshot(wait.ref)
        if snapshot is None:
            return 'UNKNOWN_HOST_STATE'
        if snapshot.identity != wait.identity or wait.ref not in snapshot.holds:
            return 'HOST_CHANGED'

        answer = self._answer(event_id, binding)
        guarded = _ResourceHost(host, wait, answer, lambda: self.ready(event_id, binding))
        # Use the same durable coordinator and a per-invocation Host; never swap
        # the caller's Host in place while another event may be using it.
        controller = Coordination(self.coordination.database, guarded, clock=self.coordination.clock)
        outcome = controller.answer(answer)
        if outcome == 'DUPLICATE' and not controller.status(wait.ref).answered:
            return outcome  # An event replay is not proof the answer was accepted.
        if outcome in ('ANSWERED', 'DUPLICATE'):
            return controller.resume(wait.ref)
        return outcome


class _ResourceHost:
    """Guard only this resource attempt, without replacing the Host's own CAS."""

    def __init__(self, host: Host, wait: Wait, answer: Answer, ready: Callable[[], bool]):
        self.host, self.wait, self.answer, self.ready = host, wait, answer, ready

    def authorize(self, action, source, scope, topic, choice, wait):
        return (action == 'answer' and wait == self.wait and source == self.answer.source
                and scope == self.wait.identity.scope and topic == self.wait.topic
                and choice == self.answer.choice
                and self.host.authorize(action, source, scope, topic, choice, wait) is True
                and self.ready())

    def snapshot(self, ref: HoldRef) -> Snapshot | None:
        snapshot = self.host.snapshot(ref)
        if snapshot is not None and not self.ready():
            return replace(snapshot, blocked=True)
        return snapshot

    def resume_receipt(self, key):
        return self.host.resume_receipt(key)

    def delivery_status(self, key: str) -> bool:
        return self.host.delivery_status(key)

    def deliver(self, key: str, wait: Wait) -> None:
        self.host.deliver(key, wait)

    def compare_and_resume(self, expected: Snapshot, request: ResumeRequest) -> None:
        # If readiness changes after the snapshot, do not enter the Host CAS.
        # Coordination sees no receipt (UNCONFIRMED); no effect was attempted.
        if (request.wait == self.wait and request.answer_event == self.answer.event
                and request.source == self.answer.source and request.choice == self.answer.choice
                and self.ready()):
            self.host.compare_and_resume(expected, request)
