"""Public build preview and delivered board procedure regression checks."""
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from pipeline.config import DEFAULTS, ROOT, settings
from pipeline.hermes import render


class ManualContracts(unittest.TestCase):
    def test_board_preflight_and_gate_reference_delivered(self):
        for role in ('orchestrator', 'reviewer', 'qa_engineer'):
            files = render(ROOT, [role], ['core', 'kanban'], settings(), False)
            base = f'profiles/seap-{role}/skills/seap-kanban/'
            self.assertIn(b'references/exact-pair.md', files[base + 'SKILL.md'])
            ref = files[base + 'references/exact-pair.md'].decode()
            for term in ('[gate:review]', '[gate:qa]', '[gate:landing]', '[gate:landing-s]',
                         'metadata.commit', 'metadata.tree', 'qa_required: false', 'manual handoff'):
                self.assertIn(term, ref)

    def test_build_preview_uses_positive_runner_deadline(self):
        with tempfile.TemporaryDirectory() as temp:
            project = Path(temp)
            cfg = project / '.seap'
            shutil.copytree(DEFAULTS, cfg)
            (project / 'Example.uproject').write_text('{}')
            config = cfg / 'seap.toml'
            original = config.read_text()
            self.assertIn('timeout_seconds = 3600', original)
            for value in (17, 0):
                config.write_text(original.replace('timeout_seconds = 3600', f'timeout_seconds = {value}'))
                proc = subprocess.run([sys.executable, '-B', '-m', 'pipeline', '--project', str(project),
                                       'ue-build', '--target', 'ExampleEditor'], capture_output=True, cwd=ROOT)
                if value:
                    self.assertEqual(proc.returncode, 0, proc.stderr)
                    self.assertEqual(json.loads(proc.stdout)['timeout_seconds'], value)
                else:
                    self.assertNotEqual(proc.returncode, 0)
