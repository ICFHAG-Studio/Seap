"""Event-driven waits and scoped resolutions; no scheduling or host discovery.

One dedicated SQLite file per coordination domain, shared by all its controllers.
Adapters authenticate inbound events, canonicalize identifiers and call the API on
relevant events (or an explicitly bounded recovery wake-up). No method polls.

On hold events: park, then attempt delivery. On answer, decision, or readiness
events: ingest the event, then call resume for affected holds. On host delivery
or run observations: call deliver or resume again to reconcile the recorded key.
On cancellation: retire the exact hold. A retired hold with an uncertain resume
still needs receipt reconciliation. Do not drive repeated retries from pending()
alone; it reports local candidates, not a schedule or readiness verdict.
"""
from __future__ import annotations

import argparse
import importlib
import json
import math
import sqlite3
import time
from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Callable, Protocol
from uuid import uuid4

from .flow import decode_json


_OWNERS = {
    'dependency': 'orchestrator', 'coordination': 'orchestrator',
    'design': 'architect', 'evidence': 'qa_engineer',
    'infrastructure': 'dev_ops', 'operator_choice': 'human',
}


def _identifier(value):
    if not isinstance(value, str) or not value or value != value.strip() or '\x00' in value:
        raise ValueError('Expected a nonempty canonical identifier')


def _timestamp(value):
    if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
        raise ValueError('Expected a positive Unix timestamp')


def owner_for(reason: str) -> str:
    """Only an explicit operator choice goes directly to a human."""
    _identifier(reason)
    if reason not in _OWNERS:
        raise ValueError(f'Unknown wait reason: {reason}')
    return _OWNERS[reason]


@dataclass(frozen=True)
class Scope:
    project: str
    epic: str | None = None
    board: str | None = None
    task: str | None = None
    commit: str | None = None
    tree: str | None = None
    run: str | None = None

    def __post_init__(self):
        _identifier(self.project)
        for value in tuple(asdict(self).values())[1:]:
            if value is not None:
                _identifier(value)
        if ((self.board is None) != (self.task is None)
                or (self.commit is None) != (self.tree is None)
                or (self.commit is not None and self.task is None)
                or (self.run is not None and self.commit is None)):
            raise ValueError('Expected project, optional epic, then board/task, commit/tree and run')

    def applies_to(self, exact: Scope) -> bool:
        target = asdict(exact)
        return all(value is None or value == target[field] for field, value in asdict(self).items())


@dataclass(frozen=True)
class Identity:
    project: str
    board: str
    task: str
    run: str
    workspace: str
    commit: str
    tree: str
    remaining_check: str
    epic: str | None = None

    def __post_init__(self):
        for field, value in asdict(self).items():
            if field != 'epic' or value is not None:
                _identifier(value)

    @property
    def scope(self) -> Scope:
        return Scope(self.project, self.epic, self.board, self.task, self.commit, self.tree, self.run)


@dataclass(frozen=True)
class HoldRef:
    """Host-issued lineage and generation. Never recycle a lineage for new work.

    Increment version on re-park or any change to the hold's binding; use a
    distinct lineage for waits that coexist on a task.
    """
    project: str
    board: str
    task: str
    hold: str
    version: int

    def __post_init__(self):
        for value in (self.project, self.board, self.task, self.hold):
            _identifier(value)
        if type(self.version) is not int or not 0 < self.version < 2**63:
            raise ValueError('Expected a positive, monotonically increasing hold version')

    @property
    def _task_key(self):
        return _json([self.project, self.board, self.task])

    @property
    def _key(self):
        return self._task_key, self.hold, self.version


@dataclass(frozen=True)
class Wait:
    """Allowed resolution keys are not instructions to alter permissions or evidence.

    Use a policy-bound topic that has the same meaning everywhere it is reused.
    The pinned remaining check is carried forward unchanged, never waived.
    """
    ref: HoldRef
    identity: Identity
    reason: str
    topic: str
    choices: tuple[str, ...]

    def __post_init__(self):
        if (self.ref.project, self.ref.board, self.ref.task) != (
                self.identity.project, self.identity.board, self.identity.task):
            raise ValueError('Hold and wait identify different tasks')
        owner_for(self.reason)
        _identifier(self.topic)
        if not isinstance(self.choices, (tuple, list)) or not self.choices:
            raise ValueError('Expected a nonempty sequence of allowed resolutions')
        for item in self.choices:
            _identifier(item)
        if len(set(self.choices)) != len(self.choices):
            raise ValueError('Duplicate resolution')
        object.__setattr__(self, 'choices', tuple(self.choices))

    @property
    def owner(self) -> str:
        return owner_for(self.reason)


@dataclass(frozen=True)
class Source:
    """Authenticated principal plus immutable provenance reference, not a claim of authority."""
    principal: str
    reference: str

    def __post_init__(self):
        _identifier(self.principal)
        _identifier(self.reference)


@dataclass(frozen=True)
class Answer:
    event: str
    ref: HoldRef
    source: Source
    choice: str

    def __post_init__(self):
        _identifier(self.event)
        _identifier(self.choice)


@dataclass(frozen=True)
class Decision:
    id: str
    scope: Scope
    source: Source
    topic: str
    choice: str
    expires_at: float

    def __post_init__(self):
        for value in (self.id, self.topic, self.choice):
            _identifier(value)
        _timestamp(self.expires_at)


@dataclass(frozen=True)
class Snapshot:
    """Fresh host view. Token is a non-reused CAS revision for all listed facts."""
    token: str
    identity: Identity
    holds: tuple[HoldRef, ...]  # All unresolved waits for this task, including other runs.
    eligible: bool  # Held, current, policy permits this transition.
    blocked: bool  # Any other blocker, including missing prerequisites or unknown state.
    active: bool  # A queued, scheduled or already active execution.


@dataclass(frozen=True)
class ResumeRequest:
    key: str
    wait: Wait
    choice: str
    source: Source
    answer_event: str | None = None
    decision: Decision | None = None


@dataclass(frozen=True)
class ResumeReceipt:
    """Authoritative observation for THIS operation key, not an enqueue acknowledgement.

    States: PENDING (outcome uncertain), REJECTED (definitively no effect), LANDED
    (answer and transition observed, no matching execution observed yet), STARTED
    (also observed a causally linked, distinct run on the exact remaining work).
    """
    state: str
    actual: Identity | None = None


@dataclass(frozen=True)
class WaitStatus:
    state: str
    delivered: bool
    answered: bool
    operation: str | None
    receipt: str | None
    actual: Identity | None


class Host(Protocol):
    """Trusted adapter contract. Calls must be bounded, synchronous and non-reentrant.

    Writes run under the local store lock. Resume authorization must linearize
    while that lock is held: on timeout or process death, the adapter must fence
    any uncommitted transition. PENDING may represent delayed observation of an
    already committed transition, but is not permission to apply later. Keys and
    receipts must survive crashes and deduplicate the action, not just the reply.
    No implicit grants, merges, unrelated work, or waivers of required evidence.
    """

    def authorize(self, action: str, source: Source, scope: Scope, topic: str,
                  choice: str, wait: Wait | None) -> bool:
        """Check current trusted policy and provenance, not a supplied role label.

        Actions: answer (exact scope/routed owner), record/revoke (decision's
        scope), reuse (decision's original scope AND target wait). False/unknown
        must deny. Check the hold binding against current host state when supplied;
        a stored resolution is not transferable authorization.
        """
        ...

    def delivery_status(self, key: str) -> bool:
        """True only if the exact routed delivery was durably observed.

        False if not observed; raise on unavailable readback. Delivery retry
        may overlap an outstanding acknowledgement and still uses the same key.
        """
        ...

    def deliver(self, key: str, wait: Wait) -> None:
        """Idempotently deliver wait, including ref/version, to wait.owner.

        Atomically suppress delivery to obsolete holds using the full ref and
        identity; never silently reroute to a human. This does not clear a hold.
        """
        ...

    def snapshot(self, ref: HoldRef) -> Snapshot | None:
        """Read authoritative live task state; None if not known."""
        ...

    def resume_receipt(self, key: str) -> ResumeReceipt | None:
        """Read back exact operation. None means no effects accepted or in flight.

        Raise on unavailable readback. Once LANDED, the only advancement is to
        STARTED. REJECTED means the key is terminal and had no effect.
        """
        ...

    def compare_and_resume(self, expected: Snapshot, request: ResumeRequest) -> None:
        """Atomically CAS token, exact identity/hold and readiness; apply answer and
        resume only that hold, at most once per key. Recheck host authorization,
        allowed resolution and decision expiry at linearization. No partial answer
        or blind retry. Any accepted/in-flight operation must be receipt-visible.
        """
        ...


_SCHEMA = (
    '''CREATE TABLE waits (
        task_key TEXT NOT NULL, hold TEXT NOT NULL, version INTEGER NOT NULL,
        payload TEXT, state TEXT NOT NULL, delivery TEXT UNIQUE, delivered INTEGER DEFAULT 0,
        answer TEXT, intent TEXT, operation TEXT, receipt TEXT, actual TEXT,
        PRIMARY KEY(task_key, hold, version))''',
    'CREATE TABLE answers (event TEXT PRIMARY KEY, payload TEXT NOT NULL, outcome TEXT NOT NULL)',
    '''CREATE TABLE decisions (
        id TEXT PRIMARY KEY, project TEXT NOT NULL, topic TEXT NOT NULL,
        payload TEXT NOT NULL, revocation TEXT)''',
    'CREATE INDEX decision_topic ON decisions(project, topic)',
)
_APP_ID = 0x53454157  # SEAW (SEAP waits)

# Shared by resume exclusion and Landing, not by receipt reconciliation.
# Keep uncertain intents fenced on closed rows, including when receipt is NULL.
WAIT_BLOCKER = "(state='open' OR (intent IS NOT NULL AND receipt IS NOT 'LANDED'))"


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False)


def _wait(data):
    return Wait(**dict(data, ref=HoldRef(**data['ref']), identity=Identity(**data['identity'])))


def _answer(data):
    return Answer(**dict(data, ref=HoldRef(**data['ref']), source=Source(**data['source'])))


def _decision(data):
    return Decision(**dict(data, scope=Scope(**data['scope']), source=Source(**data['source'])))


def _request(data):
    return ResumeRequest(**dict(data, wait=_wait(data['wait']), source=Source(**data['source']),
                                decision=_decision(data['decision']) if data['decision'] else None))


class Coordination:
    """Explicit apply API. A single invocation makes at most one delivery/resume attempt.

    The DB is an outbox, not the authority on host state. For recovery enumerate
    pending() and call deliver/resume on the corresponding refs with the same
    host. Keep the DB, operation receipts and version history together.
    """

    def __init__(self, database: Path | str, host: Host | None = None, *,
                 clock: Callable[[], float] = time.time):
        self.database = Path(database)
        self.host = host
        self.clock = clock

    def _host(self) -> Host:
        if self.host is None:
            raise ValueError('This operation requires an authorized Host adapter')
        return self.host

    @contextmanager
    def _db(self, write=False):
        uri = self.database.absolute().as_uri() + ('?mode=rwc' if write else '?mode=ro')
        with closing(sqlite3.connect(uri, uri=True, timeout=15)) as con, con:
            con.row_factory = sqlite3.Row
            if write:
                con.execute('PRAGMA synchronous=FULL')
                con.execute('BEGIN IMMEDIATE')
            app = con.execute('PRAGMA application_id').fetchone()[0]
            version = con.execute('PRAGMA user_version').fetchone()[0]
            if write and (app, version) == (0, 0) and not con.execute(
                    'SELECT 1 FROM sqlite_master LIMIT 1').fetchone():
                for statement in _SCHEMA:
                    con.execute(statement)
                con.execute(f'PRAGMA application_id={_APP_ID}')
                con.execute('PRAGMA user_version=1')
            elif (app, version) != (_APP_ID, 1):
                raise ValueError('Not a supported coordination database')
            yield con

    @staticmethod
    def _row(con, ref):
        return con.execute('SELECT * FROM waits WHERE task_key=? AND hold=? AND version=?',
                           ref._key).fetchone()

    @staticmethod
    def _update(con, ref, statement, values=()):
        con.execute(f'UPDATE waits SET {statement} WHERE task_key=? AND hold=? AND version=?',
                    (*values, *ref._key))

    @staticmethod
    def _other_open(con, ref):
        return con.execute(f'SELECT 1 FROM waits WHERE task_key=? AND {WAIT_BLOCKER} '
                           'AND NOT (hold=? AND version=?) LIMIT 1',
                           ref._key).fetchone() is not None

    @staticmethod
    def _latest(con, ref):
        return con.execute('SELECT MAX(version) FROM waits WHERE task_key=? AND hold=?',
                           ref._key[:2]).fetchone()[0] or 0

    @staticmethod
    def _supersede(con, ref):
        con.execute('''UPDATE waits SET state='superseded' WHERE task_key=? AND hold=?
            AND version<? AND state='open' ''', ref._key)

    def park(self, wait: Wait) -> str:
        """Record a trusted host hold event and its delivery intent atomically."""
        ref = wait.ref
        payload = _json(asdict(wait))
        with self._db(True) as con:
            if row := self._row(con, ref):
                if row['payload'] is not None and row['payload'] != payload:
                    raise ValueError('Hold version reused with different content')
                return 'DUPLICATE' if row['state'] == 'open' else 'STALE'
            if ref.version < self._latest(con, ref):
                return 'STALE'
            self._supersede(con, ref)
            con.execute('''INSERT INTO waits(task_key,hold,version,payload,state,delivery)
                VALUES (?,?,?,?,'open',?)''', (*ref._key, payload, uuid4().hex))
        return 'PARKED'

    def retire(self, ref: HoldRef) -> str:
        """Consume a trusted host cancellation/supersession, never an answer."""
        with self._db(True) as con:
            if row := self._row(con, ref):
                if row['state'] == 'open':
                    self._update(con, ref, "state='retired'")
                    return 'RETIRED'
                return 'STALE'
            if ref.version < self._latest(con, ref):
                return 'STALE'
            self._supersede(con, ref)
            con.execute("INSERT INTO waits(task_key,hold,version,state) VALUES (?,?,?,'retired')", ref._key)
            return 'RETIRED'

    def deliver(self, ref: HoldRef) -> str:
        if not self.database.exists():
            return 'STALE'
        with self._db(True) as con:
            row = self._row(con, ref)
            if row is None or row['state'] != 'open':
                return 'STALE'
            if row['delivered']:
                return 'DELIVERED'
            if row['receipt'] == 'LANDED':
                return 'STALE'
            host = self._host()
            key = row['delivery']
            if host.delivery_status(key) is not True:
                host.deliver(key, _wait(json.loads(row['payload'])))
                if host.delivery_status(key) is not True:
                    return 'DELIVERY_PENDING'
            self._update(con, ref, 'delivered=1')
            return 'DELIVERED'

    def answer(self, answer: Answer) -> str:
        """Accept at most one authenticated explicit answer for the exact hold version.

        Ingest the hold before its answers. Event IDs are stable per project/board;
        an answer to a missing or stale hold is rejected, not held for future use.
        """
        ref = answer.ref
        payload = _json(asdict(answer))
        key = _json([ref.project, ref.board, answer.event])
        with self._db(True) as con:
            prior = con.execute('SELECT payload FROM answers WHERE event=?', (key,)).fetchone()
            if prior:
                if prior['payload'] != payload:
                    raise ValueError('Answer event reused with different content')
                return 'DUPLICATE'
            row = self._row(con, ref)
            if row is None or row['state'] != 'open' or row['receipt'] == 'LANDED':
                outcome = 'STALE'
            elif row['answer']:
                outcome = 'ALREADY_ANSWERED'
            else:
                wait = _wait(json.loads(row['payload']))
                if answer.choice not in wait.choices or self._host().authorize(
                        'answer', answer.source, wait.identity.scope, wait.topic, answer.choice, wait) is not True:
                    outcome = 'DENIED'
                else:
                    self._update(con, ref, 'answer=?', (payload,))
                    outcome = 'ANSWERED'
            con.execute('INSERT INTO answers VALUES (?,?,?)', (key, payload, outcome))
            return outcome

    def record_decision(self, decision: Decision) -> str:
        payload = _json(asdict(decision))
        with self._db(True) as con:
            row = con.execute('SELECT payload FROM decisions WHERE id=?', (decision.id,)).fetchone()
            if row:
                if row['payload'] != payload:
                    raise ValueError('Decision ID reused with different content')
                return 'DUPLICATE'
            if decision.expires_at <= self.clock():
                return 'EXPIRED'
            if self._host().authorize('record', decision.source, decision.scope,
                                      decision.topic, decision.choice, None) is not True:
                return 'DENIED'
            con.execute('INSERT INTO decisions VALUES (?,?,?,?,NULL)',
                        (decision.id, decision.scope.project, decision.topic, payload))
            return 'RECORDED'

    def revoke_decision(self, decision_id: str, source: Source) -> str:
        """Revoke a recorded decision. Ingest the record before its revocation."""
        _identifier(decision_id)
        with self._db(True) as con:
            row = con.execute('SELECT * FROM decisions WHERE id=?', (decision_id,)).fetchone()
            if row is None:
                return 'UNKNOWN_DECISION'
            if row['revocation'] is not None:
                return 'REVOKED'
            decision = _decision(json.loads(row['payload']))
            if self._host().authorize('revoke', source, decision.scope,
                                      decision.topic, decision.choice, None) is not True:
                return 'DENIED'
            con.execute('UPDATE decisions SET revocation=? WHERE id=?', (_json(asdict(source)), decision_id))
            return 'REVOKED'

    def applicable_decisions(self, wait: Wait) -> tuple[Decision, ...]:
        """Local candidates only, not authorization. Reuse rechecks host policy."""
        if not self.database.exists():
            return ()
        with self._db() as con:
            return self._applicable(con, wait)

    def _applicable(self, con, wait):
        now = self.clock()
        rows = con.execute('''SELECT payload FROM decisions WHERE project=? AND topic=?
            AND revocation IS NULL ORDER BY id''', (wait.identity.project, wait.topic))
        candidates = (_decision(json.loads(row['payload'])) for row in rows)
        return tuple(d for d in candidates if d.expires_at > now and d.choice in wait.choices
                     and d.scope.applies_to(wait.identity.scope))

    def _resolution(self, con, row, wait):
        if row['answer']:
            answer = _answer(json.loads(row['answer']))
            return ResumeRequest('', wait, answer.choice, answer.source, answer_event=answer.event), None
        decisions = self._applicable(con, wait)
        if not decisions:
            return None, 'UNANSWERED'
        # Fail closed on conflicting applicable decisions. An explicit answer can resolve the conflict.
        if len({d.choice for d in decisions}) != 1:
            return None, 'DECISION_CONFLICT'
        for d in decisions:
            if self._host().authorize('reuse', d.source, d.scope, d.topic, d.choice, wait) is True:
                return ResumeRequest('', wait, d.choice, d.source, decision=d), None
        return None, 'DENIED'

    def _read_receipt(self, con, request, row):
        receipt = self._host().resume_receipt(request.key)
        ref = request.wait.ref
        if receipt is None:
            return None
        if row['operation'] == request.key and row['receipt'] == 'LANDED' and receipt.state not in (
                'LANDED', 'STARTED'):
            raise ValueError('Host receipt regressed after observed landing')
        if receipt.state == 'STARTED':
            actual = receipt.actual
            expected = request.wait.identity
            if actual is None or actual.run == expected.run or replace(actual, run=expected.run) != expected:
                raise ValueError('Host reported an unrelated or unverified later run')
            self._update(con, ref, "state=CASE WHEN state='open' THEN 'resumed' ELSE state END, "
                         "intent=NULL, operation=?, receipt='STARTED', actual=?",
                         (request.key, _json(asdict(actual))))
            return 'RESUMED'
        if receipt.actual is not None:
            raise ValueError('Unexpected execution on incomplete resume receipt')
        if receipt.state == 'REJECTED':
            self._update(con, ref, "intent=NULL, operation=?, receipt='REJECTED'", (request.key,))
            return 'CAS_REJECTED'
        if receipt.state == 'PENDING':
            self._update(con, ref, "operation=?, receipt='PENDING'", (request.key,))
            return 'AWAITING_RECEIPT'
        if receipt.state == 'LANDED':
            self._update(con, ref, "operation=?, receipt='LANDED'", (request.key,))
            return 'AWAITING_RUN'
        raise ValueError('Unknown host resume receipt')

    def resume(self, ref: HoldRef) -> str:
        """Reconcile or attempt one exact CAS, never reschedule off a queue ACK."""
        if not self.database.exists():
            return 'STALE'
        with self._db(True) as con:
            row = self._row(con, ref)
            if row is None:
                return 'STALE'
            if row['actual']:
                return 'RESUMED'
            if row['intent']:
                request = _request(json.loads(row['intent']))
            else:
                if row['state'] != 'open':
                    return 'STALE'
                if self._other_open(con, ref):
                    return 'MULTIPLE_WAITS'
                wait = _wait(json.loads(row['payload']))
                request, failure = self._resolution(con, row, wait)
                if failure:
                    return failure
                request = replace(request, key=uuid4().hex)
                self._update(con, ref, 'intent=?', (_json(asdict(request)),))
        # Intent must survive a crash after the host side effect, including before
        # the post-check. Re-read it after retaking the write lock.
        with self._db(True) as con:
            row = self._row(con, ref)
            if row['actual']:
                return 'RESUMED'
            if row['intent'] != _json(asdict(request)):
                return 'STATE_CHANGED'
            if (outcome := self._read_receipt(con, request, row)) is not None:
                return outcome
            if row['operation'] == request.key:
                # An operation once observed cannot become safe to replay.
                return 'RECEIPT_LOST'
            if row['state'] != 'open':
                self._update(con, ref, 'intent=NULL')
                return 'STALE'
            if self._other_open(con, ref):
                return 'MULTIPLE_WAITS'
            host = self._host()
            wait = request.wait
            if request.decision is not None:
                # A new answer, conflicting decision, revocation, or expiry must
                # invalidate a prepared but not yet applied automatic resolution.
                d = request.decision
                candidates = self._applicable(con, wait)
                permitted = (not row['answer'] and d in candidates
                             and all(c.choice == d.choice for c in candidates)
                             and host.authorize('reuse', d.source, d.scope, d.topic, d.choice, wait) is True)
            else:
                permitted = host.authorize('answer', request.source, wait.identity.scope,
                                           wait.topic, request.choice, wait) is True
            if not permitted:
                self._update(con, ref, 'intent=NULL')
                return 'RESOLUTION_CHANGED'
            snapshot = host.snapshot(ref)
            if snapshot is None:
                return 'UNKNOWN_HOST_STATE'
            if snapshot.identity != wait.identity or tuple(snapshot.holds) != (ref,):
                return 'HOST_CHANGED'
            if snapshot.eligible is not True or snapshot.blocked is not False or snapshot.active is not False:
                return 'HOST_NOT_READY'
            _identifier(snapshot.token)
            if request.decision is not None and request.decision.expires_at <= self.clock():
                self._update(con, ref, 'intent=NULL')
                return 'RESOLUTION_CHANGED'
            host.compare_and_resume(snapshot, request)
            return self._read_receipt(con, request, row) or 'UNCONFIRMED'

    def status(self, ref: HoldRef) -> WaitStatus | None:
        """Inspect the most recent local observation without contacting the host."""
        if self.database.exists():
            with self._db() as con:
                if row := self._row(con, ref):
                    actual = Identity(**json.loads(row['actual'])) if row['actual'] else None
                    return WaitStatus(row['state'], bool(row['delivered']), bool(row['answer']),
                                      row['operation'], row['receipt'], actual)
        return None

    def pending(self) -> dict[str, tuple[HoldRef, ...]]:
        """Local recovery hints, no host/model calls. Unanswered holds are not resume jobs."""
        delivery, resume = [], []
        if self.database.exists():
            with self._db() as con:
                for row in con.execute('SELECT * FROM waits ORDER BY task_key, hold, version'):
                    if row['payload'] is None:
                        continue
                    wait = _wait(json.loads(row['payload']))
                    opened = row['state'] == 'open'
                    if opened and not row['delivered'] and row['receipt'] != 'LANDED':
                        delivery.append(wait.ref)
                    if row['intent'] or opened and (row['answer'] or self._applicable(con, wait)):
                        resume.append(wait.ref)
        return {'delivery': tuple(delivery), 'resume': tuple(resume)}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db', type=Path, required=True, help='Dedicated coordination SQLite file')
    parser.add_argument('--apply', action='store_true', help='Apply one operation; default is local preview')
    parser.add_argument('--host', metavar='MODULE:FACTORY', help='Trusted no-argument Host factory, apply only')
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('pending', help='Read local recovery hints without a host')
    commands.add_parser('status', help='Read the local state of one hold').add_argument('event', type=Path)
    readers = {'park': _wait, 'retire': lambda d: HoldRef(**d), 'deliver': lambda d: HoldRef(**d),
               'answer': _answer, 'resume': lambda d: HoldRef(**d), 'record-decision': _decision}
    for command in (*readers, 'revoke-decision'):
        commands.add_parser(command).add_argument('event', type=Path, help='Trusted operation JSON')
    args = parser.parse_args(argv)
    try:
        controller = Coordination(args.db)
        if args.command == 'pending':
            result = {k: [asdict(ref) for ref in refs] for k, refs in controller.pending().items()}
        elif args.command == 'status':
            ref = HoldRef(**decode_json(args.event.read_text(encoding='utf-8-sig')))
            status = controller.status(ref)
            result = asdict(status) if status is not None else {'status': 'STALE'}
        else:
            data = decode_json(args.event.read_text(encoding='utf-8-sig'))
            if args.command == 'revoke-decision':
                def revocation(id, source):
                    _identifier(id)
                    return id, Source(**source)
                params = revocation(**data)
            else:
                params = (readers[args.command](data),)
            if not args.apply:
                result = {'status': 'PREVIEW', 'operation': args.command}
                if args.command == 'park':
                    result['owner'] = params[0].owner
            else:
                if args.command not in ('park', 'retire'):
                    module, sep, factory = (args.host or '').partition(':')
                    if not sep or not module or not factory:
                        raise ValueError('Apply requires --host MODULE:FACTORY')
                    controller.host = getattr(importlib.import_module(module), factory)()
                    controller._host()
                operation = getattr(controller, args.command.replace('-', '_'))
                result = {'status': operation(*params)}
        print(_json(result))
        return 0
    except (OSError, sqlite3.Error, ValueError, TypeError, KeyError, ImportError, AttributeError) as exc:
        print(_json({'status': 'ERROR', 'message': str(exc)}))
        return 2


if __name__ == '__main__':
    # Adapters import these dataclasses by package name; use those same classes
    # for equality and validation when Python runs this file as __main__.
    from .coordination import main as package_main

    raise SystemExit(package_main())
