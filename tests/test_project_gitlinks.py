import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class ProjectGitlinks(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        fixture = Path(temp.name)
        self.project = fixture / 'project'
        dependency = fixture / 'other-library'
        self.submodule = self.project / 'vendor' / 'other-library'
        hooks = fixture / 'empty-hooks'
        hooks.mkdir()
        for root in (dependency, self.project):
            root.mkdir()
            self.git(root, 'init', '-q')
            self.git(root, 'config', 'core.hooksPath', hooks)
            self.git(root, 'config', 'commit.gpgsign', 'false')
        (dependency / 'library.txt').write_bytes(b'fixture library\n')
        self.git(dependency, 'add', 'library.txt')
        self.git(dependency, 'commit', '-qm', 'Library baseline')
        self.cli('init', '--apply')
        self.git(self.project, '-c', 'protocol.file.allow=always', 'submodule', 'add',
                 '--name', 'other-library', '--', dependency, 'vendor/other-library')
        self.git(self.submodule, 'config', 'core.hooksPath', hooks)
        self.git(self.submodule, 'config', 'commit.gpgsign', 'false')
        self.git(self.project, 'config', '-f', '.gitmodules', 'submodule.other-library.ignore', 'all')
        self.git(self.project, 'add', '.')
        self.git(self.project, 'commit', '-qm', 'Project with an unrelated submodule')

        plan = dict(schema=1, commit=self.git(self.project, 'rev-parse', 'HEAD'),
                    tree=self.git(self.project, 'rev-parse', 'HEAD^{tree}'),
                    engine='Python fixture', target='offline', tasks={'project': ['Smoke']}, interactions=[])
        self.plan_file = fixture / 'plan.json'
        self.plan_file.write_text(json.dumps(plan), encoding='utf-8')
        self.pin = self.cli('pin', self.plan_file).strip()
        binary = 'c' * 64
        report = dict(ready=['project'], review=dict(plan=self.pin, verdict='APPROVE'),
                      build=dict(plan=self.pin, binary=binary, status='PASS',
                                 engine=plan['engine'], target=plan['target']),
                      qa=dict(plan=self.pin, binary=binary), incidents=[], results={'Smoke': 'PASS'})
        self.report_file = fixture / 'report.json'
        self.report_file.write_text(json.dumps(report), encoding='utf-8')

    def git(self, root, *args):
        return subprocess.check_output(['git', '-C', root, '-c', 'user.name=Fixture',
                                        '-c', 'user.email=fixture@example.org', *args], text=True).strip()

    def cli(self, *args, code=0):
        result = subprocess.run([sys.executable, '-B', '-m', 'pipeline', '--project', self.project, *args],
                                text=True, capture_output=True)
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        return result.stderr if code == 2 else result.stdout

    def verify(self, *, code=0):
        return self.cli('verify', '--plan', self.plan_file, '--report', self.report_file,
                        '--approved-pin', self.pin, code=code)

    def assert_candidate_rejects_hidden_change(self):
        # Ordinary status honors .gitmodules; candidate checks must override it.
        self.assertEqual(self.git(self.project, 'status', '--porcelain=v1'), '')
        self.assertIn('Dirty candidate', self.cli('pin', self.plan_file, code=2))
        self.assertIn('Dirty candidate', self.verify(code=2))

    def test_clean_unrelated_submodule_allows_pin_and_verify(self):
        self.assertRegex(self.pin, r'^[0-9a-f]{64}$')
        self.assertEqual(json.loads(self.verify())['status'], 'PASS')

    def test_dirty_submodule_blocks_pin_and_verify_even_when_ignored(self):
        (self.submodule / 'library.txt').write_bytes(b'local edit\n')
        self.assertEqual(self.git(self.submodule, 'rev-parse', 'HEAD'),
                         self.git(self.project, 'rev-parse', 'HEAD:vendor/other-library'))
        self.assert_candidate_rejects_hidden_change()

    def test_moved_submodule_head_blocks_pin_and_verify_even_when_ignored(self):
        self.git(self.submodule, 'commit', '--allow-empty', '-qm', 'New library revision')
        self.assertEqual(self.git(self.submodule, 'status', '--porcelain=v1'), '')
        self.assertNotEqual(self.git(self.submodule, 'rev-parse', 'HEAD'),
                            self.git(self.project, 'rev-parse', 'HEAD:vendor/other-library'))
        self.assert_candidate_rejects_hidden_change()
