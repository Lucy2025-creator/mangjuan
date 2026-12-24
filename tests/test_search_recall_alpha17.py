# -*- coding: utf-8 -*-
"""5.0.0-alpha.17 搜索别名 / 跨语言召回回归测试（纯离线，不依赖网络）。

覆盖：
- 「脑洞学生会」↔「学生会也有洞」↔ 官方英文标题 ↔ 罗马音 ↔ 另一英文译名 ↔ 日文 ↔ 繁中 同组；
- 大小写 / 空格 / 标点 / 繁简归一；未知词 / 短词回退；
- 跨源（简/繁/日/英/罗马音）归并为一条，cross_sources 齐全；
- 缓存损坏自愈；别名文件损坏退化空表；不抛 TypeError。
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import search_recall as sr  # noqa: E402

TARGET_ZH = "脑洞学生会"
VARIANTS = [
    "脑洞学生会", "学生会也有洞", "学生会也有洞！", "學生會也有洞！",
    "生徒会にも穴はある！", "生徒会にも穴はある",
    "Even the Student Council Has Its Holes!",
    "Seitokai ni mo Ana wa Aru!",
    "There Is Also a Hole in the Student Organization!",
    "腦洞學生會", "学生会有个洞", "脑洞学生会有洞",
]


def _group_of(query: str):
    return sr.expand_query(query)["group"]


class RecallAlpha17GroupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sr.reset_alias_cache()

    def test_all_variants_same_group(self):
        groups = {}
        for name in VARIANTS:
            g = _group_of(name)
            self.assertIsNotNone(g, f"未命中别名组: {name}")
            groups[name] = g.get("zh")
        first = groups[TARGET_ZH]
        for name, zh in groups.items():
            self.assertEqual(zh, first, f"变体 {name} 未与 {TARGET_ZH} 同组")

    def test_english_and_romaji_carry_variants(self):
        exp = sr.expand_query("Even the Student Council Has Its Holes!")
        variants = exp["variants"]
        self.assertIn(sr.normalize("学生会也有洞"), variants)
        self.assertIn(sr.normalize("生徒会にも穴はある！"), variants)
        self.assertIn(sr.normalize("Seitokai ni mo Ana wa Aru!"), variants)
        self.assertEqual(exp["group"].get("en"),
                         "Even the Student Council Has Its Holes!")

    def test_romaji_exact_variant(self):
        exp = sr.expand_query("seitokai ni mo ana wa aru!")
        self.assertIsNotNone(exp["group"])
        self.assertEqual(exp["group"].get("zh"), TARGET_ZH)

    def test_normalization_case_space_punct(self):
        for q in ["  even  the STUDENT council has its holes! ",
                  "EVEN THE STUDENT COUNCIL HAS ITS HOLES",
                  "  seitokai  ni mo ana wa aru! ",
                  "腦洞 學生會"]:
            g = _group_of(q)
            self.assertIsNotNone(g, f"归一未命中: {q}")
            self.assertEqual(g.get("zh"), TARGET_ZH)

    def test_unknown_word_raw_fallback(self):
        exp = sr.expand_query("完全不存在的虚构作品QQZ1")
        self.assertIsNone(exp["group"])
        self.assertEqual(exp["match_level"], "raw")
        self.assertTrue(exp["variants"])

    def test_short_query_no_crash(self):
        for q in "学生", "a", "洞", "seitok":
            try:
                sr.expand_query(q)
            except TypeError as exc:  # pragma: no cover
                self.fail(f"查询 {q} 触发 TypeError: {exc}")

    def test_cross_source_merge_multilingual(self):
        items = [
            {"title": "脑洞学生会", "source": "src-a"},
            {"title": "学生会也有洞", "source": "src-b"},
            {"title": "生徒会にも穴はある！", "source": "src-c"},
            {"title": "Even the Student Council Has Its Holes!", "source": "src-d"},
            {"title": "Seitokai ni mo Ana wa Aru!", "source": "src-e"},
            {"title": "毫不相干的另一部", "source": "src-f"},
        ]
        res = sr.recall_search(items, TARGET_ZH)
        self.assertEqual(len(res["merged"]), 2)
        main = next(m for m in res["merged"] if m["title"] == TARGET_ZH)
        self.assertEqual(set(main["cross_sources"]),
                         {"src-a", "src-b", "src-c", "src-d", "src-e"})
        self.assertGreaterEqual(main["recall"]["score"], 88.0)

    def test_score_tier_for_alias_title(self):
        res = sr.recall_search([{"title": "Seitokai ni mo Ana wa Aru!", "source": "x"}],
                               TARGET_ZH)
        row = res["results"][0]
        self.assertIn(row["recall"]["tier"], (sr.TIER_EXACT, sr.TIER_ALIAS))


class RecallCacheResilienceTests(unittest.TestCase):
    def tearDown(self):
        sr.ALIAS_FILE = sr.ROOT / "aliases.json"
        sr.reset_alias_cache()

    def test_corrupt_cache_self_heal(self):
        sr._ALIAS_CACHE = "garbage"  # type: ignore[assignment]
        self.assertIsNotNone(sr.alias_index())
        sr._ALIAS_CACHE = {"groups": None, "index": None}  # type: ignore[assignment]
        self.assertIsNotNone(sr.alias_index())

    def test_broken_alias_file_degrades(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "aliases.json"
            bad.write_text("{not json", encoding="utf-8")
            sr.ALIAS_FILE = bad
            sr.reset_alias_cache()
            self.assertEqual(sr.load_alias_groups(), [])
            exp = sr.expand_query(TARGET_ZH)
            self.assertIsNone(exp["group"])
            self.assertEqual(exp["match_level"], "raw")


if __name__ == "__main__":
    unittest.main()
