# -*- coding: utf-8 -*-
"""alpha.17 来源离线回归：闸门基线不退化、恢复性四段账本一致、未新增未登记来源。

不发起网络请求；仅离线核对 server 计数、账本快照与 sources-extra 登记。
"""
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

WORK = ROOT / "audit-loop" / "work-5.0.0-alpha.17" / "sources"
EVID = WORK / "evidence" / "probes"

# alpha.17 定向复测回灌后真实计数（闸门下限，回归不得跌破）。
BASELINE = {"registered": 1099, "searchable": 501, "readable": 342, "novel": 92}


def _load(name):
    p = EVID / name
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else []


class GateBaselineNotRegressed(unittest.TestCase):
    def test_metrics_at_least_alpha16_baseline(self):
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
        metrics = {
            "registered": len(server.SOURCES) + len(server.SOURCE_DIRECTORY),
            "searchable": searchable,
            "readable": len(readable),
            "novel": novel,
        }
        for key, floor in BASELINE.items():
            self.assertGreaterEqual(metrics[key], floor, f"{key} 退化: {metrics[key]} < {floor}")


class RecoveryLedgerConsistency(unittest.TestCase):
    def test_recovery_passes_are_text_novel(self):
        rows = _load("four-stage-alpha17-recovery.json")
        passed = [r for r in rows if r.get("ok")]
        self.assertGreaterEqual(len(passed), 1)
        for r in passed:
            chap = r["stages"]["chapter"]
            self.assertGreaterEqual(chap["good"], 3)
            self.assertGreaterEqual(chap["total_han"] + chap["total_word"], 360)
            self.assertTrue(r["home"].startswith(("http://", "https://")))

    def test_recovered_ids_already_registered(self):
        extra = {r["id"]: r for r in json.loads(
            (ROOT / "sources-extra.json").read_text(encoding="utf-8"))}
        rows = _load("four-stage-alpha17-recovery.json")
        for r in rows:
            if r.get("ok"):
                self.assertIn(r["id"], extra, f"{r['id']} 不应是本轮新登记")

    def test_new_candidate_ledger_parses(self):
        rows = _load("four-stage-alpha17.json")
        self.assertIsInstance(rows, list)
        # 本轮新候选无通过严格四段者：PASS 只能来自已登记恢复集。
        new_pass = [r for r in rows if r.get("ok")]
        self.assertEqual(new_pass, [])


class RegistryUnchanged(unittest.TestCase):
    def test_extra_registered_count_unchanged(self):
        extra = json.loads((ROOT / "sources-extra.json").read_text(encoding="utf-8"))
        # alpha.16 基线 446 行；alpha.17 未新增。alpha.18 起按严格四段结果增量并入，
        # 只允许增长、不得回落到既有基线以下。
        self.assertGreaterEqual(len(extra), 446)

    def test_recovered_not_adult(self):
        import re
        bad = re.compile(r"(成人|hentai|porn|nsfw|adult|18\+|haitang|gaysay)", re.I)
        rows = _load("four-stage-alpha17-recovery.json")
        for r in rows:
            if r.get("ok"):
                self.assertFalse(bad.search(r.get("name", "") + r["home"]), r["id"])


if __name__ == "__main__":
    unittest.main()
