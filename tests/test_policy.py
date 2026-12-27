import json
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

from pipeline import flow


class Policy(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.call('init', '--apply')

    def call(self, *args, code=0, project=True, error=None):
        prefix = ['--project', str(self.root)] if project else []
        result = subprocess.run([sys.executable, '-B', '-m', 'pipeline', *prefix, *args],
                                text=True, capture_output=True)
        self.assertEqual(code, result.returncode, result.stdout + result.stderr)
        if error is not None:
            self.assertIn(error, result.stderr)
        return result.stdout

    def test_policy(self):
        batch = ['batch', '--tasks', 'a', 'b', '--ready', 'a', 'b']
        self.call(*batch, project=False, code=2)
        self.call(*batch)
        self.call('batch', '--tasks', 'a', 'b', 'c', 'd', '--ready', 'a', 'b', 'c', 'd', code=2)
        flags = self.root / '.seap/features.toml'
        flags.write_bytes(flags.read_bytes().replace(b'build_batching = true', b'build_batching = false'))
        self.call(*batch, code=2)
        flags.unlink()
        self.call(*batch, code=2)

    def git(self, *args):
        return subprocess.check_output(['git', '-C', str(self.root), '-c', 'user.name=Fixture',
                                        '-c', 'user.email=fixture@example.org', *args], text=True).strip()

    def test_candidate(self):
        self.git('init', '-q')
        self.git('config', 'core.autocrlf', 'false')
        self.git('add', '.')
        self.git('commit', '-qm', 'fixture')
        plan = json.loads(Path('docs/examples/plan.json').read_bytes())
        plan.update(commit=self.git('rev-parse', 'HEAD'), tree=self.git('rev-parse', 'HEAD^{tree}'))
        f = self.root / '.seap/state/plan.json'
        f.parent.mkdir(exist_ok=True)
        f.write_text(json.dumps(plan))
        stamp = self.call('pin', f).strip()
        data = json.loads(Path('docs/examples/report.json').read_bytes())
        for phase in ('review', 'build', 'qa'):
            data[phase]['plan'] = stamp
        data['results']['ImportThenExport'] = 'PASS'
        result = f.with_name('report.json')
        result.write_text(json.dumps(data))
        args = ['verify', '--plan', f, '--report', result, '--approved-pin', stamp]
        self.assertIn('PASS', self.call(*args))
        from unittest.mock import patch
        from pipeline import candidate
        self.assertTrue(hasattr(candidate, 'stamp'))
        with patch('pipeline.candidate.distribution', return_value='d'*64):
            self.assertNotEqual(candidate.stamp(self.root, plan), stamp)
        (self.root / 'late.txt').touch()
        self.call(*args, code=2)
        self.git('add', 'late.txt')
        self.git('commit', '-qm', 'changed')
        self.call(*args, code=2)

    def test_scope(self):
        self.git('init', '-q')
        self.git('add', '.')
        self.git('commit', '-qm', 'baseline')
        claim = ['claim', 'task', '--domains', 'Record import', '--paths']
        self.call(*claim, 'Other', code=2)
        receipt = json.loads(self.call(*claim, 'src/Import'))
        self.assertIn('import', receipt['tags'])
        args = ['audit', 'task', '--run', receipt['run']]
        self.call(*args)
        (self.root / 'Other').touch()
        self.assertIn('Other', self.call(*args, code=1))
        self.call('release', 'task', '--run', 'wrong', code=2)
        self.call('release', 'task', '--run', receipt['run'])

    def linked_checkout(self, *, parallel=True):
        if not parallel:
            flags = self.root / '.seap/features.toml'
            flags.write_bytes(flags.read_bytes().replace(b'parallel_writes = true', b'parallel_writes = false'))
        self.git('init', '-q')
        self.git('config', 'core.autocrlf', 'false')
        self.git('add', '.')
        self.git('commit', '-qm', 'base')
        linked = tempfile.TemporaryDirectory()
        self.addCleanup(linked.cleanup)
        second = Path(linked.name) / 'second'
        self.git('worktree', 'add', '-q', '--detach', str(second))
        return second

    def test_isolated_branches_share_slots_not_paths(self):
        primary = self.root
        second = self.linked_checkout(parallel=False)
        args = ['--isolated', '--domains', 'Record import', '--paths', 'src/Import']
        self.call('claim', 'a', *args, code=2, error='linked worktree')
        self.root = second
        self.call('claim', 'a', *args, code=2, error='named branch')
        self.git('switch', '-qc', 'first')
        first = json.loads(self.call('claim', 'a', *args, '--resources', 'build'))
        self.call('claim', 'other', *args, code=2, error='WAIT')
        self.call('claim', 'other', '--domains', 'Record export', '--paths', 'src/Export',
                  code=2, error='checkout already reserved')
        third = second.parent / 'third'
        self.git('worktree', 'add', '-qb', 'second', str(third))
        self.root = third
        self.call('claim', 'b', *args, '--resources', 'build', code=2, error='repository resource build')
        run = json.loads(self.call('claim', 'b', *args, '--resources', 'runtime'))
        self.call('release', 'b', '--run', run['run'])
        self.root = second
        self.call('release', 'a', '--run', first['run'])
        self.root = primary

    def test_concurrent_first_claims_share_one_slot(self):
        second = self.linked_checkout()
        third = second.parent / 'third'
        self.git('worktree', 'add', '-qb', 'third', str(third))
        shared = self.root / '.git/seap-resources.db'
        dbs = [root / '.seap/state/claims.db' for root in (second, third)]
        self.assertFalse(any(db.exists() for db in [shared, *dbs]))
        for db in dbs:
            db.parent.mkdir()
        barrier = Barrier(2, timeout=10)
        attach = flow.attach

        def synchronized_attach(con, path):
            attach(con, path)
            barrier.wait()

        def claim(i):
            try:
                flow.reserve(dbs[i], f'writer{i}', ['import'], ['src/Import'], ['build'], 3,
                             run=f'run{i}', shared=shared, isolated=[f'checkout:{i}'])
            except ValueError as exc:
                self.assertIn('WAIT: repository resource build', str(exc))
                return False
            return True

        with patch.object(flow, 'attach', side_effect=synchronized_attach), ThreadPoolExecutor(2) as workers:
            results = list(workers.map(claim, range(2)))
        self.assertEqual(results.count(True), 1)
        winner = results.index(True)
        with closing(sqlite3.connect(shared)) as con:
            self.assertEqual(con.execute('SELECT name, run FROM slots').fetchall(), [('build', f'run{winner}')])
            self.assertEqual(con.execute('SELECT owner, run FROM active_claims').fetchall(),
                             [(f'writer{winner}', f'run{winner}')])
        for i, db in enumerate(dbs):
            with closing(sqlite3.connect(db)) as con:
                self.assertEqual(con.execute('SELECT owner FROM claims').fetchall(),
                                 [(f'writer{i}',)] if i == winner else [])
        flow.release(dbs[winner], f'writer{winner}', f'run{winner}', shared)

    def test_first_claim_rolls_back_after_all_inserts(self):
        db = self.root / 'local.db'
        shared = self.root / 'shared.db'
        connect = sqlite3.connect

        class FailAfterReceipt(sqlite3.Connection):
            def execute(self, sql, *args):
                cursor = super().execute(sql, *args)
                if sql.startswith('INSERT INTO claims '):
                    raise sqlite3.OperationalError('injected after receipt write')
                return cursor

        with patch.object(sqlite3, 'connect', side_effect=lambda db: connect(db, factory=FailAfterReceipt)):
            with self.assertRaisesRegex(sqlite3.OperationalError, 'injected after receipt write'):
                flow.reserve(db, 'writer', ['import'], ['src/Import'], ['build', 'runtime'], 3,
                             run='first', shared=shared)
        for path, tables in ((db, ('claims',)), (shared, ('active_claims', 'slots'))):
            with closing(connect(path.as_uri() + '?mode=ro', uri=True)) as con:
                for table in tables:
                    self.assertEqual(con.execute(f'SELECT * FROM {table}').fetchall(), [])
        flow.reserve(db, 'writer', ['import'], ['src/Import'], ['build', 'runtime'], 3, run='retry', shared=shared)
        flow.release(db, 'writer', 'retry', shared)

    def test_reserve_does_not_repair_partial_shared_schema(self):
        db = self.root / 'local.db'
        shared = self.root / 'shared.db'
        with closing(sqlite3.connect(shared)) as con:
            con.execute('CREATE TABLE slots (name TEXT PRIMARY KEY, run TEXT)')
        before = shared.read_bytes()
        with self.assertRaisesRegex(ValueError, 'Invalid claim registry schema: repository.active_claims'):
            flow.reserve(db, 'writer', ['import'], ['src/Import'], ['build'], 3, run='first', shared=shared)
        self.assertEqual(shared.read_bytes(), before)

    def test_shared_tag_without_resources(self):
        primary = self.root
        second = self.linked_checkout()
        claim = ['claim', 'a', '--domains', 'Record import', '--paths', 'src/Import']
        receipt = json.loads(self.call(*claim))
        self.assertEqual([], receipt['resources'])
        other = ['claim', 'b', '--domains', 'Record import', '--paths', 'src/Input']
        self.root = second
        self.call(*other, code=2, error='WAIT: held by a')
        self.call('release', 'a', '--run', receipt['run'], code=2)
        independent = json.loads(self.call('claim', 'c', '--domains', 'Record export',
                                           '--paths', 'src/Export'))
        self.assertEqual([], independent['resources'])
        self.call('release', 'c', '--run', independent['run'])
        self.root = primary
        self.call('release', 'a', '--run', receipt['run'])
        self.root = second
        self.call(*other)

    def test_shared_path_without_resources(self):
        primary = self.root
        settings = primary / 'docs/task-compass.md'
        settings.write_bytes(settings.read_bytes().replace(b'src/Export', b'src/import/Details'))
        second = self.linked_checkout()
        args = ['--domains', 'Record export', '--paths', 'src/import/Details']
        run = json.loads(self.call('claim', 'a', *args))['run']
        self.root = second
        other = ['claim', 'b', '--domains', 'Record import', '--paths', 'src/Import']
        self.call(*other, code=2, error='WAIT: held by a')
        self.root = primary
        self.call('release', 'a', '--run', run)
        self.root = second
        self.call(*other)

    def test_shared_capacity_without_resources(self):
        primary = self.root
        second = self.linked_checkout(parallel=False)
        flags = primary / '.seap/features.toml'
        existing = flags.read_bytes() + b'\n# Keep the project setting.\n'
        flags.write_bytes(existing)
        self.call('init', '--apply')
        self.assertEqual(flags.read_bytes(), existing)
        run = json.loads(self.call('claim', 'a', '--domains', 'Record import',
                                   '--paths', 'src/Import'))['run']
        other = ['claim', 'b', '--domains', 'Record export', '--paths', 'src/Export']
        self.root = second
        self.call(*other, code=2, error='WAIT: capacity reached')
        flags = second / '.seap/features.toml'
        flags.write_bytes(flags.read_bytes().replace(b'parallel_writes = false', b'parallel_writes = true'))
        self.call(*other, code=2, error='WAIT: capacity reached')
        self.root = primary
        self.call('release', 'a', '--run', run)
        self.root = second
        self.call(*other)

    def test_shared_resource(self):
        primary = self.root
        second = self.linked_checkout()
        run = json.loads(self.call('claim', 'a', '--domains', 'Record import', '--paths',
                                   'src/Import', '--resources', 'build'))['run']
        other = ['claim', 'b', '--domains', 'Record export', '--paths', 'src/Export', '--resources']
        self.root = second
        self.call(*other, 'artifact', 'build', code=2, error='WAIT: repository resource build')
        run_b = json.loads(self.call(*other, 'artifact'))['run']
        self.call('release', 'b', '--run', run, code=2, error='Unknown or stale claim')
        self.root = primary
        self.call('release', 'a', '--run', run)
        self.root = second
        self.call('release', 'b', '--run', run_b)
        self.call(*other, 'build')

    def test_shared_release_rolls_back_on_slot_mismatch(self):
        primary = self.root
        second = self.linked_checkout()
        run = json.loads(self.call('claim', 'a', '--domains', 'Record import', '--paths',
                                   'src/Import', '--resources', 'build', 'editor'))['run']
        # Inject a missing slot; all claim, audit and release checks use the CLI.
        with closing(sqlite3.connect(primary / '.git/seap-resources.db')) as con:
            with con:
                con.execute("DELETE FROM slots WHERE name='editor'")
            self.call('release', 'a', '--run', run, code=2, error='Shared claims changed')
            self.call('audit', 'a', '--run', run)
            self.root = second
            overlap = ['claim', 'b', '--domains', 'Record import', '--paths', 'src/Input']
            self.call(*overlap, code=2, error='WAIT: held by a')
            self.call('claim', 'c', '--domains', 'Record export', '--paths', 'src/Export',
                      '--resources', 'build', code=2, error='WAIT: repository resource build')
            self.call('claim', 'c', '--domains', 'Record export', '--paths', 'src/Export',
                      '--resources', 'editor', code=2, error='WAIT: repository resource editor')
            with con:
                con.execute("INSERT INTO slots VALUES ('editor', ?)", (run,))
        self.root = primary
        self.call('release', 'a', '--run', run)
        self.root = second
        self.call(*overlap, '--resources', 'build', 'editor')

    def test_nested_worktree_claim_requires_root(self):
        primary = self.root
        self.root = primary / 'Game'
        self.root.mkdir()
        (self.root / 'Example.uproject').write_text('{}')
        self.call('init', '--apply')
        self.root = primary
        self.git('init', '-q')
        self.git('add', '.')
        self.git('commit', '-qm', 'nested project')
        secondary = primary / 'linked'
        self.git('worktree', 'add', '-q', '--detach', str(secondary))
        for checkout in (primary, secondary):
            with self.subTest(checkout=checkout):
                self.root = checkout / 'Game'
                self.call('claim', 'writer', '--domains', 'Record import', '--paths', 'src/Import',
                          code=2, error='Claims require the Git worktree root')
                self.assertFalse((self.root / '.seap/state/claims.db').exists())
        self.assertFalse((primary / '.git/seap-resources.db').exists())

    def test_invalid_route_at_claim(self):
        config = self.root / 'docs/task-compass.md'
        initial = config.read_bytes()
        self.assertIn(b'src/Import', initial)
        config.write_bytes(initial.replace(b'src/Import', b'src/Import/'))
        self.call('claim', 'task', '--domains', 'Record import', '--paths', 'src/Import', code=2)
        config.write_bytes(initial)
        self.call('batch', '--tasks', 'a', '--ready', 'a')

    def test_estimate(self):
        self.assertIn('estimate', self.call('workspace', 'ordinary', '--active', '0', code=1))
