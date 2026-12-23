# -*- coding: utf-8 -*-
"""5.0.0-alpha.6 视觉模型选择 / 推荐 / 回退测试。

覆盖：
- 模型名合法校验（合法透传、非法拒绝、长度边界）；
- 本地/云端模型目录与已安装推荐；
- settings 旧配置兼容：合法模型名保留，非法模型名回退缺省推荐；
- 后端回退链：配置模型缺失时优先返回已安装的已知视觉模型；都没有则报 Unavailable；
- 设置页关键控件 id 未被破坏（含新增的推荐下拉与提示）。

不启动真实翻译服务，不访问外网。
"""
from __future__ import annotations

import json
import unittest
from pathlib import Path
from unittest import mock

import translation
import translation_policy
import settings

ROOT = Path(__file__).resolve().parent.parent
SETTINGS_HTML = ROOT / "settings.html"


class ModelNameValidationTests(unittest.TestCase):
    def test_valid_names_pass_through(self):
        for name in ("qwen3-vl:4b", "qwen3-vl:4b-instruct", "qwen3-vl:8b",
                     "Qwen/Qwen2.5-VL-72B-Instruct", "model-name_1.2:3"):
            self.assertEqual(translation_policy.validate_model_name(name), name)

    def test_illegal_names_rejected(self):
        for bad in ("", "bad name", "model;rm", "a\\b", "space in", "已安装模型"):
            with self.assertRaises(ValueError):
                translation_policy.validate_model_name(bad)

    def test_length_boundary(self):
        self.assertEqual(len(translation_policy.validate_model_name("m" * 64)), 64)
        with self.assertRaises(ValueError):
            translation_policy.validate_model_name("m" * 65)


class ModelCatalogTests(unittest.TestCase):
    def test_ollama_catalog_ordered(self):
        ids = [item["id"] for item in translation_policy.known_models("ollama")]
        self.assertEqual(ids[0], translation_policy.DEFAULT_OLLAMA_MODEL)
        self.assertIn("qwen3-vl:4b-instruct", ids)
        self.assertIn("qwen3-vl:8b", ids)

    def test_openai_catalog_separate(self):
        ids = [item["id"] for item in translation_policy.known_models("openai")]
        self.assertTrue(any("VL-72B" in item for item in ids))
        self.assertFalse(any(item.startswith("qwen3-vl:") for item in ids))

    def test_recommend_picks_installed(self):
        self.assertEqual(
            translation_policy.recommend_ollama_model({"qwen3-vl:4b-instruct"}),
            "qwen3-vl:4b-instruct")
        self.assertEqual(
            translation_policy.recommend_ollama_model({"qwen3-vl:4b"}),
            "qwen3-vl:4b")

    def test_recommend_default_when_none_installed(self):
        self.assertEqual(
            translation_policy.recommend_ollama_model(set()),
            translation_policy.DEFAULT_OLLAMA_MODEL)


class SettingsCoerceTests(unittest.TestCase):
    def test_legal_model_preserved(self):
        data = settings._coerce({"translate": {"model": "qwen3-vl:4b-instruct"}})
        self.assertEqual(data["translate"]["model"], "qwen3-vl:4b-instruct")

    def test_illegal_model_falls_back_to_default(self):
        data = settings._coerce({"translate": {"model": "模型 名;rm"}})
        self.assertEqual(data["translate"]["model"],
                         translation_policy.DEFAULT_OLLAMA_MODEL)

    def test_absent_model_keeps_default(self):
        data = settings._coerce({"translate": {"provider": "ollama"}})
        self.assertTrue(data["translate"]["model"])

    def test_legacy_unknown_fields_kept_compatible(self):
        # 旧配置里的策略/阈值/重试字段行为不变。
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

    def test_configured_missing_falls_back_to_installed_known_model(self):
        available = self._status({"qwen3-vl:4b-instruct"})
        self.assertIn("qwen3-vl:4b-instruct", available)
        self.assertEqual(available[0], "qwen3-vl:4b-instruct")

    def test_configured_present_wins(self):
        available = self._status({"qwen3-vl:4b", "qwen3-vl:4b-instruct"},
                                 configured="qwen3-vl:4b")
        self.assertEqual(available[0], "qwen3-vl:4b")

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
             mock.patch.object(translation, "installed_ollama_models", return_value={"qwen3-vl:4b"}):
            catalog = translation.vision_model_catalog()
        self.assertEqual(catalog["provider"], "ollama")
        self.assertEqual(catalog["default"], translation_policy.DEFAULT_OLLAMA_MODEL)
        self.assertIn("qwen3-vl:4b", catalog["installed"])
        self.assertTrue(catalog["models"])


class SettingsPageControlIdsTests(unittest.TestCase):
    def test_required_control_ids_present(self):
        html = SETTINGS_HTML.read_text(encoding="utf-8")
        required = [
            "translate-provider", "translate-host", "translate-model",
            "translate-model-preset", "translate-model-hint", "translate-key",
            "translate-language", "translate-strategy", "translate-quality",
            "translate-retries", "translate-glossary", "translate-state",
            "translate-model-label", "translate-key-field",
        ]
        for node_id in required:
            self.assertIn(f'id="{node_id}"', html, f"缺少控件 {node_id}")

    def test_no_css_zoom_added(self):
        html = SETTINGS_HTML.read_text(encoding="utf-8")
        self.assertNotIn("zoom:", html)
        self.assertNotIn("zoom=", html)


if __name__ == "__main__":
    unittest.main()
