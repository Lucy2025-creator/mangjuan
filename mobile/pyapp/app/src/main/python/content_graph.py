# -*- coding: utf-8 -*-
"""4.0 内容图谱：作品身份归一、章节号解析、跨源章节对齐与换源链。

对齐只比较章节编号与类型，不改写各来源原文；默认把评分最高的来源作为主源，
其余来源按章节号映射到对应链接，主源缺失或失败时可直接换到下一来源。
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any, Iterable

CN_DIGITS = {"零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
             "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
CN_UNITS = {"十": 10, "百": 100, "千": 1000, "万": 10000}
_CN_NUM = "零〇一二两三四五六七八九十百千万"
_CHAPTER_RE = re.compile(
    r"(?:第\s*)?([" + _CN_NUM + r"\d\.]+)\s*(?:话|話|回|章|集|節|节)", re.I)
_EN_CHAPTER_RE = re.compile(r"\b(?:chapter|chap|ch\.?|episode|ep\.?)\s*#?\s*(\d+(?:\.\d+)?)", re.I)
_VOLUME_RE = re.compile(r"(?:第\s*)?([" + _CN_NUM + r"\d]+)\s*(?:卷|冊|册)|\b(?:volume|vol\.?)\s*(\d+)", re.I)
_SPECIAL_WORDS = ("番外", "特别篇", "特別篇", "预告", "預告", "extra", "special", "omake", "bonus", "后记", "後記")


def normalize_title(title: Any) -> str:
    """标题归一：全半角、大小写、空白与常见装饰符号折叠。"""
    text = unicodedata.normalize("NFKC", str(title or "")).lower()
    text = re.sub(r"[《》「」『』\[\]【】()（）!！?？·・:：~～\-—_/\\,，.。'\"“”‘’]", "", text)
    text = re.sub(r"\s+", "", text)
    return text


def identity_key(title: Any, author: Any = "", language: Any = "") -> str:
    """同一作品在不同来源的统一身份键：归一标题 + 归一作者（可选语言）。"""
    base = normalize_title(title)
    who = normalize_title(author)
    if who:
        return f"{base}|{who}"
    return base or f"unknown:{normalize_title(language) or 'x'}"


def cn_to_int(text: str) -> int | None:
    """中文数字转整数，支持“一千零二十三”“十二”“两”等。"""
    text = str(text or "").strip()
    if not text:
        return None
    if re.fullmatch(r"\d+", text):
        return int(text)
    if any(ch not in CN_DIGITS and ch not in CN_UNITS for ch in text):
        return None
    total = 0
    section = 0
    number = 0
    for ch in text:
        if ch in CN_DIGITS:
            number = CN_DIGITS[ch]
        elif ch in CN_UNITS:
            unit = CN_UNITS[ch]
            if unit == 10000:
                section = (section + number) * unit
                total += section
                section = 0
            else:
                if number == 0:
                    number = 1
                section += number * unit
            number = 0
    return total + section + number


def chapter_number(title: Any) -> float | None:
    """从章节标题解析编号；支持第N话/回/章、Ch.N、Vol.N、裸数字与小数。"""
    text = unicodedata.normalize("NFKC", str(title or "")).strip()
    if not text:
        return None
    match = _EN_CHAPTER_RE.search(text)
    if match:
        try:
            return float(match.group(1))
        except ValueError:
            return None
    match = _CHAPTER_RE.search(text)
    if match:
        raw = match.group(1).strip(".")
        try:
            return float(raw)
        except ValueError:
            value = cn_to_int(raw)
            return float(value) if value is not None else None
    # 卷号也可作为对齐编号（第3卷 / Vol.3）
    vol = _VOLUME_RE.search(text)
    if vol:
        raw = (vol.group(1) or vol.group(2) or "").strip()
        try:
            return float(raw)
        except ValueError:
            value = cn_to_int(raw)
            return float(value) if value is not None else None
    # 纯数字或带小数点的裸编号（如 "12.5" / "第12話" 已在上方处理）
    bare = re.match(r"^\s*(\d+(?:\.\d+)?)\s*(?:[-—:：.、]|$)", text)
    if bare:
        try:
            return float(bare.group(1))
        except ValueError:
            return None
    if re.fullmatch(r"[" + _CN_NUM + r"]+", text):
        value = cn_to_int(text)
        return float(value) if value is not None else None
    return None


def chapter_kind(title: Any) -> str:
    """章节类型：volume（卷）/ special（番外、预告等）/ chapter（默认）。"""
    text = unicodedata.normalize("NFKC", str(title or "")).lower()
    if any(word in text for word in _SPECIAL_WORDS):
        return "special"
    if _VOLUME_RE.search(text):
        return "volume"
    return "chapter"


def _edition_score(edition: dict) -> float:
    score = 0.0
    for key, weight in (("score", 1.0), ("confidence", 1.0), ("rating", 1.0),
                        ("readable", 100.0), ("verified", 50.0)):
        value = edition.get(key)
        if isinstance(value, (int, float)):
            score += float(value) * weight
    if edition.get("ok") or edition.get("passed"):
        score += 80.0
    return score


def align_editions(editions: Iterable[dict]) -> dict:
    """跨源章节对齐。

    editions: [{source, name, score?, chapters: [{title, url}, ...]}, ...]
    返回:
      best: 排序后的主源 source
      order: 全部来源顺序（主源在前，用于失败换源）
      slots: [{key, kind, number, title, sources: {source: {title, url}}, order: [source...]}]
      matched: 对齐到至少 1 个来源的章节槽数量
      sources: 每个来源覆盖的章节数
    标题中的编号只用于对齐；没有编号的番外按归一标题单独成槽。
    """
    ranked = sorted([e for e in editions if isinstance(e, dict) and e.get("source")],
                    key=lambda e: (_edition_score(e), len(e.get("chapters") or [])), reverse=True)
    order = [str(e["source"]) for e in ranked]
    slots: dict[str, dict] = {}
    per_source: dict[str, int] = {}
    for edition in ranked:
        source = str(edition["source"])
        seen = 0
        for index, chapter in enumerate(edition.get("chapters") or []):
            if not isinstance(chapter, dict):
                continue
            title = str(chapter.get("title") or chapter.get("name") or "")
            url = str(chapter.get("url") or "")
            if not url:
                continue
            kind = chapter_kind(title)
            number = chapter_number(title)
            if number is not None:
                key = f"{kind}:{number:g}"
            else:
                key = f"{kind}:title:{normalize_title(title) or index}"
            slot = slots.setdefault(key, {"key": key, "kind": kind, "number": number,
                                          "title": title, "sources": {}, "order": []})
            if source not in slot["sources"]:
                slot["sources"][source] = {"title": title, "url": url}
                slot["order"].append(source)
                seen += 1
        per_source[source] = seen

    def slot_sort(item):
        slot = item[1]
        if slot["number"] is not None:
            return (0, slot["kind"] != "chapter", slot["number"], slot["key"])
        return (1, 0, 0, slot["key"])

    ordered = [slot for _, slot in sorted(slots.items(), key=slot_sort)]
    matched = sum(1 for slot in ordered if slot["sources"])
    return {"best": order[0] if order else "", "order": order, "slots": ordered,
            "matched": matched, "sources": per_source}


def work_relations(work: dict, related: Iterable[dict]) -> dict:
    """整理作品的媒体关系图（原作漫画/轻小说、动画、季度新番等）。"""
    nodes = [{"id": str(work.get("id") or identity_key(work.get("title"), work.get("author"))),
              "kind": str(work.get("kind") or "manga"),
              "title": str(work.get("title") or ""), "relation": "self"}]
    edges = []
    for item in related:
        if not isinstance(item, dict):
            continue
        node_id = str(item.get("id") or identity_key(item.get("title"), item.get("author")))
        relation = str(item.get("relation") or "related")
        nodes.append({"id": node_id, "kind": str(item.get("kind") or "related"),
                      "title": str(item.get("title") or ""), "relation": relation,
                      "season": item.get("season") or "", "year": item.get("year")})
        edges.append({"from": nodes[0]["id"], "to": node_id, "relation": relation})
    return {"nodes": nodes, "edges": edges}