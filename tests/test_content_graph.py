# -*- coding: utf-8 -*-
import unittest
import content_graph as cg


class ContentGraphTests(unittest.TestCase):
    def test_titles_and_numbers(self):
        self.assertEqual(cg.normalize_title("《Re:0》 从零开始"), cg.normalize_title("re:0从零开始"))
        self.assertEqual(cg.identity_key("《狼与香辛料》", "支倉凍砂"), cg.identity_key("狼与香辛料", "支倉凍砂"))
        self.assertNotEqual(cg.identity_key("A", "作者1"), cg.identity_key("A", "作者2"))
        for title, expected in [("第12话 决战", 12.0), ("第十二话", 12.0), ("第一百零三回", 103.0),
                                ("Ch. 25.5", 25.5), ("vol.3", 3.0), ("第1话", 1.0), ("十", 10.0)]:
            self.assertEqual(cg.chapter_number(title), expected, title)
        self.assertIsNone(cg.chapter_number("后记"))
        self.assertEqual(cg.chapter_kind("第一卷"), "volume")
        self.assertEqual(cg.chapter_kind("番外篇 小剧场"), "special")
        self.assertEqual(cg.chapter_kind("第3话 前进"), "chapter")

    def test_align_editions_best_and_fallback(self):
        editions = [
            {"source": "low", "score": 1, "chapters": [
                {"title": "第1话", "url": "https://low/1"}, {"title": "第2话", "url": "https://low/2"},
                {"title": "番外", "url": "https://low/sp"}]},
            {"source": "good", "score": 10, "verified": True, "chapters": [
                {"title": "第1话", "url": "https://good/1"}, {"title": "第2话", "url": "https://good/2"},
                {"title": "第3话", "url": "https://good/3"}]},
        ]
        result = cg.align_editions(editions)
        self.assertEqual(result["best"], "good")
        self.assertEqual(result["order"], ["good", "low"])
        self.assertEqual(result["matched"], 4)
        keys = [slot["key"] for slot in result["slots"]]
        self.assertEqual(keys, ["chapter:1", "chapter:2", "chapter:3", "special:title:番外"])
        first = result["slots"][0]
        self.assertEqual(first["order"], ["good", "low"])
        self.assertEqual(first["sources"]["low"]["url"], "https://low/1")
        # 主源失败后可直接取槽里的下一来源
        second = result["slots"][0]["sources"][result["slots"][0]["order"][1]]
        self.assertEqual(second["url"], "https://low/1")

    def test_align_volumes_and_titles(self):
        result = cg.align_editions([
            {"source": "a", "chapters": [{"title": "第一卷 启程", "url": "a/v1"}]},
            {"source": "b", "chapters": [{"title": "Vol.1", "url": "b/v1"}]},
        ])
        self.assertEqual(result["matched"], 1)
        self.assertEqual(result["slots"][0]["kind"], "volume")
        self.assertEqual(set(result["slots"][0]["sources"]), {"a", "b"})

    def test_relations(self):
        graph = cg.work_relations({"id": "w1", "title": "狼与香辛料", "kind": "novel"}, [
            {"id": "m1", "title": "狼与香辛料 漫画", "kind": "manga", "relation": "manga"},
            {"id": "a1", "title": "狼与香辛料 动画", "kind": "anime", "relation": "anime", "year": 2008},
        ])
        self.assertEqual(len(graph["nodes"]), 3)
        self.assertEqual(len(graph["edges"]), 2)
        self.assertEqual(graph["nodes"][0]["relation"], "self")


if __name__ == "__main__":
    unittest.main()