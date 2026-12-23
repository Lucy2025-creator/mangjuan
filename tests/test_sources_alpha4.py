# -*- coding: utf-8 -*-
"""5.0.0-alpha.4 来源契约测试（离线，不访问网络）。

覆盖：
- 属性归一化修复：`href ="..."`（= 前留空格）的相对章节链能被目录识别；
- 本轮四段实测 + 正文片段复核通过的小说源已在注册表/账本中且证据齐全；
- 人工复核剔除的成人/封面/占位候选未被登记（沿用 alpha.3 清单）。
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

# alpha.4 复测通过：yetianlian/xyusk/xinbqg 模板簇 + 3 个可达瞬态小说源（含镜像变体）。
VERIFIED_NOVEL = [
    "ws-legado-2026-yetianlian-info", "ws-legado-2026-m-yetianlian-org",
    "ws-legado-2026-yetianlian-org", "ws-legado-2026-yetianlian-com",
    "ws-legado-2026-yetianlian-la", "ws-www-yetianlian-com",
    "ws-legado-2026-xyusk-com", "ws-legado-2026-m-xinbqg-com",
    "ws-www-xyusk-com", "ws-www-yetianlian-la", "ws-www-yetianlian-info",
    "ws-www-yetianlian-org",
    "ws-im-5b0d50e1e8", "ws-im-1fa3cebe9e", "ws-im-e32047bf19",
]

REJECTED_MANGA = [
    "ws-01-hwago-com", "ws-lemoon-io", "ws-mangatuk-com", "ws-visor-chifa-tong-online",
    "ws-capibaratraductor-com", "ws-doodmanga-com", "ws-noveldex-io", "ws-poseidon-scans-net",
]


class AttrNormalizeTests(unittest.TestCase):
    def test_space_before_equals_normalized(self):
        from wpsites import _normalize_attrs
        html = '<a href ="65318043.html">第一章</a>'
        out = _normalize_attrs(html)
        self.assertIn('href="65318043.html"', out)
        self.assertNotIn('href ="', out)

    def test_plain_text_unchanged(self):
        from wpsites import _normalize_attrs
        self.assertEqual(_normalize_attrs("foo bar 你好"), "foo bar 你好")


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
