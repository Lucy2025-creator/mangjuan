# -*- coding: utf-8 -*-
"""5.0.0-alpha.12 路线图后端项：可解释排序接入、结局分类、翻译错误分类与可见接口、
推荐缓存首屏回执。

离线、确定性：网络层全部 mock；服务端 / 前端接线用源码静态断言。
范围限定 server.py 搜索/推荐/翻译路由、discovery.py、recommend_cache.py、
translation_quality.py；不涉及 reader、spa、sources、release 模块。
"""
from __future__ import annotations

import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import discovery
import recommend_cache
import translation_quality

ROOT = Path(__file__).resolve().parent.parent
SERVER = (ROOT / "server.py").read_text(encoding="utf-8")
APP_JS = (ROOT / "app.js").read_text(encoding="utf-8")
DISCOVER_JS = (ROOT / "discover.js").read_text(encoding="utf-8")

EVIDENCE_DIR = ROOT / "audit-loop" / "work-5.0.0-alpha.12" / "roadmap" / "evidence"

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


class RankAnnotationTests(unittest.TestCase):
    def setUp(self):
        # 锁定账本信号，避免离线测试读到本地账本导致评分串味。
        self._signals = dict(discovery._SOURCE_SIGNALS)
        discovery._SOURCE_SIGNALS.update({
            "confidence": {
                "src-good": {"score": 88, "tier": "high", "verified": True, "checks": 5},
                "src-weak": {"score": 55, "tier": "low", "verified": False, "checks": 1}},
            "readable": {"src-good"},
        })
        self._load = discovery._load_source_signals
        discovery._load_source_signals = lambda force=False: None

    def tearDown(self):
        discovery._SOURCE_SIGNALS.clear()
        discovery._SOURCE_SIGNALS.update(self._signals)
        discovery._load_source_signals = self._load

    def test_annotate_keeps_order_and_original_fields(self):
        items = [
            {"title": "普通作品", "provider": "src-weak", "url": "u1"},
            {"title": "优质作品", "provider": "src-good", "url": "u2"},
        ]
        annotated = discovery.annotate_rank(items, lang="zh")
        self.assertEqual([row["url"] for row in annotated], ["u1", "u2"])
        for row in annotated:
            self.assertIn("title", row)
            self.assertIn("url", row)
            self.assertIn("rank", row)
            self.assertIn("rank_score", row["rank"])
            self.assertIn("reasons", row["rank"])
            self.assertIsInstance(row["rank"]["reasons"], list)

    def test_rank_search_results_still_sorts_by_score(self):
        items = [
            {"title": "普通作品", "provider": "src-weak", "url": "u1"},
            {"title": "优质作品", "provider": "src-good", "url": "u2"},
        ]
        ranked = discovery.rank_search_results(items, lang="zh")
        self.assertEqual(ranked[0]["provider"], "src-good")
        self.assertGreater(ranked[0]["rank"]["rank_score"], ranked[1]["rank"]["rank_score"])

    def test_annotate_reasons_cover_signals(self):
        annotated = discovery.annotate_rank([
            {"title": "ワンピース", "provider": "src-good"}], lang="ja")
        reasons = annotated[0]["rank"]["reasons"]
        self.assertTrue(any("语言匹配" in reason for reason in reasons))
        self.assertTrue(any("置信度" in reason for reason in reasons))


class SearchOutcomeTests(unittest.TestCase):
    def test_no_results_when_all_sources_returned_empty(self):
        outcome = discovery.classify_search_outcome(searched=3, items_total=0)
        self.assertEqual(outcome["outcome"], "no_results")
        self.assertEqual(outcome["counts"]["searched"], 3)

    def test_network_failed_when_all_sources_error_or_timeout(self):
        outcome = discovery.classify_search_outcome(
            searched=3, items_total=0, failed=2, timed_out=1)
        self.assertEqual(outcome["outcome"], "network_failed")
        self.assertEqual(outcome["counts"]["failed"], 2)
        self.assertEqual(outcome["counts"]["timed_out"], 1)

    def test_partial_when_results_present(self):
        outcome = discovery.classify_search_outcome(
            searched=3, items_total=5, failed=1, timed_out=0)
        self.assertEqual(outcome["outcome"], "partial")

    def test_skipped_sources_excluded_from_failure_majority(self):
        # 2 个语种跳过、2 个超时（非跳过源里仍有未失败源）：不算整体网络失败。
        outcome = discovery.classify_search_outcome(
            searched=4, items_total=0, timed_out=1, skipped=2)
        self.assertEqual(outcome["outcome"], "no_results")

    def test_outcome_values_are_stable(self):
        self.assertEqual(discovery.SEARCH_OUTCOMES,
                         ("no_results", "partial", "network_failed"))


class SuggestDegradedTests(unittest.TestCase):
    def setUp(self):
        discovery._SUGGEST_CACHE.clear()

    def test_degraded_flag_when_external_suggest_errors(self):
        with mock.patch.object(discovery, "_baidu", side_effect=OSError("down")), \
             mock.patch.object(discovery, "_so360", side_effect=OSError("down")), \
             mock.patch.object(discovery, "_bangumi_keyword", return_value=[]):
            payload = discovery.suggest("链锯人")
        self.assertTrue(payload["degraded"])
        # 向后兼容：纠错/条目字段仍在。
        self.assertIn("query", payload)
        self.assertIn("items", payload)
        self.assertIn("corrected", payload)

    def test_not_degraded_when_external_ok(self):
        with mock.patch.object(discovery, "_baidu", return_value=["链锯人"]), \
             mock.patch.object(discovery, "_so360", return_value=[]), \
             mock.patch.object(discovery, "_bangumi_keyword", return_value=[]):
            payload = discovery.suggest("链锯人")
        self.assertFalse(payload["degraded"])


class TranslationQualityContractTests(unittest.TestCase):
    def test_issue_codes_match_penalty_keys(self):
        self.assertEqual(list(translation_quality.ISSUE_CODES),
                         list(translation_quality._PENALTY.keys()))

    def test_labels_cover_every_code(self):
        for code in translation_quality.ISSUE_CODES:
            self.assertIn(code, translation_quality.ISSUE_LABELS)

    def test_assess_report_uses_registered_codes(self):
        report = translation_quality.assess(
            [{"jp": "こんにちは", "zh": ""}], language="ja")
        for issue in report["issues"]:
            self.assertIn(issue["code"], translation_quality.ISSUE_CODES)


class ServerWiringStaticTests(unittest.TestCase):
    def test_search_stream_attaches_rank_and_outcome(self):
        self.assertIn("discovery.annotate_rank(", SERVER)
        self.assertIn("discovery.classify_search_outcome(", SERVER)
        self.assertIn('**outcome}', SERVER)

    def test_translate_error_kind_passthrough(self):
        for kind in ('"kind": "unavailable"', '"kind": "busy"',
                     '"kind": "invalid"', '"kind": "upstream"',
                     '"kind": "invalid_request"'):
            self.assertIn(kind, SERVER)

    def test_quality_endpoint_exposes_glossary_and_issues(self):
        self.assertIn("glossary_entries", SERVER)
        self.assertIn("issue_codes", SERVER)
        self.assertIn("issue_labels", SERVER)

    def test_frontend_consumes_outcome_and_rank_reasons(self):
        self.assertIn("event.outcome", APP_JS)
        self.assertIn("network_failed", APP_JS)
        self.assertIn("rankReasons", APP_JS)
        self.assertIn("payload.degraded", DISCOVER_JS)

    def test_forbidden_modules_have_no_alpha12_marker(self):
        forbidden = ["reader.py", "reader.js", "reader.html", "reader.css",
                     "spa_bridge.py", "webview_bridge.py", "providers.py",
                     "wpsites.py", "generic_reader.py", "legado.py",
                     "spa_sources.py", "MainActivity.java"]
        for name in forbidden:
            path = ROOT / name
            if path.exists():
                self.assertNotIn("alpha12", path.read_text(encoding="utf-8"),
                                 f"{name} 不应被 alpha.12 补丁改动")


class RecommendCacheBenchmarkTests(unittest.TestCase):
    def test_warmed_and_cold_first_screen_under_300ms(self):
        tmp = Path(tempfile.mkdtemp(prefix="mj-rec-a12-bench-"))
        cache = recommend_cache.RecommendCache(tmp / "recommend-cache.json", max_memory=10_000)
        keys = [f"tag{i}:all:12:1" for i in range(BENCHMARK_ENTRIES)]
        mapping = {key: {"tag": f"tag{i}", "items": [{"title": f"作品{i}"}]}
                   for i, key in enumerate(keys)}
        cache.warm(mapping)

        warmed = _measure(cache, keys)
        cold = recommend_cache.RecommendCache(tmp / "recommend-cache.json", max_memory=10_000)
        cold_stats = cold.stats()
        t0 = time.perf_counter()
        cold.get(keys[0])
        first_disk_ms = (time.perf_counter() - t0) * 1000
        cold_measure = _measure(cold, keys)

        self.assertLess(warmed["p50_ms"], THRESHOLD_MS, f"P50 {warmed['p50_ms']}ms 超阈值")
        self.assertLess(warmed["p95_ms"], THRESHOLD_MS, f"P95 {warmed['p95_ms']}ms 超阈值")
        self.assertLess(cold_measure["p95_ms"], THRESHOLD_MS,
                        f"冷启动 P95 {cold_measure['p95_ms']}ms 超阈值")

        report = {
            "entries": BENCHMARK_ENTRIES,
            "warmed": warmed,
            "cold": {"cold_load_ms": cold_stats["cold_load_ms"],
                     "first_disk_hit_ms": round(first_disk_ms, 4),
                     **cold_measure},
            "threshold_ms": THRESHOLD_MS,
        }
        EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
        (EVIDENCE_DIR / "recommend-cache-benchmark.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    unittest.main()
