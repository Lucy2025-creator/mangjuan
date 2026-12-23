# -*- coding: utf-8 -*-
"""5.0.0-alpha.3 翻译链路升级单测：术语表、质量校验、提供方策略、重试/回退。

不访问外网：提供方请求全部 mock；端侧/远程可用性由策略函数纯计算。
"""
from __future__ import annotations

import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

import translation
import translation_glossary
import translation_policy
import translation_quality
import mtu_bridge


def _jpeg_bytes():
    output = io.BytesIO()
    Image.new("RGB", (60, 80), (240, 240, 240)).save(output, "JPEG")
    return output.getvalue()


# --------------------------------------------------------------------------- #
# 术语表
# --------------------------------------------------------------------------- #

class GlossaryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="mj-glossary-"))
        self.path = self.tmp / "translation-glossary.json"

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_roundtrip_save_load(self):
        glossary = translation_glossary.save(
            [{"term": "ワンピース", "target": "海贼王", "aliases": ["航海王"], "note": "漫画名"}],
            path=self.path)
        loaded = translation_glossary.load(self.path)
        self.assertEqual(loaded["entries"][0]["target"], "海贼王")
        self.assertEqual(loaded["entries"][0]["aliases"], ["航海王"])

    def test_corrupt_file_falls_back_empty(self):
        self.path.write_text("{not json", encoding="utf-8")
        self.assertEqual(translation_glossary.load(self.path)["entries"], [])

    def test_rejects_bad_entries(self):
        with self.assertRaises(ValueError):
            translation_glossary.save([{"term": "", "target": "x"}], path=self.path)
        with self.assertRaises(ValueError):
            translation_glossary.save([{"term": "A", "target": ""}], path=self.path)
        with self.assertRaises(ValueError):
            translation_glossary.save(
                [{"term": "重复", "target": "甲"}, {"term": "重复", "target": "乙"}],
                path=self.path)

    def test_apply_corrects_alias_keeps_alignment(self):
        glossary = {"version": 1, "target": "zh", "entries": [
            {"term": "ワンピース", "target": "海贼王", "aliases": ["航海王", "One Piece"]}]}
        lines = [
            {"jp": "ワンピース", "zh": "航海王", "box": [1, 2, 3, 4]},
            {"jp": "別の", "zh": "别的", "box": None},
        ]
        out = translation_glossary.apply(lines, glossary, "ja")
        self.assertEqual(out[0]["zh"], "海贼王")
        self.assertEqual(out[0]["box"], [1, 2, 3, 4])  # 框与行对齐保留
        self.assertEqual(out[1]["zh"], "别的")


# --------------------------------------------------------------------------- #
# 质量校验
# --------------------------------------------------------------------------- #

class QualityTests(unittest.TestCase):
    def test_flags_empty_untranslated_residue(self):
        lines = [
            {"jp": "本を読む", "zh": "", "box": None},
            {"jp": "本を読む", "zh": "本を読む", "box": None},
            {"jp": "Read a book", "zh": "Read a book", "box": None},
        ]
        report = translation_quality.assess(lines, language="ja", provider="ollama")
        codes = {issue["code"] for issue in report["issues"]}
        self.assertIn("empty_zh", codes)
        self.assertIn("untranslated", codes)
        self.assertIn("source_residue", codes)
        self.assertLess(report["score"], translation_quality.SCORE_GOOD)
        self.assertFalse(report["good"])

    def test_flags_duplicate_placeholder_too_long(self):
        long_text = "译" * 130
        lines = [
            {"jp": "A", "zh": "重复句", "box": None},
            {"jp": "B", "zh": "重复句", "box": None},
            {"jp": "C", "zh": "你好[BR]世界{{x}}", "box": None},
            {"jp": "D", "zh": long_text, "box": None},
        ]
        report = translation_quality.assess(lines, language="en", provider="openai")
        codes = {issue["code"] for issue in report["issues"]}
        self.assertIn("duplicate", codes)
        self.assertIn("placeholder", codes)
        self.assertIn("too_long", codes)

    def test_good_lines_score_high(self):
        lines = [{"jp": "本を読む", "zh": "读书", "box": [1, 2, 3, 4]}]
        report = translation_quality.assess(lines, language="ja", provider="mtu")
        self.assertTrue(report["good"])
        self.assertEqual(report["provider"], "mtu")
        self.assertEqual(report["line_count"], 1)

    def test_needs_retry_logic(self):
        good = {"good": True, "score": 90.0}
        poor = {"good": False, "score": 40.0}
        self.assertFalse(translation_quality.needs_retry(good))
        self.assertTrue(translation_quality.needs_retry(poor))


# --------------------------------------------------------------------------- #
# 提供方策略
# --------------------------------------------------------------------------- #

class PolicyTests(unittest.TestCase):
    def test_auto_follows_configured_with_fallback(self):
        chain = translation_policy.provider_chain("auto", "ollama", device_ready=False)
        self.assertEqual(chain[0], "ollama")
        self.assertNotIn("device", chain)
        self.assertEqual(
            translation_policy.provider_chain("auto", "device", device_ready=False),
            ["ollama", "openai", "mtu"])
        chain_mtu = translation_policy.provider_chain("auto", "mtu", device_ready=True)
        self.assertEqual(chain_mtu[0], "mtu")
        self.assertIn("device", chain_mtu)

    def test_device_first_and_remote_first(self):
        self.assertEqual(
            translation_policy.provider_chain("device_first", "ollama", device_ready=True)[0],
            "device")
        chain = translation_policy.provider_chain("remote_first", "ollama", device_ready=True)
        self.assertEqual(chain[0], "ollama")
        self.assertEqual(chain[-1], "device")

    def test_availability_filters_chain(self):
        chain = translation_policy.provider_chain(
            "device_first", "ollama", device_ready=False,
            remote_ready={"ollama": False, "openai": True})
        self.assertNotIn("device", chain)
        self.assertNotIn("ollama", chain)
        self.assertEqual(chain[0], "openai")

    def test_unknown_strategy_and_provider_normalized(self):
        chain = translation_policy.provider_chain("bogus", "bogus")
        self.assertEqual(chain[0], "ollama")
        self.assertIn("device", chain)


# --------------------------------------------------------------------------- #
# translation.py 集成（mock 链路）
# --------------------------------------------------------------------------- #

class _FlowBase(unittest.TestCase):
    def setUp(self):
        self.temp = Path(tempfile.mkdtemp(prefix="mj-a3-flow-"))
        self.orig_root = translation.ROOT
        translation.ROOT = self.temp
        self.jpeg = _jpeg_bytes()
        self.encoded = __import__("base64").b64encode(self.jpeg).decode("ascii")
        self.addCleanup(self._cleanup)

    def _cleanup(self):
        translation.ROOT = self.orig_root
        shutil.rmtree(self.temp, ignore_errors=True)

    def _patch_common(self, provider="ollama"):
        patches = [
            mock.patch.object(translation.reading, "archive_path", return_value=None),
            mock.patch.object(translation.reading, "image", return_value=("image/jpeg", self.jpeg)),
            mock.patch.object(translation, "ensure_model", return_value=["qwen3-vl:4b"]),
            mock.patch.object(translation, "google_polish", side_effect=lambda lines, language="ja": lines),
            mock.patch.object(translation, "clean_lines", side_effect=lambda lines, region, language="ja": lines),
            mock.patch.object(translation, "_provider", return_value=provider),
        ]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)


class TranslateFlowTests(_FlowBase):
    def test_openai_ollama_strict_retry_on_poor_quality(self):
        self._patch_common("ollama")
        poor = [
            {"jp": "Read a book", "zh": "Read a book", "box": None},
            {"jp": "Hi", "zh": "你好[BR]", "box": None},
        ]
        good = [{"jp": "Read a book", "zh": "读书", "box": None}]
        with mock.patch.object(translation, "ask_vision", side_effect=[poor, good]) as vision:
            result = translation.translate("k" * 32, 0, language="en")
        self.assertEqual(vision.call_count, 2)
        self.assertFalse(vision.call_args_list[0].kwargs.get("strict"))
        self.assertTrue(vision.call_args_list[1].kwargs.get("strict"))
        self.assertEqual(result["lines"], good)
        self.assertEqual(result["quality"]["retries"], 1)
        self.assertTrue(result["quality"]["good"])

    def test_mtu_does_not_strict_retry_and_records_provider(self):
        self._patch_common("mtu")
        poor = [{"jp": "本を読む", "zh": "本を読む", "box": None}]
        with mock.patch.object(translation.mtu_bridge, "translate_image",
                              return_value={"lines": poor, "meta": {}}) as bridge:
            result = translation.translate("k" * 32, 0, language="ja")
        self.assertEqual(bridge.call_count, 1)  # MTU 不做提示词级重试
        self.assertEqual(result["quality"]["provider"], "mtu")
        self.assertEqual(result["quality"]["retries"], 0)

    def test_glossary_applied_after_translation(self):
        self._patch_common("ollama")
        glossary = {"version": 1, "target": "zh", "entries": [
            {"term": "ワンピース", "target": "海贼王", "aliases": ["航海王"]}]}
        raw = [{"jp": "ワンピース", "zh": "航海王", "box": [1, 2, 3, 4]}]
        with mock.patch.object(translation, "_glossary", return_value=glossary), \
             mock.patch.object(translation, "ask_vision", return_value=raw):
            result = translation.translate("k" * 32, 0, language="ja")
        self.assertEqual(result["lines"][0]["zh"], "海贼王")
        self.assertEqual(result["lines"][0]["box"], [1, 2, 3, 4])

    def test_quality_meta_persisted_in_cache(self):
        self._patch_common("ollama")
        good = [{"jp": "Read a book", "zh": "读书", "box": None}]
        with mock.patch.object(translation, "ask_vision", return_value=good) as vision:
            first = translation.translate("k" * 32, 0, language="en")
            second = translation.translate("k" * 32, 0, language="en")
        self.assertEqual(vision.call_count, 1)  # 第二次命中缓存
        self.assertTrue(second.get("cached"))
        self.assertEqual(first["quality"]["score"], second["quality"]["score"])

    def test_primary_unavailable_falls_back_chain(self):
        self._patch_common("ollama")
        good = [{"jp": "Read a book", "zh": "读书", "box": None}]
        with mock.patch.object(translation, "ask_vision",
                               side_effect=[translation.Unavailable("连不上"), good]) as vision:
            result = translation.translate("k" * 32, 0, language="en")
        self.assertEqual(vision.call_count, 2)
        self.assertEqual(result["lines"], good)

    def test_configured_mtu_down_falls_back_to_openai(self):
        self._patch_common("mtu")
        good = [{"jp": "Read a book", "zh": "读书", "box": None}]
        # 配置提供方 mtu 探测失败不阻断链；备用 openai 成功回退。
        with mock.patch.object(translation, "ensure_model",
                               side_effect=translation.Unavailable("MTU 拒绝连接")), \
             mock.patch.object(translation, "ask_vision", return_value=good) as vision:
            result = translation.translate("k" * 32, 0, language="en")
        self.assertEqual(result["lines"], good)
        self.assertNotEqual(result["quality"]["provider"], "mtu")
        self.assertIn(result["quality"]["provider"], {"ollama", "openai"})
        self.assertGreaterEqual(vision.call_count, 1)

    def test_all_providers_unavailable_raises_unavailable(self):
        self._patch_common("ollama")
        with mock.patch.object(translation, "ensure_model",
                               side_effect=translation.Unavailable("全部不可用")), \
             mock.patch.object(translation, "ask_vision",
                               side_effect=translation.Unavailable("远端不可用")), \
             mock.patch.object(translation.mtu_bridge, "health",
                               return_value={"ok": False, "message": "mtu down"}), \
             mock.patch("ondevice_translation.available", return_value=False):
            with self.assertRaises(translation.Unavailable):
                translation.translate("k" * 32, 0, language="en")


if __name__ == "__main__":
    unittest.main()
