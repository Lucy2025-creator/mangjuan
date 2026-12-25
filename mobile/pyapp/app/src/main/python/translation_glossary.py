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


# --------------------------------------------------------------------------- #
# 一致性检查 / 导入导出（5.0.0-alpha.19）
# --------------------------------------------------------------------------- #

def check_consistency(glossary: Dict[str, Any]) -> List[Dict[str, object]]:
    """静态检查术语表的冲突与链式改写风险；只读校验，不修改条目。

    返回问题列表，每项含 ``code/index/term/alias/message``：
    - ``invalid.glossary / invalid.entries / invalid.entry``：结构非法；
    - ``empty.term / empty.target``：必填字段为空；
    - ``duplicate.term``：源词重复（大小写折叠）；
    - ``self.alias``：别名与自身规范译法相同（应用时跳过）；
    - ``shared.alias``：同一别名映射到多个规范译法；
    - ``chain.alias``：别名同时是另一条目规范译法，存在链式改写风险；
    - ``alias.substr.target``：别名是另一规范译法的子串，存在部分改写风险。
    """
    issues: List[Dict[str, object]] = []
    if not isinstance(glossary, dict):
        return [{"code": "invalid.glossary", "message": "术语表不是对象"}]
    entries = glossary.get("entries")
    if not isinstance(entries, list):
        return [{"code": "invalid.entries", "message": "entries 不是列表"}]

    by_term: Dict[str, int] = {}
    by_alias: Dict[str, List[tuple]] = {}
    targets: Dict[str, List[int]] = {}

    for idx, entry in enumerate(entries):
        if not isinstance(entry, dict):
            issues.append({"code": "invalid.entry", "index": idx, "message": "条目不是对象"})
            continue
        term = str(entry.get("term") or "").strip()
        target = str(entry.get("target") or "").strip()
        if not term:
            issues.append({"code": "empty.term", "index": idx, "message": "term 为空"})
        if not target:
            issues.append({"code": "empty.target", "index": idx, "term": term, "message": "target 为空"})
        tkey = term.casefold()
        if tkey in by_term:
            issues.append({"code": "duplicate.term", "index": idx, "term": term,
                           "message": f"术语重复：{term}"})
        by_term[tkey] = idx
        targets.setdefault(target, []).append(idx)

        for alias in (entry.get("aliases") or []):
            a = str(alias or "").strip()
            if not a:
                continue
            if a == target:
                issues.append({"code": "self.alias", "index": idx, "term": term,
                               "alias": a, "message": "别名与规范译法相同，应用时跳过"})
            by_alias.setdefault(a, []).append((idx, term, target))

    for alias, refs in by_alias.items():
        target_set = {tg for _, _, tg in refs}
        if len(target_set) > 1:
            issues.append({
                "code": "shared.alias", "alias": alias,
                "entries": [{"index": i, "term": t, "target": tg} for i, t, tg in refs],
                "message": f"别名「{alias}」映射到多个规范译法",
            })
        if alias in targets:
            issues.append({"code": "chain.alias", "alias": alias,
                           "targets": targets[alias],
                           "message": f"别名「{alias}」同时是另一条目规范译法，存在链式改写风险"})
        if len(alias) >= 2:
            for target, idxs in targets.items():
                own_targets = {tg for _, _, tg in refs}
                if alias in target and target not in own_targets:
                    issues.append({"code": "alias.substr.target", "alias": alias,
                                   "target": target, "target_indexes": idxs,
                                   "message": f"别名「{alias}」是规范译法「{target}」的子串，部分改写风险"})
    return issues


def export_dict(glossary: Dict[str, Any]) -> Dict[str, Any]:
    """返回归一化后的术语表副本（可安全写盘 / 导出）；非法输入退化为空表。"""
    if not isinstance(glossary, dict):
        return empty()
    try:
        return normalize(glossary.get("entries") or [],
                         target=str(glossary.get("target") or "zh"))
    except ValueError:
        return empty()


def import_dict(raw: Any, *, merge: bool = False,
                base: Optional[Dict[str, Any]] = None
                ) -> tuple[Dict[str, Any], List[Dict[str, str]]]:
    """导入术语表；返回 ``(glossary, conflicts)``。

    - ``raw``：归一化前的对象（含 ``entries``）或条目列表；
    - ``merge=False``：以导入内容整体替换；
    - ``merge=True``：按 term 大小写折叠合并，已存在术语保留现有条目并记入 ``conflicts``；
    - ``base``：合并时的现有表；缺省读取磁盘活动表（便于单测注入内存表）。
    结构非法 / 字段非法时抛 ``ValueError``。
    """
    if isinstance(raw, list):
        raw_entries, target = raw, "zh"
    elif isinstance(raw, dict):
        raw_entries = raw.get("entries") or []
        target = str(raw.get("target") or "zh")
    else:
        raise ValueError("导入内容必须是对象或条目列表")

    incoming = normalize(raw_entries, target=target)
    if not merge:
        return incoming, []

    existing = base if isinstance(base, dict) else load()
    conflicts: List[Dict[str, str]] = []
    merged: List[Dict[str, str]] = list(existing.get("entries") or [])
    seen = {str(e.get("term") or "").casefold() for e in merged}
    for entry in incoming["entries"]:
        key = entry["term"].casefold()
        if key in seen:
            conflicts.append({"term": entry["term"], "reason": "术语已存在，合并时保留现有条目"})
            continue
        merged.append(entry)
        seen.add(key)
    return normalize(merged, target=target), conflicts


def import_file(path: Optional[Path] = None, *, merge: bool = False
                ) -> tuple[Dict[str, Any], List[Dict[str, str]]]:
    """从 JSON 文件导入；文件缺失/损坏返回空表与一条冲突说明，不抛异常。

    与 :func:`import_dict` 相同的合并语义；读取失败不污染现有术语表。
    """
    path = Path(path) if path else default_path()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError, AttributeError):
        return empty(), [{"term": "", "reason": "术语表文件缺失或损坏，已按空表处理"}]
    try:
        return import_dict(raw, merge=merge)
    except ValueError as exc:
        return empty(), [{"term": "", "reason": f"术语表校验未通过：{exc}"}]


def export_file(glossary: Dict[str, Any], path: Optional[Path] = None) -> Dict[str, Any]:
    """把归一化术语表原子写入指定文件；返回写入的归一化表。"""
    return save((glossary or {}).get("entries") or [], path,
                target=str((glossary or {}).get("target") or "zh"))


def _protected_literals(entries: List[Dict[str, Any]]) -> List[str]:
    """收集需要在别名替换期间受保护的规范词：target 与 term（长度 >= 2）。

    按长度降序，避免短规范词被长别名替换时先被拆开；去重保序。
    """
    literals: List[str] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        for lit in (str(entry.get("target") or ""), str(entry.get("term") or "")):
            if len(lit) >= 2 and lit not in literals:
                literals.append(lit)
    literals.sort(key=len, reverse=True)
    return literals


def apply(lines: List[Dict[str, Any]], glossary: Dict[str, Any],
          language: str = "ja") -> List[Dict[str, Any]]:
    """译后应用术语表：纠正配置过的错译别名，保留行顺序与框。

    规则：
    - 译文整条等于别名（去空白）-> 替换为规范译法；
    - 译文包含长度 >= 2 的别名子串 -> 子串替换为规范译法；
    - 规范译法/术语在替换期间用占位符保护，避免被其它条目的别名二次拆改；
    - 别名与规范译法相同的自映射跳过；长度 < 2 的别名只做整条匹配，不做子串替换；
    - 原文 ``jp`` 含术语但译文未命中时，不强行改译文（避免破坏行对齐），
      缺失情况由质量校验模块记录。
    """
    if not isinstance(glossary, dict):
        return lines
    entries = glossary.get("entries") or []
    if not entries or not isinstance(lines, list):
        return lines

    protected = _protected_literals(entries)
    out: List[Dict[str, Any]] = []
    for line in lines:
        if not isinstance(line, dict):
            out.append(line)
            continue
        zh = str(line.get("zh") or "")
        changed = False

        # 1) 占位保护：先把已有的规范译法/术语替换成占位符，替换完成再还原。
        placeholders: Dict[str, str] = {}
        for lit in protected:
            if lit in zh:
                token = f"\x00{len(placeholders)}\x00"
                placeholders[token] = lit
                zh = zh.replace(lit, token)

        # 2) 别名纠正；按别名长度降序，先替换长别名，避免短别名抢先截断。
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            target = str(entry.get("target") or "")
            if not target:
                continue
            aliases = [a for a in (entry.get("aliases") or []) if isinstance(a, str)]
            aliases.sort(key=len, reverse=True)
            for alias in aliases:
                if not alias or alias == target:
                    continue
                if zh.strip() == alias:
                    zh = target
                    changed = True
                    continue
                if len(alias) >= 2 and alias in zh:
                    zh = zh.replace(alias, target)
                    changed = True

        # 3) 还原受保护的规范词。
        for token, lit in placeholders.items():
            zh = zh.replace(token, lit)

        # 术语在原文出现、译文却完全没有规范译法且没有别名可纠：保持原样，
        # 这里不追加文字，避免破坏对齐。
        if changed:
            out.append({**line, "zh": zh})
        else:
            out.append(line)
    return out
