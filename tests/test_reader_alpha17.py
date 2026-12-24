# -*- coding: utf-8 -*-
"""5.0.0-alpha.17 阅读器静态契约 / 回归测试（离线，不启动服务、不读写真实 userdata）。

覆盖：
- 译文面板控件齐备、面板高度持久化；
- 单页 / 双页 / 连续滚动排版选项与持久化；
- 断点按章节 id 恢复；
- standard / vivid 显示模式（vivid 为 CSS 模拟，非硬件 HDR）；
- 既有空章守卫 / reduced-motion / 手势契约不回退（由 node harness 复核）。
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


class ReaderStaticContractsAlpha17(unittest.TestCase):
    def test_translation_panel_controls(self):
        html = _read("reader.html")
        js = _read("reader.js")
        for control in ("translate", "translations", "translation-grip",
                        "translation-collapse", "close-translation", "translation-lines"):
            self.assertIn(f'id="{control}"', html)
        self.assertIn("setting('translation-panel-height')", js)

    def test_layout_options_and_persistence(self):
        html = _read("reader.html")
        js = _read("reader.js")
        for option in ("page", "spread", "scroll"):
            self.assertIn(f'value="{option}"', html)
        self.assertIn("setting('layout:' + defaultLayout", js)

    def test_checkpoint_resume_by_chapter_id(self):
        js = _read("reader.js")
        self.assertRegex(js, r"setting\(chapter\.id\)")

    def test_display_mode_contract(self):
        html = _read("reader.html")
        css = _read("reader.css")
        self.assertIn('id="display-mode"', html)
        self.assertIn("standard", html)
        self.assertIn("vivid", html)
        self.assertIn("模拟", html)  # vivid 标注为模拟，非硬件 HDR
        self.assertRegex(css, r'data-display-mode="vivid"')

    def test_legacy_contracts_preserved(self):
        js = _read("reader.js")
        css = _read("reader.css")
        self.assertRegex(js, r"total <= 0")
        self.assertIn("'0 / 0'", js)
        self.assertRegex(css, r"@media\s*\(prefers-reduced-motion:\s*reduce\)")
        self.assertIn("classifyPageGesture", js)
        self.assertIn("renderTranslation", js)

    def test_node_harness_passes(self):
        proc = subprocess.run(["node", str(TESTS / "reader_alpha17_layout.js")],
                              capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        evidence = json.loads(proc.stdout)
        self.assertEqual(evidence["alpha17"], "ok")
        self.assertEqual(evidence["translationPanel"], "ok")
        self.assertEqual(evidence["layoutOptions"], "ok")
        self.assertEqual(evidence["checkpointResume"], "ok")
        self.assertEqual(evidence["displayMode"], "ok")


if __name__ == "__main__":
    unittest.main()
