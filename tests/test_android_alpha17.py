# -*- coding: utf-8 -*-
"""5.0.0-alpha.17 Android 原生层契约测试（离线，不起服务 / 不起模拟器）。

alpha.17 基线（alpha.16 正式包）回归：
- 退出清运行标记、Dock 真实坐标、https-only 下载守卫、无 ProgressDialog、FileProvider 安装；
- M8 闭环编排器/镜像脚本就位；不在本文件范围：server.py / 前端 / 来源适配器 / MTU。
"""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
JAVA = ROOT / "mobile" / "pyapp" / "app" / "src" / "main" / "java" / "com" / "mangjuan" / "reader"
SCRIPTS = ROOT / "audit-loop" / "work-5.0.0-alpha.17" / "android" / "scripts"


def _read(p: Path) -> str:
    return p.read_text(encoding="utf-8")


class HomeBackExitMarker(unittest.TestCase):
    def setUp(self):
        self.text = _read(JAVA / "MainActivity.java")

    def test_legacyback_finish_clears_running_marker(self):
        body = self.text.split("private void legacyBack()", 1)[1].split(
            "private static boolean parseBoolResult", 1)[0]
        self.assertIn("App.clearRunning(this)", body)
        self.assertIn("super.onBackPressed()", body)
        self.assertLess(body.index("App.clearRunning(this)"), body.index("super.onBackPressed()"))

    def test_webview_history_go_back_still_present(self):
        body = self.text.split("private void legacyBack()", 1)[1].split(
            "private static boolean parseBoolResult", 1)[0]
        self.assertIn("web.canGoBack()", body)
        self.assertIn("web.goBack()", body)

    def test_on_destroy_still_clears_callbacks(self):
        self.assertIn("handler.removeCallbacksAndMessages(null)", self.text)
        self.assertIn("web.destroy()", self.text)


class DockHarnessContract(unittest.TestCase):
    def setUp(self):
        self.smoke = _read(SCRIPTS / "android_device_smoke.ps1")
        self.rects = _read(SCRIPTS / "dock_rects.py")

    def test_smoke_uses_dock_rect_not_fixed_y(self):
        self.assertNotIn("1195", self.smoke)
        self.assertIn("dock_rects.py", self.smoke)

    def test_rects_queries_real_dock_items(self):
        self.assertIn("#app-dock a.dock-item", self.rects)
        self.assertIn("getBoundingClientRect", self.rects)
        self.assertIn("devicePixelRatio", self.rects)


class UpdateCheckerNoRegression(unittest.TestCase):
    def setUp(self):
        self.text = _read(JAVA / "UpdateChecker.java")

    def test_fileprovider_https_only_kept(self):
        self.assertIn("FileProvider.getUriForFile", self.text)
        self.assertIn('startsWith("https://")', self.text)
        self.assertIn("mj-update-progress", self.text)
        self.assertNotIn("ProgressDialog", self.text)
        # 测试回环例外不得残留进正式源码
        self.assertNotIn("10.0.2.2", self.text)


class M8RunnerScriptsPresent(unittest.TestCase):
    def test_closed_loop_and_mirror_present(self):
        self.assertTrue((SCRIPTS / "m8_closed_loop.py").is_file())
        self.assertTrue((SCRIPTS / "m8_mirror_server.py").is_file())
        self.assertTrue((SCRIPTS / "m8_card_probe.py").is_file())
        mirror = _read(SCRIPTS / "m8_mirror_server.py")
        self.assertIn("--version-code", mirror)
        loop = _read(SCRIPTS / "m8_closed_loop.py")
        for node in ["pre_hashes", "post_hashes", "rollback", "update-card", "upgrade"]:
            self.assertIn(node, loop)


if __name__ == "__main__":
    unittest.main(verbosity=2)
