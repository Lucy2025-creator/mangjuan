# -*- coding: utf-8 -*-
"""5.0.0-alpha.17 固定清单与阈值离线契约测试（不联网、不触发验收请求）。"""
import importlib.util
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOOP = ROOT / "audit-loop"
sys.path.insert(0, str(LOOP))


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, LOOP / rel)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


a17 = _load("acceptance_a17", "acceptance_5.0_alpha17.py")
a16 = _load("acceptance_a16", "acceptance_5.0_alpha16.py")


class FixedListTests(unittest.TestCase):
    def test_total_twenty(self):
        self.assertEqual(len(a17.TITLES), 20)

    def test_at_least_two_novels_and_rest_manga(self):
        novels = [t for t in a17.TITLES if t["kind"] == "novel"]
        manga = [t for t in a17.TITLES if t["kind"] == "manga"]
        self.assertGreaterEqual(len(novels), 2)
        self.assertEqual(len(novels) + len(manga), 20)

    def test_titles_unique(self):
        titles = [t["title"] for t in a17.TITLES]
        self.assertEqual(len(titles), len(set(titles)))

    def test_novel_entries_have_public_source_and_url(self):
        import site_login
        for t in a17.TITLES:
            if t["kind"] != "novel":
                continue
            self.assertTrue(t["source"])
            ok, _host, reason = site_login.validate_url(t["url"])
            self.assertTrue(ok, f"{t['title']}: {reason}")

    def test_manga_entries_have_title(self):
        for t in a17.TITLES:
            if t["kind"] == "manga":
                self.assertTrue(t["title"].strip())

    def test_diff_vs_alpha16(self):
        a16_titles = {t["title"] for t in a16.TITLES}
        a17_titles = {t["title"] for t in a17.TITLES}
        added = a17_titles - a16_titles
        removed = a16_titles - a17_titles
        self.assertEqual(added, {"大唐剑神，一声剑来斩八十一仙", "葬送的芙莉莲"})
        self.assertEqual(removed, {"关于我转生变成史莱姆这档事", "游戏人生零"})


class ThresholdTests(unittest.TestCase):
    def test_manga_thresholds(self):
        self.assertGreaterEqual(a17.IMG_SAMPLE_CHAPTERS, 5)
        self.assertGreaterEqual(a17.IMG_MIN_CHAPTERS, 5)
        self.assertGreaterEqual(a17.IMG_MIN_PAGES, 2)
        self.assertGreaterEqual(a17.IMG_MIN_BYTES, 1000)
        self.assertGreaterEqual(a17.IMG_MIN_DIM, 100)

    def test_novel_thresholds(self):
        self.assertGreaterEqual(a17.TEXT_MIN_CHAPTERS, 5)
        self.assertGreaterEqual(a17.TEXT_MIN_EACH, 1)
        self.assertGreaterEqual(a17.TEXT_MIN_CHARS, 1)

    def test_image_text_floors_unchanged_from_alpha16(self):
        self.assertEqual(a17.IMG_MIN_PAGES, a16.IMG_MIN_PAGES)
        self.assertEqual(a17.IMG_MIN_BYTES, a16.IMG_MIN_BYTES)
        self.assertEqual(a17.IMG_MIN_DIM, a16.IMG_MIN_DIM)
        self.assertEqual(a17.TEXT_MIN_EACH, a16.TEXT_MIN_EACH)
        self.assertEqual(a17.TEXT_MIN_CHARS, a16.TEXT_MIN_CHARS)

    def test_output_path_under_acceptance_evidence(self):
        self.assertIn("acceptance", str(a17.OUT))
        self.assertIn("evidence", str(a17.OUT))
        self.assertEqual(a17.OUT.name, "acceptance-alpha17.json")


if __name__ == "__main__":
    unittest.main(verbosity=2)
