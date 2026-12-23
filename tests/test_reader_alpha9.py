# -*- coding: utf-8 -*-
"""5.0.0-alpha.9 阅读器阅读体验与移动端真机兼容加固回归测试。

覆盖：
- alpha9 JS harness（安全区 env()、字号缩放抑制、返回顶部接线、图页占位、译文面板约定）；
- alpha8/alpha7/alpha6/reader3 既有 harness 全部回归通过；
- reader.js 既有符号、断点接线与去重守卫未丢失；
- reader.html 既有控件保留，并新增 #back-to-top；
- reader.css / appearance.css 安全区与 text-size-adjust 规则存在，且 body/html 不得挂 zoom 或整体 scale；
- webroot 镜像与根目录前端资源一致（避免打包旧版）；
- MainActivity WebView 生命周期与返回键逻辑保留。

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

LEGACY_HARNESSES = [
    "reader3_layout_check.js",
    "reader_alpha6_layout.js",
    "reader_alpha7_layout.js",
    "reader_alpha7_checkpoint.js",
    "reader_alpha8_layout.js",
]


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _run_node(harness: str) -> subprocess.CompletedProcess:
    return subprocess.run(["node", str(TESTS / harness)], capture_output=True, text=True, timeout=30)


class ReaderFrontendAlpha9Tests(unittest.TestCase):
    def test_alpha9_layout_harness_passes(self):
        proc = _run_node("reader_alpha9_layout.js")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        for marker in ("alpha9", "safeArea", "textSizeAdjust", "backToTop", "imagePlaceholder"):
            self.assertIn(marker, proc.stdout)

    def test_legacy_harnesses_still_pass(self):
        for harness in LEGACY_HARNESSES:
            proc = _run_node(harness)
            self.assertEqual(proc.returncode, 0, f"{harness} 失败:\n{proc.stderr}")

    def test_reader_js_retains_alpha7_alpha6_symbols(self):
        source = _read(ROOT / "reader.js")
        for symbol in ("clampPanelHeight", "scheduleScrollRatioRestore", "restoreScrollRatio",
                        "saveScrollRatio", "refreshOfflineChip", "contextmenu"):
            self.assertIn(symbol, source, f"reader.js 缺少 {symbol}")
        for symbol in ("zoneTapDirection", "clampScrollRatio", "layoutTranslationBoxes",
                        "boxToPx", "rectIou", "estimateTranslationBox", "findFreeSlot", "MJReader3"):
            self.assertIn(symbol, source, f"reader.js 既有符号 {symbol} 丢失")

    def test_reader_js_wires_text_checkpoint_and_dedup_guard(self):
        source = _read(ROOT / "reader.js")
        for symbol in ("validTextCheckpoint", "recordTextCheckpoint", "dropTextCheckpoint"):
            self.assertIn(symbol, source, f"reader.js 缺少断点函数 {symbol}")
        self.assertIn("/api/offline/text-checkpoint", source, "未接线文字章断点接口")
        for field in ("paragraph", "paragraph_count", "text_hash", "title", "series"):
            self.assertIn(field, source, f"断点上报字段 {field} 缺失")
        self.assertIn("drop: true", source, "删除断点未带 drop:true")
        # 读到末尾 / 换章 / 关闭三条删除路径都应调用 dropTextCheckpoint
        self.assertEqual(source.count("dropTextCheckpoint(chapter)"), 3)
        # alpha8 去重守卫：同一段落不重复 POST，换章/末尾复位
        self.assertIn("lastCheckpointParagraph", source, "缺少断点去重状态")
        self.assertIn("currentPage === lastCheckpointParagraph", source, "缺少重复段落跳过判断")

    def test_reader_html_keeps_existing_controls_and_adds_back_to_top(self):
        html = _read(ROOT / "reader.html")
        for existing in ("pages", "translations", "translation-lines", "translation-title",
                         "page-progress", "state-chip", "reader-theme", "brightness", "eye-care",
                         "tap-zones", "translation-collapse", "translation-grip"):
            self.assertIn(f'id="{existing}"', html, f"控件 #{existing} 丢失")
        # alpha9 新增返回顶部按钮
        self.assertIn('id="back-to-top"', html, "reader.html 缺少 #back-to-top")

    def test_reader_css_has_safe_area_and_no_body_zoom(self):
        css = _read(ROOT / "reader.css")
        for marker in ("data-zoom", "overscroll-behavior-y",
                       "safe-area-inset-top", "safe-area-inset-bottom",
                       "panel-height", "mjShimmer", "translation-grip",
                       "text-size-adjust", "#back-to-top"):
            self.assertIn(marker, css, f"reader.css 缺少 {marker}")
        for bad in ("body { zoom", "body{zoom", "html { zoom", "html{zoom",
                    "body { transform: scale", "html { transform: scale"):
            self.assertNotIn(bad, css, f"reader.css 出现禁止规则 {bad}")

    def test_appearance_css_supports_text_size_adjust(self):
        css = _read(ROOT / "appearance.css")
        self.assertIn("text-size-adjust: 100%", css, "appearance.css 缺少 text-size-adjust")
        self.assertIn("-webkit-text-size-adjust: 100%", css, "appearance.css 缺少 -webkit-text-size-adjust")

    def test_webroot_mirror_matches_root_frontend(self):
        for name in ("reader.html", "reader.css", "reader.js", "appearance.css",
                     "appearance.js", "dock.css", "dock.js", "index.html", "style.css"):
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
