import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class NativeHome(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name) / 'Existing team'
        self.role = self.home / 'profiles/reviewer'
        self.role.mkdir(parents=True)
        self.soul = self.role / 'SOUL.md'
        self.soul.write_bytes(b'original')
        self.config = self.role / 'config.yaml'
        self.config.write_bytes(b'model: local')
        self.skill = self.role / 'skills/seap-context/SKILL.md'
        self.skill.parent.mkdir(parents=True)
        self.skill.write_bytes(b'custom')

    def launch(self, *args, answer='', code=0):
        proc = subprocess.run([sys.executable, '-B', ROOT / 'install.py', self.home, '--roles', 'reviewer', *args],
                              cwd=self.home.parent, text=True, capture_output=True, input=answer)
        self.assertEqual(proc.returncode, code, proc.stderr)
        return proc.stdout

    def test_native_overlay_and_force(self):
        self.assertIn('SOUL.md.ToMerge', self.launch('--preview'))
        self.launch(answer='n\n')
        self.assertFalse((self.home / '.seap-install.json').exists())
        self.launch('--apply')
        self.assertFalse((self.home / '.seap').exists())
        self.assertEqual(list(self.role.parent.iterdir()), [self.role])
        self.assertEqual(self.skill.read_bytes(), b'custom')
        side = self.role / 'SOUL.md.ToMerge'
        proposed = side.read_bytes()
        self.assertEqual(proposed, (ROOT / 'integrations/hermes/profiles/reviewer/SOUL.md').read_bytes())
        self.assertIn('Installed roles: reviewer', (self.role / 'skills/seap-context/references/routes.md').read_text(encoding='utf8'))
        self.assertEqual(self.soul.read_bytes(), b'original')
        side.write_bytes(b'notes')
        self.launch('--force', '--preview')
        self.assertEqual(self.soul.read_bytes(), b'original')
        self.launch('--force', '--apply')
        self.assertEqual(self.soul.read_bytes(), proposed)
        routes = self.role / 'skills/seap-context/references/routes.md'
        self.assertIn('Installed roles: reviewer', routes.read_text(encoding='utf8'))
        self.assertEqual(side.read_bytes(), b'notes')
        self.assertEqual(self.config.read_bytes(), b'model: local')
        self.assertTrue((self.role / 'config.yaml.ToMerge').is_file())
        self.assertFalse((self.role / 'skills/.no-bundled-skills').exists())
        for op in ('doctor', 'uninstall'):
            subprocess.run([sys.executable, '-B', ROOT / 'installers/install_hermes.py', op,
                            '--home', self.home, '--apply'], check=True, capture_output=True)
        self.assertEqual(self.soul.read_bytes(), b'original')
        self.assertEqual(self.skill.read_bytes(), b'custom')
        self.assertEqual(side.read_bytes(), b'notes')
        self.assertEqual(self.config.read_bytes(), b'model: local')

    def test_force_not_for_project(self):
        project = self.home.parent / 'Game'
        project.mkdir()
        p = subprocess.run([sys.executable, '-B', ROOT / 'install.py', project, '--force', '--apply'], capture_output=True)
        self.assertNotEqual(p.returncode, 0)
        self.assertFalse(list(project.iterdir()))
