# -*- coding: utf-8 -*-
"""5.0.0-alpha.8 来源平台回归测试（离线 fixture，不访问网络）。

覆盖：
- legado 搜索：书名从 <a title> / <img alt> 兜底，章节链、列表/分页/导航行剔除；
- 章节识别：/mzwread/<书号>_<章节号> 两段式判为章节，作品页/榜单页不判章节；
- 安全 SPA 桥：白名单、协议拒绝、页面状态归类、固定提取器注册表；
- WebView 桥导航守卫：非白名单域名直接拒绝。
"""
import json
import unittest
from pathlib import Path

import generic_reader
import legado
import spa_bridge
import wpsites

ROOT = Path(__file__).resolve().parent.parent
FIX8 = ROOT / "tests" / "fixtures" / "alpha8"


class _FakeResponse:
    def __init__(self, content: bytes, url: str):
        self.content = content
        self.url = url


class LegadoSearchExtractionTest(unittest.TestCase):
    def setUp(self):
        html = (FIX8 / "legado-search.html").read_text(encoding="utf-8")
        self._orig_fetch = legado.p.fetch
        legado.p.fetch = lambda *a, **k: _FakeResponse(html.encode("utf-8"),
                                                      "https://www.mingzw.net/")

    def tearDown(self):
        legado.p.fetch = self._orig_fetch

    def test_title_from_attr_and_alt(self):
        rows = legado.search("斗破苍穹", "https://www.mingzw.net",
                             "/mzwlist/{query}.html", "utf-8")
        titles = [r["title"] for r in rows]
        urls = [r["url"] for r in rows]
        # 两条真实作品保留；章节链 / 列表 / 分页 / 详情链接剔除。
        self.assertEqual(len(rows), 2)
        self.assertIn("一切从斗破苍穹开始", titles)
        self.assertIn("斗破苍穹", titles)
        self.assertTrue(all("/mzwread/" not in u for u in urls))
        self.assertTrue(all("/mzwlist/" not in u for u in urls))
        self.assertFalse(any("查看详细" in t for t in titles))

    def test_chapter_and_list_links_dropped(self):
        rows = legado.search("斗破苍穹", "https://www.mingzw.net",
                             "/mzwlist/{query}.html", "utf-8")
        for row in rows:
            self.assertNotIn("/mzwread/", row["url"])
            self.assertNotIn("/mzwlist/", row["url"])


class ChapterDetectionTest(unittest.TestCase):
    def test_mzwread_two_id_is_chapter(self):
        self.assertTrue(generic_reader.is_chapter_like(
            "https://www.mingzw.net/mzwread/4379_1730838.html"))
        self.assertTrue(wpsites.is_chapter(
            "https://www.mingzw.net/mzwread/4379_1730838.html"))

    def test_work_and_list_pages_not_chapter(self):
        for url in (
            "https://www.mingzw.net/mzwbook/4379.html",
            "https://www.mingzw.net/mibook/4379.html",
            "https://www.mingzw.net/mzwlist/%E6%96%97%E7%A0%B4.html",
        ):
            with self.subTest(url=url):
                self.assertFalse(generic_reader.is_chapter_like(url))
                self.assertFalse(wpsites.is_chapter(url))

    def test_common_read_path_recognized(self):
        self.assertTrue(generic_reader.is_chapter_like("https://x.com/read/123"))


class SpaBridgeGuardTest(unittest.TestCase):
    def setUp(self):
        self.allow = list(spa_bridge.load_allowlist())

    def test_whitelist_allows_registered_host(self):
        self.assertTrue(spa_bridge.is_allowed("https://www.mingzw.net/mzwbook/1.html", self.allow))

    def test_non_whitelist_rejected(self):
        self.assertFalse(spa_bridge.is_allowed("https://evil.example/x", self.allow))

    def test_non_http_protocol_rejected(self):
        self.assertFalse(spa_bridge.is_allowed("file:///etc/passwd", self.allow))
        self.assertFalse(spa_bridge.is_allowed("javascript:alert(1)", self.allow))

    def test_classify_body(self):
        self.assertEqual(spa_bridge.classify_body("", ""), "empty")
        self.assertEqual(spa_bridge.classify_body("Just a moment", "checking your browser"),
                         "challenge")
        self.assertEqual(spa_bridge.classify_body("MangaFire", "chapter text here"), "ready")

    def test_extractors_are_registered_only(self):
        self.assertEqual(set(spa_bridge.EXTRACTORS),
                         {"title_text", "links", "images", "body_text"})
        for js in spa_bridge.EXTRACTORS.values():
            self.assertIn("function", js)

    def test_probe_unknown_extractor_blocked(self):
        res = spa_bridge.probe("https://evil.example/", allow_hosts=["evil.example"],
                               extract="inject_arbitrary")
        self.assertFalse(res["ok"])
        self.assertEqual(res["status"], "blocked")

    def test_probe_non_whitelist_blocked(self):
        res = spa_bridge.probe("https://evil.example/", allow_hosts=self.allow)
        self.assertFalse(res["ok"])
        self.assertEqual(res["status"], "blocked")


class WebviewBridgeGuardTest(unittest.TestCase):
    def test_guard_rejects_non_whitelist(self):
        allowed, reason = __import__("webview_bridge").guard_url("https://evil.example/")
        self.assertFalse(allowed)
        self.assertTrue(reason)

    def test_guard_accepts_registered(self):
        allowed, _ = __import__("webview_bridge").guard_url("https://www.mingzw.net/")
        self.assertTrue(allowed)


if __name__ == "__main__":
    unittest.main()
