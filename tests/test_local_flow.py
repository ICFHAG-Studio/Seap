"""Local mode through stock Hermes discovery, disposable board and own processes."""
from contextlib import closing
import json
import os
from pathlib import Path
from queue import Queue
import shutil
import sqlite3
import subprocess
import sys
from threading import Thread
import unittest
from unittest.mock import patch

from pipeline import config, flow, resource_queue
from pipeline.config import DEFAULTS
from integrations.hermes.coordination import local
from integrations.hermes.coordination.native import NativeBoard, Refused
import test_hermes_flow as fixture


def loader():
    from hermes_cli.plugins import get_plugin_manager
    from tools.registry import registry

    manager = get_plugin_manager()
    manager.discover_and_load()
    entry = registry.get_entry('seap_flow', scope=manager.scope_key)
    if entry is None:
        raise AssertionError(f'Normal loader did not publish seap_flow: {manager.list_plugins()}')

    def call(action, **args):
        return json.loads(registry.dispatch('seap_flow', dict(args, action=action), scope=manager.scope_key))

    def veto(tool, **args):
        return manager.invoke_hook('pre_tool_call', tool_name=tool, args=args)

    return entry, call, veto


def source_process():
    from agent.kanban_stop import build_kanban_stop_nudge
    from gateway.session_kanban import _record_worker_result
    from hermes_cli.kanban_db_connect import connect_closing

    ctx = json.loads(sys.stdin.readline())
    with connect_closing(Path(ctx['db'])) as conn:
        fixture.bind_event(conn, ctx)
    entry, call, veto = loader()
    print(json.dumps(dict(loaded=entry.check_fn(), nudge=bool(build_kanban_stop_nudge()),
                          actions=entry.schema['parameters']['properties']['action']['enum'])), flush=True)
    for line in sys.stdin:
        args = json.loads(line)
        action = args.pop('action')
        if action == 'result':
            _record_worker_result(ctx, 0, 'scheduled')
            result = {'recorded': True}
        elif action == 'veto':
            with patch.dict(os.environ, args.pop('env', {})):
                result = {'veto': veto(args.pop('tool'), **args)}
        else:
            result = call(action, **args)
        print(json.dumps(dict(result, nudge=bool(build_kanban_stop_nudge()))), flush=True)


def gateway_admit(kb, conn, ctx):
    rid = 'kanban:' + json.dumps(['test', ctx['task_id'], ctx['run_id']], separators=(',', ':'))
    kb._append_event(conn, ctx['task_id'], 'owner_admitted',
                     dict(db='fixture.db', session_id='fixture-session', request_id=rid, pid=os.getpid(), birth=1.0),
                     run_id=ctx['run_id'])


def historical_worker():
    from gateway.session_kanban import _record_worker_result
    from hermes_cli.kanban_db_connect import connect_closing

    ctx = json.loads(sys.stdin.readline())
    with connect_closing(Path(ctx['db'])) as conn:
        fixture.bind_event(conn, ctx)
    print('bound', flush=True)
    command = json.loads(sys.stdin.readline())
    _record_worker_result(ctx, 0, 'fixture exit')
    if command.get('keep_alive'):
        print('recorded', flush=True)
        sys.stdin.readline()


@unittest.skipUnless(os.getenv('SEAP_TEST_HERMES_ROOT'), 'opt in to disposable native Hermes')
class LocalFlowTest(unittest.TestCase):
    claim = fixture.FlowTest.claim
    env = fixture.FlowTest.env
    write_checkpoint = fixture.FlowTest.write_checkpoint
    snapshot = fixture.FlowTest.snapshot
    assert_refused = fixture.FlowTest.assert_refused
    start_process = fixture.FlowTest.start_process
    stop_process = staticmethod(fixture.FlowTest.stop_process)
    send = fixture.FlowTest.send

    def setUp(self):
        fixture.FlowTest.setUp(self)
        self.scratch = self.lab / 'board-workspaces'
        self.scratch.mkdir()
        self.holds = self.lab / 'holds.json'
        self.hold_state = dict(board='test', instance='fixture', task=self.source, run=self.run, holds=[])
        self.holds.write_text(json.dumps(self.hold_state), encoding='utf-8')
        self.plan = self.lab / 'plan.json'
        plan = dict(self.pair, schema=1, engine='test', target='test', tasks={'candidate-change': ['start', 'exhaust']},
                    interactions=[])
        self.plan.write_text(json.dumps(plan), encoding='utf-8')
        self.setup_settings(self.root)
        self.local_db, self.shared_db = self.setup_registry(self.workspace, self.pair['commit'])
        self.review_run = self.conn.execute('SELECT id FROM task_runs WHERE task_id=?', (self.review,)).fetchone()[0]
        self.config.update(mode='local_worker', local=dict(task=self.source, run=self.run, project_id=None,
                           kind='dir', branch=None, assigned=dict(path=str(self.workspace), **self.pair),
                           candidate=dict(path=str(self.workspace), **self.pair), evidence_only=False,
                           remaining_check='exhaust', condition='trigger verified', epic=self.epic, resolver='orchestrator',
                           resolver_root=str(self.scratch), holds=str(self.holds), review=dict(task=self.review,
                               run=self.review_run, profile='reviewer', plan=str(self.plan), pin=None)))
        self.approve(self.workspace)

    def approve(self, workspace, *, controller=fixture.ROOT):
        pin = subprocess.check_output([sys.executable, '-B', '-m', 'pipeline', '--project', str(workspace),
                                       '--harness', 'hermes', 'pin', str(self.plan)], cwd=controller,
                                      text=True, timeout=10).strip()
        self.review_metadata = dict(self.pair, verdict='APPROVE', pin=pin)
        self.conn.execute('UPDATE task_runs SET metadata=? WHERE id=?', (json.dumps(self.review_metadata), self.review_run))
        self.config['local']['review']['pin'] = pin

    def prior_controller(self):
        controller = self.lab / 'prior-controller'
        controller.mkdir()
        shutil.copyfile(fixture.ROOT / 'install.py', controller / 'install.py')
        for name in ('pipeline', 'installers', 'integrations', 'skills', 'docs/examples'):
            shutil.copytree(fixture.ROOT / name, controller / name, ignore=shutil.ignore_patterns('__pycache__'))
        # A synthetic earlier distribution with the same CLI and plan schema.
        revision = controller / 'pipeline/__init__.py'
        revision.write_text('__version__ = "0.0.99"\n', encoding='utf-8')
        with patch.object(config, 'ROOT', controller):
            fingerprint = config.distribution()
        self.assertNotEqual(fingerprint, config.distribution())
        return controller, dict(path=str(controller), distribution=fingerprint)

    def setup_settings(self, workspace):
        config = workspace / '.seap'
        config.mkdir(exist_ok=True)
        for name in ('seap.toml', 'features.toml'):
            shutil.copyfile(DEFAULTS / name, config / name)
        path = config / 'seap.toml'
        path.write_text(path.read_text(encoding='utf-8').replace('max_parallel_tasks = 3', 'max_parallel_tasks = 10'),
                        encoding='utf-8')

    def setup_registry(self, workspace, base):
        excludes = workspace / '.git/info/exclude'
        with excludes.open('a', encoding='utf-8') as stream:
            stream.write('\n/.seap/\n')
        self.setup_settings(workspace)
        local = workspace / '.seap/state/claims.db'
        local.parent.mkdir(parents=True)
        shared = workspace / '.git/seap-resources.db'
        flow.reserve(local, 'fixture', ['qa'], ['tracked.txt'], ['editor'], 3, base=base, run='seed', shared=shared)
        flow.release(local, 'fixture', 'seed', shared)
        return local, shared

    def profile(self, ctx, config=None):
        home = self.lab / ctx['profile']
        plugin = home / 'plugins/seap-flow'
        shutil.copytree(self.plugin, plugin, dirs_exist_ok=True)
        (home / 'config.yaml').write_text('plugins:\n  enabled: [seap-flow]\n  isolation: in_process\n', encoding='utf-8')
        file = plugin / 'enrollment.json'
        file.write_text(json.dumps(dict(config or self.config, profile=ctx['profile'])), encoding='utf-8')
        env = dict(self.env(ctx), HERMES_HOME=str(home), HERMES_KANBAN_WORKSPACES_ROOT=str(self.scratch))
        return file, env

    def start_source(self, config=None, *, admitted=False):
        ctx = self.source_context
        self.enrollment, env = self.profile(ctx, config)
        launcher = self.start_process('import sys; sys.stdin.read()')
        self.set_worker_pid(self.conn, self.source, launcher.pid, run_id=self.run, claim_lock=ctx['claim_lock'])
        if admitted:
            gateway_admit(self.kb, self.conn, ctx)
        script = (f'import sys,runpy; sys.path.insert(0,{str(Path(__file__).resolve().parent)!r}); '
                  f'runpy.run_path({str(Path(__file__).resolve())!r})["source_process"]()')
        proc = self.start_process(script, env=dict(os.environ, **env))
        self.send(proc, ctx)
        output = Queue()

        def read():
            for line in proc.stdout:
                output.put(line)
            output.put(None)

        Thread(target=read, daemon=True).start()

        def receive():
            line = output.get(timeout=35)
            self.assertIsNotNone(line, f'Source process exited: {proc.poll()}')
            return json.loads(line)

        def call(action, **args):
            self.send(proc, dict(args, action=action))
            return receive()

        return launcher, proc, call, receive()

    def resolver(self, target):
        ctx = self.claim(target, 'orchestrator')
        _, env = self.profile(ctx)
        with patch.dict(os.environ, env):
            # Match dispatcher order: resolve and persist scratch path, record launcher
            # PID, then bind the interpreter that runs the tool.
            from hermes_cli.kanban_db_workspace import resolve_workspace, set_workspace_path
            workspace = resolve_workspace(self.kb.get_task(self.conn, target), board='test')
            set_workspace_path(self.conn, target, workspace)
            os.environ['HERMES_KANBAN_WORKSPACE'] = str(workspace)
            env['HERMES_KANBAN_WORKSPACE'] = str(workspace)
            self.set_worker_pid(self.conn, target, os.getpid(), run_id=ctx['run_id'], claim_lock=ctx['claim_lock'])
            fixture.bind_event(self.conn, ctx)
        self.enterContext(patch.dict(os.environ, env))
        return loader()

    def enroll_successor(self, *, block_kind=None, before_unblock=None):
        previous = self.run
        if block_kind is None:
            self.finish_source_run()
        else:
            self.assertTrue(self.kb.block_task(self.conn, self.source, reason='Fixture unavailable',
                                               kind=block_kind, expected_run_id=previous))
            if before_unblock:
                before_unblock()
            self.assertTrue(self.kb.unblock_task(self.conn, self.source))
        self.config['local']['after_run'] = self.config['local'].pop('run')
        self.hold_state['after_run'] = self.hold_state.pop('run')
        self.holds.write_text(json.dumps(self.hold_state), encoding='utf-8')
        return previous

    def claim_source(self):
        self.source_context = self.claim(self.source, 'qa_engineer')
        self.run = self.source_context['run_id']
        self.event['identity']['run'] = str(self.run)
        self.write_checkpoint()

    def finish_source_run(self):
        # These fixture claims were never launched. Reclaim preserves the run
        # without spending the separate native block/unblock recurrence budget.
        self.assertIsNone(self.kb.get_task(self.conn, self.source).worker_pid)
        self.assertTrue(self.kb.reclaim_task(self.conn, self.source, reason='fixture history'))

    def repeat_fixture(self, *, block_kind=None):
        history = self.file.with_name('previous.json')
        history.write_bytes(self.file.read_bytes())
        previous = self.closed_capability() if block_kind == 'capability' else self.enroll_successor(block_kind=block_kind)
        self.claim_source()
        return previous, history, dict(self.params, history=[str(history)])

    def launch_historical_worker(self):
        ctx = self.source_context
        launcher = self.start_process('import sys; sys.stdin.read()')
        self.set_worker_pid(self.conn, self.source, launcher.pid, run_id=self.run, claim_lock=ctx['claim_lock'])
        gateway_admit(self.kb, self.conn, ctx)
        worker = self.start_process(
            f'import sys; sys.path.insert(0,{str(Path(__file__).resolve().parent)!r}); '
            'from test_local_flow import historical_worker; historical_worker()')
        self.send(worker, ctx)
        self.assertEqual(worker.stdout.readline().strip(), 'bound')
        return launcher, worker

    def closed_capability(self):
        launcher, worker = self.launch_historical_worker()

        def finish():
            self.send(worker, {})
            self.assertEqual(worker.wait(timeout=10), 0)
            launcher.stdin.close()
            self.assertEqual(launcher.wait(timeout=10), 0)

        return self.enroll_successor(block_kind='capability', before_unblock=finish)

    def manual_pause_case(self, *, pause_checkpoint=False):
        # Model legacy events only in this disposable board. The real host emits
        # loop termination and promotion; remove only the assignee field to
        # reproduce 1.1.1's claim shape. All names/values are fixture-only.
        paths, pins, loops = [], [], []
        self.conn.execute("UPDATE tasks SET block_kind='capability', block_recurrences=2 WHERE id=?", (self.source,))
        for number in range(3):
            launcher, worker = self.launch_historical_worker()
            self.kb._append_event(self.conn, self.source, 'heartbeat', {'note': 'fixture'}, run_id=self.run)
            self.kb.add_comment(self.conn, self.source, 'fixture', 'Not transition evidence')
            if number < 2:
                self.conn.execute("UPDATE task_events SET payload=json_remove(payload,'$.assignee') "
                                  "WHERE task_id=? AND kind='claimed' AND run_id=?", (self.source, self.run))
                saved = self.file.with_name(f'fixture-{number}.json')
                previous = dict(self.event, method='prior fixture', condition='prior technical condition')
                saved.write_text(json.dumps(previous), encoding='utf-8')
                paths.append(saved)
                pins.append(flow.pin(previous))
                self.assertTrue(self.kb.block_task(self.conn, self.source, reason='Fixture unavailable',
                                                   kind='capability', expected_run_id=self.run))
                loops.append(self.conn.execute("SELECT id FROM task_events WHERE task_id=? AND run_id=? AND "
                                               "kind='block_loop_detected'", (self.source, self.run)).fetchone()[0])
            else:
                if pause_checkpoint:
                    saved = self.file.with_name('fixture-pause.json')
                    previous = dict(self.event, method='prior fixture', condition='prior technical condition')
                    saved.write_text(json.dumps(previous), encoding='utf-8')
                    paths.append(saved)
                    pins.append(flow.pin(previous))
                self.assertTrue(self.kb.schedule_task(self.conn, self.source, reason='Fixture operator pause',
                                                      expected_run_id=self.run))
            self.send(worker, {})
            self.assertEqual(worker.wait(timeout=10), 0)
            launcher.stdin.close()
            self.assertEqual(launcher.wait(timeout=10), 0)
            if number < 2:
                self.assertEqual(self.kb.get_task(self.conn, self.source).status, 'triage')
                self.conn.execute("UPDATE tasks SET status='todo' WHERE id=?", (self.source,))
                self.kb._append_event(self.conn, self.source, 'status', dict(status='todo', requested_status='todo'))
                self.assertEqual(self.kb.recompute_ready(self.conn), 1)
                self.claim_source()
        pause = self.conn.execute("SELECT id FROM task_events WHERE task_id=? AND run_id=? AND kind='scheduled'",
                                  (self.source, self.run)).fetchone()[0]
        self.config['local'].pop('run')
        self.config['local'].update(after_run=self.run, manual_resume=dict(pause_event=pause, loop_events=loops,
                                    recurrences=4), fixture_replan=dict(history=pins, method='approved fixture'))
        self.hold_state.pop('run')
        self.hold_state['after_run'] = self.run
        self.holds.write_text(json.dumps(self.hold_state), encoding='utf-8')
        self.assertTrue(self.kb.unblock_task(self.conn, self.source))
        self.claim_source()
        self.event['method'] = 'approved fixture'
        self.write_checkpoint()
        return paths, dict(self.params, history=list(map(str, paths)))

    def test_manual_pause_replan_cycle(self):
        paths, params = self.manual_pause_case()
        launcher, proc, call, hello = self.start_source(admitted=True)
        self.assertTrue(hello['loaded'], hello)
        preview = call('preview', **params)
        self.assertEqual((preview.get('action'), preview.get('preview_only')), ('ESCALATE', False), preview)
        self.assertEqual(preview['next_action'], 'request')
        self.assertEqual(preview['handoff']['reason'], 'REQUEST_REQUIRED')
        self.assertFalse(preview['handoff']['block_allowed'])
        self.assertEqual(call('veto', tool='kanban_block', task_id=self.epic, kind='needs_input')['veto'], [])
        self.assertEqual(call('veto', tool='kanban_block', kind='needs_input', env={'HERMES_KANBAN_RUN_ID':'99999'})['veto'], [])
        originals = {path: path.read_bytes() for path in [*paths, self.file]}

        def denied_resolve(resolve, answer):
            diagnostics = 'UPDATE tasks SET consecutive_failures=?,last_failure_error=? WHERE id=?'
            for count, error in ((2, None), (0, 'fixture failure')):
                with self.subTest(count=count, error=error):
                    self.conn.execute(diagnostics, (count, error, self.source))
                    self.assertIn('failure diagnostics', self.assert_refused(resolve, 'resolve', **answer)['error'])
                    task = self.kb.get_task(self.conn, self.source)
                    self.assertEqual((task.consecutive_failures, task.last_failure_error, task.block_recurrences),
                                     (count, error, 4))
            self.conn.execute(diagnostics, (0, None, self.source))
            self.conn.execute('UPDATE task_events SET kind=? WHERE id=?',
                              ('missing_pause', self.config['local']['manual_resume']['pause_event']))
            self.assert_refused(resolve, 'resolve', **answer)
            self.conn.execute('UPDATE task_events SET kind=? WHERE id=?',
                              ('scheduled', self.config['local']['manual_resume']['pause_event']))
            clear = self.holds.read_bytes()
            self.holds.write_text(json.dumps(dict(self.hold_state, holds=['operator'])), encoding='utf-8')
            try:
                self.assertIn('Local hold', self.assert_refused(resolve, 'resolve', **answer)['error'])
            finally:
                self.holds.write_bytes(clear)

        self.assert_local_cycle(launcher, proc, call, params, before_resolve=denied_resolve)
        task = self.kb.get_task(self.conn, self.source)
        self.assertEqual((task.block_kind, task.block_recurrences), ('capability', 4))
        self.assertEqual({path: path.read_bytes() for path in originals}, originals)
        self.claim_source()
        _, _, retry, hello = self.start_source(admitted=True)
        self.assertFalse(hello['loaded'], hello)
        self.assert_refused(retry, 'request', **params)

    def test_manual_pause_requires_explicit_binding(self):
        _, params = self.manual_pause_case()
        omitted = dict(self.config, local={k: v for k, v in self.config['local'].items()
                                          if k not in ('manual_resume', 'fixture_replan')})
        _, _, call, hello = self.start_source(omitted, admitted=True)
        self.assertFalse(hello['loaded'], hello)
        self.assert_refused(call, 'request', **params)

    def test_manual_pause_without_fixture_replan_cannot_prepare_test(self):
        _, params = self.manual_pause_case()
        del self.config['local']['fixture_replan']
        _, _, call, hello = self.start_source(admitted=True)
        self.assertFalse(hello['loaded'], hello)
        self.assertIn('fixture_replan', self.assert_refused(call, 'request', **self.params)['error'])
        self.assert_refused(call, 'request', **params)

    def test_unlaunched_claim_is_not_capability_exit_evidence(self):
        self.enroll_successor(block_kind='capability')
        self.claim_source()
        _, _, call, hello = self.start_source()
        self.assertFalse(hello['loaded'], hello)
        self.assert_refused(call, 'request', **self.params)

    def test_manual_pause_rejects_corrupt_history_and_replan(self):
        paths, params = self.manual_pause_case(pause_checkpoint=True)
        _, _, call, hello = self.start_source(admitted=True)
        self.assertTrue(hello['loaded'], hello)
        proposal = call('preview', **self.params)
        self.assertEqual((proposal['action'], proposal['preview_only']), ('PREPARE_TEST', True))
        self.assertNotIn('next_action', proposal)
        self.assertEqual(call('veto', tool='kanban_block', kind='needs_input')['veto'], [])
        self.assert_refused(call, 'request', **self.params)
        cfg = self.config['local']
        mutations = [
            (cfg['manual_resume']['pause_event'], dict(scheduled_until=1)),
            (cfg['manual_resume']['loop_events'][0], dict(recurrences=1)),
        ]
        for kind, changes in [('owner_admitted', dict(request_id='different admission')), ('worker_result', dict(exit_code=1)),
                              ('unblocked', dict(status='todo', resume_status='ready'))]:
            row = self.conn.execute('SELECT id FROM task_events WHERE task_id=? AND kind=? ORDER BY id LIMIT 1',
                                    (self.source, kind)).fetchone()
            mutations.append((row[0], changes))
        for event, changes in mutations:
            with self.subTest(changes=changes):
                raw = self.conn.execute('SELECT payload FROM task_events WHERE id=?', (event,)).fetchone()[0]
                self.conn.execute('UPDATE task_events SET payload=? WHERE id=?',
                                  (json.dumps(dict(json.loads(raw) if raw else {}, **changes)), event))
                self.assert_refused(call, 'request', **params)
                self.conn.execute('UPDATE task_events SET payload=? WHERE id=?', (raw, event))

        unblocked = mutations[-1][0]
        self.conn.execute("UPDATE task_events SET kind='commented' WHERE id=?", (unblocked,))
        self.assert_refused(call, 'request', **params)
        self.conn.execute("UPDATE task_events SET kind='unblocked' WHERE id=?", (unblocked,))

        original = dict(self.event)
        for change in (dict(cause='authority'), dict(cause='unknown'), dict(cause='defect'),
                       dict(method='not approved'), dict(condition='not approved'),
                       dict(criteria=dict(original['criteria'], start='FAIL'))):
            with self.subTest(change=change):
                self.event = dict(original, **change)
                self.write_checkpoint()
                self.assert_refused(call, 'request', **params)
        self.event = original
        self.write_checkpoint()
        self.assert_refused(call, 'request', **dict(params, history=[str(paths[0])]))
        old = paths[0].read_bytes()
        paths[0].write_text(json.dumps(dict(json.loads(old), evidence='changed after operator review')), encoding='utf-8')
        self.assert_refused(call, 'request', **params)
        paths[0].write_bytes(old)
        self.assertEqual(call('request', **params).get('status'), 'scheduled')

    def assert_local_cycle(self, launcher, proc, call, params, *, before_resolve=None):
        queued = call('request', **params)
        self.assertEqual((queued.get('status'), queued.get('delivery')), ('scheduled', 'QUEUED'), queued)
        self.assertFalse(queued['nudge'])
        _, resolve, _ = self.resolver(queued['target'])
        accepted = resolve('accept')
        self.assertEqual(accepted.get('status'), 'ACCEPTED', accepted)
        self.assert_refused(call, 'park', **params)
        answer = dict(verified=True, answer='Fixture available', evidence='Disposable observation')
        self.assert_refused(resolve, 'resolve', **answer)
        self.assertTrue(call('result')['recorded'])
        for child in (proc, launcher):
            child.stdin.close()
            self.assertEqual(child.wait(timeout=10), 0)
        if before_resolve:
            before_resolve(resolve, answer)
        result = resolve('resolve', **answer)
        self.assertEqual((result.get('status'), result.get('source')), ('ready', self.source), result)

    def test_resume_native_capability_cycle_preserves_recurrence(self):
        previous = self.closed_capability()
        self.claim_source()
        launcher, proc, call, hello = self.start_source()
        self.assertTrue(hello['loaded'], hello)

        def check_resolve_guards(resolve, answer):
            clear = self.holds.read_bytes()
            self.holds.write_text(json.dumps(dict(self.hold_state, holds=['operator'])), encoding='utf-8')
            try:
                self.assertIn('Local hold', self.assert_refused(resolve, 'resolve', **answer)['error'])
            finally:
                self.holds.write_bytes(clear)
            sql = "UPDATE task_events SET kind=? WHERE task_id=? AND run_id=? AND kind=?"
            self.conn.execute(sql, ('blocked_unconfirmed', self.source, previous, 'blocked'))
            self.assertIn('Local source', self.assert_refused(resolve, 'resolve', **answer)['error'])
            self.conn.execute(sql, ('blocked', self.source, previous, 'blocked_unconfirmed'))

        self.assert_local_cycle(launcher, proc, call, self.params, before_resolve=check_resolve_guards)
        task = self.kb.get_task(self.conn, self.source)
        self.assertEqual((task.block_kind, task.block_recurrences), ('capability', 1))

    def test_capability_requires_linked_result_and_both_processes_gone(self):
        launcher, worker = self.launch_historical_worker()

        def record_result():
            self.send(worker, {'keep_alive': True})
            self.assertEqual(worker.stdout.readline().strip(), 'recorded')

        previous = self.enroll_successor(block_kind='capability', before_unblock=record_result)
        self.claim_source()
        _, _, call, hello = self.start_source()
        self.assertFalse(hello['loaded'], hello)
        self.assert_refused(call, 'request', **self.params)  # Result exists; both are still alive.
        worker.stdin.close()
        self.assertEqual(worker.wait(timeout=10), 0)
        self.assert_refused(call, 'request', **self.params)  # Launcher is still alive.
        launcher.stdin.close()
        self.assertEqual(launcher.wait(timeout=10), 0)

        event, raw = self.conn.execute("SELECT id,payload FROM task_events WHERE task_id=? AND run_id=? "
                                       "AND kind='worker_result'", (self.source, previous)).fetchone()
        self.conn.execute("UPDATE task_events SET kind='commented' WHERE id=?", (event,))
        self.assert_refused(call, 'request', **self.params)
        self.conn.execute("UPDATE task_events SET kind='worker_result' WHERE id=?", (event,))
        for drift in (dict(exit_code=1), dict(claim_lock='other lock'), dict(pid=1)):
            with self.subTest(drift=drift):
                self.conn.execute('UPDATE task_events SET payload=? WHERE id=?',
                                  (json.dumps(dict(json.loads(raw), **drift)), event))
                self.assert_refused(call, 'request', **self.params)
        self.conn.execute('UPDATE task_events SET payload=? WHERE id=?', (raw, event))
        self.assertEqual(call('request', **self.params).get('status'), 'scheduled')

    def test_resolve_veto_rechecks_failure_diagnostics_at_native_unblock(self):
        _, params = self.manual_pause_case()
        launcher, proc, call, _ = self.start_source(admitted=True)
        request = call('request', **params)
        self.assertEqual(request.get('status'), 'scheduled', request)
        _, resolve, _ = self.resolver(request['target'])
        self.assertEqual(resolve('accept').get('status'), 'ACCEPTED')
        self.assert_refused(call, 'park', **params)
        self.assertTrue(call('result')['recorded'])
        for child in (proc, launcher):
            child.stdin.close()
            self.assertEqual(child.wait(timeout=10), 0)

        # The competing update happens after the answer is committed. Native
        # unblock must leave every row unchanged from that point onward.
        release = NativeBoard.release
        observed = []

        def racing_release(board, receipt, *, authorize):
            self.conn.execute('UPDATE tasks SET consecutive_failures=3,last_failure_error=? WHERE id=?',
                              ('late fixture failure', self.source))
            before = self.snapshot()
            try:
                return release(board, receipt, authorize=authorize)
            except Refused:
                self.assertEqual(self.snapshot(), before)
                observed.append(receipt.comment_id)
                raise

        answer = dict(verified=True, answer='Fixture available', evidence='Disposable observation')
        with patch.object(NativeBoard, 'release', racing_release):
            result = resolve('resolve', **answer)
        self.assertIn('error', result)
        self.assertEqual(len(observed), 1)
        task = self.kb.get_task(self.conn, self.source)
        self.assertEqual((task.status, task.block_kind, task.block_recurrences,
                          task.consecutive_failures, task.last_failure_error),
                         ('scheduled', 'capability', 4, 3, 'late fixture failure'))
        self.assert_refused(resolve, 'resolve', **answer)
        self.conn.execute('UPDATE tasks SET consecutive_failures=0,last_failure_error=NULL WHERE id=?', (self.source,))
        result = resolve('resolve', **answer)
        self.assertEqual((result.get('status'), result.get('answer')), ('ready', observed[0]), result)

    def test_capability_marker_without_exact_native_resume_fails_closed(self):
        self.closed_capability()
        self.claim_source()
        _, _, call, hello = self.start_source()
        self.assertTrue(hello['loaded'], hello)
        unblocked = self.conn.execute("SELECT id FROM task_events WHERE task_id=? AND kind='unblocked'", (self.source,)).fetchone()[0]
        self.conn.execute('UPDATE task_events SET kind=? WHERE id=?', ('promoted', unblocked))
        self.assert_refused(call, 'request', **self.params)
        self.conn.execute('UPDATE task_events SET kind=? WHERE id=?', ('unblocked', unblocked))
        self.conn.execute("UPDATE task_events SET payload=? WHERE id=?", ('{"status":"todo","resume_status":"ready"}', unblocked))
        self.assert_refused(call, 'request', **self.params)
        self.conn.execute('UPDATE task_events SET payload=NULL WHERE id=?', (unblocked,))
        self.conn.execute("UPDATE tasks SET block_recurrences=2 WHERE id=?", (self.source,))
        self.assert_refused(call, 'request', **self.params)
        self.conn.execute("UPDATE tasks SET block_recurrences=1 WHERE id=?", (self.source,))
        self.kb._append_event(self.conn, self.source, 'blocked', {'kind': 'needs_input'}, run_id=self.run)
        self.assert_refused(call, 'request', **self.params)

    def test_native_needs_input_is_not_historical_capability(self):
        self.enroll_successor(block_kind='needs_input')
        self.claim_source()
        _, _, call, hello = self.start_source()
        self.assertFalse(hello['loaded'], hello)
        self.assert_refused(call, 'request', **self.params)

    def test_exact_run_does_not_adopt_a_historical_capability(self):
        self.closed_capability()
        self.claim_source()
        for data in (self.config['local'], self.hold_state):
            del data['after_run']
            data['run'] = self.run
        self.holds.write_text(json.dumps(self.hold_state), encoding='utf-8')
        _, _, call, _ = self.start_source()
        self.assert_refused(call, 'request', **self.params)

    def test_reclaim_with_surviving_launcher_refuses_request(self):
        history = self.file.with_name('previous.json')
        history.write_bytes(self.file.read_bytes())
        old = self.start_process('import sys; sys.stdin.read()')
        self.set_worker_pid(self.conn, self.source, old.pid, run_id=self.run,
                            claim_lock=self.source_context['claim_lock'])
        self.assertTrue(self.kb.reclaim_task(self.conn, self.source, reason='fixture history',
                                             signal_fn=lambda *args: None))
        self.assertIsNone(old.poll())
        self.config['local']['after_run'] = self.config['local'].pop('run')
        self.hold_state['after_run'] = self.hold_state.pop('run')
        self.holds.write_text(json.dumps(self.hold_state), encoding='utf-8')
        self.claim_source()
        _, _, call, _ = self.start_source()
        self.assertIsNone(old.poll())
        self.assert_refused(call, 'request', **dict(self.params, history=[str(history)]))

    def test_repeat_fixture_escalation_cycle(self):
        previous, _, params = self.repeat_fixture()
        launcher, proc, call, _ = self.start_source()
        preview = call('preview', **params)
        self.assertEqual((preview.get('action'), preview.get('preview_only')), ('ESCALATE', False), preview)

        def check_history_drift(resolve, answer):
            sql = "UPDATE task_events SET kind=? WHERE task_id=? AND run_id=? AND kind=?"
            self.conn.execute(sql, ('unknown_outcome', self.source, previous, 'reclaimed'))
            # Enrollment rejects the altered reclaim before route validation.
            self.assertIn('Request is outside the enrolled QA wait',
                          self.assert_refused(resolve, 'resolve', **answer)['error'])
            self.conn.execute(sql, ('reclaimed', self.source, previous, 'unknown_outcome'))

        self.assert_local_cycle(launcher, proc, call, params, before_resolve=check_history_drift)

    def test_repeat_fixture_escalation_after_native_resume(self):
        _, _, params = self.repeat_fixture(block_kind='capability')
        launcher, proc, call, _ = self.start_source()
        self.assertEqual(call('preview', **params).get('action'), 'ESCALATE')
        self.assert_local_cycle(launcher, proc, call, params)

    def test_escalation_rejects_other_causes_and_scope_drift(self):
        _, history, params = self.repeat_fixture()
        prior = json.loads(history.read_bytes())
        current = self.event
        _, _, call, _ = self.start_source()
        for cause in ('authority', 'unknown', 'defect', 'environment'):
            with self.subTest(cause=cause):
                self.event = dict(current, cause=cause)
                self.write_checkpoint()
                history.write_text(json.dumps(dict(prior, cause=cause)), encoding='utf-8')
                self.assert_refused(call, 'request', **params)
        self.event = current
        self.write_checkpoint()
        for changes in (dict(identity=dict(prior['identity'], run=str(self.review_run))),
                        dict(criteria=dict(prior['criteria'], start='FAIL')),
                        dict(cause='defect')):
            with self.subTest(changes=changes):
                history.write_text(json.dumps(dict(prior, **changes)), encoding='utf-8')
                self.assert_refused(call, 'request', **params)
        # Change both checkpoints so routing still selects ESCALATE, not the
        # already-supported initial PREPARE_TEST route for a different history.
        self.event = dict(current, condition='different trigger')
        self.write_checkpoint()
        history.write_text(json.dumps(dict(prior, condition=self.event['condition'])), encoding='utf-8')
        self.assertEqual(call('preview', **params).get('action'), 'ESCALATE')
        self.assert_refused(call, 'request', **params)
        self.event = current
        self.write_checkpoint()
        history.write_text(json.dumps(prior), encoding='utf-8')
        self.assertEqual(call('request', **params).get('status'), 'scheduled')

    def test_successor_rejects_legacy_dispatcher_before_board_access(self):
        from integrations.hermes.coordination.runtime import Refused
        with self.assertRaisesRegex(Refused, 'after_run requires the reviewed Hermes 1.1.2'):
            local.LocalPolicy({'local': {'after_run': 42}}, None, None,
                              release=('1.1.1', '4f19896848cf7d09d934ec99c12f1c2e6c7de6ec'))

    def test_successor_is_task_local_and_holds_remain_bound_after_park(self):
        previous = self.enroll_successor()
        controller, binding = self.prior_controller()
        self.approve(self.workspace, controller=controller)
        self.config['local']['review']['controller'] = binding
        other = self.kb.create_task(self.conn, title='Unrelated running task', assignee='qa_engineer')
        other_run = self.claim(other, 'qa_engineer')['run_id']
        self.claim_source()
        self.assertLess(previous, other_run)
        self.assertLess(other_run, self.run)
        launcher, proc, call, hello = self.start_source()
        initial_enrollment = self.enrollment.read_bytes()
        self.assertTrue(hello['loaded'], hello)
        foreign = dict(HERMES_KANBAN_TASK=other, HERMES_KANBAN_RUN_ID=str(other_run))
        self.assertEqual(call('veto', tool='kanban_block', kind='capability', env=foreign)['veto'], [])
        self.assertEqual(call('veto', tool='kanban_block', kind='capability')['veto'][0]['action'], 'block')
        result = call('request', **self.params)
        self.assertEqual(result.get('status'), 'scheduled', result)
        self.assertEqual(call('veto', tool='kanban_schedule', task_id=other)['veto'], [])
        self.assertEqual(call('veto', tool='kanban_schedule')['veto'][0]['action'], 'block')
        target = result['target']
        entry, resolve, _ = self.resolver(target)
        self.assertTrue(entry.check_fn())
        with patch.dict(os.environ, HERMES_KANBAN_TASK=self.epic):
            self.assertFalse(entry.check_fn())
            self.assert_refused(resolve, 'accept')
        with patch.dict(os.environ, HERMES_KANBAN_CLAIM_LOCK='wrong claim'):
            self.assertFalse(entry.check_fn())
            self.assert_refused(resolve, 'accept')
        stale_hold = dict(self.hold_state, after_run=other_run)
        self.holds.write_text(json.dumps(stale_hold), encoding='utf-8')
        self.assertIn('Local hold', self.assert_refused(resolve, 'accept')['error'])
        self.holds.write_text(json.dumps(self.hold_state), encoding='utf-8')
        self.assertEqual(resolve('accept').get('status'), 'ACCEPTED')
        self.assert_refused(call, 'park', **self.params)
        self.assertTrue(call('result')['recorded'])
        for child in (proc, launcher):
            child.stdin.close()
            self.assertEqual(child.wait(timeout=10), 0)
        self.assertIsNone(self.kb.get_task(self.conn, self.source).current_run_id)
        self.assertTrue(entry.check_fn(), 'resolver must derive the same run after park cleared current_run_id')
        self.holds.write_text(json.dumps(stale_hold), encoding='utf-8')
        answer = dict(verified=True, answer='fixture verified', evidence='fixture-only observation')
        self.assertIn('Local hold', self.assert_refused(resolve, 'resolve', **answer)['error'])
        self.holds.write_text(json.dumps(self.hold_state), encoding='utf-8')
        self.assertEqual(resolve('resolve', **answer).get('status'), 'ready')
        self.assertEqual(self.enrollment.read_bytes(), initial_enrollment)
        self.claim_source()
        self.assertFalse(entry.check_fn())
        self.assert_refused(resolve, 'resolve', **answer)

    def test_successor_cannot_skip_first_run_even_if_it_never_loaded(self):
        self.enroll_successor()
        self.claim_source()
        missed = self.run
        self.finish_source_run()
        self.claim_source()
        self.assertGreater(self.run, missed)
        _, _, call, hello = self.start_source()
        self.assertFalse(hello['loaded'], hello)
        self.assert_refused(call, 'request', **self.params)
        self.assertEqual(call('veto', tool='kanban_block', kind='capability')['veto'], [])
        # A missing run row cannot let the next generation take over while the
        # independent canonical claim event still witnesses the missed attempt.
        self.conn.execute('DELETE FROM task_runs WHERE id=?', (missed,))
        self.assert_refused(call, 'request', **self.params)

    def test_successor_fails_closed_on_history_or_enrollment_drift(self):
        previous = self.enroll_successor()
        self.claim_source()
        _, _, call, hello = self.start_source()
        self.assertTrue(hello['loaded'], hello)
        claim_event = self.conn.execute("SELECT id, payload FROM task_events WHERE task_id=? AND run_id=? AND kind='claimed'",
                                       (self.source, self.run)).fetchone()
        update_event = 'UPDATE task_events SET payload=? WHERE id=?'
        self.conn.execute(update_event, (json.dumps(dict(json.loads(claim_event[1]), source_status='review')), claim_event[0]))
        self.assert_refused(call, 'request', **self.params)
        self.conn.execute(update_event, (claim_event[1], claim_event[0]))
        self.conn.execute('UPDATE task_runs SET ended_at=NULL WHERE id=?', (previous,))
        self.assert_refused(call, 'request', **self.params)
        self.conn.execute('UPDATE task_runs SET ended_at=started_at WHERE id=?', (previous,))
        initial = self.enrollment.read_bytes()
        altered = json.loads(initial)
        altered['local']['run'] = self.run  # Cannot switch selector at runtime or supply both.
        self.enrollment.write_text(json.dumps(altered), encoding='utf-8')
        self.assertIn('enrollment changed', self.assert_refused(call, 'request', **self.params)['error'])
        self.enrollment.write_bytes(initial)
        self.assertEqual(call('request', **self.params).get('status'), 'scheduled')
        self.enrollment.write_text(json.dumps(altered), encoding='utf-8')
        self.assertEqual(call('veto', tool='kanban_schedule')['veto'][0]['action'], 'block')

    def test_successor_rejects_ambiguous_or_foreign_anchor_at_startup(self):
        self.enroll_successor()
        self.claim_source()
        base = self.config['local']
        for selector in (dict(run=self.run), dict(after_run=self.review_run), dict(after_run=0)):
            with self.subTest(selector=selector):
                config = dict(self.config, local=dict(base, **selector))
                _, _, call, hello = self.start_source(config)
                self.assertFalse(hello['loaded'], hello)
                self.assert_refused(call, 'request', **self.params)

    def test_stock_loader_cycle(self):
        launcher, proc, call, hello = self.start_source()
        self.assertTrue(hello['loaded'], hello)
        self.assertTrue(hello['nudge'], hello)
        self.assertIn('request', hello['actions'])
        self.assertNotIn('park', hello['actions'])
        preview = call('preview', **self.params)
        self.assertIs(preview.get('preview_only'), False, preview)
        self.assertEqual(call('veto', tool='kanban_schedule')['veto'], [])
        self.assert_refused(call, 'request', checkpoint=str(self.file))
        result = call('request', **self.params)
        self.assertEqual((result.get('status'), result.get('delivery')), ('scheduled', 'QUEUED'), result)
        self.assertIs(type(result['event']), int)
        self.assertFalse(result['nudge'])
        target = result['target']
        self.assertNotEqual(target, self.epic)
        self.assert_refused(call, 'request', **self.params)
        self.assertEqual(call('veto', tool='kanban_schedule')['veto'][0]['action'], 'block')
        self.assertEqual(call('veto', tool='kanban_block', task_id=self.epic, kind='capability')['veto'], [])
        self.assertEqual(call('veto', tool='kanban_unblock', task_id=self.source)['veto'], [])
        for drift in (dict(HERMES_KANBAN_RUN_ID=str(self.run + 1)), dict(HERMES_KANBAN_TASK=self.epic),
                      dict(HERMES_KANBAN_CLAIM_LOCK='stale'), dict(HERMES_KANBAN_BOARD='other'),
                      dict(HERMES_KANBAN_GOAL_MODE='1'), dict(HERMES_DELEGATED_CHILD_CONTEXT='1')):
            self.assertEqual(call('veto', tool='kanban_block', kind='capability', env=drift)['veto'], [], drift)
        self.assert_refused(call, 'park', **self.params)
        _, resolve, veto = self.resolver(target)
        self.assertEqual(veto('kanban_block', kind='capability'), [])
        self.assert_refused(resolve, 'request', **self.params)
        with patch.dict(os.environ, HERMES_KANBAN_WORKSPACE=str(self.workspace)):
            self.assert_refused(resolve, 'accept')
        self.conn.execute('INSERT INTO task_links(parent_id,child_id) VALUES (?,?)', (self.source, target))
        self.assert_refused(resolve, 'accept')
        self.conn.execute('DELETE FROM task_links WHERE parent_id=? AND child_id=?', (self.source, target))
        clear = self.holds.read_text(encoding='utf-8')
        self.holds.write_text(json.dumps(dict(self.hold_state, holds=['operator'])), encoding='utf-8')
        self.assert_refused(resolve, 'accept')
        self.holds.write_text(clear, encoding='utf-8')
        before = self.snapshot()
        accepted = resolve('accept')
        self.assertEqual(accepted.get('status'), 'ACCEPTED', accepted)
        self.assertEqual(resolve('accept'), accepted)
        after = self.snapshot()
        for name in ('tasks', 'task_runs', 'task_links', 'task_comments'):
            self.assertEqual(before[name], after[name])
        self.assertEqual(len(after['task_events']), len(before['task_events']) + 1)
        answer = dict(verified=True, answer='fixture verified', evidence='fixture-only observation')
        self.assert_refused(resolve, 'resolve', **answer)
        self.assertTrue(call('result')['recorded'])
        self.assert_refused(resolve, 'resolve', **answer)
        proc.stdin.close()
        self.assertEqual(proc.wait(timeout=10), 0)
        self.assert_refused(resolve, 'resolve', **answer)
        launcher.stdin.close()
        self.assertEqual(launcher.wait(timeout=10), 0)
        self.assert_refused(resolve, 'resolve', **dict(answer, verified=False))
        self.holds.unlink()
        self.assert_refused(resolve, 'resolve', **answer)
        self.holds.write_text(clear, encoding='utf-8')
        final = resolve('resolve', **answer)
        self.assertEqual(final.get('status'), 'ready', final)
        self.assertEqual(final.get('source'), self.source)
        self.assert_refused(resolve, 'resolve', **answer)
        self.assertEqual(self.kb.get_task(self.conn, self.epic).status, 'todo')
        self.assertNotEqual(self.claim(self.source, 'qa_engineer')['run_id'], self.run)

    def test_local_review_pin_holds_and_live_registries_deny_without_writes(self):
        _, _, call, _ = self.start_source()
        check = lambda: self.assert_refused(call, 'request', **self.params)
        for field, value in (('project', 'other-project'), ('board', 'other-board'), ('run', str(self.run + 1)),
                             ('task', self.epic), ('commit', '1' * len(self.pair['commit']))):
            with self.subTest(identity=field):
                original_id = self.event['identity'][field]
                self.event['identity'][field] = value
                self.write_checkpoint()
                check()
                self.event['identity'][field] = original_id
        self.event['condition'] = 'different condition'
        self.write_checkpoint()
        check()
        self.event['condition'] = self.config['local']['condition']
        self.write_checkpoint()
        capfile = self.root / '.seap/seap.toml'
        cap = capfile.read_text(encoding='utf-8')
        capfile.write_text(cap.replace('max_parallel_tasks = 10', 'max_parallel_tasks = 2'), encoding='utf-8')
        # Keep the lower claim limit through successful request delivery below.
        candidate_cfg = self.workspace / '.seap/seap.toml'
        candidate_settings = candidate_cfg.read_text(encoding='utf-8')
        candidate_cfg.write_text(candidate_settings.replace('timeout_seconds = 3600', 'timeout_seconds = 1800'),
                                 encoding='utf-8')
        check()
        candidate_cfg.write_text(candidate_settings, encoding='utf-8')
        original = self.plan.read_text(encoding='utf-8')
        self.plan.write_text(original.replace('"exhaust"', '"other"'), encoding='utf-8')
        check()
        self.plan.write_text(original, encoding='utf-8')
        for metadata in ({}, dict(self.review_metadata, verdict='REQUEST_CHANGES'), dict(self.review_metadata, tree='stale')):
            self.conn.execute('UPDATE task_runs SET metadata=? WHERE task_id=?', (json.dumps(metadata), self.review))
            check()
        self.conn.execute('UPDATE task_runs SET metadata=? WHERE task_id=?', (json.dumps(self.review_metadata), self.review))
        self.conn.execute('DELETE FROM task_links WHERE parent_id=? AND child_id=?', (self.review, self.source))
        check()
        self.conn.execute('INSERT INTO task_links(parent_id,child_id) VALUES (?,?)', (self.review, self.source))
        for path in (self.local_db, self.shared_db):
            displaced = path.with_suffix('.saved')
            path.rename(displaced)
            check()
            self.assertFalse(path.exists())
            displaced.rename(path)
        flow.reserve(self.local_db, 'writer', ['qa'], ['tracked.txt'], [], 3)
        check()
        flow.release(self.local_db, 'writer')
        with closing(sqlite3.connect(self.shared_db)) as reg, reg:
            reg.execute('INSERT INTO slots VALUES (?,?)', ('editor', 'other-run'))
        check()
        with closing(sqlite3.connect(self.shared_db)) as reg, reg:
            reg.execute('DELETE FROM slots')
        resource_queue.request(self.shared_db, 'test-1', 'other', 'editor', str(self.workspace), apply=True)
        check()
        resource_queue.request(self.shared_db, 'test-1', 'other', 'editor', str(self.workspace), apply=True, cancel=True)
        self.assertEqual(call('request', **self.params).get('status'), 'scheduled')
        self.enrollment.unlink()
        check()
        for tool in ('kanban_schedule', 'kanban_block'):
            self.assertEqual(call('veto', tool=tool)['veto'][0]['action'], 'block')
            self.assertEqual(call('veto', tool=tool, task_id=self.epic)['veto'], [])
            self.assertEqual(call('veto', tool=tool, env=dict(HERMES_KANBAN_CLAIM_LOCK='stale'))['veto'], [])

    def test_distinct_candidate_needs_both_clean_pinned_pairs(self):
        candidate = self.root / 'candidate'
        fixture.git(self.root, 'clone', '-q', str(self.workspace), str(candidate))
        _, candidate_shared = self.setup_registry(candidate, self.pair['commit'])
        (self.workspace / 'tracked.txt').write_text('evidence runner\n', encoding='utf-8')
        runner = fixture.commit(self.workspace)
        self.config['local'].update(assigned=dict(path=str(self.workspace), **runner),
                                    candidate=dict(path=str(candidate), **self.pair), evidence_only=True)
        self.approve(candidate)
        evidence = self.workspace / 'reports'
        evidence.mkdir()
        self.config['local']['evidence_root'] = str(evidence)
        _, _, call, _ = self.start_source()
        for tool in ('write_file', 'patch'):
            for path in ('reports/test.py', str(candidate / 'test.py'), str(self.workspace / 'test.py'),
                         str(evidence / '..' / 'test.py')):
                self.assertEqual(call('veto', tool=tool, path=path)['veto'][0]['action'], 'block')
            self.assertEqual(call('veto', tool=tool, path=str(evidence / 'test.py'))['veto'], [])
        self.assertTrue(call('veto', tool='patch', patch='*** Begin Patch')['veto'])
        saved = evidence.rename(self.workspace / 'saved-reports')
        try:
            for tool in ('write_file', 'patch'):
                for path in (str(candidate / 'outside'), str(evidence / 'lost')):
                    self.assertTrue(call('veto', tool=tool, path=path)['veto'])
                foreign = {'HERMES_KANBAN_TASK': self.epic}
                self.assertEqual(call('veto', tool=tool, path='relative', env=foreign)['veto'], [])
        finally:
            saved.rename(evidence)
        self.assertEqual(call('veto', tool='write_file', path=str(evidence / 'test.py'))['veto'], [])
        for root in (self.workspace, candidate):
            untracked = root / 'untracked'
            untracked.touch()
            self.assert_refused(call, 'request', **self.params)
            untracked.unlink()
        with closing(sqlite3.connect(candidate_shared)) as reg, reg:
            reg.execute('INSERT INTO active_claims VALUES (?,?,?,?)', ('other-run', 'writer', '[]', 3))
        self.assert_refused(call, 'request', **self.params)
        with closing(sqlite3.connect(candidate_shared)) as reg, reg:
            reg.execute('DELETE FROM active_claims')
        request = call('request', **self.params)
        self.assertEqual(request.get('status'), 'scheduled', request)
        _, resolve, _ = self.resolver(request['target'])
        (candidate / 'tracked.txt').write_text('changed clean pair\n', encoding='utf-8')
        fixture.commit(candidate)
        self.assert_refused(call, 'request', **self.params)
        self.assertIn('Trusted policy denied acceptance', self.assert_refused(resolve, 'accept')['error'])

    def test_no_local_opt_in_is_preview_only_in_stock_loader(self):
        _, _, call, hello = self.start_source(dict(self.config, mode='worker'))
        self.assertEqual(hello['actions'], ['preview'])
        self.assertIs(call('preview', **self.params).get('preview_only'), True)
        self.assert_refused(call, 'request', **self.params)
        self.assertEqual(call('veto', tool='kanban_block', kind='capability')['veto'], [])

    def test_prior_controller_approval_requires_opt_in(self):
        controller, binding = self.prior_controller()
        current_pin = self.review_metadata['pin']
        self.approve(self.workspace, controller=controller)
        self.assertNotEqual(self.review_metadata['pin'], current_pin)
        _, _, call, _ = self.start_source()
        refused = self.assert_refused(call, 'request', **self.params)
        self.assertIn('Approved verification plan changed', refused['error'])
        self.config['local']['review']['controller'] = binding
        _, _, call, _ = self.start_source()
        result = call('request', **self.params)
        self.assertEqual(result.get('status'), 'scheduled', result)
        _, accept, _ = self.resolver(result['target'])
        result = accept('accept')
        self.assertEqual(result.get('status'), 'ACCEPTED', result)

    def test_prior_controller_refuses_drift_without_board_writes(self):
        controller, binding = self.prior_controller()
        self.approve(self.workspace, controller=controller)
        self.config['local']['review']['controller'] = binding
        _, _, call, _ = self.start_source()
        check = lambda: self.assert_refused(call, 'request', **self.params)

        module = controller / 'pipeline/__init__.py'
        source = module.read_bytes()
        marker = self.lab / 'unexpected-import'
        module.write_text(f'from pathlib import Path\nPath({str(marker)!r}).touch()\n', encoding='utf-8')
        self.assertIn('distribution changed', check()['error'])
        self.assertFalse(marker.exists(), 'Unverified package was imported')
        module.write_bytes(source)

        bytecode = controller / 'pipeline/config.pyc'
        bytecode.touch()
        self.assertIn('source-only', check()['error'])
        bytecode.unlink()

        original_plan = self.plan.read_text(encoding='utf-8')
        self.plan.write_text(original_plan.replace('"engine": "test"', '"engine": "changed"'), encoding='utf-8')
        self.assertIn('Approved verification plan changed', check()['error'])
        self.plan.write_text(original_plan, encoding='utf-8')

        settings = self.workspace / '.seap/seap.toml'
        original_settings = settings.read_text(encoding='utf-8')
        settings.write_text(original_settings.replace('timeout_seconds = 3600', 'timeout_seconds = 1800'), encoding='utf-8')
        self.assertIn('Approved verification plan changed', check()['error'])
        settings.write_text(original_settings, encoding='utf-8')

        (self.workspace / 'untracked.txt').touch()
        self.assertIn('did not return a pin', check()['error'])
        (self.workspace / 'untracked.txt').unlink()
        result = call('request', **self.params)
        self.assertEqual(result.get('status'), 'scheduled', result)

    def test_prior_controller_cli_ignores_foreign_import_path_and_times_out(self):
        controller, binding = self.prior_controller()
        self.approve(self.workspace, controller=controller)
        foreign = self.lab / 'foreign'
        foreign.mkdir()
        marker = self.lab / 'unexpected-sitecustomize'
        (foreign / 'sitecustomize.py').write_text(f'from pathlib import Path\nPath({str(marker)!r}).touch()\n',
                                                 encoding='utf-8')
        with patch.dict(os.environ, PYTHONPATH=str(foreign)):
            pin = local.controller_pin(controller, binding['distribution'], self.workspace, self.plan)
        self.assertEqual(pin, self.review_metadata['pin'])
        self.assertFalse(marker.exists())

        (controller / 'pipeline/__main__.py').write_text('import time\ntime.sleep(60)\n', encoding='utf-8')
        with patch.object(config, 'ROOT', controller):
            pinned_slow_distribution = config.distribution()
        with patch.object(local, 'PIN_TIMEOUT', 0.3), self.assertRaisesRegex(ValueError, 'pin timed out'):
            local.controller_pin(controller, pinned_slow_distribution, self.workspace, self.plan)
