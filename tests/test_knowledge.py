import json
import tempfile
import tomllib
import unittest
from pathlib import Path

from pipeline.hermes import ROOT, HERMES, ROLES, manage


class Knowledge(unittest.TestCase):
    def test_handoff_decisions_in_rendered_profiles(self):
        with tempfile.TemporaryDirectory() as tmp:
            for packs in (['core'], ['core', 'kanban']):
                home = Path(tmp) / packs[-1]
                manage(home, 'install', packs=packs, apply=True)
                def soul(role):
                    return (home / 'profiles' / role / 'SOUL.md').read_text(encoding='utf8')
                with self.subTest(packs=packs, role='orchestrator'):
                    text = soul('orchestrator')
                    self.assertIn('both authorized board tools and the installed board procedure', text)
                    router = home / 'profiles/orchestrator/skills/seap-context'
                    routes = (router / 'references/routes.md').read_text(encoding='utf8')
                    self.assertEqual('seap-kanban' in routes, 'kanban' in packs)
                with self.subTest(packs=packs, role='qa_engineer'):
                    self.assertIn('every tier L change', soul('qa_engineer'))
                with self.subTest(packs=packs, role='documentation_engineer'):
                    self.assertIn('link to the recorded approval', soul('documentation_engineer'))

    def test_role_decision_delivery(self):
        # Delivery anchors, not a score for a live agent.
        decisions = {
            'architect': 'relevancy, dormancy',
            'coder': 'protected refs',
            'dev_ops': 'dedicated-server',
            'documentation_engineer': 'DevOps',
            'hard_architect': 'generation latency',
            'hard_coder': 'execution order',
            'hermes_steward': 'OS ACLs',
            'orchestrator': 'at least two',
            'qa_engineer': 'expiry',
            'researcher': 'datum/projection',
            'reviewer': 'dormancy',
        }
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            manage(home, "install", apply=True)
            for role, anchor in decisions.items():
                with self.subTest(role=role):
                    body = (home / "profiles" / role / "SOUL.md").read_text(encoding="utf8")
                    template = (HERMES / 'profiles' / role / 'SOUL.md').read_text(encoding='utf8').strip()
                    self.assertEqual(template, body.strip())
                    self.assertIn(anchor, body)
                    self.assertNotIn('## SEAP verification', template)

    def test_handoffs_and_routes(self):
        with tempfile.TemporaryDirectory() as tmp:
            manage(Path(tmp), 'install', apply=True)
            root = Path(tmp) / 'profiles'
            qa = root / 'qa_engineer'
            self.assertIn('automated regression', (qa / 'SOUL.md').read_text(encoding='utf8'))
            self.assertIn('Ensure condition failed', (qa / 'skills/seap-qa/SKILL.md').read_text(encoding='utf8'))
            for role in ('coder', 'hard_coder', 'architect', 'reviewer', 'qa_engineer'):
                skills = root / role / 'skills'
                routes = (skills / 'seap-context/references/routes.md').read_text(encoding='utf8')
                for term in ('Niagara', 'UMG', 'Enhanced Input', 'StateTree', 'World Partition', 'DataTable'):
                    self.assertIn(term, routes)
            for role in ROLES:
                self.assertIn('Handoff', (root / role / 'SOUL.md').read_text(encoding='utf8'))

    def test_catalog(self):
        data = tomllib.loads((HERMES / 'catalog.toml').read_text(encoding='utf8'))
        names = sum(data['packs'].values(), [])
        self.assertEqual(len(names), len(set(names)))
        self.assertEqual(set(names), {p.parent.name for p in (ROOT / 'skills').glob('*/SKILL.md')})
        self.assertEqual(set(ROLES), set(data['roles']))
        self.assertEqual(set(names), set(sum(data['roles'].values(), [])))
        required = {'orchestrator': 'kanban-sizing', 'reviewer': 'review', 'qa_engineer': 'qa',
                    'coder': 'ue-abilities', 'hard_coder': 'ue-prediction', 'architect': 'architecture',
                    'hard_architect': 'migration', 'documentation_engineer': 'docs',
                    'dev_ops': 'ue-cook', 'researcher': 'research', 'hermes_steward': 'hermes-audit'}
        for role, skill in required.items():
            self.assertIn('seap-' + skill, data['roles'][role])

    def test_reference_delivery_and_drift(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / 'home'
            manage(home, 'install', roles=['coder'], apply=True)
            profile = home / 'profiles/coder'
            config = json.loads((profile / 'config.yaml').read_text())
            self.assertEqual(config['skills']['auto_load'], ['seap-context'])
            index = profile / 'skills/seap-context/references/routes.md'
            self.assertTrue(index.is_file())
            routes = index.read_text(encoding='utf8')
            self.assertIn('seap-ue-abilities', routes)
            self.assertNotIn('seap-ue-editor', routes)
            for src in (ROOT / 'skills').glob('*/references/*.md'):
                if (profile / 'skills' / src.parents[1].name).is_dir():
                    self.assertEqual(src.read_bytes(), (profile / src.relative_to(ROOT)).read_bytes())
            index.write_text('local edits')
            with self.assertRaises(ValueError):
                manage(home, 'doctor')

    def test_core_routes(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / 'team'
            manage(home, 'install', roles=['coder'], packs=['core'], apply=True)
            routes = home / 'profiles/coder/skills/seap-context/references/routes.md'
            self.assertTrue(routes.exists())
            text = routes.read_text(encoding='utf8')
            self.assertNotIn('seap-ue-', text)
            self.assertNotIn('seap-kanban', text)
            self.assertIn('seap-debug', text)
