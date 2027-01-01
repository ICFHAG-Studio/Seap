"""Atomic Local request checks against the pinned native SQLite implementation."""
from contextlib import closing
import os
from pathlib import Path
import sqlite3
import unittest
from unittest.mock import patch

from integrations.hermes.coordination.worker import delivery_key, message
import test_local_flow as local


def source_process():
    from hermes_cli import kanban_db as kb

    append = kb._append_event

    def fail_schedule(conn, task, kind, payload=None, *, run_id=None):
        append(conn, task, kind, payload, run_id=run_id)
        if kind != 'scheduled':
            return
        # Both writes have really happened on the same connection, but a
        # different reader cannot yet see either. Fail after the native event.
        assert conn.in_transaction
        assert conn.execute('SELECT status FROM tasks WHERE id=?', (task,)).fetchone()[0] == 'scheduled'
        assert conn.execute('SELECT status FROM task_runs WHERE id=?', (run_id,)).fetchone()[0] == 'scheduled'
        assert conn.execute("SELECT status FROM tasks WHERE created_by='seap'").fetchone()[0] == 'ready'
        database = conn.execute('PRAGMA database_list').fetchone()[2]
        with closing(sqlite3.connect(database)) as reader:
            assert reader.execute('SELECT status FROM tasks WHERE id=?', (task,)).fetchone()[0] == 'running'
            assert reader.execute("SELECT 1 FROM tasks WHERE created_by='seap'").fetchone() is None
        raise sqlite3.OperationalError('Injected failure after native schedule event')

    with patch.object(kb, '_append_event', fail_schedule):
        local.source_process()


@unittest.skipUnless(os.getenv('SEAP_TEST_HERMES_ROOT'), 'opt in to disposable native Hermes')
class AtomicLocalTest(unittest.TestCase):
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
    inject_failure = False

    def test_request_preserves_failure_diagnostics_without_delivery(self):
        _, _, call, _ = self.start_source()
        for count, error in ((1, None), (0, 'previous launch failed')):
            self.conn.execute('UPDATE tasks SET consecutive_failures=?,last_failure_error=? WHERE id=?',
                              (count, error, self.source))
            self.assertIn('failure diagnostics', self.assert_refused(call, 'request', **self.params)['error'])
            row = self.conn.execute('SELECT status,consecutive_failures,last_failure_error FROM tasks WHERE id=?',
                                    (self.source,)).fetchone()
            self.assertEqual(tuple(row), ('running', count, error))
            self.assertIsNone(self.conn.execute("SELECT 1 FROM tasks WHERE created_by='seap'").fetchone())

    def start_process(self, script, **kwargs):
        if self.inject_failure and '["source_process"]()' in script:
            script = script.replace(repr(str(Path(local.__file__).resolve())), repr(str(Path(__file__).resolve())))
        return local.fixture.FlowTest.start_process(self, script, **kwargs)

    def test_schedule_failure_rolls_back_real_queue_and_native_schedule(self):
        self.inject_failure = True
        _, _, call, _ = self.start_source()
        result = self.assert_refused(call, 'request', **self.params)
        self.assertIn('Injected failure after native schedule event', result['error'])
        self.assertTrue(result['nudge'])
        self.assertEqual(self.kb.get_task(self.conn, self.source).current_run_id, self.run)

    def test_reuse_exact_unstarted_resolver_and_resolve_without_ack(self):
        launcher, process, call, _ = self.start_source()
        request = call('preview', **self.params)['handoff']['proposal']
        from integrations.hermes.coordination.local import LocalPolicy
        from integrations.hermes.coordination.native import BoardRef
        policy = LocalPolicy(dict(self.config, profile='qa_engineer'), self.root,
                             BoardRef('test', 'fixture', *self.config['file_id']),
                             release=('1.1.2',))
        request.update(local_scope=policy.request_binding(self.run), criteria=self.event['criteria'])
        key = delivery_key('fixture', 'test', self.source, self.run)
        target = self.kb.create_task(self.conn, title='Previously queued', body=message(request),
                                     assignee='orchestrator', created_by='seap', workspace_kind='scratch',
                                     project_id='', idempotency_key=key)
        duplicate = self.kb.create_task(self.conn, title='Conflicting queue entry', body=message(request),
                                        assignee='orchestrator', created_by='seap', workspace_kind='scratch')
        self.conn.execute('UPDATE tasks SET idempotency_key=? WHERE id=?', (key, duplicate))
        refused = self.assert_refused(call, 'request', **self.params)
        self.assertIn('Ambiguous resolver delivery', refused['error'])
        self.conn.execute('UPDATE tasks SET idempotency_key=NULL WHERE id=?', (duplicate,))
        self.conn.execute("UPDATE tasks SET body='Wrong request' WHERE id=?", (target,))
        self.assert_refused(call, 'request', **self.params)
        self.conn.execute('UPDATE tasks SET body=? WHERE id=?', (message(request), target))
        result = call('request', **self.params)
        self.assertEqual((result.get('status'), result.get('delivery'), result.get('target')),
                         ('scheduled', 'QUEUED', target), result)
        self.assertFalse(result['nudge'])
        rows = self.conn.execute('SELECT id,status,current_run_id FROM tasks WHERE idempotency_key=?', (key,))
        self.assertEqual(list(map(tuple, rows)), [(target, 'ready', None)])
        self.assertEqual(tuple(self.conn.execute('SELECT task_id,run_id,kind FROM task_events WHERE id=?',
                                                (result['event'],)).fetchone()), (self.source, self.run, 'scheduled'))
        self.assert_refused(call, 'request', **self.params)
        self.assertTrue(call('result')['recorded'])
        for child in (process, launcher):
            child.stdin.close()
            self.assertEqual(child.wait(timeout=10), 0)
        _, resolve, _ = self.resolver(target)
        answer = dict(verified=True, answer='Fixture verified', evidence='Disposable observation')
        wrong_body = message(dict(request, evidence='Changed evidence'), local=True)
        self.conn.execute('UPDATE tasks SET body=? WHERE id=?', (wrong_body, target))
        self.assertIn('No matching park', self.assert_refused(resolve, 'resolve', **answer)['error'])
        self.conn.execute('UPDATE tasks SET body=? WHERE id=?', (message(request, local=True), target))
        final = resolve('resolve', **answer)
        self.assertEqual((final.get('status'), final.get('source')), ('ready', self.source), final)
        self.assertIsNone(self.conn.execute("SELECT 1 FROM task_events WHERE kind='seap_accepted'").fetchone())
        resumed = self.claim(self.source, 'qa_engineer')['run_id']
        self.assertNotEqual(resumed, self.run)
        self.assert_refused(resolve, 'resolve', **answer)
