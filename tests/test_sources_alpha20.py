# -*- coding: utf-8 -*-
"""alpha.20 来源扩容回归：基线不退化、新源已登记、无成人/被剔除源、审计行标 alpha20、四段证据结构。

只读校验，不发请求、不写账本。alpha.20 拉伸目标 readable≥380 / novel≥110 本轮未达成，
这里只对“相对 alpha.19 基线不退化”做强断言，差距在 report.md 如实说明。
"""
from __future__ import annotations

import json
from pathlib import Path

import server

ROOT = Path(__file__).resolve().parent.parent

# alpha.20 二轮复核通过、并入账本的 5 个源（sid, host, 类型）
ALPHA20_MERGED = [
    ("ws-bllate-org", "bllate.org", "comic"),
    ("ws-lightnovelvf-com", "lightnovelvf.com", "novel"),
    ("ws-mtl-novel-com", "mtl-novel.com", "novel"),
    ("ws-novelringan-com", "novelringan.com", "novel"),
    ("ws-puffinfolio-com", "puffinfolio.com", "novel"),
]

# 二轮复核剔除（成人/18+/BL/Yuri/跨域/封面Logo假阳性/擦边），不得登记。
ALPHA20_REJECTED_HOSTS = {
    "komikrealm.org", "dreamy-translations.com", "penguin-squad.com",
    "arcanetranslations.com", "azoramoon.com", "cenele.com", "eternalune.com",
    "etudetranslations.com", "hyacinthbloom.com", "lullobox.com", "novel-lucky.com",
    "novelid.org", "primodialtranslation.com", "re-library.com", "transweaver.com",
    "wuxia.click", "yorunook.com",
}

# alpha.19 收口基线（before），alpha.20 不得低于这些数字。
BASELINE = {"registered": 1111, "searchable": 513, "readable": 354, "novel": 97}


def _load(name: str):
    return json.loads((ROOT / name).read_text(encoding="utf-8"))


def _gate_metrics():
    audit = _load("source-audit-latest.json")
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


def test_baseline_not_degraded():
    m = _gate_metrics()
    for key, before in BASELINE.items():
        assert m[key] >= before, f"{key} 退化: {m[key]} < {before}"


def test_official_gate_baseline_targets_met():
    """独立闸门基线目标（1000/400/200/60）仍全部满足。"""
    m = _gate_metrics()
    assert m["registered"] >= 1000
    assert m["searchable"] >= 400
    assert m["readable"] >= 200
    assert m["novel"] >= 60


def test_alpha20_sources_registered():
    extra = _load("sources-extra.json")
    by_id = {r["id"]: r for r in extra}
    for sid, host, _kind in ALPHA20_MERGED:
        assert sid in by_id, f"alpha20 源未登记: {sid}"
        row = by_id[sid]
        assert (row.get("host") or "").lower() == host
        assert row.get("source") == "alpha20-four-stage"
        assert row.get("verified") is True


def test_rejected_sources_not_registered():
    extra = _load("sources-extra.json")
    hosts = {(r.get("host") or "").lower() for r in extra}
    for host in ALPHA20_REJECTED_HOSTS:
        assert host not in hosts, f"被剔除源仍登记: {host}"


def test_audit_rows_tagged_alpha20():
    audit = _load("source-audit-latest.json")
    by_source = {r["source"]: r for r in audit["results"]}
    for sid, _host, _kind in ALPHA20_MERGED:
        row = by_source[sid]
        assert row.get("alpha20") is True, f"审计行未标 alpha20: {sid}"
        assert row.get("ok") is True
        names = [s.get("name") for s in row.get("stages") or []]
        assert "search" in names and "contents" in names and "chapter" in names


def test_four_stage_evidence_structure():
    extra = _load("sources-extra.json")
    by_id = {r["id"]: r for r in extra}
    for sid, _host, kind in ALPHA20_MERGED:
        ev = by_id[sid].get("evidence") or {}
        assert ev.get("work"), f"{sid} 缺作品页证据"
        assert isinstance(ev.get("chapters"), int) and ev["chapters"] >= 1
        assert ev.get("query")
        if kind == "novel":
            assert ev.get("good_chapters", 0) >= 1, f"{sid} 缺达标章数"
            assert ev.get("total_word", 0) >= 300, f"{sid} 正文字数不足"
        else:
            assert ev.get("pages", 0) >= 1, f"{sid} 缺章节页数"
            assert ev.get("image_valid", 0) >= 2, f"{sid} 真实图不足 2"


def test_readable_list_contains_alpha20_sources():
    readable = _load("sources-extra-readable.json")
    readable_set = set(readable)
    for sid, _host, _kind in ALPHA20_MERGED:
        assert sid in readable_set, f"{sid} 未进可读列表"
