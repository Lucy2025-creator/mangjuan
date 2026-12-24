# -*- coding: utf-8 -*-
"""5.0.0-alpha.14 阅读器/外观/成就体验补强离线测试。

覆盖：
- reader_alpha14_gesture.js 节点 harness：手势纯判定矩阵、显示模式归一化、合成层入场、把手不变量；
- engagement.py：连续天数状态/中断/补签可续/下一档里程碑，旧数据兼容与非法值回退；
- reader.html/js/css 静态契约：显示模式控件、vivid 模拟滤镜、入场动画、把手 32px 命中与拖高持久化；
- 禁区文件（app.js/style.css/settings.*/discovery/server/translation/Android Java）无 alpha14 标记。

不启动服务、不构建 APK、不读写真实 userdata（临时目录隔离）。
"""
import json
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

import userdata

ROOT = Path(__file__).resolve().parent.parent
TESTS = ROOT / "tests"
TEST_TMP = ROOT / ".test-tmp"


def _read(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


class ReaderGestureHarnessAlpha14(unittest.TestCase):
    def test_harness_passes(self):
        proc = subprocess.run(["node", str(TESTS / "reader_alpha14_gesture.js")],
                              capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        for marker in ("alpha14", "gestureMatrix", "displayModeNormalize",
                       "compositedReveal", "gripInvariant"):
            self.assertIn(marker, proc.stdout)
        evidence = json.loads(proc.stdout)
        self.assertEqual(evidence["benchmark"]["legacyInline"]["reads"], 20000)
        self.assertEqual(evidence["benchmark"]["newClassify"]["reads"], 20000)

    def test_reader_static_contracts(self):
        js = _read("reader.js")
        css = _read("reader.css")
        html = _read("reader.html")
        self.assertIn('id="display-mode"', html)
        self.assertIn("display-mode", js)
        self.assertIn("normalizeDisplayMode", js)
        self.assertIn("data-display-mode=\"vivid\"", css)
        self.assertIn("mjPageIn", css)
        self.assertRegex(css, r"will-change:\s*opacity,\s*transform")
        # 把手 M9 不变量保留
        self.assertRegex(css, r"\.translation-grip\s*\{[^}]*touch-action:\s*none")
        self.assertRegex(css, r"\.translation-grip\s*\{[^}]*min-height:\s*3[2-9]px")
        self.assertIn("setPointerCapture", js)
        self.assertIn("translation-panel-height", js)
        # 旧持久化键未改名
        self.assertIn("reader-theme", js)
        self.assertIn("eye-care", js)

    def test_forbidden_files_have_no_alpha14_marker(self):
        forbidden = ["app.js", "style.css", "discovery.py", "server.py",
                     "translation.py", "translation_policy.py", "translation_glossary.py",
                     "mtu_bridge.py", "MainActivity.java", "sources-extra.json"]
        for name in forbidden:
            path = ROOT / name
            if path.exists():
                self.assertNotIn("alpha14", path.read_text(encoding="utf-8"),
                                 f"{name} 不应被 alpha.14 补丁改动")


class EngagementStreakAlpha14(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="mj-a14-eng-", dir=TEST_TMP))
        self._orig_path = userdata.PATH
        userdata.PATH = self.tmp / "userdata.json"
        # 新鲜空白数据
        with userdata.LOCK:
            userdata._save(userdata._blank())

    def tearDown(self):
        userdata.PATH = self._orig_path
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _state(self, data):
        import engagement
        return engagement._state(data)

    def test_fresh_state_defaults(self):
        data = userdata._blank()
        state = self._state(data)
        self.assertFalse(state["checked"])
        self.assertFalse(state["streak_broken"])
        self.assertEqual(state["streak"], 0)
        self.assertEqual(state["next_streak_target"], 3)
        self.assertEqual(state["streak_to_target"], 3)
        self.assertEqual(state["streak_progress"], 0)
        self.assertFalse(state["makeup_saveable"])

    def test_yesterday_streak_not_broken(self):
        data = userdata._blank()
        yesterday = time.strftime("%Y-%m-%d", time.localtime(time.time() - 86400))
        data["engagement"] = {"last": yesterday, "streak": 5, "points": 12,
                              "total_checkins": 5, "checkins": {}}
        state = self._state(data)
        self.assertFalse(state["streak_broken"])
        self.assertEqual(state["next_streak_target"], 7)
        self.assertEqual(state["streak_to_target"], 2)
        self.assertFalse(state["makeup_saveable"])

    def test_gap_two_days_makeup_saveable(self):
        data = userdata._blank()
        two_days = time.strftime("%Y-%m-%d", time.localtime(time.time() - 2 * 86400))
        data["engagement"] = {"last": two_days, "streak": 5, "points": 12,
                              "total_checkins": 5, "checkins": {}}
        data["rewards"] = {"makeup": 2, "unlocked": []}
        state = self._state(data)
        self.assertTrue(state["streak_broken"])
        self.assertTrue(state["makeup_saveable"])

    def test_gap_three_days_not_saveable(self):
        data = userdata._blank()
        three = time.strftime("%Y-%m-%d", time.localtime(time.time() - 3 * 86400))
        data["engagement"] = {"last": three, "streak": 5, "points": 12,
                              "total_checkins": 5, "checkins": {}}
        data["rewards"] = {"makeup": 2, "unlocked": []}
        state = self._state(data)
        self.assertTrue(state["streak_broken"])
        self.assertFalse(state["makeup_saveable"])

    def test_legacy_data_missing_new_fields_does_not_crash(self):
        # 旧版落盘：engagement 只有老字段，rewards 缺 makeup 也可回退。
        legacy = {"progress": {}, "favorites": [], "history": [], "bookmarks": [],
                  "text_checkpoints": {}, "stats": {"daily": {}, "pages": 1, "seconds": 60},
                  "engagement": {"last": "", "streak": 0, "points": 0, "total_checkins": 0}}
        state = self._state(legacy)
        self.assertFalse(state["streak_broken"])
        self.assertIn("next_streak_target", state)
        self.assertIn("streak_progress", state)

    def test_checkin_consumes_makeup_and_keeps_streak(self):
        import engagement
        two_days = time.strftime("%Y-%m-%d", time.localtime(time.time() - 2 * 86400))
        with userdata.LOCK:
            data = userdata._load()
            data["engagement"] = {"last": two_days, "streak": 5, "points": 12,
                                  "total_checkins": 5, "checkins": {}}
            data["rewards"] = {"makeup": 1, "unlocked": []}
            userdata._save(data)
        result = engagement.checkin()
        self.assertFalse(result["already"])
        self.assertTrue(result["makeup_used"])
        self.assertEqual(result["streak"], 6)
        with userdata.LOCK:
            saved = userdata._load()
        self.assertEqual(saved["rewards"]["makeup"], 0)

    def test_milestone_progress_clamped(self):
        data = userdata._blank()
        data["engagement"] = {"last": "", "streak": 200, "points": 0,
                              "total_checkins": 200, "checkins": {}}
        state = self._state(data)
        self.assertEqual(state["next_streak_target"], 100)
        self.assertEqual(state["streak_to_target"], 0)
        self.assertEqual(state["streak_progress"], 1.0)


class AchievementsContractAlpha14(unittest.TestCase):
    def test_definitions_and_api_preserved(self):
        import achievements
        self.assertEqual(len(achievements.DEFINITIONS), 100)
        self.assertTrue(hasattr(achievements, "check"))
        self.assertTrue(hasattr(achievements, "record_event"))
        self.assertTrue(hasattr(achievements, "summary"))
        self.assertTrue(hasattr(achievements, "unlocked"))

    def test_check_does_not_raise_on_legacy_userdata(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="mj-a14-ach-", dir=TEST_TMP))
        self._orig_path = userdata.PATH
        userdata.PATH = self.tmp / "userdata.json"
        with userdata.LOCK:
            userdata._save(userdata._blank())
        import achievements
        new = achievements.check()
        self.assertIsInstance(new, list)
        summary = achievements.summary()
        self.assertEqual(summary["total"], 100)
        self.assertIn("count", summary)
        userdata.PATH = self._orig_path
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
