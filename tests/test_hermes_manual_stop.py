"""Exercise the native manual stop through Hermes tool dispatch and worker reap."""
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import sys
import unittest
from unittest.mock import patch

from integrations.hermes.coordination.native import BoardTarget, NativeBoard
from pipeline import flow, resource_queue
import test_local_flow as local


def source_process():
    from agent.kanban_stop import build_kanban_stop_nudge
    from gateway.session_kanban import _record_worker_result
    from hermes_cli.kanban_db_connect import connect_closing
    from tools.calls import handle_function_call

    context = json.loads(sys.stdin.readline())
    with connect_closing(Path(context['db'])) as conn:
        local.fixture.bind_event(conn, context)
    entry, _, veto = local.loader()
    print(json.dumps({'loaded': entry.check_fn()}), flush=True)
    messages = []
    for line in sys.stdin:
        args = json.loads(line)
        action = args.pop('action')
        if action == 'finish':
            _record_worker_result(context, 0, 'fixture clean exit')
            return
        tool = args.pop('tool', 'seap_flow')
        if action == 'probe_veto':
            with patch.dict(os.environ, args.pop('env', {})):
                result = {'veto': veto(tool, **args)}
        else:
            if tool == 'seap_flow':
                args['action'] = action
            result = json.loads(handle_function_call(tool, args, enabled_toolsets=['kanban', 'seap-flow']))
            messages.append({'role': 'tool', 'name': tool, 'content': json.dumps(result)})
        result['nudge'] = bool(build_kanban_stop_nudge(messages=messages))
        print(json.dumps(result), flush=True)


@unittest.skipUnless(os.getenv('SEAP_TEST_HERMES_ROOT'), 'opt in to disposable native Hermes')
class ManualStopTest(unittest.TestCase):
    setUp = local.LocalFlowTest.setUp
    approve = local.LocalFlowTest.approve
    setup_settings = local.LocalFlowTest.setup_settings
    setup_registry = local.LocalFlowTest.setup_registry
    start_source = local.LocalFlowTest.start_source
    profile = local.LocalFlowTest.profile
    claim = local.LocalFlowTest.claim
    env = local.LocalFlowTest.env
    write_checkpoint = local.LocalFlowTest.write_checkpoint
    snapshot = local.LocalFlowTest.snapshot
    send = local.LocalFlowTest.send
    stop_process = staticmethod(local.LocalFlowTest.stop_process)
    assert_refused = local.LocalFlowTest.assert_refused
    resolver = local.LocalFlowTest.resolver

    def start_process(self, script, **kwargs):
        if '["source_process"]()' in script:
            script = script.replace(repr(str(Path(local.__file__).resolve())), repr(str(Path(__file__).resolve())))
        return local.fixture.FlowTest.start_process(self, script, **kwargs)

    def worker(self, *, preview=True):
        launcher, worker, call, hello = self.start_source()
        self.assertTrue(hello['loaded'], hello)
        if preview:
            before = self.snapshot()
            proposal = call('preview', **self.params)
            self.assertEqual(proposal.get('next_action'), 'request', proposal)
            self.assertTrue(proposal['nudge'], proposal)
            self.assertEqual(self.snapshot(), before)
        return launcher, worker, call

    def block(self, call, **kwargs):
        return call('native', tool='kanban_block', **dict({'reason': 'Fixture unavailable'}, **kwargs))

    def assert_survives_reap(self, launcher, worker):
        from hermes_cli import kanban_db_dispatch as dispatch

        evidence = self.conn.execute('SELECT worker_pid,worker_started_at FROM task_runs WHERE id=?', (self.run,)).fetchone()
        self.assertEqual(evidence[0], launcher.pid)
        self.assertIsNotNone(evidence[1])
        self.send(worker, {'action': 'finish'})
        self.assertEqual(worker.wait(timeout=10), 0)
        launcher.stdin.close()
        self.assertEqual(launcher.wait(timeout=10), 0)
        launches = []
        with patch.object(dispatch, 'TERMINAL_WORKER_REAP_GRACE_SECONDS', 0), patch.dict(
                os.environ, HERMES_KANBAN_CRASH_GRACE_SECONDS='0', HERMES_KANBAN_DB=str(self.path)):
            for _ in range(2):
                tick = dispatch.dispatch_once(self.conn, spawn_fn=lambda task, *args, **kwargs: launches.append(task.id))
                self.assertFalse(tick.skipped_locked)
                task = self.kb.get_task(self.conn, self.source)
                self.assertEqual((task.status, task.scheduled_until, task.current_run_id, task.claim_lock,
                                  task.claim_expires, task.worker_pid), ('scheduled', None, None, None, None, None))
                self.assertEqual(tick.crashed, [])
        self.assertEqual(launches, [])
        ended = self.conn.execute('''SELECT status,outcome,ended_at,worker_pid,worker_started_at
            FROM task_runs WHERE task_id=? AND id=?''', (self.source, self.run)).fetchone()
        self.assertEqual(tuple(ended)[:2], ('scheduled', 'scheduled'))
        self.assertIsNotNone(ended['ended_at'])
        # Actual cleanup of the ended run's launcher evidence, not a mocked reap.
        self.assertEqual(tuple(ended)[3:], (None, None))
        self.assertEqual(self.conn.execute('SELECT count(*) FROM task_runs WHERE task_id=?', (self.source,)).fetchone()[0], 1)
        events = [(row[0], json.loads(row[1])) for row in self.conn.execute('''SELECT kind,payload
            FROM task_events WHERE task_id=? AND run_id=? ORDER BY id''', (self.source, self.run))]
        self.assertEqual([kind for kind, _ in events], ['claimed', 'spawned', 'worker_bound', 'scheduled', 'worker_result'])
        self.assertEqual(set(events[-2][1]), {'reason'})
        self.assertIn('technical request not delivered', events[-2][1]['reason'])
        self.assertEqual(events[-1][1]['exit_code'], 0)
        self.assertEqual(events[-1][1]['pid'], events[2][1]['pid'])
        self.assertEqual(events[-1][1]['claim_lock'], self.source_context['claim_lock'])

    def test_denied_needs_input_stays_scheduled_after_clean_exit_and_reap(self):
        launcher, worker, call = self.worker()
        before = self.snapshot()
        result = self.block(call, kind='needs_input', reason='Fixture unavailable SCHEDULED_UNTIL=2000-01-01')
        self.assert_survives_reap(launcher, worker)
        self.assertIn('manual scheduled hold with no timer', result.get('error', ''), result)
        self.assertFalse(result['nudge'])
        after = self.snapshot()
        for name in ('tasks', 'task_runs', 'task_events'):
            column = 'id' if name == 'tasks' else 'task_id'
            self.assertEqual([r for r in before[name] if r[column] != self.source],
                             [r for r in after[name] if r[column] != self.source])
        for name in ('task_links', 'task_comments'):
            self.assertEqual(after[name], before[name])
        shim = NativeBoard(hermes_root=Path(self.config['hermes']), board='test',
                           resolve_board=lambda _: BoardTarget('fixture', self.path))
        self.assertIsNone(shim.observe(self.source).park)
        self.assertEqual(self.kb.get_task(self.conn, self.epic).status, 'todo')
        self.assertIsNone(self.kb.claim_task(self.conn, self.source, expect_assignee='qa_engineer'))
        self.assertTrue(self.kb.unblock_task(self.conn, self.source))  # explicit operator recovery
        self.assertEqual(self.kb.get_task(self.conn, self.source).status, 'ready')

    def test_capability_without_preview_is_manual_and_idempotent(self):
        launcher, worker, call = self.worker(preview=False)
        landed = self.block(call, kind='capability')
        self.assertIn('manual scheduled hold', landed.get('error', ''), landed)
        before = self.snapshot()
        self.assertEqual(self.block(call, kind='capability'), landed)
        self.assertIn('manual scheduled hold', call('native', tool='kanban_schedule', until='2000-01-01')['error'])
        self.assert_refused(call, 'request', **self.params)
        self.assert_refused(call, 'park', **self.params)
        self.assert_refused(call, 'resolve', verified=True, answer='fixture', evidence='fixture')
        self.assertEqual(self.snapshot(), before)
        self.assert_survives_reap(launcher, worker)

    def test_foreign_or_stale_ownership_does_not_schedule(self):
        _, _, call = self.worker()
        before = self.snapshot()
        self.assertIn('scoped to task', self.block(call, task_id=self.epic, kind='needs_input')['error'])
        self.assertIn('board argument', self.block(call, board='other', kind='needs_input')['error'])
        for env in (dict(HERMES_KANBAN_RUN_ID=str(self.run + 1)), dict(HERMES_KANBAN_CLAIM_LOCK='stale'),
                    dict(HERMES_KANBAN_BOARD='other'), dict(HERMES_DELEGATED_CHILD_CONTEXT='1')):
            result = call('probe_veto', tool='kanban_block', kind='needs_input', reason='Fixture unavailable', env=env)
            self.assertEqual(result['veto'], [], (env, result))
        self.assertEqual(self.snapshot(), before)
        started = self.conn.execute('SELECT worker_started_at FROM task_runs WHERE id=?', (self.run,)).fetchone()[0]
        for sql, row_id, changed, original in (
            ('UPDATE tasks SET claim_lock=? WHERE id=?', self.source, 'changed', self.source_context['claim_lock']),
            ('UPDATE tasks SET workspace_path=? WHERE id=?', self.source, str(self.root), str(self.workspace)),
            ('UPDATE task_runs SET worker_started_at=? WHERE id=?', self.run, 'stale', started),
        ):
            with self.subTest(sql=sql):
                self.conn.execute(sql, (changed, row_id))
                try:
                    self.refuses_stop(call)
                finally:
                    self.conn.execute(sql, (original, row_id))

    def refuses_stop(self, call):
        before = self.snapshot()
        result = self.block(call)
        self.assertIn('Manual schedule not confirmed', result.get('error', ''), result)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.kb.get_task(self.conn, self.source).status, 'running')

    def test_occupied_or_unknown_resources_refuse_without_writes(self):
        launcher, worker, call = self.worker()
        for registry in (self.local_db, self.shared_db):
            saved = registry.rename(registry.with_suffix('.saved'))
            try:
                self.refuses_stop(call)
                self.assertFalse(registry.exists())
            finally:
                saved.rename(registry)
        flow.reserve(self.local_db, 'holder', ['qa'], ['tracked.txt'], [], 3)
        self.refuses_stop(call)
        flow.release(self.local_db, 'holder')
        with closing(sqlite3.connect(self.shared_db)) as reg:
            with reg:
                reg.execute('INSERT INTO slots VALUES (?,?)', ('editor', 'other-run'))
            self.refuses_stop(call)
            self.assertEqual(reg.execute('SELECT * FROM slots').fetchall(), [('editor', 'other-run')])
            with reg:
                reg.execute('DELETE FROM slots')
        resource_queue.request(self.shared_db, 'ticket', 'other', 'editor', str(self.workspace), apply=True)
        self.refuses_stop(call)
        resource_queue.request(self.shared_db, 'ticket', 'other', 'editor', str(self.workspace), apply=True, cancel=True)
        self.assertIn('manual scheduled hold', self.block(call)['error'])  # omitted kind
        self.assert_survives_reap(launcher, worker)

    def test_atomic_delivery_prevents_conflicting_terminal_calls(self):
        _, _, call = self.worker()
        request = call('request', **self.params)
        self.assertEqual((request.get('status'), request.get('delivery')), ('scheduled', 'QUEUED'), request)
        self.assertFalse(request['nudge'])
        before = self.snapshot()
        self.assertIn('request queued and this run scheduled', self.block(call, kind='needs_input')['error'])
        self.assertEqual(self.snapshot(), before)
        self.assertIn('request queued and this run scheduled', call('native', tool='kanban_schedule')['error'])
        self.assert_refused(call, 'park', **self.params)

    def test_durable_delivery_prevents_fallback_even_without_local_pending_cache(self):
        from integrations.hermes.coordination.worker import delivery_key

        # Still-running source with a durable queue entry from before atomic scheduling.
        self.kb.create_task(self.conn, title='Previously queued resolver', created_by='seap',
                            assignee='orchestrator', workspace_kind='scratch',
                            idempotency_key=delivery_key('fixture', 'test', self.source, self.run))
        _, _, fresh = self.worker()
        self.refuses_stop(fresh)
        self.assert_refused(fresh, 'park', **self.params)
