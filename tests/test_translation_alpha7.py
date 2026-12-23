# -*- coding: utf-8 -*-
"""5.0.0-alpha.7 更大视觉模型接入：目录 / 推荐档位 / 回退链 / MTU 映射测试。

覆盖：
- 模型目录新增 8B / 7B，条目带档位（balanced / speed / quality）与选型说明；
- 推荐函数支持 auto / quality / speed 偏好，旧的单参数调用保持兼容；
- settings 旧配置兼容：合法模型名保留，非法回退缺省推荐；
- 后端回退链：配置缺失优先返回已安装已知模型，配置在列优先，无可回退报 Unavailable；
- MTU 上游翻译器：本地 Ollama 视觉模型名映射回 openai，自定义名称透传；
- 设置页关键控件 id 未被破坏。

不启动真实翻译服务，不访问外网。
"""
from __future__ import annotations

import unittest
from pathlib import Path
from unittest import mock

import translation
import translation_policy
import settings

ROOT = Path(__file__).resolve().parent.parent
SETTINGS_HTML = ROOT / "settings.html"

KNOWN_IDS = [item["id"] for item in translation_policy.KNOWN_OLLAMA_MODELS]


class ModelCatalogTests(unittest.TestCase):
    def test_catalog_contains_bigger_models(self):
        self.assertIn("qwen3-vl:8b", KNOWN_IDS)
        self.assertIn("qwen2.5vl:7b", KNOWN_IDS)
        # 旧的两个 4B 仍在目录，作为回退与轻量选项。
        self.assertIn("qwen3-vl:4b-instruct", KNOWN_IDS)
        self.assertIn("qwen3-vl:4b", KNOWN_IDS)

    def test_default_is_first_in_catalog(self):
        self.assertEqual(KNOWN_IDS[0], translation_policy.DEFAULT_OLLAMA_MODEL)

    def test_entries_carry_tier_and_scenario(self):
        by_id = {item["id"]: item for item in translation_policy.KNOWN_OLLAMA_MODELS}
        self.assertEqual(by_id["qwen3-vl:4b-instruct"]["tier"], "balanced")
        self.assertEqual(by_id["qwen3-vl:4b"]["tier"], "speed")
        self.assertEqual(by_id["qwen3-vl:8b"]["tier"], "quality")
        self.assertEqual(by_id["qwen2.5vl:7b"]["tier"], "quality")
        for item in translation_policy.KNOWN_OLLAMA_MODELS:
            self.assertTrue(item.get("scenario"))
            self.assertTrue(item.get("size_note"))

    def test_openai_catalog_separate(self):
        ids = [item["id"] for item in translation_policy.known_models("openai")]
        self.assertTrue(any("VL-72B" in item for item in ids))
        self.assertFalse(any(item.startswith("qwen3-vl:") for item in ids))

    def test_fallback_keeps_small_models(self):
        self.assertEqual(translation_policy.FALLBACK_OLLAMA_MODELS,
                         ("qwen3-vl:4b-instruct", "qwen3-vl:4b"))


class RecommendPreferenceTests(unittest.TestCase):
    def test_auto_prefers_balanced_then_speed(self):
        # 同时装了 4B 与 8B：auto 按目录顺序先命中 4B-instruct。
        self.assertEqual(
            translation_policy.recommend_ollama_model(
                {"qwen3-vl:4b-instruct", "qwen3-vl:8b"}),
            "qwen3-vl:4b-instruct")

    def test_quality_prefers_bigger_model(self):
        self.assertEqual(
            translation_policy.recommend_ollama_model(
                {"qwen3-vl:4b", "qwen3-vl:8b"}, "quality"),
            "qwen3-vl:8b")

    def test_speed_prefers_small_model(self):
        self.assertEqual(
            translation_policy.recommend_ollama_model(
                {"qwen3-vl:4b", "qwen3-vl:8b"}, "speed"),
            "qwen3-vl:4b")

    def test_preference_falls_back_to_available_tier(self):
        # 只有质量档模型：质量 / 速度偏好都退回它。
        self.assertEqual(
            translation_policy.recommend_ollama_model({"qwen3-vl:8b"}, "speed"),
            "qwen3-vl:8b")
        # 只有速度档：质量偏好退回它。
        self.assertEqual(
            translation_policy.recommend_ollama_model({"qwen3-vl:4b"}, "quality"),
            "qwen3-vl:4b")

    def test_recommend_default_when_none_installed(self):
        self.assertEqual(
            translation_policy.recommend_ollama_model(set()),
            translation_policy.DEFAULT_OLLAMA_MODEL)

    def test_legacy_single_arg_call_still_works(self):
        # 旧调用方只传 installed 集合，行为不变。
        self.assertEqual(
            translation_policy.recommend_ollama_model({"qwen3-vl:4b"}),
            "qwen3-vl:4b")


class SettingsCoerceTests(unittest.TestCase):
    def test_legal_model_preserved(self):
        data = settings._coerce({"translate": {"model": "qwen3-vl:8b"}})
        self.assertEqual(data["translate"]["model"], "qwen3-vl:8b")

    def test_illegal_model_falls_back_to_default(self):
        data = settings._coerce({"translate": {"model": "模型 名;rm"}})
        self.assertEqual(data["translate"]["model"],
                         translation_policy.DEFAULT_OLLAMA_MODEL)

    def test_legacy_fields_kept_compatible(self):
        data = settings._coerce({"translate": {
            "provider_strategy": "remote_first", "quality_threshold": 60,
            "quality_retries": 2}})
        self.assertEqual(data["translate"]["provider_strategy"], "remote_first")
        self.assertEqual(data["translate"]["quality_threshold"], 60)
        self.assertEqual(data["translate"]["quality_retries"], 2)


class FallbackChainTests(unittest.TestCase):
    def _status(self, installed, configured="nonexistent:model"):
        with mock.patch.object(translation, "installed_ollama_models",
                               return_value=installed), \
             mock.patch.object(translation, "_provider", return_value="ollama"), \
             mock.patch.object(translation, "_model", return_value=configured):
            return translation.model_status()

    def test_configured_missing_falls_back_to_installed(self):
        available = self._status({"qwen3-vl:8b"})
        self.assertIn("qwen3-vl:8b", available)
        self.assertEqual(available[0], "qwen3-vl:8b")

    def test_configured_present_wins(self):
        available = self._status({"qwen3-vl:4b", "qwen3-vl:8b"},
                                 configured="qwen3-vl:8b")
        self.assertEqual(available[0], "qwen3-vl:8b")

    def test_chain_includes_all_known_models(self):
        # 回退链依次包含配置模型、缺省、目录内其余已知视觉模型。
        available = self._status({"qwen3-vl:4b", "qwen3-vl:4b-instruct",
                                  "qwen3-vl:8b"})
        for model in ("qwen3-vl:4b-instruct", "qwen3-vl:4b", "qwen3-vl:8b"):
            self.assertIn(model, available)

    def test_no_available_model_raises_unavailable(self):
        with self.assertRaises(translation.Unavailable):
            self._status({"deepseek-r1:1.5b"})

    def test_installed_probe_unavailable_propagates(self):
        def _probe(_host):
            raise translation.Unavailable("找不到本机 Ollama 服务")
        with mock.patch.object(translation, "installed_ollama_models", side_effect=_probe), \
             mock.patch.object(translation, "_provider", return_value="ollama"):
            with self.assertRaises(translation.Unavailable):
                translation.model_status()

    def test_vision_model_catalog_shape(self):
        with mock.patch.object(translation, "_provider", return_value="ollama"), \
             mock.patch.object(translation, "installed_ollama_models",
                               return_value={"qwen3-vl:8b"}):
            catalog = translation.vision_model_catalog()
        self.assertEqual(catalog["provider"], "ollama")
        self.assertEqual(catalog["default"], translation_policy.DEFAULT_OLLAMA_MODEL)
        self.assertIn("qwen3-vl:8b", catalog["installed"])
        self.assertTrue(catalog["models"])


class MtuTranslatorMappingTests(unittest.TestCase):
    def test_known_ollama_model_maps_to_openai(self):
        for model in ("", "qwen3-vl:4b", "qwen3-vl:4b-instruct", "qwen3-vl:8b",
                      "qwen2.5vl:7b"):
            with mock.patch.object(translation.prefs, "translate_model", return_value=model):
                self.assertEqual(translation._mtu_translator(), "openai", model)

    def test_custom_translator_passed_through(self):
        with mock.patch.object(translation.prefs, "translate_model",
                               return_value="sugoi-2024"):
            self.assertEqual(translation._mtu_translator(), "sugoi-2024")


class SettingsPageControlIdsTests(unittest.TestCase):
    def test_required_control_ids_present(self):
        html = SETTINGS_HTML.read_text(encoding="utf-8")
        required = [
            "translate-provider", "translate-host", "translate-model",
            "translate-model-preset", "translate-model-hint", "translate-key",
            "translate-language", "translate-strategy", "translate-quality",
            "translate-retries", "translate-glossary", "translate-state",
            "translate-model-label", "translate-key-field",
            "translate-model-pref", "translate-model-pref-field",
        ]
        for node_id in required:
            self.assertIn(f'id="{node_id}"', html, f"缺少控件 {node_id}")

    def test_no_css_zoom_added(self):
        html = SETTINGS_HTML.read_text(encoding="utf-8")
        self.assertNotIn("zoom:", html)
        self.assertNotIn("zoom=", html)


if __name__ == "__main__":
    unittest.main()
