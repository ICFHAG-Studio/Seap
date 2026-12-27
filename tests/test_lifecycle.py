import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from pipeline import project, hermes, flow


class Lifecycle(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_active(self):
        (self.root / 'Game.uproject').write_text('{}')
        project.manage(self.root, 'install', True)
        config = self.root / '.seap'
        state = config / 'state'
        state.mkdir()
        db = state / 'claims.db'
        flow.reserve(db, 'worker', ['camera'], ['Source'], [], 1)
        self.assert_uninstall_blocked('release active claims')
        flow.release(db, 'worker')
        flags = config / 'features.toml'
        flags.write_bytes(flags.read_bytes().replace(b'build_batching = true', b'build_batching = false'))
        project.manage(self.root, 'doctor')
        self.assertFalse(project.manage(self.root, 'uninstall')['changed'])
        self.assertTrue(project.manage(self.root, 'uninstall', True)['changed'])
        self.assertTrue(flags.is_file())
        self.assertTrue((config / '.gitignore').is_file())

    def assert_uninstall_blocked(self, reason):
        def snapshot():
            return {p.relative_to(self.root): p.read_bytes() for p in self.root.rglob('*') if p.is_file()}

        before = snapshot()
        for apply in (False, True):
            with self.subTest(apply=apply):
                try:
                    with self.assertRaisesRegex(ValueError, reason):
                        project.manage(self.root, 'uninstall', apply)
                finally:
                    self.assertEqual(snapshot(), before)

    def test_uninstall_refuses_uninspectable_claims(self):
        (self.root / 'Game.uproject').write_text('{}')
        project.manage(self.root, 'install', True)
        db = self.root / '.seap/state/claims.db'
        db.parent.mkdir()
        for contents in (b'', b'not a SQLite database' * 20):
            with self.subTest(size=len(contents)):
                db.write_bytes(contents)
                self.assert_uninstall_blocked('Cannot inspect local claims')
        db.unlink()
        with closing(sqlite3.connect(db)) as con:
            con.execute('CREATE TABLE unrelated (id INTEGER)')
        self.assert_uninstall_blocked('Cannot inspect local claims')

    def test_uninstall_refuses_claims_without_payload(self):
        (self.root / 'Game.uproject').write_text('{}')
        project.manage(self.root, 'install', True)
        db = self.root / '.seap/state/claims.db'
        db.parent.mkdir()
        with closing(sqlite3.connect(db)) as con:
            con.execute('CREATE TABLE claims (owner TEXT PRIMARY KEY)')
            self.assertEqual(con.execute('PRAGMA integrity_check').fetchall(), [('ok',)])
        self.assert_uninstall_blocked('Cannot inspect local claims')

    def test_select_reconnect(self):
        options = dict(roles=['coder'], packs=['core','unreal'], only=['seap-ue-build'])
        import inspect
        self.assertIn('only', inspect.signature(hermes.manage).parameters)
        hermes.manage(self.root, 'install', apply=True, **options)
        role = self.root / 'profiles/coder'
        self.assertTrue((role / 'skills/seap-ue-build/SKILL.md').exists())
        self.assertFalse((role / 'skills/seap-ue-mass').exists())
        runtime = role / 'runtime.txt'
        runtime.write_text('retain')
        hermes.manage(self.root, 'doctor')
        hermes.manage(self.root, 'uninstall', apply=True)
        hermes.manage(self.root, 'install', apply=True, reconnect=True, **options)
        self.assertEqual(runtime.read_text(), 'retain')
        receipt = json.loads((self.root / hermes.MARK).read_bytes())
        self.assertEqual(len(receipt['distribution']), 64)
