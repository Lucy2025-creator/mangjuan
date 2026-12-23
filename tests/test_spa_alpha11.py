# -*- coding: utf-8 -*-
"""5.0.0-alpha.11 安全桥 SPA 来源注册表 / 假阳性过滤离线回归测试。

覆盖：
- 注册表 schema：home / hosts / 搜索 URL / work/chapter 正则 / 图床白名单齐备，
  图床 host 必须是登记 host 子集；不开放任意 JS、任意 host。
- URL 归一化：双斜杠、尾斜杠、大小写 host 不影响正则匹配。
- 链接假阳性：广告/跟踪域名、导航/分类/分页/推荐锚点、空标题被剔除；
  章节只收当前作品，侧栏推荐其它作品章节不混入。
- 图片假阳性：正文图仅留自有 CDN，剔除 logo/favicon/图标/占位图/加载图/头像/
  广告跟踪像素与封面缩略图；搜索封面仅取 cover_hosts。
- 小说来源：章节不取图，封面按 cover_hosts 过滤。
- 拒绝探针：未登记来源拒绝；非 http(s) 拒绝。

纪律：不联网、不启动浏览器、不构建/发布 APK、不改版本号；只依赖稳定模块契约。
"""
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import spa_bridge  # noqa: E402
import spa_sources  # noqa: E402
import webview_bridge  # noqa: E402


class RegistrySchemaTests(unittest.TestCase):
    REQUIRED = ("name", "home", "hosts", "search_url", "work_re", "chapter_re",
                "image_hosts", "cover_hosts")

    def test_every_source_has_required_fields(self):
        for source, cfg in spa_sources.REGISTRY.items():
            with self.subTest(source=source):
                for field in self.REQUIRED:
                    self.assertIn(field, cfg, f"{source} 缺字段 {field}")
                self.assertTrue(cfg["hosts"], f"{source} hosts 为空")
                self.assertTrue(cfg["home"].startswith("https://"))
                self.assertIn("{", cfg["search_url"])

    def test_image_hosts_are_registered_hosts(self):
        for source, cfg in spa_sources.REGISTRY.items():
            with self.subTest(source=source):
                for host in cfg["image_hosts"] | cfg["cover_hosts"]:
                    self.assertIn(host, cfg["hosts"],
                                  f"{source} 图床 {host} 未在 hosts 登记")

    def test_regexes_match_expected_paths(self):
        cases = {
            "spa-1manga": [
                ("https://1manga.co/manga/dandadan", True),
                ("https://1manga.co/chapter/dandadan/chapter-256", True),
                ("https://1manga.co//chapter/dandadan/chapter-256", True),
            ],
            "spa-mangafire": [
                ("https://mangafire.to/title/ro8ro-all-class-awakening", True),
                ("https://mangafire.to/title/ro8ro-all-class-awakening/chapter/26", True),
                ("https://mangafire.to/title/ro8ro-all-class-awakening/volume/3", True),
            ],
            "spa-asura": [
                ("https://asurascans.com/comics/omniscient-6e0e08db", True),
                ("https://asurascans.com/comics/omniscient-6e0e08db/chapter/1", True),
            ],
            "spa-orion": [
                ("https://orion-scans.com/series/exiled-duke-conquers-the-dungeon", True),
                ("https://orion-scans.com/series/exiled-duke-conquers-the-dungeon/chapter-10", True),
            ],
            "spa-magustoon": [
                ("https://magustoon.org/series/cry-even-better-if-you-beg", True),
                ("https://magustoon.org/series/cry-even-better-if-you-beg/chapter-91", True),
            ],
            "spa-novelninja": [
                ("https://novelninja.xyz/novel/fun-territory-defense-of-the-easy-going-lord/", True),
                ("https://novelninja.xyz/novel/fun-territory-defense-of-the-easy-going-lord/web-novel/chapter-417-another-perspective/", True),
            ],
        }
        for source, rows in cases.items():
            cfg = spa_sources._cfg(source)
            for url, expect in rows:
                with self.subTest(source=source, url=url):
                    host, path = spa_sources._split(url)
                    work = bool(cfg["work_re"].match(path))
                    chapter = bool(cfg["chapter_re"].match(path))
                    if "/chapter" in path or "/volume" in path:
                        self.assertEqual(chapter, expect)
                    else:
                        self.assertEqual(work, expect)

    def test_bridge_extractors_remain_closed(self):
        self.assertEqual(webview_bridge.EXTRACTOR_NAMES,
                         ("title_text", "links", "images", "body_text"))
        self.assertEqual(set(spa_bridge.EXTRACTORS),
                         {"title_text", "links", "images", "body_text"})
        forbidden = ("document.write", "innerHTML", "outerHTML", "insertAdjacent",
                     "fetch(", "XMLHttpRequest", "WebSocket", "localStorage",
                     "sessionStorage", "document.cookie", "window.location",
                     "eval(", "postMessage")
        for name, js in spa_bridge.EXTRACTORS.items():
            with self.subTest(extractor=name):
                for token in forbidden:
                    self.assertNotIn(token, js)


class LinkFilterTests(unittest.TestCase):
    def setUp(self):
        self.cfg = spa_sources._cfg("spa-orion")

    def test_drops_ad_and_tracking_host(self):
        self.assertFalse(spa_sources._is_valid_work_link(
            self.cfg, "https://searchresultsworld.com/x", "Some Title"))
        self.assertFalse(spa_sources._is_valid_work_link(
            self.cfg, "https://cdn-fileserver.com/bping.php", "Pixel"))

    def test_drops_navigation_and_category_paths(self):
        for href in ("/browse", "/series?search=x", "/genres/action", "/announcements",
                     "/bookmarks", "/privacy-policy", "/about", "/novels", "/feed.xml"):
            with self.subTest(href=href):
                self.assertFalse(spa_sources._is_valid_work_link(self.cfg, href, "Title"))

    def test_drops_navigation_titles(self):
        for title in ("Browse", "Home", "Next", "Previous", "Discord", "Donate",
                      "Latest", "Sign Up", "Read Now", "Ad", ""):
            with self.subTest(title=title):
                self.assertFalse(spa_sources._is_valid_work_link(
                    self.cfg, "/series/some-work", title))

    def test_keeps_real_work_anchor(self):
        ok = spa_sources._is_valid_work_link(
            self.cfg, "https://orion-scans.com/series/exiled-duke-conquers-the-dungeon",
            "Exiled Duke Conquers the Dungeon")
        self.assertTrue(ok)

    def test_chapter_link_only_same_slug(self):
        cfg = spa_sources._cfg("spa-orion")
        chapter_url = "https://orion-scans.com/series/exiled-duke-conquers-the-dungeon/chapter-9"
        other_url = "https://orion-scans.com/series/another-work/chapter-9"
        slug, no = spa_sources._chapter_slug_no(cfg, chapter_url)
        self.assertEqual((slug, no), ("exiled-duke-conquers-the-dungeon", "9"))
        other_slug, _ = spa_sources._chapter_slug_no(cfg, other_url)
        self.assertNotEqual(other_slug, slug)

    def test_double_slash_normalized(self):
        cfg = spa_sources._cfg("spa-1manga")
        slug, no = spa_sources._chapter_slug_no(
            cfg, "https://1manga.co//chapter/dandadan/chapter-256")
        self.assertEqual((slug, no), ("dandadan", "256"))


class ImageFilterTests(unittest.TestCase):
    def test_body_image_requires_registered_cdn(self):
        cfg = spa_sources._cfg("spa-orion")
        self.assertFalse(spa_sources._is_body_image(
            cfg, "https://evil.example/page-0001.webp"))
        self.assertTrue(spa_sources._is_body_image(
            cfg, "https://storage.orion-scans.com/public/upload/series/x/abc/page-0001.webp"))

    def test_drops_logo_favicon_placeholder_tracker(self):
        cfg = spa_sources._cfg("spa-orion")
        for url in (
            "https://storage.orion-scans.com/public/upload/settings/logo/brand.png",
            "https://storage.orion-scans.com/favicon.ico",
            "https://storage.orion-scans.com/public/series/x/blank.webp",
            "https://storage.orion-scans.com/track/pixel.gif",
            "https://storage.orion-scans.com/avatar/u12.png",
        ):
            with self.subTest(url=url):
                self.assertFalse(spa_sources._is_body_image(cfg, url))

    def test_body_excludes_featured_cover(self):
        cfg = spa_sources._cfg("spa-orion")
        self.assertFalse(spa_sources._is_body_image(
            cfg, "https://storage.orion-scans.com/public/upload/series/featured/x.png"))
        mag = spa_sources._cfg("spa-magustoon")
        self.assertFalse(spa_sources._is_body_image(
            mag, "https://media.magustoon.org/upload/cover_Cry_Beg.jpg"))

    def test_asura_body_drops_cover_thumbnails(self):
        cfg = spa_sources._cfg("spa-asura")
        body = "https://cdn.asurascans.com/asura-images/chapters/omniscient/1/0036af.webp?v=1"
        cover = "https://cdn.asurascans.com/asura-images/covers/omniscient.cd750b-400.webp"
        cover_small = "https://cdn.asurascans.com/asura-images/covers/omniscient.891da7-160.webp"
        self.assertTrue(spa_sources._is_body_image(cfg, body))
        self.assertFalse(spa_sources._is_body_image(cfg, cover))
        self.assertFalse(spa_sources._is_body_image(cfg, cover_small))

    def test_cover_only_cover_hosts(self):
        cfg = spa_sources._cfg("spa-1manga")
        self.assertTrue(spa_sources._is_cover_image(
            cfg, "https://thumb.mghcdn.com/manga/dandadan/cover.webp"))
        self.assertFalse(spa_sources._is_cover_image(
            cfg, "https://imgx.mghcdn.com/page-0001.webp"))
        self.assertFalse(spa_sources._is_cover_image(
            cfg, "https://thumb.mghcdn.com/logo.png"))

    def test_novel_source_collects_no_body_images(self):
        cfg = spa_sources._cfg("spa-novelninja")
        self.assertFalse(cfg["image_hosts"])
        self.assertFalse(spa_sources._is_body_image(
            cfg, "https://novelninja.xyz/uploads/cover.jpg"))
        self.assertTrue(spa_sources._is_cover_image(
            cfg, "https://novelninja.xyz/uploads/cover.jpg"))


class NovelTextChapterTests(unittest.TestCase):
    BODY = [
        "[Apollo]",
        "Taking to the highway, I looked out toward the sea while driving the carriage.",
        "“It took a little time to prepare, but somehow I should be in time.”",
        "Your email address will not be published. Required fields are marked *",
        "Save my name, email, and website in this browser for the next time I comment.",
        "Hi",
        "“It took a little time to prepare, but somehow I should be in time.”",
    ]

    def _fake_fetch(self, url, extractor, extra_hosts=None):
        if extractor == "body_text":
            return {"ok": True, "status": "ready", "paragraphs": list(self.BODY),
                    "text": "\n".join(self.BODY), "para_len": len(self.BODY)}
        return {"ok": True, "status": "ready", "links": [], "images": []}

    def test_filter_drops_boilerplate_short_and_dup(self):
        out = spa_sources._filter_novel_paras(self.BODY)
        self.assertEqual(out, [
            "[Apollo]",
            "Taking to the highway, I looked out toward the sea while driving the carriage.",
            "“It took a little time to prepare, but somehow I should be in time.”",
        ])

    def test_novel_chapter_collects_body_paragraphs(self):
        orig_dir, orig_fetch = (spa_sources.directory,
                                spa_sources.webview_bridge.fetch_fixed)
        spa_sources.webview_bridge.fetch_fixed = self._fake_fetch
        spa_sources.directory = lambda source, url, page=1: {
            "series": "Fun Territory", "chapters": []}
        try:
            item = spa_sources.chapter(
                "spa-novelninja",
                "https://novelninja.xyz/novel/fun-territory-defense-of-the-easy-going-lord/"
                "web-novel/chapter-417-another-perspective-ships-and-cannons/")
        finally:
            spa_sources.directory, spa_sources.webview_bridge.fetch_fixed = (
                orig_dir, orig_fetch)
        self.assertEqual(item["mode"], "text")
        self.assertEqual(item["pages"], [])
        self.assertEqual(item["count"], 3)
        self.assertEqual(len(item["paragraphs"]), 3)
        self.assertIn("Taking to the highway", item["text"])

    def test_novel_empty_body_raises(self):
        orig_dir, orig_fetch = (spa_sources.directory,
                                spa_sources.webview_bridge.fetch_fixed)
        spa_sources.directory = lambda source, url, page=1: {"chapters": []}

        def empty_fetch(url, extractor, extra_hosts=None):
            return {"ok": True, "status": "empty", "paragraphs": [],
                    "text": "", "para_len": 0}
        spa_sources.webview_bridge.fetch_fixed = empty_fetch
        try:
            with self.assertRaises(Exception):
                spa_sources.chapter(
                    "spa-novelninja",
                    "https://novelninja.xyz/novel/x/web-novel/chapter-1-y/")
        finally:
            spa_sources.directory, spa_sources.webview_bridge.fetch_fixed = (
                orig_dir, orig_fetch)


class RejectProbeTests(unittest.TestCase):
    def test_unknown_source_rejected(self):
        with self.assertRaises(Exception):
            spa_sources._cfg("spa-not-registered")

    def test_non_http_url_rejected_by_bridge(self):
        allow = list(spa_bridge.load_allowlist())
        for bad in ("file:///etc/passwd", "javascript:alert(1)",
                    "data:text/html,x", "about:blank", ""):
            with self.subTest(url=bad):
                self.assertFalse(spa_bridge.is_allowed(bad, allow))

    def test_unregistered_host_blocked_before_bridge(self):
        res = spa_bridge.probe("https://evil.example/", extract="title_text")
        self.assertFalse(res["ok"])
        self.assertEqual(res["status"], "blocked")

    def test_unknown_extractor_blocked(self):
        res = webview_bridge.fetch_fixed("https://mangafire.to/", "inject_arbitrary",
                                          extra_hosts=["mangafire.to"])
        self.assertFalse(res["ok"])
        self.assertEqual(res["status"], "blocked")


if __name__ == "__main__":
    unittest.main()
