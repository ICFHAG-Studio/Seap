"""Opt-in SEAP adapter primitives for reviewed Hermes v1.1.1 and v1.1.2 checkouts.

Bridge contract (no dependency on pipeline.coordination):
* Construct NativeBoard(hermes_root=..., board=..., resolve_board=...). The
  caller controls the interpreter/import path and supplies the trusted resolver;
  no path, board, identity or author from a chat message is authority. The
  resolver must return the canonical local DB path and a stable instance ID,
  never reused for a restored/replaced board, and prohibit relocation, symlink
  swaps, file replacement and offline migrations during use. The board and its
  native writers are trusted; board comments are not an authentication channel.
  No default board discovery or init.
* observe(task_id) returns a board-bound assignment, current run, supported
  park, and the parent gate from one read snapshot. park(...) requires the exact
  assigned, claimed run, and returns ParkRef. Use the native event ID as the
  HoldRef version (with a bridge-owned stable lineage) and run_id as generation;
  keep the complete ParkRef. Only one SEAP-tagged, deadline-free park per task.
  Both native releases send a scheduled park to ready, so parking review runs is refused.
* record_answer(park, key=..., author=..., answer=...) persists an already
  authenticated answer, not release authority. Use the core's immutable private
  UUID hex operation key. Keep the exact AnswerReceipt, including comment ID and
  body; the raw operation key is never written on the board. answer_receipt()
  can recover the well-formed tagged receipt for the same park/key.
* release(receipt, authorize=...) invokes native unblock under a connection-local
  veto. authorize must be a bounded, non-reentrant trusted predicate rechecking
  the full request/policy (including expiry and independent prior-worker exit
  evidence) under the host write lock. A scheduled task's cleared PID does not
  establish exit. On success persist the returned LandingReceipt privately. A duplicate release
  is refused; reconcile the original key instead. No queuing or retry loop.
  Refused means veto/invalid input; treat Unconfirmed and unexpected native/IO
  errors as unavailable or uncertain, not proof that no commit occurred.
* reconcile(park, key=..., landing=...) reads back the answer, landing and, when
  provable, the first distinct claimed and spawned native run. STARTED is native
  run evidence only; the bridge must verify task/assignment, candidate commit,
  tree and remaining check before constructing any core actual Identity. Keep
  the attested run receipt privately; native history can be pruned or deleted.

Not a complete Host implementation: no delivery, provenance, decision policy,
Git/candidate attestation or universal snapshot revision for external policy.
Native add_comment composes inside write_txn; native unblock_task does not.
Answer acceptance and release are separate commits. Hermes's unblocked event
contains no operation key. After a lost release acknowledgement or a foreign
unblock, UNATTRIBUTED is not LANDED, STARTED, or permission to retry. The core
Host.compare_and_resume contract (no partial answer, durable key-bound receipt
across a crash) cannot be implemented by simply composing these primitives.
"""
from __future__ import annotations

from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass
from hashlib import sha256
import importlib
import importlib.util
import json
from pathlib import Path
import re
import sqlite3
import stat
from typing import Callable

# Exact source sets for the native entry points and their reviewed helpers.
# Revisions identify the reviewed sources, not a runtime Git trust check.
_COMMON_SOURCE_PINS = {
    'hermes_cli': '980efcc4bd80193e3258b85df02262e39de771352db445c7f3cad56bf6b41eb4',
    'hermes_cli.kanban_constants': 'd920006d722b15e90da16267069811128aa8d895393a9aa8d43e13432fb56642',
    'hermes_cli.kanban_db_connect': 'cf9dbcb4e928b704ec9b93f02a2989578f11003857a81991e1942755c20b9e70',
    'hermes_cli.sqlite_safe_read': '310faa6338af035ba81645e04677e6d46030065ab005f06bcb1b01a054a0ff91',
    'agent.delegation_context': '91a4457268f157ec106a4888ca2c2b8b2fd339c72b6d35529a86108861846ba3',
}
_RELEASE_PINS = {
    ('1.1.1', '4f19896848cf7d09d934ec99c12f1c2e6c7de6ec'): {
        **_COMMON_SOURCE_PINS,
        'hermes_cli.kanban_db': 'fdce2eee58186f015e4b0aa8b765183dfb66ccde78ad830022c3ad15645c7dec',
        'hermes_cli.kanban_db_schedule': '5fc29ac5e043f7b31d19f4d472b46a223cd1bea5d7cd9381ec266c4b656c9ded',
        'hermes_cli.kanban_db_dispatch': '83404b255646f9e78d7c0fa94563aaf240a0921208f3573ccab3b626f4f6aa2b',
        'hermes_cli.kanban_db_respawn_guard': '3b94363ec05c11a0bf7d9e9f91840c40e87ea13d66a295de5f267d5f70335415',
    },
    ('1.1.2', 'd8778557d325ba4ad5c7da02ec9717c7e7b72e66'): {
        **_COMMON_SOURCE_PINS,
        'hermes_cli.kanban_db': 'e2411bc70675ba0f86606098eeeccd6788eb897f34c2b3fcae789446c4638429',
        'hermes_cli.kanban_db_schedule': '7946d9af41f7a9a12372499cf9445b156ed957977c8299627fe6608e23b8cbbf',
        'hermes_cli.kanban_db_dispatch': 'f2264252fdcc317a8a02f5c23e227ec8cda9078a012807440e04f0dd749b9ff0',
        'hermes_cli.kanban_db_respawn_guard': 'ca6aca9c3fc713ad4f5f8cec3fc432a31040ac15c0599076edeab8a4a20c9634',
    },
}
_PARK_TAG = 'SEAP-PARK-v1 '
_ANSWER_TAG = 'SEAP-ANSWER-v1 '
_MANUAL_STOP_REASON = 'SEAP manual hold: technical request not delivered. Coordinator must reconcile and explicitly unblock.'
_VETO = 'SEAP native CAS refused'
_KEY = re.compile(r'[0-9a-f]{32}\Z')


class Refused(RuntimeError):
    """The requested host operation was not accepted; no fallback."""


class UnsupportedHost(Refused):
    """The native code, connection target or schema cannot be verified."""


class Unconfirmed(RuntimeError):
    """Native commit returned but exact readback failed. Do not blindly retry."""


@dataclass(frozen=True)
class BoardTarget:
    instance: str
    path: Path


@dataclass(frozen=True)
class BoardRef:
    board: str
    instance: str
    device: int
    inode: int


@dataclass(frozen=True)
class Assignment:
    owner: str  # Native task assignee, not the core Wait's routed answer owner.
    workspace: str
    kind: str = 'dir'
    branch: str | None = None
    project: str | None = None
    tenant: str | None = None


@dataclass(frozen=True)
class ParkRef:
    board: BoardRef
    task_id: str
    event_id: int
    run_id: int
    assignment: Assignment
    reason: str  # Exact native reason, including the SEAP park marker.


@dataclass(frozen=True)
class Observation:
    status: str
    run_id: int | None
    assignment: Assignment | None
    park: ParkRef | None
    blocked_by_parent: bool


@dataclass(frozen=True)
class AnswerReceipt:
    park: ParkRef
    operation_tag: str
    comment_id: int
    author: str
    body: str


@dataclass(frozen=True)
class LandingReceipt:
    answer: AnswerReceipt
    event_id: int
    status: str


@dataclass(frozen=True)
class StartedRun:
    run_id: int
    claim_event_id: int
    spawn_event_id: int
    assignment: Assignment


@dataclass(frozen=True)
class Reconciliation:
    state: str
    answer: AnswerReceipt | None = None
    landing: LandingReceipt | None = None
    actual: StartedRun | None = None


def _text(value):
    if not isinstance(value, str) or not value or value.strip() != value or '\0' in value:
        raise ValueError('expected nonempty canonical text')
    return value


def _id(value):
    if type(value) is not int or not 0 < value < 2**63:
        raise ValueError('expected a positive SQLite integer ID')
    return value


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def _payload(reason):
    # Exact serialization of the pinned Hermes deadline-free scheduled event.
    return json.dumps({'reason': reason}, ensure_ascii=False)


def _operation_tag(key):
    if not isinstance(key, str) or not _KEY.fullmatch(key):
        raise ValueError('expected a private UUID hex operation key')
    return sha256(b'SEAP Hermes answer v1\0' + key.encode('ascii')).hexdigest()


def _pin_path(root, name):
    path = root.joinpath(*name.split('.'))
    return path.with_suffix('.py') if name != 'hermes_cli' else path / '__init__.py'


def _check_sources(root, release=None):
    candidates = tuple(_RELEASE_PINS) if release is None else (release,)
    # Match a complete release, never a per-file union. Read each source once
    # even when comparing more than one set of pins.
    names = dict.fromkeys(name for candidate in candidates for name in _RELEASE_PINS[candidate])
    for name in names:
        path = _pin_path(root, name)
        if path.resolve(strict=True) != path:
            raise UnsupportedHost(f'unsupported Hermes source path: {name}')
        digest = sha256(path.read_bytes()).hexdigest()
        candidates = tuple(candidate for candidate in candidates if _RELEASE_PINS[candidate].get(name) == digest)
        if not candidates:
            raise UnsupportedHost(f'unsupported Hermes source: {name} (no matching reviewed source set)')
    return candidates[0]


def _load_native(root):
    try:
        release = _check_sources(root)
        spec = importlib.util.find_spec('hermes_cli')
        if spec is None or not spec.origin or Path(spec.origin).resolve() != _pin_path(root, 'hermes_cli'):
            raise UnsupportedHost('put the reviewed Hermes root on the trusted Python import path')
        kb = importlib.import_module('hermes_cli.kanban_db')
        for name in _RELEASE_PINS[release]:
            mod = importlib.import_module(name)
            if Path(mod.__file__).resolve() != _pin_path(root, name):
                raise UnsupportedHost(f'unexpected native import origin: {name}')
        for attr, name in (
            ('unblock_task', 'hermes_cli.kanban_db'), ('add_comment', 'hermes_cli.kanban_db'),
            ('schedule_task', 'hermes_cli.kanban_db_schedule'), ('write_txn', 'hermes_cli.kanban_db_connect'),
        ):
            if getattr(kb, attr).__module__ != name:
                raise UnsupportedHost(f'unexpected native API origin: {attr}')
        return kb, release
    except (OSError, ValueError, ImportError, AttributeError, TypeError) as exc:
        raise UnsupportedHost('cannot load pinned Hermes sources') from exc


# A successful result for this parked generation can arrive after scheduling.
# Other generations, failures and unknown events invalidate the park.
_CURRENT = '''
    t.status = 'scheduled' AND t.scheduled_until IS NULL
    AND t.current_run_id IS NULL AND t.claim_lock IS NULL
    AND t.claim_expires IS NULL AND t.worker_pid IS NULL
    AND t.id = ? AND t.assignee = ? AND t.workspace_path = ? AND t.workspace_kind = ?
    AND t.branch_name IS ? AND t.project_id IS ? AND t.tenant IS ?
    AND EXISTS (SELECT 1 FROM main.task_events e JOIN main.task_runs r ON r.id = e.run_id
                 WHERE e.id = ? AND e.task_id = t.id AND e.kind = 'scheduled'
                   AND e.run_id = ? AND e.payload = ?
                   AND r.task_id = t.id AND r.profile = t.assignee
                   AND r.status = 'scheduled' AND r.outcome = 'scheduled' AND r.ended_at IS NOT NULL)
    AND NOT EXISTS (SELECT 1 FROM main.task_events later
                     WHERE later.task_id = t.id AND later.id > ? AND later.kind <> 'commented'
                       AND NOT COALESCE((later.kind='worker_result' AND later.run_id=?
                           AND json_extract(later.payload,'$.exit_code')=0),0))
'''
_PARENT = '''SELECT 1 FROM main.task_links l LEFT JOIN main.tasks p ON p.id = l.parent_id
             WHERE l.child_id = t.id AND (p.id IS NULL OR p.status IS NULL
                                            OR p.status NOT IN ('done', 'archived'))'''
_ASSIGNMENT = '''t.id = ? AND t.assignee = ? AND t.workspace_path = ? AND t.workspace_kind = ?
                 AND t.branch_name IS ? AND t.project_id IS ? AND t.tenant IS ?'''


def _assignment(row):
    value = Assignment(row['assignee'], row['workspace_path'], row['workspace_kind'],
                       row['branch_name'], row['project_id'], row['tenant'])
    try:
        _assignment_params('', value)
    except ValueError:
        return None
    return value


def _assignment_params(task_id, a):
    if not isinstance(a, Assignment) or a.kind not in ('dir', 'worktree'):
        raise ValueError('expected a persistent assigned workspace')
    _text(a.owner)
    _text(a.workspace)
    if not Path(a.workspace).is_absolute():
        raise ValueError('expected an absolute assigned workspace path')
    for item in (a.branch, a.project, a.tenant):
        if item is not None:
            _text(item)
    return (task_id, a.owner, a.workspace, a.kind, a.branch, a.project, a.tenant)


def _park_reason(board, task_id, run_id, assignment, reason):
    encoded = _PARK_TAG + _json({'board': asdict(board), 'task_id': task_id, 'run_id': run_id,
                                 'assignment': asdict(assignment), 'reason': _text(reason)})
    if 'SCHEDULED_UNTIL' in encoded:
        raise ValueError('deadline markers are not supported')
    return encoded


def _park_params(park):
    event = _id(park.event_id)
    return (*_assignment_params(park.task_id, park.assignment), event, _id(park.run_id),
            _payload(park.reason), event, park.run_id)


def _answer_prefix(tag):
    return _ANSWER_TAG + tag + ' '


def _answer_body(park, tag, author, answer):
    return _answer_prefix(tag) + _json({'park': asdict(park), 'author': _text(author), 'answer': _text(answer)})


def _first_event(conn, task_id, after, parked_run=None):
    return conn.execute('''SELECT id, kind, run_id, payload FROM main.task_events
                           WHERE task_id = ? AND id > ? AND kind <> 'commented'
                           AND NOT COALESCE((kind='worker_result' AND run_id=?
                               AND json_extract(payload,'$.exit_code')=0),0)
                           ORDER BY id LIMIT 1''', (task_id, after, parked_run)).fetchone()


def _current(conn, park):
    return conn.execute('SELECT 1 FROM main.tasks t WHERE ' + _CURRENT, _park_params(park)).fetchone() is not None


def _quoted(conn, sql, params):
    # SQLite does not allow bound parameters in trigger definitions. All dynamic
    # values are quoted by SQLite; all SQL text is from fixed strings above.
    chunks = sql.split('?')
    if len(chunks) != len(params) + 1:
        raise UnsupportedHost('invalid native guard bindings')
    return chunks[0] + ''.join(conn.execute('SELECT quote(?)', (value,)).fetchone()[0] + tail
                                for value, tail in zip(params, chunks[1:]))


def _install_veto(conn, predicate, params):
    expr = _quoted(conn, predicate, params)
    conn.execute(f'''CREATE TEMP TRIGGER seap_native_veto BEFORE UPDATE OF status ON main.tasks
                     FOR EACH ROW WHEN NOT COALESCE(({expr}), 0)
                     BEGIN SELECT RAISE(ABORT, '{_VETO}'); END''')


def _schema_version(conn):
    return conn.execute('PRAGMA main.schema_version').fetchone()[0]


def _invoke(action):
    try:
        if action() is not True:
            raise Refused('native task or run is no longer current')
    except sqlite3.IntegrityError as exc:
        if str(exc) != _VETO:
            raise
        raise Refused(_VETO) from None


def _own_event_id(conn):
    # Both pinned transitions insert their event last. This connection-local
    # ID cannot be advanced by a concurrent writer after the native commit.
    event_id = conn.execute('SELECT last_insert_rowid()').fetchone()[0]
    if not event_id:
        raise Unconfirmed('native transition returned without a local event ID')
    return _id(event_id)


# Tables and columns whose SQLite semantics the adapter depends on. Refuse
# older boards, views, tampered event IDs and unexpected persistent triggers.
_REQUIRED_COLUMNS = {
    'tasks': 'id status assignee workspace_kind workspace_path branch_name project_id tenant current_run_id '
             'scheduled_until claim_lock claim_expires worker_pid consecutive_failures last_failure_error',
    'task_events': 'id task_id run_id kind payload created_at',
    'task_comments': 'id task_id author body created_at',
    'task_runs': 'id task_id profile status outcome ended_at claim_expires claim_lock worker_pid worker_started_at '
                 'summary metadata error',
    'task_links': 'parent_id child_id',
}


def _check_schema(conn):
    if conn.execute("SELECT 1 FROM main.sqlite_master WHERE type = 'trigger' LIMIT 1").fetchone():
        raise UnsupportedHost('persistent board triggers are unsupported')
    for table, required in _REQUIRED_COLUMNS.items():
        schema = conn.execute("SELECT sql FROM main.sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()
        columns = {r['name']: r for r in conn.execute(f'PRAGMA main.table_info({table})')}
        if not schema or not set(required.split()) <= columns.keys():
            raise UnsupportedHost(f'unsupported Hermes board table: {table}')
        if table in ('task_events', 'task_comments', 'task_runs') and (
            columns['id']['type'] != 'INTEGER' or columns['id']['pk'] != 1
            or 'id INTEGER PRIMARY KEY AUTOINCREMENT' not in ' '.join(schema['sql'].split())
        ):
            raise UnsupportedHost(f'unstable ID sequence: {table}')


class NativeBoard:
    """Dedicated, short-lived existing-file connections; trusted host use only."""

    def __init__(self, *, hermes_root: Path, board: str, resolve_board: Callable[[str], BoardTarget]):
        self._root = Path(hermes_root).resolve()
        self._resolve = resolve_board
        self._board_name = _text(board)
        self._path, self._ref = self._target()
        self._kb, self._release = _load_native(self._root)

    @property
    def board(self) -> BoardRef:
        return self._ref

    def _target(self):
        target = self._resolve(self._board_name)
        if not isinstance(target, BoardTarget) or not isinstance(target.path, Path):
            raise UnsupportedHost('trusted resolver did not supply an existing board')
        try:
            _text(target.instance)
            path, info = target.path.resolve(strict=True), target.path.stat()
            if not target.path.is_absolute() or target.path != path or not stat.S_ISREG(info.st_mode) or not info.st_ino:
                raise UnsupportedHost('expected a canonical local board file with stable file identity')
            return path, BoardRef(self._board_name, target.instance, info.st_dev, info.st_ino)
        except (OSError, ValueError) as exc:
            raise UnsupportedHost('board file/instance unavailable') from exc

    def _bound(self):
        if self._target() != (self._path, self._ref):
            raise UnsupportedHost('board instance or file changed')

    @contextmanager
    def _db(self, *, read=False):
        try:
            # Loaded native modules cannot follow an on-disk version switch.
            _check_sources(self._root, self._release)
        except OSError as exc:
            raise UnsupportedHost('pinned Hermes sources unavailable') from exc
        self._bound()
        with closing(sqlite3.connect(self._path.as_uri() + '?mode=rw', uri=True,
                                     isolation_level=None, timeout=0.15)) as conn:
            conn.row_factory = sqlite3.Row
            main = conn.execute('PRAGMA database_list').fetchone()
            if main['name'] != 'main' or Path(main['file']).resolve() != self._path:
                raise UnsupportedHost('unexpected SQLite backing file')
            self._bound()
            conn.execute('PRAGMA foreign_keys = ON')
            conn.execute('PRAGMA trusted_schema = OFF')
            if read:
                conn.execute('PRAGMA query_only = ON')
                conn.execute('BEGIN')
            version = _schema_version(conn)
            _check_schema(conn)
            if _schema_version(conn) != version:
                raise UnsupportedHost('board schema changed during verification')
            yield conn, version

    def _register_guard(self, conn, version, authorize):
        def permit():
            self._bound()
            return int(_schema_version(conn) == version and authorize() is True)

        conn.create_function('seap_native_authorized', 0, permit)

    def _validate_park(self, park):
        if not isinstance(park, ParkRef) or park.board != self._ref:
            raise Refused('park is not from this board instance')
        _text(park.task_id)
        _park_params(park)
        try:
            message = json.loads(park.reason.removeprefix(_PARK_TAG))['reason']
            if park.reason == _park_reason(self._ref, park.task_id, park.run_id, park.assignment, message):
                return
        except (TypeError, KeyError, ValueError):
            pass
        raise Refused('unsupported native park marker')

    def observe(self, task_id: str) -> Observation | None:
        """Read one exact task. Unsupported parks are visible as status, not authority."""
        _text(task_id)
        with self._db(read=True) as (conn, _):
            row = conn.execute(f'''SELECT t.*, EXISTS ({_PARENT}) AS parent_blocked
                                   FROM main.tasks t WHERE t.id = ?''', (task_id,)).fetchone()
            if not row:
                return None
            assignment, park = _assignment(row), None
            if assignment and row['status'] == 'scheduled' and row['scheduled_until'] is None:
                last = conn.execute('''SELECT id, run_id, kind, payload FROM main.task_events
                                       WHERE task_id = ? AND kind NOT IN ('commented','worker_result')
                                       ORDER BY id DESC LIMIT 1''', (task_id,)).fetchone()
                if last and last['kind'] == 'scheduled':
                    try:
                        reason = json.loads(last['payload'])['reason']
                        candidate = ParkRef(self._ref, task_id, last['id'], last['run_id'], assignment, reason)
                        self._validate_park(candidate)
                        if _current(conn, candidate):
                            park = candidate
                    except (AttributeError, KeyError, TypeError, ValueError, Refused):
                        pass
            return Observation(row['status'], row['current_run_id'], assignment, park, bool(row['parent_blocked']))

    def park(self, task_id: str, *, expected_run_id: int, assignment: Assignment, reason: str,
             authorize=lambda: True) -> ParkRef:
        """Park only the exact ready-origin claimed run, with a deadline-free marker."""
        _text(task_id)
        run_id = _id(expected_run_id)
        marker = _park_reason(self._ref, task_id, run_id, assignment, reason)
        event_id = self._schedule(task_id, run_id, assignment, marker, authorize)
        return ParkRef(self._ref, task_id, event_id, run_id, assignment, marker)

    def schedule_manual_stop(self, task_id: str, *, expected_run_id: int, assignment: Assignment, authorize) -> int:
        """End an undelivered wait natively without creating a releasable Flow park."""
        return self._schedule(_text(task_id), _id(expected_run_id), assignment, _MANUAL_STOP_REASON, authorize)

    def park_in_transaction(self, conn: sqlite3.Connection, version: int, task_id: str, *,
                            expected_run_id: int, claim: str, assignment: Assignment, reason: str,
                            authorize: Callable[[sqlite3.Connection], bool]) -> ParkRef:
        """Schedule in this board's open write transaction; never begin or commit here.

        The caller opens _db() and native write_txn(), queues and validates the
        independent task on that same connection, and lets any exception roll
        back the entire transaction. The trusted guard reads current policy on
        conn under the write lock. A ParkRef becomes durable only after commit.
        """
        self._bound()
        main = conn.execute('PRAGMA database_list').fetchone()
        if (not conn.in_transaction or main[1] != 'main' or not main[2]
                or Path(main[2]).resolve() != self._path or _schema_version(conn) != version):
            raise UnsupportedHost('expected the verified board write transaction')
        run_id = _id(expected_run_id)
        marker = _park_reason(self._ref, _text(task_id), run_id, assignment, reason)
        if authorize(conn) is not True:
            raise Refused('Trusted policy denied request')
        # schedule_task owns a non-nestable write_txn. Reproduce its deadline-free
        # UPDATE here, then use the same native run finalizer and event writer.
        changed = conn.execute(f'''UPDATE main.tasks AS t SET status='scheduled',
                claim_lock=NULL, claim_expires=NULL, worker_pid=NULL, scheduled_until=NULL
            WHERE {_ASSIGNMENT} AND t.status='running' AND t.current_run_id=?
              AND t.claim_lock=? AND t.claim_expires>unixepoch() AND NOT EXISTS ({_PARENT})
              AND EXISTS (SELECT 1 FROM main.task_runs r JOIN main.task_events e
                          ON e.task_id=r.task_id AND e.run_id=r.id
                          WHERE r.id=t.current_run_id AND r.task_id=t.id AND r.profile=t.assignee
                            AND r.status='running' AND r.ended_at IS NULL AND r.claim_lock=t.claim_lock
                            AND r.claim_expires>unixepoch() AND e.kind='claimed' AND json_valid(e.payload)
                            AND json_type(e.payload,'$.source_status') IS NULL
                            AND json_extract(e.payload,'$.run_id')=r.id)''',
            (*_assignment_params(task_id, assignment), run_id, _text(claim))).rowcount
        if changed != 1 or self._kb._end_run(
                conn, task_id, outcome='scheduled', status='scheduled', summary=marker) != run_id:
            raise Refused('native task or run is no longer current')
        self._kb._append_event(conn, task_id, 'scheduled', {'reason': marker}, run_id=run_id)
        receipt = ParkRef(self._ref, task_id, _own_event_id(conn), run_id, assignment, marker)
        if not _current(conn, receipt):
            raise Refused('native schedule did not produce the exact park')
        return receipt

    def _schedule(self, task_id, run_id, assignment, reason, authorize):
        binding = _assignment_params(task_id, assignment)
        with self._db() as (conn, version):
            self._register_guard(conn, version, authorize)
            _install_veto(conn, f'''CASE WHEN NEW.status = 'scheduled' AND NEW.scheduled_until IS NULL
                AND OLD.id = NEW.id AND OLD.status = 'running' AND OLD.current_run_id = ?
                AND OLD.claim_lock IS NOT NULL
                AND EXISTS (SELECT 1 FROM main.tasks t JOIN main.task_runs r ON r.id = t.current_run_id
                            JOIN main.task_events e ON e.task_id = t.id AND e.run_id = r.id
                             WHERE t.id = OLD.id AND {_ASSIGNMENT} AND r.task_id = t.id
                               AND r.profile = t.assignee AND r.status = 'running' AND r.ended_at IS NULL
                               AND e.kind = 'claimed' AND json_valid(e.payload)
                               AND json_type(e.payload, '$.source_status') IS NULL
                               AND json_extract(e.payload, '$.run_id') = r.id)
                THEN seap_native_authorized() ELSE 0 END''', (run_id, *binding))
            _invoke(lambda: self._kb.schedule_task(conn, task_id, reason=reason, expected_run_id=run_id, until=None))
            event_id = _own_event_id(conn)
            event = conn.execute('''SELECT id FROM main.task_events WHERE task_id = ? AND kind = 'scheduled'
                                    AND id = ? AND run_id = ? AND payload = ?''',
                                 (task_id, event_id, run_id, _payload(reason))).fetchone()
            if event is None:
                raise Unconfirmed('native schedule committed without verifiable event history')
            return event_id

    def _find_answer(self, conn, park, tag):
        prefix = _answer_prefix(tag)
        rows = conn.execute('''SELECT id, author, body FROM main.task_comments
                               WHERE task_id = ? AND substr(body, 1, ?) = ? LIMIT 2''',
                            (park.task_id, len(prefix), prefix)).fetchall()
        if not rows:
            return None
        if len(rows) != 1:
            raise Refused('ambiguous answer operation tag')
        row = rows[0]
        try:
            answer = json.loads(row['body'][len(prefix):])['answer']
            if row['body'] == _answer_body(park, tag, row['author'], answer):
                return AnswerReceipt(park, tag, row['id'], row['author'], row['body'])
        except (KeyError, TypeError, ValueError):
            pass
        raise Refused('answer operation tag has conflicting content or park')

    def answer_receipt(self, park: ParkRef, *, key: str) -> AnswerReceipt | None:
        self._validate_park(park)
        with self._db(read=True) as (conn, _):
            return self._find_answer(conn, park, _operation_tag(key))

    def record_answer(self, park: ParkRef, *, key: str, author: str, answer: str) -> AnswerReceipt:
        """Persist exact, trusted resolution content. Identical retries are readbacks."""
        self._validate_park(park)
        tag = _operation_tag(key)
        body = _answer_body(park, tag, author, answer)
        with self._db() as (conn, version), self._kb.write_txn(conn):
            self._bound()
            if _schema_version(conn) != version:
                raise UnsupportedHost('board schema changed before answer commit')
            if prior := self._find_answer(conn, park, tag):
                if (prior.author, prior.body) != (author, body):
                    raise Refused('answer operation key was reused with different content')
                return prior
            if not _current(conn, park):
                raise Refused('park is not current')
            comment_id = self._kb.add_comment(conn, park.task_id, author, body)
            receipt = self._find_answer(conn, park, tag)
            if receipt != AnswerReceipt(park, tag, comment_id, author, body):
                raise Refused('native comment acknowledgement did not match')
            return receipt

    def release(self, receipt: AnswerReceipt, *, authorize: Callable[[], bool]) -> LandingReceipt:
        """Apply a single exact release inside native unblock_task's own write lock."""
        if not isinstance(receipt, AnswerReceipt) or not callable(authorize):
            raise ValueError('exact answer receipt and trusted authorization predicate required')
        park = receipt.park
        self._validate_park(park)
        _id(receipt.comment_id)
        _text(receipt.author)
        _text(receipt.body)
        if not isinstance(receipt.operation_tag, str) or not re.fullmatch('[0-9a-f]{64}', receipt.operation_tag):
            raise ValueError('invalid answer operation tag')
        with self._db() as (conn, version):
            if self._find_answer(conn, park, receipt.operation_tag) != receipt:
                raise Refused('missing or conflicting exact answer receipt')

            self._register_guard(conn, version, authorize)
            prefix = _answer_prefix(receipt.operation_tag)
            _install_veto(conn, f'''CASE WHEN OLD.id = ? AND NEW.id = OLD.id
                AND NEW.status IN ('ready', 'review')
                AND EXISTS (SELECT 1 FROM main.tasks t WHERE t.id = OLD.id AND {_CURRENT}
                             AND NOT EXISTS ({_PARENT}))
                AND EXISTS (SELECT 1 FROM main.task_comments c WHERE c.task_id = OLD.id
                              AND c.id = ? AND c.author = ? AND c.body = ?)
                AND (SELECT count(*) FROM main.task_comments c WHERE substr(c.body, 1, ?) = ?) = 1
                THEN seap_native_authorized() ELSE 0 END''',
                (park.task_id, *_park_params(park), receipt.comment_id, receipt.author, receipt.body,
                 len(prefix), prefix))
            # No outer transaction. The TEMP trigger is the CAS, not the earlier
            # receipt read. Any native pre-update dangling-run recovery rolls back
            # on veto with the rest of the transaction.
            _invoke(lambda: self._kb.unblock_task(conn, park.task_id))
            event_id = _own_event_id(conn)
            event = _first_event(conn, park.task_id, park.event_id, park.run_id)
            status = _landing_status(event)
            if status is None or event['id'] != event_id:
                raise Unconfirmed('native release committed without verifiable landing history')
            return LandingReceipt(receipt, event_id, status)

    def reconcile(self, park: ParkRef, *, key: str, landing: LandingReceipt | None = None) -> Reconciliation:
        """Never infer keyed landing from an answer and an unkeyed native event."""
        self._validate_park(park)
        with self._db(read=True) as (conn, _):
            answer = self._find_answer(conn, park, _operation_tag(key))
            event = _first_event(conn, park.task_id, park.event_id, park.run_id)
            if landing is None:
                if answer is None:
                    return Reconciliation('MISSING')
                state = 'ANSWERED' if _current(conn, park) else 'UNATTRIBUTED'
                return Reconciliation(state, answer)
            if answer is None or landing.answer != answer or not event or (
                event['id'], _landing_status(event)
            ) != (landing.event_id, landing.status) or landing.status not in ('ready', 'review'):
                raise Refused('keyed landing receipt no longer matches native history')
            actual = self._later_run(conn, landing)
            return Reconciliation('STARTED' if actual else 'LANDED', answer, landing, actual)

    @staticmethod
    def _later_run(conn, landing):
        park = landing.answer.park
        claim = _first_event(conn, park.task_id, landing.event_id)
        if not claim or claim['kind'] != 'claimed' or not claim['run_id'] or claim['run_id'] <= park.run_id:
            return None
        run_id = claim['run_id']
        spawn = _first_event(conn, park.task_id, claim['id'])
        if not spawn or spawn['kind'] not in ('spawned', 'worker_registered') or spawn['run_id'] != run_id:
            return None
        row = conn.execute(f'''SELECT r.worker_pid, r.worker_started_at
                               FROM main.task_runs r JOIN main.tasks t ON r.task_id = t.id
                               WHERE {_ASSIGNMENT} AND r.id = ? AND r.profile = t.assignee''',
                           (*_assignment_params(park.task_id, park.assignment), run_id)).fetchone()
        if row is None or not row['worker_pid'] or row['worker_started_at'] in (None, '', 'unverified'):
            return None
        try:
            p, started = json.loads(claim['payload']), json.loads(spawn['payload'])
            if (p['run_id'] == run_id and p.get('source_status', 'ready') == landing.status
                    and started['pid'] == row['worker_pid'] and started['started_at'] == row['worker_started_at']):
                return StartedRun(run_id, claim['id'], spawn['id'], park.assignment)
        except (AttributeError, KeyError, TypeError, ValueError):
            pass
        return None


def _landing_status(event):
    if not event or event['kind'] != 'unblocked' or event['run_id'] is not None:
        return None
    # Pinned native ready -> NULL payload, unlike deadline wake which emits
    # deadline/reason keys. Review is reserved for a matching native landing.
    if event['payload'] is None:
        return 'ready'
    if event['payload'] == '{"status": "review", "resume_status": "review"}':
        return 'review'
    return None
