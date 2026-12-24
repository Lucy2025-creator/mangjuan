# -*- coding: utf-8 -*-
"""alpha.14 搜索召回纯逻辑模块（离线可测，不依赖 server.py / 网络）。

职责：
- 别名 / 译名 / 原名 / 罗马音 / 简称 / 常见误译 / 跨语言标题展开；
- 分层匹配打分（精确 > 别名命中 > 归一包含 > 模糊重合）；
- 跨源同名归并去重，汇总别名与来源。

说明：
- 本模块只做“纯召回 / 排序 / 归并”，不发起网络请求；机器翻译、站内检索由
  server 侧既有流程完成（server.py 本轮不改，接线 hook 见 alpha.14 报告）。
- aliases.json 损坏 / 缺字段时退化为空表，绝不阻断主流程。
"""

from __future__ import annotations

import json
import re
import time
import unicodedata
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parent
ALIAS_FILE = ROOT / "aliases.json"

_ALIAS_TTL = 600  # 秒，与 discovery 侧一致


def _empty_cache() -> Dict[str, Any]:
    """规范空缓存状态：字段齐全，避免外部清空/替换后取键 KeyError。"""
    return {"at": 0.0, "groups": [], "index": {}}


_ALIAS_CACHE: Dict[str, Any] = _empty_cache()


def reset_alias_cache() -> None:
    """清空别名索引缓存（测试隔离 / 配置热更新用），恢复规范空状态。"""
    global _ALIAS_CACHE
    _ALIAS_CACHE = _empty_cache()


def _normalize_cache() -> Dict[str, Any]:
    """容错：外部把缓存清空、替换成缺键/非字典对象后，自动补齐规范字段。

    跨测试同进程运行时，别名索引是模块级共享状态；任何一方清空缓存后，
    后续读取必须能自愈重载，而不是在 ``at/groups/index`` 上抛 KeyError。
    """
    global _ALIAS_CACHE
    if not isinstance(_ALIAS_CACHE, dict):
        _ALIAS_CACHE = _empty_cache()
    else:
        _ALIAS_CACHE.setdefault("at", 0.0)
        _ALIAS_CACHE.setdefault("groups", [])
        _ALIAS_CACHE.setdefault("index", {})
    return _ALIAS_CACHE


# --------------------------------------------------------------------------- #
# 归一化 / 语种
# --------------------------------------------------------------------------- #

def normalize(value: Any) -> str:
    """NFKC + 大小写折叠 + &→and，仅保留字母数字与 CJK（与 server.normalize 对齐）。"""
    text = unicodedata.normalize("NFKC", str(value or "")).casefold().replace("&", "and")
    return "".join(c for c in text if c.isalnum())


def detect_lang(title: Any) -> Optional[str]:
    """粗判语种：ja / ko / zh / en，无法判断返回 None。"""
    text = str(title or "")
    if not text:
        return None
    if re.search(r"[぀-ヿ]", text):
        return "ja"
    if re.search(r"[가-힯]", text):
        return "ko"
    if re.search(r"[一-鿿]", text):
        return "zh"
    if re.search(r"[A-Za-z]", text):
        return "en"
    return None


def _strip_subtitle(title: str) -> str:
    """去掉「剧场版 / 第二季 / 第 N 卷 / - 副标题」之类后缀，保留系列名。"""
    t = unicodedata.normalize("NFKC", str(title or "")).strip()
    t = re.sub(r"\s*[-—–:：]\s*(剧场版|第二季|第三季|第2季|第3季|第\s*\d+\s*季|剧场版).*$", "", t)
    t = re.sub(r"\s*第\s*\d+\s*[卷巻].*$", "", t)
    return t.strip()


# --------------------------------------------------------------------------- #
# 别名表（防御性读取）
# --------------------------------------------------------------------------- #

def alias_values(group: Dict[str, Any]) -> List[str]:
    """取一个别名组里的全部可读名，去空去重（保留原始大小写用于展示）。"""
    out: List[str] = []
    seen = set()
    for name in (group.get("zh"), group.get("hant"), group.get("ja"),
                 group.get("en"), *(group.get("other") or [])):
        clean = str(name or "").strip()
        key = normalize(clean)
        if clean and key and key not in seen:
            seen.add(key)
            out.append(clean)
    return out


def load_alias_groups() -> List[Dict[str, Any]]:
    """懒读 aliases.json；坏文件 / 非列表退化为空表。"""
    cache = _normalize_cache()
    now = time.time()
    if now - cache["at"] < _ALIAS_TTL and cache["groups"]:
        return cache["groups"]
    groups: List[Dict[str, Any]] = []
    index: Dict[str, Dict[str, Any]] = {}
    try:
        raw = json.loads(ALIAS_FILE.read_text(encoding="utf-8"))
        if isinstance(raw, list):
            for group in raw:
                if not isinstance(group, dict):
                    continue
                names = [n for n in (group.get("zh"), group.get("hant"), group.get("ja"),
                                      group.get("en"), *(group.get("other") or [])) if n]
                if not names:
                    continue
                groups.append(group)
                for name in names:
                    key = normalize(name)
                    if key:
                        index.setdefault(key, group)
    except (OSError, ValueError, TypeError, AttributeError):
        groups, index = [], {}
    cache.update({"at": now, "groups": groups, "index": index})
    return groups


def alias_index() -> Dict[str, Dict[str, Any]]:
    load_alias_groups()
    return dict(_normalize_cache()["index"])


def _bigrams(text: str) -> set:
    text = normalize(text)
    if len(text) <= 2:
        return {text} if text else set()
    return {text[i:i + 2] for i in range(len(text) - 1)}


def _overlap_score(a: str, b: str) -> float:
    """字符二元组 Jaccard 重合，用于顺序调换 / 漏字 / 误译的松散归并。"""
    ga, gb = _bigrams(a), _bigrams(b)
    if not ga or not gb:
        return 0.0
    return len(ga & gb) / len(ga | gb)


def matching_alias(key: str) -> Optional[Dict[str, Any]]:
    """按归一化名精确命中别名组；未命中再做单组包含 / 二元组重合兜底。"""
    if not key:
        return None
    index = alias_index()
    exact = index.get(key)
    if exact:
        return exact
    if len(key) < 3:
        return None
    # 包含关系：候选名包含查询词（或反过来），且唯一命中才采用。
    # 注意：组对象是 dict，不可哈希，不能塞进 set；按对象 id 去重后用列表保存。
    contains: List[Dict[str, Any]] = []
    seen: set = set()
    for name, group in index.items():
        if key in name or name in key:
            gid = id(group)
            if gid not in seen:
                seen.add(gid)
                contains.append(group)
    if len(contains) == 1:
        return contains[0]
    # 二元组松散重合：阈值 0.5，取最高且唯一的组。
    best: Optional[Dict[str, Any]] = None
    best_score = 0.5
    scored: List[Tuple[float, Dict[str, Any]]] = []
    for name, group in index.items():
        sc = _overlap_score(key, name)
        if sc >= best_score:
            scored.append((sc, group))
    if scored:
        scored.sort(key=lambda x: x[0], reverse=True)
        top, top_group = scored[0]
        if len(scored) == 1 or top - scored[1][0] >= 0.1:
            best, best_score = top_group, top
    return best


# --------------------------------------------------------------------------- #
# 查询展开
# --------------------------------------------------------------------------- #

def expand_query(query: str, *, title_pool: Optional[Sequence[str]] = None) -> Dict[str, Any]:
    """把查询展开为可用于各来源检索的变体集合。

    返回：
      - ``variants``：归一化检索词（别名组全语言 + 系列名 + 松散纠正）；
      - ``canonical``：可展示的规范名；
      - ``group``：命中的别名组（未命中为 None）；
      - ``match_level``：``exact_alias / alias_variant / fuzzy / raw``；
      - ``translations``：预留跨语言译文 hook（本机未接机翻，恒为空 dict）。
    """
    raw = str(query or "").strip()
    key = normalize(raw)
    group = matching_alias(key)
    variants: set[str] = set()
    canonical: List[str] = []
    match_level = "raw"

    if group:
        variants.update(normalize(n) for n in alias_values(group) if normalize(n))
        canonical = alias_values(group)
        match_level = "exact_alias"
    else:
        # 错别字纠正：在给定书名池里找最近归一化词（首字相同控制规模）。
        corrected = ""
        if title_pool and 3 <= len(key) <= 12:
            first = key[:1]
            cands = [t for t in title_pool if normalize(t)[:1] == first]
            norm = {normalize(t): t for t in cands}
            try:
                import difflib
                close = difflib.get_close_matches(key, list(norm), n=1, cutoff=0.88)
            except Exception:  # noqa: BLE001
                close = []
            if close:
                corrected = norm[close[0]]
                variants.add(normalize(corrected))
                canonical = [corrected]
                match_level = "fuzzy"
        variants.add(key)

    stripped = _strip_subtitle(raw)
    if stripped and normalize(stripped):
        variants.add(normalize(stripped))

    # 空词兜底：去掉纯符号结果。
    variants = {v for v in variants if v}
    if not variants:
        variants.add(key)

    return {
        "variants": sorted(v for v in variants if v),
        "canonical": canonical,
        "group": group,
        "match_level": match_level,
        "translations": {},  # 预留：跨语言机翻在 server 侧既有流程里接入
        "raw": raw,
    }


# --------------------------------------------------------------------------- #
# 结果分层打分
# --------------------------------------------------------------------------- #

TIER_EXACT = "exact"
TIER_ALIAS = "alias"
TIER_CONTAINS = "contains"
TIER_LOOSE = "loose"


def _identity_key(title: str, author: str) -> str:
    try:
        import content_graph as cg
        return cg.identity_key(title, author) if author else cg.normalize_title(title)
    except Exception:  # noqa: BLE001
        return re.sub(r"[^0-9a-z一-鿿]+", "", str(title or "").casefold())


def score_result(item: Dict[str, Any], expansion: Dict[str, Any],
                 *, lang: str = "all", readable: bool = False) -> Dict[str, Any]:
    """对单条结果按分层规则打分，返回带 ``recall`` 元数据的副本。"""
    row = dict(item)
    title = str(row.get("title") or "")
    author = str(row.get("author") or "")
    t_norm = normalize(title)
    variants = expansion["variants"]
    group = expansion.get("group")

    tier = TIER_LOOSE
    score = 0.0
    reasons: List[str] = []

    if t_norm and t_norm in variants:
        tier = TIER_EXACT
        score = 100.0
        reasons.append("标题精确命中")
    else:
        # 别名组内任一别名命中。
        alias_hit = False
        if group:
            for name in alias_values(group):
                if normalize(name) == t_norm:
                    alias_hit = True
                    break
        if alias_hit:
            tier = TIER_ALIAS
            score = 88.0
            reasons.append("别名/译名命中")
        elif t_norm and any(v and (v in t_norm or t_norm in v) for v in variants):
            tier = TIER_CONTAINS
            score = 66.0
            reasons.append("归一包含命中")
        else:
            best = max((_overlap_score(t_norm, v) for v in variants), default=0.0)
            if best >= 0.4:
                tier = TIER_LOOSE
                score = 38.0 * best
                reasons.append(f"松散重合 {best:.2f}")
            else:
                score = 10.0

    # 语言匹配加分
    item_lang = row.get("lang") or row.get("language") or detect_lang(title)
    if lang and lang != "all":
        if item_lang == lang:
            score += 10
            reasons.append("语言匹配")
        else:
            score += 2
    if readable:
        score += 15
        reasons.append("严格四段可读")

    row["recall"] = {"tier": tier, "score": round(score, 2), "reasons": reasons,
                     "lang": item_lang, "identity": _identity_key(title, author)}
    return row


def recall_search(items: Sequence[Dict[str, Any]], query: str, *,
                  lang: str = "all", readable: Optional[set] = None,
                  title_pool: Optional[Sequence[str]] = None) -> Dict[str, Any]:
    """对一批站内结果做展开 → 打分 → 排序 → 跨源归并。

    ``readable``：可选的“严格四段可读”来源 id 集合。
    返回 ``{expansion, results, merged}``；``merged`` 为归并去重后的结果。
    """
    expansion = expand_query(query, title_pool=title_pool)
    readable = readable or set()
    scored: List[Dict[str, Any]] = []
    for item in items or []:
        source = str(item.get("provider") or item.get("source") or "")
        scored.append(score_result(item, expansion, lang=lang, readable=source in readable))
    scored.sort(key=lambda r: r["recall"]["score"], reverse=True)
    merged = merge_cross_source(scored, group=expansion.get("group"))
    return {"expansion": expansion, "results": scored, "merged": merged}


def merge_cross_source(items: Sequence[Dict[str, Any]],
                       group: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    """按作品身份跨源归并：保留综合分最高一条，汇总别名与来源列表。

    命中同一别名组的不同译名/口语误译也归并为同一身份。
    """
    alias_norm = {normalize(n) for n in (alias_values(group) if group else [])}
    canonical = normalize(group.get("zh") or alias_values(group)[0]) if group else ""
    groups: Dict[str, List[Dict[str, Any]]] = {}
    order: List[str] = []
    for row in items or []:
        title = str(row.get("title") or "")
        author = str(row.get("author") or "")
        t_norm = normalize(title)
        if group and t_norm in alias_norm:
            key = f"alias:{canonical}"
        else:
            key = (row.get("recall") or {}).get("identity") or _identity_key(title, author)
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append(row)

    out: List[Dict[str, Any]] = []
    for key in order:
        rows = groups[key]
        if len(rows) == 1:
            out.append(rows[0])
            continue
        rows.sort(key=lambda r: r["recall"]["score"], reverse=True)
        best = dict(rows[0])
        sources = set()
        aliases = set(best.get("aliases") or [])
        for other in rows:
            src = str(other.get("provider") or other.get("source") or "")
            if src:
                sources.add(src)
            aliases.update(other.get("aliases") or [])
        best["aliases"] = sorted(a for a in aliases if a)
        best["cross_sources"] = sorted(s for s in sources if s)
        out.append(best)
    return out


if __name__ == "__main__":  # 简易自检
    res = recall_search([
        {"title": "脑洞学生会", "source": "demo"},
        {"title": "学生会也有洞", "source": "demo2"},
    ], "脑洞学生会")
    print(json.dumps(res["expansion"], ensure_ascii=False))
    for r in res["merged"]:
        print(r["title"], r["recall"]["tier"], r["recall"]["score"])
