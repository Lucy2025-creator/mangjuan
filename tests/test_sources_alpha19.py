# -*- coding: utf-8 -*-
"""alpha.19 来源离线回归：闸门基线不退化、并入源均已登记、无成人源、账本一致。

不发起网络请求；仅离线核对 server 计数、审计账本、sources-extra 登记与 evidence。
基线为 alpha.18 收口闸门：registered 1107 / searchable 509 / readable 350 / novel 94，
本轮不得跌破；novel 目标 ≥97。
"""
import json
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

WORK = ROOT / "audit-loop" / "work-5.0.0-alpha.19" / "sources"
EVID = WORK / "evidence" / "probes"

# alpha.18 收口闸门下限，alpha.19 不得跌破。
BASELINE = {"registered": 1107, "searchable": 509, "readable": 350, "novel": 94}
NOVEL_TARGET = 97

ADULT = re.compile(
    r"(porn|hentai|nsfw|18comic|manga18|xxx|sex|milf|nude|onlyfans|nhentai"
    r"|po18|p18|18禁|🔞|御书屋|禁漫|里番|无码|萝莉|人妻|乱伦|调教|海棠|yaoi"
    r"|manhwa18|webtoon18|rule34|booru|doujin|成人|色情|smut)", re.I)


def _load(name):
    p = EVID / name
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else []


def _ws_id(host: str) -> str:
    return "ws-" + host.replace(".", "-")


def _metrics():
    import server  # noqa: PLC0415
    audit = json.loads((ROOT / "source-audit-latest.json").read_text(encoding="utf-8"))
    rows = [r for r in audit.get("results") or [] if isinstance(r, dict)]
    searchable = sum(1 for r in rows
                     if any(s.get("name") == "search" and s.get("ok")
                            for s in r.get("stages") or []))
    readable = [r for r in rows if r.get("ok")]
    novel = sum(1 for r in readable
                if r.get("mode") == "text"
                or any(s.get("name") == "chapter" and s.get("label") == "正文可读"
                       for s in r.get("stages") or []))
    return {
        "registered": len(server.SOURCES) + len(server.SOURCE_DIRECTORY),
        "searchable": searchable,
        "readable": len(readable),
        "novel": novel,
    }


class GateBaselineNotRegressed(unittest.TestCase):
    def test_metrics_at_least_alpha18_baseline(self):
        metrics = _metrics()
        for key, floor in BASELINE.items():
            self.assertGreaterEqual(metrics[key], floor, f"{key} 退化: {metrics[key]} < {floor}")

    def test_novel_meets_target(self):
        self.assertGreaterEqual(_metrics()["novel"], NOVEL_TARGET,
                                f"novel 未达标: {_metrics()['novel']} < {NOVEL_TARGET}")


class MergedSourcesConsistency(unittest.TestCase):
    def setUp(self):
        self.final = [r for r in _load("passes-final.json")
                      if r.get("recheck", {}).get("verdict") == "pass"]
        self.extra = {r["id"]: r for r in
                      json.loads((ROOT / "sources-extra.json").read_text(encoding="utf-8"))}
        self.audit = {r["source"]: r for r in
                      json.loads((ROOT / "source-audit-latest.json").read_text(encoding="utf-8"))["results"]}

    def test_each_pass_registered(self):
        self.assertGreaterEqual(len(self.final), 1)
        for r in self.final:
            sid = _ws_id(r["host"])
            self.assertIn(sid, self.extra, f"{sid} 未登记到 sources-extra")
            self.assertIn(sid, self.audit, f"{sid} 无审计账本行")

    def test_no_adult_merged(self):
        for r in self.final:
            blob = f"{r.get('name', '')} {r['host']} {r['home']}"
            self.assertFalse(ADULT.search(blob), f"疑似成人源: {r['host']}")

    def test_audit_rows_marked_alpha19(self):
        for r in self.final:
            sid = _ws_id(r["host"])
            row = self.audit[sid]
            self.assertTrue(row.get("ok"))
            self.assertTrue(row.get("alpha19"))

    def test_text_novels_marked_text(self):
        for r in self.final:
            sid = _ws_id(r["host"])
            if r["stages"]["chapter"].get("mode") != "image":
                row = self.audit[sid]
                self.assertEqual(row.get("mode"), "text")
                self.assertTrue(any(s.get("label") == "正文可读"
                                     for s in row.get("stages", [])))

    def test_rejected_not_registered(self):
        rejected = [r for r in _load("passes-final.json")
                    if r.get("recheck", {}).get("verdict") != "pass"]
        for r in rejected:
            self.assertNotIn(_ws_id(r["host"]), self.extra,
                             f"被剔除源 {r['host']} 不应登记")


class EvidenceLedgerParses(unittest.TestCase):
    def test_four_stage_ledger_parses(self):
        rows = _load("four-stage-alpha19.json")
        self.assertIsInstance(rows, list)
        self.assertGreater(len(rows), 100)

    def test_reachable_probe_parses(self):
        rows = _load("reach-alpha19.json")
        self.assertIsInstance(rows, list)
        self.assertGreaterEqual(len(rows), 100)

    def test_cleaning_summary_parses(self):
        p = WORK / "evidence" / "cleaning-summary-alpha19.json"
        data = json.loads(p.read_text(encoding="utf-8"))
        self.assertIn("candidate_total", data)


if __name__ == "__main__":
    unittest.main()
