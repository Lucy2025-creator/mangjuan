# -*- coding: utf-8 -*-
"""5.0.0-alpha.13 契约测试：M9 把手命中不变量 + 驱动坐标校正 + M8 决策矩阵口径。

不启动服务/模拟器/构建 APK；只读源码、证据脚本与离线矩阵产物。
"""
import hashlib
import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TESTS = ROOT / "tests"
WEBROOT = ROOT / "mobile" / "pyapp" / "app" / "src" / "main" / "assets" / "webroot"
EVID = ROOT / "audit-loop" / "work-5.0.0-alpha.13" / "beta" / "evidence"


def _read(p: Path) -> str:
    return p.read_text(encoding="utf-8")


class GripInvariantAlpha13(unittest.TestCase):
    def setUp(self):
        self.js = _read(ROOT / "reader.js")
        self.css = _read(ROOT / "reader.css")
        self.html = _read(ROOT / "reader.html")

    def test_grip_dom_and_css_invariants(self):
        for el in ("translation-grip", "translations", "translation-lines"):
            self.assertIn(f'id="{el}"', self.html)
        # 把手：可命中、触摸不被浏览器平移接管、z-index 在页面图之上
        self.assertRegex(self.css, r"\.translation-grip\s*\{[^}]*touch-action:\s*none")
        self.assertRegex(self.css, r"\.translation-grip\s*\{[^}]*min-height:\s*3[2-9]px")
        self.assertRegex(self.css, r"\.translation-grip\s*\{[^}]*pointer-events:\s*auto")
        self.assertRegex(self.css, r"\.translation-grip\s*\{[^}]*z-index:\s*[1-9]")

    def test_drag_handlers_and_clamp(self):
        for ev in ("pointerdown", "pointermove", "pointerup", "pointercancel",
                   "touchstart", "touchmove", "touchend"):
            self.assertIn(f"addEventListener('{ev}'", self.js)
        self.assertIn("setPointerCapture", self.js)
        self.assertIn("releasePointerCapture", self.js)
        self.assertIn("clampPanelHeight(", self.js)
        # 夹取下限 120、上限 0.72 视口
        self.assertRegex(self.js, r"Math\.max\(120")
        self.assertRegex(self.js, r"0\.72")

    def test_reader_files_mirror_webroot(self):
        for name in ("reader.js", "reader.css", "reader.html"):
            self.assertEqual(
                hashlib.sha256((ROOT / name).read_bytes()).hexdigest(),
                hashlib.sha256((WEBROOT / name).read_bytes()).hexdigest(),
                f"{name} 根目录与 webroot 镜像不一致")

    def test_driver_encodes_status_bar_offset(self):
        """alpha.13 复测驱动必须把屏幕顶部状态栏 inset 计入物理 Y 换算，
        避免 Round1/2 把 CSS 视口坐标直接当物理像素、落点误到页面图上。"""
        drv = _read(EVID / "m9_corrected_drag_check.py")
        self.assertIn("statusCss", drv)
        self.assertIn("statusPx", drv)
        self.assertRegex(drv, r"phys_y?\s*=|round\(\(pt\[\"cy\"\]\+statusCss\)\*dpr\)|\(grip\[\".*\"\]\+statusCss\)")
        self.assertIn("dpr", drv)


class M8MatrixAlpha13(unittest.TestCase):
    def test_matrix_scenarios_and_digest(self):
        m = json.loads(_read(EVID / "m8-offline-matrix.json"))
        self.assertEqual(m["installed_versionCode"], 50012)
        by = {s["scenario"]: s for s in m["decision_matrix"]}
        # 50013 https 新版 -> 提示；50012 外部清单 -> latest；旧版 50011 -> latest
        prompt = next(s for s in m["decision_matrix"] if s["remoteCode"] == 50013 and s["apkUrl_https"])
        self.assertTrue(prompt["js_prompt"])
        self.assertEqual(prompt["java_decision"], "prompt")
        latest = next(s for s in m["decision_matrix"] if s["remoteCode"] == 50012)
        self.assertEqual(latest["java_decision"], "latest")
        older = next(s for s in m["decision_matrix"] if s["remoteCode"] == 50011)
        self.assertEqual(older["java_decision"], "latest")
        # 基线 alpha.12 摘要与外部清单一致
        self.assertEqual(m["apk_digest_check"]["status"], "checked")
        self.assertTrue(m["apk_digest_check"]["sha256_match"])
        self.assertTrue(m["offline_fallback"]["fallback_matches_local_root_manifest"])


if __name__ == "__main__":
    unittest.main()
