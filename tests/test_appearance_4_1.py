# -*- coding: utf-8 -*-
import json
import shutil
import tempfile
import unittest
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import settings  # noqa: E402


class AppearanceSettingsTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="mj41-"))
        self.saved = settings.FILE
        settings.FILE = self.root / "settings.json"

    def tearDown(self):
        settings.FILE = self.saved
        shutil.rmtree(self.root, ignore_errors=True)

    def test_defaults_include_appearance_and_accessibility(self):
        data = settings.load()["personal"]
        self.assertEqual(data["accent"], "mint")
        self.assertEqual(data["custom_accent"], "#6ef2c4")
        self.assertEqual(data["radius"], "standard")
        self.assertEqual(data["font_scale"], 1.0)
        self.assertEqual(data["contrast"], "normal")
        self.assertFalse(data["reduce_motion"])
        self.assertFalse(data["eye_care"])
        self.assertEqual(data["eye_warmth"], 45)

    def test_save_validates_and_persists(self):
        settings.save({"personal": {
            "accent": "custom", "custom_accent": "#12ABEF", "radius": "large",
            "font_scale": 1.2, "contrast": "high", "reduce_motion": True,
            "eye_care": True, "eye_warmth": 80,
        }})
        data = json.loads(settings.FILE.read_text(encoding="utf-8"))["personal"]
        self.assertEqual(data["accent"], "custom")
        self.assertEqual(data["custom_accent"], "#12abef")
        self.assertEqual(data["radius"], "large")
        self.assertEqual(data["font_scale"], 1.2)
        self.assertEqual(data["contrast"], "high")
        self.assertTrue(data["reduce_motion"])
        self.assertTrue(data["eye_care"])
        self.assertEqual(data["eye_warmth"], 80)

    def test_invalid_values_fall_back_safely(self):
        settings.save({"personal": {
            "accent": "not-a-color", "custom_accent": "red', inject",
            "radius": "huge", "font_scale": 9, "contrast": "weird",
            "eye_warmth": 999,
        }})
        data = json.loads(settings.FILE.read_text(encoding="utf-8"))["personal"]
        self.assertEqual(data["accent"], "mint")
        self.assertEqual(data["custom_accent"], "#6ef2c4")
        self.assertEqual(data["radius"], "standard")
        self.assertEqual(data["font_scale"], 1.3)
        self.assertEqual(data["contrast"], "normal")
        self.assertEqual(data["eye_warmth"], 100)


if __name__ == "__main__":
    unittest.main()