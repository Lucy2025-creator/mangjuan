# -*- coding: utf-8 -*-
"""5.0.0-alpha.6 阅读器体验优化回归测试。

覆盖：
- 离线缓存命中/体积/页数状态（reader2 现有后端接口契约）；
- 前端 alpha6 纯函数与新增控件（node 静态校验 harness）；
- 阅读器 HTML/JS 不丢失既有测试选择器。

所有离线用例落在 .test-tmp 临时目录，不读写真实 userdata。
"""
import shutil
import subprocess
import unittest
from pathlib import Path

import reading
import reader2

ROOT = Path(__file__).resolve().parent.parent
TMP = ROOT / ".test-tmp"


class OfflineCacheAlpha6Tests(unittest.TestCase):
    def setUp(self):
        TMP.mkdir(exist_ok=True)
        self.root = TMP / f"reader-alpha6-{id(self)}"
        self.root.mkdir(parents=True)
        self.saved = (reader2.OFFLINE_DIR, reader2.NOTES_FILE)
        reader2.OFFLINE_DIR = self.root / "offline"
        reader2.NOTES_FILE = self.root / "reader-notes.json"
        reader2.reset_cache()
        self._orig_manifest = reading.manifest
        self._orig_image = reading.image
        self._orig_worker = reader2._ensure_worker
        reader2._ensure_worker = lambda: None  # 测试内不启动后台线程

    def tearDown(self):
        reader2.reset_cache()
        reader2.OFFLINE_DIR, reader2.NOTES_FILE = self.saved
        reading.manifest = self._orig_manifest
        reading.image = self._orig_image
        reader2._ensure_worker = self._orig_worker
        shutil.rmtree(self.root, ignore_errors=True)

    def _patch_reader(self, pages=3, fail_on=None):
        def manifest(source, url):
            return {"mode": "image", "count": pages, "title": "第一话",
                    "series": "作品", "url": url, "text": "正文。"}

        def image(key, page, source="", url=""):
            if fail_on is not None and page in fail_on:
                raise Exception("模拟下载失败")
            return "image/png", bytes([page + 1, 2, 3])

        reading.manifest = manifest
        reading.image = image

    def _run_chapter(self, url="https://example.com/ch/a6", pages=3):
        self._patch_reader(pages)
        job = reader2.enqueue([{"source": "demo", "url": url, "title": "第一话", "series": "作品"}])[0]
        reader2._run_job(reader2._STATE["jobs"][job["id"]])
        return job

    def test_offline_chapter_reports_size_count_and_image(self):
        self._run_chapter(pages=3)
        item = reader2.chapter("demo", "https://example.com/ch/a6")
        self.assertTrue(item["offline"])
        self.assertTrue(item["saved"])
        self.assertEqual(item["count"], 3)
        status = reader2.status()
        cached = [row for row in status["items"] if row["key"] == item["id"]]
        self.assertEqual(len(cached), 1)
        self.assertGreater(cached[0]["bytes"], 0)
        self.assertEqual(cached[0]["count"], 3)
        self.assertGreaterEqual(status["used"], cached[0]["bytes"])
        media, raw = reader2.image(item["id"], 1)
        self.assertEqual(media, "image/png")
        self.assertEqual(raw, b"\x02\x02\x03")

    def test_offline_image_rejects_bad_key_and_page(self):
        self._run_chapter()
        self.assertIsNone(reader2.image("../x", 0))
        self.assertIsNone(reader2.image("a" * 32, -1))
        self.assertIsNone(reader2.image("a" * 32, 10000))

    def test_offline_miss_returns_none(self):
        self.assertIsNone(reader2.chapter("demo", "https://example.com/missing"))


class ReaderFrontendAlpha6Tests(unittest.TestCase):
    def test_node_layout_harness_passes(self):
        harness = ROOT / "tests" / "reader_alpha6_layout.js"
        proc = subprocess.run(["node", str(harness)], capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("narrow", proc.stdout)

    def test_reader_js_exposes_alpha6_helpers(self):
        source = (ROOT / "reader.js").read_text(encoding="utf-8")
        for symbol in ("zoneTapDirection", "clampScrollRatio", "refreshOfflineChip",
                       "restoreScrollRatio", "saveScrollRatio"):
            self.assertIn(symbol, source, f"reader.js 缺少 {symbol}")
        # 既有选择器/纯函数不得被移除
        for symbol in ("layoutTranslationBoxes", "boxToPx", "rectIou", "findFreeSlot", "MJReader3"):
            self.assertIn(symbol, source)

    def test_reader_html_keeps_existing_controls_and_adds_alpha6(self):
        html = (ROOT / "reader.html").read_text(encoding="utf-8")
        # 既有回归选择器
        for existing in ("pages", "translations", "translation-lines", "translation-title",
                         "page-progress", "state-chip", "reader-theme", "brightness", "eye-care"):
            self.assertIn(f'id="{existing}"', html, f"既有控件 #{existing} 丢失")
        # alpha6 新增
        for added in ("tap-zones", "translation-collapse", "translation-grip"):
            self.assertIn(f'id="{added}"', html, f"alpha6 控件 #{added} 缺失")

    def test_reader_css_contains_alpha6_sections(self):
        css = (ROOT / "reader.css").read_text(encoding="utf-8")
        for marker in ("tap-zones", "mjShimmer", "translation-grip", "data-collapsed", "panel-height"):
            self.assertIn(marker, css, f"reader.css 缺少 {marker}")


if __name__ == "__main__":
    unittest.main()
