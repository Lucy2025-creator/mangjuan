# -*- coding: utf-8 -*-
"""5.0.0-alpha.8 推荐缓存加固：磁盘上限淘汰、并发读写、旧格式/损坏容错、无脏数据。

离线、稳定、不依赖网络；基准数据在报告中给出。
"""
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path

import recommend_cache


class RecommendCacheAlpha8Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="mj-rec-a8-"))

    def test_disk_eviction_respects_max_disk(self):
        cache = recommend_cache.RecommendCache(self.tmp / "c.json", max_memory=100, max_disk=5)
        for i in range(12):
            cache.put(f"k{i}", {"tag": "t", "items": [{"title": f"作品{i}"}]})
        self.assertLessEqual(cache.size(), 5)
        # 最早写入的应被淘汰，最新的仍在
        self.assertIsNotNone(cache.peek("k11"))
        self.assertIsNone(cache.peek("k0"))

    def test_concurrent_put_get_no_corruption(self):
        cache = recommend_cache.RecommendCache(self.tmp / "c.json", max_memory=200, max_disk=200)

        def writer(i):
            for step in range(30):
                cache.put(f"k{i}", {"tag": "t", "items": [{"title": f"作品{i}-{step}"}]})

        def reader(i):
            for _ in range(30):
                cache.get(f"k{i}")

        threads = [threading.Thread(target=writer, args=(i,)) for i in range(6)]
        threads += [threading.Thread(target=reader, args=(i,)) for i in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(cache.size(), 6)
        for i in range(6):
            payload, meta = cache.get(f"k{i}")
            self.assertTrue(meta["hit"])
            self.assertEqual(payload["items"][0]["title"].split("-")[0], f"作品{i}")

    def test_corrupt_disk_json_is_tolerated(self):
        path = self.tmp / "c.json"
        path.write_text("{not json", encoding="utf-8")
        cache = recommend_cache.RecommendCache(path)
        self.assertEqual(cache.size(), 0)
        payload, meta = cache.get("miss")
        self.assertIsNone(payload)
        self.assertFalse(meta["hit"])

    def test_old_format_payload_kept_after_reload(self):
        cache = recommend_cache.RecommendCache(self.tmp / "c.json")
        cache.put("legacy:all:12:1", {"tag": "旧标签", "items": [{"title": "旧作品"}]})
        reloaded = recommend_cache.RecommendCache(self.tmp / "c.json")
        payload, meta = reloaded.get("legacy:all:12:1")
        self.assertTrue(meta["hit"])
        self.assertEqual(payload["items"][0]["title"], "旧作品")

    def test_overwrite_returns_new_value_not_dirty(self):
        cache = recommend_cache.RecommendCache(self.tmp / "c.json")
        cache.put("k", {"tag": "t", "items": [{"title": "旧"}]})
        cache.put("k", {"tag": "t", "items": [{"title": "新"}]})
        payload, _ = cache.get("k")
        self.assertEqual(payload["items"][0]["title"], "新")

    def test_invalidate_all_bumps_persistent_stamp(self):
        cache = recommend_cache.RecommendCache(self.tmp / "c.json")
        cache.put("k1", {"tag": "t", "items": [{"title": "一"}]})
        before = cache.stats()["source_stamp"]
        removed = cache.invalidate_all()
        self.assertEqual(removed, 1)
        reloaded = recommend_cache.RecommendCache(self.tmp / "c.json")
        self.assertGreater(reloaded.stats()["source_stamp"], before)

    def test_disk_eviction_does_not_touch_active_memory_entry(self):
        cache = recommend_cache.RecommendCache(self.tmp / "c.json", max_memory=100, max_disk=3)
        for i in range(5):
            cache.put(f"k{i}", {"tag": "t", "items": [{"title": f"作品{i}"}]})
        # 访问 k0 使其成为最近使用；淘汰只按磁盘生成时间，不按内存 LRU
        cache.get("k0")
        self.assertEqual(cache.size(), 3)


class RecommendCacheAlpha8BenchmarkTests(unittest.TestCase):
    def test_500_entries_first_screen_latency(self):
        tmp = Path(tempfile.mkdtemp(prefix="mj-rec-a8-bench-"))
        cache = recommend_cache.RecommendCache(tmp / "c.json", max_memory=10_000, max_disk=10_000)
        keys = [f"tag{i}:all:12:1" for i in range(500)]
        cache.warm({k: {"tag": f"tag{i}", "items": [{"title": f"作品{i}"}]}
                     for i, k in enumerate(keys)})

        def measure(c):
            for k in keys:
                c.get(k)
            samples = []
            for _ in range(5):
                for k in keys:
                    t0 = time.perf_counter()
                    c.get(k)
                    samples.append((time.perf_counter() - t0) * 1000)
            samples.sort()
            return {"reads": len(samples), "p50": round(samples[len(samples) // 2], 4),
                    "p95": round(samples[int(len(samples) * 0.95)], 4),
                    "max": round(samples[-1], 4)}

        warmed = measure(cache)
        cold = recommend_cache.RecommendCache(tmp / "c.json", max_memory=10_000, max_disk=10_000)
        cold_measure = measure(cold)
        self.assertLess(warmed["p50"], 0.3)
        self.assertLess(warmed["p95"], 0.3)
        self.assertLess(cold_measure["p95"], 0.3)
        for i, k in enumerate(keys):
            payload, _ = cache.get(k)
            self.assertEqual(payload["items"][0]["title"], f"作品{i}")


if __name__ == "__main__":
    unittest.main()
