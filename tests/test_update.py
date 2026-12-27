import os
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

from pipeline.update import MergeError, Status, materialize, preview


class UpdateTest(unittest.TestCase):
    def test_line_endings_alone_are_a_noop(self):
        local = b'line\r\n'
        result = preview(b'older\n', local, b'line\n')
        self.assertEqual((result.status, result.content, result.diff), (Status.NO_OP, local, ''))

    def test_no_verified_base_keeps_local(self):
        with patch('subprocess.run', side_effect=AssertionError('not a merge')):
            plan = preview(None, b'custom\n', b'new\n')
            result = materialize(None, b'custom\n', b'new\n')
        self.assertEqual((result.status, result.content), (Status.KEEP_LOCAL, b'custom\n'))
        self.assertIn('-custom\n+new\n', plan.diff)

    def test_unchanged_incoming_keeps_local(self):
        result = preview(b'base\n', b'custom\n', b'base\r\n')
        self.assertEqual((result.status, result.content), (Status.KEEP_LOCAL, b'custom\n'))

    def test_fast_forward_including_empty_file_and_incoming_deletion(self):
        for base, local, incoming in ((b'', b'', b'new'), (b'base\n', b'base\r\n', b'new\n'),
                                      (b'base', b'base', b''), (b'base', b'base', None)):
            with self.subTest(base=base, local=local, incoming=incoming):
                with patch('subprocess.run', side_effect=AssertionError('not a merge')):
                    result = materialize(base, local, incoming)
                self.assertEqual((result.status, result.content), (Status.FAST_FORWARD, incoming))

    def test_missing_local_is_not_empty_and_is_never_recreated(self):
        for base in (None, b'', b'old'):
            with self.subTest(base=base):
                result = preview(base, None, b'')
                self.assertEqual((result.status, result.content), (Status.KEEP_LOCAL, None))
                self.assertEqual(result.diff, '--- /dev/null\n+++ INCOMING\n')
        self.assertEqual(preview(b'old', None, None).status, Status.NO_OP)

    def test_preview_needs_merge_and_does_no_io(self):
        with patch('tempfile.TemporaryDirectory', side_effect=AssertionError('preview writes')), \
                patch('subprocess.run', side_effect=AssertionError('preview runs Git')):
            result = preview(b'base', 'местное'.encode(), 'новое'.encode())
        self.assertEqual((result.status, result.content), (Status.NEEDS_MERGE, None))
        self.assertEqual(result.diff, '--- LOCAL\n+++ INCOMING\n@@ -1 +1 @@\n'
                         '-местное\n\\ No newline at end of file\n'
                         '+новое\n\\ No newline at end of file\n')

    def test_materialize_nonoverlapping_changes_with_mixed_input_eols(self):
        result = materialize(b'one\ntwo\nthree\n', b'LOCAL\r\ntwo\r\nthree\r\n',
                             b'one\r\ntwo\nINCOMING\r\n')
        self.assertEqual((result.status, result.content, result.conflict),
                         (Status.MERGED, b'LOCAL\r\ntwo\r\nINCOMING\r\n', None))

    def test_conflict_is_separate_from_candidate_content(self):
        result = materialize(b'base\n', b'ours\n', b'theirs\n')
        self.assertEqual((result.status, result.content), (Status.CONFLICT, None))
        self.assertEqual(result.conflict, b'<<<<<<< LOCAL\nours\n=======\ntheirs\n>>>>>>> INCOMING\n')

    def test_incoming_delete_against_local_edit_needs_manual_resolution(self):
        with patch('subprocess.run', side_effect=AssertionError('deletion is not text')):
            result = materialize(b'base', b'edited', None)
        self.assertEqual((result.status, result.content, result.conflict),
                         (Status.NEEDS_MERGE, None, None))

    def test_non_utf8_and_nul_are_not_text(self):
        for bad in (b'\xff', b'valid\0utf8'):
            for args in ((bad, b'local', b'incoming'), (b'base', bad, b'incoming'),
                         (b'base', b'local', bad), (bad, bad, bad)):
                with self.subTest(args=args):
                    with patch('subprocess.run', side_effect=AssertionError('binary merge')):
                        plan = preview(*args)
                        result = materialize(*args)
                    self.assertEqual((plan.status, plan.content, plan.diff),
                                     (Status.UNSUPPORTED_TEXT, args[1], ''))
                    self.assertEqual(result.status, Status.UNSUPPORTED_TEXT)

    def test_git_failures_are_not_conflicts(self):
        for code, stderr in ((255, b'fatal: merge error'), (1, b'error: bad invocation'),
                             (128, b''), (1, b'')):
            with self.subTest(code=code, stderr=stderr):
                process = subprocess.CompletedProcess('git', code, b'', stderr)
                with patch('subprocess.run', return_value=process):
                    with self.assertRaises(MergeError):
                        materialize(b'base', b'ours', b'theirs')
        with patch('subprocess.run', side_effect=FileNotFoundError('git')):
            with self.assertRaises(MergeError):
                materialize(b'base', b'ours', b'theirs')

    def test_git_uses_disposable_files_without_repository_environment(self):
        calls = []
        real_run = subprocess.run

        def observe(args, **kwargs):
            root = kwargs['cwd']
            calls.append(root)
            self.assertFalse(kwargs['shell'])
            self.assertEqual(args, ['git', 'merge-file', '-p', '-L', 'LOCAL', '-L', 'BASE',
                                    '-L', 'INCOMING', 'local', 'base', 'incoming'])
            self.assertEqual(set(p.name for p in root.iterdir()), {'local', 'base', 'incoming'})
            self.assertNotEqual(root, Path.cwd())
            self.assertEqual({k: v for k, v in kwargs['env'].items() if k.upper().startswith('GIT_')},
                             {'GIT_CEILING_DIRECTORIES': str(root.parent)})
            return real_run(args, **kwargs)

        with patch.dict(os.environ, {'GIT_DIR': 'bogus', 'GIT_INDEX_FILE': 'bogus'}), \
                patch('subprocess.run', side_effect=observe):
            result = materialize(b'base', b'ours', b'theirs')
        self.assertEqual(result.status, Status.CONFLICT)
        self.assertEqual(len(calls), 1)
        self.assertFalse(calls[0].exists())
