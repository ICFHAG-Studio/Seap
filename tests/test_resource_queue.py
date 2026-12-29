"""Stage 2 queue tests use disposable Git repositories and worktrees."""
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Barrier
from unittest.mock import patch

from pipeline import flow, resource_queue


ROOT = Path(__file__).resolve().parents[1]


class QueueRepository(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / 'primary'
        self.root.mkdir()
        self.env = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
        self.env.update(GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull)
        self.git('init', '-q', '--template=')
        for name in ('seap.toml', 'features.toml'):
            dest = self.root / '.seap' / name
            dest.parent.mkdir(exist_ok=True)
            shutil.copyfile(ROOT / 'pipeline/defaults' / name, dest)
        (self.root / '.gitignore').write_text('/.seap/state/\n', encoding='utf-8')
        docs = self.root / 'docs'
        docs.mkdir()
        (docs / 'task-compass.md').write_text(
            '| Task domain | Required | Main Implementation area | Tags | Paths | Depends | Resources |\n'
            '| --- | --- | --- | --- | --- | --- | --- |\n'
            '| assets | Check | Sources | assets | Assets | | build |\n'
            '| other | Check | Sources | other | Other | | |\n', encoding='utf-8')
        self.git('add', '.')
        self.git('-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.org', 'commit', '-qm', 'fixture')
        self.shared = self.root / '.git/seap-resources.db'

    def git(self, *args):
        return subprocess.run(['git', *args], cwd=self.root, env=self.env, check=True, text=True,
                              capture_output=True, timeout=15).stdout.strip()

    def cli(self, *args, project=None, code=0, error=None):
        result = subprocess.run([sys.executable, '-B', '-m', 'pipeline', '--project', str(project or self.root), *args],
                                cwd=ROOT, env=self.env, text=True, capture_output=True, timeout=15)
        self.assertEqual(result.returncode, code, (args, result.stdout, result.stderr))
        if error is not None:
            self.assertIn(error, result.stderr)
        return json.loads(result.stdout) if result.stdout else None

    def claim(self, owner, *args, **options):
        return self.cli('claim', owner, '--domains', 'assets', '--paths', 'Assets', *args, **options)

    def request(self, owner, ticket, *args, **options):
        return self.cli('resource-queue', 'request', 'build', owner, '--ticket', ticket, *args, **options)

    def release(self, owner, receipt, *args, **options):
        return self.cli('release', owner, '--run', receipt['run'], *args, **options)

    def linked(self):
        target = self.root.with_name('linked')
        self.git('worktree', 'add', '-qb', 'linked', str(target))
        return target

    def rows(self, sql, path=None):
        with closing(sqlite3.connect(path or self.shared)) as con:
            return con.execute(sql).fetchall()

    def test_legacy_control(self):
        receipt = self.claim('legacy')
        self.cli('release', 'legacy', '--run', receipt['run'])
        self.assertEqual(self.claim('next')['resources'], ['build'])

    def other_claim(self, **options):
        return self.cli('claim', 'other', '--domains', 'other', '--paths', 'Other', **options)

    def test_queue_claim_waits_for_disjoint_local_claim_without_consuming_ticket(self):
        self.request('waiter', 'ticket-1', '--apply')
        legacy = self.other_claim()
        self.claim('waiter', '--queue-ticket', 'ticket-1', code=2, error='WAIT: managed resource')
        self.assertTrue(resource_queue.ready(self.shared, 'ticket-1', 'waiter', 'build'))
        self.assertEqual(self.rows('SELECT run FROM active_claims'), [(legacy['run'],)])
        self.assertEqual(self.rows('SELECT * FROM slots'), [])
        self.release('other', legacy)
        managed = self.claim('waiter', '--queue-ticket', 'ticket-1')
        (self.root / 'Assets').write_bytes(b'managed work')
        self.release('waiter', managed, '--process-exit', 'fixture:exited')

    def test_disjoint_claim_waits_for_local_managed_claim_but_can_use_linked_checkout(self):
        linked = self.linked()
        self.request('waiter', 'ticket-1', '--apply')
        managed = self.claim('waiter', '--queue-ticket', 'ticket-1')
        self.other_claim(code=2, error='WAIT: managed resource')
        other = self.other_claim(project=linked)
        (linked / 'Other').write_bytes(b'independent work')
        self.release('waiter', managed, '--process-exit', 'fixture:exited')
        self.release('other', other, project=linked)

    def test_unmanaged_disjoint_claims_can_share_checkout(self):
        legacy = self.claim('legacy')
        other = self.other_claim()
        self.release('legacy', legacy)
        self.release('other', other)

    def test_preview_does_not_enable_and_apply_prevents_bypass(self):
        preview = self.request('waiter', 'request-1')
        self.assertEqual(preview['mode'], 'preview')
        self.assertFalse(self.shared.exists())
        self.assertFalse((self.root / '.seap/state').exists())
        legacy = self.claim('legacy')
        self.cli('release', 'legacy', '--run', legacy['run'])
        queued = self.request('waiter', 'request-1', '--apply')
        self.assertTrue(queued['ready'])
        self.claim('intruder', code=2, error='ticket required')

    def test_fifo_release_audit_exit_evidence_and_replay(self):
        linked = self.linked()
        legacy = self.claim('holder')
        head = self.request('first', 'ticket-1', '--apply', project=linked)
        tail = self.request('second', 'ticket-2', '--apply')
        self.assertLess(head['generation'], tail['generation'])
        self.assertFalse(head['ready'])
        self.assertFalse(tail['ready'])
        self.assertEqual(self.request('first', 'ticket-1', '--apply', project=linked), head)
        self.request('second', 'ticket-1', '--apply', project=linked, code=2, error='different request')
        self.request('first', 'ticket-1', '--apply', code=2, error='different request')
        self.assertEqual(resource_queue.events(self.shared), [])
        self.release('holder', legacy, code=2, error='requires --process-exit')
        (self.root / 'outside.txt').write_bytes(b'unexpected')
        self.release('holder', legacy, '--process-exit', 'fixture:holder exited', code=2, error='unexpected paths')
        self.assertEqual(self.rows('SELECT name, run FROM slots'), [('build', legacy['run'])])
        self.assertFalse(resource_queue.ready(self.shared, 'ticket-1', 'first', 'build'))
        self.assertEqual(resource_queue.events(self.shared), [])
        (self.root / 'outside.txt').unlink()
        self.release('holder', legacy, '--process-exit', 'fixture:holder exited')
        first_event, = self.cli('resource-queue', 'events', '--limit', '1', project=linked)
        self.assertEqual((first_event['ticket'], first_event['kind'], first_event['generation']),
                         ('ticket-1', 'head-ready', head['generation']))
        self.assertTrue(resource_queue.ready(self.shared, 'ticket-1', 'first', 'build'))
        self.assertFalse(resource_queue.ready(self.shared, 'ticket-1', 'intruder', 'build'))
        self.assertFalse(resource_queue.ready(self.shared, 'ticket-2', 'second', 'build'))
        self.claim('second', '--queue-ticket', 'ticket-2', code=2, error='not-ready')
        self.claim('first', '--queue-ticket', 'ticket-1', code=2, error='does not match')
        self.cli('claim', 'first', '--domains', 'assets', '--paths', 'Other', '--queue-ticket', 'ticket-1',
                 project=linked, code=2, error='Outside declared route')
        self.assertTrue(resource_queue.ready(self.shared, 'ticket-1', 'first', 'build'))
        first = self.claim('first', '--queue-ticket', 'ticket-1', project=linked)
        replay = self.request('first', 'ticket-1', '--apply', project=linked)
        self.assertEqual((replay['state'], replay['run'], replay['generation']),
                         ('claimed', first['run'], head['generation']))
        self.assertFalse(resource_queue.ready(self.shared, 'ticket-1', 'first', 'build'))
        self.assertFalse(resource_queue.ready(self.shared, 'ticket-2', 'second', 'build'))
        self.assertEqual(self.cli('resource-queue', 'reconcile', '--apply')['missing_generations'], [])
        self.release('first', dict(run='stale-run'), '--process-exit', 'fixture:stale',
                     code=2, error='Unknown', project=linked)
        self.release('first', first, '--process-exit', 'fixture:first exited', project=linked)
        self.assertTrue(resource_queue.ready(self.shared, 'ticket-2', 'second', 'build'))
        second_event, = resource_queue.events(self.shared, after=first_event['id'])
        self.assertEqual(second_event['ticket'], 'ticket-2')
        self.assertEqual(self.rows('SELECT owner, process_exit, audit FROM seap_queue_releases ORDER BY owner'),
                         [('first', 'fixture:first exited', '{"actual": [], "unexpected": []}'),
                          ('holder', 'fixture:holder exited', '{"actual": [], "unexpected": []}')])
        self.claim('first', '--queue-ticket', 'ticket-1', code=2, error='not-ready', project=linked)
        second = self.claim('second', '--queue-ticket', 'ticket-2')
        self.release('second', second, '--process-exit', 'fixture:second exited')
        self.claim('intruder', code=2, error='ticket required')

    def test_cancel_reconcile_and_stale_events(self):
        head = self.request('first', 'ticket-1', '--apply')
        tail = self.request('second', 'ticket-2', '--apply')
        before = self.shared.read_bytes()
        self.assertEqual(self.cli('resource-queue', 'cancel', 'build', 'first', '--ticket', 'ticket-1')['state'],
                         'pending')
        self.assertEqual(self.shared.read_bytes(), before)
        cancelled = self.cli('resource-queue', 'cancel', 'build', 'first', '--ticket', 'ticket-1', '--apply')
        self.assertEqual(cancelled['state'], 'cancelled')
        self.assertEqual(self.cli('resource-queue', 'cancel', 'build', 'first', '--ticket', 'ticket-1', '--apply'),
                         cancelled)
        self.assertFalse(self.request('first', 'ticket-1', '--apply')['ready'])
        self.assertFalse(resource_queue.ready(self.shared, 'ticket-1', 'first', 'build'))
        self.assertTrue(resource_queue.ready(self.shared, 'ticket-2', 'second', 'build'))
        events = resource_queue.events(self.shared)
        self.assertEqual([e['generation'] for e in events], [head['generation'], tail['generation']])
        # Remove an outbox row in this disposable registry to simulate a missing event.
        with closing(sqlite3.connect(self.shared)) as con, con:
            con.execute('DELETE FROM seap_queue_events WHERE generation=?', (tail['generation'],))
        before = self.shared.read_bytes()
        self.assertEqual(self.cli('resource-queue', 'reconcile')['missing_generations'], [tail['generation']])
        self.assertEqual(self.shared.read_bytes(), before)
        self.assertEqual(self.cli('resource-queue', 'reconcile', '--apply')['missing_generations'], [tail['generation']])
        self.assertEqual(self.cli('resource-queue', 'reconcile', '--apply')['missing_generations'], [])
        recovered, = resource_queue.events(self.shared, after=events[-1]['id'])
        self.assertEqual(recovered['ticket'], 'ticket-2')

    def test_simultaneous_enqueue_and_same_ticket_claim(self):
        linked = self.linked()
        barrier = Barrier(2, timeout=10)

        def enqueue(pair):
            owner, project = pair
            barrier.wait()
            return self.request(owner, owner, '--apply', project=project)

        with ThreadPoolExecutor(2) as workers:
            requests = sorted(workers.map(enqueue, [('first', self.root), ('second', linked)]),
                              key=lambda row: row['generation'])
        head, tail = requests
        self.assertEqual([e['ticket'] for e in resource_queue.events(self.shared)], [head['ticket']])

        def claim(run):
            barrier.wait()
            try:
                flow.reserve(db, head['owner'], ['assets'], ['Assets'], ['build'], 3, base='fixture-base',
                             run=run, shared=self.shared, tickets=[head['ticket']], checkout=head['checkout'])
                return run
            except ValueError as exc:
                self.assertIn('WAIT', str(exc))
                return None

        db = Path(head['checkout']) / '.seap/state/claims.db'
        db.parent.mkdir()
        with ThreadPoolExecutor(2) as workers:
            outcomes = list(workers.map(claim, ['run-a', 'run-b']))
        winner, = filter(None, outcomes)
        self.assertEqual(self.rows('SELECT run FROM active_claims'), [(winner,)])
        self.assertEqual(self.rows('SELECT run FROM slots'), [(winner,)])
        self.assertEqual(self.rows('SELECT run FROM seap_queue_requests ORDER BY generation'), [(winner,), (None,)])
        self.assertFalse(resource_queue.ready(self.shared, tail['ticket'], tail['owner'], 'build'))

    def test_attached_claim_and_release_rollback_with_retry(self):
        self.request('first', 'ticket-1', '--apply')
        self.request('second', 'ticket-2', '--apply')
        db = self.root / '.seap/state/claims.db'
        db.parent.mkdir()
        base = self.git('rev-parse', 'HEAD')

        def reserve():
            flow.reserve(db, 'first', ['assets'], ['Assets'], ['build'], 3, base=base, run='run-1',
                         shared=self.shared, tickets=['ticket-1'], checkout=str(self.root))

        def release():
            flow.release(db, 'first', 'run-1', self.shared, project=self.root, process_exit='fixture:exited')

        consume = resource_queue.consume
        emit = resource_queue.report_release

        def fail_after(write):
            def fail(*args):
                write(*args)
                raise sqlite3.OperationalError('injected after final write')
            return fail

        with patch.object(resource_queue, 'consume', side_effect=fail_after(consume)):
            with self.assertRaisesRegex(sqlite3.OperationalError, 'injected after final write'):
                reserve()
        self.assertEqual(self.rows('SELECT * FROM slots'), [])
        self.assertEqual(self.rows('SELECT * FROM active_claims'), [])
        self.assertEqual(self.rows('SELECT * FROM claims', db), [])
        self.assertTrue(resource_queue.ready(self.shared, 'ticket-1', 'first', 'build'))
        reserve()
        before = resource_queue.events(self.shared)
        with patch.object(resource_queue, 'report_release', side_effect=fail_after(emit)):
            with self.assertRaisesRegex(sqlite3.OperationalError, 'injected after final write'):
                release()
        self.assertEqual(self.rows('SELECT run FROM slots'), [('run-1',)])
        self.assertEqual(self.rows('SELECT run FROM active_claims'), [('run-1',)])
        self.assertEqual(self.rows('SELECT owner FROM claims', db), [('first',)])
        self.assertEqual(self.rows('SELECT * FROM seap_queue_releases'), [])
        self.assertEqual(resource_queue.events(self.shared), before)
        self.assertFalse(resource_queue.ready(self.shared, 'ticket-2', 'second', 'build'))
        release()
        self.assertEqual(self.rows('SELECT owner FROM claims', db), [])
        self.assertTrue(resource_queue.ready(self.shared, 'ticket-2', 'second', 'build'))
        self.assertEqual([e['ticket'] for e in resource_queue.events(self.shared, after=before[-1]['id'])], ['ticket-2'])

    def test_wal_local_claim_fails_closed_without_consuming_ticket(self):
        self.request('first', 'ticket-1', '--apply')
        db = self.root / '.seap/state/claims.db'
        db.parent.mkdir()
        with closing(sqlite3.connect(db)) as con, con:
            flow.prepare_registry(con, 'main', db, flow.LOCAL_SCHEMA)
        self.assertEqual(self.rows('PRAGMA journal_mode=WAL', db), [('wal',)])
        self.claim('first', '--queue-ticket', 'ticket-1', code=2, error='SQLite rollback journals')
        self.assertTrue(resource_queue.ready(self.shared, 'ticket-1', 'first', 'build'))
        self.assertEqual(self.rows('SELECT * FROM claims', db), [])
        self.assertEqual(self.rows('SELECT * FROM slots'), [])
