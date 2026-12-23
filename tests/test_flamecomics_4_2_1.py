# -*- coding: utf-8 -*-
"""4.2.1：Flame Comics 适配器契约测试（搜索过滤、目录排序、图页构造与白名单）。"""
import unittest
from unittest import mock

import flamecomics


class FlameSearchTest(unittest.TestCase):
    def test_search_filters_and_sorts(self):
        rows = [
            {"id": 143, "title": "Solo Leveling: Ragnarok", "cover": "https://cdn.flamecomics.xyz/c.jpg"},
            {"id": 1, "title": "Solo Leveling", "cover": ""},
            {"id": 9, "title": "Other Story", "cover": ""},
        ]
        with mock.patch.object(flamecomics, "_browse_rows", return_value=rows):
            found = flamecomics.search("Solo Leveling")
        self.assertEqual([row["url"] for row in found],
                         ["https://flamecomics.xyz/series/1",
                          "https://flamecomics.xyz/series/143"])
        self.assertEqual(found[0]["title"], "Solo Leveling")


class FlameDirectoryTest(unittest.TestCase):
    def test_directory_sorts_and_formats(self):
        props = {
            "series": {"series_id": 1, "title": "Solo Leveling"},
            "chapters": [
                {"chapter": "2.00", "title": "", "token": "b" * 16},
                {"chapter": "1.00", "title": "Start", "token": "a" * 16},
                {"chapter": "bad", "title": "", "token": "x"},
            ],
        }
        with mock.patch.object(flamecomics, "_next_data", return_value=props):
            data = flamecomics.directory("https://flamecomics.xyz/series/1")
        self.assertEqual(data["mode"], "chapters")
        self.assertEqual([c["title"] for c in data["chapters"]],
                         ["Chapter 1 - Start", "Chapter 2"])
        self.assertEqual(data["chapters"][0]["url"],
                         "https://flamecomics.xyz/series/1/" + "a" * 16)


class FlameChapterTest(unittest.TestCase):
    def test_chapter_builds_pages_from_next_data(self):
        props = {
            "chapter": {
                "series_id": 1, "chapter": "1.00", "chapter_title": "",
                "images": {
                    "1": {"name": "02-24.jpg"},
                    "0": {"name": "01-27.jpg"},
                    "2": {"name": "read_on_flame_1.webp"},
                },
            }
        }
        token = "3efdb83fccbc577a"
        with mock.patch.object(flamecomics, "_next_data",
                               return_value=(props, "Solo Leveling - Chapter 1 - Flame Comics")):
            data = flamecomics.chapter(f"https://flamecomics.xyz/series/1/{token}")
        self.assertEqual(data["series"], "Solo Leveling")
        self.assertEqual(data["title"], "Chapter 1")
        self.assertEqual(data["pages"], [
            f"https://cdn.flamecomics.xyz/uploads/images/series/1/{token}/01-27.jpg",
            f"https://cdn.flamecomics.xyz/uploads/images/series/1/{token}/02-24.jpg",
        ])
        self.assertTrue(all(flamecomics.valid_image(url) for url in data["pages"]))


class FlameUrlRuleTest(unittest.TestCase):
    def test_work_and_image_rules(self):
        self.assertTrue(flamecomics.work_url("https://flamecomics.xyz/series/143"))
        self.assertFalse(flamecomics.work_url("https://flamecomics.xyz/series/0"))
        self.assertFalse(flamecomics.work_url("https://evil.example/series/143"))
        self.assertTrue(flamecomics.valid_image(
            "https://cdn.flamecomics.xyz/uploads/images/series/143/" + "b" * 16 + "/01-27.jpg"))
        self.assertFalse(flamecomics.valid_image(
            "https://cdn.flamecomics.xyz/assets/read/read_on_flame_1.webp"))
        self.assertFalse(flamecomics.valid_image(
            "https://cdn.flamecomics.xyz/uploads/images/series/143/" + "b" * 16 + "/../x.jpg"))


if __name__ == "__main__":
    unittest.main()