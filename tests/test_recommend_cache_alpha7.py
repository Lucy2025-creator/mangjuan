# -*- coding: utf-8 -*-
"""5.0.0-alpha.7 推荐缓存：键归一化、来源/标签失效、无脏数据、首屏基准。

性能口径：预热后切标签首屏用 ``time.perf_counter`` 实测；500 条下 P50/P95 < 300ms；
冷启动磁盘加载耗时单独记录。测试不依赖外网。
"""
import json
import tempfile
import time
import unittest
from pathlib import Path

import recommend_cache

PERF_REPORT = {}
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


class RecommendCacheAlpha7Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="mj-rec-a7-"))
        self.cache = recommend_cache.RecommendCache(self.tmp / "recommend-cache.json")

    def _payload(self, tag="热血", title="作品", sources=None):
        return {"tag": tag, "lang": "all", "items": [{"title": title}],
                "cache_meta": {"sources": sources or []}}

    def test_key_normalization_collapses_whitespace(self):
        self.cache.put("  热血 : all:12:1 ", self._payload(title="归一"))
        payload, meta = self.cache.get("热血:all:12:1")
        self.assertTrue(meta["hit"])
        self.assertEqual(payload["items"][0]["title"], "归一")
        # 多余换行/空格变体命中同一缓存条目
        payload2, meta2 = self.cache.get("\n热血:all:12:1\t")
        self.assertTrue(meta2["hit"])
        self.assertEqual(self.cache.size(), 1)

    def test_warm_duplicate_variants_collapse(self):
        mapping = {"冒险 :all:12:1": self._payload("冒险", "甲"),
                   "冒险:all:12:1": self._payload("冒险", "乙")}
        count = self.cache.warm(mapping)
        self.assertEqual(count, 1)  # 归一化后视为同一键，不产生重复条目
        self.assertEqual(self.cache.size(), 1)

    def test_no_dirty_data_after_overwrite(self):
        self.cache.put("k1", self._payload("热血", "旧版"))
        self.cache.put("k1", self._payload("热血", "新版"))
        payload, meta = self.cache.get("k1")
        self.assertTrue(meta["hit"])
        self.assertEqual(payload["items"][0]["title"], "新版")
        self.cache.discard("k1")
        payload2, meta2 = self.cache.get("k1")
        self.assertIsNone(payload2)
        self.assertFalse(meta2["hit"])

    def test_invalidate_source_is_scoped(self):
        self.cache.put("k1", self._payload("热血", "一"), sources=["src-a", "src-b"])
        self.cache.put("k2", self._payload("冒险", "二"), sources=["src-c"])
        removed = self.cache.invalidate_source("src-a")
        self.assertEqual(removed, 1)
        self.assertIsNone(self.cache.peek("k1"))
        self.assertIsNotNone(self.cache.peek("k2"))

    def test_invalidate_tag(self):
        self.cache.put("k1", self._payload("热血", "一"))
        self.cache.put("k2", self._payload("冒险", "二"))
        removed = self.cache.invalidate_tag("热血")
        self.assertEqual(removed, 1)
        self.assertIsNone(self.cache.peek("k1"))
        self.assertIsNotNone(self.cache.peek("k2"))

    def test_invalidate_all_bumps_stamp_and_persists(self):
        self.cache.put("k1", self._payload("热血", "一"))
        self.cache.put("k2", self._payload("冒险", "二"))
        stamp_before = self.cache.stats()["source_stamp"]
        removed = self.cache.invalidate_all()
        self.assertEqual(removed, 2)
        self.assertEqual(self.cache.size(), 0)
        self.assertGreater(self.cache.stats()["source_stamp"], stamp_before)
        # 新实例从磁盘/侧车文件恢复 stamp
        reloaded = recommend_cache.RecommendCache(self.tmp / "recommend-cache.json")
        self.assertEqual(reloaded.stats()["source_stamp"], self.cache.stats()["source_stamp"])

    def test_sources_metadata_roundtrip(self):
        self.cache.put("k1", self._payload("热血", "一"), sources=["src-a", "src-a"])
        payload, _ = self.cache.get("k1")
        self.assertEqual(payload["cache_meta"]["sources"], ["src-a"])
        # 磁盘重载后来源标记仍在
        reloaded = recommend_cache.RecommendCache(self.tmp / "recommend-cache.json")
        payload2, _ = reloaded.get("k1")
        self.assertEqual(payload2["cache_meta"]["sources"], ["src-a"])

    def test_old_format_compat(self):
        old = {"旧标签:all:12:1": {"tag": "旧标签", "items": [{"title": "旧作品"}]}}
        (self.tmp / "recommend-cache.json").write_text(
            json.dumps(old, ensure_ascii=False), encoding="utf-8")
        cache = recommend_cache.RecommendCache(self.tmp / "recommend-cache.json")
        payload, meta = cache.get("旧标签:all:12:1")
        self.assertTrue(meta["hit"])
        self.assertEqual(payload["items"][0]["title"], "旧作品")


class RecommendCacheAlpha7BenchmarkTests(unittest.TestCase):
    def test_500_entries_first_screen_under_300ms(self):
        tmp = Path(tempfile.mkdtemp(prefix="mj-rec-a7-bench-"))
        cache = recommend_cache.RecommendCache(tmp / "recommend-cache.json", max_memory=10_000)
        keys = [f"tag{i}:all:12:1" for i in range(BENCHMARK_ENTRIES)]
        mapping = {key: {"tag": f"tag{i}", "items": [{"title": f"作品{i}"}]}
                   for i, key in enumerate(keys)}
        cache.warm(mapping)

        warmed = _measure(cache, keys)
        PERF_REPORT["warmed"] = warmed

        cold = recommend_cache.RecommendCache(tmp / "recommend-cache.json", max_memory=10_000)
        cold_stats = cold.stats()
        t0 = time.perf_counter()
        cold.get(keys[0])
        first_disk_ms = (time.perf_counter() - t0) * 1000
        cold_measure = _measure(cold, keys)
        PERF_REPORT["cold"] = {
            "cold_load_ms": cold_stats["cold_load_ms"],
            "first_disk_hit_ms": round(first_disk_ms, 4),
            **cold_measure,
        }

        self.assertLess(warmed["p50_ms"], THRESHOLD_MS, f"P50 {warmed['p50_ms']}ms 超阈值")
        self.assertLess(warmed["p95_ms"], THRESHOLD_MS, f"P95 {warmed['p95_ms']}ms 超阈值")
        self.assertLess(cold_measure["p95_ms"], THRESHOLD_MS,
                        f"冷启动 P95 {cold_measure['p95_ms']}ms 超阈值")
        self.assertEqual(warmed["reads"], BENCHMARK_ENTRIES * 5)
        # 无脏数据：每条缓存回读标题与写入一致
        for i, key in enumerate(keys):
            payload, _ = cache.get(key)
            self.assertEqual(payload["items"][0]["title"], f"作品{i}")


if __name__ == "__main__":
    unittest.main()
