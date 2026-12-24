# -*- coding: utf-8 -*-
"""5.0.0-alpha.16 阅读器静态契约 / 回归测试（离线，不启动服务、不读写真实 userdata）。

覆盖：
- 空章 / 零页图章守卫：不渲染幻影页、页码 0/0、翻页按钮禁用、空态提示；
- 空 / 空白正文章空态；
- 全局阅读方向默认值持久化兜底；
- 既有 alpha.15 手势 / 显示模式 / reduced-motion 契约不回退（由 node harness 复核）。
"""
import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TESTS = ROOT / "tests"


def _read(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


class ReaderStaticContractsAlpha16(unittest.TestCase):
    def test_empty_chapter_guard(self):
        js = _read("reader.js")
        self.assertIn("暂时没有可读页面", js)
        self.assertRegex(js, r"total <= 0")
        self.assertIn("'0 / 0'", js)
        self.assertIn("pages.replaceChildren()", js)

    def test_empty_text_note(self):
        js = _read("reader.js")
        css = _read("reader.css")
        self.assertIn("没有可读正文", js)
        self.assertIn("rawText.trim()", js)
        self.assertIn("text-empty-note", css)

    def test_direction_global_persistence(self):
        js = _read("reader.js")
        self.assertRegex(
            js,
            r"setting\('direction:' \+ chapter\.provider\) \|\| chapter\.direction \|\| setting\('direction'\)")
        self.assertRegex(js, r"addEventListener\('change', \(\) => setting\('direction'")

    def test_legacy_contracts_preserved(self):
        html = _read("reader.html")
        css = _read("reader.css")
        js = _read("reader.js")
        self.assertIn('id="display-mode"', html)
        self.assertRegex(css, r'data-display-mode="vivid"')
        self.assertRegex(css, r"@media\s*\(prefers-reduced-motion:\s*reduce\)")
        self.assertIn("classifyPageGesture", js)
        self.assertIn("setPointerCapture", js)

    def test_node_harness_passes(self):
        proc = subprocess.run(["node", str(TESTS / "reader_alpha16_layout.js")],
                              capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        evidence = json.loads(proc.stdout)
        self.assertEqual(evidence["alpha16"], "ok")
        self.assertEqual(evidence["emptyChapterGuard"], "ok")
        self.assertEqual(evidence["emptyTextNote"], "ok")
        self.assertEqual(evidence["directionPersistence"], "ok")


if __name__ == "__main__":
    unittest.main()
