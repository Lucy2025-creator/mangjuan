# -*- coding: utf-8 -*-
"""5.0.0-alpha.3 翻译术语表 / 词汇表（独立 JSON，安全读写，译后应用）。

设计约束：
- 不写 ``settings.json``：术语表落在独立文件 ``translation-glossary.json``，
  由本模块自行校验、原子写入；主控接线时只需在设置页读写本模块 API。
- 安全：条目字段白名单 + 长度/字符校验；坏文件/缺字段退化为空表，不抛异常；
  写入走临时文件 + ``replace`` 原子替换，避免半写坏表。
- 译后应用：只做「错译别名纠正 / 规范译法兜底」，不改动原文 ``jp`` 与框 ``box``，
  保持行对齐；不在译文中凭空插入术语（对齐优先于强行点名）。

文件结构::

    {
      "version": 1,
      "target": "zh",
      "entries": [
        {"term": "源词", "target": "规范译法", "aliases": ["旧译", "错译"], "note": ""}
      ]
    }
"""
from __future__ import annotations

import json
import os
import re
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(os.environ.get("MJ_ROOT") or Path(__file__).resolve().parent)
GLOSSARY_FILE = ROOT / "translation-glossary.json"

VERSION = 1
MAX_TERM = 40
MAX_TARGET = 80
MAX_ALIAS = 40
MAX_NOTE = 200
MAX_ENTRIES = 500

_LOCK = threading.RLock()

_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def default_path() -> Path:
    return GLOSSARY_FILE


def _clean_text(value: Any, *, limit: int, field: str) -> str:
    text = str(value or "").strip()
    if len(text) > limit:
        raise ValueError(f"{field} 过长（上限 {limit}）")
    if _CONTROL.search(text):
        raise ValueError(f"{field} 含非法控制字符")
    return text


def _normalize_entry(raw: Dict[str, Any], seen: set) -> Dict[str, str]:
    if not isinstance(raw, dict):
        raise ValueError("条目必须是对象")
    term = _clean_text(raw.get("term"), limit=MAX_TERM, field="term")
    if not term:
        raise ValueError("term 不能为空")
    target = _clean_text(raw.get("target"), limit=MAX_TARGET, field="target")
    if not target:
        raise ValueError("target 不能为空")
    key = term.casefold()
    if key in seen:
        raise ValueError(f"术语重复：{term}")
    seen.add(key)

    aliases_raw = raw.get("aliases") or []
    if not isinstance(aliases_raw, list):
        raise ValueError("aliases 必须是列表")
    aliases: List[str] = []
    for alias in aliases_raw:
        cleaned = _clean_text(alias, limit=MAX_ALIAS, field="alias")
        if cleaned and cleaned not in aliases:
            aliases.append(cleaned)
    note = _clean_text(raw.get("note"), limit=MAX_NOTE, field="note")
    return {"term": term, "target": target, "aliases": aliases, "note": note}


def normalize(entries: List[Dict[str, Any]], *, target: str = "zh") -> Dict[str, Any]:
    """校验并归一化术语表；非法输入抛 ValueError。"""
    if not isinstance(entries, list):
        raise ValueError("entries 必须是列表")
    if len(entries) > MAX_ENTRIES:
        raise ValueError(f"条目数超过上限 {MAX_ENTRIES}")
    seen: set = set()
    normalized = [_normalize_entry(item, seen) for item in entries]
    return {"version": VERSION, "target": str(target or "zh"), "entries": normalized}


def empty() -> Dict[str, Any]:
    return {"version": VERSION, "target": "zh", "entries": []}


def load(path: Optional[Path] = None) -> Dict[str, Any]:
    """读取术语表；文件缺失/损坏/结构非法时返回空表，不抛异常。"""
    path = Path(path) if path else default_path()
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError, AttributeError):
        return empty()
    if not isinstance(saved, dict):
        return empty()
    entries = saved.get("entries")
    if not isinstance(entries, list):
        return empty()
    try:
        return normalize(entries, target=str(saved.get("target") or "zh"))
    except ValueError:
        return empty()


def save(entries: List[Dict[str, Any]], path: Optional[Path] = None,
         *, target: str = "zh") -> Dict[str, Any]:
    """校验 + 原子写入术语表，返回归一化后的表。"""
    glossary = normalize(entries, target=target)
    path = Path(path) if path else default_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(glossary, ensure_ascii=False, indent=1), encoding="utf-8")
    temporary.replace(path)
    return glossary


def lookup(glossary: Dict[str, Any], term: str) -> Optional[Dict[str, str]]:
    """按源词查条目（大小写不敏感）；无命中返回 None。"""
    if not isinstance(glossary, dict):
        return None
    entries = glossary.get("entries") or []
    key = str(term or "").casefold()
    for entry in entries:
        if isinstance(entry, dict) and str(entry.get("term") or "").casefold() == key:
            return entry
    return None


def apply(lines: List[Dict[str, Any]], glossary: Dict[str, Any],
          language: str = "ja") -> List[Dict[str, Any]]:
    """译后应用术语表：纠正配置过的错译别名，保留行顺序与框。

    规则：
    - 译文整条等于别名（去空白）-> 替换为规范译法；
    - 译文包含长度 >= 2 的别名子串 -> 子串替换为规范译法；
    - 原文 ``jp`` 含术语但译文未命中时，不强行改译文（避免破坏行对齐），
      缺失情况由质量校验模块记录。
    """
    if not isinstance(glossary, dict):
        return lines
    entries = glossary.get("entries") or []
    if not entries or not isinstance(lines, list):
        return lines

    out: List[Dict[str, Any]] = []
    for line in lines:
        if not isinstance(line, dict):
            out.append(line)
            continue
        zh = str(line.get("zh") or "")
        jp = str(line.get("jp") or "")
        changed = False
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            target = str(entry.get("target") or "")
            if not target:
                continue
            aliases = [a for a in (entry.get("aliases") or []) if isinstance(a, str)]
            for alias in aliases:
                if not alias:
                    continue
                if zh.strip() == alias:
                    zh = target
                    changed = True
                    break
                if len(alias) >= 2 and alias in zh:
                    zh = zh.replace(alias, target)
                    changed = True
            if zh.strip() == target:
                break
        # 术语在原文出现、译文却完全没有规范译法且没有别名可纠：保持原样，
        # 这里不追加文字，避免破坏对齐。
        if changed:
            out.append({**line, "zh": zh})
        else:
            out.append(line)
    return out
