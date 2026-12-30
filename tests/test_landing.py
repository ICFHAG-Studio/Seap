"""Disposable landing fixtures; never point these tests at a real Git project."""
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from dataclasses import asdict, replace
from pathlib import Path
from unittest.mock import patch

from pipeline import coordination, landing
from pipeline.config import DEFAULTS, ROOT
from test_coordination_host import FileHost


class Interrupted(BaseException):
    pass


def git(root, *args):
    result = subprocess.run(['git', '-C', str(root), *args], check=True, capture_output=True)
    return result.stdout.decode().strip()


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def db(path, definitions):
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as con, con:
        for statement in definitions:
            con.execute(statement)


def snapshot(root):
    return {p.relative_to(root).as_posix(): digest(p) if p.is_file() else None for p in root.rglob('*')}


@unittest.skipUnless(shutil.which('git'), 'Git is required')
class LandingTest(unittest.TestCase):
    def setUp(self):
        tmp = os.environ.get('TMPDIR') or tempfile.gettempdir()
        self.assertTrue(Path(tmp).is_absolute() and Path(tmp).is_dir(), 'Set TMPDIR to your disposable store')
        self.lab = Path(self.enterContext(tempfile.TemporaryDirectory(prefix='seap-land-', dir=tmp))).resolve()
        self.target = self.lab / 'primary'
        self.source = self.lab / 'candidate'
        self.storage = self.lab / 'storage'
        self.storage.mkdir()
        self.target.mkdir()
        self.adjacent = self.lab / 'adjacent.txt'
        self.adjacent.write_bytes(b'notes outside all worktrees')
        git(self.target, 'init', '--initial-branch=main')
        git(self.target, 'config', 'user.name', 'Fixture')
        git(self.target, 'config', 'user.email', 'fixture@example.invalid')
        git(self.target, 'config', 'core.autocrlf', 'false')
        git(self.target, 'config', 'commit.gpgsign', 'false')
        git(self.target, 'config', 'core.hooksPath', '/dev/null')
        (self.target / '.gitignore').write_text('/.seap/state/\n/logs/\n/cache/\n', encoding='utf-8')
        (self.target / '.seap').mkdir()
        for file in ('seap.toml', 'features.toml'):
            contents = (DEFAULTS / file).read_bytes().replace(b'min_free_gib = 30', b'min_free_gib = 0')
            (self.target / '.seap' / file).write_bytes(contents)
        (self.target / 'version.txt').write_bytes(b'base\n')
        git(self.target, 'add', '.')
        git(self.target, 'commit', '-m', 'base')
        self.base, self.base_tree = git(self.target, 'rev-parse', 'HEAD', 'HEAD^{tree}').splitlines()
        git(self.target, 'worktree', 'add', '-b', 'candidate', str(self.source))
        (self.source / 'version.txt').write_bytes(b'verified\n')
        git(self.source, 'add', '.')
        git(self.source, 'commit', '-m', 'candidate')
        self.commit, self.tree = git(self.source, 'rev-parse', 'HEAD', 'HEAD^{tree}').splitlines()
        self.private = Path(git(self.source, 'rev-parse', '--absolute-git-dir'))
        self.alloc = landing.registration(self.source, self.private)
        primary_id = landing.registration(self.target, self.target / '.git', primary=True)
        self.report = self.storage / f'land-{self.alloc}.jsonl'
        self.request = self.storage / 'request.json'
        self.reservation = self.storage / 'landing-reservation.json'
        self.source_db = self.source / '.seap/state/claims.db'
        self.live_db = self.target / '.seap/state/claims.db'
        self.archive_db = self.live_db.with_name(f'claims.{self.alloc}.db')
        self.archive = self.live_db.parent / 'archive' / self.alloc
        schema = ['CREATE TABLE claims (owner TEXT PRIMARY KEY, payload TEXT)']
        db(self.source_db, schema)
        db(self.live_db, [*schema, 'CREATE TABLE keep_me (notes TEXT)', "INSERT INTO keep_me VALUES ('private')"])
        self.live_bytes = self.live_db.read_bytes()
        self.source_bytes = self.source_db.read_bytes()
        self.transcript = self.source / 'logs/session.txt'
        self.transcript.parent.mkdir()
        self.transcript.write_bytes(b'approved synthetic transcript\n')
        self.tr_bytes = self.transcript.read_bytes()
        self.plan = dict(schema=1, commit=self.commit, tree=self.tree, engine='Python', target='fixture',
                         tasks={'one': ['test']}, interactions=[])
        pin = landing.candidate.stamp(self.source, self.plan)
        binary = 'a' * 64
        report = dict(review=dict(plan=pin, verdict='APPROVE'), ready=['one'],
                      build=dict(plan=pin, status='PASS', binary=binary, engine='Python', target='fixture'),
                      qa=dict(plan=pin, binary=binary), results={'test': 'PASS'}, incidents=[])
        exe = Path(sys.executable).resolve()
        self.exe = exe
        if exe.stat().st_nlink != 1:
            self.exe = self.lab / exe.name
            shutil.copy2(exe, self.exe)
        self.count = self.storage.parent / 'check-count.txt'
        code = ('from pathlib import Path; import sys; '
                'assert Path("version.txt").read_bytes() == b"verified\\n"; '
                'with_file = Path(sys.argv[1]); '
                'with_file.write_bytes((with_file.read_bytes() if with_file.exists() else b"") + b"check\\n")')
        self.data = dict(schema=1, storage=self.storage.as_posix(), primary=self.target.as_posix(),
                         primary_registration=primary_id,
                         authority=dict(owner='fixture owner', authorization='fixture:approved',
                                        target_reservation='fixture:exclusive', consumer_release='fixture:stopped',
                                        coordination_release='fixture:paused', preservation_review='fixture:sanitized'),
                         source=dict(root=self.source.as_posix(), branch='refs/heads/candidate', registration=self.alloc),
                         target=dict(root=self.target.as_posix(), branch='refs/heads/main', commit=self.base,
                                     tree=self.base_tree, registration=primary_id),
                         plan=self.plan, evidence=report, approved_pin=pin, wait_stores=[],
                         transcripts={'logs/session.txt': dict(size=len(self.tr_bytes), sha256=digest(self.transcript))},
                         checks=[dict(id='checked actual target', argv=[self.exe.as_posix(), '-B', '-c', code,
                                                                        str(self.count)],
                                      sha256=digest(self.exe), timeout_seconds=20)],
                         disk=dict(target_bytes=1024 * 1024, reserved_bytes=0))
        self.approve()

    def approve(self):
        self.request.write_text(json.dumps(self.data), encoding='utf-8')
        self.approval = digest(self.request)
        self.reservation.write_text(json.dumps(dict(approved_request=self.approval, **self.data['authority'])),
                                    encoding='utf-8')

    def land(self, *, apply=True, expect='LANDED'):
        result = landing.land(self.target, self.request, self.approval, apply=apply)
        self.assertEqual(result['status'], expect, result)
        return result

    def refused(self, message, *, premerge=True):
        result = self.land(expect='BLOCKED')
        self.assertIn(message, result['reason'])
        self.assertTrue(self.source.is_dir())
        self.assertEqual(self.live_db.read_bytes(), self.live_bytes)
        if premerge:
            self.assertEqual(git(self.target, 'rev-parse', 'HEAD'), self.base)
        return result

    def expect_cleanup(self):
        self.assertEqual(git(self.target, 'rev-parse', 'HEAD', 'HEAD^{tree}').splitlines(), [self.commit, self.tree])
        self.assertEqual(git(self.target, 'rev-parse', 'refs/heads/candidate'), self.commit)
        self.assertNotIn(self.source.as_posix(), git(self.target, 'worktree', 'list', '--porcelain'))
        self.assertFalse(self.source.exists())
        self.assertFalse(self.private.exists())
        self.assertEqual(self.archive_db.read_bytes(), self.source_bytes)
        self.assertEqual((self.archive / 'logs/session.txt').read_bytes(), self.tr_bytes)
        self.assertEqual(self.live_db.read_bytes(), self.live_bytes)
        self.assertEqual(self.adjacent.read_bytes(), b'notes outside all worktrees')
        self.assertEqual(self.count.read_bytes(), b'check\n')
        self.assertFalse((self.archive / '.landing-copy').exists())
        manifest = json.loads((self.archive / 'manifest.json').read_bytes())
        self.assertEqual(manifest['approved_request'], self.approval)
        self.assertEqual(manifest['commit'], self.commit)
        self.assertEqual({x['sha256'] for x in manifest['files']},
                         {digest(self.archive_db), digest(self.archive / 'logs/session.txt')})

    def test_cli_preview_has_no_writes_then_apply_and_readback(self):
        before = snapshot(self.lab)
        args = [sys.executable, '-B', '-m', 'pipeline', '--project', str(self.target),
                'land', str(self.request), '--approved-request', self.approval]
        preview = subprocess.run(args, cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(preview.returncode, 0, (preview.stdout, preview.stderr))
        self.assertEqual(json.loads(preview.stdout)['status'], 'PREVIEW')
        self.assertEqual(snapshot(self.lab), before)
        applied = subprocess.run([*args, '--apply'], cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(applied.returncode, 0, (applied.stdout, applied.stderr))
        self.assertTrue(json.loads(applied.stdout)['source_removed'])
        self.expect_cleanup()
        done = snapshot(self.lab)
        self.land()
        self.assertEqual(snapshot(self.lab), done)

    def test_stock_nonforced_remove_loses_ignored_evidence_negative_control(self):
        self.assertNotEqual(git(self.target, 'rev-parse', 'HEAD'), self.commit)
        git(self.target, 'worktree', 'remove', '--', str(self.source))
        self.assertFalse(self.transcript.exists())
        self.assertFalse(self.archive_db.exists())
        self.assertEqual(git(self.target, 'rev-parse', 'refs/heads/candidate'), self.commit)

    def test_restart_after_merge_does_not_repeat_merge(self):
        original = landing.git
        calls = []

        def interrupt(root, *args, **kwargs):
            calls.append(args)
            result = original(root, *args, **kwargs)
            if args[0] == 'merge':
                raise Interrupted()
            return result

        with patch.object(landing, 'git', interrupt), self.assertRaises(Interrupted):
            self.land()
        self.assertTrue(self.report.is_file())
        self.assertTrue(self.transcript.is_file())
        self.refuse_other_controller(self.report.read_bytes())
        with patch.object(landing, 'git', interrupt):
            self.land()
        self.assertEqual([args for args in calls if args[0] == 'merge'], [
            ('merge', '--ff-only', '--no-autostash', '--no-overwrite-ignore', self.commit)])
        self.assertEqual([args for args in calls if args[:2] == ('worktree', 'remove')], [
            ('worktree', 'remove', '--', str(self.source))])
        self.expect_cleanup()

    def test_restart_after_first_link_and_torn_journal_record(self):
        original = os.link

        def interrupt(*args, **kwargs):
            original(*args, **kwargs)
            raise Interrupted()

        with patch.object(landing.os, 'link', interrupt), self.assertRaises(Interrupted):
            self.land()
        with self.report.open('ab') as report:
            report.write(b'{"sequence":')
        self.assertEqual(self.archive_db.read_bytes(), self.source_bytes)
        self.assertEqual(self.transcript.read_bytes(), self.tr_bytes)
        self.assertEqual(self.count.read_bytes(), b'check\n')
        self.land()
        self.expect_cleanup()

    def test_partial_copy_restarts_only_its_owned_staging_file(self):
        def interrupt(source, sink, **kwargs):
            sink.write(source.read(12))
            raise Interrupted()

        with patch.object(landing.shutil, 'copyfileobj', interrupt), self.assertRaises(Interrupted):
            self.land()
        self.assertEqual((self.archive / '.landing-copy/0.part').stat().st_size, 12)
        self.assertFalse(self.archive_db.exists())
        self.assertEqual(self.source_db.read_bytes(), self.source_bytes)
        self.land()
        self.expect_cleanup()

    def test_similar_bytes_are_not_ownership_and_link_race_keeps_source(self):
        def race(src, dst, **kwargs):
            with dst.open('xb') as stream:
                stream.write(src.read_bytes())
            raise FileExistsError('racing publication')

        with patch.object(landing.os, 'link', race):
            self.refused('racing publication', premerge=False)
        self.assertEqual(self.archive_db.read_bytes(), self.source_bytes)
        self.refused('Unowned', premerge=False)
        self.assertEqual(self.archive_db.read_bytes(), self.source_bytes)

    def test_occupied_destination_is_not_adopted(self):
        self.archive_db.write_bytes(self.source_bytes)
        self.refused('occupied destination')
        self.assertFalse(self.report.exists())
        self.assertEqual(self.archive_db.read_bytes(), self.source_bytes)

    def test_zero_byte_private_db_is_not_a_receipt(self):
        self.source_db.write_bytes(b'')
        self.refused('SQLite')

    def test_active_wal_and_wal_header_without_sidecars(self):
        with closing(sqlite3.connect(self.source_db)) as con:
            self.assertEqual(con.execute('PRAGMA journal_mode=WAL').fetchone(), ('wal',))
            con.execute('INSERT INTO claims VALUES (\'a\', \'b\')')
            self.assertTrue(self.source_db.with_name('claims.db-wal').exists())
            self.refused('Unknown ignored')
        self.assertFalse(self.source_db.with_name('claims.db-wal').exists())
        self.refused('rollback-format SQLite')

    def test_exclusive_sqlite_write_activity_and_nonempty_claims(self):
        with closing(sqlite3.connect(self.source_db)) as con:
            con.execute('BEGIN IMMEDIATE')
            self.refused('locked')
            con.execute("INSERT INTO claims VALUES ('active', '{}')")
            con.commit()
        self.refused('Active local claims')

    def test_altered_transcript_and_unknown_ignored_paths(self):
        self.transcript.write_bytes(b'drift!')
        self.refused('Altered transcript')
        self.transcript.write_bytes(self.tr_bytes)
        decoy = self.transcript.with_name('extra.txt')
        decoy.write_bytes(b'unknown')
        self.refused('Unknown ignored')
        decoy.unlink()
        (self.source / 'cache').mkdir()
        self.refused('Unknown ignored')

    def test_dirty_hidden_flags_and_locked_worktrees(self):
        git(self.source, 'update-index', '--assume-unchanged', 'version.txt')
        (self.source / 'version.txt').write_bytes(b'dirty hidden data')
        self.refused('hidden flags')
        git(self.source, 'update-index', '--no-assume-unchanged', 'version.txt')
        self.refused('Dirty worktree')
        (self.source / 'version.txt').write_bytes(b'verified\n')
        git(self.target, 'worktree', 'lock', str(self.source))
        self.refused('locked')

    def test_reservation_change_and_missing_evidence_refuse(self):
        self.reservation.write_text('{}', encoding='utf-8')
        self.refused('reservation or release proof changed')
        self.data['evidence']['results'] = {}
        self.approve()
        self.refused('NOT RUN')

    def test_target_moves_before_and_after_check(self):
        git(self.target, 'commit', '--allow-empty', '-m', 'unapproved target')
        self.refused('Target commit or tree changed', premerge=False)
        self.assertFalse(self.report.exists())
        # New independent approval of an observed base for the second scenario.
        git(self.target, 'update-ref', 'refs/heads/main', self.base)
        check = self.data['checks'][0]
        check['argv'][3] += '; Path("version.txt").write_bytes(b"post-check drift")'
        self.approve()
        self.refused('Dirty worktree', premerge=False)
        self.assertFalse(self.archive.exists())
        self.assertTrue(self.transcript.is_file())

    def test_source_reuse_same_path_branch_and_commit_refuses(self):
        original = landing.git

        def interrupt(root, *args, **kwargs):
            result = original(root, *args, **kwargs)
            if args[0] == 'merge':
                raise Interrupted()
            return result

        with patch.object(landing, 'git', interrupt), self.assertRaises(Interrupted):
            self.land()
        git(self.target, 'worktree', 'remove', '--', str(self.source))
        git(self.target, 'worktree', 'add', str(self.source), 'candidate')
        self.refused('allocation changed', premerge=False)

    def test_nonforced_removal_refusal_keeps_source_and_archives(self):
        original = landing.git

        def dirty_at_remove(root, *args, **kwargs):
            if args[:2] == ('worktree', 'remove'):
                self.assertEqual(args, ('worktree', 'remove', '--', str(self.source)))
                (self.source / 'late-untracked.txt').write_bytes(b'not disposable')
            return original(root, *args, **kwargs)

        with patch.object(landing, 'git', dirty_at_remove):
            self.refused('worktree failed', premerge=False)
        self.assertEqual(self.archive_db.read_bytes(), self.source_bytes)
        self.assertEqual(self.transcript.read_bytes(), self.tr_bytes)
        self.refused('Dirty worktree', premerge=False)

    def test_readback_after_interrupted_remove(self):
        original = landing.git
        removes = []

        def interrupt(root, *args, **kwargs):
            result = original(root, *args, **kwargs)
            if args[:2] == ('worktree', 'remove'):
                removes.append(args)
                raise Interrupted()
            return result

        with patch.object(landing, 'git', interrupt):
            with self.assertRaises(Interrupted):
                self.land()
            self.assertFalse(self.source.exists())
            self.assertFalse(self.private.exists())
            retiring = self.report.read_bytes()
            self.assertEqual(json.loads(retiring.splitlines()[-1])['state']['status'], 'RETIRING')
            self.refuse_other_controller(retiring)
            self.land(apply=False, expect='PREVIEW')
            self.assertEqual(self.report.read_bytes(), retiring)
            self.assertTrue(self.land()['source_removed'])
            done = self.report.read_bytes()
            self.assertTrue(done.startswith(retiring))
            added, = done[len(retiring):].splitlines()
            self.assertEqual(json.loads(added)['state']['status'], 'LANDED')
            self.refuse_other_controller(done)
            self.land()
            self.assertEqual(self.report.read_bytes(), done)
        self.assertEqual(len(removes), 1)
        self.expect_cleanup()

    def refuse_other_controller(self, journal):
        actual = landing.candidate.distribution()
        other = ('1' if actual[0] != '1' else '2') + actual[1:]
        for apply in (False, True):
            with self.subTest(apply=apply), patch.object(landing.candidate, 'distribution', return_value=other):
                result = self.land(apply=apply, expect='BLOCKED')
                self.assertIn('controller distribution', result['reason'])
                self.assertEqual(self.report.read_bytes(), journal)

    def test_completed_legacy_journal_without_distribution_refuses(self):
        self.land()
        # Recreate the old binding format without damaging the record checksums.
        records = [json.loads(line) for line in self.report.read_bytes().splitlines()]
        for record in records:
            record['binding'].pop('controller_distribution', None)
            del record['checksum']
            record['checksum'] = landing.flow.pin(record)
        legacy = b''.join(json.dumps(record).encode('ascii') + b'\n' for record in records)
        self.report.write_bytes(legacy)
        for apply in (False, True):
            with self.subTest(apply=apply):
                result = self.land(apply=apply, expect='BLOCKED')
                self.assertIn('missing or invalid controller distribution provenance', result['reason'])
                self.assertEqual(self.report.read_bytes(), legacy)

    def test_changed_archived_transcript_and_concurrent_controller_refuse(self):
        original = landing.git

        def interrupt(root, *args, **kwargs):
            if args[:2] == ('worktree', 'remove'):
                raise Interrupted()
            return original(root, *args, **kwargs)

        proof = dict(approved_request=self.approval, **self.data['authority'])
        with landing.reservation(self.reservation, proof, apply=True):
            self.refused('Another landing holds')
        with patch.object(landing, 'git', interrupt), self.assertRaises(Interrupted):
            self.land()
        archived = self.archive / 'logs/session.txt'
        archived.write_bytes(b'changed after copy')
        self.refused('Archive copy changed', premerge=False)
        self.assertEqual(self.transcript.read_bytes(), self.tr_bytes)

    def test_git_markers_claim_slots_tickets_waits_and_disk_refuse(self):
        with patch.object(landing.shutil, 'disk_usage', return_value=shutil._ntuple_diskusage(1000, 999, 1)):
            self.refused('Disk floor')
        (self.private / 'rebase-merge').mkdir()
        self.refused('Git operation')
        (self.private / 'rebase-merge').rmdir()
        shared = self.target / '.git/seap-resources.db'
        db(shared, [f'CREATE TABLE {name} ({schema[0]})'
                    for name, schema in landing.flow.SHARED_SCHEMA.items()]
                   + ["INSERT INTO slots VALUES ('build', 'run')"])
        self.refused('claims or resource slots')
        db(shared, ['DELETE FROM slots', *[f'CREATE TABLE {name} ({schema[0]})'
                                         for name, schema in landing.resource_queue.QUEUE_SCHEMA.items()],
                    "INSERT INTO seap_queue_requests VALUES (1, 'ticket', 'owner', 'build', 'root', 'pending', NULL)"])
        self.refused('Pending resource tickets')
        shared.unlink()
        waits = self.storage / 'waits.db'
        db(waits, [*landing.coordination._SCHEMA, 'PRAGMA user_version=1',
                   f'PRAGMA application_id={landing.coordination._APP_ID}',
                   "INSERT INTO waits (task_key,hold,version,state) VALUES ('t','h',1,'open')"])
        self.data['wait_stores'] = [waits.as_posix()]
        self.approve()
        self.refused('Pending waits')

    def test_superseded_landed_wait_is_only_receipt_history(self):
        waits = self.storage / 'waits.db'
        host_path = self.lab / 'host.json'
        host = FileHost(host_path)
        controller = coordination.Coordination(waits, host)
        a = coordination.HoldRef('project', 'board', 'one', 'hold', 1)
        identity = coordination.Identity(a.project, a.board, a.task, 'original', self.source.as_posix(),
                                         self.commit, self.tree, 'test')
        wait = coordination.Wait(a, identity, 'design', 'strategy', ('standard', 'alternate'))
        answer = coordination.Answer('answer-a', a, coordination.Source('architect', 'signed:fixture'), 'standard')
        host.write(dict(token='0', identity=asdict(identity), holds=[asdict(a)], eligible=True,
                        active=False, blocked=False, deliveries={}, receipts={}, landed_answers=[], result='LANDED'))
        self.assertEqual(controller.park(wait), 'PARKED')
        self.assertEqual(controller.answer(answer), 'ANSWERED')
        self.assertEqual(controller.resume(a), 'AWAITING_RUN')
        operation = controller.status(a).operation

        b = replace(a, version=2)
        claimed = replace(identity, run='claimed-not-started')
        self.assertEqual(controller.park(replace(wait, ref=b, identity=claimed)), 'PARKED')
        self.assertEqual(controller.answer(replace(answer, event='answer-b', ref=b)), 'ANSWERED')
        host.write(dict(host.read(), token='reparked', identity=asdict(claimed), holds=[asdict(b)],
                        eligible=True, active=False, result='STARTED'))
        self.assertEqual(controller.resume(b), 'RESUMED')

        restarted = coordination.Coordination(waits, FileHost(host_path))
        self.assertEqual(restarted.resume(a), 'AWAITING_RUN')
        history = restarted.status(a)
        self.assertEqual((history.state, history.operation, history.receipt, history.actual),
                         ('superseded', operation, 'LANDED', None))
        started = restarted.status(b)
        self.assertEqual((started.state, started.receipt, started.actual),
                         ('resumed', 'STARTED', replace(claimed, run='later')))
        self.assertEqual(restarted.pending(), {'delivery': (), 'resume': (a,)})
        self.assertEqual(len(host.read()['landed_answers']), 2)

        self.data['wait_stores'] = [waits.as_posix()]
        self.approve()
        before = snapshot(self.lab)
        wait_bytes = waits.read_bytes()
        self.land(apply=False, expect='PREVIEW')
        self.assertEqual(snapshot(self.lab), before)
        self.land()
        self.expect_cleanup()
        self.assertEqual(waits.read_bytes(), wait_bytes)
        self.assertEqual(restarted.status(a), history)

    def test_wait_blockers_scan_all_rows_and_declared_stores(self):
        clear = self.storage / 'clear.db'
        waits = self.storage / 'waits.db'
        schema = [*coordination._SCHEMA, 'PRAGMA user_version=1', f'PRAGMA application_id={coordination._APP_ID}']
        db(clear, schema)
        db(waits, [*schema,
                   "INSERT INTO waits (task_key,hold,version,state) VALUES ('one','history',1,'resumed')"])
        self.data['wait_stores'] = [clear.as_posix(), waits.as_posix()]
        self.approve()
        for state, receipt in [('open', 'LANDED'), ('superseded', 'PENDING'), ('retired', None)]:
            with self.subTest(state=state, receipt=receipt):
                with closing(sqlite3.connect(waits)) as con, con:
                    con.execute("INSERT OR REPLACE INTO waits (task_key,hold,version,state,intent,receipt) "
                                "VALUES ('unrelated','other',1,?,'fixture-intent',?)", (state, receipt))
                store_bytes = [path.read_bytes() for path in (clear, waits)]
                preview = self.land(apply=False, expect='BLOCKED')
                self.assertIn('Pending waits', preview['reason'])
                self.refused('Pending waits')
                self.assertEqual((self.target / 'version.txt').read_bytes(), b'base\n')
                self.assertFalse(self.count.exists())
                self.assertEqual([path.read_bytes() for path in (clear, waits)], store_bytes)

    def test_hidden_git_private_file_and_unique_reflog_refuse(self):
        unknown = self.private / 'private-notes.txt'
        unknown.write_bytes(b'private scratch notes')
        self.refused('Unknown private Git worktree data')
        self.assertEqual(unknown.read_bytes(), b'private scratch notes')
        unknown.unlink()
        git(self.source, 'commit', '--allow-empty', '-m', 'private reflog commit')
        git(self.source, 'update-ref', 'HEAD', self.commit)
        self.refused('private reflog commits')

    def test_postcheck_destination_must_still_be_ignored(self):
        # Match the pre-merge rule through info/exclude so this proves the
        # post-merge check sees ignore precedence on the actual target.
        ignore = self.source / '.gitignore'
        ignore.write_text('!/.seap/state/\n/logs/\n/cache/\n', encoding='utf-8')
        git(self.source, 'add', '.gitignore')
        git(self.source, 'commit', '-m', 'change ignore policy')
        exclude = self.target / '.git/info/exclude'
        exclude.write_bytes(exclude.read_bytes() + b'\n/.seap/state/\n')
        # Explicitly ignore the source DB at a deeper level without granting
        # the primary archive names the same exception.
        (self.source / '.seap/.gitignore').write_text('/state/claims.db\n', encoding='utf-8')
        git(self.source, 'add', '.seap/.gitignore')
        git(self.source, 'commit', '-m', 'ignore live receipts only')
        self.commit, self.tree = git(self.source, 'rev-parse', 'HEAD', 'HEAD^{tree}').splitlines()
        self.plan.update(commit=self.commit, tree=self.tree)
        pin = landing.candidate.stamp(self.source, self.plan)
        self.data['approved_pin'] = pin
        for field in ('review', 'build', 'qa'):
            self.data['evidence'][field]['plan'] = pin
        self.approve()
        self.refused('Archive destinations must actually be ignored', premerge=False)
        self.assertEqual(git(self.target, 'rev-parse', 'HEAD'), self.commit)
        self.assertFalse(self.archive_db.exists())

    def test_linked_target_archives_to_primary_without_moving_its_head(self):
        linked = self.lab / 'linked-target'
        git(self.target, 'worktree', 'add', '-b', 'landing-target', str(linked))
        private = Path(git(linked, 'rev-parse', '--absolute-git-dir'))
        self.data['target'].update(root=linked.as_posix(), branch='refs/heads/landing-target',
                                   registration=landing.registration(linked, private))
        self.approve()
        result = landing.land(linked, self.request, self.approval, apply=True)
        self.assertEqual(result['status'], 'LANDED', result)
        self.assertEqual(git(linked, 'rev-parse', 'HEAD'), self.commit)
        self.assertEqual(git(self.target, 'rev-parse', 'HEAD'), self.base)
        self.assertEqual(self.archive_db.read_bytes(), self.source_bytes)
        self.assertEqual(self.live_db.read_bytes(), self.live_bytes)
        self.assertFalse(self.source.exists())


if __name__ == '__main__':
    unittest.main()
