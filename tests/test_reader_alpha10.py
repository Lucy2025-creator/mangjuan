# -*- coding: utf-8 -*-
"""5.0.0-alpha.10 阅读器真机 / Android WebView 兼容加固回归测试。

覆盖：
- alpha10 JS harness（安全区、面板历史、主题色、返回钩子、内层滚动）；
- alpha9/alpha8/alpha7/alpha6/reader3 既有 harness 全部回归通过；
- reader.js 既有符号、断点接线与去重守卫未丢失；alpha10 新增面板历史/主题色/返回钩子接线；
- reader.html 既有控件保留；
- reader.css / style.css 安全区与加固规则存在，body/html 不得挂 zoom 或整体 scale；
- webroot 镜像与根目录前端资源一致（避免打包旧版）；
- MainActivity WebView 生命周期与返回键逻辑保留。

不读写真实 userdata；不启动服务、不构建 APK、不启动模拟器。
"""
import hashlib
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TESTS = ROOT / "tests"
WEBROOT = ROOT / "mobile" / "pyapp" / "app" / "src" / "main" / "assets" / "webroot"
MAIN_ACTIVITY = ROOT / "mobile" / "pyapp" / "app" / "src" / "main" / "java" / "com" / "mangjuan" / "reader" / "MainActivity.java"

LEGACY_HARNESSES = [
    "reader3_layout_check.js",
    "reader_alpha6_layout.js",
    "reader_alpha7_layout.js",
    "reader_alpha7_checkpoint.js",
    "reader_alpha8_layout.js",
    "reader_alpha9_layout.js",
]

# 参与镜像一致性校验的根目录前端文件（settings.* 存在既有漂移，不在本轮范围，不纳入断言）。
MIRROR_FILES = [
    "reader.html", "reader.css", "reader.js", "appearance.css", "appearance.js",
    "dock.css", "dock.js", "index.html", "style.css",
]


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _run_node(harness: str) -> subprocess.CompletedProcess:
    return subprocess.run(["node", str(TESTS / harness)], capture_output=True, text=True, timeout=30)


class ReaderFrontendAlpha10Tests(unittest.TestCase):
    def test_alpha10_layout_harness_passes(self):
        proc = _run_node("reader_alpha10_layout.js")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        for marker in ("alpha10", "safeArea", "panelHistory", "themeColor", "backHook", "nestedScroll"):
            self.assertIn(marker, proc.stdout)

    def test_legacy_harnesses_still_pass(self):
        for harness in LEGACY_HARNESSES:
            proc = _run_node(harness)
            self.assertEqual(proc.returncode, 0, f"{harness} 失败:\n{proc.stderr}")

    def test_reader_js_retains_existing_symbols(self):
        source = _read(ROOT / "reader.js")
        for symbol in ("clampPanelHeight", "scheduleScrollRatioRestore", "restoreScrollRatio",
                        "saveScrollRatio", "refreshOfflineChip", "contextmenu"):
            self.assertIn(symbol, source, f"reader.js 缺少 {symbol}")
        for symbol in ("zoneTapDirection", "clampScrollRatio", "layoutTranslationBoxes",
                        "boxToPx", "rectIou", "estimateTranslationBox", "findFreeSlot", "MJReader3"):
            self.assertIn(symbol, source, f"reader.js 既有符号 {symbol} 丢失")

    def test_reader_js_wires_checkpoint_and_dedup_guard(self):
        source = _read(ROOT / "reader.js")
        for symbol in ("validTextCheckpoint", "recordTextCheckpoint", "dropTextCheckpoint"):
            self.assertIn(symbol, source, f"reader.js 缺少断点函数 {symbol}")
        self.assertIn("/api/offline/text-checkpoint", source, "未接线文字章断点接口")
        self.assertIn("drop: true", source, "删除断点未带 drop:true")
        self.assertEqual(source.count("dropTextCheckpoint(chapter)"), 3, "三条删除路径不完整")
        self.assertIn("lastCheckpointParagraph", source, "缺少断点去重状态")
        self.assertIn("currentPage === lastCheckpointParagraph", source, "缺少重复段落跳过判断")

    def test_reader_js_alpha10_panel_history_and_back_hook(self):
        source = _read(ROOT / "reader.js")
        for symbol in ("panelHistoryEntry", "READER_PANEL_IDS", "readerPanelOpen",
                        "closeReaderPanels", "syncPanelHistory", "history.pushState"):
            self.assertIn(symbol, source, f"reader.js 缺少 alpha10 面板历史接线 {symbol}")
        self.assertIn("window.MJReaderBack", source, "未暴露 MJReaderBack 返回钩子")
        self.assertIn("handleBack", source, "MJReaderBack 缺少 handleBack")
        self.assertIn("READER_THEME_COLORS", source, "缺少阅读器主题色映射")
        self.assertIn("syncThemeColorMeta", source, "缺少主题色同步")
        # 换章后旧面板历史条目作废
        self.assertIn("panelHistoryEntry = false", source)

    def test_reader_html_keeps_existing_controls(self):
        html = _read(ROOT / "reader.html")
        for existing in ("pages", "translations", "translation-lines", "translation-title",
                         "page-progress", "state-chip", "reader-theme", "brightness", "eye-care",
                         "tap-zones", "translation-collapse", "translation-grip", "back-to-top"):
            self.assertIn(f'id="{existing}"', html, f"控件 #{existing} 丢失")

    def test_reader_css_hardening_rules_present_and_no_body_zoom(self):
        css = _read(ROOT / "reader.css")
        for marker in ("data-zoom", "overscroll-behavior-y",
                       "safe-area-inset-top", "safe-area-inset-bottom",
                       "panel-height", "mjShimmer", "translation-grip",
                       "text-size-adjust", "#back-to-top", "100dvh",
                       "-webkit-overflow-scrolling", "directory-link"):
            self.assertIn(marker, css, f"reader.css 缺少 {marker}")
        for bad in ("body { zoom", "body{zoom", "html { zoom", "html{zoom",
                    "body { transform: scale", "html { transform: scale"):
            self.assertNotIn(bad, css, f"reader.css 出现禁止规则 {bad}")

    def test_style_css_topbar_safe_area(self):
        css = _read(ROOT / "style.css")
        self.assertIn("safe-area-inset-top", css, "style.css 顶栏缺少顶部安全区")

    def test_webroot_mirror_matches_root_frontend(self):
        for name in MIRROR_FILES:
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
        self.assertIn("settings.setSupportZoom(false)", java)


if __name__ == "__main__":
    unittest.main()
