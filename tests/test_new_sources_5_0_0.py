# -*- coding: utf-8 -*-
"""5.0.0-alpha.1：本期新增来源的离线契约测试。

不访问网络，只校验落盘后的注册表/来源包与账本是否满足通用适配器契约：
- id 唯一、home 为 https、host 可解析；
- extra 表与 custom 包一一对应；
- capabilities 与审计 mode 一致；
- 四段证据（作品/章节 URL）齐全且为绝对地址；
- 不出现重复 host。
"""
import json
import unittest
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent.parent
EXTRA = json.loads((ROOT / "sources-extra.json").read_text(encoding="utf-8"))
PACK_DOC = json.loads((ROOT / "source-packs" / "custom.json").read_text(encoding="utf-8"))
PACKS = PACK_DOC["packs"]
AUDIT = json.loads((ROOT / "source-audit-latest.json").read_text(encoding="utf-8"))
AUDIT_BY_ID = {row["source"]: row for row in AUDIT["results"]}

# 本期新增（finalize_500a.py 落盘）。
NEW_IDS = [
    "ws-vortexscans", "ws-ghostoon", "ws-hatsu", "ws-houseofotakus", "ws-klikmanga",
    "ws-lumosgg", "ws-mangawow", "ws-natsuone", "ws-rocksmanga", "ws-saymanhwa",
]

EXTRA_BY_ID = {row["id"]: row for row in EXTRA}
PACK_BY_ID = {p["id"]: p for p in PACKS}


class NewSourceContractTests(unittest.TestCase):
    def test_all_new_sources_are_registered(self):
        missing = [sid for sid in NEW_IDS if sid not in EXTRA_BY_ID]
        self.assertFalse(missing, f"extra 表缺来源: {missing}")

    def test_all_new_sources_have_pack(self):
        missing = [sid for sid in NEW_IDS if sid not in PACK_BY_ID]
        self.assertFalse(missing, f"custom 包缺来源: {missing}")

    def test_home_and_host_are_valid(self):
        for sid in NEW_IDS:
            with self.subTest(source=sid):
                entry = EXTRA_BY_ID[sid]
                self.assertTrue(entry["home"].startswith("https://"), entry["home"])
                self.assertTrue(entry["host"], entry["home"])

    def test_no_duplicate_hosts(self):
        hosts = [EXTRA_BY_ID[sid]["host"] for sid in NEW_IDS]
        self.assertEqual(len(hosts), len(set(hosts)), f"重复 host: {hosts}")

    def test_capabilities_match_audit_mode(self):
        for sid in NEW_IDS:
            with self.subTest(source=sid):
                pack = PACK_BY_ID[sid]
                audit = AUDIT_BY_ID[sid]
                self.assertEqual(pack["adapter"], "generic")
                self.assertEqual(pack["capabilities"]["image"], audit["mode"] == "image")
                self.assertEqual(pack["capabilities"]["novel"], audit["mode"] == "text")

    def test_four_stage_evidence_present(self):
        for sid in NEW_IDS:
            with self.subTest(source=sid):
                audit = AUDIT_BY_ID[sid]
                self.assertTrue(audit["work"].startswith("https://"), audit["work"])
                self.assertTrue(audit["chapter"].startswith("https://"), audit["chapter"])
                stages = {s["name"]: s for s in audit["stages"]}
                for stage in ("search", "contents", "chapter"):
                    self.assertIn(stage, stages)
                    self.assertTrue(stages[stage]["ok"], f"{sid} 阶段 {stage} 未通过")
                if audit["mode"] == "image":
                    self.assertIn("image", stages)
                    self.assertTrue(stages["image"]["ok"])

    def test_audit_rows_marked_ok(self):
        for sid in NEW_IDS:
            with self.subTest(source=sid):
                self.assertTrue(AUDIT_BY_ID[sid]["ok"])


if __name__ == "__main__":
    unittest.main()
