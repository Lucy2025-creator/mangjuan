# -*- coding: utf-8 -*-
"""5.0.0-alpha.13 路线图体验项：别名/译名联想、翻译链路遥测、推荐缓存持久化基准。

离线、确定性：外部联想与提供方请求全部 mock；服务端接线用源码静态断言。
范围限定 discovery.py / translation.py / recommend_cache.py / server.py 搜索推荐翻译路由，
不涉及 reader、spa、sources、release 模块。
"""
from __future__ import annotations

import io
import json
import shutil
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

import discovery
import recommend_cache
import translation

ROOT = Path(__file__).resolve().parent.parent
SERVER = (ROOT / "server.py").read_text(encoding="utf-8")

EVIDENCE_DIR = ROOT / "audit-loop" / "work-5.0.0-alpha.13" / "roadmap" / "evidence"

THRESHOLD_MS = 300.0
BENCHMARK_ENTRIES = 500


def _percentile(sorted_values, ratio):
    if not sorted_values:
        return 0.0
    index = max(0, min(len(sorted_values) - 1, int(len(sorted_values) * ratio) - 1))
    return sorted_values[index]


def _measure(cache, keys, loops=5):
    for key in keys:
        cache.get(key)
    samples = []
    for _ in range(loops):
        for key in keys:
            t0 = time.perf_counter()
            cache.get(key)
            samples.append((time.perf_counter() - t0) * 1000)
    samples.sort()
    return {
        "reads": len(samples),
        "p50_ms": round(_percentile(samples, 0.50), 4),
        "p95_ms": round(_percentile(samples, 0.95), 4),
        "max_ms": round(samples[-1], 4),
        "threshold_ms": THRESHOLD_MS,
    }


class AliasSuggestTests(unittest.TestCase):
    def setUp(self):
        discovery._SUGGEST_CACHE.clear()
        self._patches = [
            mock.patch.object(discovery, "_baidu", return_value=[]),
            mock.patch.object(discovery, "_so360", return_value=[]),
            mock.patch.object(discovery, "_bangumi_keyword", return_value=[]),
        ]
        for patch in self._patches:
            patch.start()
            self.addCleanup(patch.stop)

    def test_korean_alias_suggests_canonical_zh(self):
        payload = discovery.suggest("원신")
        self.assertEqual(payload["corrected"], "原神")
        self.assertIn("原神", payload["items"])
        self.assertIn("Genshin Impact", payload["items"])
        self.assertFalse(payload["degraded"])

    def test_english_alias_match_is_exact(self):
        payload = discovery.suggest("Genshin Impact")
        self.assertEqual(payload["corrected"], "原神")

    def test_unknown_query_does_not_invent_alias(self):
        payload = discovery.suggest("zzz不存在的作品名qwerty")
        self.assertEqual(payload["corrected"], "")
        self.assertNotIn("原神", payload["items"])

    def test_corrupt_alias_file_falls_back_empty(self):
        bad_root = Path(tempfile.mkdtemp(prefix="mj-a13-alias-"))
        self.addCleanup(lambda: shutil.rmtree(bad_root, ignore_errors=True))
        original = discovery.ROOT
        discovery.ROOT = bad_root
        try:
            discovery._ALIAS_CACHE.update({"at": 0.0, "by_name": {}})
            self.assertEqual(discovery._alias_groups(), {})
            payload = discovery.suggest("原神")
            self.assertIsInstance(payload["items"], list)
        finally:
            discovery.ROOT = original
            discovery._ALIAS_CACHE.update({"at": 0.0, "by_name": {}})


def _jpeg_bytes():
    output = io.BytesIO()
    Image.new("RGB", (60, 80), (240, 240, 240)).save(output, "JPEG")
    return output.getvalue()


class TranslationTelemetryTests(unittest.TestCase):
    def setUp(self):
        self.temp = Path(tempfile.mkdtemp(prefix="mj-a13-tel-"))
        self.orig_root = translation.ROOT
        translation.ROOT = self.temp
        self.jpeg = _jpeg_bytes()
        translation.reset_translation_stats()
        self.addCleanup(self._cleanup)

    def _cleanup(self):
        translation.ROOT = self.orig_root
        shutil.rmtree(self.temp, ignore_errors=True)
        translation.reset_translation_stats()

    def _patch_common(self, provider="ollama"):
        patches = [
            mock.patch.object(translation.reading, "archive_path", return_value=None),
            mock.patch.object(translation.reading, "image", return_value=("image/jpeg", self.jpeg)),
            mock.patch.object(translation, "ensure_model", return_value=["qwen3-vl:4b"]),
            mock.patch.object(translation, "google_polish", side_effect=lambda lines, language="ja": lines),
            mock.patch.object(translation, "clean_lines", side_effect=lambda lines, region, language="ja": lines),
            mock.patch.object(translation, "_provider", return_value=provider),
            mock.patch.object(translation, "_glossary", return_value={"entries": []}),
        ]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)

    def test_success_records_hit_miss_and_provider(self):
        self._patch_common("ollama")
        good = [{"jp": "Read a book", "zh": "读书", "box": None}]
        with mock.patch.object(translation, "ask_vision", return_value=good):
            result = translation.translate("k" * 32, 0, language="en")
        self.assertEqual(result["lines"], good)
        stats = translation.translation_stats()
        self.assertEqual(stats["successes"], 1)
        self.assertEqual(stats["cache_misses"], 1)
        self.assertEqual(stats["cache_hits"], 0)
        self.assertEqual(stats["last_provider"], "ollama")
        self.assertTrue(stats["last_model"])

    def test_second_call_hits_cache(self):
        self._patch_common("ollama")
        good = [{"jp": "Read a book", "zh": "读书", "box": None}]
        with mock.patch.object(translation, "ask_vision", return_value=good) as vision:
            translation.translate("k" * 32, 0, language="en")
            translation.translate("k" * 32, 0, language="en")
        self.assertEqual(vision.call_count, 1)  # 第二次命中缓存
        stats = translation.translation_stats()
        self.assertEqual(stats["cache_hits"], 1)
        self.assertEqual(stats["cache_misses"], 1)

    def test_model_fallback_and_strict_retry_counted(self):
        self._patch_common("ollama")
        poor = [
            {"jp": "Read a book", "zh": "Read a book", "box": None},
            {"jp": "Hi", "zh": "你好[BR]", "box": None},
        ]
        good = [{"jp": "Read a book", "zh": "读书", "box": None}]
        with mock.patch.object(translation, "ask_vision", side_effect=[poor, good]):
            result = translation.translate("k" * 32, 0, language="en")
        self.assertEqual(result["lines"], good)
        stats = translation.translation_stats()
        self.assertEqual(stats["strict_retries"], 1)
        self.assertGreaterEqual(stats["successes"], 1)

    def test_model_level_fallback_counted(self):
        self._patch_common("ollama")
        good = [{"jp": "Hi", "zh": "你好", "box": None}]
        with mock.patch.object(translation, "ask_vision",
                               side_effect=[translation.Unavailable("boom"), good]):
            translation.translate("k" * 32, 0, language="ja")
        stats = translation.translation_stats()
        self.assertEqual(stats["model_fallbacks"], 1)
        self.assertGreaterEqual(stats["successes"], 1)

    def test_total_failure_recorded(self):
        self._patch_common("ollama")
        with mock.patch.object(translation, "ask_vision",
                               side_effect=translation.InvalidTranslation("bad")):
            with self.assertRaises(translation.p.SourceError):
                translation.translate("k" * 32, 0, language="ja")
        stats = translation.translation_stats()
        self.assertEqual(stats["failures"], 1)
        self.assertTrue(stats["last_error"])

    def test_reset_clears_counters(self):
        self._patch_common("ollama")
        good = [{"jp": "Hi", "zh": "你好", "box": None}]
        with mock.patch.object(translation, "ask_vision", return_value=good):
            translation.translate("k" * 32, 0, language="ja")
        translation.reset_translation_stats()
        stats = translation.translation_stats()
        for key in ("cache_hits", "cache_misses", "provider_fallbacks",
                    "model_fallbacks", "strict_retries", "successes", "failures"):
            self.assertEqual(stats[key], 0, key)


class RecommendCachePersistenceBenchmarkTests(unittest.TestCase):
    def test_disk_persistence_and_first_screen_under_300ms(self):
        tmp = Path(tempfile.mkdtemp(prefix="mj-a13-rec-"))
        cache = recommend_cache.RecommendCache(tmp / "recommend-cache.json", max_memory=10_000)
        keys = [f"tag{i}:all:12:1" for i in range(BENCHMARK_ENTRIES)]
        mapping = {key: {"tag": f"tag{i}", "items": [{"title": f"作品{i}"}]}
                   for i, key in enumerate(keys)}
        cache.warm(mapping)

        warmed = _measure(cache, keys)
        # 冷启动：新实例从磁盘重载，校验持久化内容未丢。
        cold = recommend_cache.RecommendCache(tmp / "recommend-cache.json", max_memory=10_000)
        payload, meta = cold.get(keys[0])
        self.assertTrue(meta["hit"])
        self.assertEqual(payload["items"][0]["title"], "作品0")
        cold_stats = cold.stats()
        t0 = time.perf_counter()
        cold.get(keys[0])
        first_disk_ms = (time.perf_counter() - t0) * 1000
        cold_measure = _measure(cold, keys)

        self.assertLess(warmed["p95_ms"], THRESHOLD_MS)
        self.assertLess(cold_measure["p95_ms"], THRESHOLD_MS)

        report = {
            "entries": BENCHMARK_ENTRIES,
            "warmed": warmed,
            "cold": {"cold_load_ms": cold_stats["cold_load_ms"],
                     "first_disk_hit_ms": round(first_disk_ms, 4),
                     "persisted": payload is not None,
                     **cold_measure},
            "threshold_ms": THRESHOLD_MS,
        }
        EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
        (EVIDENCE_DIR / "recommend-cache-persistence-benchmark.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")


class ServerWiringStaticTests(unittest.TestCase):
    def test_quality_endpoint_exposes_translation_stats(self):
        self.assertIn("t.translation_stats()", SERVER)
        self.assertIn('"stats": t.translation_stats()', SERVER)

    def test_discovery_alias_loader_wired(self):
        discovery_src = Path(discovery.__file__).read_text(encoding="utf-8")
        self.assertIn("_alias_groups", discovery_src)
        self.assertIn("_alias_canonical_names", discovery_src)

    def test_forbidden_modules_have_no_alpha13_marker(self):
        forbidden = ["reader.py", "reader.js", "reader.html", "reader.css",
                     "spa_bridge.py", "webview_bridge.py", "providers.py",
                     "wpsites.py", "generic_reader.py", "legado.py",
                     "MainActivity.java", "sources-extra.json"]
        for name in forbidden:
            path = ROOT / name
            if path.exists():
                self.assertNotIn("alpha13", path.read_text(encoding="utf-8"),
                                 f"{name} 不应被 alpha.13 补丁改动")


if __name__ == "__main__":
    unittest.main()
