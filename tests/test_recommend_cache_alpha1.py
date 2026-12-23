# -*- coding: utf-8 -*-
"""5.0.0-alpha.1 搜索/推荐 2.0：推荐分层缓存 + 排序元数据测试。

性能口径：预热后切 tag 的首屏读取用 ``time.perf_counter`` 实测，阈值 300ms；
测试内不 mock 计时，汇总指标挂在模块级 ``PERF_REPORT`` 供验收报告采集。
"""
import json
import tempfile
import time
import unittest
from pathlib import Path

import recommend_cache
import discovery

PERF_REPORT = {}
THRESHOLD_MS = 300.0


def measure_warmed_switch(cache, keys, loops=20):
    """预热后重复读取各 key，返回每次读取的毫秒数与汇总指标（真实 perf_counter）。"""
    for key in keys:  # 预热：确保全部落在内存层
        cache.get(key)
    per_call_ms = []
    start = time.perf_counter()
    for _ in range(loops):
        for key in keys:
            t0 = time.perf_counter()
            cache.get(key)
            per_call_ms.append((time.perf_counter() - t0) * 1000)
    elapsed = time.perf_counter() - start
    per_call_ms.sort()
    n = len(per_call_ms)
    return {
        "loops": loops,
        "keys": len(keys),
        "reads": n,
        "total_ms": round(elapsed * 1000, 3),
        "mean_ms": round(sum(per_call_ms) / n, 4),
        "p95_ms": round(per_call_ms[max(0, int(n * 0.95) - 1)], 4),
        "max_ms": round(per_call_ms[-1], 4),
        "threshold_ms": THRESHOLD_MS,
    }


def _fake_signals(confidence, readable):
    with discovery._SOURCE_SIGNALS_LOCK:
        discovery._SOURCE_SIGNALS.update({"at": time.time(), "confidence": confidence,
                                          "readable": set(readable)})


class RecommendCacheLayerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="mj-rec-alpha1-"))
        self.cache = recommend_cache.RecommendCache(self.tmp / "recommend-cache.json")

    def _payload(self, title="测试作品"):
        return {"tag": "热血", "lang": "all", "items": [{"title": title}]}

    def test_put_get_memory_hit(self):
        meta = self.cache.put("热血:all:12:1", self._payload())
        payload, got = self.cache.get("热血:all:12:1")
        self.assertTrue(got["hit"])
        self.assertEqual(got["layer"], "mem")
        self.assertFalse(got["stale"])
        self.assertIsNotNone(got["generated_at"])
        self.assertEqual(payload["items"][0]["title"], "测试作品")
        self.assertEqual(meta["layer"], "mem")

    def test_disk_persist_and_reload(self):
        self.cache.put("冒险:all:12:1", self._payload("冒险作品"))
        # 新实例模拟冷启动，从磁盘恢复
        reloaded = recommend_cache.RecommendCache(self.tmp / "recommend-cache.json")
        payload, meta = reloaded.get("冒险:all:12:1")
        self.assertTrue(meta["hit"])
        self.assertEqual(meta["layer"], "disk")
        self.assertEqual(payload["items"][0]["title"], "冒险作品")
        # 磁盘格式仍是扁平 {key: payload}，旧读取逻辑兼容
        raw = json.loads((self.tmp / "recommend-cache.json").read_text(encoding="utf-8"))
        self.assertIn("冒险:all:12:1", raw)
        self.assertIsInstance(raw["冒险:all:12:1"]["items"], list)

    def test_stale_flag_after_ttl(self):
        cache = recommend_cache.RecommendCache(self.tmp / "c.json", ttl=0.05)
        cache.put("奇幻:all:12:1", self._payload())
        time.sleep(0.12)
        payload, meta = cache.get("奇幻:all:12:1")
        self.assertTrue(meta["hit"])
        self.assertTrue(meta["stale"])
        self.assertIsNotNone(payload)  # SWR：陈旧值仍先返回

    def test_lru_eviction_kept_on_disk(self):
        cache = recommend_cache.RecommendCache(self.tmp / "c.json", max_memory=2)
        cache.put("k1", self._payload("一"))
        cache.put("k2", self._payload("二"))
        cache.put("k3", self._payload("三"))
        # k1 已被内存 LRU 淘汰，但磁盘仍保留
        self.assertEqual(cache.peek("k1")["layer"], "disk")
        self.assertEqual(cache.peek("k3")["layer"], "mem")
        payload, meta = cache.get("k1")
        self.assertEqual(meta["layer"], "disk")
        self.assertEqual(payload["items"][0]["title"], "一")
        # 回读磁盘后重新升入内存
        self.assertEqual(cache.peek("k1")["layer"], "mem")

    def test_old_format_compat(self):
        # 旧版磁盘文件：payload 没有 cache_meta，读取后自动补齐且不报错
        old = {"恋爱:all:12:1": {"tag": "恋爱", "lang": "all",
                                 "items": [{"title": "旧格式作品"}]}}
        (self.tmp / "recommend-cache.json").write_text(
            json.dumps(old, ensure_ascii=False), encoding="utf-8")
        cache = recommend_cache.RecommendCache(self.tmp / "recommend-cache.json")
        payload, meta = cache.get("恋爱:all:12:1")
        self.assertTrue(meta["hit"])
        self.assertEqual(payload["items"][0]["title"], "旧格式作品")
        self.assertIsNotNone(meta["generated_at"])
        self.assertIn("cache_meta", payload)

    def test_stats_record_metadata(self):
        self.cache.put("喜剧:all:12:1", self._payload())
        self.cache.get("喜剧:all:12:1")
        self.cache.get("missing:all:12:1")
        stats = self.cache.stats()
        self.assertEqual(stats["requests"], 2)
        self.assertEqual(stats["hits_mem"], 1)
        self.assertEqual(stats["miss"], 1)
        latest = stats["entries"][-1]
        self.assertEqual(latest["key"], "missing:all:12:1")
        self.assertIn("layer", latest)

    def test_missing_key_meta(self):
        payload, meta = self.cache.get("不存在:all:12:1")
        self.assertIsNone(payload)
        self.assertFalse(meta["hit"])
        self.assertEqual(meta["layer"], "miss")


class RankResultTests(unittest.TestCase):
    def setUp(self):
        _fake_signals(
            {"src-good": {"score": 88, "tier": "high", "verified": True, "checks": 5},
             "src-weak": {"score": 55, "tier": "low", "verified": False, "checks": 1}},
            {"src-good"})

    def test_rank_metadata_and_ordering(self):
        items = [
            {"title": "普通作品", "provider": "src-weak",
             "chapters": [{"title": "第1话"}]},
            {"title": "优质作品", "provider": "src-good",
             "chapters": [{"title": "第1话"}, {"title": "第2话"}, {"title": "第3话"}]},
        ]
        ranked = discovery.rank_search_results(items, lang="zh")
        self.assertEqual(ranked[0]["rank"]["source"], "src-good")
        self.assertTrue(ranked[0]["rank"]["readable"])
        self.assertEqual(ranked[0]["rank"]["confidence"]["tier"], "high")
        self.assertEqual(ranked[0]["rank"]["completeness"]["chapters"], 3)
        self.assertEqual(ranked[0]["rank"]["lang_match"], 1)
        self.assertGreater(ranked[0]["rank"]["rank_score"],
                            ranked[1]["rank"]["rank_score"])
        self.assertTrue(ranked[0]["rank"]["reasons"])
        # 原始字段不被破坏
        self.assertIn("title", ranked[0])
        self.assertIn("chapters", ranked[0])

    def test_dedupe_identity_merge(self):
        items = [
            {"title": "狼与香辛料", "author": "支倉凍砂", "provider": "src-good",
             "aliases": ["狼辛"]},
            {"title": "《狼与香辛料》", "author": "支倉凍砂", "provider": "src-weak",
             "aliases": []},
            {"title": "孤独作品", "author": "他人", "provider": "src-weak"},
        ]
        ranked = discovery.rank_search_results(items)
        dedup = discovery.dedupe_search_results(ranked)
        self.assertEqual(len(dedup), 2)
        merged = next(row for row in dedup if row["title"].startswith("狼"))
        self.assertEqual(merged["provider"], "src-good")
        self.assertIn("狼辛", merged["aliases"])

    def test_lang_match_detection(self):
        items = [
            {"title": "ワンピース", "provider": "src-good"},
            {"title": "One Piece", "provider": "src-good"},
        ]
        ranked = discovery.rank_search_results(items, lang="ja")
        ja = next(row for row in ranked if row["title"] == "ワンピース")
        en = next(row for row in ranked if row["title"] == "One Piece")
        self.assertEqual(ja["rank"]["lang_match"], 1)
        self.assertEqual(en["rank"]["lang_match"], 0)
        # lang=all 时不做语种扣分
        ranked_all = discovery.rank_search_results(items, lang="all")
        self.assertIsNone(ranked_all[0]["rank"]["lang_match"])

    def test_explain_rank_returns_none_without_metadata(self):
        self.assertIsNone(discovery.explain_rank({"title": "裸条目"}))
        ranked = discovery.rank_search_results([{"title": "裸条目", "provider": "src-good"}])
        self.assertIsNotNone(discovery.explain_rank(ranked[0]))


class PerfWarmedSwitchTests(unittest.TestCase):
    def test_warmed_switch_under_300ms(self):
        tmp = Path(tempfile.mkdtemp(prefix="mj-rec-perf-"))
        cache = recommend_cache.RecommendCache(tmp / "recommend-cache.json")
        keys = [f"tag{i}:all:12:1" for i in range(24)]
        for index, key in enumerate(keys):
            cache.put(key, {"tag": key, "items": [{"title": f"作品{index}"}]})
        report = measure_warmed_switch(cache, keys, loops=20)
        PERF_REPORT.update(report)
        # 真实 perf_counter 实测：均值与 P95 都必须低于 300ms
        self.assertLess(report["mean_ms"], THRESHOLD_MS,
                        f"均值 {report['mean_ms']}ms 超阈值")
        self.assertLess(report["p95_ms"], THRESHOLD_MS,
                        f"P95 {report['p95_ms']}ms 超阈值")
        self.assertEqual(report["reads"], 24 * 20)


if __name__ == "__main__":
    unittest.main()
