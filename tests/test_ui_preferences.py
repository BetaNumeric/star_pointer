"""Theme defaults and saved choices, without starting a desktop or hardware."""
from pathlib import Path
import sys
import tempfile
import unittest
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import load_dark_mode


class ThemePreferenceTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(tempfile.gettempdir())/f'star-pointer-theme-test-{uuid4().hex}.json'
        self.addCleanup(self.path.unlink, missing_ok=True)

    def test_missing_preferences_default_to_dark(self):
        self.assertTrue(load_dark_mode(self.path))

    def test_saved_light_and_dark_choices_are_respected(self):
        for value, expected in (('false', False), ('true', True)):
            self.path.write_text('{"dark_mode":'+value+'}', encoding='utf-8')
            self.assertIs(load_dark_mode(self.path), expected)

    def test_invalid_preferences_fall_back_to_dark(self):
        for value in ('broken json', '{}', '[]', '{"dark_mode":"false"}', '{"dark_mode":0}'):
            with self.subTest(value=value):
                self.path.write_text(value, encoding='utf-8')
                self.assertTrue(load_dark_mode(self.path))


if __name__ == '__main__':
    unittest.main()
