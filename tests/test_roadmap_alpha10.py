# -*- coding: utf-8 -*-
"""5.0.0-alpha.10 路线图后端项：翻译缓存健壮性校验 + 显存诊断字段接线。

离线、确定性，不启动真实服务、不访问外网。服务端 / 前端接线用源码静态断言锁定；
缓存校验用模块级临时文件单元测试覆盖。范围限定翻译回退 / 缓存 / 设置健壮性，
不涉及 reader、spa、sources、release 模块。
"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import translation
import translation_policy

ROOT = Path(__file__).resolve().parent.parent
SERVER = (ROOT / "server.py").read_text(encoding="utf-8")
SETTINGS_JS = (ROOT / "settings.js").read_text(encoding="utf-8")
TRANSLATION_PY = (ROOT / "translation.py").read_text(encoding="utf-8")


class CacheRobustnessTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="mj-a10-cache-"))
        self.path = self.tmp / "page.json"

    def _write(self, payload):
        self.path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    def test_dirty_lines_skipped_valid_kept(self):
        self._write({"lines": [
            {"jp": "Think fast!", "zh": "快点想！", "box": [92, 19, 214, 29]},
            "not-a-dict",
            {"jp": "missing-zh"},
            {"jp": "empty-zh", "zh": "   "},
            {"jp": "Nice catch.", "zh": "接住了！", "box": None},
        ]})
        result = translation.cached_result(self.path, "en")
        self.assertIsNotNone(result)
        self.assertEqual(len(result["lines"]), 2)
        self.assertEqual(result["lines"][0]["zh"], "快点想！")
        self.assertTrue(result["cached"])

    def test_all_dirty_returns_none(self):
        self._write({"lines": ["x", {"jp": 1, "zh": 2}, {"jp": "a", "zh": ""}]})
        self.assertIsNone(translation.cached_result(self.path, "en"))

    def test_non_json_returns_none(self):
        self.path.write_text("<<<not json>>>", encoding="utf-8")
        self.assertIsNone(translation.cached_result(self.path, "ja"))

    def test_missing_lines_list_returns_none(self):
        self._write({"model": "ollama"})
        self.assertIsNone(translation.cached_result(self.path, "ja"))

    def test_ja_kana_in_zh_filtered(self):
        self._write({"lines": [
            {"jp": "本を読む", "zh": "読み物", "box": [1, 2, 3, 4]},
            {"jp": "猫", "zh": "猫", "box": [5, 6, 7, 8]},
        ]})
        result = translation.cached_result(self.path, "ja")
        self.assertIsNotNone(result)
        self.assertEqual(len(result["lines"]), 1)
        self.assertEqual(result["lines"][0]["zh"], "猫")

    def test_en_lines_not_kana_filtered(self):
        self._write({"lines": [
            {"jp": "Read a book", "zh": "读书", "box": [1, 2, 3, 4]},
        ]})
        result = translation.cached_result(self.path, "en")
        self.assertIsNotNone(result)
        self.assertEqual(len(result["lines"]), 1)


class VramDiagnosticWiringTests(unittest.TestCase):
    def test_recommend_state_includes_resident_field(self):
        with mock.patch.object(translation, "free_vram_mb", return_value=12000), \
             mock.patch.object(translation, "ollama_resident_vram_mb", return_value=1024):
            state = translation.recommend_state(installed=set(), vram_free_mb=12000)
        self.assertIn("ollama_resident_mb", state)
        self.assertEqual(state["ollama_resident_mb"], 1024)
        self.assertEqual(state["vram_free_mb"], 12000)

    def test_catalog_includes_resident_field(self):
        self.assertIn("ollama_resident_mb", TRANSLATION_PY)

    def test_server_recommendation_route_registered(self):
        self.assertIn('"/api/translate/recommendation"', SERVER)
        self.assertIn("t.recommend_state(", SERVER)

    def test_settings_hint_reads_resident_field(self):
        self.assertIn("ollama_resident_mb", SETTINGS_JS)

    def test_policy_fits_uses_net_free_no_resident_input(self):
        # 策略层只接收净空闲 vram_free_mb；不接收驻留字段，避免在策略层二次扣减。
        import inspect
        sig = inspect.signature(translation_policy.recommendation)
        self.assertIn("vram_free_mb", sig.parameters)
        self.assertNotIn("ollama_resident_mb", sig.parameters)


class RecommendationFallbackTests(unittest.TestCase):
    def test_quality_low_vram_falls_back_to_any_installed(self):
        # 4096 MiB 下 8B 与 4B-instruct 门槛都不足；策略回退到目录序首个已装模型。
        rec = translation_policy.recommendation(
            {"qwen3-vl:8b", "qwen3-vl:4b-instruct"}, "quality", vram_free_mb=4096)
        self.assertEqual(rec["recommended"], "qwen3-vl:8b")
        self.assertTrue(rec["fallback"])

    def test_mid_vram_skips_heavy_keeps_balanced(self):
        # 6144 MiB：8B 门槛不足，均衡档 4B-instruct 满足门槛。
        rec = translation_policy.recommendation(
            {"qwen3-vl:8b", "qwen3-vl:4b-instruct"}, "quality", vram_free_mb=6144)
        self.assertEqual(rec["recommended"], "qwen3-vl:4b-instruct")
        self.assertFalse(rec["fallback"])

    def test_quality_enough_vram_keeps_heavy_model(self):
        rec = translation_policy.recommendation(
            {"qwen3-vl:8b"}, "quality", vram_free_mb=12000)
        self.assertEqual(rec["recommended"], "qwen3-vl:8b")
        self.assertFalse(rec["fallback"])

    def test_speed_prefers_speed_tier(self):
        rec = translation_policy.recommendation(
            {"qwen3-vl:4b", "qwen3-vl:4b-instruct"}, "speed", vram_free_mb=12000)
        self.assertEqual(rec["recommended"], "qwen3-vl:4b")


if __name__ == "__main__":
    unittest.main()
