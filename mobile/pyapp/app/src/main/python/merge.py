# -*- coding: utf-8 -*-
"""跨源聚合：同一部作品在 A 站只有前半、B 站只有后半时，按话数对齐拼成完整目录。
每一话标注它来自哪个源，阅读时各走各的源（手机上有 WebView 桥就能读）。
有翻译时语言差异可忽略——这里只负责把「可读的部分」拼全。
"""
from __future__ import annotations

import re
import unicodedata
from concurrent.futures import ThreadPoolExecutor, as_completed

# 默认聚合池：以国内可达、有章节目录的源为主，外加 MangaDex 等
DEFAULT_POOL = [
    "dm5", "jisu", "manhuaren", "manhuagui", "baozi", "manwa", "zaimanhua",
    "kanman", "kaobei", "dogemanga", "mangashe", "wmh1234", "hipmh",
    "dingmanhua", "wmanhua", "dongmanla", "manben", "aisamanhua",
    "dex", "mangaworld", "mangataro", "weebcentral",
]


def chapter_number(title):
    """从话名里取主序号（第N话 / Chapter N / N.xxx / 纯数字）。"""
    text = unicodedata.normalize("NFKC", title or "")
    # 优先匹配带「话/回/章/episode/chapter」标记的数字
    marked = re.search(r"(\d+(?:\.\d+)?)\s*(?:话|話|回|章|节|節|集|期|ep(?:isode)?\.?|ch(?:apter)?\.?)", text, re.I)
    if marked:
        return float(marked.group(1))
    plain = re.search(r"\d+(?:\.\d+)?", text)
    return float(plain.group()) if plain else None


def _directory(server, source, url):
    import providers as p
    import reading as r
    try:
        if source in server.PAGED_CONTENTS:
            data = server.PAGED_CONTENTS[source](url, 1)
        elif source in r.GIGA:
            data = {"chapters": p.gigaviewer_directory(url)}
        else:
            data = server.inline_directory(source, url)
    except Exception:  # noqa: BLE001
        return []
    chapters = data.get("chapters") or []
    out = []
    for chapter in chapters:
        target = chapter.get("url")
        if target and r.valid_chapter(source, target):
            out.append({"title": chapter.get("title", ""), "url": target,
                        "lang": chapter.get("lang", ""), "locked": chapter.get("locked", False)})
    return out


def _collect(server, source, query, variants):
    event = server.searched(source, query, variants)
    items = event.get("items") or []
    if not items:
        return None
    best = (next((it for it in items if it.get("score") == 100 and it.get("reader") and not it.get("related")), None)
            or next((it for it in items if it.get("reader") and not it.get("related")), None)
            or next((it for it in items if it.get("score") == 100), None)
            or items[0])
    url = best.get("url")
    if not url:
        return None
    chapters = _directory(server, source, url)
    if not chapters:
        return None
    return {"source": source, "name": best.get("title", ""), "url": url,
            "image": best.get("image", ""), "lang": server.SOURCES[source][1], "chapters": chapters}


def build(title, sources=""):
    import server

    key = server.normalize(title)
    group = server.matching_alias(key)
    variants = {key, *map(server.normalize, server.alias_values(group))} if group else {key}
    pool = [s.strip() for s in sources.split(",") if s.strip()] if sources else list(DEFAULT_POOL)
    pool = [s for s in pool if s in server.SOURCES]
    priority = {source: index for index, source in enumerate(pool)}

    found = []
    with ThreadPoolExecutor(max_workers=8) as executor:
        futures = {executor.submit(_collect, server, source, title, variants): source for source in pool}
        try:
            for future in as_completed(futures, timeout=55):
                try:
                    result = future.result()
                except Exception:  # noqa: BLE001
                    result = None
                if result:
                    found.append(result)
        except TimeoutError:
            pass

    if not found:
        return {"title": title, "sources": [], "chapters": [], "total": 0,
                "message": "没有哪个来源能给出这部作品的章节目录"}

    by_number = {}
    unnumbered = []
    coverage = []
    for entry in found:
        numbers = []
        for chapter in entry["chapters"]:
            number = chapter_number(chapter["title"])
            tagged = {**chapter, "source": entry["source"], "source_name": entry["name"]}
            if number is None:
                unnumbered.append(tagged)
            else:
                by_number.setdefault(number, []).append(tagged)
                numbers.append(number)
        coverage.append({"source": entry["source"], "name": entry["name"], "url": entry["url"],
                         "image": entry["image"], "lang": entry["lang"], "count": len(entry["chapters"]),
                         "min": min(numbers) if numbers else None, "max": max(numbers) if numbers else None})

    merged = []
    for number in sorted(by_number):
        options = sorted(by_number[number], key=lambda c: (c.get("locked", False), priority.get(c["source"], 99)))
        chosen = options[0]
        merged.append({**chosen, "number": number,
                       "alternatives": [{"source": c["source"], "url": c["url"], "title": c["title"]}
                                        for c in options[1:]]})

    coverage.sort(key=lambda row: -(row["count"]))
    return {"title": title, "sources": coverage, "chapters": merged, "total": len(merged),
            "unnumbered": unnumbered[:50],
            "message": f"聚合 {len(found)} 个来源，拼出 {len(merged)} 话"}
