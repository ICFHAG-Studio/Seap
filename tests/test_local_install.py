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
        self.assertIn(b'NO_OP', self.launch('--apply'))
        self.assertEqual(self.exclude.read_bytes(), b'# keep')

    def test_resume_exclusions_after_initial_receipt(self):
        launcher = self.root.parent / (self.root.name + '-interrupt.py')
        self.addCleanup(launcher.unlink, missing_ok=True)
        launcher.write_text(
            'import os, sys\nfrom pathlib import Path\n'
            'sys.path.insert(0, str(Path(sys.argv.pop(1))))\n'
            'import install\n'
            'def interrupt(plan):\n    os._exit(42)\n'
            'install.append_exclusions = interrupt\ninstall.main()\n', encoding='utf-8')
        failed = subprocess.run([sys.executable, '-B', launcher, ROOT, self.root, '--apply'],
                                cwd=self.root, capture_output=True)
        self.assertEqual(failed.returncode, 42, failed.stderr)
        self.assertTrue((self.root / '.seap/project-install.json').is_file())
        self.assertIn(b'.seap/features.toml', self.git('status', '--porcelain', '-uall'))
        custom = b'# keep\r\n/private/\r\n# unrelated edit after interruption\r\n'
        self.exclude.write_bytes(custom)
        self.assertNotIn(b'NO_OP', self.launch('--preview'))
        self.assertEqual(self.exclude.read_bytes(), custom)
        self.assertNotIn(b'NO_OP', self.launch('--no-local-ignore', '--apply'))
        self.assertEqual(self.exclude.read_bytes(), custom)
        self.launch('--apply')
        self.assertTrue(self.exclude.read_bytes().startswith(custom))
        self.assertNotIn(b'.seap/features.toml', self.git('status', '--porcelain', '-uall'))
        self.assertIn(b'AGENTS.md.ToMerge', self.git('status', '--porcelain', '-uall'))
        before = {p: p.stat().st_mtime_ns for p in (self.exclude, *self.root.joinpath('.seap').rglob('*'))}
        result = subprocess.run([sys.executable, '-B', ROOT / 'install.py', self.root], cwd=self.root,
                                stdin=subprocess.DEVNULL, capture_output=True, check=True)
        self.assertIn(b'NO_OP', result.stdout)
        self.assertEqual({p: p.stat().st_mtime_ns for p in before}, before)
        self.exclude.write_bytes(custom)
        self.assertIn(b'NO_OP', self.launch('--apply'))
        self.assertEqual(self.exclude.read_bytes(), custom)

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

