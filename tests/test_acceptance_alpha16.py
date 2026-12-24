# -*- coding: utf-8 -*-
"""5.0.0-alpha.16 固定清单与阈值离线契约测试（不联网、不触发验收请求）。"""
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


a16 = _load("acceptance_a16", "acceptance_5.0_alpha16.py")
a15 = _load("acceptance_a15", "acceptance_5.0_alpha15.py")


class FixedListTests(unittest.TestCase):
    def test_total_twenty(self):
        self.assertEqual(len(a16.TITLES), 20)

    def test_at_least_two_novels_and_rest_manga(self):
        novels = [t for t in a16.TITLES if t["kind"] == "novel"]
        manga = [t for t in a16.TITLES if t["kind"] == "manga"]
        self.assertGreaterEqual(len(novels), 2)
        self.assertEqual(len(novels) + len(manga), 20)

    def test_titles_unique(self):
        titles = [t["title"] for t in a16.TITLES]
        self.assertEqual(len(titles), len(set(titles)))

    def test_novel_entries_have_public_source_and_url(self):
        import site_login
        for t in a16.TITLES:
            if t["kind"] != "novel":
                continue
            self.assertTrue(t["source"])
            ok, _host, reason = site_login.validate_url(t["url"])
            self.assertTrue(ok, f"{t['title']}: {reason}")

    def test_manga_entries_have_title(self):
        for t in a16.TITLES:
            if t["kind"] == "manga":
                self.assertTrue(t["title"].strip())

    def test_diff_vs_alpha15(self):
        a15_titles = set(a15.TITLES)
        a16_titles = {t["title"] for t in a16.TITLES}
        added = a16_titles - a15_titles
        removed = a15_titles - a16_titles
        self.assertEqual(added, {"Warlock of the Magus World",
                                 "I Shall Seal the Heavens"})
        self.assertEqual(removed, {"玩乐关系", "正相反的你与我"})


class ThresholdTests(unittest.TestCase):
    def test_manga_thresholds(self):
        self.assertGreaterEqual(a16.IMG_MIN_CHAPTERS, 2)
        self.assertGreaterEqual(a16.IMG_MIN_PAGES, 2)
        self.assertGreaterEqual(a16.IMG_MIN_BYTES, 1000)
        self.assertGreaterEqual(a16.IMG_MIN_DIM, 100)

    def test_novel_thresholds(self):
        self.assertGreaterEqual(a16.TEXT_MIN_CHAPTERS, 3)
        self.assertGreaterEqual(a16.TEXT_MIN_EACH, 1)
        self.assertGreaterEqual(a16.TEXT_MIN_CHARS, 1)

    def test_output_path_under_acceptance_evidence(self):
        self.assertIn("acceptance", str(a16.OUT))
        self.assertIn("evidence", str(a16.OUT))
        self.assertEqual(a16.OUT.name, "acceptance-alpha16.json")


if __name__ == "__main__":
    unittest.main(verbosity=2)
