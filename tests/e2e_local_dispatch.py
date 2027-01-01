"""Offline Windows E2E; copy to the root of a disposable SEAP snapshot.

Set TMPDIR to disposable storage, then run: python -B e2e_local_dispatch.py HERMES_ROOT.

No production file is patched. Default Hermes dispatch/spawn, with exactly the
worker client argv replaced in this process (no gateway or LLM transport).
The child uses real Hermes bind, plugin/tool discovery, tool calls and turn
result recording. Enrollment and holds are published once, before dispatch;
workers bind and discover tools immediately. Later barriers exercise the live
process refusal and do not gate enrollment. Retains a new lab per run.
"""
from dataclasses import asdict
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch
from uuid import uuid4

HERE = Path(__file__).resolve()
ROOT = HERE.parent
REV = 'd8778557d325ba4ad5c7da02ec9717c7e7b72e66'
QA, RESOLVER, REVIEW = 'qa_engineer', 'orchestrator', 'reviewer'
LIMIT = 22


def require(ok, evidence):
    if not ok:
        raise AssertionError(evidence)


def offline(lab):
    def guard(event, args):
        if event in ('socket.connect', 'socket.bind', 'socket.sendto', 'socket.getaddrinfo',
                     'socket.gethostbyname', 'socket.gethostbyaddr', 'socket.getnameinfo'):
            raise AssertionError(f'Unexpected network activity: {event}')
    sys.addaudithook(guard)
    os.environ['GIT_ALLOW_PROTOCOL'] = ''
    # $TMPDIR can itself be inside an unrelated Git checkout on this host.
    os.environ['GIT_CEILING_DIRECTORIES'] = str(lab)
    os.environ['GIT_CONFIG_NOSYSTEM'] = '1'
    os.environ['GIT_CONFIG_GLOBAL'] = os.devnull
    os.environ['GIT_TERMINAL_PROMPT'] = '0'
    os.environ['HERMES_DISABLE_LAZY_INSTALLS'] = '1'


def emit(label, **data):
    print(json.dumps(dict(step=label, **data), ensure_ascii=True, default=str), flush=True)


def put(path, value):
    tmp = path.with_suffix('.new')
    tmp.write_text(json.dumps(value, ensure_ascii=True), encoding='utf-8')
    tmp.replace(path)


def get(path):
    return json.loads(path.read_text(encoding='utf-8'))


def wait_for(fn, why, limit=LIMIT):
    deadline = time.monotonic() + limit
    while time.monotonic() < deadline:
        got = fn()
        if got is not None:
            return got
        time.sleep(0.05)
    raise AssertionError(f'Timed out: {why}')


def receive(path, limit=LIMIT):
    return wait_for(lambda: get(path) if path.exists() else None, path, limit)


def git(root, *args):
    return subprocess.check_output(['git', '-C', str(root), *args], encoding='utf-8',
                                   stdin=subprocess.DEVNULL, timeout=10).strip()


def cmd(mode, lab, hermes):
    return [sys.executable, '-B', '-P', str(HERE), mode, str(lab), str(hermes)]


def inherited_context():
    env = os.environ
    return dict(db=env['HERMES_KANBAN_DB'], board=env['HERMES_KANBAN_BOARD'],
                task_id=env['HERMES_KANBAN_TASK'], run_id=int(env['HERMES_KANBAN_RUN_ID']),
                claim_lock=env['HERMES_KANBAN_CLAIM_LOCK'], profile=env['HERMES_PROFILE'],
                workspace=env['HERMES_KANBAN_WORKSPACE'], workspaces_root=env['HERMES_KANBAN_WORKSPACES_ROOT'],
                branch=None, tenant=None, goal_mode=0, max_runtime_seconds=None,
                skills=[], context='', accept_hooks=True)


def ipc(lab, task, name):
    return lab / 'ipc' / f'{task}.{name}.json'


def launcher(lab, hermes):
    ctx = inherited_context()
    task = ctx['task_id']
    put(ipc(lab, task, 'launch'), dict(pid=os.getpid(), run=ctx['run_id'], profile=ctx['profile']))
    worker = subprocess.Popen(cmd('worker', lab, hermes), stdin=subprocess.DEVNULL)
    try:
        rc = worker.wait(timeout=5 * LIMIT)
        put(ipc(lab, task, 'worker-exited'), dict(rc=rc, popen_pid=worker.pid))
        if rc == 0 and ctx['profile'] == QA:
            receive(ipc(lab, task, 'exit-launcher'))
        return rc
    finally:
        if worker.poll() is None:
            worker.kill()
            worker.wait(timeout=8)


def worker(lab, hermes):
    empty = lab / 'empty-bundled-plugins'
    os.environ['HERMES_BUNDLED_PLUGINS'] = str(empty)
    from gateway.session_kanban import bind_worker_context, run_worker_turns
    from hermes_cli import kanban_db as kb
    from hermes_cli.kanban_db_connect import connect_closing
    from hermes_cli.turn_exit import turn_exit_code
    ctx = inherited_context()
    task = ctx['task_id']
    require(Path.cwd() == Path(ctx['workspace']), (Path.cwd(), ctx['workspace']))
    require(Path(os.environ['HERMES_HOME']) == lab / 'home' / 'profiles' / ctx['profile'], 'unexpected worker home')
    frame = dict(policy=dict(source='kanban', kanban_json=json.dumps(ctx)), text='Deterministic offline tool turn')
    bind_worker_context(frame)

    class Executor:
        session_id = f'offline-{task}'

        def run_conversation(self, prompt, **kwargs):
            from hermes_cli.config import load_config
            from hermes_cli.plugins import get_plugin_manager
            from tools.toolsets import _get_platform_tools
            from tools.schemas import get_tool_definitions
            from tools.calls import handle_function_call
            mgr = get_plugin_manager()
            mgr.discover_and_load()
            enabled = sorted(_get_platform_tools(load_config(), 'cli') | {'kanban'})
            def schemas():
                return {d['function']['name']: d['function'] for d in get_tool_definitions(enabled, quiet_mode=False)}

            schema = schemas()
            tool = schema.get('seap_flow')
            put(ipc(lab, task, 'tools'), dict(pid=os.getpid(), run=ctx['run_id'], workspace=str(Path.cwd()),
                home=os.environ['HERMES_HOME'], toolsets=enabled, profile=ctx['profile'],
                actions=tool['parameters']['properties']['action']['enum'] if tool else [],
                plugins=[p for p in mgr.list_plugins() if p['name'] == 'seap-flow']))
            require(tool is not None, 'seap_flow absent from actual Hermes tool schema')
            for i in range(1, 13):
                call = receive(ipc(lab, task, f'call.{i}'), 2 * LIMIT)
                if call['action'] == 'finish-resolver':
                    require(ctx['profile'] == RESOLVER, 'only the resolver closes its decision card')
                    with connect_closing(Path(ctx['db'])) as c:
                        require(kb.get_task(c, call['source']).status == 'ready', 'source did not return to ready')
                        require(kb.complete_task(c, task, expected_run_id=ctx['run_id'],
                                summary='Observed fixture trigger and confirmed exact release',
                                fire_lifecycle_hook=False), 'resolver completion refused')
                    return dict(final_response='Resolver verified and released the parked source', completed=True)
                if call['action'] == 'exit':
                    # No native result event is injected by the harness. Hermes derives
                    # the exit code from this actual executed turn and appends worker_result.
                    return dict(final_response='Local executor finished its real tool turn', completed=True)
                if call['action'] == 'resolve':
                    trigger = lab / 'fixture-trigger.json'
                    require(get(trigger) == {'source': call['source'], 'condition': 'trigger verified'},
                            'Resolver must observe the deterministic fixture condition')
                    call.pop('source')
                result = json.loads(handle_function_call('seap_flow', call, task_id=self.session_id,
                                                         enabled_tools=list(schema), enabled_toolsets=enabled))
                put(ipc(lab, task, f'reply.{i}'), result)
                if call['action'] == 'park' and result.get('status') == 'scheduled':
                    # Synchronized only to exercise the live-process negative control.
                    # No further tools are permitted in this source turn after park.
                    gate = receive(ipc(lab, task, f'call.{i+1}'), 2 * LIMIT)
                    require(gate == {'action': 'exit'}, gate)
                    return dict(final_response='Source actually parked via seap_flow', completed=True)
            raise AssertionError('unexpected tool sequence')

    result = run_worker_turns(Executor(), frame, [])
    return turn_exit_code(result, kanban_worker=True)


def setup(lab, hermes):
    offline(lab)
    for path in ('home', 'os-home', 'tmp', 'ipc', 'empty-bundled-plugins'):
        (lab / path).mkdir()
    home = lab / 'home'
    # Windows' actual native Git path must resolve without depending on Bash.
    env_path = shutil.which('git')
    require(env_path, 'native Git not found on PATH')
    os.environ.update(HERMES_HOME=str(home), HERMES_MANAGED_DIR=str(lab / 'managed'),
                      HERMES_BUNDLED_PLUGINS=str(lab / 'empty-bundled-plugins'), HERMES_KANBAN_HOME=str(home),
                      HERMES_REAL_HOME=str(lab / 'os-home'),
                      HOME=str(lab / 'os-home'), USERPROFILE=str(lab / 'os-home'),
                      APPDATA=str(lab / 'os-home' / 'appdata'), LOCALAPPDATA=str(lab / 'os-home' / 'local'),
                      TMP=str(lab / 'tmp'), TEMP=str(lab / 'tmp'), TMPDIR=str(lab / 'tmp'),
                      XDG_CONFIG_HOME=str(lab / 'os-home' / 'config'), XDG_DATA_HOME=str(lab / 'os-home' / 'data'),
                      XDG_CACHE_HOME=str(lab / 'os-home' / 'cache'), XDG_STATE_HOME=str(lab / 'os-home' / 'state'))
    os.environ['PYTHONPATH'] = str(hermes)
    sys.path.insert(0, str(hermes))
    require(git(hermes, 'rev-parse', 'HEAD') == REV, 'wrong Hermes revision')
    require(git(hermes, 'diff', 'HEAD', '--name-only') == '', 'modified tracked Hermes sources')
    profiles = {'model': {'default': 'offline-test-unused'},
                'platform_toolsets': {'cli': ['seap-flow']},
                'tools': {'tool_search': {'enabled': 'off'}},
                'plugins': {'enabled': ['seap-flow'], 'isolation': 'in_process'}}
    put(home / 'config.yaml', {'kanban': {'dispatch_profiles': [REVIEW, QA, RESOLVER]}})
    for name in (REVIEW, QA, RESOLVER):
        profile = home / 'profiles' / name
        profile.mkdir(parents=True)
        put(profile / 'config.yaml', profiles if name != REVIEW else {'model': {'default': 'offline-test-unused'}})
        if name != REVIEW:
            shutil.copytree(ROOT / 'integrations/hermes/seap-flow', profile / 'plugins/seap-flow')
    from hermes_cli import kanban_db as kb
    from hermes_cli.kanban_db_connect import connect
    from hermes_cli import kanban_db_dispatch as dispatch
    from pipeline import flow
    from pipeline.candidate import stamp
    from pipeline.config import DEFAULTS, distribution
    from pipeline.providers import resolve
    from integrations.hermes.coordination.native import _check_sources
    require(_check_sources(hermes)[1] == REV, 'native pins mismatch')
    require(Path(dispatch.__file__).resolve() == hermes / 'hermes_cli/kanban_db_dispatch.py', dispatch.__file__)
    require(Path(kb.__file__).resolve() == hermes / 'hermes_cli/kanban_db.py', kb.__file__)
    board = 'default'
    path = kb.kanban_db_path(board=board).resolve()
    scratch = kb.workspaces_root(board=board).resolve()
    require(path.is_relative_to(home) and scratch.is_relative_to(home), (path, scratch))
    scratch.mkdir(parents=True, exist_ok=True)
    store = connect(path)
    project = lab / 'demo'
    workspace = project / 'checkout'
    workspace.mkdir(parents=True)
    git(workspace, 'init', '-q')
    (workspace / '.gitignore').write_text('/evidence/\n/.seap/\n', encoding='utf-8')
    (workspace / 'tracked.txt').write_text('frozen\n', encoding='utf-8')
    git(workspace, 'add', '--all')
    git(workspace, '-c', 'user.name=Offline Test', '-c', 'user.email=test@example.invalid',
        '-c', 'commit.gpgsign=false', 'commit', '-q', '-m', 'fixture')
    pair = dict(commit=git(workspace, 'rev-parse', 'HEAD'), tree=git(workspace, 'rev-parse', 'HEAD^{tree}'))
    for root in (project, workspace):
        cfg = root / '.seap'
        cfg.mkdir()
        for filename in ('seap.toml', 'features.toml'):
            shutil.copyfile(DEFAULTS / filename, cfg / filename)
    registry = workspace / '.seap/state/claims.db'
    registry.parent.mkdir()
    shared = workspace / '.git/seap-resources.db'
    flow.reserve(registry, 'fixture', ['qa'], ['tracked.txt'], [], 3,
                 base=pair['commit'], run='seed', shared=shared)
    flow.release(registry, 'fixture', 'seed', shared)
    plan = lab / 'plan.json'
    plan_data = dict(pair, schema=1, engine='test', target='test', tasks={'candidate-change': ['start', 'exhaust']}, interactions=[])
    put(plan, plan_data)
    pin = stamp(workspace, plan_data, providers=resolve(workspace, 'hermes')[0])
    enrollment = dict(project=str(project), board=board, database=str(path), hermes=str(hermes),
                      instance=uuid4().hex, capacity=3, router=str(ROOT), distribution=distribution(),
                      mode='local_worker', file_id=[path.stat().st_dev, path.stat().st_ino], roles=[QA, RESOLVER])
    return store, kb, dispatch, path, scratch, workspace, plan, pair, pin, enrollment


def scenario(lab, hermes):
    conn, kb, dispatch, db, scratch, workspace, plan, pair, pin, config = setup(lab, hermes)
    board = config['board']
    processes = {}
    calls = {}

    def dispatch_one(task):
        # Not spawn_fn: stock _default_spawn still handles preflight, environment,
        # native spawn, logs, PID and launch event. Only the executable path differs.
        def argv(claimed, role, home):
            require(claimed.id == task and claimed.current_run_id, 'unexpected dispatch target')
            return cmd('launcher', lab, hermes) if role != REVIEW else cmd('reviewer', lab, hermes)
        with patch.object(dispatch, '_worker_argv', argv):
            # Hermes treats max_spawn as live per-board concurrency, not new jobs per tick.
            tick = dispatch.dispatch_once(conn, board=board, ttl_seconds=360, max_spawn=2, max_in_progress=2)
        row = kb.get_task(conn, task)
        if row.worker_pid:
            processes[task] = dispatch._live_worker_procs[row.worker_pid]
        emit('dispatch', task=task, run=row.current_run_id, launch_pid=row.worker_pid, tick=asdict(tick))
        require([r[0] for r in tick.spawned] == [task] and row.current_run_id and row.worker_pid, asdict(tick))
        return row

    def signal(task, name):
        put(ipc(lab, task, name), {})

    def call(task, action, **kwargs):
        i = calls.get(task, 0) + 1
        calls[task] = i
        put(ipc(lab, task, f'call.{i}'), dict(action=action, **kwargs))
        if action not in ('exit', 'finish-resolver'):
            result = receive(ipc(lab, task, f'reply.{i}'))
            emit(action, task=task, result=result)
            return result

    def events(task, run):
        return [(r[0], r[1], json.loads(r[2] or '{}')) for r in conn.execute(
            'SELECT id,kind,payload FROM task_events WHERE task_id=? AND run_id=? ORDER BY id', (task, run))]

    def event(task, run, kind):
        found = [(eid, data) for eid, k, data in events(task, run) if k == kind]
        require(len(found) == 1, (kind, found, events(task, run)))
        return found[0]

    def tools(task, row):
        readback = receive(ipc(lab, task, 'tools'))
        emit('tool-schema', task=task, **readback)
        require(readback['actions'] == ['preview', 'request', 'accept', 'park', 'resolve'], readback)
        require(readback['run'] == row.current_run_id, readback)
        require(readback['workspace'] == row.workspace_path, readback)
        _, bound = event(task, row.current_run_id, 'worker_bound')
        _, spawned = event(task, row.current_run_id, 'spawned')
        _, claim = event(task, row.current_run_id, 'claimed')
        require(bound['pid'] == readback['pid'] and bound['pid'] != row.worker_pid and
                bound['claim_lock'] == row.claim_lock and spawned['pid'] == row.worker_pid and
                claim['run_id'] == row.current_run_id and 'source_status' not in claim,
                (bound, spawned, claim))
        return readback['pid']

    def gone(task):
        code = processes[task].wait(timeout=LIMIT)
        emit('launcher-exited', task=task, pid=processes[task].pid, exit_code=code)
        require(code == 0, (task, code))

    def refuses(task, action, **kwargs):
        tables = ('tasks', 'task_runs', 'task_events', 'task_comments', 'task_links')
        def snap():
            return [conn.execute('SELECT * FROM ' + t).fetchall() for t in tables]
        before = snap()
        result = call(task, action, **kwargs)
        require('error' in result and snap() == before, (action, result))
        return result

    try:
        review = kb.create_task(conn, title='[gate:review] fixture', assignee=REVIEW, board=board)
        put(lab / 'approval-input.json', dict(pair, verdict='APPROVE', pin=pin))
        r = dispatch_one(review)
        signal(review, 'enter')
        gone(review)
        require(kb.get_task(conn, review).status == 'done', 'fixture reviewer did not complete')
        event(review, r.current_run_id, 'completed')
        source = kb.create_task(conn, title='[gate:qa] verify', assignee=QA, workspace_kind='dir',
                                workspace_path=str(workspace), parents=(review,), board=board)
        epic = kb.create_task(conn, title='dependent epic', assignee=RESOLVER, parents=(source,), board=board)
        holds = lab / 'holds.json'
        previous = kb.claim_task(conn, source, expect_assignee=QA).current_run_id
        event(source, previous, 'claimed')
        require(kb.block_task(conn, source, reason='Fixture prior attempt', expected_run_id=previous), 'Cannot close seed run')
        require(kb.unblock_task(conn, source), 'Cannot prepare source for next dispatch')
        have_before = kb.get_task(conn, source)
        homes = {p: lab / 'home' / 'profiles' / p / 'plugins/seap-flow/enrollment.json' for p in (QA, RESOLVER)}
        require(have_before.status == 'ready' and have_before.current_run_id is None and
                not any(p.exists() for p in homes.values()), have_before)
        checkout = dict(path=str(workspace), **pair)
        config['local'] = dict(task=source, after_run=previous, project_id=None, kind='dir', branch=None,
                               assigned=checkout, candidate=checkout, evidence_only=False,
                               remaining_check='exhaust', condition='trigger verified', epic=epic,
                               resolver=RESOLVER, resolver_root=str(scratch), holds=str(holds),
                               review=dict(task=review, run=r.current_run_id, profile=REVIEW, plan=str(plan), pin=pin))
        put(holds, dict(board=board, instance=config['instance'], task=source, after_run=previous, holds=[]))
        for role, file in homes.items():
            put(file, dict(config, profile=role))
        controls = {file: file.read_bytes() for file in (*homes.values(), holds)}
        emit('before-source-dispatch', source=source, status=have_before.status, run=have_before.current_run_id,
             after_run=previous, enrollments_present=[p.is_file() for p in homes.values()])
        unrelated = kb.create_task(conn, title='Unrelated attempt', assignee=REVIEW, board=board)
        other_run = kb.claim_task(conn, unrelated, expect_assignee=REVIEW).current_run_id
        require(kb.complete_task(conn, unrelated, expected_run_id=other_run, summary='Unrelated fixture run',
                                 fire_lifecycle_hook=False), unrelated)
        src = dispatch_one(source)
        run = src.current_run_id
        require(previous < other_run < run, (previous, other_run, run))
        source_pid = tools(source, src)
        # The checkpoint is a worker observation, not operator enrollment. It
        # can only carry the exact identity after the real claim has opened it.
        checkpoint = workspace / 'evidence/current.json'
        checkpoint.parent.mkdir()
        put(checkpoint, dict(identity=dict(pair, task=source, board=board, project='demo', workspace=str(workspace),
            run=str(run), remaining_check='exhaust', epic=epic), cause='fixture',
            criteria={'start': 'PASS', 'exhaust': 'BLOCKED'}, mode='AGENT_DRIVEN', missing=['trigger'],
            evidence='fixture observation', condition='trigger verified', method='runtime'))
        common = dict(checkpoint=str(checkpoint), resources_released=True)
        preview = call(source, 'preview', **common)
        require(preview.get('mode') == 'worker' and preview.get('preview_only') is False, preview)
        request = call(source, 'request', **common)
        require(request.get('status') == 'QUEUED', request)
        target = request['target']
        require(target not in (epic, source, review), target)
        que = kb.get_task(conn, target)
        require((que.status, que.workspace_kind, que.workspace_path, que.project_id, que.branch_name) ==
                ('ready', 'scratch', None, None, None), que)
        require(not conn.execute('SELECT 1 FROM task_links WHERE child_id=? OR parent_id=?', (target, target)).fetchone(), target)
        refuses(source, 'park', **common)
        no_slot = dispatch.dispatch_once(conn, board=board, max_spawn=1, max_in_progress=2)
        still_ready = kb.get_task(conn, target)
        require(not no_slot.spawned and still_ready.status == 'ready' and still_ready.current_run_id is None,
                (asdict(no_slot), still_ready))
        emit('one-slot-control', task=target, ready=still_ready.status, run=still_ready.current_run_id)
        dst = dispatch_one(target)
        target_pid = tools(target, dst)
        require(Path(dst.workspace_path) == scratch / target and not Path(dst.workspace_path).is_relative_to(workspace.parent)
                and not git_has_repo(Path(dst.workspace_path)), dst)
        emit('independent-scratch', task=target, workspace=dst.workspace_path, pid=target_pid)
        not_accepted = refuses(source, 'park', **common)
        require(not_accepted['error'] == 'No confirmed resolver acceptance', not_accepted)
        accepted = call(target, 'accept')
        require(accepted == dict(status='ACCEPTED', source=source), accepted)
        accepted_event, _ = event(target, dst.current_run_id, 'seap_accepted')
        parked = call(source, 'park', **common)
        require(parked.get('status') == 'scheduled', parked)
        sched_id, _ = event(source, run, 'scheduled')
        parked_row = kb.get_task(conn, source)
        require((parked_row.status, parked_row.scheduled_until, parked_row.current_run_id) == ('scheduled', None, None)
                and accepted_event < sched_id == parked['event'], parked_row)
        put(lab / 'fixture-trigger.json', dict(source=source, condition='trigger verified'))
        answer = dict(verified=True, answer='Fixture trigger observed', evidence=str(lab / 'fixture-trigger.json'), source=source)
        require(processes[source].poll() is None and dispatch._process_fingerprint(source_pid), 'source exited too early')
        refuses(target, 'resolve', **answer)
        call(source, 'exit')
        source_exit = receive(ipc(lab, source, 'worker-exited'))
        from integrations.hermes.coordination.worker import pid_exited
        require(source_exit['rc'] == 0 and pid_exited(source_pid) and processes[source].poll() is None, source_exit)
        result_id, result = event(source, run, 'worker_result')
        require(result_id > sched_id and result['pid'] == source_pid and result['exit_code'] == 0, result)
        emit('source-interpreter-exited', task=source, run=run, pid=source_pid, event=result_id, **source_exit)
        refuses(target, 'resolve', **answer)  # Native result exists, launcher still alive.
        signal(source, 'exit-launcher')
        gone(source)
        require(pid_exited(src.worker_pid) and pid_exited(source_exit['popen_pid']), (src.worker_pid, source_exit))
        released = call(target, 'resolve', **answer)
        require(released.get('status') == 'ready' and released.get('source') == source, released)
        ready = kb.get_task(conn, source)
        require((ready.status, ready.current_run_id) == ('ready', None) and kb.get_task(conn, epic).status == 'todo', ready)
        call(target, 'finish-resolver', source=source)
        gone(target)
        target_exit = receive(ipc(lab, target, 'worker-exited'))
        require(target_exit['rc'] == 0 and all(pid_exited(pid) for pid in
                {target_pid, dst.worker_pid, target_exit['popen_pid']}), (target_pid, dst.worker_pid, target_exit))
        rid, resolver_result = event(target, dst.current_run_id, 'worker_result')
        require(resolver_result['pid'] == target_pid and resolver_result['exit_code'] == 0, resolver_result)
        require(kb.get_task(conn, target).status == 'done', 'resolver not done after verified release')
        emit('resolver-interpreter-exited', task=target, run=dst.current_run_id, pid=target_pid,
             event=rid, **target_exit)
        require(all(file.read_bytes() == body for file, body in controls.items()), 'Predispatch binding files changed')
        emit('PASS', source=source, after_run=previous, unrelated_run=other_run,
             source_run=run, resolver=target, resolver_run=dst.current_run_id, resolver_result_event=rid,
             source_status=ready.status, epic_status='todo', source_pid=source_pid, resolver_pid=target_pid)
    finally:
        for task in processes:
            # Cooperative bounded teardown on failures; no process by guessed PID.
            for i in range(calls.get(task, 0) + 1, calls.get(task, 0) + 3):
                file = ipc(lab, task, f'call.{i}')
                if not file.exists():
                    put(file, {'action': 'exit'})
            for gate in ('enter', 'exit-launcher'):
                if not ipc(lab, task, gate).exists():
                    signal(task, gate)
        for proc in processes.values():
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
        conn.close()


def git_has_repo(path):
    checked = subprocess.run(['git', '-C', str(path), 'rev-parse', '--show-toplevel'], capture_output=True, timeout=5)
    return checked.returncode == 0


def reviewer(lab, hermes):
    from hermes_cli import kanban_db as kb
    from hermes_cli.kanban_db_connect import connect_closing
    ctx = inherited_context()
    receive(ipc(lab, ctx['task_id'], 'enter'))
    with connect_closing(Path(ctx['db'])) as conn:
        require(kb.complete_task(conn, ctx['task_id'], expected_run_id=ctx['run_id'],
                                summary='Synthetic independent fixture approval', metadata=get(lab / 'approval-input.json'),
                                fire_lifecycle_hook=False), 'Review completion refused')
    return 0


if __name__ == '__main__':
    if len(sys.argv) == 4:
        mode, lab, hermes = sys.argv[1:]
        hermes = Path(hermes).resolve(strict=True)
        sys.path.insert(0, str(hermes))
        offline(Path(lab))
        raise SystemExit({'worker': worker, 'launcher': launcher, 'reviewer': reviewer}[mode](Path(lab), hermes))
    require(os.name == 'nt' and len(sys.argv) == 2, __doc__)
    hermes = Path(sys.argv[1]).resolve(strict=True)
    # Start with an OS allowlist only; never load an existing home or a .env.
    keep = {'PATH', 'SYSTEMROOT', 'SYSTEMDRIVE', 'WINDIR', 'COMSPEC', 'PATHEXT', 'OS', 'TMPDIR',
            'PROCESSOR_ARCHITECTURE', 'NUMBER_OF_PROCESSORS', 'COMPUTERNAME'}
    clean = {k: v for k, v in os.environ.items() if k.upper() in keep}
    os.environ.clear()
    os.environ.update(clean)
    os.environ['PYTHONUTF8'] = '1'
    os.environ['PYTHONNOUSERSITE'] = '1'
    require(not (ROOT / '.git').exists(), 'test must run from a non-Git snapshot')
    scratch = Path(os.environ['TMPDIR'])
    require(scratch.is_absolute() and scratch.is_dir() and not scratch.resolve().is_relative_to(ROOT),
            'TMPDIR must be disposable storage outside the SEAP snapshot')
    lab = Path(tempfile.mkdtemp(prefix='dispatch-run-', dir=scratch)).resolve()
    emit('lab', path=lab, hermes=hermes, rev=REV, python=sys.executable)
    scenario(lab, hermes)
