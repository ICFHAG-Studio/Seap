"""Real Hermes tests, opt-in via SEAP_TEST_HERMES_ROOT and SEAP_TEST_SCRATCH.

Put the reviewed v1.1.1 or v1.1.2 checkout on PYTHONPATH; run Python with -B.
Hermes state and board writes below are confined to new directories under scratch.
"""
from contextlib import closing
from dataclasses import replace
from hashlib import sha256
import importlib
import inspect
import json
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from integrations.hermes.coordination import native


ROOT = os.environ.get('SEAP_TEST_HERMES_ROOT')
SCRATCH = os.environ.get('SEAP_TEST_SCRATCH')


class SourceSetTests(unittest.TestCase):
    def test_complete_release_required_and_bound_release_cannot_change(self):
        first, second = ('first', 'rev-1'), ('second', 'rev-2')
        names = ('hermes_cli.kanban_db', 'hermes_cli.kanban_db_schedule')
        sources = {release: {name: f'# {release}: {name}\n'.encode() for name in names}
                   for release in (first, second)}
        pins = {release: {name: sha256(body).hexdigest() for name, body in files.items()}
                for release, files in sources.items()}
        root = Path(self.enterContext(tempfile.TemporaryDirectory(dir=SCRATCH))).resolve()
        paths = [native._pin_path(root, name) for name in names]
        paths[0].parent.mkdir()
        with patch.object(native, '_RELEASE_PINS', pins):
            for name, path in zip(names, paths):
                path.write_bytes(sources[first][name])
            self.assertEqual(native._check_sources(root), first)

            paths[0].write_bytes(sources[second][names[0]])
            with self.assertRaisesRegex(native.UnsupportedHost, 'no matching reviewed source set'):
                native._check_sources(root)

            paths[1].write_bytes(sources[second][names[1]])
            self.assertEqual(native._check_sources(root), second)
            with self.assertRaisesRegex(native.UnsupportedHost, 'no matching reviewed source set'):
                native._check_sources(root, first)


@unittest.skipUnless(ROOT, 'opt in with SEAP_TEST_HERMES_ROOT')
class NativeBoardTests(unittest.TestCase):
    def setUp(self):
        if not SCRATCH:
            self.fail('set SEAP_TEST_SCRATCH to a disposable scratch directory')
        self.lab = Path(self.enterContext(tempfile.TemporaryDirectory(dir=SCRATCH)))
        env = {key: value for key, value in os.environ.items()
               if not key.startswith(('HERMES_', 'SEAP_'))}
        env['HERMES_HOME'] = str(self.lab / 'home')
        self.enterContext(patch.dict(os.environ, env, clear=True))
        self.kb = importlib.import_module('hermes_cli.kanban_db')
        self.assertEqual(Path(self.kb.__file__).resolve(),
                         Path(ROOT).resolve() / 'hermes_cli' / 'kanban_db.py')
        self.db = self.lab / 'fixture.db'
        connect = importlib.import_module('hermes_cli.kanban_db_connect').connect
        self.host_conn = self.enterContext(closing(connect(self.db)))
        self.workspace = str(self.lab / 'workspace')
        self.owner = 'test-owner'
        self.task = self.create_task()
        self.target = native.BoardTarget('fixture-instance', self.db.resolve())
        self.shim = native.NativeBoard(hermes_root=Path(ROOT), board='test-board',
                                       resolve_board=lambda _: self.target)
        self.assignment = native.Assignment(self.owner, self.workspace)

    def create_task(self):
        return self.kb.create_task(self.host_conn, title='synthetic', assignee=self.owner,
                                   workspace_kind='dir', workspace_path=self.workspace)

    def claim(self):
        return self.kb.claim_task(self.host_conn, self.task, claimer='synthetic-fixture',
                                  expect_assignee=self.owner).current_run_id

    def test_unguarded_native_control_releases_a_later_generation(self):
        first = self.claim()
        self.assertTrue(self.kb.schedule_task(self.host_conn, self.task, expected_run_id=first))
        self.kb.add_comment(self.host_conn, self.task, self.owner, 'answer A')
        with closing(sqlite3.connect(self.db)) as other:
            other.row_factory = sqlite3.Row
            self.assertTrue(self.kb.unblock_task(other, self.task))
        second = self.claim()
        self.assertNotEqual(first, second)
        self.assertTrue(self.kb.schedule_task(self.host_conn, self.task, expected_run_id=second))
        # An unguarded delayed release of A has no way to name A; it releases B.
        self.assertTrue(self.kb.unblock_task(self.host_conn, self.task))
        self.assertEqual(self.kb.get_task(self.host_conn, self.task).status, 'ready')

    def park(self):
        return self.shim.park(self.task, expected_run_id=self.claim(), assignment=self.assignment,
                              reason='awaiting a trusted answer')

    def record(self, park, key='a' * 32):
        return self.shim.record_answer(park, key=key, author='trusted-author', answer='accept')

    def release(self, answer):
        return self.shim.release(answer, authorize=lambda: True)

    def snapshot(self, query):
        return [tuple(row) for row in self.host_conn.execute(query)]

    def test_success_duplicate_and_actual_run(self):
        schema = self.snapshot('SELECT * FROM main.sqlite_master ORDER BY name')
        park, key = self.park(), 'a' * 32
        self.assertEqual(self.shim.observe(self.task).park, park)
        self.assertEqual(self.shim.reconcile(park, key=key).state, 'MISSING')
        answer = self.record(park)
        self.assertEqual(self.record(park), answer)
        self.assertEqual(self.shim.answer_receipt(park, key=key), answer)
        self.assertEqual(self.shim.reconcile(park, key=key).state, 'ANSWERED')
        self.assertEqual(self.shim.observe(self.task).park, park)
        self.assertNotIn(key, answer.body)
        self.assertEqual(self.snapshot('SELECT id, author, body FROM task_comments'),
                         [(answer.comment_id, 'trusted-author', answer.body)])
        with self.assertRaises(native.Refused):
            self.shim.record_answer(park, key=key, author=answer.author, answer='different')
        with self.assertRaises(native.Refused):
            self.shim.release(answer, authorize=lambda: False)
        self.assertEqual(self.shim.observe(self.task).park, park)
        landing = self.release(answer)
        self.assertEqual(self.shim.observe(self.task).status, 'ready')
        self.assertEqual(landing.status, 'ready')
        self.assertEqual(self.shim.reconcile(park, key=key).state, 'UNATTRIBUTED')
        self.assertEqual(self.shim.reconcile(park, key=key, landing=landing).state, 'LANDED')
        with self.assertRaises(native.Refused):
            self.release(answer)
        self.assertEqual(self.snapshot("SELECT id FROM task_events WHERE kind='unblocked'"),
                         [(landing.event_id,)])
        run_id = self.claim()
        self.assertEqual(self.shim.reconcile(park, key=key, landing=landing).state, 'LANDED')
        # Publish the test process as the worker through the real dispatcher
        # helper; no dispatcher, model, subprocess or live worker is started.
        dispatch = importlib.import_module('hermes_cli.kanban_db_dispatch')
        has_log_offset = 'log_offset' in inspect.signature(dispatch._set_worker_pid).parameters
        spawn_metadata = {'log_offset': 42} if has_log_offset else {}
        dispatch._set_worker_pid(self.host_conn, self.task, os.getpid(), run_id=run_id,
                                 claim_lock='synthetic-fixture', **spawn_metadata)
        if has_log_offset:
            [(claimed,)] = self.host_conn.execute(
                "SELECT payload FROM task_events WHERE kind='claimed' AND run_id=?", (run_id,))
            route = json.loads(claimed)
            self.assertEqual(route['assignee'], self.owner)
            self.assertIsNone(route['model_override'])
            self.assertIsNone(route['provider_override'])
            [(spawned,)] = self.host_conn.execute(
                "SELECT payload FROM task_events WHERE kind='spawned' AND run_id=?", (run_id,))
            self.assertEqual(json.loads(spawned)['log_offset'], 42)
        recovered = native.NativeBoard(hermes_root=Path(ROOT), board='test-board',
                                       resolve_board=lambda _: self.target)
        result = recovered.reconcile(park, key=key, landing=landing)
        self.assertEqual(result.state, 'STARTED')
        self.assertEqual(result.actual.run_id, run_id)
        self.assertGreater(run_id, park.run_id)
        self.assertEqual(result.actual.assignment, self.assignment)
        self.assertEqual(self.snapshot('SELECT * FROM main.sqlite_master ORDER BY name'), schema)
        self.assertEqual(self.snapshot('SELECT * FROM temp.sqlite_master'), [])

    def test_veto_stale_release_after_native_repark_between_precheck_and_lock(self):
        a = self.park()
        answer = self.record(a)
        unblock = self.kb.unblock_task
        observed = []

        def race(conn, task_id):
            self.assertFalse(conn.in_transaction)
            self.assertEqual(conn.execute('SELECT name FROM temp.sqlite_master').fetchone()[0],
                             'seap_native_veto')
            self.assertTrue(unblock(self.host_conn, self.task))
            observed.append(self.park())
            return unblock(conn, task_id)

        with patch.object(self.kb, 'unblock_task', side_effect=race):
            with self.assertRaisesRegex(native.Refused, 'CAS refused'):
                self.release(answer)
        b, = observed
        self.assertGreater(b.event_id, a.event_id)
        self.assertEqual(self.shim.observe(self.task).park, b)
        self.assertEqual(len(self.snapshot("SELECT id FROM task_events WHERE kind='unblocked'")), 1)
        self.assertEqual(self.shim.reconcile(a, key='a' * 32).state, 'UNATTRIBUTED')
        self.assertEqual(self.release(self.record(b, 'b' * 32)).status, 'ready')

    def test_reconciliation_does_not_credit_a_run_after_repark(self):
        a = self.park()
        landed_a = self.release(self.record(a))
        b = self.park()  # A's first claim did not spawn before this re-park.
        landed_b = self.release(self.record(b, 'b' * 32))
        run_id = self.claim()
        dispatch = importlib.import_module('hermes_cli.kanban_db_dispatch')
        dispatch._set_worker_pid(self.host_conn, self.task, os.getpid(), run_id=run_id,
                                 claim_lock='synthetic-fixture')
        self.assertEqual(self.shim.reconcile(a, key='a' * 32, landing=landed_a).state, 'LANDED')
        self.assertEqual(self.shim.reconcile(b, key='b' * 32, landing=landed_b).actual.run_id, run_id)
        with self.assertRaises(native.Refused):
            self.shim.reconcile(a, key='a' * 32, landing=landed_b)

    def test_missing_or_altered_receipt(self):
        park = self.park()
        receipt = self.record(park)
        for bad in (replace(receipt, operation_tag='0' * 64), replace(receipt, comment_id=receipt.comment_id+1),
                    replace(receipt, body=receipt.body+'x'), replace(receipt, author='other')):
            with self.subTest(bad=bad), self.assertRaises(native.Refused):
                self.release(bad)
        self.assertEqual(self.shim.observe(self.task).park, park)

    def test_receipt_is_rechecked_inside_native_lock(self):
        park = self.park()
        receipt = self.record(park)
        unblock = self.kb.unblock_task

        def race(conn, task_id):
            self.kb.add_comment(self.host_conn, self.task, receipt.author, receipt.body)
            return unblock(conn, task_id)

        with patch.object(self.kb, 'unblock_task', side_effect=race):
            with self.assertRaisesRegex(native.Refused, 'CAS refused'):
                self.release(receipt)
        self.assertEqual(self.shim.observe(self.task).park, park)
        self.assertEqual(self.snapshot("SELECT id FROM task_events WHERE kind='unblocked'"), [])

    def test_assignment_aba_invalidates_old_park(self):
        park = self.park()
        receipt = self.record(park)
        self.assertTrue(self.kb.assign_task(self.host_conn, self.task, 'other'))
        self.assertTrue(self.kb.assign_task(self.host_conn, self.task, self.owner))
        observed = self.shim.observe(self.task)
        self.assertEqual(observed.assignment, self.assignment)
        self.assertIsNone(observed.park)
        with self.assertRaisesRegex(native.Refused, 'CAS refused'):
            self.release(receipt)
        self.assertEqual(self.shim.observe(self.task).status, 'scheduled')

    def test_parent_gate_veto_with_unfinished_parent(self):
        parent = self.create_task()
        run_id = self.claim()
        self.kb.link_tasks(self.host_conn, parent, self.task, expected_child_run_id=run_id)
        park = self.shim.park(self.task, expected_run_id=run_id, assignment=self.assignment,
                              reason='awaiting dependency and a trusted answer')
        answer = self.record(park)
        self.assertTrue(self.shim.observe(self.task).blocked_by_parent)
        self.assertEqual(self.shim.observe(self.task).park, park)
        with self.assertRaisesRegex(native.Refused, 'CAS refused'):
            self.release(answer)
        self.assertEqual(self.shim.observe(self.task).status, 'scheduled')
        self.assertTrue(self.kb.complete_task(self.host_conn, parent, result='fixture evidence'))
        self.assertEqual(self.release(answer).status, 'ready')

    def test_wrong_run_assignment_and_timed_park_refused(self):
        run_id = self.claim()
        self.assertIsNone(self.shim.observe('unknown-task'))
        for expected, assignment, reason in (
            (run_id + 1, self.assignment, 'wrong generation'),
            (run_id, replace(self.assignment, owner='other'), 'wrong assignment'),
        ):
            with self.assertRaises(native.Refused):
                self.shim.park(self.task, expected_run_id=expected, assignment=assignment, reason=reason)
        with self.assertRaisesRegex(ValueError, 'deadline'):
            self.shim.park(self.task, expected_run_id=run_id, assignment=self.assignment,
                           reason='SCHEDULED_UNTIL=2033-01-01')
        self.assertTrue(self.kb.schedule_task(self.host_conn, self.task, expected_run_id=run_id,
                                              until='2033-01-01T00:00:00+00:00'))
        self.assertIsNone(self.shim.observe(self.task).park)

    def test_rejects_missing_or_different_board_instance(self):
        park = self.park()
        self.target = replace(self.target, instance='replacement')
        with self.assertRaises(native.UnsupportedHost):
            self.record(park)
        missing = self.lab / 'missing.db'
        self.target = native.BoardTarget('fixture-instance', missing)
        with self.assertRaises(native.UnsupportedHost):
            self.shim.observe(self.task)
        self.assertFalse(missing.exists())

    def test_rejects_replaced_database_at_the_same_path(self):
        park = self.park()
        self.host_conn.close()
        self.db.rename(self.db.with_suffix('.old'))
        self.db.touch()
        with self.assertRaisesRegex(native.UnsupportedHost, 'instance or file changed'):
            self.record(park)
        self.assertEqual(self.db.stat().st_size, 0)

    def test_review_run_cannot_be_released_into_ready(self):
        run = self.claim()
        self.assertTrue(self.kb.request_review(self.host_conn, self.task, reviewer='test-reviewer',
                                               expected_run_id=run, summary='synthetic review'))
        review = self.kb.claim_review_task(self.host_conn, self.task, claimer='synthetic-fixture',
                                           expect_assignee='test-reviewer')
        with self.assertRaisesRegex(native.Refused, 'CAS refused'):
            self.shim.park(self.task, expected_run_id=review.current_run_id,
                           assignment=replace(self.assignment, owner='test-reviewer'), reason='review wait')
        self.assertEqual(self.shim.observe(self.task).run_id, review.current_run_id)

    def test_import_origin_and_dispatch_helper_pin_fail_closed(self):
        fixture_root = (self.lab / 'other-source-root').resolve()
        for name in native._RELEASE_PINS[self.shim._release]:
            source = native._pin_path(Path(ROOT), name)
            destination = native._pin_path(fixture_root, name)
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, destination)
        with self.assertRaisesRegex(native.UnsupportedHost, 'trusted Python import path'):
            native.NativeBoard(hermes_root=fixture_root, board='test-board', resolve_board=lambda _: self.target)

        guard = native._pin_path(fixture_root, 'hermes_cli.kanban_db_respawn_guard')
        guard.write_bytes(guard.read_bytes() + b'\n# modified fixture\n')
        with self.assertRaisesRegex(native.UnsupportedHost, 'unsupported Hermes source: .*respawn_guard'):
            native.NativeBoard(hermes_root=fixture_root, board='test-board', resolve_board=lambda _: self.target)

    def test_uninitialized_schema_fails_closed(self):
        blank = self.lab / 'uninitialized.db'
        with closing(sqlite3.connect(blank)) as conn:
            conn.execute('PRAGMA user_version = 1')  # Existing SQLite file, not a Hermes board.
        shim = native.NativeBoard(hermes_root=Path(ROOT), board='uninitialized',
                                  resolve_board=lambda _: native.BoardTarget('uninitialized', blank))
        with self.assertRaisesRegex(native.UnsupportedHost, 'unsupported Hermes board table'):
            shim.observe(self.task)
        with closing(sqlite3.connect(blank)) as conn:
            self.assertEqual(conn.execute('SELECT name FROM main.sqlite_master').fetchall(), [])
