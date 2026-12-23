# -*- coding: utf-8 -*-
"""4.2.2：/manga/<slug>/<任意语种前缀>-<话号>/ 形态的章节识别回归。"""
import unittest

import wpsites


class TailChapterRuleTest(unittest.TestCase):
    def test_is_chapter_accepts_localized_tail(self):
        cases = [
            "https://merlinmanga.com/manga/one-piece/bolum-1198/",
            "https://manga-lc.net/manga/one-piece/%e0%b8%95%e0%b8%ad%e0%b8%99%e0%b8%97%e0%b8%b5%e0%b9%88-839/",
            "https://example.com/manga/one-piece/capitulo-12/",
        ]
        for url in cases:
            self.assertTrue(wpsites.is_chapter(url), url)

    def test_is_chapter_rejects_work_page(self):
        for url in ("https://merlinmanga.com/manga/one-piece/",
                    "https://manga-lc.net/manga/one-piece/",
                    "https://example.com/manga/one-piece"):
            self.assertFalse(wpsites.is_chapter(url), url)

    def test_directory_accepts_tail_number_links(self):
        html = "".join(
            f'<a href="/manga/one-piece/bolum-{n}/">Bolum {n}</a>' for n in (1, 2, 3))
        original = wpsites.fetch_html
        wpsites.fetch_html = lambda url, home="": html  # type: ignore[assignment]
        wpsites.LAST_FETCH_URL.clear()
        try:
            data = wpsites.directory("https://example.com/manga/one-piece/",
                                     "https://example.com")
        finally:
            wpsites.fetch_html = original
        self.assertGreaterEqual(len(data["chapters"]), 3)
        self.assertTrue(all("bolum-" in row["url"] for row in data["chapters"]))


if __name__ == "__main__":
    unittest.main()