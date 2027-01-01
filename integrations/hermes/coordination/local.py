"""Cooperative local policy for one enrolled QA run; never grants claims or slots."""
from dataclasses import asdict, replace
from hashlib import sha256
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
from pipeline.providers import describe, resolve
from .native import Assignment
from .runtime import Checkout, PolicyDecision, checkout_path, git_read, require
from .worker import active_run, parents_clear, valid_pid


ACTIONS = {'PREPARE_TEST', 'PREPARE_ENVIRONMENT', 'REQUEST_TECHNICAL_DECISION'}
PIN_TIMEOUT = 10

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
        scope = fields(scope, f'task {self.run_key} project_id kind branch assigned candidate evidence_only '
                       'remaining_check condition epic resolver resolver_root review holds')
        require(label(scope['task']) and run_id(scope[self.run_key]) and label(scope['remaining_check'])
                and label(scope['condition']) and all(v is None or label(v) for v in (scope['project_id'], scope['epic']))
                and ((scope['kind'] == 'dir' and scope['branch'] is None)
                     or (scope['kind'] == 'worktree' and label(scope['branch'])))
                and type(scope['evidence_only']) is bool, 'Invalid local QA binding')
        require(flow.names(config['roles']) and 'qa_engineer' in config['roles']
                and scope['resolver'] in ('orchestrator', 'architect', 'dev_ops')
                and scope['resolver'] in config['roles'] and config['profile'] in ('qa_engineer', scope['resolver'])
                and type(config['capacity']) is int and config['capacity'] >= 2, 'Invalid local roles or capacity')
        review = scope['review']
        review = fields(review, 'task run profile plan pin' +
                        (' controller' if isinstance(review, dict) and 'controller' in review else ''))
        require(label(review['task']) and review['task'] != scope['task'] and run_id(review['run'])
                and review['profile'] == 'reviewer' and flow.valid_id(review['pin'], 64), 'Invalid local review pin')
        self.scope, self.review, self.board, self.root = scope, review, board, root
        require(absolute(config['project']) == root, 'Use the canonical enrolled project root')
        self.assigned, self.candidate = (checkout(scope[key], root) for key in ('assigned', 'candidate'))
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
        previous = conn.execute('''SELECT 1 FROM task_runs WHERE task_id=? AND id=?
            AND ended_at IS NOT NULL AND status<>'running' ''', (task, selector)).fetchone()
        if not previous:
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

    def source(self, conn, row, assignment):
        return bool(row is not None and row['id'] == self.scope['task'] and assignment is not None
                    and replace(assignment, workspace=self.assignment.workspace) == self.assignment
                    and checkout_path(assignment.workspace) == Path(self.assigned.path)
                    and row['goal_mode'] == 0 and row['block_kind'] is None and gate(row['title'], '[gate:qa]')
                    and parents_clear(conn, self.scope['task']))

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

    def capacity(self):
        inspect(self.root / '.seap', 'dir')
        return settings(self.root / '.seap')['workspace']['max_parallel_tasks']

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
        if ctx.target is None:
            inspect(self.scratch, 'dir')
            return (ctx.action == 'request' and ctx.target_run is None
                    and checkout_path(os.environ.get('HERMES_KANBAN_WORKSPACES_ROOT')) == self.scratch)
        if (not re.fullmatch('t_[0-9a-f]{8}', ctx.target)
                or ctx.target in (self.scope['task'], self.review['task'], self.scope['epic'])):
            return False
        row = conn.execute('''SELECT * FROM tasks WHERE id=? AND created_by='seap' AND tenant IS NULL
            AND project_id IS NULL AND branch_name IS NULL AND workspace_kind='scratch' AND goal_mode=0
            AND block_kind IS NULL AND NOT EXISTS (SELECT 1 FROM task_links WHERE child_id=?)''',
            (ctx.target, ctx.target)).fetchone()
        if not row or row['assignee'] != self.scope['resolver'] or row['current_run_id'] != ctx.target_run:
            return False
        if row['status'] == 'ready':
            return ctx.action == 'request' and ctx.target_run is None and row['workspace_path'] is None
        if row['status'] != 'running' or not self.live(
                conn, ctx.target, ctx.target_run, actor=ctx.action in ('accept', 'resolve')):
            return False
        expected = self.scratch / ctx.target
        inspect(expected, 'dir')
        return (checkout_path(row['workspace_path']) == expected and
                (ctx.action in ('request', 'park') or
                 ((ctx.worker.task, ctx.worker.run, ctx.worker.profile) == (ctx.target, ctx.target_run, row['assignee'])
                  and checkout_path(os.environ.get('HERMES_KANBAN_WORKSPACES_ROOT')) == self.scratch
                  and checkout_path(os.environ.get('HERMES_KANBAN_WORKSPACE')) == expected)))

    def holds_clear(self, conn, run):
        expected = dict(board=self.board.board, instance=self.board.instance, task=self.scope['task'],
                        holds=[], **{self.run_key: self.scope[self.run_key]})
        hold = flow.decode_json(read_small(self.holds).decode('utf-8-sig'))
        return (isinstance(hold, dict) and run_id(hold.get(self.run_key)) and hold == expected
                and self.enrolled_run(conn, hold[self.run_key]) == run)

    def resources_clear(self):
        # No discovery of other projects: use exactly the canonical SEAP
        # registries for both enrolled roots. An absent registry is unknown.
        common = set()
        for path in sorted(self.paths):
            inspect(path, 'dir')
            providers, _ = resolve(path, 'hermes')
            require(providers['providers']['workspace'] == 'seap', 'Unknown SEAP workspace authority')
            common_path = Path(git_read(path, 'rev-parse', '--path-format=absolute', '--git-common-dir').rstrip('\n'))
            require(common_path.is_relative_to(self.root), 'Git common directory is outside the enrolled project')
            inspect(common_path, 'dir')
            common.add(common_path)
            with registry(path / '.seap/state/claims.db', required=True) as con:
                empty_claims(con)
        for path in sorted(common):
            with registry(path / 'seap-resources.db', required=True) as con:
                flow.validate_registry_schema(con, 'main', flow.SHARED_SCHEMA)
                require(not any(con.execute(f'SELECT 1 FROM {table} LIMIT 1').fetchone() for table in flow.SHARED_SCHEMA),
                        'Active shared claim or resource slot')
                if resource_queue.enabled(con, 'main'):
                    require(not con.execute("SELECT 1 FROM seap_queue_requests WHERE state='pending' LIMIT 1").fetchone(),
                            'Pending resource ticket')
        return True

    def decide(self, conn, ctx, req):
        ident, scope = ctx.identity, self.scope
        run = self.enrolled_run(conn, scope[self.run_key])
        require(run is not None and ctx.board == self.board and self.identity_matches(ident, run)
                and req.get('local_scope') == self.request_binding(run) and req.get('resolver') == scope['resolver']
                and req.get('action') in ACTIONS and req.get('condition') == scope['condition'],
                'Request is outside the enrolled QA wait')
        row = conn.execute('SELECT * FROM tasks WHERE id=?', (ident.task,)).fetchone()
        require(self.source(conn, row, ctx.assignment) and self.resolver(conn, ctx), 'Local source or resolver changed')
        if ctx.action != 'resolve':
            require(self.live(conn, ident.task, run, actor=ctx.action != 'accept'), 'Local QA launch cannot be verified')
        if ctx.action in ('request', 'park'):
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
        return PolicyDecision(True, True, self.resources_clear(), self.assigned, self.candidate, scope['evidence_only'])
