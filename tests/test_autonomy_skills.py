"""Verify installed autonomy routes, not live dispatch or agent behavior."""
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ROLES = set('architect hard_architect coder hard_coder reviewer qa_engineer dev_ops '
            'orchestrator documentation_engineer researcher hermes_steward'.split())
UI_ROLES = {'architect', 'hard_architect', 'coder', 'hard_coder', 'reviewer', 'qa_engineer', 'dev_ops'}
BOARD_REFS = {
    'lifecycle': ('designated resolver', 'mere comment', 'manual ledger'),
    'sizing': ('70%', 'at least two concrete reasons'),
    'rework': ('unchanged pair', 'without rewriting its verdict'),
    'exact-pair': ('metadata.commit', 'metadata.tree', 'NOT RUN', 'BLOCKED'),
}
ALIASES = {
    'sizing': {'orchestrator'},
    'rework': {'orchestrator', 'coder', 'hard_coder', 'reviewer', 'qa_engineer'},
}


class AutonomySkills(unittest.TestCase):
    def install(self, directory, *args, code=0):
        result = subprocess.run(
            [sys.executable, '-B', str(ROOT / 'installers/install_hermes.py'), *map(str, args)],
            cwd=directory, capture_output=True, text=True, check=False,
        )
        self.assertEqual(result.returncode, code, result.stderr)
        return result

    def check_ref(self, skills, owner, topic, *anchors):
        relative = Path(owner) / 'references' / f'{topic}.md'
        self.assertEqual((skills / relative).read_bytes(), (ROOT / 'skills' / relative).read_bytes())
        body = (skills / relative).read_text(encoding='utf-8')
        for anchor in anchors:
            self.assertIn(anchor, body)

    def check_board(self, skills, routes, role, aliases=True):
        self.assertIn('`seap-kanban`:', routes)
        body = (skills / 'seap-kanban/SKILL.md').read_text(encoding='utf-8')
        for topic, anchors in BOARD_REFS.items():
            self.assertIn(f'references/{topic}.md', body)
            self.check_ref(skills, 'seap-kanban', topic, *anchors)
        for topic, roles in ALIASES.items():
            alias = f'seap-kanban-{topic}'
            entry = skills / alias / 'SKILL.md'
            self.assertNotIn(alias, body)
            self.assertEqual(f'`{alias}`:' in routes, aliases and role in roles)
            self.assertEqual(entry.exists(), aliases and role in roles)
            if entry.exists():
                self.assertIn(f'Open `seap-kanban`, then open `references/{topic}.md`',
                              entry.read_text(encoding='utf-8'))

    def test_core_and_full_copy_delivery(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = root / 'approved settings'
            config.mkdir()
            defaults = ROOT / 'pipeline/defaults'
            (config / 'seap.toml').write_bytes((defaults / 'seap.toml').read_bytes())
            flags = (defaults / 'features.toml').read_bytes()
            (config / 'features.toml').write_bytes(flags.replace(b'editor_integration = false',
                                                               b'editor_integration = true'))
            for packs in [('core',), ('core', 'kanban', 'game', 'unreal', 'editor')]:
                full = 'kanban' in packs
                home = root / ('Full Hermes' if full else 'Core Hermes')
                destination = ('--home', home, '--config-dir', config)
                self.install(root, *destination, '--packs', *packs)
                self.assertFalse(home.exists())
                self.install(root, *destination, '--packs', *packs, '--apply')
                self.install(root, 'doctor', *destination)
                profiles = home / 'profiles'
                self.assertEqual({p.name for p in profiles.iterdir()}, ROLES)
                for role in sorted(ROLES):
                    with self.subTest(packs=packs, role=role):
                        profile = profiles / role
                        skills = profile / 'skills'
                        routes = (skills / 'seap-context/references/routes.md').read_text(encoding='utf-8')
                        soul = (profile / 'SOUL.md').read_bytes()
                        self.assertEqual(soul, (ROOT / 'integrations/hermes/profiles' / role / 'SOUL.md').read_bytes())
                        available = set(re.findall(r'^- `([^`]+)`:', routes, re.M))
                        self.assertEqual(available, {p.parent.name for p in skills.glob('*/SKILL.md')})
                        self.assertLessEqual(set(re.findall(rb'\bseap-[a-z0-9-]+', soul)),
                                             {name.encode() for name in available})
                        self.assertEqual('seap-ue-test' in available, full and role in UI_ROLES)
                        self.assertEqual('seap-ue-editor' in available,
                                         full and role in UI_ROLES | {'researcher'})
                        if full and role in UI_ROLES:
                            self.check_ref(skills, 'seap-ue-test', 'ui-acceptance',
                                           'owned stand', 'negative control', 'routine QA')
                        if full:
                            self.check_board(skills, routes, role)
                        else:
                            self.assertNotIn('seap-kanban', routes)
                            self.assertFalse(any(skills.glob('seap-kanban*')))
                        if role == 'orchestrator':
                            self.assertIn(b'both authorized board tools and the installed board procedure', soul)
                            self.assertIn(b'manual ledger', soul)
                            gates = (skills / 'seap-gates/SKILL.md').read_text(encoding='utf-8')
                            self.assertIn('Executable acceptance preflight', gates)
                            workspace = (skills / 'seap-workspace/SKILL.md').read_text(encoding='utf-8')
                            self.assertIn('explicit release or an authorized transfer', workspace)

    def test_base_only_and_alias_dependencies(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for topic in ALIASES:
                alias = f'seap-kanban-{topic}'
                home = root / topic
                args = ('--home', home, '--roles', 'orchestrator', '--packs', 'core', 'kanban')
                failure = self.install(root, *args, '--only', alias, '--apply', code=2)
                self.assertIn('add seap-kanban', failure.stderr)
                self.assertFalse(home.exists())
            home = root / 'base only'
            self.install(root, '--home', home, '--roles', 'orchestrator', '--packs', 'core', 'kanban',
                         '--only', 'seap-kanban', '--apply')
            skills = home / 'profiles/orchestrator/skills'
            routes = (skills / 'seap-context/references/routes.md').read_text(encoding='utf-8')
            self.check_board(skills, routes, 'orchestrator', aliases=False)
