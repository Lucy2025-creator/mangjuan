# -*- coding: utf-8 -*-
"""把跨源聚合的结果落成一本「独立的新书」，存进书架。

书架原有的条目是「已下载章节」（.cbz），这里放的是「章节索引」——
每话仍指向原来源，读的时候各走各的源，所以不占空间，也不会侵权复制正文。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from pathlib import Path

ROOT = Path(os.environ.get("MJ_ROOT") or Path(__file__).resolve().parent)
DIR = ROOT / "merged-books"
MAX_CHAPTERS = 3000


def _safe_id(value):
    return bool(re.fullmatch(r"[a-f0-9]{12}", value or ""))


def _path(book_id):
    return DIR / f"{book_id}.json"


def save(payload):
    if not isinstance(payload, dict):
        raise ValueError("聚合书籍格式无效")
    title = str(payload.get("title") or "").strip()[:120]
    chapters = payload.get("chapters")
    if not title:
        raise ValueError("缺少书名")
    if not isinstance(chapters, list) or not chapters:
        raise ValueError("没有可保存的章节")
    rows = []
    for chapter in chapters[:MAX_CHAPTERS]:
        if not isinstance(chapter, dict):
            continue
        url = str(chapter.get("url") or "").strip()
        source = str(chapter.get("source") or "").strip()
        if not url or not source or not re.match(r"https?://", url):
            continue
        rows.append({"source": source, "source_name": str(chapter.get("source_name") or source)[:40],
                     "url": url, "title": str(chapter.get("title") or "")[:200],
                     "number": chapter.get("number")})
    if not rows:
        raise ValueError("章节列表里没有有效条目")

    sources = payload.get("sources") if isinstance(payload.get("sources"), list) else []
    clean_sources = []
    for row in sources[:24]:
        if isinstance(row, dict) and row.get("source"):
            clean_sources.append({"source": str(row["source"])[:40],
                                  "name": str(row.get("name") or row["source"])[:80],
                                  "image": str(row.get("image") or "")[:600],
                                  "count": int(row.get("count") or 0),
                                  "lang": str(row.get("lang") or "")[:12]})
    cover = str(payload.get("cover") or "")
    if not cover:
        cover = next((row["image"] for row in clean_sources if row.get("image")), "")

    book_id = hashlib.sha1(f"{title}|{rows[0]['url']}|{time.time()}".encode()).hexdigest()[:12]
    book = {"id": book_id, "title": title, "cover": cover[:600],
            "created": time.time(), "sources": clean_sources,
            "chapters": rows, "count": len(rows)}
    DIR.mkdir(parents=True, exist_ok=True)
    _path(book_id).write_text(json.dumps(book, ensure_ascii=False), "utf-8")
    return {"ok": True, "id": book_id, "count": len(rows), "title": title, "cover": cover}


def load(book_id):
    if not _safe_id(book_id):
        return None
    try:
        data = json.loads(_path(book_id).read_text("utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def summaries():
    DIR.mkdir(parents=True, exist_ok=True)
    rows = []
    for path in DIR.glob("*.json"):
        try:
            data = json.loads(path.read_text("utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict) or not data.get("chapters"):
            continue
        rows.append({"kind": "merged", "id": data.get("id", path.stem), "title": data.get("title", ""),
                     "cover": data.get("cover", ""), "count": data.get("count", len(data["chapters"])),
                     "created": data.get("created", 0),
                     "sources": len(data.get("sources") or []),
                     "provider": "merged", "url": "/book?id=" + data.get("id", path.stem)})
    rows.sort(key=lambda row: -(row.get("created") or 0))
    return rows


def remove(book_id):
    if not _safe_id(book_id):
        return {"ok": False, "error": "书籍编号无效"}
    try:
        _path(book_id).unlink()
        return {"ok": True}
    except FileNotFoundError:
        return {"ok": False, "error": "这本书不在书架里"}
    except OSError as exc:
        return {"ok": False, "error": str(exc)}
