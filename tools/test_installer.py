"""Filesystem-only installer checks; never invokes pip, migrations, or a server."""
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'components/evennia_llm_stack'))
from evennia_llm_stack.installer import _patch_settings, _settings_block, _require_components


class InstallerTests(unittest.TestCase):
    def test_new_components_exist(self):
        _require_components(ROOT / 'components')

    def test_default_does_not_enable_cognition(self):
        text = _settings_block([])
        self.assertNotIn('INSTALLED_APPS += ["cognition"]', text)
        self.assertIn('COGNITION_ENABLED = globals().get("COGNITION_ENABLED", False)', text)
        self.assertNotIn('cognition.scripts', text)
        compile(text, '<installer>', 'exec')

    def test_explicit_cognition_install_is_idempotent(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            path = root / 'server/conf/settings.py'
            path.parent.mkdir(parents=True)
            path.write_text('INSTALLED_APPS = []\nGLOBAL_SCRIPTS = {}\n', encoding='utf-8')
            _patch_settings(root, [], dry_run=False, cognition=True)
            first = path.read_text(encoding='utf-8')
            _patch_settings(root, [], dry_run=False, cognition=True)
            self.assertEqual(path.read_text(encoding='utf-8'), first)
            self.assertIn('INSTALLED_APPS += ["cognition"]', first)
            compile(first, '<installer>', 'exec')

if __name__ == '__main__':
    unittest.main()
