# -*- coding: utf-8 -*-
"""5.0.0-alpha.11 Android 返回键接线 / 译文面板复测回归测试。

覆盖：
- alpha11 JS harness（MJReaderBack 钩子契约、浮层覆盖译文面板、折叠/拖高绑定）；
- alpha10/9/8/7/6 与 reader3 既有 harness 全部回归通过；
- MainActivity 返回键接线：先调 window.MJReaderBack.handleBack()，消费则不退章，
  未处理回落既有 canGoBack()/goBack()/退出；保留 WebView 生命周期与外壳缩放关闭；
- 安全口径：MainActivity 不新增 JavascriptInterface，注入表达式为 Java 写死的固定钩子调用，
  不开放任意 JS；WebBridge 封闭提取器口径未被本轮改动破坏；
- reader.js 钩子契约、译文面板折叠/拖高约定保留；webroot 镜像与根目录前端一致。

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
WEB_BRIDGE = ROOT / "mobile" / "pyapp" / "app" / "src" / "main" / "java" / "com" / "mangjuan" / "reader" / "WebBridge.java"

LEGACY_HARNESSES = [
    "reader3_layout_check.js",
    "reader_alpha6_layout.js",
    "reader_alpha7_layout.js",
    "reader_alpha7_checkpoint.js",
    "reader_alpha8_layout.js",
    "reader_alpha9_layout.js",
    "reader_alpha10_layout.js",
]

MIRROR_FILES = [
    "reader.html", "reader.css", "reader.js", "appearance.css", "appearance.js",
    "dock.css", "dock.js", "index.html", "style.css",
]


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _run_node(harness: str) -> subprocess.CompletedProcess:
    return subprocess.run(["node", str(TESTS / harness)], capture_output=True, text=True, timeout=30)


class ReaderFrontendAlpha11Tests(unittest.TestCase):
    def test_alpha11_layout_harness_passes(self):
        proc = _run_node("reader_alpha11_layout.js")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        for marker in ("alpha11", "backHookContract", "panelCovered", "panelDrag", "panelHistory"):
            self.assertIn(marker, proc.stdout)

    def test_legacy_harnesses_still_pass(self):
        for harness in LEGACY_HARNESSES:
            proc = _run_node(harness)
            self.assertEqual(proc.returncode, 0, f"{harness} 失败:\n{proc.stderr}")

    def test_reader_js_back_hook_contract(self):
        source = _read(ROOT / "reader.js")
        self.assertIn("window.MJReaderBack", source, "未暴露 MJReaderBack 返回钩子")
        self.assertIn("handleBack", source, "MJReaderBack 缺少 handleBack")
        # 先退出框选，再关浮层，未处理返回 false
        self.assertRegex(source, r"handleBack\(\)\s*\{[\s\S]*setPicking\(false\)[\s\S]*readerPanelOpen\(\)[\s\S]*closeReaderPanels\(\)[\s\S]*return false")
        self.assertIn("READER_PANEL_IDS", source)
        self.assertIn("readerPanelOpen", source)
        self.assertIn("closeReaderPanels", source)

    def test_reader_panel_collapse_and_drag_retained(self):
        source = _read(ROOT / "reader.js")
        html = _read(ROOT / "reader.html")
        css = _read(ROOT / "reader.css")
        for el in ("translation-collapse", "translation-grip", "translations", "close-translation"):
            self.assertIn(f'id="{el}"', html, f"控件 #{el} 丢失")
        for marker in ("data-collapsed", "--panel-height", "translation-grip"):
            self.assertIn(marker, css, f"reader.css 缺少 {marker}")
        self.assertIn("clampPanelHeight(", source, "拖高未走夹取函数")
        self.assertIn("translation-collapsed", source, "折叠状态未持久化")
        self.assertIn("translation-panel-height", source, "拖高高度未持久化")

    def test_main_activity_wires_back_hook(self):
        java = _read(MAIN_ACTIVITY)
        # 既有返回链与生命周期保留
        self.assertIn("web.canGoBack()", java, "返回键 goBack 逻辑丢失")
        self.assertIn("web.goBack()", java, "缺少 web.goBack()")
        self.assertIn("web.onPause()", java, "WebView onPause 挂起缺失")
        self.assertIn("web.onResume()", java, "WebView onResume 恢复缺失")
        self.assertIn("settings.setSupportZoom(false)", java)
        # alpha11 接线：evaluateJavascript 固定调用 MJReaderBack.handleBack
        self.assertIn("evaluateJavascript", java, "未通过 evaluateJavascript 调用页内钩子")
        self.assertIn("MJReaderBack", java, "未引用 MJReaderBack 钩子")
        self.assertIn("handleBack", java, "未调用 handleBack")
        self.assertIn("finishBack", java, "缺少钩子结果收口 finishBack")
        self.assertIn("legacyBack", java, "缺少既有返回回落 legacyBack")
        self.assertIn("backPending", java, "缺少返回键异步判定占位标记")
        # 钩子消费路径不退章；未处理回落历史/退出
        self.assertRegex(java, r"consumed[\s\S]*legacyBack\(\)")
        # 固定表达式只引用页内钩子，不含任意 JS 通道
        self.assertIn("window.MJReaderBack.handleBack", java)
        # 既有 MjUpdate 更新检查桥保留；alpha14 另注册 MjLogin 站点登录桥（共 2 个）。
        self.assertEqual(java.count("addJavascriptInterface"), 2, "JavascriptInterface 应为 MjUpdate + MjLogin")
        self.assertIn('"MjUpdate"', java, "既有 MjUpdate 更新检查桥注册丢失")
        self.assertIn('"MjLogin"', java, "alpha14 MjLogin 登录桥未注册")
        self.assertNotIn("loadUrl(\"javascript:", java, "不应以 javascript: URL 开放任意脚本")

    def test_webbridge_safety_untouched(self):
        bridge = _read(WEB_BRIDGE)
        # 封闭提取器口径：不注册桥接视图接口、不开放通用 evaluate 出口
        self.assertNotIn("addJavascriptInterface", bridge, "WebBridge 不应注册 JavascriptInterface")
        for extractor in ("title_text", "links", "images"):
            self.assertIn(extractor, bridge, f"固定提取器 {extractor} 丢失")
        # 本轮未改动 WebBridge：仍保留白名单校验与临时上下文清理
        self.assertIn("validateUrl", bridge, "导航白名单校验丢失")
        self.assertIn("releaseSession", bridge, "会话清理入口丢失")

    def test_webroot_mirror_matches_root_frontend(self):
        for name in MIRROR_FILES:
            root_file = ROOT / name
            mirror_file = WEBROOT / name
            self.assertTrue(root_file.exists(), f"根目录缺 {name}")
            self.assertTrue(mirror_file.exists(), f"webroot 缺 {name}")
            root_hash = hashlib.sha256(root_file.read_bytes()).hexdigest()
            mirror_hash = hashlib.sha256(mirror_file.read_bytes()).hexdigest()
            self.assertEqual(root_hash, mirror_hash, f"{name} 根目录与 webroot 镜像不一致")


if __name__ == "__main__":
    unittest.main()
