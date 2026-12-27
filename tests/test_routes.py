"""Offline delivery contracts, not agent decision scores."""
import json
import re
import tempfile
import unittest
from pathlib import Path

from pipeline.config import DEFAULTS, ROOT, settings
from pipeline.hermes import PACKS, manage, render


TOPICS = {
    'presentation': 'input ui niagara materials audio sequencer',
    'agents': 'navigation state-tree behavior-tree animation movement collision',
    'content': 'pcg assets tables blueprints streaming',
    'cpp': 'ownership async',
    'modules': 'features plugins',
    'build': 'diagnostics',
    'cook': 'diagnostics',
    'mass': 'compile transition',
    'test': 'headless',
}
ROLES = set('architect hard_architect coder hard_coder reviewer qa_engineer dev_ops '
            'orchestrator documentation_engineer researcher hermes_steward'.split())
UE_ROLES = set('architect hard_architect coder hard_coder reviewer qa_engineer dev_ops researcher'.split())
EDITOR = 'seap-ue-editor'
WORKSPACE_ROLES = ROLES - {'reviewer', 'researcher'}
DIRECT_ROUTES = {
    'seap-ue-agents': {'collision': 'Collision', 'movement': 'Character Movement'},
    'seap-ue-cpp': {'async': 'Async threading'},
    'seap-ue-cook': {'diagnostics': 'Cook/stage'},
    'seap-ue-mass': {'compile': 'Mass compile errors', 'transition': 'Actor-to-Mass transition'},
    'seap-ue-test': {'headless': 'Headless automation'},
    'seap-workspace': {'preservation': 'Worktree preservation'},
}


def direct_routes(text):
    return {(owner, label, ref)
            for owner, line in re.findall(r'^- `([^`]+)`: (.*)$', text, re.M)
            for label, ref in re.findall(r'(?:^|; )([^;`]+) -> `(references/[\w-]+\.md)`', line)}


def expected_routes(owners):
    return {(owner, label, f'references/{topic}.md')
            for owner in owners for topic, label in DIRECT_ROUTES.get(owner, {}).items()}


class Routes(unittest.TestCase):
    def test_identity_is_verbatim_and_settings_are_separate(self):
        cfg = settings(DEFAULTS)
        cfg['language'] = dict(conversation='de', tasks='ru')
        for linked in (False, True):
            files = render(Path('.'), ROLES, PACKS[:-1], cfg, linked)
            for role in ROLES:
                prefix = f'profiles/{role}/'
                source = Path('integrations/hermes') / prefix / 'SOUL.md'
                self.assertEqual(files[prefix + 'SOUL.md'], source.read_bytes())
                routes = files[prefix + 'skills/seap-context/references/routes.md'].decode()
                self.assertIn('conversation in de', routes)
                self.assertIn('card text in ru', routes)

    def test_editor_requires_both_opt_ins_and_grants_no_access(self):
        base = settings(DEFAULTS)
        enabled = {**base, 'features': {**base['features'], 'editor_integration': True}}
        roles = sorted(ROLES)
        with tempfile.TemporaryDirectory() as folder:
            home = Path(folder)
            for linked in (False, True):
                for config, packs in ((base, PACKS), (enabled, ('core', 'editor'))):
                    with self.subTest(linked=linked, packs=packs), self.assertRaisesRegex(ValueError, 'Editor pack requires'):
                        render(home, roles, packs, config, linked)
                default = render(home, roles, PACKS[:-1], enabled, linked)
                opted_in = render(home, roles, PACKS, enabled, linked)
                for role in roles:
                    with self.subTest(role=role, linked=linked):
                        prefix = f'profiles/{role}/'
                        for files, offered in ((default, False), (opted_in, role in UE_ROLES)):
                            cfg = json.loads(files[prefix + 'config.yaml'])
                            self.assertEqual(set(cfg), {'description', 'skills', 'auxiliary'})
                            self.assertEqual(cfg['auxiliary'], {'background_review': {'enabled': False}})
                            self.assertEqual(set(cfg['skills']), {'auto_load', 'external_dirs'})
                            self.assertEqual(cfg['skills']['auto_load'], ['seap-context'])
                            self.assertEqual(EDITOR in cfg['description'].split(': ', 1)[1].split(', '), offered)
                            route = files[prefix + 'skills/seap-context/references/routes.md'].decode()
                            self.assertEqual(f'`{EDITOR}`:' in route, offered)
                            self.assertEqual(any(Path(p).name == EDITOR for p in cfg['skills']['external_dirs']),
                                             offered and linked)
                            self.assertEqual(prefix + f'skills/{EDITOR}/SKILL.md' in files,
                                             offered and not linked)
                        self.assertEqual(opted_in[prefix + 'SOUL.md'], default[prefix + 'SOUL.md'])

    def test_core_and_only_keep_context_and_filter_optional_procedures(self):
        config = settings(DEFAULTS)
        with tempfile.TemporaryDirectory() as folder:
            for linked in (False, True):
                for packs, only, expected in ((('core',), None, set()),
                                              (PACKS[:-1], ['seap-ue-mass'], {'seap-ue-mass'})):
                    with self.subTest(linked=linked, only=only):
                        files = render(Path(folder), ['coder'], packs, config, linked, only)
                        prefix = 'profiles/coder/'
                        route = files[prefix + 'skills/seap-context/references/routes.md'].decode()
                        skills = set(re.findall(r'^- `([^`]+)`:', route, re.M))
                        self.assertEqual({s for s in skills if s.startswith('seap-ue-')}, expected)
                        self.assertIn('seap-context', skills)
                        self.assertIn('seap-debug', skills)
                        self.assertNotIn('seap-kanban', skills)
                        self.assertEqual(direct_routes(route), expected_routes({'seap-workspace'} | expected))

    def test_installed_contract(self):
        for linked in (False, True):
            with tempfile.TemporaryDirectory() as folder:
                home = Path(folder)
                manage(home, 'install', apply=True, linked=linked)
                manage(home, 'doctor')
                self.assertEqual({p.name for p in (home / 'profiles').iterdir()}, {r for r in ROLES})
                for role in ROLES:
                    profile = home / 'profiles' / role
                    config = json.loads((profile / 'config.yaml').read_text())['skills']
                    self.assertEqual(config['auto_load'], ['seap-context'])
                    dirs = [Path(p) for p in config['external_dirs']] + list((profile / 'skills').glob('seap-*'))
                    paths = {p.name: p for p in dirs}
                    routes = (paths['seap-context'] / 'references/routes.md').read_text(encoding='utf8')
                    self.assertCountEqual(re.findall(r'^- `([^`]+)`:', routes, re.M), paths.keys())
                    owners = set()
                    if role in WORKSPACE_ROLES:
                        owners.add('seap-workspace')
                    if role in UE_ROLES:
                        owners.add('seap-ue-cook')
                    if role in UE_ROLES - {'researcher'}:
                        owners.add('seap-ue-test')
                    if role in UE_ROLES - {'dev_ops'}:
                        owners.update(('seap-ue-agents', 'seap-ue-cpp', 'seap-ue-mass'))
                    self.assertEqual(direct_routes(routes), expected_routes(owners), role)
                    for owner, _, ref in direct_routes(routes):
                        self.assertIn(ref, (paths[owner] / 'SKILL.md').read_text(encoding='utf8'))
                        self.assertTrue((paths[owner] / ref).read_text(encoding='utf8').strip())
                    for name, path in paths.items():
                        source = ROOT / 'skills' / name
                        self.assertEqual((source / 'SKILL.md').read_bytes(), (path / 'SKILL.md').read_bytes())
                        for ref in source.glob('references/*.md'):
                            self.assertEqual(ref.read_bytes(), (path / 'references' / ref.name).read_bytes())
                    if role in ('architect', 'hard_architect', 'coder', 'hard_coder', 'reviewer', 'qa_engineer'):
                        for group, topics in TOPICS.items():
                            skill = paths['seap-ue-' + group]
                            for topic in topics.split():
                                ref = 'references/' + topic + '.md'
                                self.assertIn(ref, (skill / 'SKILL.md').read_text(encoding='utf8'))
                                self.assertTrue((skill / ref).read_bytes())
