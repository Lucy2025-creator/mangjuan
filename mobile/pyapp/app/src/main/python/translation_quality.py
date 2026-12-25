# -*- coding: utf-8 -*-
"""5.0.0-alpha.3 译后质量校验：打分、问题清单、重试/提供方元数据。

检测项（按行 + 跨行）：
- ``empty_zh``：译文为空；
- ``untranslated``：译文与原文相同（未翻译）；
- ``source_residue``：目标译文残留源文字（日语假名 / 韩语谚文等）；
- ``script_mismatch``：目标译文缺少简体汉字（面向中文读者的输出）；
- ``too_long``：单条译文异常过长；
- ``duplicate``：同一译文跨行重复；
- ``placeholder``：残留占位符 / 断行标记 / 未渲染占位。

打分：起始 100，按问题权重扣分，下限 0；``good`` 表示达到可交付阈值。
本模块不删行、不改顺序，只产出报告，保持行对齐。
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

#: 可交付阈值（0~100）；低于该分允许有限次更严格重试。
SCORE_GOOD = 70.0

MAX_LINE_LEN = 120          # 单条译文过长阈值（字符）
RATIO_LONG = 3.0            # 译文/原文长度比超过该倍数也判过长

_KANA = re.compile(r"[ぁ-ゖァ-ヺｦ-ﾝ]")
_HANGEUL = re.compile(r"[가-힣ᄀ-ᇿㄱ-ㆎ]")
#: 连续假名/谚文片段（含长音符号 ー），供残留定位与有限次复译决策使用；不改动译文。
_KANA_RUN = re.compile(r"[ぁ-ゖァ-ヺｦ-ﾝー]+")
_HANGEUL_RUN = re.compile(r"[가-힣ᄀ-ᇿㄱ-ㆎ]+")
_HAN = re.compile(r"[一-鿿]")
_LATIN = re.compile(r"[A-Za-z]")
_PLACEHOLDER = re.compile(r"\[BR\]|<br\s*/?>|\{\{?|%s|XXX|ｘｘｘ", re.IGNORECASE)

# 问题代码 -> 扣分权重
_PENALTY = {
    "empty_zh": 25.0,
    "untranslated": 25.0,
    "source_residue": 20.0,
    "script_mismatch": 15.0,
    "too_long": 10.0,
    "duplicate": 10.0,
    "placeholder": 10.0,
}

#: 质量评分可检测的问题代码（供接口/设置页回显口径，顺序与 _PENALTY 一致）。
ISSUE_CODES = tuple(_PENALTY.keys())

ISSUE_LABELS = {
    "empty_zh": "译文为空",
    "untranslated": "未翻译（译文与原文相同）",
    "source_residue": "残留源文字",
    "script_mismatch": "缺少简体汉字",
    "too_long": "译文过长",
    "duplicate": "跨行重复",
    "placeholder": "残留占位符",
}


def _is_source_script(language: str, zh: str) -> Optional[str]:
    """返回译文残留的源文字代码；无残留返回 None。"""
    if language == "ja" and _KANA.search(zh):
        return "source_residue"
    if language == "ko" and _HANGEUL.search(zh):
        return "source_residue"
    return None


def kana_runs(text: str) -> List[str]:
    """提取译文中连续假名片段（平假名/片假名/半角片假名/长音符号）；无则返回空列表。"""
    return _KANA_RUN.findall(str(text or ""))


def hangul_runs(text: str) -> List[str]:
    """提取译文中连续谚文片段；无则返回空列表。"""
    return _HANGEUL_RUN.findall(str(text or ""))


def source_residue_detail(language: str, zh: str) -> Dict[str, object]:
    """按语种统计译文残留的源文字片段与数量，供有限次复译/回退决策使用。

    返回::

        {"kana": int, "hangul": int, "kana_runs": [...], "hangul_runs": [...],
         "has_residue": bool}

    纯统计，不删行、不改写译文；``auto`` 语种同时统计两类残留。
    """
    text = str(zh or "")
    ja_side = language in ("ja", "auto")
    ko_side = language in ("ko", "auto")
    kana = kana_runs(text) if ja_side else []
    hangul = hangul_runs(text) if ko_side else []
    return {
        "kana": sum(len(run) for run in kana),
        "hangul": sum(len(run) for run in hangul),
        "kana_runs": kana,
        "hangul_runs": hangul,
        "has_residue": bool(kana or hangul),
    }


def check_line(line: Dict[str, Any], language: str) -> List[Dict[str, Any]]:
    """检查单行，返回问题列表（不含跨行重复）。"""
    issues: List[Dict[str, Any]] = []
    jp = str(line.get("jp") or "").strip()
    zh = str(line.get("zh") or "").strip()

    if not zh:
        issues.append({"code": "empty_zh", "message": "译文为空"})
        return issues
    if jp and jp == zh:
        issues.append({"code": "untranslated", "message": "译文与原文相同"})
    residue = _is_source_script(language, zh)
    if residue:
        issues.append({"code": "source_residue", "message": "译文残留源文字"})
    if language in ("ja", "ko", "auto") and not _HAN.search(zh):
        issues.append({"code": "script_mismatch", "message": "译文缺少简体汉字"})
    if len(zh) > MAX_LINE_LEN or (jp and len(zh) > RATIO_LONG * len(jp)):
        issues.append({"code": "too_long", "message": "译文异常过长"})
    if _PLACEHOLDER.search(zh):
        issues.append({"code": "placeholder", "message": "残留占位符或断行标记"})
    return issues


def assess(lines: List[Dict[str, Any]], *, language: str = "ja",
           provider: str = "unknown", retries: int = 0,
           glossary: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """对一版译文做整体质量评估。

    返回::

        {"score": float, "issues": [...], "retries": int, "provider": str,
         "line_count": int, "good": bool, "stale": False}
    """
    reports: List[Dict[str, Any]] = []
    score = 100.0
    duplicates: Dict[str, int] = {}

    for index, line in enumerate(lines or []):
        if not isinstance(line, dict):
            continue
        zh = str(line.get("zh") or "").strip()
        if zh:
            duplicates[zh] = duplicates.get(zh, 0) + 1
        for issue in check_line(line, language):
            reports.append({"line": index, **issue})

    # 跨行重复：同一译文出现 >=2 次，每次都记一条
    seen_dup: set = set()
    for index, line in enumerate(lines or []):
        if not isinstance(line, dict):
            continue
        zh = str(line.get("zh") or "").strip()
        if zh and duplicates[zh] >= 2 and zh not in seen_dup:
            seen_dup.add(zh)
        if zh and duplicates[zh] >= 2:
            reports.append({"line": index, "code": "duplicate",
                            "message": "同一译文跨行重复"})

    for issue in reports:
        score -= _PENALTY.get(issue["code"], 5.0)
    score = max(0.0, score)
    line_count = sum(1 for line in (lines or []) if isinstance(line, dict))
    good = score >= SCORE_GOOD and line_count > 0
    return {
        "score": round(score, 1),
        "issues": reports,
        "retries": int(retries),
        "provider": provider,
        "line_count": line_count,
        "good": good,
        "stale": False,
    }


def needs_retry(report: Dict[str, Any], threshold: float = SCORE_GOOD) -> bool:
    """低分是否值得再试一次（有限次，由调用方控制总次数）。"""
    if not isinstance(report, dict):
        return True
    return not report.get("good", False) and report.get("score", 0.0) < threshold
