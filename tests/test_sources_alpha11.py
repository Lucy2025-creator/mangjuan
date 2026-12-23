# -*- coding: utf-8 -*-
"""5.0.0-alpha.11 来源平台回归测试（离线 fixture / 账本快照，不访问网络）。

覆盖：
- 章首导航按钮/字号按钮/分页标记/书名面包屑被清洗；含这些词的正文段落不误伤（负例）；
- alpha.11 半开 57 条复测全部非存活，未进账本可读；
- 候选扫描四段通过数为 0，证据账本一致；
- 账本派生闸门指标满足 registered/searchable/readable/novel 目标；
- bxwx9 账本行与 alpha.11 四段证据一致；
- sources-extra 无重复 source id。
"""
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import wpsites  # noqa: E402

WORK = ROOT / "audit-loop" / "work-5.0.0-alpha.11" / "sources"
RETEST = WORK / "retest-alpha11-r2.json"
CAND = WORK / "evidence" / "candidates-alpha11.json"
BX = WORK / "evidence" / "bxwx9-four-stage-alpha11.json"
MHBZ = WORK / "evidence" / "mangabz-pipeline-alpha11.json"
NOVEL = WORK / "evidence" / "novel-mirror-alpha11.json"
LEDGER = ROOT / "source-audit-latest.json"
EXTRA = ROOT / "sources-extra.json"

TARGETS = {"registered": 1000, "searchable": 400, "readable": 200, "novel": 60}
BX_SOURCE = "ws-www-bxwx9-org"
MHBZ_SOURCE = "ws-mangabz-com"
NOVEL_SOURCES = ["ws-yuanzun888-com", "ws-biquguo-com"]


def _load(path):
    return json.loads(path.read_text(encoding="utf-8"))


class CleaningTest(unittest.TestCase):
    """章首导航/按钮/分页/面包屑清洗 + 正文负例。"""

    def setUp(self):
        self.raw = [
            "大", "中", "小",
            "换手", "全屏阅读 -->", "关灯",
            "第六十五章 嘱托-《斗破苍穹之扶弟狂魔》",
            "存书签", "第(1/3)页",
            "她关灯之后继续看书，一页一页翻着故事，直到天色慢慢亮了起来。",
            "他关灯之后翻开了第一页，慢慢读了下去，窗外的风轻轻吹过。",
        ]

    def test_nav_and_breadcrumb_stripped(self):
        text = wpsites._clean_novel_lines("\n".join(self.raw))
        lines = [ln for ln in text.splitlines() if ln]
        self.assertNotIn("大", lines)
        self.assertNotIn("中", lines)
        self.assertNotIn("小", lines)
        self.assertNotIn("换手", lines)
        self.assertNotIn("关灯", lines)
        self.assertNotIn("存书签", lines)
        self.assertNotIn("全屏阅读 -->", lines)
        self.assertNotIn("第(1/3)页", lines)
        self.assertFalse(any("《" in ln and "》" in ln for ln in lines),
                         "书名面包屑标题行应被剔除")

    def test_prose_with_button_words_preserved(self):
        text = wpsites._clean_novel_lines("\n".join(self.raw))
        self.assertIn("她关灯之后继续看书", text)
        self.assertIn("他关灯之后翻开了第一页", text)

    def test_page_marker_variants(self):
        text = wpsites._clean_novel_lines(
            "第 1/3 页\n第（2/4）页\n他合上书，站起身来，活动了一下僵硬的筋骨。")
        self.assertIn("他合上书", text)
        self.assertNotIn("1/3", text)
        self.assertNotIn("2/4", text)


class RetestTest(unittest.TestCase):
    def setUp(self):
        self.recs = _load(RETEST)["records"]

    def test_fifty_seven_all_non_alive(self):
        self.assertEqual(len(self.recs), 57)
        alive = [r["source"] for r in self.recs if r["status"] == "alive"]
        self.assertEqual(alive, [])

    def test_status_distribution_consistent(self):
        ok = {"unreachable", "blocked_403_429", "ssl_error"}
        self.assertTrue({r["status"] for r in self.recs} <= ok)

    def test_r2_no_recovered_source(self):
        recovered = [r["source"] for r in self.recs if r["status"] == "alive"]
        self.assertEqual(recovered, [])


class CandidateTest(unittest.TestCase):
    def test_no_seed_four_stage_pass(self):
        data = _load(CAND)
        self.assertFalse(any(c["four_stage"] == "pass" for c in data["candidates"]))

    def test_mangabz_registered_and_ledger_ok(self):
        extras = {e["id"]: e for e in _load(EXTRA)}
        self.assertIn(MHBZ_SOURCE, extras)
        audit = _load(LEDGER)
        row = next((r for r in audit["results"] if r["source"] == MHBZ_SOURCE), None)
        self.assertIsNotNone(row)
        self.assertTrue(row["ok"])
        self.assertEqual(row["mode"], "image")
        ev = _load(MHBZ)
        self.assertEqual(row["work"], ev["stages"]["work"]["url"])
        self.assertEqual(row["chapter"], ev["stages"]["chapter"]["url"])
        chapter = next(s for s in row["stages"] if s["name"] == "chapter")
        self.assertIn(str(ev["stages"]["chapter"]["page_count"]), chapter["detail"])

    def test_novel_registered_and_ledger_ok(self):
        extras = {e["id"]: e for e in _load(EXTRA)}
        ev = {c["source"]: c for c in _load(NOVEL)["candidates"]}
        audit = _load(LEDGER)
        for sid in NOVEL_SOURCES:
            self.assertIn(sid, extras)
            self.assertEqual(extras[sid]["theme"], "wpsites")
            self.assertEqual(extras[sid]["search_url"], "/search.php?q={query}")
            row = next((r for r in audit["results"] if r["source"] == sid), None)
            self.assertIsNotNone(row, f"{sid} 未入账")
            self.assertTrue(row["ok"])
            self.assertEqual(row["mode"], "text")
            self.assertEqual(row["work"], ev[sid]["directory"]["url"])
            self.assertEqual(row["chapter"], ev[sid]["chapter"]["url"])
            chapter = next(s for s in row["stages"] if s["name"] == "chapter")
            self.assertIn(str(ev[sid]["chapter"]["han"]), chapter["detail"])


class LedgerGateTest(unittest.TestCase):
    def setUp(self):
        self.audit = _load(LEDGER)
        self.rows = [r for r in self.audit["results"] if isinstance(r, dict)]

    def test_gate_metrics_meet_targets(self):
        import server  # noqa: E402
        registered = len(server.SOURCES) + len(server.SOURCE_DIRECTORY)
        searchable = sum(
            1 for r in self.rows
            if any(s.get("name") == "search" and s.get("ok") for s in r.get("stages") or []))
        readable = [r for r in self.rows if r.get("ok")]
        novel = sum(
            1 for r in readable
            if r.get("mode") == "text"
            or any(s.get("name") == "chapter" and s.get("label") == "正文可读"
                   for s in r.get("stages") or []))
        metrics = {"registered": registered, "searchable": searchable,
                   "readable": len(readable), "novel": novel}
        for key, target in TARGETS.items():
            self.assertGreaterEqual(metrics[key], target, f"{key} 未达目标")

    def test_bx_row_matches_evidence(self):
        ev = _load(BX)
        row = next((r for r in self.rows if r["source"] == BX_SOURCE), None)
        self.assertIsNotNone(row)
        self.assertTrue(row["ok"])
        self.assertEqual(row["mode"], "text")
        self.assertEqual(row["work"], ev["stages"][1]["work"])
        self.assertEqual(row["chapter"], ev["stages"][2]["chapter"])
        chapter = next(s for s in row["stages"] if s["name"] == "chapter")
        self.assertIn("647", chapter["detail"])


class RegistryTest(unittest.TestCase):
    def test_extra_ids_unique(self):
        extras = _load(EXTRA)
        ids = [e["id"] for e in extras]
        self.assertEqual(len(ids), len(set(ids)))


if __name__ == "__main__":
    unittest.main()
