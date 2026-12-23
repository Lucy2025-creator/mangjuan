# -*- coding: utf-8 -*-
"""5.0.0-alpha.9 后端路线图：读完断点清理路由、推荐缓存自动失效、显存感知推荐。

离线、稳定、不访问网络；不启动真实服务。服务端接线用源码静态断言锁定，
缓存失效与显存推荐用模块级单元测试覆盖。
"""
from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import recommend_cache
import translation
import translation_policy
import userdata

ROOT = Path(__file__).resolve().parent.parent
SERVER = (ROOT / "server.py").read_text(encoding="utf-8")


class CheckpointClearTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="mj-a9-cp-"))
        self._saved = (userdata.PATH,)
        userdata.PATH = self.root / "userdata.json"

    def tearDown(self):
        (userdata.PATH,) = self._saved
        shutil.rmtree(self.root, ignore_errors=True)

    def test_clear_finished_returns_cleared_and_remaining(self):
        userdata.record_text_checkpoint("demo", "https://x/1", 9, 9)
        userdata.record_text_checkpoint("demo", "https://x/2", 2, 9)
        result = userdata.clear_finished_checkpoints()
        self.assertTrue(result["ok"])
        self.assertEqual(result["cleared"], 1)
        self.assertEqual(result["remaining"], 1)
        self.assertIsNone(userdata.read_text_checkpoint("demo", "https://x/1"))
        self.assertIsNotNone(userdata.read_text_checkpoint("demo", "https://x/2"))

    def test_clear_empty_is_idempotent(self):
        first = userdata.clear_finished_checkpoints()
        second = userdata.clear_finished_checkpoints()
        self.assertEqual(first["cleared"], 0)
        self.assertEqual(second["cleared"], 0)
        self.assertEqual(second["remaining"], 0)

    def test_server_route_registered_and_wired(self):
        self.assertIn('"/api/offline/checkpoints/clear-finished"', SERVER)
        self.assertIn("userdata.clear_finished_checkpoints()", SERVER)
        # 清理路由走离线动作分发，复用既有 reader2 状态回包结构。
        self.assertIn("/api/offline/checkpoints/clear-finished", SERVER)


class RecommendCacheInvalidationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="mj-a9-rec-"))
        self.cache = recommend_cache.RecommendCache(self.tmp / "c.json", max_memory=100, max_disk=100)

    def test_precise_source_invalidates_only_matching_entries(self):
        self.cache.put("k-source-a", {"tag": "t", "items": [{"title": "A"}]},
                       sources=["source-a"])
        self.cache.put("k-source-b", {"tag": "t", "items": [{"title": "B"}]},
                       sources=["source-b"])
        before_a, _ = self.cache.get("k-source-a")
        before_b, _ = self.cache.get("k-source-b")
        self.assertIsNotNone(before_a)
        self.assertIsNotNone(before_b)
        removed = self.cache.invalidate_source("source-a")
        self.assertEqual(removed, 1)
        after_a, _ = self.cache.get("k-source-a")
        after_b, _ = self.cache.get("k-source-b")
        self.assertIsNone(after_a)
        self.assertIsNotNone(after_b)

    def test_full_invalidate_clears_memory_and_disk_and_stamps(self):
        self.cache.put("k1", {"tag": "t", "items": [{"title": "一"}]}, sources=["x"])
        self.cache.put("k2", {"tag": "t", "items": [{"title": "二"}]}, sources=["y"])
        stamp_before = self.cache.stats()["source_stamp"]
        removed = self.cache.invalidate_all()
        self.assertEqual(removed, 2)
        self.assertEqual(self.cache.size(), 0)
        self.assertIsNone(self.cache.peek("k1"))
        reloaded = recommend_cache.RecommendCache(self.tmp / "c.json")
        self.assertGreater(reloaded.stats()["source_stamp"], stamp_before)

    def test_server_hooks_invalidate_after_source_changes(self):
        # 来源偏好 / 来源包导入 / 启停 / 删除 / 数据包导入 / 账号同步 都接到失效助手。
        for marker in (
            "invalidate_recommend(all_sources=True)",
            "invalidate_recommend(key)",
        ):
            self.assertIn(marker, SERVER)
        # 偏好列表、来源包导入、来源包删除、数据包导入四个整体变更点。
        for route in ('"/api/sources/preferred"', '"/api/source-packs/import"',
                      '"/api/source-packs/delete"', '"/api/storage/import"'):
            self.assertIn(route, SERVER)
        # 助手本身防御性：异常不阻断主流程。
        helper = SERVER[SERVER.index("def invalidate_recommend"):SERVER.index("class Handler")]
        self.assertIn("except Exception", helper)

    def test_invalidate_helper_swallows_cache_failure(self):
        class BoomCache:
            def invalidate_all(self):
                raise RuntimeError("disk gone")

            def invalidate_source(self, _id):
                raise RuntimeError("disk gone")

        import server  # noqa: PLC0415

        with mock.patch.object(server.discovery, "_RECOMMEND_CACHE", BoomCache()):
            # 不应抛出；两类作用域都走防御分支。
            server.invalidate_recommend(all_sources=True)
            server.invalidate_recommend("source-a")


class VramRecommendationTests(unittest.TestCase):
    def test_free_vram_mb_parses_nvidia_smi_output(self):
        fake = mock.Mock(return_value=mock.Mock(returncode=0, stdout="8192\n4096\n"))
        with mock.patch.object(translation.shutil, "which", return_value="nvidia-smi"), \
             mock.patch.object(translation.subprocess, "run", fake):
            self.assertEqual(translation.free_vram_mb(), 12288)

    def test_free_vram_mb_returns_none_on_failure(self):
        bad = mock.Mock(return_value=mock.Mock(returncode=1, stdout="", stderr="no nvidia-smi"))
        with mock.patch.object(translation.shutil, "which", return_value="nvidia-smi"), \
             mock.patch.object(translation.subprocess, "run", bad):
            self.assertIsNone(translation.free_vram_mb())
        missing = mock.Mock(side_effect=OSError("nvidia-smi not found"))
        with mock.patch.object(translation.shutil, "which", return_value=None), \
             mock.patch.object(translation.subprocess, "run", missing):
            self.assertIsNone(translation.free_vram_mb())

    def test_free_vram_mb_garbage_output_is_none(self):
        garbage = mock.Mock(return_value=mock.Mock(returncode=0, stdout="n/a\nabc\n"))
        with mock.patch.object(translation.shutil, "which", return_value="nvidia-smi"), \
             mock.patch.object(translation.subprocess, "run", garbage):
            self.assertIsNone(translation.free_vram_mb())

    def test_recommendation_quality_prefers_eight_b_over_seven_b(self):
        rec = translation_policy.recommendation(
            {"qwen3-vl:8b", "qwen2.5vl:7b"}, "quality", vram_free_mb=9000)
        self.assertEqual(rec["recommended"], "qwen3-vl:8b")
        self.assertFalse(rec["fallback"])

    def test_recommendation_low_vram_falls_back_to_light_installed(self):
        rec = translation_policy.recommendation(
            {"qwen2.5vl:7b"}, "quality", vram_free_mb=4096)
        self.assertEqual(rec["recommended"], "qwen2.5vl:7b")
        self.assertTrue(rec["fallback"])

    def test_recommendation_empty_install_returns_default_with_fallback(self):
        rec = translation_policy.recommendation(set(), "auto")
        self.assertEqual(rec["recommended"], translation_policy.DEFAULT_OLLAMA_MODEL)
        self.assertTrue(rec["fallback"])

    def test_recommendation_unknown_preference_treated_as_auto(self):
        rec = translation_policy.recommendation(
            {"qwen3-vl:4b-instruct", "qwen3-vl:8b"}, "turbo")
        self.assertEqual(rec["preference"], "auto")
        self.assertEqual(rec["recommended"], "qwen3-vl:4b-instruct")

    def test_recommend_state_echoes_vram_and_installed(self):
        state = translation.recommend_state(
            installed={"qwen3-vl:4b"}, preference="speed", vram_free_mb=16000)
        self.assertEqual(state["vram_free_mb"], 16000)
        self.assertEqual(state["installed"], ["qwen3-vl:4b"])
        self.assertEqual(state["recommendation"]["recommended"], "qwen3-vl:4b")

    def test_vision_carries_vram_and_recommendation(self):
        with mock.patch.object(translation, "installed_ollama_models",
                               return_value={"qwen3-vl:4b"}), \
             mock.patch.object(translation, "_provider", return_value="ollama"), \
             mock.patch.object(translation, "free_vram_mb", return_value=8192):
            catalog = translation.vision_model_catalog()
        self.assertEqual(catalog["vram_free_mb"], 8192)
        self.assertIn("recommended", catalog["recommendation"])
        self.assertIn("qwen3-vl:4b", catalog["installed"])

    def test_server_recommendation_route_registered(self):
        self.assertIn('"/api/translate/recommendation"', SERVER)
        self.assertIn("t.recommend_state(", SERVER)


if __name__ == "__main__":
    unittest.main()
