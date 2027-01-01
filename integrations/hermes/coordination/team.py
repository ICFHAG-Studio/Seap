"""Cooperative event waits on a pinned Hermes 1.1.2 board.

Enrollment, the board and external policy files must be operator-controlled.
Keep external path/hold policy stable through each call and use workers that do
not leave untracked child processes. This is not a sandbox or a resource grant.
"""
from contextlib import ExitStack
from dataclasses import asdict
import os
from pathlib import Path
import re
import sqlite3
import subprocess

from pipeline import flow, resource_queue
from pipeline.landing import empty_claims, inspect, read_small, registry
from pipeline.providers import resolve as resolve_providers
from .native import (AnswerReceipt, BoardTarget, NativeBoard, ParkRef, Refused,
                     _answer_body, _assignment, _current, _json, _operation_tag,
                     _park_reason, _schema_version, _CURRENT, _PARENT, _park_params, _own_event_id,
                     _first_event, _landing_status)
from .worker import active_run, delivery_key, owned, parents_clear, pid_exited, prior_worker_exited

_REQUEST = 'seap_team_requested'
_RESOLUTION = 'seap_team_resolved'
_CREATED_BY = 'seap-team'
_BODY = ('Technical decision only. Verify the condition and evidence, then call seap_flow resolve '
         'with verified=true, answer and evidence after the requesting worker exits. '
         'Do not edit the project, change criteria or permissions, or unblock it directly.\n\n')
_ERRORS = (OSError, ValueError, TypeError, KeyError, AttributeError, sqlite3.Error, subprocess.SubprocessError)


def _require(ok, message):
    if not ok:
        raise Refused(message)


def _path(value, kind='dir'):
    _require(isinstance(value, str) and bool(value), 'Expected an absolute team path')
    path = Path(value)
    inspect(path, kind)
    return path


def _overlap(a, b):
    return a.is_relative_to(b) or b.is_relative_to(a)


def _text(value):
    _require(isinstance(value, str) and 0 < len(value.strip()) <= 8192 and '\0' not in value,
             'Expected nonempty bounded decision text')
    return value.strip()


def _git(path, *args):
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith('GIT_')}
    env['GIT_OPTIONAL_LOCKS'] = '0'
    return subprocess.check_output(['git', '--no-replace-objects', '-C', str(path), *args],
                                   env=env, timeout=5, text=True, encoding='utf-8',
                                   stderr=subprocess.DEVNULL).rstrip('\n')


def _queue_and_park(board, worker, assignment, reason, create, authorize):
    """Only dependency on the shared atomic park primitive."""
    with board._db() as (conn, version), board._kb.write_txn(conn):
        board._bound()
        _require(_schema_version(conn) == version, 'Board schema changed')
        target = create(conn)
        park = board.park_in_transaction(conn, version, worker.task, expected_run_id=worker.run,
                                         claim=worker.claim, assignment=assignment, reason=reason,
                                         authorize=authorize)
    return park.event_id, target


def _claim_event(conn, row, run, lock):
    facts = conn.execute('''SELECT id,payload FROM task_events WHERE task_id=? AND run_id=?
                            AND kind='claimed' LIMIT 2''', (row['id'], run)).fetchall()
    if len(facts) == 1:
        event, raw = facts[0]
        data = flow.decode_json(raw)
        if (isinstance(data, dict) and 'source_status' not in data and type(data.get('run_id')) is int
                and (data['run_id'], data.get('assignee'), data.get('lock')) == (run, row['assignee'], lock)):
            return event
    return None


def _blocks_clear(conn, row, claim):
    if row['block_kind'] is None:
        return True
    if row['block_kind'] != 'needs_input':
        return False
    # Native unblock retains its recurrence diagnostics. Admit only a ready
    # unblock of the latest matching block before this distinct claim.
    block = conn.execute('''SELECT id,run_id,kind,payload FROM task_events WHERE task_id=? AND id<?
        AND kind IN ('blocked','block_loop_detected','dependency_wait') ORDER BY id DESC LIMIT 1''',
        (row['id'], claim)).fetchone()
    if not block or block['kind'] != 'blocked':
        return False
    block_event, old_run, _, raw = block
    wake = conn.execute('''SELECT run_id,kind,payload FROM task_events WHERE task_id=? AND id>? AND id<?
        AND kind NOT IN ('commented','worker_result') ORDER BY id LIMIT 1''',
        (row['id'], block_event, claim)).fetchone()
    if not wake or tuple(wake) != (None, 'unblocked', None):
        return False
    fact = flow.decode_json(raw)
    if (not isinstance(fact, dict) or fact.get('kind') != 'needs_input' or fact.get('source_status') != 'ready'
            or fact.get('recurrences') != row['block_recurrences'] or fact.get('classified_in_place')):
        return False
    if old_run is None:  # Native block of a ready card, no run to wait for.
        return True
    ended = conn.execute('''SELECT worker_pid FROM task_runs WHERE task_id=? AND id=?
        AND status='blocked' AND outcome='blocked' AND ended_at IS NOT NULL''', (row['id'], old_run)).fetchone()
    if ended is None:
        return False
    pids = [flow.decode_json(r[0]).get('pid') for r in conn.execute('''SELECT payload FROM task_events
        WHERE task_id=? AND run_id=? AND kind IN ('spawned','worker_registered','worker_bound')''', (row['id'], old_run))]
    if ended[0] is not None:
        pids.append(ended[0])
    return all(pid_exited(pid) for pid in set(pids))


def _open_requests(conn):
    return conn.execute('''SELECT e.id,e.task_id,e.run_id,e.payload FROM task_events e WHERE e.kind=? AND NOT EXISTS (
        SELECT 1 FROM task_events r WHERE r.task_id=e.task_id AND r.run_id=e.run_id AND r.kind=?
        AND r.id>e.id AND json_extract(r.payload,'$.request_event')=e.id)''', (_REQUEST, _RESOLUTION))


def _no_cycle(pending, source, sender, resolver):
    graph = {}
    for _, task, _, data in pending:
        _require(task != source, 'The source already has an unresolved team wait')
        graph.setdefault(data['sender'], set()).add(data['resolver'])
    todo, seen = [resolver], set()
    while todo:
        role = todo.pop()
        _require(role != sender, 'This request would create a team wait cycle')
        if role not in seen:
            seen.add(role)
            todo.extend(graph.get(role, ()))


class TeamSession:
    """Request from an assigned project workspace; resolve only from its decision card."""
    def __init__(self, config, worker):
        team = config.get('team')
        roles = config.get('roles')
        capacity = config.get('capacity')
        _require(config.get('mode') == 'team_worker' and 'local' not in config
                 and isinstance(team, dict) and team.keys() == {'worktrees', 'resolver_root', 'holds'}
                 and flow.names(roles) and all(re.fullmatch('[a-z][a-z0-9_-]*', role) for role in roles)
                 and config.get('profile') == worker.profile and worker.profile in roles
                 and type(capacity) is int and capacity > 0, 'Invalid team enrollment')
        self.worker, self.roles, self.capacity = worker, frozenset(roles), capacity
        self.root = _path(config['project'])
        self.worktrees, self.scratch = (_path(team[key]) for key in ('worktrees', 'resolver_root'))
        self.holds = Path(team['holds'])
        _require(self.holds.is_absolute() and '..' not in self.holds.parts
                 and not _overlap(self.scratch, self.worktrees) and not _overlap(self.scratch, self.root)
                 and not any(self.holds.is_relative_to(path) for path in (self.worktrees, self.scratch)),
                 'Team holds, assigned worktrees and decision scratch must be separate')
        self.database = _path(config['database'], 'file')
        target = BoardTarget(config['instance'], self.database)
        self.board = NativeBoard(hermes_root=_path(config['hermes']), board=config['board'], resolve_board=lambda _: target)
        ref = self.board.board
        _require(self.board._release[0] == '1.1.2' and [ref.device, ref.inode] == config.get('file_id'),
                 'Expected the enrolled, pinned Hermes 1.1.2 board file')

    def _actor(self, conn):
        from agent.delegation_context import owned_kanban_task
        from hermes_cli.kanban_db_dispatch import _process_fingerprint

        w = self.worker
        expected = dict(HERMES_PROFILE=w.profile, HERMES_SESSION_SOURCE='kanban',
                        HERMES_KANBAN_BOARD=self.board.board.board, HERMES_KANBAN_RUN_ID=str(w.run),
                        HERMES_KANBAN_CLAIM_LOCK=w.claim)
        _require(owned_kanban_task() == w.task and not os.getenv('HERMES_KANBAN_GOAL_MODE')
                 and all(os.getenv(key) == val for key, val in expected.items())
                 and _path(os.getenv('HERMES_KANBAN_DB'), 'file') == self.database
                 and _path(os.getenv('HERMES_KANBAN_WORKSPACES_ROOT')) == self.scratch,
                 'Not the enrolled team board worker')
        row = active_run(conn, w.task, w.run)
        _require(row is not None and owned(conn, w) and parents_clear(conn, w.task),
                 'The live team claim or prerequisites changed')
        claim = _claim_event(conn, row, w.run, w.claim)
        prefix = self.board._kb._host_prefix()
        binding = conn.execute('''SELECT id,payload FROM task_events WHERE task_id=? AND run_id=?
            AND kind='worker_bound' ORDER BY id DESC LIMIT 1''', (w.task, w.run)).fetchone()
        launch = _process_fingerprint(row['native_pid'])
        interpreter = _process_fingerprint(os.getpid())
        _require(prefix != 'unknown:' and w.claim.startswith(prefix) and claim and binding and binding[0] > claim and launch
                 and launch == row['native_started_at'] == row['worker_started_at']
                 and interpreter and interpreter == flow.decode_json(binding[1]).get('started_at'),
                 'Team worker launch or PID binding cannot be verified')
        _require(_path(os.getenv('HERMES_KANBAN_WORKSPACE')) == _path(row['workspace_path']),
                 'Worker is not in its assigned workspace')
        return row, claim

    def _project(self, row):
        assignment = _assignment(row)
        _require(assignment is not None and assignment.owner in self.roles and assignment.tenant is None
                 and row['goal_mode'] == 0 and row['created_by'] != _CREATED_BY,
                 'An assigned project workspace is required')
        workspace = _path(assignment.workspace)
        _require(self.worktrees in workspace.parents and workspace != self.root
                 and _path(_git(workspace, 'rev-parse', '--show-toplevel')) == workspace,
                 'Workspace is outside the enrolled assigned worktrees')
        if assignment.kind == 'worktree':
            _require(assignment.branch and _git(workspace, 'symbolic-ref', '--quiet', '--short', 'HEAD') == assignment.branch,
                     'Assigned branch changed')
        else:
            _require(assignment.branch is None, 'Invalid directory assignment')
        common = _path(_git(workspace, 'rev-parse', '--path-format=absolute', '--git-common-dir'))
        _require(common.is_relative_to(self.root), 'Workspace Git registry is outside the enrolled project')
        return assignment, workspace, common

    def _resources(self, workspace, common, registries):
        providers, _ = resolve_providers(workspace, 'hermes')
        _require(providers['providers']['workspace'] == 'seap', 'Unknown workspace resource authority')
        empty_claims(registries.enter_context(registry(workspace / '.seap/state/claims.db', required=True)))
        shared = registries.enter_context(registry(common / 'seap-resources.db', required=True))
        flow.validate_registry_schema(shared, 'main', flow.SHARED_SCHEMA)
        _require(not any(shared.execute(f'SELECT 1 FROM {table} LIMIT 1').fetchone() for table in flow.SHARED_SCHEMA),
                 'Active shared claim or slot')
        if resource_queue.enabled(shared, 'main'):
            _require(not shared.execute("SELECT 1 FROM seap_queue_requests WHERE state='pending' LIMIT 1").fetchone(),
                     'Pending resource ticket')

    def _holds_clear(self):
        ref = self.board.board
        _require(flow.decode_json(read_small(self.holds).decode('utf-8-sig')) ==
                 dict(board=ref.board, instance=ref.instance, holds=[]), 'Team holds present or unknown')

    @staticmethod
    def _clean(row):
        return row['consecutive_failures'] == 0 and row['last_failure_error'] in (None, '')

    def _decision(self, conn, row):
        _require(row['created_by'] == _CREATED_BY and row['workspace_kind'] == 'scratch'
                 and all(row[k] is None for k in ('project_id', 'branch_name', 'tenant', 'block_kind'))
                 and self._clean(row) and re.fullmatch(r't_[0-9a-f]{8}', row['id'])
                 and _path(row['workspace_path']) == self.scratch / row['id']
                 and not conn.execute('SELECT 1 FROM task_links WHERE child_id=? OR parent_id=?', (row['id'], row['id'])).fetchone(),
                 'An independent assigned team decision is required')

    def available(self) -> bool:
        """Read-only actor scope, not permission to transition through holds."""
        try:
            with self.board._db(read=True) as (conn, _):
                row, _ = self._actor(conn)
                if row['created_by'] == _CREATED_BY:
                    self._decision(conn, row)
                else:
                    self._project(row)
                return True
        except (Refused, *_ERRORS):
            return False

    def _pending(self, conn):
        ref = asdict(self.board.board)
        for event, task, run, raw in _open_requests(conn):
            data = flow.decode_json(raw)
            _require(isinstance(data, dict) and data.get('board') == ref
                     and (data.get('source'), data.get('run')) == (task, run), 'Unrecognized team wait history')
            yield event, task, run, data

    def _request(self, args):
        w, board = self.worker, self.board
        resolver = args.get('resolver', 'orchestrator')
        _require(args.get('resources_released') is True, 'Explicitly confirm resource release')
        _require(isinstance(resolver, str) and resolver in self.roles and resolver != w.profile,
                 'Choose a different enrolled specialist')
        question, condition, evidence = (_text(args[key]) for key in ('question', 'condition', 'evidence'))
        with board._db(read=True) as (conn, _):
            row, _ = self._actor(conn)
            assignment, workspace, common = self._project(row)
        ref = board.board
        key = delivery_key(ref.instance, ref.board, w.task, w.run)
        request = dict(board=asdict(ref), source=w.task, run=w.run, sender=w.profile, resolver=resolver,
                       assignment=asdict(assignment), question=question, condition=condition, evidence=evidence)
        body = _BODY + _json(request)
        reason = 'Team technical decision queued: ' + key
        with ExitStack() as registries:
            def check_source(conn):
                row, claim = self._actor(conn)
                _require(self._project(row) == (assignment, workspace, common) and self._clean(row)
                         and _blocks_clear(conn, row, claim), 'Source assignment or hold changed')
                self._holds_clear()
                return True

            def create(conn):
                check_source(conn)
                _no_cycle(self._pending(conn), w.task, w.profile, resolver)
                _require(not conn.execute('SELECT 1 FROM tasks WHERE idempotency_key=?', (key,)).fetchone(),
                         'A delivery already exists for this run')
                self._resources(workspace, common, registries)
                target = board._kb.create_task(conn, title=f'Technical decision for {w.task}, run {w.run}',
                    body=body, assignee=resolver, created_by=_CREATED_BY, workspace_kind='scratch',
                    board=ref.board, project_id='', idempotency_key=key, parents=())
                result = conn.execute('''SELECT status,assignee,body,workspace_kind,workspace_path,branch_name,
                    project_id,tenant,current_run_id,goal_mode,created_by FROM tasks WHERE id=?''', (target,)).fetchone()
                _require(result is not None and tuple(result) == ('ready', resolver, body, 'scratch', None, None,
                         None, None, None, 0, _CREATED_BY) and not conn.execute(
                         'SELECT 1 FROM task_links WHERE child_id=? OR parent_id=?', (target, target)).fetchone(),
                         'Native decision was not created independently in ready')
                board._kb._append_event(conn, w.task, _REQUEST, dict(request, target=target), run_id=w.run)
                return target

            event, target = _queue_and_park(board, w, assignment, reason, create, check_source)
        return dict(status='scheduled', target=target, event=event, delivery='QUEUED')

    def _resolve(self, args):
        _require(args.get('verified') is True, 'The assigned resolver must confirm verification')
        answer, evidence = (_text(args[key]) for key in ('answer', 'evidence'))
        w, board = self.worker, self.board
        with board._db(read=True) as (conn, _):
            actor, _ = self._actor(conn)
            self._decision(conn, actor)
            found = [item for item in self._pending(conn) if item[3].get('target') == w.task]
            _require(len(found) == 1, 'No exact pending wait for this decision')
            request_event, source, run, data = found[0]
        _require(data['resolver'] == w.profile and data['sender'] != w.profile and source != w.task,
                 'Only the originally assigned recipient may resolve')
        state = board.observe(source)
        park = state.park if state else None
        key = delivery_key(board.board.instance, board.board.board, source, run)
        _require(isinstance(park, ParkRef) and park.run_id == run and park.event_id > request_event
                 and asdict(park.assignment) == data['assignment']
                 and park.reason == _park_reason(park.board, source, run, park.assignment, 'Team technical decision queued: ' + key),
                 'The exact team wait is no longer current')
        with ExitStack() as registries:
            def authorize(conn):
                actor, _ = self._actor(conn)
                self._decision(conn, actor)
                _require([(e, t, r, d) for e, t, r, d in self._pending(conn) if d.get('target') == w.task] == found
                         and conn.execute('SELECT count(*) FROM tasks WHERE idempotency_key=?', (key,)).fetchone()[0] == 1
                         and actor['idempotency_key'] == key and actor['body'] == _BODY + _json(
                             {k: v for k, v in data.items() if k != 'target'}), 'Decision binding changed')
                row = conn.execute('SELECT * FROM tasks WHERE id=?', (source,)).fetchone()
                _require(row and _current(conn, park) and self._clean(row) and parents_clear(conn, source),
                         'Source wait, assignment, prerequisites or diagnostics changed')
                assignment, workspace, common = self._project(row)
                claim = conn.execute('SELECT claim_lock FROM task_runs WHERE task_id=? AND id=?', (source, run)).fetchone()
                origin = _claim_event(conn, row, run, claim[0]) if claim else None
                _require(assignment == park.assignment and origin and origin < request_event
                         and _blocks_clear(conn, row, origin), 'Source assignment or hold changed')
                self._holds_clear()
                _require(prior_worker_exited(conn, park), 'Wait for verified sender exit')
                return workspace, common

            record = dict(request_event=request_event, wait_event=park.event_id, target=w.task,
                          resolver_run=w.run, answer=answer, evidence=evidence)
            tag = _operation_tag(f'{request_event:032x}')
            body = _answer_body(park, tag, w.profile, _json(record))
            with board._db() as (conn, version), board._kb.write_txn(conn):
                board._bound()
                _require(_schema_version(conn) == version, 'Board schema changed')
                workspace, common = authorize(conn)
                self._resources(workspace, common, registries)
                receipt = board._find_answer(conn, park, tag)
                if receipt is None:
                    comment = board._kb.add_comment(conn, source, w.profile, body)
                    receipt = AnswerReceipt(park, tag, comment, w.profile, body)
                else:
                    _require(receipt.author == w.profile and receipt.body == body, 'Conflicting team answer')

                # Hermes unblock_task owns a non-nestable transaction. Only the
                # clean, ready-origin branch applies here. Keep the answer,
                # wake event and request closure under the same write lock.
                board._bound()
                _require(board._find_answer(conn, park, tag) == receipt and
                         authorize(conn) == (workspace, common), 'Team answer or authorization changed')
                changed = conn.execute(f'''UPDATE main.tasks AS t SET status='ready'
                    WHERE {_CURRENT} AND NOT EXISTS ({_PARENT}) AND t.consecutive_failures=0
                    AND COALESCE(t.last_failure_error,'')='' AND NOT EXISTS (
                        SELECT 1 FROM main.task_runs r WHERE r.task_id=t.id AND r.ended_at IS NULL)''',
                    _park_params(park)).rowcount
                _require(changed == 1, 'Team wait is no longer releasable')
                board._kb._append_event(conn, source, 'unblocked', None)
                landing = _own_event_id(conn)
                wake = _first_event(conn, source, park.event_id, run)
                _require(_landing_status(wake) == 'ready' and wake['id'] == landing, 'Missing team wake event')
                board._kb._append_event(conn, source, _RESOLUTION,
                                        dict(record, landing=landing, comment=receipt.comment_id), run_id=run)
                _require(not any(e == request_event for e, *_ in self._pending(conn)), 'Team request still open')
        return dict(status='ready', source=source, event=landing, answer=receipt.comment_id)

    def invoke(self, args):
        _require(isinstance(args, dict), 'Expected team action arguments')
        action = args.get('action')
        try:
            if action == 'request':
                _require(args.keys() <= {'action', 'question', 'condition', 'evidence', 'resources_released', 'resolver'},
                         'Unexpected team request fields')
                return self._request(args)
            if action == 'resolve':
                _require(args.keys() == {'action', 'verified', 'answer', 'evidence'}, 'Unexpected team resolution fields')
                return self._resolve(args)
            raise Refused('Team actions are request and resolve')
        except _ERRORS as exc:
            raise Refused(f'Team action could not be verified: {exc}') from None

    def manual_stop(self) -> int:
        """Safety-only native stop; never deliver a decision or authorize a resume."""
        w, board = self.worker, self.board
        try:
            with ExitStack() as registries:
                def authorize(conn):
                    row, claim = self._actor(conn)
                    _, workspace, common = self._project(row)
                    _require(self._clean(row) and _blocks_clear(conn, row, claim), 'Source diagnostic or hold changed')
                    self._holds_clear()
                    key = delivery_key(board.board.instance, board.board.board, w.task, w.run)
                    _require(not any(task == w.task for _, task, _, _ in self._pending(conn)) and not conn.execute(
                             'SELECT 1 FROM tasks WHERE idempotency_key=?', (key,)).fetchone(),
                             'An existing team delivery must be reconciled')
                    self._resources(workspace, common, registries)

                with board._db(read=True) as (conn, _):
                    row, _ = self._actor(conn)
                    assignment, _, _ = self._project(row)

                def guard():
                    try:
                        with board._db(read=True) as (conn, _):
                            authorize(conn)
                        return True
                    except (Refused, *_ERRORS):
                        return False

                return board.schedule_manual_stop(w.task, expected_run_id=w.run, assignment=assignment, authorize=guard)
        except _ERRORS as exc:
            raise Refused(f'Manual team stop could not be verified: {exc}') from None
