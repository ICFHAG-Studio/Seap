import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / 'installers/export_submodule.py'


class SubmoduleExport(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.env = {k: v for k, v in os.environ.items() if not k.upper().startswith('GIT_')}
        self.env.update(GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull,
                        GIT_ALLOW_PROTOCOL='file', GIT_AUTHOR_NAME='Test',
                        GIT_AUTHOR_EMAIL='test@example.invalid', GIT_COMMITTER_NAME='Test',
                        GIT_COMMITTER_EMAIL='test@example.invalid')
        self.source = self.root / 'SHA-256 source'
        self.bundle = self.root / 'SEAP snapshot.bundle'
        self.init(self.source, 'sha256')
        (self.source / '.gitattributes').write_bytes(b'private export-ignore\ntext export-subst\n')
        (self.source / 'private').write_bytes(b'committed\x00binary\r\n')
        (self.source / 'text').write_bytes(b'$Format:%H$\n')
        (self.source / 'with spaces').mkdir()
        (self.source / 'with spaces/run').write_bytes(b'#!/bin/sh\n')
        self.git(self.source, 'add', '.')
        self.git(self.source, 'update-index', '--chmod=+x', 'with spaces/run')
        oid = self.git(self.source, 'hash-object', '-w', '--stdin', data=b'text').strip()
        self.git(self.source, 'update-index', '--add', '--cacheinfo', f'120000,{oid.decode()},link')
        self.git(self.source, 'commit', '-m', 'reviewed revision')
        self.pin = self.git(self.source, 'rev-parse', 'HEAD').strip().decode()

    def init(self, path, object_format):
        path.mkdir()
        self.git(path, 'init', '--template=', '--initial-branch=main', f'--object-format={object_format}')

    def git(self, directory, *args, data=None):
        result = subprocess.run(['git', '-C', str(directory), *map(str, args)],
                                env=self.env, input=data, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def export(self, *args, code=0, env=None):
        result = subprocess.run([sys.executable, '-B', str(SCRIPT), *map(str, args)],
                                cwd=self.root, env=self.env if env is None else env,
                                capture_output=True)
        self.assertEqual(result.returncode, code, result.stderr)
        return result

    def test_receiving_sha1_clone_uses_exact_snapshot_pin(self):
        (self.source / 'private').write_bytes(b'newer commit')
        self.git(self.source, 'commit', '-am', 'newer revision')
        (self.source / 'text').write_bytes(b'staged change')
        self.git(self.source, 'add', 'text')
        (self.source / 'text').write_bytes(b'unstaged change')
        (self.source / 'untracked').write_bytes(b'not exported')
        before = self.git(self.source, 'status', '--porcelain=v1')
        refs = self.git(self.source, 'show-ref', '--head')

        receipt = json.loads(self.run_export().stdout)
        self.assertEqual(before, self.git(self.source, 'status', '--porcelain=v1'))
        self.assertEqual(refs, self.git(self.source, 'show-ref', '--head'))
        snapshot = self.root / 'offline snapshot.git'
        self.git(self.root, 'clone', '--bare', self.bundle, snapshot)
        self.assertEqual(self.git(snapshot, 'rev-parse', '--show-object-format'), b'sha1\n')
        pin = self.git(snapshot, 'rev-parse', 'HEAD').strip()
        self.assertRegex(pin, rb'^[0-9a-f]{40}$')
        self.assertEqual(receipt, {'source_sha256': self.pin, 'snapshot_sha1': pin.decode(),
                                   'bundle': str(self.bundle.resolve())})
        self.assertEqual(self.git(snapshot, 'rev-list', '--count', '--all'), b'1\n')
        self.assertIn(self.pin.encode(), self.git(snapshot, 'log', '-1', '--format=%B'))

        project = self.root / 'SHA-1 project'
        self.init(project, 'sha1')
        self.git(project, 'submodule', 'add', '--name', 'seap', '--', snapshot, 'vendor/seap')
        self.git(project, 'commit', '-m', 'Pin SEAP snapshot')
        self.assertIn(b'160000 commit ' + pin + b'\tvendor/seap',
                      self.git(project, 'ls-tree', 'HEAD', 'vendor/seap'))
        moved = self.root / 'relocated snapshot.git'
        snapshot.rename(moved)
        tree = self.git(moved, 'rev-parse', 'HEAD^{tree}').strip().decode()
        newer = self.git(moved, 'commit-tree', tree, '-p', pin.decode(), '-m', 'Later snapshot')
        self.git(moved, 'update-ref', 'refs/heads/main', newer.strip().decode())
        receiver = self.root / 'receiving clone'
        self.git(self.root, 'clone', '--no-recurse-submodules', project, receiver)
        self.git(receiver, 'submodule', 'init', '--', 'vendor/seap')
        self.git(receiver, 'config', '--local', 'submodule.seap.url', moved)
        self.git(receiver, 'submodule', 'update', '--init', '--checkout', '--', 'vendor/seap')
        checkout = receiver / 'vendor/seap'
        self.assertEqual(self.git(checkout, 'rev-parse', 'HEAD').strip(), pin)
        self.assertEqual(self.git(checkout, 'status', '--porcelain=v1'), b'')
        self.assertEqual(self.tree(self.source, self.pin), self.tree(checkout, 'HEAD'))

    def run_export(self, *, source=None, commit=None, output=None, code=0, env=None):
        return self.export('--source', self.source if source is None else source,
                           '--commit', self.pin if commit is None else commit,
                           '--output', self.bundle if output is None else output,
                           code=code, env=env)

    def test_requires_explicit_full_commit_and_new_output(self):
        self.export(code=2)
        for invalid in ('HEAD', self.pin[:12], '--all', 'f' * 64):
            with self.subTest(commit=invalid):
                self.run_export(commit=invalid, code=2)
                self.assertFalse(self.bundle.exists())
        self.bundle.write_bytes(b'do not overwrite')
        self.assertIn(b'already exists', self.run_export(code=2).stderr)
        self.assertEqual(self.bundle.read_bytes(), b'do not overwrite')

    def test_rejects_non_commit_and_wrong_source(self):
        tree = self.git(self.source, 'rev-parse', 'HEAD^{tree}').strip().decode()
        self.assertIn(b'commit object directly', self.run_export(commit=tree, code=2).stderr)
        project = self.root / 'SHA-1 project'
        self.init(project, 'sha1')
        self.assertIn(b'SHA-256 Git checkout', self.run_export(source=project, code=2).stderr)
        self.assertIn(b'root', self.run_export(source=self.source / 'with spaces', code=2).stderr)
        self.assertFalse(self.bundle.exists())

    def test_rejects_output_in_source_or_separate_git_dir(self):
        git_dir = self.root / 'separate git dir'
        self.git(self.source, 'init', '--separate-git-dir', git_dir)
        for directory in (self.source, git_dir):
            with self.subTest(directory=directory):
                output = directory / 'snapshot.bundle'
                self.assertIn(b'outside', self.run_export(output=output, code=2).stderr)
                self.assertFalse(output.exists())

    def test_nested_gitlink_is_rejected_without_leaving_an_artifact(self):
        self.git(self.source, 'update-index', '--add', '--cacheinfo', f'160000,{self.pin},nested')
        self.git(self.source, 'commit', '-m', 'Nested gitlink')
        nested = self.git(self.source, 'rev-parse', 'HEAD').strip().decode()
        self.assertIn(b'gitlink', self.run_export(commit=nested, code=2).stderr)
        self.assertFalse(self.bundle.exists())
        self.assertEqual(list(self.root.iterdir()), [self.source])

    def test_missing_blob_is_not_fetched(self):
        oid = self.git(self.source, 'rev-parse', 'HEAD:private').strip().decode()
        blob = self.source / '.git' / 'objects' / oid[:2] / oid[2:]
        blob.chmod(stat.S_IREAD | stat.S_IWRITE)
        blob.unlink()
        self.git(self.source, 'config', 'extensions.partialClone', 'origin')
        self.git(self.source, 'config', 'remote.origin.url', self.root / 'no-remote.git')
        result = self.run_export(code=2)
        self.assertIn(b'git cat-file failed', result.stderr)
        self.assertNotIn(b'transport', result.stderr)
        self.assertFalse(self.bundle.exists())
        self.assertEqual(list(self.root.iterdir()), [self.source])

    def test_repeat_export_ignores_replace_refs_and_environment_overrides(self):
        original = json.loads(self.run_export().stdout)['snapshot_sha1']
        (self.source / 'private').write_bytes(b'not the reviewed bytes')
        self.git(self.source, 'commit', '-am', 'Replacement')
        self.git(self.source, 'replace', self.pin, 'HEAD')
        other = self.root / 'repeat.bundle'
        result = self.run_export(output=other, env=dict(self.env, GIT_DIR=str(self.root / 'missing'),
                                                       GIT_AUTHOR_DATE='2026-01-01T00:00:00Z',
                                                       GIT_DEFAULT_HASH='sha256'))
        self.assertEqual(json.loads(result.stdout)['snapshot_sha1'], original)

    def tree(self, repo, commit):
        entries = {}
        for entry in self.git(repo, 'ls-tree', '-rz', commit).split(b'\0')[:-1]:
            metadata, path = entry.split(b'\t', 1)
            mode, kind, oid = metadata.split()
            entries[path] = (mode, self.git(repo, 'cat-file', kind.decode(), oid.decode()))
        return entries
