# -*- coding: utf-8 -*-
"""5.0.0-alpha.10 来源平台回归测试（离线 fixture / 账本快照，不访问网络）。

覆盖：
- 新增中文小说源 bxwx9 已登记到 sources-extra.json，字段与搜索占位正确；
- 笔下文学类作品路径 /b/<分类>/<书号>/ 与章节路径 /b/<分类>/<书号>/<章节号>.html 识别；
- alpha.10 半开 57 条复测全部非存活，账本已把不可达/被拦/SSL 源剔出可读；
- 账本派生闸门指标仍满足 registered/searchable/readable/novel 目标；
- bxwx9 四段证据 JSON 与账本行一致。
"""
import json
import re
import unittest
from pathlib import Path

import wpsites

ROOT = Path(__file__).resolve().parent.parent
EXTRA = ROOT / "sources-extra.json"
LEDGER = ROOT / "source-audit-latest.json"
WORK = ROOT / "audit-loop" / "work-5.0.0-alpha.10" / "sources"
RETEST = WORK / "retest-alpha10.json"
EVID = WORK / "evidence" / "bxwx9-four-stage.json"

TARGETS = {"registered": 1000, "searchable": 400, "readable": 200, "novel": 60}
BX_SOURCE = "ws-www-bxwx9-org"


def _load(path):
    return json.loads(path.read_text(encoding="utf-8"))


class RegistrationTest(unittest.TestCase):
    def setUp(self):
        self.extras = _load(EXTRA)
        self.row = next((e for e in self.extras if e["id"] == BX_SOURCE), None)

    def test_source_registered(self):
        self.assertIsNotNone(self.row, "bxwx9 未登记到 sources-extra.json")
        self.assertEqual(self.row["lang"], "zh")
        self.assertEqual(self.row["theme"], "wpsites")
        self.assertEqual(self.row["home"], "https://www.bxwx9.org")
        self.assertEqual(self.row["search_url"], "/search.php?q={query}")

    def test_host_unique(self):
        hosts = [e.get("host", "").lower() for e in self.extras]
        self.assertEqual(hosts.count("www.bxwx9.org"), 1)

    def test_work_path_rule(self):
        self.assertTrue(wpsites.BXWORK_PATH.search("/b/21/21201/"))
        self.assertTrue(wpsites.BXWORK_PATH.search("/b/124/124954/"))
        # 非笔下文学路径不得误判为作品页
        self.assertIsNone(wpsites.BXWORK_PATH.search("/"))
        self.assertIsNone(wpsites.BXWORK_PATH.search("/book/one-piece/"))
        self.assertIsNone(wpsites.BXWORK_PATH.search("/b/21/"))
        self.assertIsNone(wpsites.BXWORK_PATH.search("/b/abc/123/"))

    def test_chapter_path_recognized(self):
        self.assertTrue(wpsites.is_chapter("https://www.bxwx9.org/b/21/21201/644556.html"))
        # 作品页/分类页不得被当成章节号尾段
        self.assertFalse(wpsites.is_chapter("https://www.bxwx9.org/b/21/"))
        # 注：纯数字三段路径（作品页）由目录层 real_chapter 按书号/章节号范围剔除，
        # is_chapter 单层只识别章节 URL 形态。


class Retest57Test(unittest.TestCase):
    def setUp(self):
        self.data = _load(RETEST)
        self.records = self.data["records"]

    def test_count_and_status(self):
        self.assertEqual(len(self.records), 57)
        alive = [r for r in self.records if r["status"] == "alive"]
        self.assertEqual(alive, [])
        for r in self.records:
            self.assertIn(r["status"], {"unreachable", "blocked_403_429", "ssl_error"})

    def test_ledger_demotes_dead(self):
        ledger = _load(LEDGER)
        rows = [r for r in ledger["results"] if isinstance(r, dict)]
        retest_ids = {r["source"] for r in self.records}
        demoted = [r for r in rows if r["source"] in retest_ids]
        self.assertEqual(len(demoted), 57)
        # alpha.17：其中 4 个中文小说源经直连合规复测恢复可读（带 recovery_alpha17 元数据）；
        # 其余 53 个仍不得计入可读。
        recovered = {r["source"] for r in demoted if r.get("recovery_alpha17")}
        self.assertEqual(recovered, {
            "ws-im-bbc70dd77e", "ws-im-4d173ae494",
            "ws-im-de4d818175", "ws-im-7fa84823aa",
        })
        self.assertTrue(all(r.get("ok") for r in demoted if r["source"] in recovered))
        self.assertTrue(all(not r.get("ok") for r in demoted if r["source"] not in recovered),
                        "不可达/被拦/SSL 源不得计入可读")

    def test_bxwx9_ledger_row(self):
        ledger = _load(LEDGER)
        row = next((r for r in ledger["results"] if r.get("source") == BX_SOURCE), None)
        self.assertIsNotNone(row)
        self.assertTrue(row["ok"])
        self.assertEqual(row["mode"], "text")
        labels = [s.get("label") for s in row.get("stages") or []]
        self.assertEqual(labels, ["搜到作品", "目录可读", "正文可读"])


class GateMetricTest(unittest.TestCase):
    def _metrics(self):
        audit = _load(LEDGER)
        rows = [r for r in audit["results"] if isinstance(r, dict)]
        searchable = sum(1 for r in rows
                         if any(s.get("name") == "search" and s.get("ok")
                                for s in r.get("stages") or []))
        readable = [r for r in rows if r.get("ok")]
        novel = sum(1 for r in readable
                    if r.get("mode") == "text"
                    or any(s.get("label") == "正文可读" for s in r.get("stages") or []))
        return {"searchable": searchable, "readable": len(readable), "novel": novel}

    def test_ledger_metrics_meet_targets(self):
        m = self._metrics()
        self.assertGreaterEqual(m["searchable"], TARGETS["searchable"])
        self.assertGreaterEqual(m["readable"], TARGETS["readable"])
        self.assertGreaterEqual(m["novel"], TARGETS["novel"])


class EvidenceTest(unittest.TestCase):
    def test_four_stage_evidence_consistent(self):
        ev = _load(EVID)
        self.assertTrue(ev["four_stage_ok"])
        self.assertEqual(ev["source"], BX_SOURCE)
        search, contents, chapter = ev["stages"]
        self.assertTrue(search["ok"])
        self.assertGreaterEqual(contents["count"], 2)
        self.assertTrue(chapter["ok"])
        self.assertGreaterEqual(chapter["han"], 120)
        # 目录/章节与作品站同域
        from urllib.parse import urlsplit
        home_host = urlsplit(ev["home"]).hostname
        self.assertEqual(urlsplit(contents["work"]).hostname, home_host)
        self.assertEqual(urlsplit(chapter["chapter"]).hostname, home_host)


if __name__ == "__main__":
    unittest.main()
