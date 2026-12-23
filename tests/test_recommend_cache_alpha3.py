# -*- coding: utf-8 -*-
"""5.0.0-alpha.3 推荐分层缓存测试：批量预热、SWR 判定、统计、容错与首屏基准。

性能口径：预热后切 tag 首屏读取用 ``time.perf_counter`` 实测；500 条数据下
P50/P95 均需 <300ms；冷启动磁盘加载耗时单独记录。测试不依赖外网。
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


class RecommendCacheAlpha3Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="mj-rec-a3-"))
        self.cache = recommend_cache.RecommendCache(self.tmp / "recommend-cache.json")

    def _payload(self, index):
        return {"tag": f"tag{index}", "items": [{"title": f"作品{index}"}]}

    def test_warm_batch_and_stats(self):
        mapping = {f"tag{i}:all:12:1": self._payload(i) for i in range(20)}
        count = self.cache.warm(mapping, source="warm")
        self.assertEqual(count, 20)
        stats = self.cache.stats()
        self.assertEqual(stats["disk_entries"], 20)
        self.assertEqual(stats["hits_stale"], 0)
        self.assertIn("cold_load_ms", stats)

    def test_prime_promotes_disk_to_memory(self):
        cache = recommend_cache.RecommendCache(
            self.tmp / "c.json", max_memory=10_000)
        mapping = {f"k{i}": self._payload(i) for i in range(10)}
        cache.warm(mapping)
        # 新实例：磁盘恢复，内存为空
        reloaded = recommend_cache.RecommendCache(self.tmp / "c.json", max_memory=10_000)
        self.assertEqual(reloaded.stats()["mem_entries"], 0)
        promoted = reloaded.prime(list(mapping.keys()))
        self.assertEqual(promoted, 10)
        self.assertEqual(reloaded.stats()["mem_entries"], 10)

    def test_needs_revalidate_fresh_and_stale(self):
        self.cache.put("新鲜:all:12:1", self._payload(1))
        _, meta = self.cache.get("新鲜:all:12:1")
        self.assertFalse(recommend_cache.RecommendCache.needs_revalidate(meta))
        stale = recommend_cache.RecommendCache(
            self.tmp / "stale.json", ttl=0.01)
        stale.put("陈旧:all:12:1", self._payload(2))
        time.sleep(0.05)
        _, stale_meta = stale.get("陈旧:all:12:1")
        self.assertTrue(stale_meta["stale"])
        self.assertTrue(recommend_cache.RecommendCache.needs_revalidate(stale_meta))

    def test_stale_payload_still_returned(self):
        stale = recommend_cache.RecommendCache(
            self.tmp / "stale2.json", ttl=0.01)
        stale.put("SWR:all:12:1", self._payload(3))
        time.sleep(0.05)
        payload, meta = stale.get("SWR:all:12:1")
        self.assertTrue(meta["hit"])
        self.assertEqual(payload["items"][0]["title"], "作品3")

    def test_corrupt_disk_tolerated(self):
        (self.tmp / "recommend-cache.json").write_text("garbage{{{", encoding="utf-8")
        cache = recommend_cache.RecommendCache(self.tmp / "recommend-cache.json")
        self.assertEqual(cache.size(), 0)
        cache.put("ok:all:12:1", self._payload(4))
        self.assertEqual(cache.size(), 1)

    def test_old_format_compat(self):
        old = {"旧标签:all:12:1": {"tag": "旧标签", "items": [{"title": "旧作品"}]}}
        (self.tmp / "recommend-cache.json").write_text(
            json.dumps(old, ensure_ascii=False), encoding="utf-8")
        cache = recommend_cache.RecommendCache(self.tmp / "recommend-cache.json")
        payload, meta = cache.get("旧标签:all:12:1")
        self.assertTrue(meta["hit"])
        self.assertEqual(payload["items"][0]["title"], "旧作品")


class RecommendCacheBenchmarkTests(unittest.TestCase):
    def test_500_entries_first_screen_under_300ms(self):
        tmp = Path(tempfile.mkdtemp(prefix="mj-rec-a3-bench-"))
        cache = recommend_cache.RecommendCache(tmp / "recommend-cache.json", max_memory=10_000)
        keys = [f"tag{i}:all:12:1" for i in range(BENCHMARK_ENTRIES)]
        mapping = {key: {"tag": f"tag{i}", "items": [{"title": f"作品{i}"}]}
                   for i, key in enumerate(keys)}
        cache.warm(mapping)

        warmed = _measure(cache, keys)
        PERF_REPORT["warmed"] = warmed

        # 冷启动：新实例从磁盘加载，记录加载耗时与首次磁盘命中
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


if __name__ == "__main__":
    unittest.main()
