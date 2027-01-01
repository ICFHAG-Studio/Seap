"""Cooperative local policy for one enrolled QA run; never grants claims or slots."""
from contextlib import ExitStack
from dataclasses import asdict, replace
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys

from pipeline import flow, resource_queue
from pipeline.candidate import stamp
from pipeline.config import plain, settings
from pipeline.landing import empty_claims, inspect, read_small, registry
from pipeline.next_step import decide as next_step
from pipeline.providers import describe, resolve
from .native import Assignment
from .runtime import Checkout, PolicyDecision, checkout_path, git_read, require
from .worker import active_run, parents_clear, pid_exited, ready_resolver, valid_pid


ACTIONS = {'PREPARE_TEST', 'PREPARE_ENVIRONMENT', 'REQUEST_TECHNICAL_DECISION'}
PIN_TIMEOUT = 10
_RUN_ACTIVITY = ('spawned', 'worker_bound', 'worker_registered', 'heartbeat', 'claim_extended')

# Only the verified pipeline package is admitted. Neither the review checkout nor
# the candidate enters sys.path. run_module invokes the normal `python -m` CLI.
_PIN_CLI = '''
import importlib.util
from pathlib import Path
import runpy
import sys

controller, project, plan = sys.argv[1:]
package = Path(controller) / 'pipeline'
spec = importlib.util.spec_from_file_location('pipeline', package / '__init__.py',
                                             submodule_search_locations=[str(package)])
module = sys.modules['pipeline'] = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
sys.argv[:] = ['pipeline', '--project', project, '--harness', 'hermes', 'pin', plan]
runpy.run_module('pipeline', run_name='__main__', alter_sys=True)
'''


def fields(value, keys):
    require(isinstance(value, dict) and value.keys() == set(keys.split()), 'Invalid local enrollment fields')
    return value


def label(value):
    return isinstance(value, str) and bool(value) and value.strip() == value and value.isprintable()


def run_id(value):
    return type(value) is int and 0 < value < 2**63


def absolute(value):
    require(label(value) and Path(value).is_absolute() and '..' not in Path(value).parts,
            'Expected an absolute local policy path')
    return Path(value)


def checkout(data, root):
    fields(data, 'path commit tree')
    path = absolute(data['path'])
    require(path.is_relative_to(root) and any(all(flow.valid_id(data[k], n) for k in ('commit', 'tree'))
                                              for n in (40, 64)), 'Invalid local checkout pin')
    return Checkout(**data)


def gate(title, value):
    return title.startswith(value + ' ') and re.findall(r'\[gate:[^\]]*\]', title, flags=re.I) == [value]


def overlaps(first, second):
    return first.is_relative_to(second) or second.is_relative_to(first)


def verify_controller(root, expected):
    """Recompute SEAP distribution v1 with current code, before executing the snapshot."""
    def raise_walk_error(exc):
        raise exc

    inspect(root, 'dir')
    files = [root / 'install.py']
    for name in ('pipeline', 'installers', 'integrations', 'skills', 'docs/examples'):
        folder = root / name
        inspect(folder, 'dir')
        matched = []
        for base, dirs, names in os.walk(folder, onerror=raise_walk_error):
            for directory in dirs:
                plain(Path(base) / directory)
            for entry in names:
                file = plain(Path(base) / entry)
                require(stat.S_ISREG(file.stat().st_mode), 'Non-regular verification controller entry')
                if name == 'pipeline':
                    # -B does not prevent reading old bytecode. Only hashed
                    # Python sources are allowed to provide package code.
                    require(file.suffix.lower() not in ('.pyc', '.pyo', '.pyd', '.so', '.dll')
                            and (file.suffix.lower() != '.py' or file.suffix == '.py'),
                            'Verification controller must be a source-only snapshot')
                if file.suffix in {'.py', '.toml', '.md', '.json', '.ignore', '.in', '.example'}:
                    matched.append(file)
        files.extend(sorted(matched, key=lambda p: p.as_posix()))
    for name in ('pipeline/__init__.py', 'pipeline/__main__.py', 'install.py'):
        inspect(root / name, 'file')
    entries = [p.relative_to(root).as_posix() + ':' + sha256(p.read_bytes().replace(b'\r\n', b'\n')).hexdigest()
               for p in files]
    require(sha256('\n'.join(entries).encode()).hexdigest() == expected, 'Verification controller distribution changed')


def controller_pin(controller, distribution, candidate, plan):
    verify_controller(controller, distribution)
    # Drop Python/Git overrides, profile settings and credentials. Retain normal
    # Git settings lookup (e.g. core.autocrlf) so `pin` sees the same checkout.
    names = {'PATH', 'SYSTEMROOT', 'WINDIR', 'COMSPEC', 'PATHEXT', 'TMPDIR', 'TEMP', 'TMP',
             'HOME', 'USERPROFILE', 'HOMEDRIVE', 'HOMEPATH', 'XDG_CONFIG_HOME'}
    env = {k: v for k, v in os.environ.items() if k.upper() in names}
    env.update(GIT_OPTIONAL_LOCKS='0', GIT_CONFIG_COUNT='1', GIT_CONFIG_KEY_0='core.fsmonitor', GIT_CONFIG_VALUE_0='false',
               GIT_NO_REPLACE_OBJECTS='1')
    try:
        result = subprocess.run([sys.executable, '-I', '-S', '-B', '-c', _PIN_CLI, str(controller),
                                 str(candidate), str(plan)], cwd=Path(sys.executable).resolve().parent,
                                env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, timeout=PIN_TIMEOUT, check=False)
    except subprocess.TimeoutExpired as exc:
        raise ValueError('Verification controller pin timed out') from exc
    require(result.returncode == 0 and re.fullmatch(rb'[0-9a-f]{64}\r?\n', result.stdout),
            'Verification controller did not return a pin')
    verify_controller(controller, distribution)
    return result.stdout.strip().decode('ascii')


class LocalPolicy:
    """Read only operator data, exact native records, Git and SEAP registries.

    All transition checks run inside the board's write guard. The operator must
    keep external inputs stable for each operation, keep managed waits out of
    this scope and use cooperating workers without surviving child processes.
    """

    def __init__(self, config, root, board, *, release):
        scope = config['local']
        self.run_key = 'after_run' if 'after_run' in scope else 'run'
        # The reviewed 1.1.1 dispatcher does not record the assignee in claimed.
        require(self.run_key != 'after_run' or release[0] == '1.1.2',
                'after_run requires the reviewed Hermes 1.1.2 source set')
        extra = ''.join(' ' + name for name in ('manual_resume', 'fixture_replan', 'evidence_root') if name in scope)
        scope = fields(scope, f'task {self.run_key} project_id kind branch assigned candidate evidence_only '
                       'remaining_check condition epic resolver resolver_root review holds' + extra)
        require(label(scope['task']) and run_id(scope[self.run_key]) and label(scope['remaining_check'])
                and label(scope['condition']) and all(v is None or label(v) for v in (scope['project_id'], scope['epic']))
                and ((scope['kind'] == 'dir' and scope['branch'] is None)
                     or (scope['kind'] == 'worktree' and label(scope['branch'])))
                and type(scope['evidence_only']) is bool, 'Invalid local QA binding')
        require(flow.names(config['roles']) and 'qa_engineer' in config['roles']
                and scope['resolver'] in ('orchestrator', 'architect', 'dev_ops')
                and scope['resolver'] in config['roles'] and config['profile'] in ('qa_engineer', scope['resolver'])
                and type(config['capacity']) is int and config['capacity'] >= 1, 'Invalid local roles or capacity')
        review = scope['review']
        review = fields(review, 'task run profile plan pin' +
                        (' controller' if isinstance(review, dict) and 'controller' in review else ''))
        require(label(review['task']) and review['task'] != scope['task'] and run_id(review['run'])
                and review['profile'] == 'reviewer' and flow.valid_id(review['pin'], 64), 'Invalid local review pin')
        self.scope, self.review, self.board, self.root = scope, review, board, root
        self.manual_resume = self.fixture_replan = None
        require(('manual_resume' in scope) == ('fixture_replan' in scope),
                'manual_resume and fixture_replan are required together')
        if 'manual_resume' in scope:
            resume = fields(scope['manual_resume'], 'pause_event loop_events recurrences')
            loops, count = resume['loop_events'], resume['recurrences']
            require(self.run_key == 'after_run' and run_id(resume['pause_event']) and run_id(count) and count >= 3
                    and isinstance(loops, list) and len(loops) == 2 and all(run_id(e) for e in loops)
                    and loops[0] < loops[1] < resume['pause_event'], 'Invalid manual QA resume binding')
            self.manual_resume = resume
        if 'fixture_replan' in scope:
            replan = fields(scope['fixture_replan'], 'history method')
            pins = replan['history']
            require(self.manual_resume is not None and scope['resolver'] == 'orchestrator' and label(replan['method'])
                    and isinstance(pins, list) and len(pins) in (2, 3) and all(flow.valid_id(p, 64) for p in pins)
                    and len(set(pins)) == len(pins), 'Invalid operator fixture replan binding')
            self.fixture_replan = replan
        require(absolute(config['project']) == root, 'Use the canonical enrolled project root')
        self.assigned, self.candidate = (checkout(scope[key], root) for key in ('assigned', 'candidate'))
        if 'evidence_root' in scope:
            evidence = absolute(scope['evidence_root'])
            require(scope['evidence_only'] and Path(self.assigned.path) in evidence.parents
                    and evidence.resolve(strict=True) == evidence and evidence.is_dir(), 'Invalid QA evidence root')
        self.assignment = Assignment('qa_engineer', self.assigned.path, scope['kind'], scope['branch'], scope['project_id'])
        self.paths = {Path(p.path) for p in (self.assigned, self.candidate)}
        self.scratch = absolute(scope['resolver_root'])
        self.holds = absolute(scope['holds'])
        self.plan = absolute(review['plan'])
        self.controller = None
        if 'controller' in review:
            controller = fields(review['controller'], 'path distribution')
            path = absolute(controller['path'])
            require(flow.valid_id(controller['distribution'], 64) and
                    not any(overlaps(path, other) for other in (root, self.scratch, absolute(config['router']))),
                    'Expected a separately pinned verification controller directory')
            self.controller = path, controller['distribution']
        require(not overlaps(self.scratch, root) and not self.holds.is_relative_to(self.scratch)
                and all(not self.holds.is_relative_to(path) for path in self.paths), 'Local control and scratch must be separate')
        require(len(self.paths) == 1 or scope['evidence_only'], 'Distinct candidate requires evidence-only enrollment')
        # Bind the resolver's copy of enrollment to the exact source policy, not just to the task ID.
        self.binding = flow.pin(dict(local=scope, project=str(root), board=asdict(board),
                                     distribution=config['distribution'], roles=sorted(config['roles']),
                                     capacity=config['capacity']))

    def enrolled_run(self, conn, selector):
        """Resolve one successor, never 'latest running' or the next global id.

        A skipped, failed or non-worker attempt must not authorize a later one.
        The same history is available while the selected run is parked (no current_run_id).
        """
        if self.run_key == 'run':
            return selector
        task = self.scope['task']
        previous = conn.execute('''SELECT status,outcome,worker_pid,worker_started_at FROM task_runs WHERE task_id=? AND id=?
            AND ended_at IS NOT NULL AND status<>'running' ''', (task, selector)).fetchone()
        if not previous:
            return None
        # A manual reclaim can succeed even if termination failed. Admit only
        # a claim with no recorded launch, including for ordinary preparation.
        if 'reclaimed' in tuple(previous)[:2]:
            if tuple(previous) != ('reclaimed', 'reclaimed', None, None):
                return None
            old = self.ready_claim(conn, selector)
            events = conn.execute('''SELECT kind,payload FROM task_events WHERE task_id=? AND run_id=?
                                     AND kind NOT IN ('claimed','commented') LIMIT 2''', (task, selector)).fetchall()
            if not old or len(events) != 1 or events[0][0] != 'reclaimed':
                return None
            report = flow.decode_json(events[0][1])
            if (not isinstance(report, dict) or report.get('manual') is not True
                    or report.get('retry_status') != 'ready' or report.get('prev_lock') != old[1]
                    or 'prev_pid' not in report or report['prev_pid'] is not None
                    or report.get('termination_attempted') is not False):
                return None
        following = conn.execute('''SELECT id, profile, claim_lock FROM task_runs
            WHERE task_id=? AND id>? ORDER BY id LIMIT 2''', (task, selector)).fetchall()
        if len(following) != 1:
            return None
        run, profile, claim = following[0]
        if profile != 'qa_engineer' or not claim:
            return None
        claimed = conn.execute('''SELECT run_id, payload FROM task_events
            WHERE task_id=? AND kind='claimed' AND run_id>? ORDER BY id LIMIT 2''', (task, selector)).fetchall()
        if len(claimed) != 1 or claimed[0][0] != run:
            return None
        fact = flow.decode_json(claimed[0][1])
        if (not isinstance(fact, dict) or type(fact.get('run_id')) is not int or fact['run_id'] != run
                or fact.get('lock') != claim or fact.get('assignee') != profile or 'source_status' in fact):
            return None
        return run

    def request_binding(self, run):
        # Keep exact-run receipt keys compatible; after_run receipts also commit
        # to the actual generation that both enrolled profiles derived.
        return self.binding if self.run_key == 'run' else flow.pin(dict(scope=self.binding, run=run))

    def ready_claim(self, conn, run, *, legacy=False):
        rows = conn.execute('''SELECT e.id,e.payload,r.profile,r.claim_lock FROM task_events e
            JOIN task_runs r ON r.id=e.run_id AND r.task_id=e.task_id
            WHERE e.task_id=? AND e.run_id=? AND e.kind='claimed' LIMIT 2''', (self.scope['task'], run)).fetchall()
        if len(rows) != 1:
            return None
        event, payload, profile, lock = rows[0]
        fact = flow.decode_json(payload)
        if (isinstance(fact, dict) and fact.get('run_id') == run and run_id(fact['run_id'])
                and label(lock) and fact.get('lock') == lock and profile == 'qa_engineer'
                and ('assignee' not in fact if legacy else fact.get('assignee') == profile)
                and 'source_status' not in fact):
            return event, lock
        return None

    def owner_admitted(self, raw, run):
        fact = flow.decode_json(raw)
        req_id = 'kanban:' + json.dumps([self.board.board, self.scope['task'], run], separators=(',', ':'))
        return (isinstance(fact, dict) and fact.keys() == {'db', 'session_id', 'request_id', 'pid', 'birth'}
                and fact['request_id'] == req_id and label(fact['db']) and label(fact['session_id'])
                and valid_pid(fact['pid']) and type(fact['birth']) in (float, int) and 0 < fact['birth'] < 10**12)

    def resume_events(self, conn, start, end=None):
        return iter(conn.execute('''SELECT id,run_id,kind,payload FROM task_events
            WHERE task_id=? AND id>? AND (? IS NULL OR id<?) AND kind<>'commented' ORDER BY id''',
            (self.scope['task'], start, end, end)))

    def exited_attempt(self, conn, events, run, lock, terminal_kind, *, terminal_id=None, recurrences=None):
        """Consume one linked launch, terminal event and confirmed process exit."""
        outcome = 'scheduled' if terminal_kind == 'scheduled' else 'blocked'
        ended = conn.execute('''SELECT summary,worker_pid,worker_started_at FROM task_runs WHERE task_id=? AND id=?
                               AND status=? AND outcome=? AND ended_at IS NOT NULL''',
                             (self.scope['task'], run, outcome, outcome)).fetchone()
        if not ended:
            return False
        launch, item = next(events, None), next(events, None)
        if not launch or (launch['run_id'], launch['kind']) != (run, 'spawned'):
            return False
        if item and (item['run_id'], item['kind']) == (run, 'owner_admitted'):
            if not self.owner_admitted(item['payload'], run):
                return False
            item = next(events, None)
        elif terminal_kind != 'blocked':  # The manual chain is gateway-only.
            return False
        if not item or (item['run_id'], item['kind']) != (run, 'worker_bound'):
            return False
        spawn, bound = (flow.decode_json(e['payload']) for e in (launch, item))
        if (not isinstance(spawn, dict) or not isinstance(bound, dict)
                or any(not valid_pid(p.get('pid')) or not label(p.get('started_at')) or p['started_at'] == 'unverified'
                       for p in (spawn, bound)) or bound.get('claim_lock') != lock
                or (ended['worker_pid'] is not None and (ended['worker_pid'], ended['worker_started_at']) !=
                    (spawn['pid'], spawn['started_at']))):
            return False
        terminal = next(events, None)
        while terminal and terminal['run_id'] == run and terminal['kind'] in ('heartbeat', 'claim_extended'):
            terminal = next(events, None)
        if (not terminal or (terminal['run_id'], terminal['kind']) != (run, terminal_kind)
                or (terminal_id is not None and terminal['id'] != terminal_id)):
            return False
        fact = flow.decode_json(terminal['payload'])
        reason = ended['summary']
        if terminal_kind == 'scheduled':
            if (not isinstance(reason, str) or not reason.strip() or reason.startswith('SEAP-PARK-v1 ')
                    or 'SCHEDULED_UNTIL' in reason or fact != {'reason': reason}):
                return False
        else:
            expected = dict(kind='capability', recurrences=recurrences, source_status='ready', reason=reason)
            if terminal_kind == 'block_loop_detected':
                expected['limit'] = 2
            if (fact != expected or type(fact['recurrences']) is not int
                    or ('limit' in expected and type(fact['limit']) is not int)):
                return False
        finished = next(events, None)
        if not finished or (finished['run_id'], finished['kind']) != (run, 'worker_result'):
            return False
        result = flow.decode_json(finished['payload'])
        if (not isinstance(result, dict) or type(result.get('exit_code')) is not int or result['exit_code'] != 0
                or result.get('pid') != bound['pid'] or not valid_pid(result['pid']) or result.get('claim_lock') != lock
                or 'failure_reason' in result or result.get('agent', 'qa_engineer') != 'qa_engineer'
                or not all(pid_exited(pid) for pid in {spawn['pid'], bound['pid']})):
            return False
        return True

    @staticmethod
    def resumed_ready(events):
        event = next(events, None)
        return event is not None and tuple(event)[1:] == (None, 'unblocked', None) and next(events, None) is None

    def manual_attempt(self, conn, events, run, lock, terminal_id, *, recurrences=None):
        kind = 'scheduled' if recurrences is None else 'block_loop_detected'
        if not self.exited_attempt(conn, events, run, lock, kind, terminal_id=terminal_id, recurrences=recurrences):
            return False
        if kind == 'scheduled':
            return self.resumed_ready(events)
        moved, promoted = next(events, None), next(events, None)
        return (moved is not None and (moved['run_id'], moved['kind']) == (None, 'status')
                and flow.decode_json(moved['payload']) == {'status': 'todo', 'requested_status': 'todo'}
                and promoted is not None and tuple(promoted)[1:] == (None, 'promoted', None)
                and next(events, None) is None)

    def manual_resume_runs(self, conn, row, run):
        """Return the exact two legacy attempts if the opted-in pause chain holds."""
        binding = self.manual_resume
        if not binding or row['block_kind'] != 'capability' or row['block_recurrences'] != binding['recurrences']:
            return None
        task, pause = self.scope['task'], self.scope['after_run']
        loops = conn.execute('''SELECT id,run_id FROM task_events WHERE task_id=? AND id IN (?,?)
                               AND kind='block_loop_detected' ORDER BY id''', (task, *binding['loop_events'])).fetchall()
        if len(loops) != 2:
            return None
        early, late = (item['run_id'] for item in loops)
        if not run_id(early) or not run_id(late) or not early < late < pause < run:
            return None
        sequence = [item[0] for item in conn.execute('SELECT id FROM task_runs WHERE task_id=? AND id>=? ORDER BY id LIMIT 5',
                                                   (task, early))]
        if sequence != [early, late, pause, run]:
            return None
        claimed = [self.ready_claim(conn, r, legacy=r < pause) for r in sequence]
        if not all(claimed) or sorted({c[0] for c in claimed}) != [c[0] for c in claimed]:
            return None
        terminals = [*binding['loop_events'], binding['pause_event']]
        counts = [binding['recurrences'] - 1, binding['recurrences'], None]
        for i, (event, count) in enumerate(zip(terminals, counts)):
            start, lock = claimed[i]
            if not self.manual_attempt(conn, self.resume_events(conn, start, claimed[i + 1][0]), sequence[i], lock,
                                       event, recurrences=count):
                return None
        return (early, late) if self.successor_events(conn, row, run, claimed[-1][0], gateway=True) else None

    def historical_capability(self, conn, row, run):
        """Prove the retained recurrence marker is not a present hold."""
        from hermes_cli.kanban_db import _host_prefix

        if (self.run_key != 'after_run' or row['block_kind'] != 'capability' or row['block_recurrences'] != 1
                or row['status'] not in ('running', 'scheduled')
                or row['current_run_id'] != (run if row['status'] == 'running' else None)):
            return False
        previous = self.scope['after_run']
        old, new = self.ready_claim(conn, previous), self.ready_claim(conn, run)
        host = _host_prefix()
        if not old or not new or old[0] >= new[0] or host == 'unknown:' or not old[1].startswith(host):
            return False
        events = self.resume_events(conn, old[0], new[0])
        return (self.exited_attempt(conn, events, previous, old[1], 'blocked', recurrences=1)
                and self.resumed_ready(events) and self.successor_events(conn, row, run, new[0]))

    def successor_events(self, conn, row, run, claim, *, gateway=False):
        # The successor may have parked by now, but no later native hold or
        # unexpected lifecycle event can be explained by the earlier unblock.
        if (row['status'] not in ('running', 'scheduled')
                or row['current_run_id'] != (run if row['status'] == 'running' else None)):
            return False
        parked = False
        events = self.resume_events(conn, claim)
        if gateway:
            for expected in ('spawned', 'owner_admitted', 'worker_bound'):
                item = next(events, None)
                if (not item or (item['run_id'], item['kind']) != (run, expected)
                        or (expected == 'owner_admitted' and not self.owner_admitted(item['payload'], run))):
                    return False
        for _, event_run, kind, raw in events:
            if event_run != run:
                return False
            if not parked and (kind in (_RUN_ACTIVITY if not gateway else ('heartbeat', 'claim_extended'))
                               or not gateway and kind == 'owner_admitted' and self.owner_admitted(raw, run)):
                continue
            if not parked and row['status'] == 'scheduled' and kind == 'scheduled':
                parked = True
            elif not (parked and kind == 'worker_result'):
                return False
        return parked == (row['status'] == 'scheduled')

    def source(self, conn, row, assignment, run):
        return bool(row is not None and row['id'] == self.scope['task'] and assignment is not None
                    and replace(assignment, workspace=self.assignment.workspace) == self.assignment
                    and checkout_path(assignment.workspace) == Path(self.assigned.path)
                    and row['goal_mode'] == 0 and gate(row['title'], '[gate:qa]')
                    and (self.manual_resume_runs(conn, row, run) if self.manual_resume else
                         row['block_kind'] is None or self.historical_capability(conn, row, run))
                    and parents_clear(conn, self.scope['task']))

    def fixture_repeat(self, event, history):
        """Carry only the exact previous observation needed to justify ESCALATE."""
        if self.run_key != 'after_run' or self.scope['resolver'] != 'orchestrator' or not history:
            return None
        if self.fixture_replan:
            if ([flow.pin(item) for item in history] != self.fixture_replan['history']
                    or event['method'] != self.fixture_replan['method'] or event['condition'] != self.scope['condition']
                    or any(item['cause'] != 'fixture' or not item['missing'] or 'FAIL' in item['criteria'].values()
                           or item['mode'] in ('ASSISTED', 'MANUAL_ONLY')
                           or item['criteria'].get(item['identity']['remaining_check']) not in ('BLOCKED', 'NOT RUN')
                           for item in (*history, event))
                    or any(item['identity'] != dict(event['identity'], run=item['identity']['run']) for item in history)
                    or any(event[key] == history[-1][key] for key in ('method', 'condition'))):
                return None
            return dict(history=history, current=event)
        prior = history[-1]
        expected = dict(event['identity'], run=str(self.scope['after_run']))
        if (prior['identity'] != expected or event['condition'] != self.scope['condition'] or not event['missing']
                or any(item['cause'] != 'fixture' or 'FAIL' in item['criteria'].values()
                       or item['criteria'].get(item['identity']['remaining_check']) not in ('BLOCKED', 'NOT RUN')
                       for item in (*history, event))
                or any(item['mode'] in ('ASSISTED', 'MANUAL_ONLY') for item in (prior, event))
                or any(prior[k] != event[k] for k in ('condition', 'method', 'mode'))
                or sorted(prior['missing']) != sorted(event['missing'])):
            return None
        return dict(previous=prior, current=event)

    def route_allowed(self, conn, row, req, run):
        if self.fixture_replan:
            proof = req.get('fixture_repeat')
            if (req.get('action') != 'ESCALATE' or not isinstance(proof, dict)
                    or proof.keys() != {'history', 'current'} or not isinstance(proof['history'], list)
                    or not 2 <= len(proof['history']) <= 3):
                return False
            history, event = proof['history'], proof['current']
            decision = next_step(event, history)
            if (decision['action'], decision['owner']) != ('ESCALATE', 'orchestrator'):
                return False
            runs = self.manual_resume_runs(conn, row, run)
            if not runs:
                return False
            if len(history) == 3:
                runs += (self.scope['after_run'],)
            return (tuple(item['identity']['run'] for item in history) == tuple(map(str, runs))
                    and self.fixture_repeat(event, history) == proof
                    and (event['identity'], event['condition'], event['criteria'], event['evidence']) ==
                    (req['identity'], req['condition'], req['criteria'], req['evidence']))
        if req.get('action') in ACTIONS:
            return 'fixture_repeat' not in req
        proof = req.get('fixture_repeat')
        if (req.get('action') != 'ESCALATE' or not isinstance(proof, dict)
                or proof.keys() != {'previous', 'current'}):
            return False
        prior, event = proof['previous'], proof['current']
        decision = next_step(event, [prior])  # Validate both checkpoints again on accept/resolve.
        if (decision['action'] != 'ESCALATE' or self.fixture_repeat(event, [prior]) != proof
                or (event['identity'], event['condition'], event['criteria'], event['evidence']) !=
                (req['identity'], req['condition'], req['criteria'], req['evidence'])):
            return False
        previous = self.scope['after_run']
        old, new = self.ready_claim(conn, previous), self.ready_claim(conn, run)
        if not old or not new or old[0] >= new[0]:
            return False
        # No inferred retry from failed, triaged, synthesized or unrelated runs.
        task = self.scope['task']
        ended = conn.execute('''SELECT status,outcome FROM task_runs WHERE task_id=? AND id=?
                              AND ended_at IS NOT NULL''', (task, previous)).fetchone()
        if not ended or ended[0] != ended[1] or ended[0] not in ('reclaimed', 'blocked'):
            return False
        if ended[0] == 'blocked':
            return row is not None and self.historical_capability(conn, row, run)
        events = conn.execute('''SELECT run_id,kind,payload FROM task_events WHERE task_id=? AND id>? AND id<?
            AND kind<>'commented' ORDER BY id LIMIT 2''', (task, old[0], new[0])).fetchall()
        if len(events) != 1 or tuple(events[0])[:2] != (previous, 'reclaimed'):
            return False
        fact = flow.decode_json(events[0][2])
        return (isinstance(fact, dict) and fact.get('manual') is True and fact.get('retry_status') == 'ready'
                and fact.get('prev_lock') == old[1])

    def source_worker(self, worker, run):
        return ((worker.task, worker.run, worker.profile) == (self.scope['task'], run, 'qa_engineer')
                and checkout_path(os.environ.get('HERMES_KANBAN_WORKSPACE')) == Path(self.assigned.path))

    def identity_matches(self, ident, run):
        scope = self.scope
        return ((ident.task, ident.run, ident.project, ident.epic, ident.remaining_check, ident.board,
                 ident.commit, ident.tree) == (scope['task'], str(run), self.root.name.lower(),
                 scope['epic'], scope['remaining_check'], self.board.board, self.candidate.commit, self.candidate.tree)
                and checkout_path(ident.workspace) == Path(self.assigned.path))

    def live(self, conn, task, run, *, actor=False):
        """Check the current launch and interpreter witnesses, not just a copied claim/PID."""
        from hermes_cli.kanban_db import _host_prefix
        from hermes_cli.kanban_db_dispatch import _process_fingerprint

        row = active_run(conn, task, run)
        if not row or not row['claim_lock'].startswith(_host_prefix()):
            return False
        launcher = row['native_pid']
        bound = conn.execute('''SELECT payload FROM task_events WHERE task_id=? AND run_id=? AND kind='worker_bound'
                                ORDER BY id DESC LIMIT 1''', (task, run)).fetchone()
        if not bound or not valid_pid(launcher) or launcher != row['worker_pid']:
            return False
        data = flow.decode_json(bound[0])
        pid = data.get('pid')
        if not valid_pid(pid) or (actor and pid != os.getpid()) or data.get('claim_lock') != row['claim_lock']:
            return False
        launch_id = _process_fingerprint(launcher)
        interpreter_id = _process_fingerprint(pid)
        return bool(launch_id and launch_id == row['worker_started_at']
                    and interpreter_id and interpreter_id == data.get('started_at'))

    def approved(self, conn):
        review = self.review
        row = conn.execute('''SELECT p.title, p.assignee, p.status, p.tenant, p.project_id,
            r.profile, r.status AS run_status, r.outcome, r.claim_lock, r.ended_at, r.metadata
            FROM task_links l JOIN tasks p ON p.id=l.parent_id
            JOIN task_runs r ON r.task_id=p.id AND r.id=?
            WHERE l.child_id=? AND p.id=? AND r.id=(SELECT max(id) FROM task_runs WHERE task_id=p.id)
              AND (SELECT count(*) FROM task_events WHERE task_id=p.id AND run_id=r.id AND kind='completed')=1''',
            (review['run'], self.scope['task'], review['task'])).fetchone()
        require(row and row['tenant'] is None and row['project_id'] == self.scope['project_id']
                and gate(row['title'], '[gate:review]') and row['claim_lock'] and row['ended_at']
                and (row['assignee'], row['profile'], row['status'], row['run_status'], row['outcome']) ==
                (review['profile'], review['profile'], 'done', 'done', 'completed'), 'No current independent review')
        metadata = flow.decode_json(row['metadata'])
        approved = dict(verdict='APPROVE', commit=self.candidate.commit, tree=self.candidate.tree, pin=review['pin'])
        require(isinstance(metadata, dict) and all(metadata.get(k) == v for k, v in approved.items()),
                'Review did not approve the enrolled pair and plan pin')
        raw_plan = read_small(self.plan)
        plan = flow.decode_json(raw_plan.decode('utf-8-sig'))
        checks = flow.scenarios(plan)
        root = Path(self.candidate.path)
        inspect(root / '.seap', 'dir')
        providers, sources = resolve(root, 'hermes')
        require(describe(providers, sources)['providers']['verification']['status'] != 'BLOCKED',
                'Candidate verification provider is blocked')
        cfg = settings(root / '.seap')
        require((plan['commit'], plan['tree']) == (self.candidate.commit, self.candidate.tree)
                and self.scope['remaining_check'] in checks
                and len(plan['tasks']) <= cfg['build']['max_batch_tasks']
                and (len(plan['tasks']) == 1 or cfg['features']['build_batching']),
                'Approved verification plan changed or does not cover the remaining check')
        if self.controller:
            pin = controller_pin(*self.controller, root, self.plan)
            require(read_small(self.plan) == raw_plan and settings(root / '.seap') == cfg
                    and resolve(root, 'hermes')[0] == providers, 'Verification inputs changed while checking the pin')
        else:
            pin = stamp(root, plan, providers=providers, config=cfg)
        require(pin == review['pin'],
                'Approved verification plan changed or does not cover the remaining check')
        return checks

    def resolver(self, conn, ctx):
        if ctx.action == 'request':
            inspect(self.scratch, 'dir')
            if (ctx.target_run is not None
                    or checkout_path(os.environ.get('HERMES_KANBAN_WORKSPACES_ROOT')) != self.scratch):
                return False
            if ctx.target is None:
                return True
        if (not re.fullmatch('t_[0-9a-f]{8}', ctx.target)
                or ctx.target in (self.scope['task'], self.review['task'], self.scope['epic'])):
            return False
        if ctx.action == 'request':
            return ready_resolver(conn, ctx.target, self.scope['resolver'])
        row = conn.execute('''SELECT * FROM tasks WHERE id=? AND created_by='seap' AND tenant IS NULL
            AND project_id IS NULL AND branch_name IS NULL AND workspace_kind='scratch' AND goal_mode=0
            AND block_kind IS NULL AND NOT EXISTS (SELECT 1 FROM task_links WHERE child_id=?)''',
            (ctx.target, ctx.target)).fetchone()
        if not row or row['assignee'] != self.scope['resolver'] or row['current_run_id'] != ctx.target_run:
            return False
        if row['status'] != 'running' or not self.live(
                conn, ctx.target, ctx.target_run, actor=True):
            return False
        expected = self.scratch / ctx.target
        inspect(expected, 'dir')
        return ((ctx.worker.task, ctx.worker.run, ctx.worker.profile) == (ctx.target, ctx.target_run, row['assignee'])
                and checkout_path(row['workspace_path']) == expected
                and checkout_path(os.environ.get('HERMES_KANBAN_WORKSPACES_ROOT')) == self.scratch
                and checkout_path(os.environ.get('HERMES_KANBAN_WORKSPACE')) == expected)

    def holds_clear(self, conn, run):
        expected = dict(board=self.board.board, instance=self.board.instance, task=self.scope['task'],
                        holds=[], **{self.run_key: self.scope[self.run_key]})
        hold = flow.decode_json(read_small(self.holds).decode('utf-8-sig'))
        return (isinstance(hold, dict) and run_id(hold.get(self.run_key)) and hold == expected
                and self.enrolled_run(conn, hold[self.run_key]) == run)

    def resources_clear(self, *, through_commit=None):
        if through_commit is not None:
            return _check_resources(self.paths, self.root, through_commit)
        with ExitStack() as registries:
            return _check_resources(self.paths, self.root, registries)

    def decide(self, conn, ctx, req, *, registries=None):
        ident, scope = ctx.identity, self.scope
        run = self.enrolled_run(conn, scope[self.run_key])
        require(run is not None and ctx.board == self.board and self.identity_matches(ident, run)
                and req.get('local_scope') == self.request_binding(run) and req.get('resolver') == scope['resolver']
                and req.get('condition') == scope['condition'],
                'Request is outside the enrolled QA wait')
        row = conn.execute('SELECT * FROM tasks WHERE id=?', (ident.task,)).fetchone()
        require(self.source(conn, row, ctx.assignment, run) and self.resolver(conn, ctx), 'Local source or resolver changed')
        require(self.route_allowed(conn, row, req, run), 'No verified technical route for the enrolled QA wait')
        if ctx.action == 'request':
            require(row['consecutive_failures'] == 0 and row['last_failure_error'] in (None, ''),
                    'QA failure diagnostics must be reconciled before request')
            require(self.live(conn, ident.task, run, actor=True), 'Local QA launch cannot be verified')
            require(self.source_worker(ctx.worker, run), 'Not the enrolled QA worker')
        require(self.holds_clear(conn, run), 'Local hold present or unknown')
        checks = self.approved(conn)
        criteria = req.get('criteria')
        require(isinstance(criteria, dict) and criteria.keys() == checks and
                criteria.get(ident.remaining_check) in ('BLOCKED', 'NOT RUN') and
                all(v in ('PASS', 'BLOCKED', 'NOT RUN') for v in criteria.values()), 'Changed QA scope or unresolved failure')
        if self.assignment.branch is not None:
            require(git_read(Path(self.assigned.path), 'symbolic-ref', '--quiet', '--short', 'HEAD').rstrip('\n') ==
                    self.assignment.branch, 'Assigned worktree branch changed')
        return PolicyDecision(True, True, self.resources_clear(through_commit=registries),
                              self.assigned, self.candidate, scope['evidence_only'])


def _check_resources(paths, root, registries):
    # No discovery of other projects: use exactly the canonical SEAP
    # registries for both enrolled roots. An absent registry is unknown.
    common = set()
    for path in sorted(paths):
        inspect(path, 'dir')
        providers, _ = resolve(path, 'hermes')
        require(providers['providers']['workspace'] == 'seap', 'Unknown SEAP workspace authority')
        common_path = Path(git_read(path, 'rev-parse', '--path-format=absolute', '--git-common-dir').rstrip('\n'))
        require(common_path.is_relative_to(root), 'Git common directory is outside the enrolled project')
        inspect(common_path, 'dir')
        common.add(common_path)
        empty_claims(registries.enter_context(registry(path / '.seap/state/claims.db', required=True)))
    for path in sorted(common):
        con = registries.enter_context(registry(path / 'seap-resources.db', required=True))
        flow.validate_registry_schema(con, 'main', flow.SHARED_SCHEMA)
        require(not any(con.execute(f'SELECT 1 FROM {table} LIMIT 1').fetchone() for table in flow.SHARED_SCHEMA),
                'Active shared claim or resource slot')
        if resource_queue.enabled(con, 'main'):
            require(not con.execute("SELECT 1 FROM seap_queue_requests WHERE state='pending' LIMIT 1").fetchone(),
                    'Pending resource ticket')
    return True
