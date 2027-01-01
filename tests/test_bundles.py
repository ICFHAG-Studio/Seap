import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class Bundles(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.project = Path(tmp.name) / 'Test Game'
        self.project.mkdir()
        self.home = self.project.parent / 'Team'

    def call(self, target, *args, code=0):
        script = ROOT / 'installers' / f'install_{target}.py'
        self.assertTrue(script.is_file(), script)
        result = subprocess.run([sys.executable, '-B', str(script), *args], cwd=self.project,
                                text=True, capture_output=True)
        self.assertEqual(result.returncode, code, result.stderr)
        return result.stdout

    def test_reviewed_distribution(self):
        (self.project / 'Game.uproject').write_text('{}')
        for target, args, output in (
            ('hermes', ['--home', self.home], self.home),
            ('unreal_project', ['--project', self.project], self.project / '.seap'),
        ):
            key = json.loads(self.call(target, *args))['distribution']
            self.call(target, *args, '--expect-distribution', '0' * 64, '--apply', code=2)
            self.assertFalse(output.exists())
            self.call(target, *args, '--expect-distribution', key, '--apply')
            self.call(target, 'doctor', *args)

    def test_profiles(self):
        sources = list((ROOT / 'integrations/hermes/profiles').glob('*/SOUL.md'))
        self.assertEqual(len(sources), 11)
        self.call('hermes', '--home', self.home)
        self.assertFalse(self.home.exists())
        self.call('hermes', '--home', self.home, '--apply')
        for source in sources:
            installed = self.home / 'profiles' / source.parent.name / 'SOUL.md'
            self.assertTrue(installed.read_text(encoding='utf8').startswith(source.read_text(encoding='utf8')))
        self.assertFalse(list(self.project.iterdir()))

    def test_unreal(self):
        args = ['--project', self.project]
        self.call('unreal_project', *args, '--apply', code=2)
        self.assertFalse(list(self.project.iterdir()))
        (self.project / 'Game.uproject').write_text('{"EngineAssociation":"5.9"}')
        self.call('unreal_project', *args)
        folder = self.project / '.seap'
        self.assertFalse(folder.exists())
        self.call('unreal_project', *args, '--apply')
        self.call('unreal_project', *args, '--apply')
        self.call('unreal_project', 'doctor', *args)
        template = folder / 'templates/Actor.h.in'
        body = template.read_text()
        self.assertEqual(re.findall(r'^(public|protected|private):', body, re.M),
                         ['public', 'protected', 'private'] * 2)
        self.assertLess(body.index('Blueprint functions'), body.index('C++ functions'))
        self.assertLess(body.index('C++ functions'), body.index('Bindable delegates'))
        self.assertLess(body.index('Blueprint properties'), body.index('C++ properties'))
        self.assertFalse(self.home.exists())
        custom = template.read_bytes().replace(b'\r\n', b'\n').replace(b'\n', b'\r\n') + b'// custom\r\n'
        template.write_bytes(custom)
        self.call('unreal_project', 'doctor', *args, code=2)
        self.call('unreal_project', 'uninstall', *args, '--apply')
        self.assertEqual(template.read_bytes(), custom)
        self.assertFalse((folder / 'features.toml').exists())

    def test_unreal_ownership_survives_crlf_checkout(self):
        (self.project / 'Game.uproject').write_text('{}')
        installed = json.loads(self.call('unreal_project', '--project', self.project, '--apply'))
        for args in (('init', '-q'), ('config', 'core.autocrlf', 'false'), ('add', '.'),
                     ('-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.org',
                      'commit', '-qm', 'installed')):
            subprocess.run(['git', '-C', self.project, *args], check=True, capture_output=True)
        checkout = self.project.parent / 'Windows checkout'
        subprocess.run(['git', 'clone', '-q', '-c', 'core.autocrlf=true', '--local',
                        self.project, checkout], check=True, capture_output=True)
        template = checkout / '.seap/templates/Actor.h.in'
        self.assertIn(b'\r\n', template.read_bytes())
        args = ['--project', checkout]
        doctor = json.loads(self.call('unreal_project', 'doctor', *args))
        self.assertEqual(doctor['customized'], [])
        self.assertEqual(doctor['managed'], installed['managed'])
        reinstall = json.loads(self.call('unreal_project', *args, '--apply'))
        self.assertFalse(reinstall['changed'])
        self.call('unreal_project', 'uninstall', *args, '--apply')
        for name in installed['managed']:
            self.assertFalse((checkout / name).exists(), name)
        self.assertFalse((checkout / '.seap/unreal-install.json').exists())

    def test_unreal_obstructed_parent(self):
        (self.project / 'Game.uproject').write_text('{}')
        blocker = self.project / 'docs'
        blocker.write_text('preserve')
        for flags in ([], ['--apply']):
            self.call('unreal_project', '--project', self.project, *flags, code=2)
            self.assertFalse((self.project / '.seap').exists())
            self.assertEqual(blocker.read_text(), 'preserve')

    def test_one_step_project(self):
        (self.project / 'Game.uproject').write_text('{}')
        compass = self.project / 'docs/task-compass.md'
        compass.parent.mkdir()
        custom = (ROOT / 'docs/examples/task-compass.md').read_bytes() + b'\nProject policy.\n'
        compass.write_bytes(custom)
        command = [sys.executable, '-B', ROOT / 'install.py', self.project]
        def launch(answer):
            p = subprocess.run(command, input=answer, text=True, capture_output=True, cwd=self.project.parent)
            self.assertEqual(p.returncode, 0, p.stderr)
            return p.stdout
        self.assertIn('ToMerge', launch('n\n'))
        self.assertFalse((self.project / '.seap').exists())
        self.assertIn('Verified', launch('y\n'))
        self.assertEqual(compass.read_bytes(), custom)
        self.assertTrue((self.project / '.seap/templates/Actor.h.in').exists())
        self.assertTrue((compass.parent / 'task-compass.md.ToMerge').exists())
        self.assertIn('Verified', launch(''))
        self.call('unreal_project', 'uninstall', '--project', self.project, '--apply')
        self.assertEqual(list(compass.parent.iterdir()), [compass])

    def test_merge_templates(self):
        (self.project / 'Game.uproject').write_text('{}')
        compass = self.project / 'docs/task-compass.md'
        compass.parent.mkdir()
        compass.write_bytes(b'custom')
        side = compass.with_name('task-compass.md.ToMerge')
        args = ['--project', self.project]
        preview = json.loads(self.call('unreal_project', *args))
        self.assertFalse(side.exists())
        self.assertIn('docs/task-compass.md.ToMerge', preview.get('to_merge', []))
        self.call('unreal_project', *args, '--apply')
        self.assertEqual(side.read_bytes(), (ROOT / 'docs/examples/task-compass.md').read_bytes())
        self.assertEqual(compass.read_bytes(), b'custom')
        side.write_bytes(b'work in progress')
        self.call('unreal_project', *args, '--apply')
        self.call('unreal_project', 'doctor', *args)
        self.call('unreal_project', 'uninstall', *args, '--apply')
        self.assertEqual(side.read_bytes(), b'work in progress')
        self.call('unreal_project', *args, '--apply')
        self.assertEqual(side.read_bytes(), b'work in progress')
        self.assertFalse(list(self.project.rglob('*.ToMerge.ToMerge')))

    def test_existing_project(self):
        (self.project / 'Game.uproject').write_text('{}')
        compass = self.project / 'docs/task-compass.md'
        compass.parent.mkdir()
        compass.write_text('project map')
        template = self.project / '.seap/templates/Actor.h.in'
        template.parent.mkdir(parents=True)
        source = (ROOT / 'integrations/unreal/templates/Actor.h.in').read_bytes()
        preexisting = source.replace(b'\r\n', b'\n').replace(b'\n', b'\r\n')
        template.write_bytes(preexisting)
        for action in ('install', 'doctor', 'uninstall'):
            plan = json.loads(self.call('unreal_project', action, '--project', self.project, '--apply'))
            self.assertIn('.seap/templates/Actor.h.in', plan['preserved'])
        self.assertEqual(compass.read_text(), 'project map')
        self.assertEqual(template.read_bytes(), preexisting)
        self.assertFalse((self.project / '.seap/unreal-install.json').exists())

    def test_project_reinstall_preserves_single_custom_settings_file(self):
        (self.project / 'Game.uproject').write_text('{}')
        args = ['--project', self.project]
        self.call('unreal_project', *args, '--apply')
        config = self.project / '.seap'
        flags = config / 'features.toml'
        custom = flags.read_bytes().replace(b'build_batching = true', b'build_batching = false')
        flags.write_bytes(custom)
        self.call('unreal_project', 'uninstall', *args, '--apply')
        self.assertFalse((config / 'seap.toml').exists())
        self.call('unreal_project', *args)
        self.assertFalse((config / 'seap.toml').exists())
        self.call('unreal_project', *args, '--apply')
        self.call('unreal_project', 'doctor', *args)
        self.call('unreal_project', 'uninstall', *args, '--apply')
        self.assertEqual(flags.read_bytes(), custom)
        self.assertFalse((config / 'seap.toml').exists())

    def test_board_dependencies(self):
        for addon in ('seap-kanban-sizing', 'seap-kanban-rework'):
            with self.subTest(addon=addon):
                home = self.home / addon
                args = ['--home', home, '--roles', 'orchestrator', '--packs', 'core', 'kanban', '--only', addon]
                self.call('hermes', *args, '--apply', code=2)
                self.assertFalse(home.exists())
                self.call('hermes', *args, 'seap-kanban', '--apply')
                self.call('hermes', 'doctor', '--home', home)
        for name, extra, expected in (
            ('manual', ['--packs', 'core'], set()),
            ('partial', ['--packs', 'core', 'kanban', '--only', 'seap-kanban'], {'seap-kanban'}),
            ('board', ['--packs', 'core', 'kanban'],
             {'seap-kanban', 'seap-kanban-sizing', 'seap-kanban-rework'}),
        ):
            with self.subTest(name=name):
                home = self.home / name
                args = ['--home', home]
                self.call('hermes', *args, '--roles', 'orchestrator', *extra, '--apply')
                self.call('hermes', 'doctor', *args)
                profile = home / 'profiles/orchestrator'
                soul = (profile / 'SOUL.md').read_text(encoding='utf8')
                router = (profile / 'skills/seap-context/references/routes.md').read_text(encoding='utf8')
                self.assertEqual(set(re.findall(r'seap-kanban[-a-z]*', router)), expected)
                self.assertEqual({p.name for p in (profile / 'skills').glob('seap-kanban*')}, expected)
                (profile / 'SOUL.md').write_text(soul + ' Use missing procedure.', encoding='utf8')
                self.call('hermes', 'doctor', *args, code=2)
