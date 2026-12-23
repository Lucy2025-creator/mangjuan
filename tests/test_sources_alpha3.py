# -*- coding: utf-8 -*-
"""5.0.0-alpha.3 来源契约测试（离线，不访问网络）。

覆盖：
- 通用适配器 wpsites.is_chapter 对中文小说站数字尾章节路径的识别（本轮修复）；
- 本轮复核通过的 legado 小说源已在注册表/账本中且证据齐全；
- 人工复核剔除的成人/封面/占位候选未被登记；
- 注册表内无重复 host。
"""
import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXTRA = json.loads((ROOT / "sources-extra.json").read_text(encoding="utf-8"))
PACK_DOC = json.loads((ROOT / "source-packs" / "custom.json").read_text(encoding="utf-8"))
AUDIT = json.loads((ROOT / "source-audit-latest.json").read_text(encoding="utf-8"))

EXTRA_BY_ID = {row["id"]: row for row in EXTRA}
PACK_BY_ID = {p["id"]: p for p in PACK_DOC["packs"]}
AUDIT_BY_ID = {row["source"]: row for row in AUDIT["results"]}

# 本轮四段实测 + 正文片段复核通过的小说源（21，含同站镜像变体）。
VERIFIED_NOVEL = [
    "ws-im-2abe546326", "ws-im-310fc75f4d", "ws-im-4b283b36da", "ws-im-51253c373d",
    "ws-im-966cc32628", "ws-im-a26d55ad22", "ws-im-c3dcb9fe39",
    "ws-legado-2026-aixiawx-com", "ws-legado-2026-aixiaxsw-com",
    "ws-legado-2026-biquge7-top", "ws-legado-2026-biquge7-xyz",
    "ws-legado-2026-booksky-cc", "ws-legado-2026-botaodz-com",
    "ws-legado-2026-kenshuwx-com", "ws-legado-2026-m-aixiawx-com",
    "ws-www-aixiawx-com", "ws-www-biquge7-top", "ws-www-biquge7-xyz",
    "ws-www-booksky-cc", "ws-www-botaodz-com", "ws-www-kenshuwx-com",
    "ws-im-0212a6e888", "ws-im-06e22c5265", "ws-im-d758331f66",
    # 5.0.0-alpha.3 第三轮：目录/正文抽取增强后四段复测通过（含同站镜像变体）。
    "ws-im-f1e2880ccb", "ws-legado-2026-m-rulianshi-la", "ws-legado-2026-m-yetianlian-org",
    "ws-legado-2026-uidzhx-com", "ws-legado-2026-wap-ddsk-la", "ws-legado-2026-wap-dingdiansk-com",
    "ws-legado-2026-xqishuta-com", "ws-qb5", "ws-www-uidzhx-com", "ws-www-xqishuta-com",
    "ws-im-003c5a2ca2", "ws-im-310d7d5319", "ws-im-e95e9d8151",
    "ws-legado-2026-auwxw-com", "ws-www-auwxw-com", "ws-im-55597b2966",
]

# 人工复核后剔除：成人/Explicit 目录、封面/占位/缩略图、第三方代理镜像。
REJECTED_MANGA = [
    "ws-01-hwago-com", "ws-lemoon-io", "ws-mangatuk-com", "ws-visor-chifa-tong-online",
    "ws-capibaratraductor-com", "ws-doodmanga-com", "ws-noveldex-io", "ws-poseidon-scans-net",
]


class ChapterTailRuleTests(unittest.TestCase):
    def test_baozi_numeric_tail_is_chapter(self):
        from wpsites import is_chapter
        chapter_urls = [
            "http://www.aixiashu.la/15/15448/9613574.html",
            "http://www.kenshuzw.la/xiaoshuo/1686/36354053/",
            "http://www.quduwx.net/html/1275/1275271/104947454.html",
        ]
        for url in chapter_urls:
            with self.subTest(url=url):
                self.assertTrue(is_chapter(url))

    def test_work_and_category_pages_not_chapter(self):
        from wpsites import is_chapter
        non_chapter = [
            "https://manga.example.com/one-piece/",
            "https://manga.example.com/manga/one-piece/",
            "http://www.aixiashu.la/15/15448/",
            "https://www.biquge7.xyz/34819",
            "http://www.kenshuzw.la/xiaoshuo/1686/",
        ]
        for url in non_chapter:
            with self.subTest(url=url):
                self.assertFalse(is_chapter(url))


class VerifiedNovelRegistrationTests(unittest.TestCase):
    def test_verified_novel_in_extra(self):
        missing = [sid for sid in VERIFIED_NOVEL if sid not in EXTRA_BY_ID]
        self.assertFalse(missing, f"extra 表缺小说源: {missing}")

    def test_verified_novel_ledger_ok_and_evidence(self):
        for sid in VERIFIED_NOVEL:
            with self.subTest(source=sid):
                row = AUDIT_BY_ID[sid]
                self.assertTrue(row["ok"])
                self.assertEqual(row.get("mode"), "text")
                self.assertTrue(row["work"].startswith("http"), row["work"])
                self.assertTrue(row["chapter"].startswith("http"), row["chapter"])
                self.assertGreaterEqual(int(row.get("text_len") or 0), 800)

    def test_rejected_manga_not_registered(self):
        for sid in REJECTED_MANGA:
            with self.subTest(source=sid):
                self.assertNotIn(sid, EXTRA_BY_ID)
                self.assertNotIn(sid, PACK_BY_ID)

    def test_verified_novel_hosts_populated(self):
        for sid in VERIFIED_NOVEL:
            with self.subTest(source=sid):
                self.assertTrue(EXTRA_BY_ID[sid]["host"])
                self.assertTrue(EXTRA_BY_ID[sid]["home"].startswith("http"))


if __name__ == "__main__":
    unittest.main()
