# -*- coding: utf-8 -*-
"""alpha.18 更新可达性降级提示契约（离线静态 + 后端诊断字段）。"""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class UpdateHintContract(unittest.TestCase):
    def setUp(self):
        self.js = (ROOT / "app.js").read_text(encoding="utf-8")
        self.css = (ROOT / "style.css").read_text(encoding="utf-8")
        self.server = (ROOT / "server.py").read_text(encoding="utf-8")

    def test_app_js_reads_update_check_and_shows_degraded_notice(self):
        self.assertIn("renderCheckNotice(data)", self.js)
        self.assertIn("data.updateCheck", self.js)
        self.assertIn("remote_unreachable", self.js)
        self.assertIn("manifest_invalid", self.js)
        self.assertIn("app-update-check", self.js)
        self.assertIn("无代理的模拟器", self.js)

    def test_notice_only_on_fallback_and_cleared_when_recovered(self):
        fn = self.js.split("const renderCheckNotice", 1)[1].split("const currentCode", 1)[0]
        self.assertIn("check.fallback", fn)
        self.assertIn("note.remove()", fn)
        # remote_stale（远端可达但版本不更新）不得被当作网络不可达提示
        self.assertIn("remote_stale", self.js)

    def test_notice_has_style(self):
        self.assertRegex(self.css, r"\.app-update-check\s*\{")
        self.assertIn("var(--mj-font-scale", self.css.split(".app-update-check", 1)[1][:500])

    def test_backend_exposes_update_check_reasons(self):
        for reason in ("remote_ok", "remote_unreachable", "remote_stale", "manifest_invalid"):
            self.assertIn(reason, self.server)


if __name__ == "__main__":
    unittest.main(verbosity=2)