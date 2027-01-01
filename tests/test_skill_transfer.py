"""Check that transferred guidance ships on its existing skill route."""
import tempfile
import unittest
from pathlib import Path

from pipeline.config import DEFAULTS, settings
from pipeline.hermes import PACKS, render


class SkillTransfer(unittest.TestCase):
    def delivered(self, role, relative):
        with tempfile.TemporaryDirectory() as folder:
            files = render(Path(folder), [role], PACKS[:-1], settings(DEFAULTS), False)
        prefix = f'profiles/{role}/skills/'
        owner = relative.split('/')[0]
        routes = files[prefix + 'seap-context/references/routes.md'].decode()
        self.assertIn(f'`{owner}`:', routes)
        return files[prefix + relative].decode()

    def test_migration_decisions(self):
        for role, target, text in [
            ('coder', 'seap-ue-mass/references/field-guide.md', 'authoritative wave'),
            ('qa_engineer', 'seap-ue-mass/references/field-guide.md', 'zero new entities'),
            ('qa_engineer', 'seap-ue-mass/references/field-guide.md', 'partial success is not full acceptance'),
            ('reviewer', 'seap-review/SKILL.md', 'restricted review lane'),
            ('hermes_steward', 'seap-hermes-audit/SKILL.md', 'forced by the dispatcher'),
            ('orchestrator', 'seap-kanban/SKILL.md', 'actual prerequisites'),
        ]:
            with self.subTest(role=role):
                self.assertIn(text, self.delivered(role, target))

    def test_cleanup_inventory_is_not_removal_authority(self):
        body = self.delivered('dev_ops', 'seap-workspace/references/preservation.md')
        self.assertIn('inventory after landing and during board audits', body)
        self.assertIn('Card status and tree similarity do not prove ancestry', body)
        self.assertIn('do not force-delete', body)

    def test_build_checks_final_tree_without_whitespace_equivalence(self):
        body = self.delivered('dev_ops', 'seap-ue-build/references/diagnostics.md')
        self.assertIn('active pre-commit hook', body)
        self.assertIn('whitespace-stripped digests do not prove equivalence', body)

    def test_possession_rework_preserves_behavior_checks(self):
        body = self.delivered('coder', 'seap-ue-cpp/references/ownership.md')
        self.assertIn('native possession and restart path', body)
        self.assertIn('map each retired test to a replacement', body)

    def test_mass_animation_checks_actual_instance_alignment(self):
        body = self.delivered('qa_engineer', 'seap-ue-mass/references/transition.md')
        self.assertIn('custom-data stride on the actual ISM component', body)
        self.assertIn('animation state across representation changes', body)

    def test_board_requires_release_not_just_idle_processes(self):
        body = self.delivered('orchestrator', 'seap-kanban/SKILL.md')
        self.assertIn('explicit release or authorized handoff', body)
        self.assertIn('An idle process list is not a release', body)

    def test_editor_pilot_does_not_replace_acceptance(self):
        body = self.delivered('qa_engineer', 'seap-qa/SKILL.md')
        self.assertIn('editor-integration pilot evidence separate', body)
