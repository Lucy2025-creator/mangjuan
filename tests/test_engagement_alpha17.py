# -*- coding: utf-8 -*-
"""5.0.0-alpha.17 打卡 / 成就回归测试（纯离线，隔离 userdata）。

覆盖（在 alpha.16 基础上补充跨天边界与解锁反馈口径）：
- 跨天：昨日续档、中断 1 天可补签、中断 ≥2 天断签；
- 连续中断标记 `streak_broken` / 可补签口径；
- 非法日期容错；补签卡消耗并写 `makeup` 成就事件；
- 兑换：积分扣减、永久项仅一次；
- 损坏 / None / 非字典结构容错；
- 成就：本次新解锁仅返回一次、汇总形状、损坏态不崩。
"""
import json
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import achievements  # noqa: E402
import engagement  # noqa: E402
import userdata  # noqa: E402


class EngagementBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="mj-engage-a17-"))
        cls.saved_path = userdata.PATH
        userdata.PATH = cls.tmp / "userdata.json"

    @classmethod
    def tearDownClass(cls):
        userdata.PATH = cls.saved_path

    def setUp(self):
        if userdata.PATH.exists():
            userdata.PATH.unlink()
        self.today = date.today()
        self.yesterday = self.today - timedelta(days=1)
        self.two_days_ago = self.today - timedelta(days=2)
        self.three_days_ago = self.today - timedelta(days=3)
        achievements.check()

    def _write(self, data: dict):
        userdata.PATH.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    def _blank(self):
        return userdata._blank()


class CrossDayBoundaryTests(EngagementBase):
    def test_yesterday_continuates_streak(self):
        data = self._blank()
        data["engagement"] = {"streak": 4, "last": self.yesterday.isoformat(), "points": 20,
                             "total_checkins": 4, "checkins": {}}
        self._write(data)
        state = engagement.checkin()
        self.assertEqual(state["streak"], 5)
        self.assertFalse(state["streak_broken"])

    def test_two_days_ago_makeup_eligible(self):
        data = self._blank()
        data["engagement"] = {"streak": 5, "last": self.two_days_ago.isoformat(), "points": 20,
                             "total_checkins": 5, "checkins": {}}
        data["rewards"] = {"makeup": 1, "unlocked": []}
        self._write(data)
        state = engagement.status()
        self.assertTrue(state["makeup_saveable"])
        self.assertTrue(state["streak_broken"])

    def test_three_days_ago_broken_no_makeup(self):
        data = self._blank()
        data["engagement"] = {"streak": 9, "last": self.three_days_ago.isoformat(), "points": 20,
                             "total_checkins": 9, "checkins": {}}
        data["rewards"] = {"makeup": 1, "unlocked": []}
        self._write(data)
        state = engagement.checkin()
        self.assertFalse(state["makeup_used"])
        self.assertEqual(state["streak"], 1)

    def test_makeup_consumed_and_event_recorded(self):
        data = self._blank()
        data["engagement"] = {"streak": 5, "last": self.two_days_ago.isoformat(), "points": 20,
                             "total_checkins": 5, "checkins": {}}
        data["rewards"] = {"makeup": 1, "unlocked": []}
        self._write(data)
        state = engagement.checkin()
        self.assertTrue(state["makeup_used"])
        self.assertEqual(state["streak"], 6)
        self.assertEqual(state["makeup"], 0)
        loaded = userdata._load()
        self.assertEqual(loaded["achievements"]["events"].get("makeup", 0) >= 1, True)

    def test_invalid_last_date_does_not_crash(self):
        data = self._blank()
        data["engagement"] = {"streak": 3, "last": "not-a-date", "points": 10,
                             "total_checkins": 3, "checkins": {}}
        self._write(data)
        state = engagement.status()
        self.assertIsInstance(state["days_since_last"], int)
        self.assertGreaterEqual(state["days_since_last"], 0)


class RedeemAndFeedbackTests(EngagementBase):
    def test_points_deducted_on_redeem(self):
        data = self._blank()
        data["engagement"]["points"] = 50
        self._write(data)
        res = engagement.redeem("makeup")
        self.assertTrue(res["ok"])
        self.assertEqual(res["points"], 25)

    def test_permanent_redeem_twice_blocked(self):
        data = self._blank()
        data["engagement"]["points"] = 120
        self._write(data)
        first = engagement.redeem("accent-gold")
        self.assertTrue(first["ok"])
        second = engagement.redeem("accent-gold")
        self.assertFalse(second["ok"])
        self.assertEqual(second["error"], "already_unlocked")

    def test_status_carries_reward_catalog(self):
        state = engagement.status()
        self.assertIn("rewards", state)
        self.assertGreaterEqual(len(state["rewards"]), 3)
        for item in state["rewards"]:
            self.assertIn("id", item)
            self.assertIn("cost", item)


class CorruptDataResilienceTests(EngagementBase):
    def test_engagement_list_and_checkins_reset(self):
        data = self._blank()
        data["engagement"] = ["not", "a", "dict"]
        data["rewards"] = ["not-a-dict"]
        self._write(data)
        state = engagement.checkin()
        self.assertIsInstance(state["streak"], int)
        self.assertIsInstance(state["makeup"], int)
        loaded = userdata._load()
        self.assertIsInstance(loaded["engagement"], dict)
        self.assertIsInstance(loaded["engagement"].get("checkins"), dict)

    def test_rewards_none_repaired(self):
        data = self._blank()
        data["rewards"] = None
        self._write(data)
        state = engagement.status()
        self.assertEqual(state["makeup"], 0)
        self.assertEqual(state["unlocked_rewards"], [])

    def test_illegal_numeric_fields_fallback_zero(self):
        data = self._blank()
        data["engagement"] = {"streak": -5, "points": "x", "total_checkins": None,
                             "last": "", "checkins": {}}
        self._write(data)
        state = engagement.status()
        self.assertEqual(state["streak"], 0)
        self.assertEqual(state["points"], 0)
        self.assertEqual(state["total_checkins"], 0)


class AchievementFeedbackTests(EngagementBase):
    def test_new_unlocks_returned_once(self):
        data = self._blank()
        data["stats"]["pages"] = 1
        self._write(data)
        first = achievements.check()
        ids_first = {row["id"] for row in first}
        self.assertIn("pages-1", ids_first)
        second = achievements.check()
        self.assertEqual(second, [])

    def test_summary_shape(self):
        achievements.record_event("focus")
        summary = achievements.summary()
        self.assertEqual(summary["total"], len(achievements.DEFINITIONS))
        self.assertGreaterEqual(summary["count"], 1)
        self.assertIsInstance(summary["unlocked"], list)

    def test_corrupt_achievement_state_no_crash(self):
        data = self._blank()
        data["achievements"] = ["bad"]
        self._write(data)
        new = achievements.check()
        self.assertIsInstance(new, list)
        self.assertIsInstance(achievements.unlocked(), list)


if __name__ == "__main__":
    unittest.main()
