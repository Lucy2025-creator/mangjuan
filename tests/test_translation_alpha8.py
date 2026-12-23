# -*- coding: utf-8 -*-
"""5.0.0-alpha.8 真机实测 Qwen2.5-VL 7B 后的档位 / 推荐 / 回退 / MTU 兼容测试。

背景（本机 RTX 5080 Laptop，六样本 3 日 / 2 英 / 1 韩）：
- 7B 质量分接近 8B，但单页最慢、驻留显存偏高，实测不排在 8B 之前；
- 缺省仍为 4B-Instruct 均衡档；回退链与 MTU 映射保持 alpha.7 兼容。

本文件只补 alpha.8 新增断言；既有行为由 test_translation_alpha7.py 等覆盖。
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

KNOWN_BY_ID = {item["id"]: item for item in translation_policy.KNOWN_OLLAMA_MODELS}


class SevenBCatalogTests(unittest.TestCase):
    def test_seven_b_present_with_tier_and_notes(self):
        self.assertIn("qwen2.5vl:7b", KNOWN_BY_ID)
        entry = KNOWN_BY_ID["qwen2.5vl:7b"]
        self.assertEqual(entry["tier"], "quality")
        self.assertTrue(entry.get("scenario"))
        self.assertTrue(entry.get("size_note"))
        # 条目携带显存门槛，供“质量优先但显存不足回退”使用。
        self.assertGreater(int(entry["vram_needed_mb"]), 0)

    def test_eight_b_still_quality_before_seven_b(self):
        # 目录顺序：8B 质量档排在 7B 之前，7B 作为上一代备选。
        ids = [item["id"] for item in translation_policy.KNOWN_OLLAMA_MODELS]
        self.assertLess(ids.index("qwen3-vl:8b"), ids.index("qwen2.5vl:7b"))

    def test_default_unchanged(self):
        self.assertEqual(translation_policy.DEFAULT_OLLAMA_MODEL,
                         "qwen3-vl:4b-instruct")
        self.assertEqual(
            [item["id"] for item in translation_policy.KNOWN_OLLAMA_MODELS][0],
            translation_policy.DEFAULT_OLLAMA_MODEL)

    def test_fallback_chain_keeps_small_models(self):
        self.assertEqual(translation_policy.FALLBACK_OLLAMA_MODELS,
                         ("qwen3-vl:4b-instruct", "qwen3-vl:4b"))


class RecommendVramTests(unittest.TestCase):
    def test_quality_prefers_eight_b_over_seven_b(self):
        self.assertEqual(
            translation_policy.recommend_ollama_model(
                {"qwen3-vl:8b", "qwen2.5vl:7b"}, "quality"),
            "qwen3-vl:8b")

    def test_low_vram_skips_heavy_seven_b(self):
        # 空闲显存不足以容纳 7B（门槛 14336MB）：质量档应跳过它，
        # 回退到已装的 8B（门槛 8192MB，仍满足）。
        self.assertEqual(
            translation_policy.recommend_ollama_model(
                {"qwen3-vl:8b", "qwen2.5vl:7b"}, "quality",
                vram_free_mb=9000),
            "qwen3-vl:8b")

    def test_low_vram_falls_back_to_light_installed(self):
        # 只装了重量级模型且显存不足：退到任意已装模型，不返回空。
        self.assertEqual(
            translation_policy.recommend_ollama_model(
                {"qwen2.5vl:7b"}, "quality", vram_free_mb=4096),
            "qwen2.5vl:7b")

    def test_heavy_model_fits_when_vram_enough(self):
        self.assertEqual(
            translation_policy.recommend_ollama_model(
                {"qwen2.5vl:7b"}, "quality", vram_free_mb=16000),
            "qwen2.5vl:7b")

    def test_vram_none_keeps_legacy_behavior(self):
        # 不传显存门槛：与 alpha.7 行为一致。
        self.assertEqual(
            translation_policy.recommend_ollama_model({"qwen3-vl:4b"}, "quality"),
            "qwen3-vl:4b")
        self.assertEqual(
            translation_policy.recommend_ollama_model(set()),
            translation_policy.DEFAULT_OLLAMA_MODEL)

    def test_unknown_preference_treated_as_auto(self):
        self.assertEqual(
            translation_policy.recommend_ollama_model(
                {"qwen3-vl:4b-instruct", "qwen3-vl:8b"}, "turbo"),
            "qwen3-vl:4b-instruct")


class FallbackChainAlpha8Tests(unittest.TestCase):
    def _status(self, installed, configured="nonexistent:model"):
        with mock.patch.object(translation, "installed_ollama_models",
                               return_value=installed), \
             mock.patch.object(translation, "_provider", return_value="ollama"), \
             mock.patch.object(translation, "_model", return_value=configured):
            return translation.model_status()

    def test_chain_includes_seven_b_when_installed(self):
        available = self._status({"qwen2.5vl:7b"})
        self.assertIn("qwen2.5vl:7b", available)
        self.assertEqual(available[0], "qwen2.5vl:7b")

    def test_no_available_model_raises(self):
        with self.assertRaises(translation.Unavailable):
            self._status({"deepseek-r1:1.5b"})


class MtuMappingAlpha8Tests(unittest.TestCase):
    def test_seven_b_maps_back_to_openai(self):
        with mock.patch.object(translation.prefs, "translate_model",
                               return_value="qwen2.5vl:7b"):
            self.assertEqual(translation._mtu_translator(), "openai")

    def test_custom_translator_passes_through(self):
        with mock.patch.object(translation.prefs, "translate_model",
                               return_value="sugoi-2024"):
            self.assertEqual(translation._mtu_translator(), "sugoi-2024")


class SettingsCompatAlpha8Tests(unittest.TestCase):
    def test_legal_model_preserved(self):
        data = settings._coerce({"translate": {"model": "qwen2.5vl:7b"}})
        self.assertEqual(data["translate"]["model"], "qwen2.5vl:7b")

    def test_illegal_model_falls_back(self):
        data = settings._coerce({"translate": {"model": "模型 名;rm"}})
        self.assertEqual(data["translate"]["model"],
                         translation_policy.DEFAULT_OLLAMA_MODEL)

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


if __name__ == "__main__":
    unittest.main()
