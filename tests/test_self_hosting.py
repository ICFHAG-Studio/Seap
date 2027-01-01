"""Offline smoke tests for SEAP's manually coordinated contributor workflow."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

from pipeline.compass import parse


ROOT = Path(__file__).resolve().parents[1]
COMPASS = 'docs/task-compass.md'
DOMAIN = 'self-hosting'
TEST_PATH = 'tests/test_self_hosting.py'


class SelfHosting(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.project = Path(temp.name)
        for name in ('.seap/seap.toml', '.seap/features.toml', '.seap/providers.toml', COMPASS):
            target = self.project / name
            target.parent.mkdir(exist_ok=True)
            shutil.copyfile(ROOT / name, target)
        # Keep inherited Git settings, hooks and repository paths out of the fixture.
        self.env = {key: value for key, value in os.environ.items() if not key.startswith('GIT_')}
        self.env.update(GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull)

    def run_command(self, command, *, cwd, code=0):
        result = subprocess.run(command, cwd=cwd, env=self.env, text=True,
                                capture_output=True, timeout=15)
        self.assertEqual(result.returncode, code,
                         f'{command}\nstdout: {result.stdout}\nstderr: {result.stderr}')
        return result

    def cli(self, *args, code=0):
        return self.run_command(
            [sys.executable, '-B', '-m', 'pipeline', '--project', str(self.project), *args],
            cwd=ROOT, code=code,
        )

    def git(self, *args):
        return self.run_command(['git', *args], cwd=self.project).stdout.strip()

    def test_manual_providers_and_review_disabled(self):
        # The bootstrap toolkit has no providers command; check the tracked override directly.
        providers = tomllib.loads(
            (self.project / '.seap/providers.toml').read_text(encoding='utf-8'))['providers']
        self.assertEqual(providers['task_management'], 'seap')
        self.assertNotIn('delegation', providers)
        features = tomllib.loads(
            (self.project / '.seap/features.toml').read_text(encoding='utf-8'))['features']
        self.assertIs(features['workflow_review'], False)
        result = self.cli('review-workflow', '--plan', str(self.project / 'plan.json'),
                          '--report', str(self.project / 'report.json'), code=2)
        self.assertIn('Enable workflow_review', result.stderr)

    def commit_fixture(self):
        (self.project / '.gitignore').write_bytes(b'/.seap/state/\n')
        self.git('init', '-q', '--template=')
        self.git('add', '--', '.')
        self.git('-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.org',
                 'commit', '-qm', 'baseline')

    def test_provider_paths_are_scoped_to_their_domains(self):
        routes = (('cli-config', 'pipeline/providers.py'),
                  ('hermes-adapter', 'integrations/hermes/providers.toml'))
        for _, path in routes:
            target = self.project / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b'# fixture\n')
        self.commit_fixture()
        for domain, path in routes:
            with self.subTest(domain=domain):
                for other_domain, other_path in routes:
                    if other_domain != domain:
                        outside = self.cli('claim', domain, '--domains', domain,
                                           '--paths', other_path, code=2)
                        self.assertIn('Outside declared route', outside.stderr)
                receipt = json.loads(self.cli('claim', domain, '--domains', domain,
                                              '--paths', path).stdout)
                self.assertEqual(receipt['paths'], [path])
                self.cli('release', domain, '--run', receipt['run'])

    def test_claim_audit_and_release(self):
        # Audit needs a Git baseline, but the source of the fixture can be an archive.
        path = self.project / TEST_PATH
        path.parent.mkdir()
        path.write_bytes(b'# baseline\n')
        self.commit_fixture()

        receipt = json.loads(self.cli('claim', DOMAIN, '--domains', DOMAIN,
                                      '--paths', TEST_PATH).stdout)
        self.assertEqual(receipt['base'], self.git('rev-parse', 'HEAD'))
        self.assertEqual(receipt['paths'], [TEST_PATH])
        handle = (DOMAIN, '--run', receipt['run'])

        path.write_bytes(b'# edited\n')
        result = self.cli('audit', *handle)
        self.assertEqual(json.loads(result.stdout), {'actual': [TEST_PATH], 'unexpected': []})

        outside = 'unexpected.txt'
        (self.project / outside).write_bytes(b'outside the claim\n')
        result = self.cli('audit', *handle, code=1)
        self.assertEqual(json.loads(result.stdout),
                         {'actual': [TEST_PATH, outside], 'unexpected': [outside]})
        self.cli('release', *handle)
        self.assertIn('Unknown or stale claim', self.cli('audit', *handle, code=2).stderr)

    def test_batch_wait_then_freeze(self):
        companion = 'self-hosting-config'
        members = (DOMAIN, companion)
        routes = parse((self.project / COMPASS).read_text(encoding='utf-8-sig'))
        self.assertTrue(set(members) <= {route.domain for route in routes})
        batch = ('batch', '--tasks', *members, '--ready')
        wait = self.cli(*batch, DOMAIN, code=1)
        self.assertEqual(json.loads(wait.stdout), {'status': 'WAIT', 'pending': [companion]})
        freeze = self.cli(*batch, *members)
        self.assertEqual(json.loads(freeze.stdout), {'status': 'FREEZE', 'pending': []})
