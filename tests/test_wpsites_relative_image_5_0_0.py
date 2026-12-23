# -*- coding: utf-8 -*-
"""5.0.0-alpha.1：通用适配器章节图相对地址解析回归。

部分 WordPress/Madara 站章节页用 `/uploads/...`、`//cdn/...` 相对地址出图，
旧规则只收 `https?://` 绝对地址，结果正文图被解析成 0 张。本回归锁定：
- 相对 src 按章节页 URL 补全为绝对地址；
- 协议相对 `//host/...` 保留 https；
- `data:` / `blob:` 内联图不计入章节页；
- 站徽/占位图仍被 IMAGE_JUNK 剔除。
"""
import unittest

import wpsites


class RelativeImageResolutionTest(unittest.TestCase):
    def setUp(self):
        self.chapter = "https://example.com/manga/one-piece/chapter-1"
        self.html = (
            "<html><body>"
            '<img src="/uploads/one-piece/001.webp">'
            '<img data-src="//cdn.example.com/002.jpg">'
            '<img src="data:image/png;base64,iVBORw0KGgoAAA">'
            '<img src="/static/logo.png">'
            '<img src="https://img.example.com/003.png">'
            "</body></html>"
        )
        self._original = wpsites.fetch_html
        wpsites.fetch_html = lambda url, home="": self.html  # type: ignore[assignment]

    def tearDown(self):
        wpsites.fetch_html = self._original  # type: ignore[assignment]

    def test_relative_src_is_resolved_absolutely(self):
        manifest = wpsites.read(self.chapter, home="https://example.com")
        self.assertEqual(manifest["mode"], "image")
        pages = manifest["pages"]
        self.assertIn("https://example.com/uploads/one-piece/001.webp", pages)
        self.assertIn("https://cdn.example.com/002.jpg", pages)
        self.assertIn("https://img.example.com/003.png", pages)

    def test_inline_and_logo_are_excluded(self):
        manifest = wpsites.read(self.chapter, home="https://example.com")
        pages = manifest["pages"]
        self.assertFalse(any(p.startswith(("data:", "blob:")) for p in pages))
        self.assertFalse(any("logo.png" in p for p in pages))

    def test_protocol_relative_keeps_scheme(self):
        manifest = wpsites.read(self.chapter, home="https://example.com")
        self.assertTrue(all(p.startswith("https://") for p in manifest["pages"]))


if __name__ == "__main__":
    unittest.main()
