# -*- coding: utf-8 -*-
"""alpha.14 离线 fixture：搜索召回别名展开 / 跨语言映射 / 分层打分 / 跨源归并。

不发起任何网络请求；只跑 search_recall 纯函数。
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import search_recall as sr  # noqa: E402


def test_normalize_folds_case_and_punct():
    assert sr.normalize("The Student Council's Pet") == "thestudentcouncilspet"
    assert sr.normalize("腦洞 學生會！") == "腦洞學生會"
    assert sr.normalize("") == ""


def test_detect_lang():
    assert sr.detect_lang("生徒会にも穴はある") == "ja"
    assert sr.detect_lang("脑洞学生会") == "zh"
    assert sr.detect_lang("The Student Council") == "en"
    assert sr.detect_lang("가나다") == "ko"


def test_alias_group_maps_cross_language_paraphrase():
    # 中/日/英/顺序调换的口语误译都应归并到同一别名组
    expected = "脑洞学生会"
    for q in ["脑洞学生会", "学生会也有洞", "生徒会にも穴はある！", "The Student Council's Pet"]:
        e = sr.expand_query(q)
        assert e["group"], q
        assert e["canonical"][0] == expected, (q, e["canonical"])
        assert e["match_level"] == "exact_alias", q
        # 展开变体覆盖中英日
        assert any(v for v in e["variants"] if v.isascii())
        assert any("生徒会" in v for v in e["variants"])


def test_expand_query_unknown_title_falls_back_to_raw():
    e = sr.expand_query("完全不存在的书名zzzz")
    assert e["match_level"] in ("raw", "fuzzy")
    assert e["variants"], "至少保留原始归一检索词"
    assert e["group"] is None


def test_score_tier_exact_vs_alias_vs_loose():
    expansion = sr.expand_query("脑洞学生会")
    exact = sr.score_result({"title": "脑洞学生会", "source": "s1"}, expansion)
    assert exact["recall"]["tier"] == sr.TIER_EXACT
    assert exact["recall"]["score"] >= 100

    alias = sr.score_result({"title": "学生会也有洞", "source": "s2"}, expansion)
    assert alias["recall"]["tier"] in (sr.TIER_EXACT, sr.TIER_ALIAS)

    loose = sr.score_result({"title": "风纪委员的学生生活记录", "source": "s3"}, expansion)
    assert loose["recall"]["score"] < exact["recall"]["score"]


def test_recall_search_sorts_and_merges_cross_source():
    items = [
        {"title": "学生会也有洞", "source": "src-a", "author": ""},
        {"title": "脑洞学生会", "source": "src-b", "author": ""},
        {"title": "Re:Zero", "source": "src-c", "author": ""},
    ]
    res = sr.recall_search(items, "脑洞学生会")
    merged_titles = [r["title"] for r in res["merged"]]
    # 同身份两条归并为一条，另一作品独立保留
    assert merged_titles.count("学生会也有洞") + merged_titles.count("脑洞学生会") == 1
    assert "Re:Zero" in merged_titles
    # 归并后跨源列表汇总两个来源
    kept = next(r for r in res["merged"] if r["title"] in ("学生会也有洞", "脑洞学生会"))
    assert set(kept.get("cross_sources", [])) == {"src-a", "src-b"}


def test_bad_alias_file_degrades_to_empty_without_crash(tmp_path):
    bad = tmp_path / "aliases.json"
    bad.write_text("{not valid json", encoding="utf-8")
    old = sr.ALIAS_FILE
    old_cache = sr._ALIAS_CACHE
    sr.ALIAS_FILE = bad
    sr._ALIAS_CACHE.update({"at": 0.0, "groups": [], "index": {}})
    try:
        groups = sr.load_alias_groups()
        assert groups == []
        e = sr.expand_query("任意书名")
        assert e["variants"] == [sr.normalize("任意书名")]
    finally:
        sr.ALIAS_FILE = old
        sr._ALIAS_CACHE.clear()
        sr._ALIAS_CACHE.update(old_cache)
