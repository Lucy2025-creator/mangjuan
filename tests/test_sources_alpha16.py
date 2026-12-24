# -*- coding: utf-8 -*-
"""alpha.16 来源/SPA 桥离线回归：白名单黑名单、停放壳识别、方案白名单、闸门基线。

不发起网络请求；仅离线纯函数与账本快照核对。
"""
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import spa_bridge  # noqa: E402


class SpaAllowlistDenylist(unittest.TestCase):
    def test_ad_parasite_host_not_in_allowlist(self):
        hosts = spa_bridge.load_allowlist()
        for blocked in ("doubleclick.net", "googlesyndication.com",
                        "parklogic.com", "bodis.com"):
            self.assertTrue(spa_bridge._host_blocked(blocked))
            self.assertNotIn(blocked, hosts)

    def test_scheme_still_restricted(self):
        for bad in ("file:///etc/passwd", "javascript:alert(1)", "data:text/html,x",
                    "about:blank", ""):
            self.assertFalse(spa_bridge.is_allowed(bad, ["example.com"]))

    def test_real_host_and_subdomain_allowed(self):
        self.assertTrue(spa_bridge.is_allowed("https://www.example.com/a", ["example.com"]))
        self.assertTrue(spa_bridge.is_allowed("https://cdn.example.com/", ["example.com"]))


class ParkingShellClassification(unittest.TestCase):
    def test_parking_coming_soon_is_empty(self):
        self.assertEqual(spa_bridge.classify_body("Coming Soon", ""), "empty")
        self.assertEqual(spa_bridge.classify_body("站点创建成功！", "恭喜，站点创建成功！"), "empty")
        self.assertEqual(spa_bridge.classify_body("Redirecting...", "Redirecting..."), "empty")

    def test_challenge_still_challenge(self):
        self.assertEqual(spa_bridge.classify_body("Just a moment", "Checking your browser"),
                         "challenge")

    def test_real_body_ready(self):
        self.assertEqual(spa_bridge.classify_body("斗破苍穹 第一章", "陨落的天才 萧炎立于山崖"),
                         "ready")


class GateBaselineNotRegressed(unittest.TestCase):
    BASELINE = {"registered": 1099, "searchable": 500, "readable": 337, "novel": 87}

    def test_metrics_at_least_alpha15_baseline(self):
        import server  # noqa: PLC0415
        audit = json.loads((ROOT / "source-audit-latest.json").read_text(encoding="utf-8"))
        rows = [r for r in audit.get("results") or [] if isinstance(r, dict)]
        searchable = sum(1 for r in rows
                         if any(s.get("name") == "search" and s.get("ok")
                                for s in r.get("stages") or []))
        readable = [r for r in rows if r.get("ok")]
        novel = sum(1 for r in readable
                    if r.get("mode") == "text"
                    or any(s.get("name") == "chapter" and s.get("label") == "正文可读"
                           for s in r.get("stages") or []))
        metrics = {
            "registered": len(server.SOURCES) + len(server.SOURCE_DIRECTORY),
            "searchable": searchable,
            "readable": len(readable),
            "novel": novel,
        }
        for key, floor in self.BASELINE.items():
            self.assertGreaterEqual(metrics[key], floor, f"{key} 退化: {metrics[key]} < {floor}")


if __name__ == "__main__":
    unittest.main()
