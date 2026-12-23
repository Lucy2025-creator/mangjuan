import unittest

import settings


class TranslatePolicySettingsTests(unittest.TestCase):
    def test_defaults_expose_alpha3_translation_controls(self):
        data = settings._coerce({})
        self.assertEqual(data["translate"]["provider_strategy"], "auto")
        self.assertEqual(data["translate"]["quality_threshold"], 70)
        self.assertEqual(data["translate"]["quality_retries"], 1)

    def test_strategy_threshold_and_retries_are_validated(self):
        data = settings._coerce({"translate": {
            "provider_strategy": "device_first", "quality_threshold": 55, "quality_retries": 2}})
        self.assertEqual(data["translate"]["provider_strategy"], "device_first")
        self.assertEqual(data["translate"]["quality_threshold"], 55)
        self.assertEqual(data["translate"]["quality_retries"], 2)

        low = settings._coerce({"translate": {
            "provider_strategy": "bogus", "quality_threshold": -30, "quality_retries": 99}})
        self.assertEqual(low["translate"]["provider_strategy"], "auto")
        self.assertEqual(low["translate"]["quality_threshold"], 0)
        self.assertEqual(low["translate"]["quality_retries"], 2)

        high = settings._coerce({"translate": {"quality_threshold": 999, "quality_retries": -2}})
        self.assertEqual(high["translate"]["quality_threshold"], 100)
        self.assertEqual(high["translate"]["quality_retries"], 0)

    def test_export_safe_includes_policy_but_never_api_key(self):
        safe = settings.export_safe()
        tr = safe["translate"]
        self.assertIn("provider_strategy", tr)
        self.assertIn("quality_threshold", tr)
        self.assertIn("quality_retries", tr)
        self.assertNotIn("api_key", tr)


if __name__ == "__main__":
    unittest.main()