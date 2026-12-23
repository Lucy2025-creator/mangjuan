# -*- coding: utf-8 -*-
"""5.0.0-alpha.10 安全桥 SPA 适配器离线/集成测试（不访问网络）。

覆盖：
- 注册表封闭：每个来源显式登记 home/hosts/作品与章节路径正则；不开放任意 host；
- 白名单与提取器封闭：非白名单 host、未知提取器在触达 Java 桥之前被拒；
- 适配器四段逻辑：search 过滤作品锚点、directory 过滤章节锚点、chapter 收集正文图
  并缓存、image 从缓存取页图（用假桥替换 Java，不联网）；
- 桌面降级：无 Java 时 fetch_fixed 走 spa_bridge.probe 安全降级，eval_fixed 拒绝；
- 服务端接线：spa 来源已登记进 SOURCES 与 SOURCE_ADAPTERS，适配器方法齐备。
"""
import json
import unittest
from types import SimpleNamespace
from unittest import mock

import spa_bridge
import spa_sources
import webview_bridge


def _fake_env():
    return {
        "title_text": {"ok": True, "value": {"title": "Dandadan", "text_len": 12,
                                             "snippet": "dandadan chapter text"}},
        "links": {"ok": True, "value": [
            {"title": "Dandadan", "url": "https://1manga.co/manga/dandadan", "image": ""},
            {"title": "Other Work", "url": "https://1manga.co/manga/other-work", "image": ""},
            {"title": "Chapter 1", "url": "https://1manga.co/chapter/dandadan/chapter-1",
             "image": ""},
            {"title": "Related Chapter",
             "url": "https://1manga.co/chapter/other-work/chapter-9", "image": ""},
        ]},
        "images": {"ok": True, "value": [
            "https://imgx.mghcdn.com/dandadan/1/1.png",
            "https://imgx.mghcdn.com/dandadan/1/2.png",
            "https://thumb.mghcdn.com/dandadan.jpg",
        ]},
    }


class FakeBridge:
    """记录对 Java 桥的调用；按固定信封回放，避免依赖 Android 运行时。"""

    def __init__(self, env):
        self.env = env
        self.calls = []

    def isReady(self):
        return True

    def registerAllowHosts(self, csv):
        self.calls.append(("registerAllowHosts", csv))

    def fetchFixed(self, url, extractor, timeout_ms):
        self.calls.append(("fetchFixed", url, extractor))
        return json.dumps(self.env[extractor])

    def evalFixed(self, extractor, timeout_ms):
        self.calls.append(("evalFixed", extractor))
        return json.dumps(self.env[extractor])

    def diagnostics(self):
        return json.dumps({"ok": True, "readyState": "complete", "href": "https://1manga.co/"})


class RegistryTest(unittest.TestCase):
    def test_registry_closed_and_well_formed(self):
        self.assertTrue(spa_sources.REGISTRY)
        for sid, cfg in spa_sources.REGISTRY.items():
            with self.subTest(source=sid):
                self.assertTrue(cfg["home"].startswith("https://"))
                self.assertTrue(cfg["hosts"])
                self.assertIn(sid, spa_sources.all_sources())
                self.assertIsNotNone(cfg["work_re"])
                self.assertIsNotNone(cfg["chapter_re"])
                # 小说来源正文为文本、不收章节图，允许 image_hosts 为空；漫画来源必须登记正文图床。
                if cfg.get("kind") == "novel":
                    self.assertFalse(cfg["image_hosts"])
                    self.assertTrue(cfg["cover_hosts"])
                else:
                    self.assertTrue(cfg["image_hosts"])

    def test_supports_only_registered(self):
        self.assertTrue(spa_sources.supports("spa-1manga"))
        self.assertFalse(spa_sources.supports("evil-example"))

    def test_chapter_regex_captures_number(self):
        cfg = spa_sources.REGISTRY["spa-1manga"]
        match = cfg["chapter_re"].match("/chapter/dandadan/chapter-256")
        self.assertIsNotNone(match)
        self.assertEqual(match.group(1), "dandadan")
        self.assertEqual(match.group(2), "256")

    def test_asura_chapter_regex_has_two_groups(self):
        # alpha.10 回归：asura 章节正则须同时捕获 slug 与编号，避免取 group(2) 越界。
        cfg = spa_sources.REGISTRY["spa-asura"]
        match = cfg["chapter_re"].match(
            "/comics/omniscient-first-person-s-viewpoint-6e0e08db/chapter/1")
        self.assertIsNotNone(match)
        self.assertEqual(match.group(1), "omniscient-first-person-s-viewpoint-6e0e08db")
        self.assertEqual(match.group(2), "1")


class WhitelistClosureTest(unittest.TestCase):
    def test_non_whitelist_host_blocked_before_bridge(self):
        fake = FakeBridge(_fake_env())
        webview_bridge._bridge = lambda: fake
        res = webview_bridge.fetch_fixed("https://evil.example/", "title_text")
        self.assertFalse(res["ok"])
        self.assertEqual(res["status"], "blocked")
        self.assertFalse(any(c[0] == "fetchFixed" for c in fake.calls))

    def test_unknown_extractor_blocked_before_bridge(self):
        fake = FakeBridge(_fake_env())
        webview_bridge._bridge = lambda: fake
        res = webview_bridge.fetch_fixed("https://1manga.co/", "steal_cookies")
        self.assertFalse(res["ok"])
        self.assertEqual(res["status"], "blocked")
        self.assertIn("未知提取器", res["reason"])
        self.assertFalse(any(c[0] == "fetchFixed" for c in fake.calls))

    def test_diagnostics_degrades_without_java(self):
        def _missing():
            raise ImportError("no java")
        original = webview_bridge._bridge
        webview_bridge._bridge = _missing
        try:
            diag = webview_bridge.diagnostics()
            self.assertFalse(diag["ok"])
        finally:
            webview_bridge._bridge = original


class AdapterStageTest(unittest.TestCase):
    def setUp(self):
        self.fake = FakeBridge(_fake_env())
        self._original = webview_bridge._bridge
        webview_bridge._bridge = lambda: self.fake
        spa_sources._PAGES.clear()

    def tearDown(self):
        webview_bridge._bridge = self._original
        spa_sources._PAGES.clear()

    def test_search_filters_work_anchors(self):
        hits = spa_sources.search("spa-1manga", "dandadan")
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["title"], "Dandadan")
        self.assertEqual(hits[0]["url"], "https://1manga.co/manga/dandadan")
        # 搜索走 links 提取器封闭通道
        self.assertTrue(any(c == ("fetchFixed", "https://1manga.co/search?q=dandadan", "links")
                            for c in self.fake.calls))

    def test_directory_filters_current_work_chapters(self):
        data = spa_sources.directory("spa-1manga", "https://1manga.co/manga/dandadan")
        self.assertEqual(data["mode"], "chapters")
        urls = [row["url"] for row in data["chapters"]]
        self.assertIn("https://1manga.co/chapter/dandadan/chapter-1", urls)
        # 侧栏推荐的其它作品章节被剔除
        self.assertNotIn("https://1manga.co/chapter/other-work/chapter-9", urls)
        self.assertEqual(data["total_chapters"], len(data["chapters"]))

    def test_chapter_collects_images_and_caches(self):
        item = spa_sources.chapter("spa-1manga",
                                    "https://1manga.co/chapter/dandadan/chapter-1")
        self.assertEqual(item["mode"], "image")
        self.assertEqual(item["count"], 2)  # thumb 封面被剔除，只留正文图 CDN
        self.assertEqual(item["provider"], "spa-1manga")
        self.assertTrue(item["displayable"])
        cached = spa_sources._PAGES[item["id"]]
        self.assertEqual(cached["pages"], [
            "https://imgx.mghcdn.com/dandadan/1/1.png",
            "https://imgx.mghcdn.com/dandadan/1/2.png"])

    def test_image_serves_cached_page(self):
        item = spa_sources.chapter("spa-1manga",
                                    "https://1manga.co/chapter/dandadan/chapter-1")
        jpeg = b"\xff\xd8\xff\xe0" + b"0" * 200
        with mock.patch.object(spa_sources.p, "retry_temporary",
                               return_value=SimpleNamespace(content=jpeg)):
            media, body = spa_sources.image("spa-1manga", item["id"], 0)
        self.assertEqual(media, "image/jpeg")
        self.assertEqual(body, jpeg)

    def test_chapter_raises_when_not_ready(self):
        env = _fake_env()
        env["images"] = {"ok": False, "error": "等待页面超时"}
        self.fake.env = env
        with self.assertRaises(spa_sources.p.SourceError):
            spa_sources.chapter("spa-1manga", "https://1manga.co/chapter/dandadan/chapter-1")


class DesktopFallbackTest(unittest.TestCase):
    def test_fetch_fixed_degrades_to_playwright_without_java(self):
        original = webview_bridge._bridge

        def _missing():
            raise ImportError("no java on desktop")

        webview_bridge._bridge = _missing
        try:
            probe = mock.Mock(return_value={"ok": True, "status": "ready", "title": "T",
                                            "text_len": 3, "snippet": "abc",
                                            "links": [], "images": [], "url": "u"})
            with mock.patch.object(spa_bridge, "probe", probe):
                res = webview_bridge.fetch_fixed("https://1manga.co/", "title_text",
                                                 extra_hosts=["1manga.co"])
            self.assertTrue(res["ok"])
            self.assertEqual(res["status"], "ready")
            probe.assert_called_once()
            args, kwargs = probe.call_args
            self.assertEqual(args[0], "https://1manga.co/")
            self.assertIn("1manga.co", kwargs["allow_hosts"])
        finally:
            webview_bridge._bridge = original

    def test_eval_fixed_blocked_without_java(self):
        original = webview_bridge._bridge
        webview_bridge._bridge = lambda: (_ for _ in ()).throw(ImportError("no java"))
        try:
            res = webview_bridge.eval_fixed("title_text")
            self.assertFalse(res["ok"])
            self.assertEqual(res["status"], "blocked")
        finally:
            webview_bridge._bridge = original


class ServerWiringTest(unittest.TestCase):
    def test_spa_sources_registered(self):
        import server  # noqa: PLC0415
        for sid in spa_sources.REGISTRY:
            with self.subTest(source=sid):
                self.assertIn(sid, server.SOURCES)
                self.assertIn(sid, server.SOURCE_ADAPTERS)
                adapter = server.SOURCE_ADAPTERS[sid]
                for method in ("search", "directory", "chapter", "image"):
                    self.assertTrue(callable(getattr(adapter, method, None)))

    def test_spa_adapter_image_branch_present(self):
        # reader_image 的 fetch 分支必须能识别 spa 来源（源码契约，避免回退到 r.image）。
        import inspect
        import server  # noqa: PLC0415
        source = inspect.getsource(server.Handler.reader_image)
        self.assertIn("spa_sources.supports", source)
        self.assertIn("spa_sources.image", source)


if __name__ == "__main__":
    unittest.main()
