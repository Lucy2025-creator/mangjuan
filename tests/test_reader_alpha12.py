# -*- coding: utf-8 -*-
"""5.0.0-alpha.12 译文面板空列表拖高修复回归测试。

覆盖：
- alpha12 Node harness：显式高度、把手命中区、pointer capture 容错、touch 回落、夹取边界；
- reader.js/html/css 静态契约未丢；本轮改动的前端文件与 webroot 镜像哈希一致。

不读写真实 userdata；不启动服务、不构建 APK、不启动模拟器。
"""
import hashlib
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TESTS = ROOT / "tests"
WEBROOT = ROOT / "mobile" / "pyapp" / "app" / "src" / "main" / "assets" / "webroot"

TOUCHED_MIRROR_FILES = ["reader.js", "reader.css"]


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


class ReaderPanelDragAlpha12Tests(unittest.TestCase):
    def test_alpha12_panel_drag_harness_passes(self):
        proc = subprocess.run(["node", str(TESTS / "reader_alpha12_panel_drag.js")],
                             capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        for marker in ("alpha12", "panelDragExplicitHeight", "gripHitArea",
                       "pointerCaptureGuarded", "touchFallback", "clampBounds"):
            self.assertIn(marker, proc.stdout)

    def test_reader_drag_static_contract(self):
        source = _read(ROOT / "reader.js")
        html = _read(ROOT / "reader.html")
        css = _read(ROOT / "reader.css")
        for el in ("translation-grip", "translations", "translation-lines"):
            self.assertIn(f'id="{el}"', html, f"控件 #{el} 丢失")
        # 显式高度：空列表下面板可被撑高
        self.assertRegex(css, r"\.translations\[data-panel-height\]\s*\{[^}]*height:\s*var\(--panel-height")
        # 把手命中区与触摸抑制
        self.assertRegex(css, r"\.translation-grip\s*\{[^}]*touch-action:\s*none")
        self.assertRegex(css, r"\.translation-grip\s*\{[^}]*min-height:\s*3[2-9]px")
        # 指针 + touch 回落绑定齐全
        for ev in ("pointerdown", "pointermove", "pointerup", "pointercancel",
                   "touchstart", "touchmove", "touchend"):
            self.assertIn(f"addEventListener('{ev}'", source, f"缺少 {ev} 绑定")
        self.assertIn("setPointerCapture", source)
        self.assertIn("releasePointerCapture", source)
        self.assertIn("clampPanelHeight(", source)
        self.assertIn("translation-panel-height", source)

    def test_touched_files_mirror_webroot(self):
        for name in TOUCHED_MIRROR_FILES:
            root_file = ROOT / name
            mirror_file = WEBROOT / name
            self.assertTrue(root_file.exists(), f"根目录缺 {name}")
            self.assertTrue(mirror_file.exists(), f"webroot 缺 {name}")
            self.assertEqual(
                hashlib.sha256(root_file.read_bytes()).hexdigest(),
                hashlib.sha256(mirror_file.read_bytes()).hexdigest(),
                f"{name} 根目录与 webroot 镜像不一致")


if __name__ == "__main__":
    unittest.main()
