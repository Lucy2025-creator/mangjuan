# -*- coding: utf-8 -*-
"""alpha.16 别名召回离线回归：脑洞学生会组译名修正 + 跨语言变体同组。

不发起网络请求；仅离线读取 aliases.json 与 search_recall 归一化索引。
"""
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import search_recall as sr  # noqa: E402


class AliasFileIntegrity(unittest.TestCase):
    def test_json_valid_and_group_count_preserved(self):
        data = json.loads((ROOT / "aliases.json").read_text(encoding="utf-8"))
        self.assertIsInstance(data, list)
        self.assertGreaterEqual(len(data), 102)
        zh = [g["zh"] for g in data]
        self.assertEqual(len(zh), len(set(zh)))

    def test_loadable_no_duplicate_index(self):
        groups = sr.load_alias_groups()
        self.assertGreaterEqual(len(groups), 102)


class StudentCouncilAliasGroup(unittest.TestCase):
    """生徒会にも穴はある！ 组：简/繁/日/英/罗马音同组，错误旧译名剔除。"""

    def test_zh_variants_resolve_to_group(self):
        for q in ["脑洞学生会", "学生会也有洞", "学生会也有洞！", "学生会有个洞", "脑洞学生会有洞"]:
            hit = sr.matching_alias(q)
            self.assertIsNotNone(hit, f"{q} 未召回")
            self.assertEqual(hit["zh"], "脑洞学生会", f"{q} 归并到 {hit['zh']}")

    def test_ja_romaji_en_variants_resolve_to_group(self):
        cases = [
            "生徒会にも穴はある！",
            "生徒会にも穴はある",
            "Seitokai ni mo Ana wa Aru!",
            "Even the Student Council Has Its Holes!",
            "There Is Also a Hole in the Student Organization!",
        ]
        for q in cases:
            hit = sr.matching_alias(q)
            self.assertIsNotNone(hit, f"{q} 未召回")
            self.assertEqual(hit["zh"], "脑洞学生会", f"{q} 归并到 {hit['zh']}")

    def test_wrong_old_english_alias_removed(self):
        # 旧版误挂的 "The Student Council's Pet" 与本作无关，不应再归入该组。
        hit = sr.matching_alias("Student Council's Pet")
        if hit is not None:
            self.assertNotEqual(hit["zh"], "脑洞学生会")


if __name__ == "__main__":
    unittest.main()
