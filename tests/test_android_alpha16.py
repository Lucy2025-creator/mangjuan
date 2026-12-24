# -*- coding: utf-8 -*-
"""5.0.0-alpha.16 Android 原生层契约测试（离线，不起服务 / 不起模拟器）。

alpha.16 聚焦：
- API36 早期 `back: finish` 误进恢复页：首页无历史、用户主动返回退出属正常退出，
  legacyBack 收尾分支必须先清 running 标记，不能把正常退出记录成“上次没正常完成”；
- 冒烟脚本不再用固定底部坐标点 Dock（三键导航 Android 16 上会误触系统返回键），
  改为按 WebView 真实布局取 `#app-dock a.dock-item` 中心点；
- 既有生命周期 / 自更新 / 桥安全契约不回归。

不在本文件范围：server.py / 前端 / 来源适配器 / MTU（属其他 worker）。
"""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
JAVA = ROOT / "mobile" / "pyapp" / "app" / "src" / "main" / "java" / "com" / "mangjuan" / "reader"
SCRIPTS = ROOT / "audit-loop" / "work-5.0.0-alpha.16" / "android" / "scripts"


def _read(p: Path) -> str:
    return p.read_text(encoding="utf-8")


class HomeBackExitMarker(unittest.TestCase):
    def setUp(self):
        self.text = _read(JAVA / "MainActivity.java")

    def test_legacyback_finish_clears_running_marker(self):
        # 取 legacyBack 方法体，断言无历史收尾分支在 super.onBackPressed() 前清标记。
        body = self.text.split("private void legacyBack()", 1)[1].split("private static boolean parseBoolResult", 1)[0]
        self.assertIn("App.clearRunning(this)", body)
        self.assertIn("super.onBackPressed()", body)
        # 清标记必须在退出调用之前，避免 Activity 销毁后才写。
        self.assertLess(body.index("App.clearRunning(this)"), body.index("super.onBackPressed()"))

    def test_webview_history_go_back_still_present(self):
        # 有历史仍先走 WebView goBack，不能把历史返回也当成退出。
        body = self.text.split("private void legacyBack()", 1)[1].split("private static boolean parseBoolResult", 1)[0]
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
        # 不再写死 1195 这类底部坐标点 Dock。
        self.assertNotIn("1195", self.smoke)
        self.assertIn("dock_rects.py", self.smoke)
        self.assertIn("dock.items", self.smoke)

    def test_rects_queries_real_dock_items(self):
        self.assertIn("#app-dock a.dock-item", self.rects)
        self.assertIn("getBoundingClientRect", self.rects)
        self.assertIn("devicePixelRatio", self.rects)

    def test_dock_items_match_frontend_dock_js(self):
        dock_js = ROOT / "mobile" / "pyapp" / "app" / "src" / "main" / "assets" / "webroot" / "dock.js"
        js = _read(dock_js)
        self.assertIn("app-dock", js)
        self.assertIn("dock-item", js)
        for href in ["/", "/merge", "/reader", "/settings#me"]:
            self.assertIn(href, js)


class UpdateCheckerNoRegression(unittest.TestCase):
    def setUp(self):
        self.text = _read(JAVA / "UpdateChecker.java")

    def test_fileprovider_https_only_kept(self):
        self.assertIn("FileProvider.getUriForFile", self.text)
        self.assertIn("startsWith(\"https://\")", self.text)
        self.assertIn("mj-update-progress", self.text)
        self.assertNotIn("ProgressDialog", self.text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
