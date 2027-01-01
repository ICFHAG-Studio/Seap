"""Exercise the operator CLI with real, disposable Git and SQLite state."""
from contextlib import closing
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from integrations.hermes.coordination import local, prepare_qa_registry as cli
from pipeline import flow, landing, resource_queue
from pipeline.config import DEFAULTS, ROOT, SETTINGS_FILES


@unittest.skipUnless(shutil.which('git'), 'Git required')
class PrepareQARegistry(unittest.TestCase):
    def setUp(self):
        self.lab = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.env = {k: v for k, v in os.environ.items() if not k.upper().startswith(('GIT_', 'HERMES_'))}
        self.env.update(GIT_ALLOW_PROTOCOL='file', GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM='1',
                        HERMES_HOME=str(self.lab / 'unused-home'))
        self.repo = self.lab / 'candidate'
        self.repo.mkdir()
        self.qa = self.lab / 'assigned QA'
        self.git('init', '-q', '--template=')
        config = self.repo / '.seap'
        config.mkdir()
        for name in SETTINGS_FILES:
            shutil.copyfile(DEFAULTS / name, config / name)
        (config / '.gitignore').write_text('/state/\n', encoding='utf-8')
        (self.repo / 'asset.txt').write_text('fixture\n', encoding='utf-8')
        self.commit = self.freeze(self.repo)
        self.tree = self.git('rev-parse', 'HEAD^{tree}')
        self.git('worktree', 'add', '-q', '-b', 'verify', self.qa)
        self.local = self.qa / '.seap/state/claims.db'
        self.shared = self.repo / '.git/seap-resources.db'
        self.make_shared()

    def git(self, *args, root=None):
        return subprocess.check_output(['git', '--no-optional-locks', '-C', str(root or self.repo), *map(str, args)],
                                       env=self.env, text=True, timeout=20).strip()

    def freeze(self, root):
        self.git('add', '.', root=root)
        self.git('-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid',
                 'commit', '-qm', 'fixture', root=root)
        return self.git('rev-parse', 'HEAD', root=root)

    def make_shared(self):
        with closing(sqlite3.connect(self.shared)) as conn, conn:
            conn.execute('BEGIN IMMEDIATE')
            flow.prepare_registry(conn, 'main', self.shared, flow.SHARED_SCHEMA)

    def call(self, *args, project=None, commit=None, tree=None, code=0):
        command = [sys.executable, '-B', '-m', cli.__name__, '--project', (project or self.qa).as_posix(),
                   '--commit', commit or self.commit, '--tree', tree or self.tree, *args]
        result = subprocess.run(command, cwd=ROOT, env=self.env, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, code, (result.stdout, result.stderr))
        self.assertEqual(result.stderr, '')
        return json.loads(result.stdout)

    def blocked(self, reason, **kwargs):
        for args in ((), ('--apply',)):
            result = self.call(*args, code=1, **kwargs)
            self.assertEqual(result['status'], 'BLOCKED')
            self.assertIn(reason, result['reason'])

    def test_preview_then_apply_creates_only_known_empty_local_schema(self):
        # Core/Flow's existing read-only gate must still fail on the absent DB.
        with self.assertRaisesRegex(ValueError, 'Missing SQLite registry'), landing.registry(self.local, required=True):
            self.fail('Missing receipt was accepted')
        shared_before = landing.snapshot(self.shared)
        candidate_state = self.repo / '.seap/state'
        index = Path(self.git('rev-parse', '--git-path', 'index', root=self.qa))
        index_before = landing.snapshot(index)
        preview = self.call()
        self.assertEqual(preview['status'], 'WOULD_CREATE')
        self.assertEqual(Path(preview['shared']), self.shared)
        self.assertEqual(Path(preview['local']), self.local)
        self.assertFalse(self.local.parent.exists())
        self.assertEqual(self.call('--apply')['status'], 'CREATED')
        with landing.registry(self.local, required=True) as conn:
            landing.empty_claims(conn, archive=True)
        self.assertEqual(list(self.local.parent.iterdir()), [self.local])
        self.assertEqual(self.git('status', '--porcelain', root=self.qa), '')
        self.assertFalse(candidate_state.exists())
        self.assertFalse(Path(self.env['HERMES_HOME']).exists())
        self.assertEqual(landing.snapshot(self.shared), shared_before)
        self.assertEqual(landing.snapshot(index), index_before)
        local_before = landing.snapshot(self.local)
        self.blocked('Local registry already exists')
        self.assertEqual(landing.snapshot(self.local), local_before)

    def test_detached_linked_worktree_and_empty_state(self):
        self.git('switch', '-q', '--detach', self.commit, root=self.qa)
        self.local.parent.mkdir()
        self.assertEqual(self.call('--apply')['status'], 'CREATED')

    def lfs_checkout(self, *, pointer=None):
        body = b'\x00fixture LFS asset\r\n\xff' * 256
        canonical = (f'version https://git-lfs.github.com/spec/v1\noid sha256:{sha256(body).hexdigest()}\n'
                     f'size {len(body)}\n').encode('ascii')
        asset = self.qa / 'large data.bin'
        (self.qa / '.gitattributes').write_bytes(b'*.bin filter=lfs diff=lfs merge=lfs -text\n')
        asset.write_bytes(canonical if pointer is None else pointer)
        self.commit = self.freeze(self.qa)
        self.tree = self.git('rev-parse', 'HEAD^{tree}', root=self.qa)
        asset.write_bytes(body)
        return asset, body, canonical

    def test_lfs_preview_and_apply_read_payload_without_filter_or_index_writes(self):
        asset, body, _ = self.lfs_checkout()
        marker = self.lab / 'filter-ran'
        fail_filter = f'echo ran > "{marker.as_posix()}"; exit 1'
        # Only the disposable fixture has these trap drivers. The command must
        # neither call them nor change the fixture's config to avoid calling them.
        for key in ('clean', 'smudge', 'process'):
            self.git('config', '--local', f'filter.lfs.{key}', fail_filter, root=self.qa)
        self.git('config', '--local', 'filter.lfs.required', 'true', root=self.qa)
        private = Path(self.git('rev-parse', '--absolute-git-dir', root=self.qa))
        files = [private / 'index', self.repo / '.git/config', self.shared, asset]
        before = [landing.snapshot(file) for file in files]
        self.assertEqual(self.call()['status'], 'WOULD_CREATE')
        self.assertFalse(self.local.parent.exists())
        self.assertEqual(self.call('--apply')['status'], 'CREATED')
        self.assertEqual([landing.snapshot(file) for file in files], before)
        self.assertEqual(asset.read_bytes(), body)
        self.assertFalse(marker.exists())
        with landing.registry(self.local, required=True) as conn:
            landing.empty_claims(conn, archive=True)

    @unittest.skipUnless(shutil.which('git-lfs'), 'Git LFS required to generate and materialize a real object')
    def test_real_git_lfs_object_from_local_store(self):
        body = b'\x00local LFS object\xff\r\n' * 256
        pointer = subprocess.check_output(['git', '-C', str(self.qa), 'lfs', 'clean', '--', 'large data.bin'],
                                          env=self.env, input=body, timeout=20)
        asset, _, _ = self.lfs_checkout(pointer=pointer)
        # Smudge the pointer that is actually in the pinned tree using the
        # fixture's local object store; any fallback endpoint is local too.
        pinned = subprocess.check_output(['git', '-C', str(self.qa), 'cat-file', 'blob', f'{self.tree}:{asset.name}'],
                                         env=self.env, timeout=20)
        materialized = subprocess.check_output(
            ['git', '-C', str(self.qa), '-c', f'lfs.url={(self.lab / "no-lfs-remote").as_uri()}',
             'lfs', 'smudge', '--', asset.name], env=self.env, input=pinned, timeout=20)
        asset.write_bytes(materialized)
        self.assertEqual(asset.read_bytes(), body)
        self.assertEqual(self.call()['status'], 'WOULD_CREATE')
        self.assertFalse(self.local.parent.exists())
        self.assertEqual(self.call('--apply')['status'], 'CREATED')

    def test_refuse_literal_unspecified_filter(self):
        self.check_filter_refusal('unspecified')

    def test_refuse_literal_unset_filter(self):
        self.check_filter_refusal('unset')

    def test_refuse_unknown_filter_without_executing_it(self):
        self.check_filter_refusal('unknown')

    def check_filter_refusal(self, driver):
        (self.qa / '.gitattributes').write_bytes(f'asset.txt filter={driver}\n'.encode())
        self.commit = self.freeze(self.qa)
        self.tree = self.git('rev-parse', 'HEAD^{tree}', root=self.qa)
        marker = self.lab / 'unknown-filter-ran'
        for name in ('clean', 'process'):
            self.git('config', '--local', f'filter.{driver}.{name}', f'echo ran > "{marker.as_posix()}"; exit 1')
        self.blocked('Unsupported Git checkout filter: asset.txt')
        self.assertFalse(marker.exists())
        self.assertFalse(self.local.parent.exists())

    def test_refuse_missing_or_modified_lfs_payload_and_dirty_index(self):
        asset, body, pointer = self.lfs_checkout()
        for data, reason in ((pointer, 'Unmaterialized'), (body[:-1], 'payload size mismatch'),
                             (body[:-1] + b'X', 'payload SHA-256 mismatch')):
            with self.subTest(reason=reason):
                asset.write_bytes(data)
                self.blocked(reason)
                self.assertFalse(self.local.parent.exists())
        asset.write_bytes(body)
        self.git('update-index', '--assume-unchanged', asset.name, root=self.qa)
        self.blocked('Index differs from pinned tree or has unsupported flags')
        self.git('update-index', '--no-assume-unchanged', asset.name, root=self.qa)
        (self.qa / 'asset.txt').write_bytes(b'wrong staged bytes\n')
        self.git('add', 'asset.txt', root=self.qa)
        self.blocked('Index differs from pinned tree or has unsupported flags')
        self.assertFalse(self.local.parent.exists())

    def test_refuse_malformed_pointer_and_attribute_drift(self):
        self.lfs_checkout(pointer=b'version https://git-lfs.github.com/spec/v1\nsize 5\n')
        self.blocked('Unknown pinned Git LFS pointer')
        (self.qa / '.gitattributes').write_bytes(b'*.bin -filter\n')
        self.blocked('Checkout attributes differ from pinned tree')
        self.assertFalse(self.local.parent.exists())

    def test_lfs_checkout_still_checks_plain_files_and_untracked_paths(self):
        self.lfs_checkout()
        text = self.qa / 'asset.txt'
        self.git('config', '--local', 'core.autocrlf', 'true')
        text.write_bytes(b'fixture\r\n')
        self.assertEqual(self.call()['status'], 'WOULD_CREATE')
        text.write_bytes(b'changed\r\n')
        self.blocked('Dirty worktree')
        text.write_bytes(b'fixture\r\n')
        (self.qa / 'untracked.txt').touch()
        self.blocked('Dirty worktree')
        self.assertFalse(self.local.parent.exists())

    def test_evidence_only_flow_uses_both_receipts_and_assigned_pair(self):
        candidate_db = self.repo / '.seap/state/claims.db'
        candidate_db.parent.mkdir()
        with closing(sqlite3.connect(candidate_db)) as conn, conn:
            conn.execute('BEGIN IMMEDIATE')
            flow.prepare_registry(conn, 'main', candidate_db, flow.LOCAL_SCHEMA)
        before = landing.snapshot(candidate_db)
        (self.repo / 'asset.txt').write_text('different candidate\n', encoding='utf-8')
        candidate_commit = self.freeze(self.repo)
        candidate_tree = self.git('rev-parse', 'HEAD^{tree}')
        self.blocked('Wrong, locked, prunable or unregistered', commit=candidate_commit, tree=candidate_tree)
        # Use the existing Flow resource guard, without constructing a Hermes
        # board or pretending to authorize the rest of its transition policy.
        scope = SimpleNamespace(paths={self.repo, self.qa}, root=self.lab)
        with self.assertRaisesRegex(ValueError, 'Missing SQLite registry'):
            local.LocalPolicy.resources_clear(scope)
        self.assertEqual(self.call('--apply')['status'], 'CREATED')
        self.assertTrue(local.LocalPolicy.resources_clear(scope))
        self.assertEqual(landing.snapshot(candidate_db), before)

    def test_reject_wrong_checkout_dirty_pair_or_registration(self):
        self.blocked('Not a private regular file', project=self.repo)
        self.blocked('Assigned QA commit or tree differs', tree='1' * len(self.tree))
        self.git('worktree', 'lock', self.qa)
        self.blocked('Wrong, locked, prunable or unregistered')
        self.git('worktree', 'unlock', self.qa)
        (self.qa / 'asset.txt').write_text('dirty\n', encoding='utf-8')
        self.blocked('Dirty worktree')
        self.assertFalse(self.local.parent.exists())

    def test_reject_non_seap_and_non_ignored_state(self):
        self.git('rm', '.seap/.gitignore', root=self.qa)
        self.commit = self.freeze(self.qa)
        self.tree = self.git('rev-parse', 'HEAD^{tree}', root=self.qa)
        self.blocked('must be Git-ignored')
        (self.qa / '.seap/.gitignore').write_text('/state/\n', encoding='utf-8')
        (self.qa / '.seap/providers.toml').write_text('[providers]\nworkspace = "native"\n', encoding='utf-8')
        self.commit = self.freeze(self.qa)
        self.tree = self.git('rev-parse', 'HEAD^{tree}', root=self.qa)
        self.blocked('workspace provider is not selected')
        self.assertFalse(self.local.parent.exists())

    def test_refuse_occupied_local_or_sidecar_without_read_write_open(self):
        self.local.parent.mkdir()
        for payload in (b'', b'invalid sqlite'):
            with self.subTest(payload=payload):
                self.local.write_bytes(payload)
                before = landing.snapshot(self.local)
                self.blocked('Local registry already exists')
                self.assertEqual(landing.snapshot(self.local), before)
                self.local.unlink()
        for name in ('claims.db-journal', 'claims.db-wal', 'claims.db-shm', 'claims.db.backup'):
            with self.subTest(name=name):
                debris = self.local.with_name(name)
                debris.write_bytes(b'do not touch')
                self.blocked('sidecars' if '-' in name else 'Unknown contents')
                self.assertEqual(debris.read_bytes(), b'do not touch')
                debris.unlink()
        alias = self.local.with_name('CLAIMS.DB')
        alias.write_bytes(b'case alias')
        self.blocked('Path alias')
        self.assertEqual(alias.read_bytes(), b'case alias')

    def test_refuse_redirected_state_path(self):
        other = self.lab / 'redirected-state'
        other.mkdir()
        try:
            self.local.parent.symlink_to(other, target_is_directory=True)
        except OSError as exc:
            if os.name != 'nt' or exc.winerror not in (5, 1314):
                raise
            # Directory junctions do not require symlink privilege on Windows.
            subprocess.run(['cmd.exe', '/d', '/c', 'mklink', '/J', str(self.local.parent), str(other)],
                           check=True, capture_output=True, timeout=10)
        self.blocked('Redirected path')
        self.assertEqual(list(other.iterdir()), [])

    def test_refuse_linked_local_and_shared_db(self):
        self.local.parent.mkdir()
        other = self.lab / 'linked.db'
        other.write_bytes(b'outside state')
        os.link(other, self.local)
        self.blocked('Not a private regular file')
        self.assertEqual(other.read_bytes(), b'outside state')
        self.local.unlink()
        other.unlink()
        os.link(self.shared, other)
        self.blocked('Not a private regular file')
        self.assertFalse(self.local.exists())

    def test_refuse_busy_corrupt_unknown_shared_and_sidecars(self):
        good = self.shared.read_bytes()
        self.shared.unlink()
        self.blocked('Missing path')
        self.shared.write_bytes(b'not sqlite')
        self.blocked('Expected rollback-format SQLite registry')
        self.shared.write_bytes(good)
        sidecar = self.shared.with_name(self.shared.name + '-journal')
        sidecar.write_bytes(b'not safe to recover')
        self.blocked('Shared registry sidecar')
        self.assertEqual(sidecar.read_bytes(), b'not safe to recover')
        sidecar.unlink()
        with closing(sqlite3.connect(self.shared)) as conn:
            conn.execute('BEGIN EXCLUSIVE')
            self.blocked('database is locked')
        with closing(sqlite3.connect(self.shared)) as conn, conn:
            conn.execute('CREATE TABLE foreign_data(x)')
        altered = landing.snapshot(self.shared)
        self.blocked('Damaged or unknown shared SEAP registry')
        self.assertEqual(landing.snapshot(self.shared), altered)
        self.assertFalse(self.local.parent.exists())

    def test_refuse_shared_claims_slots_and_pending_tickets(self):
        with closing(sqlite3.connect(self.shared)) as conn, conn:
            conn.execute("INSERT INTO active_claims VALUES ('run','other','[]',1)")
        self.blocked('Active shared claim or resource slot')
        with closing(sqlite3.connect(self.shared)) as conn, conn:
            conn.execute('DELETE FROM active_claims')
            conn.execute("INSERT INTO slots VALUES ('editor','run')")
        self.blocked('Active shared claim or resource slot')
        with closing(sqlite3.connect(self.shared)) as conn, conn:
            conn.execute('DELETE FROM slots')
        for cancel in (False, True):
            resource_queue.request(self.shared, 'ticket', 'other', 'editor', str(self.repo), apply=True, cancel=cancel)
            if not cancel:
                self.blocked('Pending or unreconciled shared resource ticket')
        before = landing.snapshot(self.shared)
        self.assertEqual(self.call('--apply')['status'], 'CREATED')
        self.assertEqual(landing.snapshot(self.shared), before)

    def test_concurrent_publication_never_overwrites(self):
        # Insert a competing file at the final publication boundary, after all
        # checks. Its bytes and identity must survive the failed os.link().
        link = os.link
        competing = b'other operator file'

        def occupy(stage, local, **kwargs):
            local.write_bytes(competing)
            link(stage, local, **kwargs)

        with patch.object(cli.os, 'link', side_effect=occupy):
            with self.assertRaises(FileExistsError):
                cli.prepare(self.qa, self.commit, self.tree, apply=True)
        self.assertEqual(self.local.read_bytes(), competing)
        self.assertEqual(list(self.local.parent.iterdir()), [self.local])

    def test_new_sidecar_during_preparation_prevents_publication(self):
        prepare = cli._prepare_stage
        sidecar = self.shared.with_name(self.shared.name + '-journal')

        def prepare_then_drift(stage):
            prepare(stage)
            sidecar.write_bytes(b'concurrent activity')

        with patch.object(cli, '_prepare_stage', side_effect=prepare_then_drift):
            with self.assertRaisesRegex(ValueError, 'Shared registry sidecar'):
                cli.prepare(self.qa, self.commit, self.tree, apply=True)
        self.assertEqual(sidecar.read_bytes(), b'concurrent activity')
        self.assertEqual(list(self.local.parent.iterdir()), [])
