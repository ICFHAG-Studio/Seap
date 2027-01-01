"""Explicit, event-driven worker handoffs. No model calls or dispatcher changes."""
from contextlib import ExitStack
from dataclasses import dataclass
import json
import os
from pathlib import Path
import subprocess
from typing import Callable
from uuid import uuid4

from pipeline.coordination import Identity
from pipeline.flow import load, pin
from .native import (AnswerReceipt, Assignment, BoardRef, BoardTarget, NativeBoard, ParkRef, Refused,
                     _answer_body, _assignment, _current, _operation_tag, _schema_version)
from .worker import (Worker, active_run, delivery_key, message, owned, parents_clear, park, prior_worker_exited,
                     queue, queue_and_schedule, route, ticket_key)


@dataclass(frozen=True)
class Checkout:
    path: str
    commit: str
    tree: str


@dataclass(frozen=True)
class PolicyContext:
    action: str
    board: BoardRef
    worker: Worker
    identity: Identity
    assignment: Assignment
    request_json: str  # Canonical serialization of the proposed request, not authenticated evidence.
    target: str | None
    target_run: int | None
    park: ParkRef | None = None
    answer: str | None = None
    evidence: str | None = None


@dataclass(frozen=True)
class PolicyDecision:
    allowed: bool
    holds_clear: bool
    resources_clear: bool
    assigned: Checkout
    candidate: Checkout
    evidence_only: bool


def require(condition, reason):
    if not condition:
        raise Refused(reason)


def park_reason(identity, target, run, ack):
    return f'Technical request accepted by {target}, run {run}, key {ack["key"]}; check {identity.remaining_check}'


def local_park_reason(target, request):
    return f'Local technical request queued for {target}; request pin {pin(request)}'


def checkout_path(path):
    if not isinstance(path, str) or not Path(path).is_absolute():
        raise ValueError('Expected an absolute checkout root')
    return Path(path).resolve(strict=True)


def git_read(workspace, *args):
    # Do not let an inherited Git index, worktree, object store or replacement
    # object substitute for the assigned checkout. Do not refresh its index.
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith('GIT_')}
    env['GIT_OPTIONAL_LOCKS'] = '0'

    return subprocess.check_output(['git', '--no-replace-objects', '-c', 'core.fsmonitor=false',
                                    '-C', str(workspace), *args], env=env, timeout=5, text=True,
                                   encoding='utf-8', errors='strict', stderr=subprocess.DEVNULL)


def matches(workspace, pin):
    return (Path(git_read(workspace, 'rev-parse', '--show-toplevel').rstrip('\n')).resolve(strict=True) == workspace
            and git_read(workspace, 'rev-parse', 'HEAD', 'HEAD^{tree}').splitlines() == [pin.commit, pin.tree]
            and not git_read(workspace, 'status', '--porcelain=v1', '-z', '--untracked-files=all', '--ignore-submodules=none'))


def candidate(identity, assignment, root, policy):
    """A different checkout/pair is eligible only via an explicit QA policy grant."""
    if (not isinstance(policy, PolicyDecision) or policy.allowed is not True or policy.holds_clear is not True
            or policy.resources_clear is not True or type(policy.evidence_only) is not bool
            or not isinstance(policy.assigned, Checkout) or not isinstance(policy.candidate, Checkout)):
        return False
    try:
        assigned = checkout_path(assignment.workspace)
        pinned = checkout_path(policy.candidate.path)
        if (identity.project != root.name.lower() or not assigned.is_relative_to(root)
                or not pinned.is_relative_to(root) or assigned != checkout_path(identity.workspace)
                or assigned != checkout_path(policy.assigned.path)
                or (policy.candidate.commit, policy.candidate.tree) != (identity.commit, identity.tree)):
            return False
        if assigned == pinned:
            return ((policy.assigned.commit, policy.assigned.tree) == (identity.commit, identity.tree)
                    and matches(assigned, policy.assigned))
        return (policy.evidence_only and matches(assigned, policy.assigned) and matches(pinned, policy.candidate))
    except (ValueError, OSError, RuntimeError, subprocess.SubprocessError):
        return False


def authority_mode(config, authority):
    if config and callable(authority) and config.get('mode') == 'worker':
        return 'strict'
    if config and authority is None and config.get('mode') == 'local_worker' and isinstance(config.get('local'), dict):
        return 'local'
    return None


class Session:
    def __init__(self, config, worker, *, authority: Callable[[PolicyContext], PolicyDecision | None] | None = None):
        """Inject executable host policy; enrollment and tool args are not authority.

        The provider authenticates the exact actor, source assignment/run, request,
        designated resolver and park/answer where applicable. It independently pins
        both checkouts and pairs (including applicable review and evidence-only QA
        scope), evaluates operator/other holds and actual resource ownership/release
        and, on resolve, verifies the condition and that the prior worker ran in this
        PID namespace, has no surviving descendants and cannot launch late.
        It must be bounded, synchronous, read-only and non-reentrant. The trusted host
        must serialize/freeze external facts through the operation; SQLite locks only
        the board. Unknowns must return None or an explicit denial.
        """
        self.config, self.worker, self.authority = config, worker, authority
        self.root = Path(config['project']).resolve(strict=True)
        path = Path(config['database']).resolve(strict=True)
        target = BoardTarget(config['instance'], path)
        self.board = NativeBoard(hermes_root=Path(config['hermes']), board=config['board'],
                                 resolve_board=lambda _: target)
        require([self.board.board.device, self.board.board.inode] == config['file_id'], 'Board replaced')
        self.mode = authority_mode(config, authority)
        self.local = None
        if self.mode == 'local':
            from agent.delegation_context import owned_kanban_task
            from .local import LocalPolicy
            require(owned_kanban_task() == worker.task and worker.profile == config['profile']
                    and os.getenv('HERMES_PROFILE') == worker.profile and os.getenv('HERMES_SESSION_SOURCE') == 'kanban'
                    and os.getenv('HERMES_KANBAN_BOARD') == self.board.board.board
                    and checkout_path(os.getenv('HERMES_KANBAN_DB')) == path
                    and os.getenv('HERMES_KANBAN_RUN_ID') == str(worker.run)
                    and os.getenv('HERMES_KANBAN_CLAIM_LOCK') == worker.claim
                    and not os.getenv('HERMES_KANBAN_GOAL_MODE'), 'Not the enrolled local board worker')
            self.local = LocalPolicy(config, self.root, self.board.board, release=self.board._release)

    def source_scope(self, ident=None):
        """Read-only scope check for routing and the native-tool veto; not a write grant."""
        with self.board._db(read=True) as (conn, _):
            return self._source_scope(conn, ident)

    def _source_scope(self, conn, ident=None):
        if not self.mode or self.worker.profile not in self.config['roles']:
            return False
        if ident and (ident.task, ident.run, ident.board) != (self.worker.task, str(self.worker.run), self.board.board.board):
            return False
        if not owned(conn, self.worker):
            return False
        if self.local:
            row = active_run(conn, self.worker.task, self.worker.run)
            run = self.local.enrolled_run(conn, self.local.scope[self.local.run_key])
            return (row is not None and run is not None and self.local.source_worker(self.worker, run)
                    and self.local.source(conn, row, _assignment(row), run)
                    and self.local.live(conn, self.worker.task, self.worker.run, actor=True)
                    and (ident is None or self.local.identity_matches(ident, run)))
        return parents_clear(conn, self.worker.task)

    def manual_stop(self):
        """Safety-only stop: never deliver, acknowledge or authorize a resume."""
        board, worker = self.board, self.worker
        require(self.local and board._release[0] == '1.1.2' and worker.profile == 'qa_engineer',
                'Manual stop requires an enrolled Hermes 1.1.2 QA worker')
        state = board.observe(worker.task)
        require(state and state.assignment and state.run_id == worker.run, 'Source run changed')
        with ExitStack() as registries:
            def authorized():
                # The native schedule owns the board write lock here. Keep the
                # rollback-mode resource snapshots open through commit.
                with board._db(read=True) as (conn, _):
                    key = delivery_key(board.board.instance, board.board.board, worker.task, worker.run)
                    if not self._source_scope(conn):
                        return False
                    row = active_run(conn, worker.task, worker.run)
                    if row['native_started_at'] != row['worker_started_at'] or conn.execute(
                            'SELECT 1 FROM tasks WHERE idempotency_key=? LIMIT 1', (key,)).fetchone():
                        return False
                    return self.local.resources_clear(through_commit=registries)

            event = board.schedule_manual_stop(worker.task, expected_run_id=worker.run,
                                               assignment=state.assignment, authorize=authorized)
        state = board.observe(worker.task)
        require(state and state.status == 'scheduled' and state.run_id is None and state.park is None,
                'Unconfirmed manual stop; reconcile')
        return event

    def successor_scope(self):
        """Scope discovery for after_run only; each write still rechecks policy under its guard."""
        if not self.local or self.local.run_key != 'after_run':
            return False
        if self.worker.profile == 'qa_engineer':
            return self.source_scope()
        with self.board._db(read=True) as (conn, _):
            if not owned(conn, self.worker):
                return False
            ident, req, target_run = self.ticket(conn, self.worker.task)
            run = self.local.enrolled_run(conn, self.local.scope['after_run'])
            return (run is not None and target_run == self.worker.run and self.local.identity_matches(ident, run)
                    and req.get('local_scope') == self.local.request_binding(run))

    def policy(self, conn, action, identity, req, *, target=None, run=None, parked=None, answer=None, evidence=None,
               registries=None):
        if (not self.mode
                or self.worker.profile not in self.config['roles'] or identity.board != self.board.board.board
                or req['resolver'] not in self.config['roles']
                or not owned(conn, self.worker) or not parents_clear(conn, identity.task)):
            return False
        if action in ('request', 'park') and (identity.task, identity.run) != (self.worker.task, str(self.worker.run)):
            return False
        if parked is None:
            source = active_run(conn, identity.task, int(identity.run))
            assignment = _assignment(source) if source else None
        else:
            assignment = parked.assignment if _current(conn, parked) else None
        if not assignment or assignment.owner == req['resolver'] or assignment.owner not in self.config['roles']:
            return False
        ctx = PolicyContext(action, self.board.board, self.worker, identity, assignment,
                            json.dumps(req, sort_keys=True, ensure_ascii=False), target, run, parked, answer, evidence)
        decision = self.local.decide(conn, ctx, req, registries=registries) if self.local else self.authority(ctx)
        return candidate(identity, assignment, self.root, decision)

    def ticket(self, conn, task):
        row = conn.execute('''SELECT body,assignee,idempotency_key,current_run_id FROM tasks
            WHERE id=? AND created_by='seap' AND status='running' AND tenant IS NULL AND workspace_kind='scratch'
            AND NOT EXISTS (SELECT 1 FROM task_links WHERE child_id=?)''', (task, task)).fetchone()
        require(row and row[3], 'Independent resolver has not started')
        req = json.loads(row[0].split('\n\n', 1)[1])
        ident = Identity(**req['identity'])
        require(row[0] == message(req, local=self.local is not None) and row[1] == req['resolver'] and row[1] in self.config['roles']
                and row[2] == ticket_key(self.board, ident) and ident.board == self.board.board.board,
                'Changed resolver assignment')
        if self.local:
            matches = conn.execute('SELECT id FROM tasks WHERE idempotency_key=? LIMIT 2', (row[2],)).fetchall()
            require([r[0] for r in matches] == [task], 'Ambiguous resolver delivery')
        return ident, req, row[3]

    @staticmethod
    def ack(conn, task, run, request):
        rows = conn.execute("SELECT payload FROM task_events WHERE task_id=? AND run_id=? AND kind='seap_accepted'",
                            (task, run)).fetchall()
        if not rows:
            return None
        record = json.loads(rows[0][0])
        require(len(rows) == 1 and record['request'] == request and record['key'], 'Conflicting acknowledgement')
        return record

    def request(self, args):
        root = checkout_path(os.environ['HERMES_KANBAN_WORKSPACE'])
        require(root.is_relative_to(self.root), 'Outside enrolled project')

        def checkpoint(path):
            file = checkout_path(path)
            require(file.is_relative_to(root) and file.is_file() and file.suffix == '.json' and file.stat().st_size <= 262144,
                    'Use a checkpoint inside the assigned private workspace')
            return load(file)

        event = checkpoint(args['checkpoint'])
        require(checkout_path(event['identity']['workspace']) == root, 'Wrong worker checkout')
        history = [checkpoint(file) for file in args.get('history', [])]
        action = args['action']
        require(not self.local or action != 'park', 'Local request schedules the source; there is no separate park')
        selected = 'unsupported'
        if self.config.get('mode') == 'managed':
            selected = 'managed'
        elif self.source_scope(Identity(**event['identity'])):
            selected = 'worker'
        selected, decision, result = route(event, history, enrollment=selected)
        escalation = None
        if self.local and selected == 'worker':
            from .local import ACTIONS
            proposal = result.get('request', {})
            if proposal.get('action') == 'ESCALATE':
                escalation = self.local.fixture_repeat(event, history)
            if ((proposal.get('action') not in ACTIONS and escalation is None)
                    or (self.local.fixture_replan is not None and escalation is None)
                    or proposal.get('condition') != self.local.scope['condition']
                    or proposal.get('resolver') != self.local.scope['resolver']):
                selected, decision, result = route(event, history, enrollment='unsupported')
        if action != 'preview':
            require(selected == 'worker', 'No live worker authority')
            if self.local:
                require(args.get('resources_released') is True, 'Confirm local resource release before requesting')
                require('request' in result, 'No supported technical request for the local QA wait')
        if action == 'preview' or 'request' not in result:
            if action == 'preview' and 'request' in result:
                # A proposal must not arm the plugin's pending-wait veto.
                result['proposal'] = result.pop('request')
                if self.local and selected == 'worker':
                    result['reason'] = 'REQUEST_REQUIRED'
                    return dict(mode=selected, action=decision['action'], handoff=result, next_action='request')
            return dict(mode=selected, action=decision['action'], handoff=result)
        req = result['request']
        ident = Identity(**req['identity'])
        require((ident.task, ident.run, ident.board) == (self.worker.task, str(self.worker.run), self.board.board.board),
                'Stale source worker')
        if req['resolver'] == self.worker.profile:
            req['resolver'] = 'architect' if self.worker.profile == 'orchestrator' else 'orchestrator'
        require(req['resolver'] in self.config['roles'], 'No independent specialist')
        if self.local:
            req = dict(req, local_scope=self.local.request_binding(self.worker.run), criteria=event['criteria'])
            if escalation is not None:
                req['fixture_repeat'] = escalation
            with ExitStack() as registries:
                target, event_id = queue_and_schedule(self.board, ident, self.worker, req,
                    capacity=self.config['capacity'],
                    authorize=lambda conn, target: self.policy(conn, 'request', ident, req, target=target,
                                                                registries=registries),
                    reason=lambda target: local_park_reason(target, req))
            return dict(status='scheduled', target=target, event=event_id, delivery='QUEUED')
        if action == 'request':
            cap = self.config['capacity']
            require(type(cap) is int and cap > 0, 'Unknown capacity')
            target = queue(self.board, ident, self.worker, req, resolver=req['resolver'],
                           capacity=cap,
                           authorize=lambda conn, target, run: self.policy(conn, 'request', ident, req,
                                                                          target=target, run=run))
            return dict(status='QUEUED', target=target, next='park after seap_accepted; do not block')

        with self.board._db(read=True) as (conn, _):
            found = conn.execute('SELECT id FROM tasks WHERE idempotency_key=?', (ticket_key(self.board, ident),)).fetchall()
            require(len(found) == 1, 'Request delivery first')
            target = found[0][0]
            ticket_ident, ticket_req, run = self.ticket(conn, target)
            ack = self.ack(conn, target, run, req)
            require(ticket_ident == ident and ticket_req == req and ack, 'No confirmed resolver acceptance')

        def authorized():
            # This callback runs inside the native schedule write lock, before its status update.
            with self.board._db(read=True) as (conn, _):
                return (self.ticket(conn, target) == (ident, req, run) and active_run(conn, target, run) is not None
                        and self.ack(conn, target, run, req) == ack
                        and self.policy(conn, 'park', ident, req, target=target, run=run))

        receipt = park(self.board, ident, self.worker, reason=park_reason(ident, target, run, ack), authorize=authorized)
        observation = self.board.observe(ident.task)
        require(observation and observation.park == receipt, 'Unconfirmed park; reconcile')
        return dict(status='scheduled', target=target, event=receipt.event_id)

    @staticmethod
    def matching_park(state, identity, reason):
        parked = state.park if state else None
        require(parked and parked.run_id == int(identity.run) and not state.blocked_by_parent
                and json.loads(parked.reason.split(' ', 1)[1])['reason'] == reason, 'No matching park')
        return parked

    def accept(self):
        worker, board = self.worker, self.board
        with board._db() as (conn, _), board._kb.write_txn(conn):
            identity, req, run = self.ticket(conn, worker.task)
            parked = None
            if self.local:
                parked = self.matching_park(board.observe(identity.task), identity, local_park_reason(worker.task, req))
            require(run == worker.run and self.policy(conn, 'accept', identity, req, target=worker.task, run=run,
                                                       parked=parked),
                    'Trusted policy denied acceptance or source changed')
            if not self.ack(conn, worker.task, run, req):
                board._kb._append_event(conn, worker.task, 'seap_accepted',
                                        {'request': req, 'key': uuid4().hex}, run_id=run)
                if not self.local:
                    board._kb.add_comment(conn, identity.task, worker.profile,
                        f'SEAP: запрос принят {worker.task}, run {run}. Выполните seap_flow park с прежним checkpoint.')
            return dict(status='ACCEPTED', source=identity.task)

    def resolve(self, args):
        worker, board = self.worker, self.board
        if self.local:
            require(args.get('verified') is True, 'The independent resolver must confirm local verification')
        answer, evidence = args.get('answer', '').strip(), args.get('evidence', '').strip()
        require(answer and evidence, 'Resolution and evidence required')
        with board._db(read=True) as (conn, _):
            identity, req, run = self.ticket(conn, worker.task)
            require(run == worker.run, 'Stale resolver run')
            ack = None if self.local else self.ack(conn, worker.task, run, req)
        require(self.local or ack, 'No matching park')
        reason = local_park_reason(worker.task, req) if self.local else park_reason(identity, worker.task, run, ack)
        parked = self.matching_park(board.observe(identity.task), identity, reason)

        def authorized(conn, *, report_failures=False):
            # Read the pre-unblock row under each write lock: Hermes would
            # otherwise clear failure diagnostics during native unblock.
            failures = conn.execute('SELECT consecutive_failures,last_failure_error FROM tasks WHERE id=?',
                                    (identity.task,)).fetchone()
            if failures is None or failures[0] != 0 or failures[1] not in (None, ''):
                require(not report_failures, 'QA failure diagnostics must be reconciled before resolve')
                return False
            return (self.ticket(conn, worker.task) == (identity, req, run)
                    and (self.local or self.ack(conn, worker.task, run, req) == ack) and prior_worker_exited(conn, parked)
                    and self.policy(conn, 'resolve', identity, req, target=worker.task, run=run, parked=parked,
                                    answer=answer, evidence=evidence))

        # Native record_answer doesn't take a policy guard. Compose the same exact
        # receipt under our own lock so a rejected resolve cannot leave an answer.
        # Local answer retries use the exact park generation, not an optional acknowledgement.
        key = pin([board.board.instance, identity.task, parked.event_id, reason])[:32] if self.local else ack['key']
        tag = _operation_tag(key)
        body = _answer_body(parked, tag, worker.profile, answer + '\n' + evidence)
        with board._db() as (conn, version), board._kb.write_txn(conn):
            board._bound()
            require(_schema_version(conn) == version and authorized(conn, report_failures=True),
                    'Wait for clean source worker exit or reconcile denied/changed policy')
            receipt = board._find_answer(conn, parked, tag)
            if receipt is None:
                comment = board._kb.add_comment(conn, identity.task, worker.profile, body)
                receipt = board._find_answer(conn, parked, tag)
                require(receipt == AnswerReceipt(parked, tag, comment, worker.profile, body),
                        'Unconfirmed native answer')
            else:
                require((receipt.author, receipt.body) == (worker.profile, body), 'Conflicting native answer')

        def release_authorized():
            with board._db(read=True) as (conn, _):
                return authorized(conn)

        landing = board.release(receipt, authorize=release_authorized)
        return dict(status=landing.status, source=identity.task, event=landing.event_id, answer=receipt.comment_id)

    def invoke(self, args):
        action = args['action']
        if action == 'preview':
            result = self.request(args)
            return dict(result, preview_only=result['mode'] != 'worker')
        require(action in ('request', 'park', 'accept', 'resolve'), 'Unknown action')
        require(self.mode, 'Preview only: no trusted transition authority')
        if action in ('request', 'park'):
            return self.request(args)
        return self.accept() if action == 'accept' else self.resolve(args)
