"""Disposable native board and real worker processes, no dispatcher or model calls."""
from contextlib import closing
from dataclasses import replace
import importlib.util
import json
import os
from pathlib import Path
from queue import Queue
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from threading import Thread
import unittest
from unittest.mock import patch

from integrations.hermes.coordination.native import Refused
from integrations.hermes.coordination.runtime import Checkout, PolicyDecision, Session, Worker
from pipeline.config import ROOT, distribution


def git(checkout, *args):
    return subprocess.check_output(['git', '-C', str(checkout), *args], text=True).strip()


def commit(checkout):
    git(checkout, 'add', '--all')
    git(checkout, '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', '-c', 'commit.gpgsign=false',
        'commit', '-q', '-m', 'fixture')
    return dict(commit=git(checkout, 'rev-parse', 'HEAD'), tree=git(checkout, 'rev-parse', 'HEAD^{tree}'))


def register(plugin, authority=None):
    spec = importlib.util.spec_from_file_location('fixture_plugin', Path(plugin) / '__init__.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    class Context:
        veto = None

        def register_hook(self, name, fn):
            assert name == 'pre_tool_call'
            self.veto = fn

        def register_tool(self, **kw):
            assert kw['check_fn']()
            self.schema = kw['schema']
            self.call = lambda action, **args: json.loads(kw['handler'](dict(args, action=action)))

    ctx = Context()
    if authority is not None:
        ctx.seap_transition_authority = authority
    module.register(ctx)
    return ctx


def bind_event(conn, context):
    from hermes_cli import kanban_db as kb
    from hermes_cli.kanban_db_dispatch import _process_fingerprint
    with kb.write_txn(conn):
        kb._append_event(conn, context['task_id'], 'worker_bound',
                         {'claim_lock': context['claim_lock'], 'pid': os.getpid(),
                          'started_at': _process_fingerprint(os.getpid())}, run_id=context['run_id'])


class FixturePolicy:
    """Synthetic independently supplied pins and permissions; not a live policy."""
    def __init__(self, expected):
        self.expected = expected
        self.assigned = Checkout(**expected['assigned'])
        self.candidate = Checkout(**expected['candidate'])
        self.evidence_only = False
        self.allowed = self.holds_clear = self.resources_clear = True
        self.calls = []
        self.overrides = []

    def __call__(self, ctx):
        # Test-only competing writer probe: all authorization, including the
        # native park/release vetoes, must run with the board write lock held.
        with closing(sqlite3.connect(self.expected['db'], timeout=0)) as other:
            try:
                other.execute('BEGIN IMMEDIATE')
            except sqlite3.OperationalError as exc:
                assert exc.sqlite_errorcode == sqlite3.SQLITE_BUSY, str(exc)
            else:
                raise AssertionError('policy ran without the board write lock')
        self.calls.append(ctx.action)
        req = json.loads(ctx.request_json)
        exact = (ctx.board.board == 'test' and ctx.board.instance == 'fixture'
                 and ctx.identity.task == self.expected['task_id'] and ctx.identity.run == str(self.expected['run_id'])
                 and ctx.assignment.workspace == self.expected['assigned']['path']
                 and ctx.assignment.owner == 'qa_engineer' and ctx.identity.remaining_check == 'exhaust'
                 and req['resolver'] == 'orchestrator' and req['condition'] == 'trigger verified'
                 and ctx.worker.profile == ('qa_engineer' if ctx.action in ('request', 'park') else 'orchestrator'))
        if ctx.action == 'resolve':
            exact = exact and ctx.park is not None and ctx.answer == 'method confirmed' and ctx.evidence == 'check 1'
        decision = PolicyDecision(bool(exact and self.allowed), self.holds_clear, self.resources_clear,
                                self.assigned, self.candidate, self.evidence_only)
        return self.overrides.pop(0) if self.overrides else decision


def source_worker():
    """Small actual bound interpreter; park via the plugin and publish a native result before exit."""
    from agent.kanban_stop import build_kanban_stop_nudge
    from gateway.session_kanban import _record_worker_result
    from hermes_cli.kanban_db_connect import connect_closing

    spec = json.loads(sys.stdin.readline())
    context = spec['context']
    with connect_closing(Path(context['db'])) as conn:
        bind_event(conn, context)
    policy = FixturePolicy(spec['expected'])
    plugin = register(spec['plugin'], policy)
    print(json.dumps({'pid': os.getpid(), 'nudge': bool(build_kanban_stop_nudge())}), flush=True)
    for line in sys.stdin:
        cmd = json.loads(line)
        if cmd['action'] == 'result':
            _record_worker_result(context, 0, 'scheduled')
            result = {'recorded': True}
        else:
            policy.resources_clear = cmd.get('resources_clear', True)
            result = plugin.call(cmd['action'], **cmd.get('args', {}))
        print(json.dumps(dict(result, nudge=bool(build_kanban_stop_nudge()), policy_calls=policy.calls)), flush=True)


@unittest.skipUnless(os.getenv('SEAP_TEST_HERMES_ROOT'), 'opt in to native Hermes')
class FlowTest(unittest.TestCase):
    def setUp(self):
        self.lab = Path(self.enterContext(tempfile.TemporaryDirectory(dir=os.environ['SEAP_TEST_SCRATCH'])))
        env = {k: v for k, v in os.environ.items() if not k.startswith(('HERMES_', 'GIT_'))}
        env['HERMES_HOME'] = str(self.lab / 'host')
        self.enterContext(patch.dict(os.environ, env, clear=True))
        from hermes_cli import kanban_db as kb
        from hermes_cli.kanban_db_connect import connect
        from hermes_cli.kanban_db_dispatch import _set_worker_pid
        self.kb, self.set_worker_pid = kb, _set_worker_pid
        self.path = self.lab / 'test.db'
        self.conn = self.enterContext(closing(connect(self.path)))
        self.root = self.lab / 'demo'
        self.workspace = self.root / 'checkout'
        self.workspace.mkdir(parents=True)
        (self.root / '.seap').mkdir()
        (self.root / '.seap/seap.toml').write_text('[workspace]\nmax_parallel_tasks=10\n')
        self.plugin = self.lab / 'plugin'
        shutil.copytree(ROOT / 'integrations/hermes/seap-flow', self.plugin)
        self.config = dict(project=str(self.root), board='test', database=str(self.path),
                           hermes=os.environ['SEAP_TEST_HERMES_ROOT'], instance='fixture', capacity=10,
                           router=str(ROOT), distribution=distribution(), mode='worker',
                           file_id=[self.path.stat().st_dev, self.path.stat().st_ino],
                           roles=['qa_engineer', 'orchestrator'])
        git(self.workspace, 'init', '-q')
        (self.workspace / '.gitignore').write_text('/evidence/\n')
        (self.workspace / 'tracked.txt').write_text('frozen\n')
        self.pair = commit(self.workspace)
        self.review = kb.create_task(self.conn, title='[gate:review] candidate', assignee='reviewer')
        r = kb.claim_task(self.conn, self.review, claimer='review')
        kb.complete_task(self.conn, self.review, expected_run_id=r.current_run_id, summary='approved',
                         metadata=dict(self.pair, verdict='APPROVE', workspace=str(self.workspace)), fire_lifecycle_hook=False)
        self.source = kb.create_task(self.conn, title='[gate:qa] verify', assignee='qa_engineer',
            workspace_kind='dir', workspace_path=str(self.workspace), parents=[self.review])
        self.epic = kb.create_task(self.conn, title='dependent epic', assignee='orchestrator', parents=[self.source])
        self.source_context = self.claim(self.source, 'qa_engineer')
        self.run = self.source_context['run_id']
        self.event = dict(identity=dict(self.pair, task=self.source, board='test', project='demo',
                          workspace=str(self.workspace), run=str(self.run), remaining_check='exhaust', epic=self.epic),
                          cause='fixture', criteria={'start': 'PASS', 'exhaust': 'BLOCKED'}, mode='AGENT_DRIVEN',
                          missing=['trigger'], evidence='report', condition='trigger verified', method='runtime')
        self.file = self.workspace / 'evidence/current.json'
        self.file.parent.mkdir()
        self.write_checkpoint()
        self.params = dict(checkpoint=str(self.file), resources_released=True)
        self.expected = dict(self.source_context, assigned=dict(path=str(self.workspace), **self.pair),
                             candidate=dict(path=str(self.workspace), **self.pair))
        self.policy = FixturePolicy(self.expected)

    def write_checkpoint(self):
        self.file.write_text(json.dumps(self.event), encoding='utf-8')

    def claim(self, task, role):
        acquired = self.kb.claim_task(self.conn, task, expect_assignee=role)
        self.assertIsNotNone(acquired)
        return dict(db=str(self.path), task_id=task, profile=role,
                    claim_lock=acquired.claim_lock, run_id=acquired.current_run_id)

    def env(self, context):
        return dict(HERMES_SESSION_SOURCE='kanban', HERMES_PROFILE=context['profile'], HERMES_KANBAN_DB=str(self.path),
                    HERMES_KANBAN_WORKSPACE=str(self.workspace), HERMES_KANBAN_CLAIM_LOCK=context['claim_lock'],
                    HERMES_KANBAN_BOARD='test', HERMES_KANBAN_TASK=context['task_id'],
                    HERMES_KANBAN_RUN_ID=str(context['run_id']))

    def enroll(self, context):
        (self.plugin / 'enrollment.json').write_text(json.dumps(dict(self.config, profile=context['profile'])))

    def bind(self, context, *, authority=True):
        self.set_worker_pid(self.conn, context['task_id'], os.getpid(), run_id=context['run_id'], claim_lock=context['claim_lock'])
        bind_event(self.conn, context)
        os.environ.update(self.env(context))
        self.enroll(context)
        return register(self.plugin, self.policy if authority else None)

    def snapshot(self):
        return {name: self.conn.execute(f'SELECT * FROM {name}').fetchall()
                for name in ('tasks', 'task_runs', 'task_events', 'task_comments', 'task_links')}

    def assert_refused(self, call, action, **args):
        before = self.snapshot()
        result = call(action, **args)
        self.assertIn('error', result)
        self.assertEqual(before, self.snapshot())
        return result

    def start_process(self, script, *, env=None):
        proc = subprocess.Popen([sys.executable, '-B', '-c', script], cwd=ROOT, env=env, text=True, encoding='utf-8',
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self.addCleanup(self.stop_process, proc)
        return proc

    @staticmethod
    def stop_process(proc):
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=10)
        proc.stdin.close()
        proc.stdout.close()

    def send(self, proc, data):
        proc.stdin.write(json.dumps(data) + '\n')
        proc.stdin.flush()

    def test_cycle(self):
        self.cycle(launcher_exits_first=False)

    def test_cycle_bound_worker_outlives_launcher(self):
        self.cycle(launcher_exits_first=True)

    def cycle(self, *, launcher_exits_first):
        from agent.kanban_stop import build_kanban_stop_nudge
        launcher = self.start_process('import sys; sys.stdin.read()')
        ctx = self.source_context
        self.set_worker_pid(self.conn, self.source, launcher.pid, run_id=self.run, claim_lock=ctx['claim_lock'])
        self.enroll(ctx)
        script = f'import runpy; runpy.run_path({str(Path(__file__).resolve())!r})["source_worker"]()'
        source = self.start_process(script, env=dict(os.environ, **self.env(ctx)))
        output = Queue()

        def read():
            for line in source.stdout:
                output.put(line)
            output.put(None)

        Thread(target=read, daemon=True).start()

        def receive():
            line = output.get(timeout=30)
            self.assertIsNotNone(line, f'Bound worker exited: {source.poll()}')
            return json.loads(line)

        def work(action, **options):
            self.send(source, dict(action=action, **options))
            return receive()

        self.send(source, dict(context=ctx, plugin=str(self.plugin), expected=self.expected))
        bound = receive()
        self.assertTrue(bound['nudge'])
        self.assertNotIn(bound['pid'], (launcher.pid, os.getpid()))
        preview = work('preview', args=self.params)
        self.assertTrue(preview['nudge'])
        self.assertIs(preview['preview_only'], False)
        self.assertEqual(preview['mode'], 'worker')
        before = self.snapshot()
        refused = work('request', args=self.params, resources_clear=False)
        self.assertIn('error', refused)
        self.assertTrue(refused['nudge'])
        self.assertEqual(before, self.snapshot())
        result = work('request', args=self.params)
        self.assertEqual(result.get('status'), 'QUEUED', result)
        self.assertTrue(result['nudge'])
        target = result['target']
        self.assertNotEqual(target, self.epic)
        self.assertEqual(work('request', args=self.params)['target'], target)
        self.assertIn('error', work('park', args=self.params))

        resolver = self.claim(target, 'orchestrator')
        receiver = self.bind(resolver)
        self.policy.holds_clear = False
        self.assert_refused(receiver.call, 'accept')
        self.policy.holds_clear = True
        ack = receiver.call('accept')
        self.assertEqual(ack.get('status'), 'ACCEPTED', ack)
        self.assertEqual(receiver.call('accept'), ack)
        before = self.snapshot()
        denied = work('park', args=self.params, resources_clear=False)
        self.assertIn('error', denied)
        self.assertTrue(denied['nudge'])
        self.assertEqual(before, self.snapshot())
        parked = work('park', args=self.params)
        self.assertEqual(parked.get('status'), 'scheduled', parked)
        self.assertFalse(parked['nudge'])
        self.assertEqual(parked['policy_calls'].count('park'), 2)
        self.assertIsNotNone(build_kanban_stop_nudge())  # Resolver process still has its own guard.
        self.assertEqual(self.kb.get_task(self.conn, self.source).status, 'scheduled')

        resolution = dict(verified=True, answer='method confirmed', evidence='check 1')
        self.assert_refused(receiver.call, 'resolve', **resolution)  # No result yet.
        self.assertTrue(work('result')['recorded'])
        record = self.conn.execute("SELECT payload FROM task_events WHERE task_id=? AND run_id=? AND kind='worker_result'",
                                   (self.source, self.run)).fetchone()
        self.assertEqual(json.loads(record[0])['pid'], bound['pid'])
        # A native success record is not process exit. Test both independent PIDs.
        self.assert_refused(receiver.call, 'resolve', **resolution)
        first, last = (launcher, source) if launcher_exits_first else (source, launcher)
        first.stdin.close()
        self.assertEqual(first.wait(timeout=10), 0)
        self.assertIsNone(last.poll())
        self.assert_refused(receiver.call, 'resolve', **resolution)
        last.stdin.close()
        self.assertEqual(last.wait(timeout=10), 0)
        # Control for the native terminal-worker reaper clearing the run-row PID.
        self.conn.execute('UPDATE task_runs SET worker_pid=NULL, worker_started_at=NULL WHERE id=?', (self.run,))
        result_id = self.conn.execute("SELECT id FROM task_events WHERE task_id=? AND run_id=? AND kind='worker_result'",
                                      (self.source, self.run)).fetchone()[0]
        bad = dict(json.loads(record[0]), claim_lock='other-run')
        self.conn.execute('UPDATE task_events SET payload=? WHERE id=?', (json.dumps(bad), result_id))
        self.assert_refused(receiver.call, 'resolve', **resolution)
        self.conn.execute('UPDATE task_events SET payload=? WHERE id=?', (record[0], result_id))
        self.policy.resources_clear = False
        self.assert_refused(receiver.call, 'resolve', **resolution)
        self.policy.resources_clear = True
        (self.workspace / 'untracked').touch()
        self.assert_refused(receiver.call, 'resolve', **resolution)
        (self.workspace / 'untracked').unlink()
        good = PolicyDecision(True, True, True, self.policy.assigned, self.policy.candidate, False)
        # The answer and release are separate commits; revoke only at the latter guard.
        self.policy.overrides = [good, replace(good, holds_clear=False)]
        denied = receiver.call('resolve', **resolution)
        self.assertIn('error', denied, denied)
        self.assertEqual(self.policy.overrides, [])
        self.assertEqual(self.kb.get_task(self.conn, self.source).status, 'scheduled')
        self.assertEqual(self.conn.execute('SELECT count(*) FROM task_comments WHERE task_id=?', (self.source,)).fetchone()[0], 2)
        result = receiver.call('resolve', **resolution)
        self.assertEqual(result.get('status'), 'ready', result)
        self.assert_refused(receiver.call, 'resolve', **resolution)
        self.assertEqual(self.kb.get_task(self.conn, self.epic).status, 'todo')
        self.assertNotEqual(self.claim(self.source, 'qa_engineer')['run_id'], self.run)
        self.assertEqual(self.kb.get_task(self.conn, self.source).status, 'running')

    def test_preview_only(self):
        from agent.kanban_stop import build_kanban_stop_nudge
        plugin = self.bind(self.source_context, authority=False)
        before = self.snapshot()
        self.assertIsNone(plugin.veto)
        self.assertEqual(plugin.schema['parameters']['properties']['action']['enum'], ['preview'])
        preview = plugin.call('preview', **self.params)
        self.assertTrue(preview.get('preview_only'), preview)
        self.assertEqual(preview['action'], 'PREPARE_TEST')
        self.assertIn('proposal', preview['handoff'])
        worker = Worker(self.source, self.run, self.source_context['claim_lock'], 'qa_engineer')
        self.assertEqual(Session(self.config, worker).invoke(dict(self.params, action='preview')), preview)
        for action in ('request', 'accept', 'park', 'resolve'):
            self.assertIn('Preview only', plugin.call(action, **self.params)['error'])
            with self.assertRaisesRegex(Refused, 'Preview only'):
                Session(self.config, worker).invoke(dict(self.params, action=action, authority=True, verified=True))
        self.assertEqual(before, self.snapshot())
        self.assertIsNotNone(build_kanban_stop_nudge())

    def test_missing_policy_fields_capacity_and_ownership(self):
        self.config['capacity'] = 0
        plugin = self.bind(self.source_context)
        self.assertIn('capacity', self.assert_refused(plugin.call, 'request', **self.params)['error'])
        self.config['capacity'] = 10
        self.enroll(self.source_context)
        plugin = register(self.plugin, self.policy)
        for decision in (None, True, {'allowed': True},  # Missing structured pins or facts.
                         PolicyDecision(True, True, None, self.policy.assigned, self.policy.candidate, False)):
            with self.subTest(decision=decision):
                self.policy.overrides = [decision]
                self.assert_refused(plugin.call, 'request', **self.params)
                self.assertEqual(self.policy.overrides, [])
        self.policy.allowed = False
        self.assert_refused(plugin.call, 'request', **self.params)
        self.policy.allowed = True
        with patch.dict(os.environ, HERMES_KANBAN_CLAIM_LOCK='stale'):
            self.assert_refused(plugin.call, 'request', **self.params)
        result = plugin.call('request', **self.params)
        self.assertEqual(result.get('status'), 'QUEUED', result)

    def test_assigned_checkout_clean_and_pinned(self):
        plugin = self.bind(self.source_context)
        tracked = self.workspace / 'tracked.txt'
        tracked.write_text('changed\n')
        self.assert_refused(plugin.call, 'request', **self.params)  # Unstaged.
        git(self.workspace, 'add', 'tracked.txt')
        self.assert_refused(plugin.call, 'request', **self.params)  # Staged.
        commit(self.workspace)
        self.assert_refused(plugin.call, 'request', **self.params)  # Clean, wrong pair.

    def test_distinct_evidence_only_checkout(self):
        plugin = self.bind(self.source_context)
        frozen = self.root / 'candidate'
        git(self.root, 'clone', '-q', str(self.workspace), str(frozen))
        self.policy.candidate = Checkout(str(frozen), **self.pair)
        (self.workspace / 'tracked.txt').write_text('evidence runner\n')
        observed = commit(self.workspace)
        self.conn.execute('UPDATE task_runs SET metadata=? WHERE task_id=?',
                          (json.dumps(dict(self.pair, verdict='APPROVE', workspace=str(frozen))), self.review))
        self.assert_refused(plugin.call, 'request', **self.params)  # QA tag/approval metadata not a grant.
        self.policy.evidence_only = True
        self.assert_refused(plugin.call, 'request', **self.params)  # Missing current assigned pair.
        self.policy.assigned = Checkout(str(self.workspace), **observed)
        self.policy.candidate = replace(self.policy.candidate, tree=None)
        self.assert_refused(plugin.call, 'request', **self.params)
        self.policy.candidate = Checkout(str(frozen), **self.pair)
        (frozen / 'untracked').touch()
        self.assert_refused(plugin.call, 'request', **self.params)  # Clean evidence checkout is not enough.
        (frozen / 'untracked').unlink()
        (self.workspace / 'untracked').touch()
        self.assert_refused(plugin.call, 'request', **self.params)  # Clean frozen candidate is not enough.
        (self.workspace / 'untracked').unlink()
        result = plugin.call('request', **self.params)
        self.assertEqual(result.get('status'), 'QUEUED', result)

    def test_native_recurrence_control(self):
        for attempt in range(2):
            self.assertTrue(self.kb.block_task(self.conn, self.source, kind='needs_input', expected_run_id=self.run))
            if not attempt:
                self.kb.unblock_task(self.conn, self.source)
                self.run = self.claim(self.source, 'qa_engineer')['run_id']
        self.assertEqual(self.kb.get_task(self.conn, self.source).status, 'triage')
