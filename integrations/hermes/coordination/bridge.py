"""Bounded, opt-in Hermes coordination adapter; no dispatcher or board discovery."""
from __future__ import annotations

import argparse
from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass, replace
import importlib
import json
from pathlib import Path
import re
import sqlite3
from typing import Protocol

from pipeline.coordination import (
    Answer, Coordination, HoldRef, Identity, ResumeReceipt, ResumeRequest, Snapshot, Source, Wait,
)
from pipeline.flow import decode_json
from .native import (
    AnswerReceipt, Assignment, BoardRef, LandingReceipt, NativeBoard, ParkRef, Refused, StartedRun,
    Unconfirmed,
)
from .resources import QUEUE_PRINCIPAL, ResourceBinding, ResourceWake


@dataclass(frozen=True)
class Work:
    """Trusted current work and ALL external holds/blockers, not supplied by an event."""
    revision: str
    identity: Identity
    assignment: Assignment
    other_holds: tuple[HoldRef, ...]
    blocked: bool


@dataclass(frozen=True)
class ResourceTicket:
    ticket: str
    generation: int
    owner: str
    resource: str
    choice: str


@dataclass(frozen=True)
class ParkOrder:
    identity: Identity
    assignment: Assignment
    reason: str
    topic: str
    choices: tuple[str, ...]
    resource: ResourceTicket | None = None


@dataclass(frozen=True)
class Inbox:
    key: str
    resolver: str
    wait: Wait


@dataclass(frozen=True)
class ParkResult:
    status: str
    ref: HoldRef | None = None


class Policy(Protocol):
    """Caller-owned trust boundary; see README for stability and authentication rules."""

    def park_order(self, reference: str) -> ParkOrder | None: ...
    def current(self, task: str) -> Work | None: ...
    def resolver(self, wait: Wait) -> str | None: ...
    def authenticated_answer(self, inbox: Inbox, reference: str) -> Answer | None: ...
    def attest_run(self, park: ParkRef, run: StartedRun) -> Identity | None: ...
    def prior_worker_exited(self, park: ParkRef) -> bool | None: ...


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False)


def _text(value):
    return isinstance(value, str) and bool(value) and value == value.strip() and '\0' not in value


def _park(data):
    return ParkRef(**dict(data, board=BoardRef(**data['board']), assignment=Assignment(**data['assignment'])))


def _landing(data):
    answer = data['answer']
    return LandingReceipt(**dict(data, answer=AnswerReceipt(**dict(answer, park=_park(answer['park'])))))


_APP_ID = 0x53454842  # SEHB
_SCHEMA = (
    'CREATE TABLE domain (binding TEXT NOT NULL)',
    '''CREATE TABLE parks (reference TEXT PRIMARY KEY, task TEXT NOT NULL, run TEXT NOT NULL,
        order_json TEXT NOT NULL, ref TEXT UNIQUE, park TEXT, UNIQUE(task, run))''',
    '''CREATE TABLE inbox (ref TEXT PRIMARY KEY, key TEXT UNIQUE NOT NULL, resolver TEXT NOT NULL)''',
    '''CREATE TABLE operations (key TEXT PRIMARY KEY, ref TEXT UNIQUE NOT NULL,
        intent TEXT NOT NULL, landing TEXT, started TEXT)''',
)


class HermesHost:
    """Coordination Host for one explicitly pinned board and private local domain."""

    def __init__(self, board: NativeBoard, database: Path, journal: Path, policy: Policy,
                 *, shared: Path | None = None):
        self.board, self.policy = board, policy
        self.database, self.journal = Path(database).resolve(), Path(journal).resolve()
        self.shared = None if shared is None else Path(shared).resolve()
        paths = (self.database, self.journal) + (() if self.shared is None else (self.shared,))
        if len(set(paths)) != len(paths):
            raise ValueError('coordination, journal and queue must use distinct files')
        identities = {(board.board.device, board.board.inode)}
        for path in paths:
            if path.exists():
                st = path.stat()
                identity = st.st_dev, st.st_ino
                if identity in identities:
                    raise ValueError('bridge stores and native board must not alias')
                identities.add(identity)
        self._domain = _json([asdict(board.board), str(self.database), str(self.shared)])
        self.coordination = Coordination(self.database, self)
        self.wake = None if self.shared is None else ResourceWake(self.shared, self.coordination)
        with self._db(write=True, initialize=True):
            pass

    @contextmanager
    def _db(self, *, write=False, initialize=False):
        mode = 'rwc' if initialize and not self.database.exists() else 'rw' if write else 'ro'
        with closing(sqlite3.connect(self.journal.as_uri() + '?mode=' + mode,
                                     uri=True, timeout=0.15)) as con, con:
            con.row_factory = sqlite3.Row
            if write:
                con.execute('PRAGMA synchronous=FULL')
                con.execute('BEGIN IMMEDIATE')
            version = (con.execute('PRAGMA application_id').fetchone()[0],
                       con.execute('PRAGMA user_version').fetchone()[0])
            if (initialize and version == (0, 0) and not self.database.exists()
                    and not con.execute('SELECT 1 FROM sqlite_master LIMIT 1').fetchone()):
                for sql in _SCHEMA:
                    con.execute(sql)
                con.execute('INSERT INTO domain VALUES (?)', (self._domain,))
                con.execute(f'PRAGMA application_id={_APP_ID}')
                con.execute('PRAGMA user_version=1')
            elif version != (_APP_ID, 1):
                raise Refused('unsupported or missing bridge journal; preserve all stores')
            if [row[0] for row in con.execute('SELECT binding FROM domain')] != [self._domain]:
                raise Refused('bridge journal belongs to a different domain')
            if not self.database.exists() and con.execute('SELECT 1 FROM inbox LIMIT 1').fetchone():
                raise Refused('coordination store missing; preserve the bridge journal')
            yield con

    def _ref(self, identity, park):
        # Native event IDs advance within a stable board instance, including across restarts.
        return HoldRef(identity.project, identity.board, identity.task,
                       'hermes:' + self.board.board.instance, park.event_id)

    @staticmethod
    def _wait(order, ref):
        return Wait(ref, order.identity, order.reason, order.topic, order.choices)

    def _load(self, ref):
        with self._db() as con:
            row = con.execute('SELECT order_json, park FROM parks WHERE ref=?',
                              (_json(asdict(ref)),)).fetchone()
        if row is None:
            return None
        data = json.loads(row['order_json'])
        order = ParkOrder(**dict(data, identity=Identity(**data['identity']),
                                 assignment=Assignment(**data['assignment']), choices=tuple(data['choices']),
                                 resource=ResourceTicket(**data['resource']) if data['resource'] else None))
        return order, _park(json.loads(row['park']))

    @staticmethod
    def _matches(work, order):
        return (isinstance(work, Work) and _text(work.revision) and work.identity == order.identity
                and work.assignment == order.assignment and type(work.blocked) is bool
                and isinstance(work.other_holds, tuple)
                and all(isinstance(hold, HoldRef) for hold in work.other_holds))

    def _validate_order(self, order):
        ident = order.identity
        if (ident.board != self.board.board.board or ident.workspace != order.assignment.workspace
                or (order.assignment.project is not None and ident.project != order.assignment.project)
                or not re.fullmatch(r'[1-9][0-9]{0,18}', ident.run) or int(ident.run) >= 2**63):
            raise Refused('park order does not match the native board/assignment/run')
        ref = HoldRef(ident.project, ident.board, ident.task, 'validate-only', 1)
        wait = self._wait(order, ref)
        if order.resource is not None:
            if self.wake is None or wait.reason != 'infrastructure':
                raise Refused('resource waits require a configured registry and infrastructure route')
            self._binding(order, wait)

    def park(self, reference: str, *, expected_order: ParkOrder | None = None) -> ParkResult:
        """Consume one authenticated park order. Never replay an uncertain native park."""
        order = self.policy.park_order(reference) if _text(reference) else None
        if not isinstance(order, ParkOrder) or (expected_order is not None and expected_order != order):
            return ParkResult('DENIED')
        self._validate_order(order)
        ident = order.identity
        payload = _json(asdict(order))
        with self._db(write=True) as con:
            previous = con.execute('SELECT * FROM parks WHERE task=? AND run=?',
                                   (ident.task, ident.run)).fetchone()
            if previous is not None:
                if (previous['reference'], previous['order_json']) != (reference, payload):
                    return ParkResult('DENIED')
                if previous['park'] is None:
                    return ParkResult('PARK_PENDING')
                park = _park(json.loads(previous['park']))
            else:
                if con.execute('''SELECT 1 FROM parks p LEFT JOIN operations o ON o.ref=p.ref
                                  WHERE p.task=? AND (p.park IS NULL OR
                                      (o.key IS NOT NULL AND o.landing IS NULL)) LIMIT 1''',
                               (ident.task,)).fetchone():
                    return ParkResult('PARK_PENDING')
                native = self.board.observe(ident.task)
                if (native is None or (native.status, native.run_id, native.assignment)
                        != ('running', int(ident.run), order.assignment)
                        or not self._matches(self.policy.current(ident.task), order)):
                    return ParkResult('HOST_CHANGED')
                con.execute('INSERT INTO parks(reference,task,run,order_json) VALUES (?,?,?,?)',
                            (reference, ident.task, ident.run, payload))
                park = None
        if park is None:
            # The fence was committed before the native call. Loss of its exact
            # acknowledgement is manual even if a scheduled row looks familiar.
            try:
                park = self.board.park(ident.task, expected_run_id=int(ident.run),
                                       assignment=order.assignment, reason=order.reason)
            except (Refused, Unconfirmed, OSError, sqlite3.Error):
                return ParkResult('PARK_PENDING')
            ref = self._ref(ident, park)
            with self._db(write=True) as con:
                con.execute('UPDATE parks SET ref=?, park=? WHERE reference=? AND park IS NULL',
                            (_json(asdict(ref)), _json(asdict(park)), reference))
        else:
            ref = self._ref(ident, park)
        if self.snapshot(ref) is None:
            return ParkResult('HOST_CHANGED', ref)
        status = self.coordination.park(self._wait(order, ref))
        return ParkResult(status if status == 'STALE' else self.coordination.deliver(ref), ref)

    def _view(self, ref, order, park):
        observed = self.board.observe(park.task_id)
        work = self.policy.current(park.task_id)
        if (observed is None or observed.park != park or observed.assignment != order.assignment
                or not self._matches(work, order)):
            return None
        return Snapshot(_json([ref.version, work.revision]), work.identity, (ref, *work.other_holds),
                        True, work.blocked or observed.blocked_by_parent,
                        not self._prior_worker_exited(park))

    def _prior_worker_exited(self, park):
        # Hermes clears the task PID on park. Only independent exact-run evidence
        # can rule out a live worker or a launch that has not registered its PID.
        check = getattr(self.policy, 'prior_worker_exited', None)
        return callable(check) and check(park) is True

    def snapshot(self, ref):
        bound = self._load(ref)
        return None if bound is None else self._view(ref, *bound)

    def delivery_status(self, key):
        with self._db() as con:
            return con.execute('SELECT 1 FROM inbox WHERE key=?', (key,)).fetchone() is not None

    def _resolver(self, wait):
        principal = self.policy.resolver(wait)
        return principal if _text(principal) and principal != QUEUE_PRINCIPAL else None

    def deliver(self, key, wait):
        bound = self._load(wait.ref)
        if bound is None or wait != self._wait(bound[0], wait.ref):
            return
        with self._db(write=True) as con:
            resolver = self._resolver(wait)
            if resolver is None or self._view(wait.ref, *bound) is None:
                return
            ref = _json(asdict(wait.ref))
            con.execute('INSERT INTO inbox(ref,key,resolver) VALUES (?,?,?) ON CONFLICT(ref) DO NOTHING',
                        (ref, key, resolver))
            row = con.execute('SELECT key,resolver FROM inbox WHERE ref=?', (ref,)).fetchone()
            if tuple(row) != (key, resolver):
                raise Refused('delivery key or designated resolver changed; never reroute this generation')

    def _inbox(self, wait):
        with self._db() as con:
            row = con.execute('SELECT key,resolver FROM inbox WHERE ref=?',
                              (_json(asdict(wait.ref)),)).fetchone()
        if row is not None and row['resolver'] == self._resolver(wait):
            return Inbox(row['key'], row['resolver'], wait)
        return None

    def inbox(self, ref):
        """Read a current item in the private inbox; caller must enforce consumer access."""
        bound = self._load(ref)
        return (self._inbox(self._wait(bound[0], ref))
                if bound is not None and self._view(ref, *bound) is not None else None)

    def _verified_answer(self, wait, reference):
        inbox = self._inbox(wait)
        record = self.policy.authenticated_answer(inbox, reference) if inbox is not None else None
        if (inbox is not None and isinstance(record, Answer) and record.ref == wait.ref
                and record.source == Source(inbox.resolver, reference) and record.choice in wait.choices):
            return record
        return None

    @staticmethod
    def _binding(order, wait):
        return ResourceBinding(wait, **asdict(order.resource))

    def _resolution(self, order, wait, source):
        if order.resource is None:
            return self._verified_answer(wait, source.reference)
        if self.wake is None or source.principal != QUEUE_PRINCIPAL or self._inbox(wait) is None:
            return None
        try:
            path, event, generation, ticket = json.loads(source.reference)
        except (TypeError, ValueError):
            return None
        if ((path, generation, ticket) != (str(self.shared), order.resource.generation, order.resource.ticket)
                or type(event) is not int or not 0 < event < 2**63):
            return None
        return self.wake.condition_answer(event, self._binding(order, wait))

    def authorize(self, action, source, scope, topic, choice, wait):
        if (action != 'answer' or wait is None or scope != wait.identity.scope
                or topic != wait.topic or choice not in wait.choices):
            return False
        bound = self._load(wait.ref)
        if (bound is None or self._wait(bound[0], wait.ref) != wait
                or self._view(wait.ref, *bound) is None):
            return False
        answer = self._resolution(bound[0], wait, source)
        return answer is not None and answer.source == source and answer.choice == choice

    @staticmethod
    def _eligible(view, ref):
        return (view is not None and view.holds == (ref,) and view.eligible is True
                and view.blocked is False and view.active is False)

    def compare_and_resume(self, expected: Snapshot, request: ResumeRequest):
        wait, key = request.wait, request.key
        if request.decision is not None or not re.fullmatch(r'[0-9a-f]{32}', key):
            raise Refused('only a keyed explicit or resource answer is supported')
        bound = self._load(wait.ref)
        if bound is None:
            return
        order, park = bound

        def authorized():
            # This also executes inside the native veto. No native Board or
            # Coordination reads here: native CAS owns assignment, park and parent.
            work = self.policy.current(park.task_id)
            return (self._matches(work, order) and not work.other_holds and not work.blocked
                    and _json([wait.ref.version, work.revision]) == expected.token
                    and self._prior_worker_exited(park)
                    and self._resolution(order, wait, request.source) ==
                    Answer(request.answer_event, wait.ref, request.source, request.choice))

        if (wait != self._wait(order, wait.ref) or not self._eligible(expected, wait.ref)
                or expected != self._view(wait.ref, *bound) or not authorized()):
            return
        ref = _json(asdict(wait.ref))
        with self._db(write=True) as con:
            if con.execute('SELECT 1 FROM operations WHERE ref=? OR key=?', (ref, key)).fetchone():
                return
            con.execute('INSERT INTO operations(key,ref,intent) VALUES (?,?,?)',
                        (key, ref, _json(asdict(request))))
        # Never return REJECTED after entering this window. Even a veto or an
        # IO error can follow an already committed native answer. No second CAS.
        try:
            answer = self.board.record_answer(park, key=key, author=request.source.principal,
                                             answer=request.choice)
            landing = self.board.release(answer, authorize=authorized)
            with self._db(write=True) as con:
                con.execute('UPDATE operations SET landing=? WHERE key=? AND landing IS NULL',
                            (_json(asdict(landing)), key))
        except (Refused, Unconfirmed, OSError, sqlite3.Error):
            # Coordination reads the durable row and reports PENDING unless the
            # exact landing was committed. No native operation is repeated.
            return

    def resume_receipt(self, key):
        with self._db() as con:
            row = con.execute('SELECT * FROM operations WHERE key=?', (key,)).fetchone()
        if row is None:
            return None
        if row['landing'] is None:
            # Includes ANSWERED and UNATTRIBUTED. Neither proves keyed landing;
            # don't infer failure even if the board still looks parked.
            return ResumeReceipt('PENDING')
        if row['started'] is not None:
            return ResumeReceipt('STARTED', Identity(**json.loads(row['started'])['actual']))
        ref = HoldRef(**json.loads(row['ref']))
        order, park = self._load(ref)
        landing = _landing(json.loads(row['landing']))
        observed = self.board.reconcile(park, key=key, landing=landing)
        if observed.actual is None:
            return ResumeReceipt('LANDED')
        run = observed.actual
        actual = self.policy.attest_run(park, run)
        if (actual != replace(order.identity, run=str(run.run_id)) or run.run_id == park.run_id
                or run.assignment != order.assignment):
            return ResumeReceipt('LANDED')
        payload = _json({'actual': asdict(actual), 'run': asdict(run)})
        with self._db(write=True) as con:
            con.execute('UPDATE operations SET started=? WHERE key=? AND started IS NULL', (payload, key))
        return ResumeReceipt('STARTED', actual)

    def _attempted(self, ref):
        with self._db() as con:
            return con.execute('SELECT 1 FROM operations WHERE ref=?',
                               (_json(asdict(ref)),)).fetchone() is not None

    def answer(self, ref, reference):
        if not _text(reference):
            return 'DENIED'
        bound = self._load(ref)
        if bound is None:
            return 'STALE'
        order, _ = bound
        if order.resource is not None:
            return 'DENIED'
        answer = self._verified_answer(self._wait(order, ref), reference)
        if answer is None:
            return 'DENIED'
        outcome = self.coordination.answer(answer)
        return self.coordination.resume(ref) if outcome == 'ANSWERED' else outcome

    def resource_ready(self, ref, event_id):
        bound = self._load(ref)
        if bound is None:
            return 'STALE'
        order, _ = bound
        if order.resource is None or self.wake is None:
            return 'DENIED'
        if self._attempted(ref):
            return self.observe_run(ref)
        return self.wake.wake(event_id, self._binding(order, self._wait(order, ref)), require_delivery=True)

    def recover(self, ref):
        """One exact recovery event; attempted native effects are readback only."""
        if self._attempted(ref):
            return self.observe_run(ref)
        status = self.coordination.status(ref)
        if status is None or status.state != 'open':
            return 'STALE'
        if not status.delivered:
            return self.coordination.deliver(ref)
        return self.coordination.resume(ref) if status.answered else 'UNANSWERED'

    def observe_run(self, ref):
        """Reconcile an already-attempted operation, not permission to initiate one."""
        return self.coordination.resume(ref) if self._attempted(ref) else 'NO_ATTEMPT'


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--factory', metavar='MODULE:CALLABLE', help='trusted operator-only Host factory')
    parser.add_argument('--apply', action='store_true', help='consume one event; default is preview')
    parser.add_argument('operation', choices=('park', 'answer', 'resource-ready', 'recover', 'observe-run'))
    parser.add_argument('event', type=Path, help='JSON with opaque reference and/or exact hold ref')
    args = parser.parse_args(argv)
    if not args.apply:
        print(_json({'status': 'PREVIEW', 'operation': args.operation}))
        return 0
    try:
        module, _, name = (args.factory or '').partition(':')
        if not module or not name:
            raise ValueError('--apply requires a trusted --factory MODULE:CALLABLE')
        with args.event.open(encoding='utf-8') as stream:
            raw = stream.read(16385)
        if len(raw) > 16384:
            raise ValueError('event too large')
        event = decode_json(raw)
        extras = {'park': 'reference', 'answer': 'reference', 'resource-ready': 'event_id'}
        extra = extras.get(args.operation)
        required = ({'ref'} if args.operation != 'park' else set()) | ({extra} if extra else set())
        if not isinstance(event, dict) or set(event) != required:
            raise ValueError('unexpected bridge event fields')
        if extra == 'reference' and not _text(event[extra]):
            raise ValueError('expected a canonical provenance reference')
        if extra == 'event_id' and (type(event[extra]) is not int or not 0 < event[extra] < 2**63):
            raise ValueError('expected a positive native queue event ID')
        params = [] if args.operation == 'park' else [HoldRef(**event['ref'])]
        if extra:
            params.append(event[extra])
        host = getattr(importlib.import_module(module), name)()
        if not isinstance(host, HermesHost):
            raise TypeError('factory must return a configured HermesHost')
        result = getattr(host, args.operation.replace('-', '_'))(*params)
        print(_json(asdict(result) if isinstance(result, ParkResult) else {'status': result}))
        return 0
    except (OSError, RuntimeError, sqlite3.Error, ValueError, TypeError, KeyError, ImportError, AttributeError):
        # Do not print operation keys, private provenance or arbitrary exception text.
        print(_json({'status': 'ERROR', 'message': 'bridge refused or unavailable; preserve state'}))
        return 2


if __name__ == '__main__':
    from .bridge import main as package_main
    raise SystemExit(package_main())
