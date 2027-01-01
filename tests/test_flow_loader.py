"""Exercise the ordinary preview-only entry without a live board or imported router."""
import importlib.util
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
from types import ModuleType
import unittest
from unittest.mock import patch

from pipeline.config import ROOT, distribution


class LoaderTest(unittest.TestCase):
    def test_preimport_pin_and_default_authority(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            router = base / 'old'
            router.mkdir()
            (router / 'install.py').write_text('raise RuntimeError()')
            plugin = base / 'plugin'
            shutil.copytree(ROOT / 'integrations/hermes/seap-flow', plugin)
            db = base / 'disposable.db'
            config = dict(profile='qa', board='test', database=str(db), router=str(router),
                          mode='worker', distribution=distribution())
            (plugin / 'enrollment.json').write_text(json.dumps(config))
            spec = importlib.util.spec_from_file_location('loader_test', plugin / '__init__.py')
            entry = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(entry)
            entry.verify_router(ROOT, config['distribution'])
            entry.register(self)
            self.assertEqual(self.tool['schema']['parameters']['properties']['action']['enum'], ['preview'])
            context = ModuleType('agent.delegation_context')
            context.owned_kanban_task = lambda: 'task'
            with patch.dict(sys.modules, {'agent.delegation_context': context}), patch.dict(
                    os.environ, HERMES_KANBAN_DB=str(db), HERMES_KANBAN_BOARD='test',
                    HERMES_PROFILE='qa', HERMES_SESSION_SOURCE='kanban'):
                for op in ('request', 'accept', 'resolve', 'park'):
                    self.assertIn('Preview only', self.tool['handler']({'action': op}))
                self.assertIn('no import or transition', self.tool['handler']({'action': 'preview'}))
            self.assertFalse(db.exists())

    def register_tool(self, **kwargs):
        self.tool = kwargs

    def register_hook(self, *args):
        self.fail('a preview must not intercept native calls')
