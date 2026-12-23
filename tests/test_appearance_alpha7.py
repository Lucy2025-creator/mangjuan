# -*- coding: utf-8 -*-
"""5.0.0-alpha.7 外观/触控静态回归（不依赖运行服务）。

guard：
- appearance.css 不再对 body/html 挂 zoom 或 transform 缩放（alpha6 触控根因）；
- 触控防护块（touch-action / overscroll-behavior）保留；
- reader.css 未把 zoom 挂到 body/html 祖先节点。
"""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _read(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


class AppearanceAlpha7StaticTests(unittest.TestCase):
    def test_appearance_css_has_no_body_zoom_or_transform(self):
        css = _read("appearance.css")
        for bad in ("body { zoom", "body{zoom", "html { zoom", "html{zoom",
                    "body { transform: scale", "html { transform: scale"):
            self.assertNotIn(bad, css, f"appearance.css 出现禁止规则 {bad}")
        self.assertIn("touch-action", css)
        self.assertIn("overscroll-behavior-y", css)

    def test_reader_css_keeps_ancestor_zoom_free(self):
        css = _read("reader.css")
        for bad in ("body { zoom", "body{zoom", "html { zoom", "html{zoom",
                    "body { transform: scale", "html { transform: scale"):
            self.assertNotIn(bad, css, f"reader.css 出现禁止规则 {bad}")
        # 缩放查看的 zoom 只允许落在 .page-sheet 内部节点
        self.assertIn(".page-sheet { zoom: var(--zoom, 1); }", css)


if __name__ == "__main__":
    unittest.main()
