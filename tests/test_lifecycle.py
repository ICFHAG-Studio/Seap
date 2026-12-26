import json
import tempfile
import unittest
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
        with self.assertRaises(ValueError):
            project.manage(self.root, 'uninstall', True)
        flow.release(db, 'worker')
        flags = config / 'features.toml'
        flags.write_bytes(flags.read_bytes().replace(b'build_batching = true', b'build_batching = false'))
        project.manage(self.root, 'doctor')
        project.manage(self.root, 'uninstall', True)
        self.assertTrue(flags.is_file())
        self.assertTrue((config / '.gitignore').is_file())

    def test_select_reconnect(self):
        options = dict(roles=['coder'], packs=['core','unreal'], only=['seap-ue-build'])
        import inspect
        self.assertIn('only', inspect.signature(hermes.manage).parameters)
        hermes.manage(self.root, 'install', apply=True, **options)
        role = self.root / 'profiles/seap-coder'
        self.assertTrue((role / 'skills/seap-ue-build/SKILL.md').exists())
        self.assertFalse((role / 'skills/seap-ue-mass').exists())
        runtime = role / 'runtime.txt'
        runtime.write_text('retain')
        hermes.manage(self.root, 'doctor')
        hermes.manage(self.root, 'uninstall', apply=True)
        with self.assertRaises(ValueError):
            hermes.manage(self.root, 'install', apply=True, **options)
        hermes.manage(self.root, 'install', apply=True, reconnect=True, **options)
        self.assertEqual(runtime.read_text(), 'retain')
        receipt = json.loads((self.root / hermes.MARK).read_bytes())
        self.assertEqual(len(receipt['distribution']), 64)
