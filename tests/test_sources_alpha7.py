# -*- coding: utf-8 -*-
"""5.0.0-alpha.7 过滤/提取回归测试（离线 fixture，不访问网络）。

覆盖：
- 中文小说：导航/广告/版权/模板话术整行剔除，长段落保留（沿用 alpha6 fixture）；
- 英文小说：译文站导航/版权/广告话术整行剔除，长英文段落按词数保留；
- 漫画图页：海报/贴纸/礼包/头像/缩略图/logo/banner/广告域名/data URI 占位剔除，真实图页保留；
- 假阳性契约：alpha.6 复核剔除的来源不得被提升为通过。
"""
import json
import re
import unittest
from pathlib import Path

import providers as p
import wpsites

ROOT = Path(__file__).resolve().parent.parent
FIX7 = ROOT / "tests" / "fixtures" / "alpha7"
FIX6 = ROOT / "tests" / "fixtures" / "alpha6"
LEDGER = json.loads((ROOT / "source-audit-latest.json").read_text(encoding="utf-8"))
BY = {r["source"]: r for r in LEDGER["results"]}

REJECTED = [
    "ws-im-b0472bb510",  # ireader 推荐/导航壳
    "ws-im-7028648472",  # ihuaben 封面/占位
    "ws-baozimh",        # 目录抽取失败，占位/缩略图
    "ws-im-53169d7e63",  # quanbenwo 成人/擦边
]

CN_BOILERPLATE = [
    "免责声明", "仅供学习交流", "扫码关注公众号", "书友群", "QQ群",
    "上一章", "返回目录", "下一章", "最新网址", "无弹窗", "无广告",
]

EN_BOILERPLATE = [
    "Previous Chapter", "Next Chapter", "Chapter List", "Disclaimer",
    "All rights reserved", "Thanks for reading", "Advertisement",
    "Sponsor Chapter", "Source:", "Translated by",
]


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


class ChineseNovelCleaningTest(unittest.TestCase):
    def test_boilerplate_lines_removed_and_body_kept(self):
        text = wpsites.novel_text(_read(FIX6 / "novel-chapter.html"))
        self.assertGreaterEqual(len(re.findall(r"[\u4e00-\u9fff]", text)), 200)
        self.assertIn("夜色笼罩着整座小城", text)
        self.assertIn("师父临行前说过的话", text)
        for phrase in CN_BOILERPLATE:
            with self.subTest(phrase=phrase):
                self.assertNotIn(phrase, text)

    def test_clean_lines_drops_only_boilerplate(self):
        raw = "夜色笼罩着小城，江风从江面吹来。\n免责声明：版权归原作者所有。\n他继续往东走。"
        cleaned = wpsites._clean_novel_lines(raw)
        self.assertIn("夜色笼罩着小城", cleaned)
        self.assertIn("他继续往东走", cleaned)
        self.assertNotIn("免责声明", cleaned)

    def test_punct_only_lines_dropped(self):
        raw = "正文第一段。\n······················\n正文第二段。"
        cleaned = wpsites._clean_novel_lines(raw)
        self.assertIn("正文第一段", cleaned)
        self.assertIn("正文第二段", cleaned)
        self.assertNotIn("····", cleaned)


class EnglishNovelCleaningTest(unittest.TestCase):
    def test_english_boilerplate_removed_and_paragraphs_kept(self):
        text = wpsites.novel_text(_read(FIX7 / "novel-chapter-en.html"))
        words = len(re.findall(r"[A-Za-z]+", text))
        self.assertGreaterEqual(words, 60)
        self.assertIn("rain had not stopped", text)
        self.assertIn("crossroads", text)
        for phrase in EN_BOILERPLATE:
            with self.subTest(phrase=phrase):
                self.assertNotIn(phrase, text)


class ComicPageFilterTest(unittest.TestCase):
    def _image_urls(self, html: str):
        from lxml import html as lxml_html
        tree = lxml_html.fromstring(html)
        urls = []
        for node in tree.xpath("//img"):
            for attr in ("data-original", "data-src", "src"):
                val = node.get(attr)
                if val and not val.startswith(("data:", "blob:")):
                    urls.append(val)
                    break
        return urls

    def test_poster_sticker_gift_avatar_thumb_and_ad_removed(self):
        urls = self._image_urls(_read(FIX7 / "comic-chapter.html"))
        cleaned = p.clean_pages(urls)
        self.assertEqual(len(cleaned), 5)
        for n in range(1, 6):
            self.assertTrue(any(f"/{n:03d}.jpg" in u for u in cleaned))
        joined = " ".join(cleaned)
        for junk in ("logo.png", "banner.jpg", "avatar.png", "poster.jpg",
                     "sticker.png", "gift.png", "200x300.jpg", "doubleclick.net"):
            self.assertNotIn(junk, joined)

    def test_data_uri_and_blob_always_dropped(self):
        urls = ["data:image/gif;base64,R0lGODlhAQAB", "blob:https://x/y",
                "https://img.example.com/001.jpg"]
        cleaned = p.clean_pages(urls)
        self.assertEqual(cleaned, ["https://img.example.com/001.jpg"])

    def test_junk_url_keywords_filtered(self):
        urls = [
            "https://img.example.com/logo.svg",
            "https://img.example.com/avatar.png",
            "https://img.example.com/poster.jpg",
            "https://img.example.com/thumb-200x300.jpg",
            "https://img.example.com/001.jpg",
            "https://img.example.com/002.jpg",
        ]
        cleaned = p.clean_pages(urls)
        self.assertEqual(len(cleaned), 2)
        self.assertTrue(cleaned[0].endswith("/001.jpg"))


class RejectedNotPromotedContract(unittest.TestCase):
    def test_rejected_rows_are_not_ok(self):
        for sid in REJECTED:
            with self.subTest(source=sid):
                self.assertIn(sid, BY)
                self.assertFalse(BY[sid]["ok"], f"{sid} 被误提升为通过")

    def test_rejected_rows_carry_reason(self):
        for sid in REJECTED:
            with self.subTest(source=sid):
                self.assertTrue(BY[sid].get("error"), f"{sid} 缺少失败原因")


if __name__ == "__main__":
    unittest.main()
