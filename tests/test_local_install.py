import json
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class LocalInstall(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.git('init', '-q')
        self.exclude = self.root / '.git/info/exclude'
        self.exclude.parent.mkdir(exist_ok=True)
        self.exclude.write_bytes(b'# keep')
        (self.root / 'AGENTS.md').write_bytes(b'local')

    def git(self, *args):
        return subprocess.check_output(['git', *args], cwd=self.root)

    def launch(self, *args):
        return subprocess.check_output([sys.executable, '-B', ROOT / 'install.py', self.root, *args], cwd=self.root)

    def test_settings_and_inert_instructions(self):
        (self.root / 'Game.uproject').write_text('{}')
        self.launch('--apply')
        cfg = self.root / '.seap'
        self.assertEqual((self.root / 'AGENTS.md').read_bytes(), b'local')
        self.assertTrue((self.root / 'AGENTS.md.ToMerge').is_file())
        (self.root / 'AGENTS.md.ToMerge').unlink()
        self.launch('--apply')
        self.assertFalse((self.root / 'AGENTS.md.ToMerge').exists())
        self.assertNotIn('routes', tomllib.loads((cfg / 'seap.toml').read_text()))
        self.assertTrue((cfg / 'README.md').is_file())

    def test_no_local_ignore(self):
        self.launch('--apply', '--no-local-ignore')
        self.assertEqual(self.exclude.read_bytes(), b'# keep')
        self.assertTrue((self.root / 'AGENTS.md.ToMerge').is_file())

    def test_update_preserves_settings_and_previous_ownership(self):
        (self.root / 'Game.uproject').write_text('{}')
        subprocess.check_call([sys.executable, '-B', ROOT / 'installers/install_unreal_project.py',
                               '--project', self.root, '--apply'], stdout=subprocess.DEVNULL)
        cfg = self.root / '.seap'
        receipt = cfg / 'unreal-install.json'
        old = json.loads(receipt.read_bytes())
        old['distribution'] = 'a' * 64
        for name in ('AGENTS.md.ToMerge', '.seap/README.md'):
            del old['files'][name]
            (self.root / name).unlink()
        receipt.write_text(json.dumps(old))
        settings = cfg / 'seap.toml'
        custom = settings.read_bytes().replace(b'en"', b'ru"')
        settings.write_bytes(custom)
        self.launch('--preview')
        self.assertEqual(json.loads(receipt.read_bytes()), old)
        self.launch('--apply')
        self.assertEqual(settings.read_bytes(), custom)
        self.assertFalse((cfg / 'seap.toml.ToMerge').exists())
        self.assertFalse((cfg / 'README.md').exists())
        self.assertFalse((self.root / 'AGENTS.md.ToMerge').exists())
        updated = json.loads(receipt.read_bytes())
        self.assertIn('.seap/features.toml', updated['files'])
        self.assertNotIn('.seap/seap.toml', updated['files'])
        self.launch('--apply')

    def test_upgrade_local_ignore(self):
        self.exclude.write_bytes(b'# keep\n# SEAP local files\n/.seap/\n/AGENTS.md.ToMerge\n/docs/task-compass.md.ToMerge\n# custom\n/private/\n')
        self.launch('--apply')
        for key in ('AGENTS.md.ToMerge', 'docs/task-compass.md.ToMerge', '.seap/features.toml.ToMerge',
                    '.seap/templates/Actor.h.in.ToMerge'):
            target = self.root / key
            target.parent.mkdir(exist_ok=True, parents=True)
            target.touch()
            self.assertIn(key.encode(), self.git('status', '--porcelain', '-uall'))
        self.assertIn(b'# custom\n/private/', self.exclude.read_bytes())
        self.assertTrue(self.git('check-ignore', '.seap/features.toml'))

    def test_local_excludes(self):
        self.launch('--preview')
        self.assertEqual(self.exclude.read_bytes(), b'# keep')
        self.launch('--apply')
        first = self.exclude.read_bytes()
        self.assertTrue(first.startswith(b'# keep'))
        self.assertTrue(self.git('check-ignore', '.seap/features.toml'))
        self.assertFalse((self.root / '.gitignore').exists())
        self.launch('--apply')
        self.assertEqual(first, self.exclude.read_bytes())
        self.assertIn(b'AGENTS.md', self.git('status', '--porcelain'))

