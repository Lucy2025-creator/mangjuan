# -*- coding: utf-8 -*-
"""5.0.0-alpha.16 打卡 / 成就回归测试（纯离线，隔离 userdata）。

覆盖：
- 连续天数：首日 +1、次日续档、中断后重置；
- 补签卡：中断 1 天且持卡时自动续档、消耗一张；
- 重复打卡幂等；
- 奖励兑换：积分不足 / 永久项重复解锁 / 未知项；
- 损坏 / None / 非法数据容错；
- 跨天边界（按本地日历日）；
- 成就：事件计数、阈值解锁、损坏状态容错、汇总形状。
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
        cls.tmp = Path(tempfile.mkdtemp(prefix="mj-engage-a16-"))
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
        achievements.check()  # 清掉模块内残留解锁态（隔离 PATH 后本身为空）

    # 辅助：直接写一份个人数据。
    def _write(self, data: dict):
        userdata.PATH.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    def _blank(self):
        return userdata._blank()


class CheckinStreakTests(EngagementBase):
    def test_first_checkin_streak_one(self):
        state = engagement.checkin()
        self.assertFalse(state["already"])
        self.assertEqual(state["streak"], 1)
        self.assertEqual(state["total_checkins"], 1)
        self.assertGreaterEqual(state["points"], 3)

    def test_consecutive_checkin_extends_streak(self):
        data = self._blank()
        data["engagement"] = {"streak": 1, "last": self.yesterday.isoformat(), "points": 10,
                             "total_checkins": 1, "checkins": {}}
        self._write(data)
        state = engagement.checkin()
        self.assertEqual(state["streak"], 2)
        self.assertEqual(state["total_checkins"], 2)

    def test_broken_streak_resets_to_one(self):
        data = self._blank()
        data["engagement"] = {"streak": 12, "last": self.three_days_ago.isoformat(), "points": 100,
                             "total_checkins": 12, "checkins": {}}
        self._write(data)
        state = engagement.checkin()
        self.assertEqual(state["streak"], 1)
        self.assertEqual(state["total_checkins"], 13)

    def test_duplicate_checkin_idempotent(self):
        engagement.checkin()
        state = engagement.checkin()
        self.assertTrue(state["already"])
        self.assertEqual(state["streak"], 1)

    def test_makeup_card_consumed_to_continue_streak(self):
        data = self._blank()
        data["engagement"] = {"streak": 5, "last": self.two_days_ago.isoformat(), "points": 20,
                             "total_checkins": 5, "checkins": {}}
        data["rewards"] = {"makeup": 1, "unlocked": []}
        self._write(data)
        state = engagement.checkin()
        self.assertTrue(state["makeup_used"])
        # 补签把 last 抬到昨天 → 连续天数续上 6。
        self.assertEqual(state["streak"], 6)
        self.assertEqual(state["makeup"], 0)

    def test_no_makeup_card_broken_streak(self):
        data = self._blank()
        data["engagement"] = {"streak": 5, "last": self.two_days_ago.isoformat(), "points": 20,
                             "total_checkins": 5, "checkins": {}}
        data["rewards"] = {"makeup": 0, "unlocked": []}
        self._write(data)
        state = engagement.checkin()
        self.assertFalse(state["makeup_used"])
        self.assertEqual(state["streak"], 1)

    def test_today_boundary_state(self):
        data = self._blank()
        data["engagement"] = {"streak": 3, "last": self.today.isoformat(), "points": 30,
                             "total_checkins": 3, "checkins": {}}
        self._write(data)
        state = engagement.status()
        self.assertTrue(state["checked"])
        self.assertFalse(state["streak_broken"])
        self.assertEqual(state["streak"], 3)


class RedeemTests(EngagementBase):
    def test_redeem_insufficient_points(self):
        data = self._blank()
        data["engagement"]["points"] = 0
        self._write(data)
        res = engagement.redeem("makeup")
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"], "not_enough_points")

    def test_redeem_consumable_repeatable(self):
        data = self._blank()
        data["engagement"]["points"] = 50
        self._write(data)
        res = engagement.redeem("makeup")
        self.assertTrue(res["ok"])
        self.assertEqual(res["redeemed"], "makeup")
        self.assertEqual(res["makeup"], 1)
        # 再换一张：补签卡可重复购买。
        res2 = engagement.redeem("makeup")
        self.assertTrue(res2["ok"])
        self.assertEqual(res2["makeup"], 2)

    def test_redeem_permanent_once(self):
        data = self._blank()
        data["engagement"]["points"] = 60
        self._write(data)
        res = engagement.redeem("accent-gold")
        self.assertTrue(res["ok"])
        self.assertIn("accent-gold", res["unlocked_rewards"])
        res2 = engagement.redeem("accent-gold")
        self.assertFalse(res2["ok"])
        self.assertEqual(res2["error"], "already_unlocked")

    def test_redeem_unknown_item(self):
        res = engagement.redeem("no-such-reward")
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"], "unknown_reward")


class CorruptDataTests(EngagementBase):
    def test_corrupt_engagement_and_rewards_no_crash(self):
        data = self._blank()
        data["engagement"] = None
        data["rewards"] = "not-a-dict"
        data["achievements"] = "bad"
        self._write(data)
        # 状态读取 / 打卡 / 兑换都不应抛错。
        state = engagement.status()
        self.assertIsInstance(state["streak"], int)
        self.assertIsInstance(state["points"], int)
        state2 = engagement.checkin()
        self.assertIn(state2["streak"], (1,))
        res = engagement.redeem("makeup")
        self.assertIn(res["ok"], (True, False))

    def test_illegal_numeric_fields_fallback(self):
        data = self._blank()
        data["engagement"] = {"streak": "abc", "points": None, "total_checkins": "x",
                             "last": "", "checkins": None}
        data["rewards"] = {"makeup": None, "unlocked": "x"}
        self._write(data)
        state = engagement.status()
        self.assertEqual(state["streak"], 0)
        self.assertEqual(state["points"], 0)
        self.assertEqual(state["total_checkins"], 0)
        self.assertEqual(state["makeup"], 0)


class AchievementsTests(EngagementBase):
    def test_event_counter_recorded(self):
        achievements.record_event("focus")
        achievements.record_event("focus")
        data = userdata._load()
        self.assertEqual(data["achievements"]["events"]["focus"], 2)

    def test_threshold_unlock(self):
        data = self._blank()
        data["stats"]["pages"] = 1
        self._write(data)
        new = achievements.check()
        ids = {row["id"] for row in new}
        self.assertIn("pages-1", ids)
        summary = achievements.summary()
        self.assertEqual(summary["total"], len(achievements.DEFINITIONS))
        self.assertGreaterEqual(summary["count"], 1)

    def test_corrupt_achievement_state_no_crash(self):
        data = self._blank()
        data["achievements"] = "bad"
        self._write(data)
        new = achievements.check()
        self.assertIsInstance(new, list)
        self.assertIsInstance(achievements.unlocked(), list)

    def test_unlocked_not_dict_reset(self):
        data = self._blank()
        data["achievements"] = {"unlocked": None, "events": None}
        self._write(data)
        achievements.check()
        loaded = userdata._load()
        self.assertIsInstance(loaded["achievements"]["unlocked"], dict)
        self.assertIsInstance(loaded["achievements"]["events"], dict)

    def test_definitions_shape(self):
        self.assertEqual(len(achievements.DEFINITIONS), 100)
        for spec in achievements.DEFINITIONS:
            self.assertIn("id", spec)
            self.assertIn("name", spec)
            self.assertIn("test", spec)


if __name__ == "__main__":
    unittest.main()
