# -*- coding: utf-8 -*-
"""alpha.20 webbridge 作品页定位回归（离线，不依赖外网）。

覆盖潇湘书院 ws-im-06bfe5a97f 类问题：/book/<id> 作品页曾被当章节页抓成
3 张假图；修复后应跳过「作品目录 / chapterlist」伪章节，定位首章正文，
并带上下一章链接。
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import webbridge  # noqa: E402
import wpsites  # noqa: E402


BOOK = "https://www.xxsy.net/book/22599195901880604"
CH1 = "https://www.xxsy.net/chapter/22599195901880604/61553709159003319"
CH2 = "https://www.xxsy.net/chapter/22599195901880604/60664320350462862"


class WebbridgeAlpha20Tests(unittest.TestCase):
    def test_chapter_urls_skips_chapterlist_and_nav_rows(self):
        rows = [
            {"title": "作品目录", "url": "https://www.xxsy.net/chapterlist/22599195901880604"},
            {"title": "目录", "url": "https://www.xxsy.net/chapter/22599195901880604/1"},
            {"title": "第44章 你能撑船啊", "url": CH1},
            {"title": "第一章", "url": CH2},
        ]
        self.assertEqual(webbridge._chapter_urls(rows), [CH1, CH2])

    def test_work_url_resolves_first_chapter_with_next_link(self):
        source = "ws-im-06bfe5a97f"
        with mock.patch.object(webbridge, "HOMES", {source: {"home": "https://www.xxsy.net", "name": "潇湘书院"}}), \
             mock.patch.object(wpsites, "is_chapter", side_effect=lambda u: "/chapter/" in u), \
             mock.patch.object(webbridge, "_work_chapter_urls", return_value=[CH1, CH2, "https://www.xxsy.net/chapter/22599195901880604/3"]), \
             mock.patch.object(wpsites, "read", return_value={"mode": "text", "text": "正文" * 200, "title": "第44章"}) as read:
            item = webbridge.open_chapter(source, BOOK)
        read.assert_called_once_with(CH1, "https://www.xxsy.net")
        self.assertEqual(item["mode"], "text")
        self.assertEqual(item["url"], CH1)
        self.assertEqual(item["next"], CH2)
        self.assertEqual(item["previous"], "")

    def test_genuine_chapter_url_not_redirected(self):
        source = "ws-im-06bfe5a97f"
        with mock.patch.object(webbridge, "HOMES", {source: {"home": "https://www.xxsy.net", "name": "潇湘书院"}}), \
             mock.patch.object(wpsites, "is_chapter", side_effect=lambda u: "/chapter/" in u), \
             mock.patch.object(webbridge, "_work_chapter_urls", side_effect=AssertionError("不应回目录")), \
             mock.patch.object(wpsites, "directory", return_value={"chapters": [{"url": CH1}, {"url": CH2}]}), \
             mock.patch.object(wpsites, "read", return_value={"mode": "text", "text": "正文" * 200, "title": "第44章"}):
            item = webbridge.open_chapter(source, CH1)
        self.assertEqual(item["url"], CH1)
        self.assertEqual(item["next"], CH2)


if __name__ == "__main__":
    unittest.main(verbosity=2)