import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from core.chengdu_public import RELAY_BASE
from scripts.configure_chengdu_relay import resolve_settings, main


class RelayEnvironmentTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / '.env'

    def test_embedded_secret_survives_empty_actions_environment(self):
        self.path.write_text('CHENGDU_RELAY_SECRET="test-embedded"\nUNRELATED_KEY=do-not-export\n', encoding='utf-8')
        values, source = resolve_settings(self.path, {'CHENGDU_RELAY_SECRET': '', 'CHENGDU_RELAY_BASE_URL': ''})
        self.assertEqual(source, 'PUSH_ENV_FILE')
        self.assertEqual(values, {'CHENGDU_RELAY_SECRET': 'test-embedded', 'CHENGDU_RELAY_BASE_URL': RELAY_BASE})

    def test_explicit_nonempty_secret_takes_precedence(self):
        self.path.write_text('CHENGDU_RELAY_SECRET=test-embedded\n', encoding='utf-8')
        values, source = resolve_settings(self.path, {'CHENGDU_RELAY_SECRET': 'test-separate'})
        self.assertEqual(source, 'separate Actions Secret')
        self.assertEqual(values['CHENGDU_RELAY_SECRET'], 'test-separate')

    def test_absent_key_keeps_original_transport(self):
        values, source = resolve_settings(self.path, {})
        self.assertEqual(source, 'unconfigured')
        self.assertEqual(values, {'CHENGDU_RELAY_BASE_URL': '', 'CHENGDU_RELAY_SECRET': ''})

    def test_embedded_key_is_not_interpolated(self):
        self.path.write_text('CHENGDU_RELAY_SECRET=test-${NOT_AN_ENV_LOOKUP}\n', encoding='utf-8')
        self.assertEqual(resolve_settings(self.path, {})[0]['CHENGDU_RELAY_SECRET'], 'test-${NOT_AN_ENV_LOOKUP}')

    def test_multiline_or_foreign_target_is_rejected_without_value_in_error(self):
        for values in [{'CHENGDU_RELAY_SECRET': 'test-first\nINJECT=test-second'},
                       {'CHENGDU_RELAY_SECRET': 'test-private', 'CHENGDU_RELAY_BASE_URL': 'https://foreign.example'}]:
            with self.subTest(values=values), self.assertRaises(ValueError) as error:
                resolve_settings(self.path, values)
            self.assertNotIn('test-private', str(error.exception))
            self.assertNotIn('test-second', str(error.exception))

    def test_main_masks_before_export_and_only_exports_transport(self):
        target = Path(self.temp.name) / 'github-env'
        settings = {'CHENGDU_RELAY_BASE_URL': RELAY_BASE, 'CHENGDU_RELAY_SECRET': 'test-mask-only'}
        output = io.StringIO()
        with patch('scripts.configure_chengdu_relay.resolve_settings', return_value=(settings, 'PUSH_ENV_FILE')), \
             patch.dict(os.environ, {'GITHUB_ENV': str(target)}), patch('sys.stdout', output):
            main()
        text = output.getvalue()
        self.assertTrue(text.startswith('::add-mask::test-mask-only\n'))
        self.assertNotIn('test-mask-only', text.splitlines()[-1])
        self.assertEqual(target.read_text(encoding='utf-8').splitlines(), [
            'CHENGDU_RELAY_BASE_URL=' + RELAY_BASE, 'CHENGDU_RELAY_SECRET=test-mask-only'])


if __name__ == '__main__':
    unittest.main()
