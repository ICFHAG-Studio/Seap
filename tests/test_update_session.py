import json
import os
import subprocess
import tempfile
import unittest
from hashlib import sha256
from pathlib import Path
from unittest.mock import Mock, patch

from pipeline.update import Status, preview
from pipeline.update_session import BASES, JOURNAL, UpdateError, UpdateSession


class UpdateSessionTest(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.put('receipt.json', b'v1')
        self.put('a.txt', b'local\ngap\nkeep\nlast\n')

    def put(self, path, data):
        (self.root / path).write_bytes(data)

    def session(self, incoming, *, revision='v2', legacy=None, owned=None, selection='test'):
        return UpdateSession(self.root, selection, revision, incoming, allowlist=incoming,
                             receipt='receipt.json', legacy=legacy, delete_owned=owned)

    def tree(self):
        return {p.relative_to(self.root).as_posix(): p.read_bytes() if p.is_file() else None
                for p in self.root.rglob('*')}

    def test_two_updates_retain_local_using_the_original_upstream_not_merged_bytes(self):
        original = b'first\ngap\nkeep\nlast\n'
        second = b'first\ngap\nkeep\nv2\n'
        third = b'first\ngap\nv3\nv2\n'
        engine = self.session({'a.txt': second}, legacy=(b'v1', {'a.txt': original}))
        before = self.tree()
        plan = engine.preview()
        self.assertEqual(plan.entries['a.txt'].status, Status.NEEDS_MERGE)
        self.assertEqual(self.tree(), before)
        self.assertEqual(engine.apply(plan, lambda files: b'v2').status, 'applied')
        self.assertEqual((self.root / 'a.txt').read_bytes(), b'local\ngap\nkeep\nv2\n')
        engine = self.session({'a.txt': third}, revision='v3')
        self.assertEqual(engine.apply(engine.preview(), lambda files: b'v3').status, 'applied')
        self.assertEqual((self.root / 'a.txt').read_bytes(), b'local\ngap\nv3\nv2\n')
        state = self.tree()
        self.assertEqual(engine.apply(engine.preview(), lambda files: b'v3').status, 'noop')
        self.assertEqual(self.tree(), state)

    def test_unknown_base_is_not_write_authority(self):
        self.assertEqual(preview(None, b'custom', b'new').status, Status.KEEP_LOCAL)
        engine = self.session({'a.txt': b'new', 'missing.txt': b'new'})
        before = self.tree()
        callback = Mock(side_effect=AssertionError('no-op invokes adapter'))
        with patch.object(engine, '_lock', side_effect=AssertionError('no-op writes state')):
            self.assertEqual(engine.apply(engine.preview(), callback).status, 'noop')
        self.assertEqual(self.tree(), before)

    def pair(self, *, conflict=False):
        self.put('a.txt', b'local\n' if conflict else b'old a\n')
        self.put('b.txt', b'old b\n')
        return self.session({'a.txt': b'new a\n', 'b.txt': b'new b\n'},
                            legacy=(b'v1', {'a.txt': b'old a\n', 'b.txt': b'old b\n'}))

    def live(self):
        return {name: (self.root / name).read_bytes() for name in ('a.txt', 'b.txt', 'receipt.json')}

    def test_conflict_continue_and_callback_veto(self):
        engine = self.pair(conflict=True)
        before = self.live()
        with patch('pipeline.update_session.materialize', side_effect=AssertionError('preview merges')):
            plan = engine.preview()
        callback = Mock(return_value=b'v2')
        pending = engine.apply(plan, callback)
        callback.assert_not_called()
        self.assertEqual(pending.status, 'conflict')
        self.assertEqual(self.live(), before)
        result = pending.resolutions['a.txt']
        self.assertIn(b'<<<<<<< LOCAL', result.read_bytes())
        with self.assertRaisesRegex(UpdateError, 'Unresolved'):
            engine.continue_update(pending.session, callback)
        for invalid in (b'\xff', b'clean\0', b'||||||| BASE\r\nold'):
            result.write_bytes(invalid)
            with self.assertRaisesRegex(UpdateError, 'Unresolved'):
                engine.continue_update(pending.session, callback)
        callback.assert_not_called()
        result.write_bytes(b'manual\n')
        with self.assertRaisesRegex(ValueError, 'adapter veto'):
            engine.continue_update(pending.session, Mock(side_effect=ValueError('adapter veto')))
        self.assertEqual(self.live(), before)
        resumed = self.session(engine.incoming, legacy=(b'v1', {'a.txt': b'old a\n', 'b.txt': b'old b\n'}))
        self.assertEqual(resumed.pending(), pending)
        self.assertEqual(resumed.continue_update(pending.session, callback).status, 'applied')
        callback.assert_called_once_with({'a.txt': b'manual\n', 'b.txt': b'new b\n'})
        self.assertEqual(self.live(), {'a.txt': b'manual\n', 'b.txt': b'new b\n', 'receipt.json': b'v2'})
        self.assertFalse(result.exists())
        with self.assertRaises(UpdateError):
            resumed.continue_update(pending.session, callback)

    def test_continue_rolls_back_and_can_retry_or_recover_after_receipt(self):
        engine = self.pair(conflict=True)
        pending = engine.apply(engine.preview(), Mock())
        pending.resolutions['a.txt'].write_bytes(b'resolved')
        install = engine._install

        def fail(folder, i, name, data):
            if i == 1:
                raise OSError('mid-continue')
            install(folder, i, name, data)

        with patch.object(engine, '_install', side_effect=fail), self.assertRaisesRegex(OSError, 'mid-continue'):
            engine.continue_update(pending.session, lambda files: b'v1')
        self.assertEqual(self.live()['a.txt'], b'local\n')
        self.assertEqual(engine.pending(), pending)

        def interrupt(folder, i, name, data):
            install(folder, i, name, data)
            if name == 'receipt.json':
                raise KeyboardInterrupt

        with patch.object(engine, '_install', side_effect=interrupt), self.assertRaises(KeyboardInterrupt):
            engine.continue_update(pending.session, lambda files: b'v1')
        self.assertEqual(engine.recover().status, 'applied')
        self.assertIsNone(engine.pending())
        self.assertEqual(self.live(), {'a.txt': b'resolved', 'b.txt': b'new b\n', 'receipt.json': b'v1'})

    def test_conflict_abort_owned_session_only_even_after_live_drift(self):
        engine = self.pair(conflict=True)
        pending = engine.apply(engine.preview(), Mock())
        result = pending.resolutions['a.txt']
        self.put('b.txt', b'external edit')
        before = self.tree()
        with self.assertRaisesRegex(UpdateError, 'drift'):
            engine.continue_update(pending.session, Mock())
        with self.assertRaisesRegex(UpdateError, 'Not this'):
            engine.abort('wrong')
        self.assertEqual(self.tree(), before)
        engine.abort(pending.session)
        self.assertFalse(result.exists())
        self.assertEqual(self.live()['b.txt'], b'external edit')

    def test_apply_binds_local_missing_receipt_incoming_and_selection(self):
        for path in ('a.txt', 'receipt.json', 'missing.txt'):
            with self.subTest(path=path):
                engine = self.session({'a.txt': b'new', 'missing.txt': b'new'})
                plan = engine.preview()
                self.put(path, b'drift')
                before = self.tree()
                with self.assertRaisesRegex(UpdateError, 'drift'):
                    engine.apply(plan, Mock())
                self.assertEqual(self.tree(), before)
                if path == 'missing.txt':
                    (self.root / path).unlink()
        plan = self.session({'a.txt': b'mine'}).preview()
        for engine in (self.session({'a.txt': b'other'}), self.session({'a.txt': b'mine'}, selection='other'),
                       self.session({'a.txt': b'mine'}, revision='other')):
            with self.assertRaisesRegex(UpdateError, 'drift'):
                engine.apply(plan, Mock())

    def test_update_lock_covers_adapter_and_serializes_writers(self):
        engine = self.pair()
        plan = engine.preview()
        competing = Mock(return_value=b'unexpected')

        def prepare(files):
            with self.assertRaisesRegex(UpdateError, 'Another update'):
                engine.apply(plan, competing)
            return b'v2'

        self.assertEqual(engine.apply(plan, prepare).status, 'applied')
        competing.assert_not_called()
        with self.assertRaisesRegex(UpdateError, 'drift'):
            engine.apply(plan, competing)

    def test_middle_write_failure_rolls_back(self):
        engine = self.pair()
        before = self.live()
        install = engine._install

        def fail(folder, i, name, data):
            if i == 1:
                self.assertEqual(self.live()['a.txt'], b'new a\n')
                self.assertEqual(self.live()['receipt.json'], b'v1')
                raise OSError('mid-write')
            install(folder, i, name, data)

        with patch.object(engine, '_install', side_effect=fail), self.assertRaisesRegex(OSError, 'mid-write'):
            engine.apply(engine.preview(), lambda files: b'v2')
        self.assertEqual(self.live(), before)
        self.assertFalse((self.root / JOURNAL).exists())
        self.assertFalse((self.root / BASES).exists())

    def test_process_interruption_before_and_after_receipt(self):
        for last in (BASES, 'receipt.json'):
            with self.subTest(last=last):
                self.put('receipt.json', b'v1')
                engine = self.pair()
                install = engine._install
                before = self.live()

                def interrupt(folder, i, name, data):
                    install(folder, i, name, data)
                    if name == last:
                        raise KeyboardInterrupt

                with patch.object(engine, '_install', side_effect=interrupt), self.assertRaises(KeyboardInterrupt):
                    engine.apply(engine.preview(), lambda files: b'v2')
                with self.assertRaisesRegex(UpdateError, 'recover first'):
                    engine.preview()
                restarted = self.session(engine.incoming)
                expected = 'applied' if last == 'receipt.json' else 'rolled_back'
                self.assertEqual(restarted.recover().status, expected)
                self.assertEqual(restarted.recover().status, 'noop')
                self.assertEqual(self.live(), before if last == BASES else {
                    'a.txt': b'new a\n', 'b.txt': b'new b\n', 'receipt.json': b'v2'})

    def test_recovery_refuses_unknown_edit_without_overwriting_it(self):
        engine = self.pair()
        install = engine._install

        def interrupt(folder, i, name, data):
            install(folder, i, name, data)
            raise KeyboardInterrupt

        with patch.object(engine, '_install', side_effect=interrupt), self.assertRaises(KeyboardInterrupt):
            engine.apply(engine.preview(), lambda files: b'v2')
        self.put('a.txt', b'unknown')
        before = self.tree()
        with self.assertRaisesRegex(UpdateError, 'Recovery drift'):
            engine.recover()
        self.assertEqual(self.tree(), before)

    def additive(self, *, revision='v2'):
        return UpdateSession(self.root, 'test', revision, {'added.md': b'# New\n'},
                             allowlist=('a.txt', 'added.md'), receipt='receipt.json',
                             create=('added.md',), legacy=(b'v1', {}), refresh=True)

    def test_receipt_bound_creation_never_adopts_existing_bytes(self):
        engine = self.additive()
        plan = engine.preview()
        self.assertEqual(plan.entries['added.md'].status, Status.FAST_FORWARD)
        self.put('added.md', b'# New\n')
        before = self.tree()
        with self.assertRaisesRegex(UpdateError, 'collision'):
            engine.apply(plan, Mock())
        self.assertEqual(self.tree(), before)
        (self.root / 'added.md').unlink()
        self.put('receipt.json', b'not v1')
        before = self.tree()
        with self.assertRaisesRegex(UpdateError, 'receipt'):
            engine.apply(plan, Mock())
        self.assertEqual(self.tree(), before)

    def test_receipt_bound_creation_refuses_a_collision_at_publication(self):
        engine = self.additive()
        plan = engine.preview()
        install = engine._install
        collision = self.root / 'added.md'
        created = []

        def race(folder, i, name, data):
            if name == 'added.md':
                with collision.open('xb') as stream:
                    stream.write(data)  # Byte-identical, but not the staged file.
                created.append(collision.stat().st_ino)
            install(folder, i, name, data)

        with patch.object(engine, '_install', side_effect=race), self.assertRaisesRegex(UpdateError, 'collision'):
            engine.apply(plan, lambda _: b'v2')
        self.assertEqual([collision.stat().st_ino], created)
        self.assertEqual((self.root / 'receipt.json').read_bytes(), b'v1')
        before = self.tree()
        with self.assertRaisesRegex(UpdateError, 'collision'):
            engine.recover()
        self.assertEqual(self.tree(), before)
        collision.unlink()  # Only the fixture's owner removes the collision.
        self.assertEqual(engine.recover().status, 'rolled_back')
        self.assertFalse(collision.exists())

    def test_receipt_bound_creation_refuses_missing_parent_or_alias(self):
        engine = UpdateSession(self.root, 'test', 'v2', {'refs/added.md': b'new'},
                               allowlist=('refs/added.md',), receipt='receipt.json',
                               create=('refs/added.md',), legacy=(b'v1', {}))
        before = self.tree()
        with self.assertRaisesRegex(UpdateError, 'Missing destination directory'):
            engine.preview()
        self.assertEqual(self.tree(), before)
        (self.root / 'refs').mkdir()
        self.put('refs/ADDED.md', b'new')
        before = self.tree()
        with self.assertRaisesRegex(UpdateError, 'Aliased path'):
            engine.preview()
        self.assertEqual(self.tree(), before)

    def test_receipt_bound_creation_recovers_the_link_unlink_window(self):
        engine = self.additive()

        def link_then_interrupt(folder, i, name, data):
            os.link(folder / f'{i}.new', self.root / name)
            raise KeyboardInterrupt

        with patch.object(engine, '_install', side_effect=link_then_interrupt), self.assertRaises(KeyboardInterrupt):
            engine.apply(engine.preview(), lambda _: b'v2')
        self.assertEqual((self.root / 'added.md').stat().st_nlink, 2)
        restarted = self.session({'added.md': b'# New\n', 'a.txt': b'local'}, revision='v2')
        self.assertEqual(restarted.recover().status, 'rolled_back')
        self.assertFalse((self.root / 'added.md').exists())
        self.assertEqual((self.root / 'receipt.json').read_bytes(), b'v1')

    def test_receipt_bound_creation_checks_recovery_provenance_and_untouched_inputs(self):
        for stop_at in (BASES, 'receipt.json'):
            with self.subTest(stop_at=stop_at):
                engine = self.additive()
                install = engine._install
                initial = (self.root / 'a.txt').read_bytes()

                def interrupt(folder, i, name, data):
                    install(folder, i, name, data)
                    if name == stop_at:
                        raise KeyboardInterrupt

                with patch.object(engine, '_install', side_effect=interrupt), self.assertRaises(KeyboardInterrupt):
                    engine.apply(engine.preview(), lambda _: b'v2')
                self.assertEqual((self.root / 'added.md').read_bytes(), b'# New\n')
                before = self.tree()
                with self.assertRaisesRegex(UpdateError, 'revision'):
                    self.additive(revision='different').recover()
                self.assertEqual(self.tree(), before)
                if stop_at == BASES:
                    self.put('added.md', b'External edit to created file')
                    changed = self.tree()
                    with self.assertRaisesRegex(UpdateError, 'drift'):
                        engine.recover()
                    self.assertEqual(self.tree(), changed)
                    self.put('added.md', b'# New\n')
                self.put('a.txt', b'External edit')
                before = self.tree()
                with self.assertRaisesRegex(UpdateError, 'drift'):
                    engine.recover()
                self.assertEqual(self.tree(), before)
                self.put('a.txt', initial)
                committed = stop_at == 'receipt.json'
                self.assertEqual(engine.recover().status, 'applied' if committed else 'rolled_back')
                self.assertEqual(engine.recover().status, 'noop')
                self.assertEqual((self.root / 'added.md').exists(), committed)
                self.assertEqual((self.root / 'receipt.json').read_bytes(), b'v2' if committed else b'v1')

    def test_exact_removal_evidence_is_separate_from_base(self):
        original = (self.root / 'a.txt').read_bytes()
        self.put('b.txt', b'old b')
        old = (b'v1', {'a.txt': original, 'b.txt': b'old b'})
        engine = self.session({'a.txt': None, 'b.txt': None}, legacy=old,
                              owned={'b.txt': sha256(b'old b').hexdigest()})
        self.assertEqual(engine.preview().entries['a.txt'].status, Status.KEEP_LOCAL)
        self.assertEqual(engine.apply(engine.preview(), lambda files: b'v2').status, 'applied')
        self.assertEqual((self.root / 'a.txt').read_bytes(), original)
        self.assertFalse((self.root / 'b.txt').exists())

    def test_block_unsafe_paths_aliases_and_corrupted_state(self):
        for name in ('../secret', 'dir/../secret', 'a.txt:stream', 'a.txt.', 'aux.txt',
                     'dir\\secret', BASES, '.Seap/state/update/x'):
            with self.subTest(name=name), self.assertRaises(UpdateError):
                self.session({name: b'x'})
        with self.assertRaises(UpdateError):
            self.session({'a.txt': b'x', 'A.txt': b'x'})
        with self.assertRaisesRegex(UpdateError, 'outside allowlist'):
            UpdateSession(self.root, 'sel', 'rev', {'b.txt': b'x'}, allowlist=['a.txt'], receipt='receipt.json')
        os.link(self.root / 'a.txt', self.root / 'hard')
        with self.assertRaisesRegex(UpdateError, 'Unsafe filesystem'):
            self.session({'a.txt': b'new'}).preview()
        (self.root / 'hard').unlink()
        engine = self.pair()
        engine.apply(engine.preview(), lambda files: b'v2')
        state = json.loads((self.root / BASES).read_bytes())
        state['bases'].pop('a.txt')
        self.put(BASES, json.dumps(state).encode())
        with self.assertRaisesRegex(UpdateError, 'checksum'):
            self.session(engine.incoming).preview()

    def test_redirected_directory_is_rejected_before_opening_child(self):
        destination = self.root / 'real'
        destination.mkdir()
        alias = self.root / 'alias'
        if os.name == 'nt':
            subprocess.run(['cmd.exe', '/d', '/c', 'mklink', '/J', str(alias), str(destination)],
                           check=True, capture_output=True)
        else:
            alias.symlink_to(destination, target_is_directory=True)
        with patch('pipeline.update_session.os.open', wraps=os.open) as opened:
            with self.assertRaisesRegex(UpdateError, 'Unsafe filesystem'):
                self.session({'alias/secret.txt': b'x'}).preview()
            opened.assert_not_called()
