# -*- coding: utf-8 -*-
"""5.0.0-alpha.1：来源健康度 2.0 单测。

覆盖：阶段化失败记录、同阶段连续失败自动隔离、别名归一、soft 超时不计入、
冷却半开、成功恢复、手动恢复、reset 清空，以及旧版 API 兼容。
所有用例使用隔离的临时数据文件，不读写真实 source-health.json。
"""
import shutil
import unittest
from pathlib import Path

import source_health


class HealthAlpha1Tests(unittest.TestCase):
    def setUp(self):
        self.base = Path(__file__).resolve().parent.parent / ".test-tmp" / "health-alpha1"
        if self.base.exists():
            shutil.rmtree(self.base)
        self.base.mkdir(parents=True)
        self.saved_file = source_health.FILE
        self.saved_data = dict(source_health.DATA)
        source_health.FILE = self.base / "source-health.json"
        source_health.DATA.clear()

    def tearDown(self):
        source_health.FILE = self.saved_file
        source_health.DATA.clear()
        source_health.DATA.update(self.saved_data)
        shutil.rmtree(self.base, ignore_errors=True)

    def test_record_success_clears_streak(self):
        source_health.record("s1", False, 100, "boom")
        source_health.record("s1", False, 120, "boom")
        self.assertEqual(source_health.snapshot("s1")["fail_streak"], 2)
        source_health.record("s1", True, 90)
        snap = source_health.snapshot("s1")
        self.assertEqual(snap["fail_streak"], 0)
        self.assertEqual(snap["state"], "ok")
        self.assertFalse(snap["quarantined"])

    def test_same_stage_failure_quarantines(self):
        source_health.record("s2", False, 100, "目录打不开", stage="directory")
        self.assertFalse(source_health.is_quarantined("s2"))
        source_health.record("s2", False, 110, "目录打不开", stage="directory")
        snap = source_health.snapshot("s2")
        self.assertTrue(snap["quarantined"])
        self.assertEqual(snap["state"], "quarantined")
        self.assertEqual(snap["stage"], "directory")
        self.assertEqual(snap["stage_fail_streak"], 2)
        self.assertTrue(source_health.is_down("s2"))
        self.assertTrue(source_health.is_quarantined("s2"))

    def test_different_stage_resets_stage_streak(self):
        source_health.record("s3", False, 100, "章节失败", stage="chapter")
        source_health.record("s3", False, 110, "目录失败", stage="directory")
        snap = source_health.snapshot("s3")
        self.assertEqual(snap["stage"], "directory")
        self.assertEqual(snap["stage_fail_streak"], 1)
        self.assertFalse(snap["quarantined"])

    def test_soft_failure_keeps_streak_and_skips_quarantine(self):
        for _ in range(3):
            source_health.record("s4", False, 30000, "本轮搜索超时未返回", soft=True)
        snap = source_health.snapshot("s4")
        self.assertEqual(snap["fail_streak"], 0)
        self.assertEqual(snap["stage_fail_streak"], 0)
        self.assertFalse(snap["quarantined"])
        self.assertFalse(source_health.is_down("s4"))

    def test_cooldown_expiry_half_open_then_success_releases(self):
        source_health.quarantine("s5", "chapter", "章节连续失败", cooldown=0)
        # cooldown=0 → cooldown_until=now，视为半开：可被重新尝试。
        self.assertFalse(source_health.is_quarantined("s5"))
        snap = source_health.snapshot("s5")
        self.assertEqual(snap["state"], "half_open")
        source_health.record("s5", True, 80)
        snap = source_health.snapshot("s5")
        self.assertFalse(snap["quarantined"])
        self.assertEqual(snap["fail_streak"], 0)
        self.assertEqual(snap["stage"], "")

    def test_manual_release_clears_quarantine(self):
        source_health.quarantine("s6", "image", "首图打不开")
        self.assertTrue(source_health.is_quarantined("s6"))
        self.assertTrue(source_health.release("s6"))
        snap = source_health.snapshot("s6")
        self.assertFalse(snap["quarantined"])
        self.assertEqual(snap["fail_streak"], 0)
        self.assertEqual(snap["stage_fail_streak"], 0)

    def test_reset_clears_all_health_signals(self):
        source_health.record("s7", False, 100, "目录失败", stage="directory")
        source_health.record("s7", False, 110, "目录失败", stage="directory")
        self.assertTrue(source_health.is_quarantined("s7"))
        count = source_health.reset(["s7"])
        self.assertEqual(count, 1)
        snap = source_health.snapshot("s7")
        self.assertFalse(snap["quarantined"])
        self.assertEqual(snap["fail_streak"], 0)
        self.assertEqual(snap["stage"], "")

    def test_second_failure_after_cooldown_requarantines(self):
        source_health.quarantine("s8", "search", "搜索失败", cooldown=0)
        # 半开后再次失败：重新计入隔离。
        source_health.record("s8", False, 120, "搜索失败", stage="search")
        snap = source_health.snapshot("s8")
        self.assertTrue(snap["quarantined"])
        self.assertEqual(snap["stage_fail_streak"], 1)

    def test_stage_normalization_and_labels(self):
        self.assertEqual(source_health.normalize_stage("contents"), "directory")
        self.assertEqual(source_health.normalize_stage("目录"), "")
        self.assertEqual(source_health.stage_label("image"), "图片")
        self.assertEqual(source_health.stage_label("ad"), "广告")
        self.assertEqual(source_health.stage_label(""), "")

    def test_record_stage_wrapper(self):
        source_health.record_stage("s9", "chapter", False, 100, "章节失败")
        snap = source_health.snapshot("s9")
        self.assertEqual(snap["stage"], "chapter")
        self.assertEqual(snap["stage_fail_streak"], 1)

    def test_quarantine_keeps_stage_and_reason(self):
        source_health.quarantine("s10", "directory", "连续 2 轮目录失败")
        row = source_health.DATA["s10"]
        self.assertEqual(row["stage"], "directory")
        self.assertIn("目录", row["last_error"])
        self.assertTrue(row["quarantined"])

    def test_legacy_api_compat_and_adjust_bounds(self):
        # record_many 批量成功/失败路径保持兼容。
        source_health.record_many(["s11", "s12"], False, 100, "fail")
        source_health.record_many(["s11"], True, 80)
        for source in ("s11", "s12"):
            snap = source_health.snapshot(source)
            for key in ("samples", "success_rate", "fail_streak", "last_ms",
                        "last_error", "state"):
                self.assertIn(key, snap)
        score = source_health.adjust("s12", 80)
        self.assertIsInstance(score, int)
        self.assertGreaterEqual(score, 52)
        self.assertLessEqual(score, 97)
        # 旧版 reset 无参清空全部。
        self.assertGreater(source_health.reset(), 0)


if __name__ == "__main__":
    unittest.main()
