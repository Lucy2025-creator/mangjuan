# -*- coding: utf-8 -*-
"""5.0.0-alpha.15 阅读器/外观/打卡成就离线回归测试。

覆盖：
- 打卡连续天数：当日重复打卡幂等、跨天续签、断签重置、补签续卡、旧/损坏数据容错；
- 时钟/日期异常：未来日期、非法日期字符串、None/空串字段不抛错；
- 成就：损坏（unlocked/events 为 None）/旧数据不崩，API 签名与 100 项定义保留；
- 阅读器静态契约：显示模式模拟口径、reduced-motion、把手命中、持久化键、译文面板窄屏；
- 根目录 ↔ webroot 镜像一致性（owned 前端文件）。

不启动服务、不占用 8765/8000/8080、不读写真实 userdata（临时目录隔离）。
"""
import hashlib
import json
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

import userdata

ROOT = Path(__file__).resolve().parent.parent
TESTS = ROOT / "tests"
TEST_TMP = ROOT / ".test-tmp"
WEBROOT = ROOT / "mobile" / "pyapp" / "app" / "src" / "main" / "assets" / "webroot"

OWNED_FRONTEND = ["reader.js", "reader.css", "reader.html",
                  "appearance.js", "appearance.css", "engagement.js"]


def _read(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


class EngagementStreakAlpha15(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="mj-a15-eng-", dir=TEST_TMP))
        self._orig_path = userdata.PATH
        userdata.PATH = self.tmp / "userdata.json"
        with userdata.LOCK:
            userdata._save(userdata._blank())

    def tearDown(self):
        userdata.PATH = self._orig_path
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _save(self, data):
        with userdata.LOCK:
            userdata._save(data)

    def test_fresh_checkin_idempotent(self):
        import engagement
        first = engagement.checkin()
        self.assertFalse(first["already"])
        self.assertEqual(first["streak"], 1)
        total_after_first = first["total_checkins"]
        self.assertEqual(total_after_first, 1)
        points_after_first = first["points"]
        second = engagement.checkin()
        self.assertTrue(second["already"])
        self.assertEqual(second["total_checkins"], total_after_first)
        self.assertEqual(second["points"], points_after_first)

    def test_consecutive_day_continues_streak(self):
        import engagement
        yesterday = time.strftime("%Y-%m-%d", time.localtime(time.time() - 86400))
        data = userdata._blank()
        data["engagement"] = {"last": yesterday, "streak": 5, "points": 12,
                              "total_checkins": 5, "checkins": {}}
        self._save(data)
        result = engagement.checkin()
        self.assertFalse(result["already"])
        self.assertEqual(result["streak"], 6)

    def test_broken_streak_resets_to_one(self):
        import engagement
        three = time.strftime("%Y-%m-%d", time.localtime(time.time() - 3 * 86400))
        data = userdata._blank()
        data["engagement"] = {"last": three, "streak": 5, "points": 12,
                              "total_checkins": 5, "checkins": {}}
        self._save(data)
        result = engagement.checkin()
        self.assertFalse(result["already"])
        self.assertEqual(result["streak"], 1)

    def test_makeup_card_consumed_and_keeps_streak(self):
        import engagement
        two = time.strftime("%Y-%m-%d", time.localtime(time.time() - 2 * 86400))
        data = userdata._blank()
        data["engagement"] = {"last": two, "streak": 5, "points": 12,
                              "total_checkins": 5, "checkins": {}}
        data["rewards"] = {"makeup": 1, "unlocked": []}
        self._save(data)
        result = engagement.checkin()
        self.assertTrue(result["makeup_used"])
        self.assertEqual(result["streak"], 6)
        with userdata.LOCK:
            saved = userdata._load()
        self.assertEqual(saved["rewards"]["makeup"], 0)

    def test_legacy_and_corrupt_fields_do_not_crash(self):
        import engagement
        data = userdata._blank()
        data["engagement"] = {"last": "not-a-date", "streak": "x", "points": None,
                               "total_checkins": "bad", "checkins": None}
        data["rewards"] = None
        state = engagement._state(data)
        self.assertEqual(state["streak"], 0)
        self.assertEqual(state["points"], 0)
        self.assertEqual(state["makeup"], 0)
        self.assertEqual(state["total_checkins"], 0)

    def test_future_dated_and_invalid_date_do_not_crash(self):
        import engagement
        data = userdata._blank()
        data["engagement"] = {"last": "2999-01-01", "streak": 5}
        state = engagement._state(data)
        self.assertTrue(state["streak_broken"])
        self.assertIsInstance(state["days_since_last"], int)
        bad = userdata._blank()
        bad["engagement"] = {"last": "!!", "streak": 1}
        state2 = engagement._state(bad)
        self.assertEqual(state2["days_since_last"], 99)

    def test_missing_engagement_dict_and_rewards_none(self):
        import engagement
        data = userdata._blank()
        del data["engagement"]
        data["rewards"] = None
        state = engagement._state(data)
        self.assertEqual(state["streak"], 0)
        self.assertEqual(state["makeup"], 0)

    def test_redeem_missing_engagement_does_not_raise(self):
        import engagement
        data = userdata._blank()
        del data["engagement"]
        data["rewards"] = None
        self._save(data)
        result = engagement.redeem("makeup")
        self.assertFalse(result["ok"])


class AchievementsCorruptAlpha15(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="mj-a15-ach-", dir=TEST_TMP))
        self._orig_path = userdata.PATH
        userdata.PATH = self.tmp / "userdata.json"
        with userdata.LOCK:
            userdata._save(userdata._blank())

    def tearDown(self):
        userdata.PATH = self._orig_path
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_definitions_and_api_preserved(self):
        import achievements
        self.assertEqual(len(achievements.DEFINITIONS), 100)
        for spec in achievements.DEFINITIONS:
            self.assertIn("id", spec)
            self.assertIn("name", spec)
            self.assertIn("desc", spec)
            self.assertIn("test", spec)
        self.assertTrue(hasattr(achievements, "check"))
        self.assertTrue(hasattr(achievements, "record_event"))
        self.assertTrue(hasattr(achievements, "summary"))

    def test_corrupt_unlocked_and_events_none_do_not_crash(self):
        import achievements
        data = userdata._blank()
        data["achievements"] = {"unlocked": None, "events": None}
        with userdata.LOCK:
            userdata._save(data)
        new = achievements.check()
        self.assertIsInstance(new, list)
        summary = achievements.summary()
        self.assertEqual(summary["total"], 100)
        # 事件计数落在被重置的空字典上，不抛 AttributeError
        recorded = achievements.record_event("theme")
        self.assertIsInstance(recorded, list)

    def test_legacy_data_check_does_not_raise(self):
        import achievements
        data = userdata._blank()
        data["achievements"] = {}
        with userdata.LOCK:
            userdata._save(data)
        new = achievements.check()
        self.assertIsInstance(new, list)
        self.assertEqual(achievements.summary()["count"], len(new))


class ReaderStaticContractsAlpha15(unittest.TestCase):
    def test_reader_html_and_css_contracts(self):
        html = _read("reader.html")
        css = _read("reader.css")
        js = _read("reader.js")
        self.assertIn('id="display-mode"', html)
        self.assertIn("非硬件 HDR", html)
        self.assertIn('data-display-mode="vivid"', css)
        # vivid 仅 CSS 模拟，不出现硬件 HDR/杜比视界承诺
        self.assertNotIn("杜比视界", css)
        self.assertRegex(css, r"@media\s*\(prefers-reduced-motion:\s*reduce\)")
        self.assertRegex(css, r"\.translation-grip\s*\{[^}]*min-height:\s*3[2-9]px")
        self.assertIn("setPointerCapture", js)
        self.assertIn("translation-panel-height", js)
        self.assertIn("translation-collapsed", js)
        # alpha.14 已有不变量保留
        self.assertIn("classifyPageGesture", js)
        self.assertIn("normalizeDisplayMode", js)
        self.assertIn("mjPageIn", css)

    def test_appearance_corrupt_json_fallback(self):
        app = _read("appearance.js")
        self.assertIn("JSON.parse", app)
        self.assertIn("catch", app)

    def test_checkin_status_node_rendered(self):
        eng_js = _read("engagement.js")
        self.assertIn("checkin-status", eng_js)

    def test_webroot_mirror_owned_frontend(self):
        for name in OWNED_FRONTEND:
            root_hash = hashlib.sha256((ROOT / name).read_bytes()).hexdigest()
            mirror_hash = hashlib.sha256((WEBROOT / name).read_bytes()).hexdigest()
            self.assertEqual(root_hash, mirror_hash, f"{name} 根目录与 webroot 镜像不一致")

    def test_node_harness_passes(self):
        proc = subprocess.run(["node", str(TESTS / "reader_alpha15_layout.js")],
                              capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        evidence = json.loads(proc.stdout)
        self.assertEqual(evidence["alpha15"], "ok")
        for width, report in evidence["narrowLayout"].items():
            self.assertEqual(report["oob"], 0, f"width {width} 译文框越界")
            self.assertEqual(report["highIoU"], 0, f"width {width} 译文框高重叠")


if __name__ == "__main__":
    unittest.main()
