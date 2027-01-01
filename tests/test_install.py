import json
import tempfile
import unittest
from pathlib import Path

from pipeline.hermes import manage


class Installation(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name) / 'test home'
        self.role = self.home / 'profiles/coder'

    def test_preview_and_install(self):
        manage(self.home, 'install')
        self.assertFalse(self.home.exists())
        self.apply()
        self.assertEqual(len(list((self.home / 'profiles').iterdir())), 11)
        self.assertTrue((self.role / 'skills/.no-bundled-skills').exists())
        self.assertTrue((self.role / 'SOUL.md').is_file())
        routes = (self.role / 'skills/seap-context/references/routes.md').read_text(encoding='utf-8')
        self.assertIn('card text in en', routes)
        self.assertIn('Installed roles: architect, coder, dev_ops', routes)
        self.assertIn('seap-ue-build', (self.role / 'config.yaml').read_text())
        self.apply()
        self.apply('doctor')

    def apply(self, action='install', **kwargs):
        return manage(self.home, action, apply=True, **kwargs)

    def test_conflict_preflight(self):
        self.role.mkdir(parents=True)
        (self.role / 'SOUL.md').write_bytes(b'local')
        self.apply(roles=['coder'])
        self.assertEqual((self.role / 'SOUL.md').read_bytes(), b'local')
        self.assertTrue((self.role / 'SOUL.md.ToMerge').exists())

    def test_preserve_runtime_and_refuse_drift(self):
        self.apply()
        soul = self.role / 'SOUL.md'
        original = soul.read_bytes()
        soul.write_text('local changes')
        self.apply()
        self.assertEqual(soul.read_text(), 'local changes')
        for op in ('uninstall', 'doctor'):
            with self.assertRaises(ValueError):
                self.apply(op)
        soul.write_bytes(original)
        state = self.role / 'history.txt'
        state.write_text('private')
        self.apply('uninstall')
        self.assertEqual(state.read_text(), 'private')
        self.assertFalse(soul.exists())

    def test_doctor_reports_edited_yaml_as_unverified_without_writes(self):
        options = dict(packs=['core'], roles=['coder'])
        self.apply(**options)
        config = self.role / 'config.yaml'
        custom = b'# Local settings\r\nmodel:\r\n  default: example\r\nskills:\r\n  auto_load:\r\n  - seap-context\r\n'
        config.write_bytes(custom)
        receipt = self.home / '.seap-install.json'
        original_receipt = receipt.read_bytes()
        plan = self.apply('doctor')
        self.assertEqual(plan['unverified_configs'], ['profiles/coder/config.yaml'])
        self.assertFalse(plan['changed'])
        self.assertEqual(config.read_bytes(), custom)
        self.assertEqual(receipt.read_bytes(), original_receipt)
        self.apply(**options)
        self.assertTrue((self.role / 'config.yaml.ToMerge').is_file())

    def test_uninstall_preserves_edited_config_and_removes_pristine_config(self):
        options = dict(packs=['core'], roles=['coder', 'reviewer'])
        self.apply(**options)
        config = self.role / 'config.yaml'
        # Incomplete YAML also remains user-owned; this is not a YAML validator.
        custom = b'model: [\r\n'
        config.write_bytes(custom)
        receipt = self.home / '.seap-install.json'
        pristine = self.role.parent / 'reviewer/config.yaml'
        preview = manage(self.home, 'uninstall')
        self.assertEqual(preview['unverified_configs'], ['profiles/coder/config.yaml'])
        self.assertFalse(preview['changed'])
        self.assertTrue(receipt.is_file())
        self.assertTrue(pristine.is_file())
        result = self.apply('uninstall')
        self.assertEqual(result['unverified_configs'], preview['unverified_configs'])
        self.assertTrue(result['changed'])
        self.assertEqual(config.read_bytes(), custom)
        self.assertFalse(pristine.exists())
        self.assertFalse(receipt.exists())
        self.assertFalse((self.role / 'SOUL.md').exists())
        with self.assertRaisesRegex(ValueError, 'Existing file; cannot reconnect'):
            self.apply(reconnect=True, **options)
        self.assertEqual(config.read_bytes(), custom)

    def test_generated_profiles_opt_out_of_background_review(self):
        self.apply(packs=['core'], roles=['coder', 'reviewer'])
        for role in ('coder', 'reviewer'):
            config = json.loads((self.role.parent / role / 'config.yaml').read_bytes())
            self.assertIs(config.get('auxiliary', {}).get('background_review', {}).get('enabled'), False)
        self.assertFalse((self.home / 'config.yaml').exists())

    def test_preview_rejects_home_below_a_file(self):
        blocker = self.home.parent / 'regular-file'
        blocker.write_bytes(b'keep')
        for home in (blocker, blocker / 'missing' / 'home'):
            with self.subTest(home=home):
                with self.assertRaisesRegex(ValueError, 'Not a directory'):
                    manage(home, 'install')
        self.assertEqual(blocker.read_bytes(), b'keep')

    def test_preview_rejects_file_in_profile_directory_chain(self):
        self.role.mkdir(parents=True)
        blocker = self.role / 'skills'
        blocker.write_bytes(b'keep')
        with self.assertRaisesRegex(ValueError, 'Not a directory'):
            manage(self.home, 'install', roles=['coder'], packs=['core'], reconnect=True)
        self.assertEqual(blocker.read_bytes(), b'keep')
        self.assertFalse((self.role / 'SOUL.md').exists())

    def test_invalid_receipt_is_not_a_fresh_install(self):
        self.home.mkdir()
        receipt = self.home / '.seap-install.json'
        receipt.write_bytes(b'null')
        with self.assertRaisesRegex(ValueError, 'Invalid installation receipt'):
            manage(self.home, 'install')
        self.assertEqual(receipt.read_bytes(), b'null')
        self.assertFalse((self.home / 'profiles').exists())

    def test_missing_or_non_file_config_still_blocks_removal(self):
        self.apply(packs=['core'], roles=['coder'])
        config = self.role / 'config.yaml'
        config.unlink()
        for make_dir in (False, True):
            if make_dir:
                config.mkdir()
            for action in ('doctor', 'uninstall'):
                with self.subTest(action=action, directory=make_dir):
                    with self.assertRaisesRegex(ValueError, 'Missing or modified'):
                        self.apply(action)
        self.assertTrue((self.role / 'SOUL.md').is_file())
        self.assertTrue((self.home / '.seap-install.json').is_file())

    def test_minimal(self):
        self.apply(packs=['core'], roles=['coder'])
        self.assertNotIn('seap-ue', (self.role / 'config.yaml').read_text())
        self.assertFalse((self.role.parent / 'reviewer').exists())

    def test_bad_selection(self):
        for packs in (['mail'], ['../elsewhere']):
            with self.assertRaises(ValueError):
                self.apply(packs=packs)
