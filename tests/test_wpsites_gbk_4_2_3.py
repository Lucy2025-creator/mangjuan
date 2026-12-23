# -*- coding: utf-8 -*-
"""4.2.3：GBK 页面解码与「全文阅读」入口跟进回归。"""
import unittest

import wpsites


class GbkAndEntryTest(unittest.TestCase):
    def test_decode_html_uses_meta_charset(self):
        raw = '<html><head><meta charset="gbk"></head><body>诡秘之主 第一章</body></html>'.encode("gbk")
        text = wpsites._decode_html(raw, "text/html")
        self.assertIn("诡秘之主", text)

    def test_decode_html_falls_back_to_gb18030(self):
        raw = "沙漠小说网 第一章 开始".encode("gb18030")
        text = wpsites._decode_html(raw, "text/html")
        self.assertIn("沙漠小说网", text)

    def test_directory_follows_fulltext_entry(self):
        pages = {
            "http://example.com/Book/67123/index.html": (
                '<a href="/Html/Book/67/67123/Index.shtml">全文阅读</a>'
            ),
            "http://example.com/Html/Book/67/67123/Index.shtml": "".join(
                f'<a href="{n}.shtml">第{n}章 标题</a>' for n in (1, 2, 3)
            ),
        }
        original = wpsites.fetch_html
        wpsites.fetch_html = lambda url, home="": pages[url]  # type: ignore[assignment]
        wpsites.LAST_FETCH_URL.clear()
        try:
            data = wpsites.directory("http://example.com/Book/67123/index.html",
                                     "http://example.com")
        finally:
            wpsites.fetch_html = original
        self.assertEqual(len(data["chapters"]), 3)
        self.assertTrue(all("/Html/Book/67/67123/" in row["url"]
                            for row in data["chapters"]))


if __name__ == "__main__":
    unittest.main()