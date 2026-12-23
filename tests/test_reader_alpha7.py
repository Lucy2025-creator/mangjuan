# -*- coding: utf-8 -*-
"""5.0.0-alpha.7 阅读器 Android WebView 兼容加固回归测试。

覆盖：
- alpha7 纯函数（译文面板高度夹取、滚动比例夹取）与既有 reader 符号未丢失（node harness）；
- reader.html / reader.css / reader.js 既有控件与 alpha6 控件保留，alpha7 兼容段落存在；
- reader.css 不得再对 body/html 挂 zoom/transform（alpha6 触控根因回归）；
- APK webroot 镜像与根目录前端资源一致（避免打包旧版）；
- MainActivity WebView 生命周期（onPause/onResume）与返回键逻辑保留。

不读写真实 userdata；不启动服务、不构建 APK。
"""
import hashlib
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TESTS = ROOT / "tests"
WEBROOT = ROOT / "mobile" / "pyapp" / "app" / "src" / "main" / "assets" / "webroot"
MAIN_ACTIVITY = ROOT / "mobile" / "pyapp" / "app" / "src" / "main" / "java" / "com" / "mangjuan" / "reader" / "MainActivity.java"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


class ReaderFrontendAlpha7Tests(unittest.TestCase):
    def test_node_layout_harness_passes(self):
        harness = TESTS / "reader_alpha7_layout.js"
        proc = subprocess.run(["node", str(harness)], capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("panelHeight", proc.stdout)

    def test_reader_js_exposes_alpha7_and_keeps_alpha6_symbols(self):
        source = _read(ROOT / "reader.js")
        for symbol in ("clampPanelHeight", "scheduleScrollRatioRestore", "restoreScrollRatio",
                        "saveScrollRatio", "refreshOfflineChip", "contextmenu"):
            self.assertIn(symbol, source, f"reader.js 缺少 {symbol}")
        # alpha6 / 既有纯函数与选择器不得被移除
        for symbol in ("zoneTapDirection", "clampScrollRatio", "layoutTranslationBoxes",
                        "boxToPx", "rectIou", "findFreeSlot", "MJReader3"):
            self.assertIn(symbol, source, f"reader.js 既有符号 {symbol} 丢失")

    def test_node_checkpoint_harness_passes(self):
        harness = TESTS / "reader_alpha7_checkpoint.js"
        proc = subprocess.run(["node", str(harness)], capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("checkpoint", proc.stdout)

    def test_reader_js_wires_text_checkpoint(self):
        source = _read(ROOT / "reader.js")
        for symbol in ("validTextCheckpoint", "recordTextCheckpoint", "dropTextCheckpoint"):
            self.assertIn(symbol, source, f"reader.js 缺少断点函数 {symbol}")
        self.assertIn("/api/offline/text-checkpoint", source, "未接线文字章断点接口")
        for field in ("paragraph", "paragraph_count", "text_hash", "title", "series"):
            self.assertIn(field, source, f"断点上报字段 {field} 缺失")
        self.assertIn("drop: true", source, "删除断点未带 drop:true")
        # 读到末尾 / 换章 / 关闭三条删除路径都应调用 dropTextCheckpoint
        self.assertEqual(source.count("dropTextCheckpoint(chapter)"), 3)

    def test_reader_html_keeps_existing_and_alpha6_controls(self):
        html = _read(ROOT / "reader.html")
        for existing in ("pages", "translations", "translation-lines", "translation-title",
                         "page-progress", "state-chip", "reader-theme", "brightness", "eye-care",
                         "tap-zones", "translation-collapse", "translation-grip"):
            self.assertIn(f'id="{existing}"', html, f"控件 #{existing} 丢失")

    def test_reader_css_has_alpha7_sections_and_no_body_zoom(self):
        css = _read(ROOT / "reader.css")
        for marker in ("data-zoom", "overscroll-behavior-y",
                       "safe-area-inset-bottom", "panel-height", "mjShimmer", "translation-grip"):
            self.assertIn(marker, css, f"reader.css 缺少 {marker}")
        # body / html 不得挂非标准 zoom（alpha6 触控命中偏移根因）；zoom 只允许出现在 .page-sheet 缩放查看规则内
        for bad in ("body { zoom", "body{zoom", "html { zoom", "html{zoom", "body { transform: scale", "html { transform: scale"):
            self.assertNotIn(bad, css, f"reader.css 出现禁止规则 {bad}")

    def test_webroot_mirror_matches_root_frontend(self):
        for name in ("reader.html", "reader.css", "reader.js", "appearance.css",
                     "dock.css", "dock.js", "index.html", "style.css"):
            root_file = ROOT / name
            mirror_file = WEBROOT / name
            self.assertTrue(root_file.exists(), f"根目录缺 {name}")
            self.assertTrue(mirror_file.exists(), f"webroot 缺 {name}")
            root_hash = hashlib.sha256(root_file.read_bytes()).hexdigest()
            mirror_hash = hashlib.sha256(mirror_file.read_bytes()).hexdigest()
            self.assertEqual(root_hash, mirror_hash, f"{name} 根目录与 webroot 镜像不一致")

    def test_main_activity_keeps_back_key_and_lifecycle(self):
        java = _read(MAIN_ACTIVITY)
        self.assertIn("web.canGoBack()", java, "返回键 goBack 逻辑丢失")
        self.assertIn("web.onPause()", java, "WebView onPause 挂起缺失")
        self.assertIn("web.onResume()", java, "WebView onResume 恢复缺失")
        # 不得在外壳 WebView 上挂系统缩放
        self.assertIn("settings.setSupportZoom(false)", java)


if __name__ == "__main__":
    unittest.main()
