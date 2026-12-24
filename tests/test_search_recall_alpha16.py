# -*- coding: utf-8 -*-
"""5.0.0-alpha.16 搜索别名 / 译名召回回归测试（纯离线，不依赖网络）。

覆盖：
- 「脑洞学生会」↔「学生会也有洞」及日 / 英 / 繁中变体同组召回；
- 跨语言 / 简称 / 大小写 / 空格 / 标点归一；未知词 / 罗马音回退；
- 跨源同名归并；缓存损坏自愈；别名文件损坏退化空表；
- alpha.16 修复：非精确命中的 ≥3 字查询走包含 / 模糊兜底不再抛 TypeError。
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
    "脑洞学生会", "学生会也有洞", "生徒会にも穴はある！",
    "Even the Student Council Has Its Holes!",
    "Seitokai ni mo Ana wa Aru!",
    "There Is Also a Hole in the Student Organization!",
    "腦洞學生會", "生徒会にも穴はある", "学生会有个洞", "脑洞学生会有洞",
]


def _group_of(query: str):
    return sr.expand_query(query)["group"]


class RecallAliasGroupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sr.reset_alias_cache()

    def test_target_group_variants_same_group(self):
        """所有简 / 繁 / 日 / 英 / 别称变体都归到同一别名组。"""
        groups = {}
        for name in VARIANTS:
            g = _group_of(name)
            self.assertIsNotNone(g, f"未命中别名组: {name}")
            groups[name] = g.get("zh")
        first = groups[TARGET_ZH]
        for name, zh in groups.items():
            self.assertEqual(zh, first, f"变体 {name} 未与 {TARGET_ZH} 同组")

    def test_normalization_case_space_punct(self):
        """大小写 / 多余空格 / 标点归一后仍命中同组。"""
        for q in ["  even  the student council has its holes! ",
                  "EVEN THE STUDENT COUNCIL HAS ITS HOLES",
                  "生徒会にも穴はある！", "腦洞 學生會"]:
            g = _group_of(q)
            self.assertIsNotNone(g, f"归一未命中: {q}")
            self.assertEqual(g.get("zh"), TARGET_ZH)

    def test_variants_carry_cross_language_names(self):
        exp = sr.expand_query(TARGET_ZH)
        variants = exp["variants"]
        self.assertIn(sr.normalize("学生会也有洞"), variants)
        self.assertIn(sr.normalize("生徒会にも穴はある！"), variants)
        self.assertIn(sr.normalize("Even the Student Council Has Its Holes!"), variants)
        self.assertIn(sr.normalize("Seitokai ni mo Ana wa Aru!"), variants)
        # 旧版误挂的无关英文名已从别名组剔除，不再作为检索变体扩散
        self.assertNotIn(sr.normalize("The Student Council's Pet"), variants)
        self.assertEqual(exp["group"].get("en"),
                         "Even the Student Council Has Its Holes!")

    def test_unknown_word_fallback_raw(self):
        exp = sr.expand_query("完全不存在的虚构作品ZZQX")
        self.assertIsNone(exp["group"])
        self.assertEqual(exp["match_level"], "raw")
        self.assertTrue(exp["variants"])

    def test_romaji_in_group(self):
        exp = sr.expand_query("seitokai ni mo ana wa aru")
        self.assertIsNotNone(exp["group"])
        self.assertEqual(exp["group"].get("zh"), TARGET_ZH)

    def test_short_query_no_crash(self):
        """≤2 字查询不走兜底匹配，直接 raw，不抛错。"""
        for q in "学生", "a", "洞":
            exp = sr.expand_query(q)
            self.assertIn(exp["match_level"], ("raw", "fuzzy"))

    def test_non_exact_long_query_no_typeerror(self):
        """alpha.16 回归：非精确命中的 ≥3 字查询走包含 / 模糊兜底，不再抛 TypeError。

        旧实现把不可哈希的 dict 组对象塞进 set 做包含去重，命中包含分支即崩溃。
        """
        for q in ["学生会", "脑洞学生", "学生会有洞洞"]:
            try:
                sr.expand_query(q)
            except TypeError as exc:  # pragma: no cover - 回归断言
                self.fail(f"查询 {q} 触发 TypeError: {exc}")

    def test_cross_source_merge(self):
        items = [
            {"title": "脑洞学生会", "source": "src-a"},
            {"title": "学生会也有洞", "source": "src-b"},
            {"title": "生徒会にも穴はある！", "source": "src-c"},
            {"title": "Even the Student Council Has Its Holes!", "source": "src-d"},
        ]
        res = sr.recall_search(items, TARGET_ZH)
        self.assertEqual(len(res["merged"]), 1)
        merged = res["merged"][0]
        self.assertEqual(set(merged["cross_sources"]), {"src-a", "src-b", "src-c", "src-d"})
        self.assertGreaterEqual(merged["recall"]["score"], 88.0)

    def test_score_tier_alias_hit(self):
        res = sr.recall_search([{"title": "学生会也有洞", "source": "x"}], TARGET_ZH)
        row = res["results"][0]
        self.assertIn(row["recall"]["tier"], (sr.TIER_EXACT, sr.TIER_ALIAS))


class RecallCacheResilienceTests(unittest.TestCase):
    def tearDown(self):
        sr.ALIAS_FILE = sr.ROOT / "aliases.json"
        sr.reset_alias_cache()

    def test_corrupt_cache_self_heal(self):
        sr._ALIAS_CACHE = "garbage"  # type: ignore[assignment]
        self.assertIsNotNone(sr.alias_index())
        sr._ALIAS_CACHE = {"groups": None}  # type: ignore[assignment]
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
