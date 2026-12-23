# -*- coding: utf-8 -*-
"""Flame Comics（flamecomics.xyz）：Next.js 数据页，目录与正文图页都来自 __NEXT_DATA__。"""
from __future__ import annotations

import json
import re
import time
from urllib.parse import quote, urlsplit

import requests

import providers as p

SOURCE = "flamecomics"
HOST = "flamecomics.xyz"
BASE = f"https://{HOST}"
IMAGE_HOST = "cdn.flamecomics.xyz"
WORK = r"/series/([1-9]\d{0,5})"
CHAPTER = r"/series/([1-9]\d{0,5})/([a-f0-9]{16})"
IMAGE_PATH = r"/uploads/images/series/[1-9]\d{0,5}/[a-f0-9]{16}/[A-Za-z0-9][A-Za-z0-9._-]{0,120}\.(?:jpe?g|png|webp)"
IMAGE_RE = re.compile(IMAGE_PATH, re.I)
INDEX_TTL = 900
_INDEX_CACHE = {"at": 0.0, "rows": []}


def _fast_page(url, timeout=(8, 30)):
    """站点直连偶尔握手超时/断连；先快速直连重试，失败再走统一抓取（含代理/DoH）。"""
    headers = {"User-Agent": p.USER_AGENT, "Accept": "text/html,application/xhtml+xml"}
    for attempt in range(3):
        try:
            response = requests.get(url, headers=headers, timeout=timeout, allow_redirects=True)
            if response.status_code == 200 and len(response.content) >= 300:
                return p.html.fromstring(p.decode_html(response.content, response.headers))
        except (requests.RequestException, ValueError, p.etree.ParserError):
            pass
        if attempt < 2:
            time.sleep(0.5 * (attempt + 1))
    return p.retry_temporary(p.page, url, timeout=timeout, max_bytes=8_000_000, referer=BASE + "/")


def _next_data(url, timeout=(8, 35), with_title=False):
    try:
        tree = _fast_page(url, timeout=timeout)
    except p.SourceError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise p.SourceError("Flame Comics 页面暂时不可用") from exc
    rows = tree.xpath('//script[@id="__NEXT_DATA__"]/text()')
    raw = rows[0] if rows else ""
    try:
        data = json.loads(raw)
    except (ValueError, TypeError) as exc:
        raise p.SourceError("Flame Comics 页面数据解析失败") from exc
    props = ((data.get("props") or {}).get("pageProps") or {})
    if not isinstance(props, dict):
        raise p.SourceError("Flame Comics 页面数据格式异常")
    if with_title:
        return props, p.value(tree, "//title/text()")
    return props


def work_url(url):
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.netloc != HOST or parts.query or parts.fragment:
        return ""
    return url if re.fullmatch(WORK, parts.path) else ""


def valid_image(url):
    parts = urlsplit(url)
    return (parts.scheme == "https" and parts.netloc == IMAGE_HOST
            and not parts.fragment and not parts.query
            and bool(IMAGE_RE.fullmatch(parts.path)))


def _cover(series):
    cover = str(series.get("cover") or "").strip().lstrip("/")
    sid = series.get("series_id")
    if not sid or not cover or "/" in cover or ".." in cover:
        return ""
    stamp = series.get("last_edit") or series.get("time") or ""
    return f"https://{IMAGE_HOST}/uploads/images/series/{sid}/{quote(cover)}" + (f"?{stamp}" if stamp else "")


def _browse_rows():
    now = time.time()
    if _INDEX_CACHE["rows"] and now - _INDEX_CACHE["at"] < INDEX_TTL:
        return _INDEX_CACHE["rows"]
    props = _next_data(BASE + "/browse", timeout=(10, 40))
    rows = []
    for series in props.get("series") or []:
        if not isinstance(series, dict):
            continue
        sid = series.get("series_id")
        title = str(series.get("title") or "").strip()
        if not isinstance(sid, int) or not title:
            continue
        rows.append({"id": sid, "title": title, "cover": _cover(series),
                     "year": series.get("year"), "status": series.get("status")})
    if not rows:
        raise p.SourceError("Flame Comics 未返回作品索引")
    _INDEX_CACHE.update(at=now, rows=rows)
    return rows


def search(query):
    tokens = [token for token in re.split(r"[\s:：\-_/,]+", (query or "").casefold()) if token]
    found = []
    for row in _browse_rows():
        title = row["title"].casefold()
        if tokens and not all(token in title for token in tokens):
            continue
        score = 0 if title == (query or "").strip().casefold() else 1
        found.append((score, len(row["title"]), row))
    found.sort(key=lambda item: (item[0], item[1]))
    return [p.result(row["title"], f"{BASE}/series/{row['id']}", "comic", image=row["cover"])
            for _, _, row in found[:12]]


def directory(url):
    work = work_url(url)
    if not work:
        raise p.SourceError("Flame Comics 作品地址无效")
    props = _next_data(work)
    series = props.get("series") if isinstance(props.get("series"), dict) else {}
    raw_chapters = props.get("chapters") if isinstance(props.get("chapters"), list) else []
    title = str(series.get("title") or "").strip()
    sid = series.get("series_id")
    if not title or not raw_chapters:
        raise p.SourceError("Flame Comics 未公开返回章节目录")
    chapters = []
    seen = set()
    for row in raw_chapters:
        if not isinstance(row, dict):
            continue
        token = str(row.get("token") or "")
        if not re.fullmatch(r"[a-f0-9]{16}", token):
            continue
        number = str(row.get("chapter") or "").strip()
        subtitle = str(row.get("title") or "").strip()
        label = "Chapter " + (number.rstrip("0").rstrip(".") if "." in number else number)
        if subtitle:
            label += " - " + subtitle
        target = f"{BASE}/series/{sid}/{token}"
        if target in seen:
            continue
        seen.add(target)
        chapters.append({"title": label, "url": target, "lang": "en",
                         "number": number, "_order": _chapter_order(number)})
    if not chapters:
        raise p.SourceError("Flame Comics 未公开返回章节目录")
    chapters.sort(key=lambda item: (item.pop("_order"), item["url"]))
    return {"mode": "chapters", "title": title, "series": title, "series_url": work,
            "language": "en", "chapters": chapters,
            "total_chapters": len(chapters), "directory_complete": True}


def _chapter_order(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return 999999.0


def chapter(url):
    parts = urlsplit(url)
    match = re.fullmatch(CHAPTER, parts.path) if parts.scheme == "https" and parts.netloc == HOST else None
    if not match or parts.fragment:
        raise p.SourceError("Flame Comics 章节地址无效")
    sid, token = match[1], match[2]
    props, page_title = _next_data(url, with_title=True)
    data = props.get("chapter") if isinstance(props.get("chapter"), dict) else {}
    if str(data.get("series_id") or "") != sid:
        raise p.SourceError("Flame Comics 章节数据不匹配")
    images = data.get("images") if isinstance(data.get("images"), dict) else {}
    pages = []
    for key in sorted(images, key=lambda value: int(value) if str(value).isdigit() else 999999):
        info = images.get(key)
        name = str(info.get("name") or "").strip() if isinstance(info, dict) else ""
        if name.lower().startswith("read_on_flame") or not re.fullmatch(
                r"[A-Za-z0-9][A-Za-z0-9._-]{0,120}\.(?:jpe?g|png|webp)", name, re.I):
            continue
        target = f"https://{IMAGE_HOST}/uploads/images/series/{sid}/{token}/{quote(name)}"
        if valid_image(target):
            pages.append(target)
    if not pages:
        raise p.SourceError("Flame Comics 未公开返回正文图页")
    title = str(data.get("chapter_title") or "").strip()
    number = str(data.get("chapter") or "").strip()
    label = "Chapter " + (number.rstrip("0").rstrip(".") if "." in number else number)
    if title:
        label += " - " + title
    series = re.sub(r"\s*-\s*Chapter\s+.*?\s*-\s*Flame Comics.*$", "", page_title).strip()
    return {"mode": "image", "title": label, "series": series, "series_url": f"{BASE}/series/{sid}",
            "language": "en", "scope": "chapter", "layout": "scroll", "pages": pages,
            "previous": "", "next": ""}


def read(url):
    if work_url(url):
        return directory(url)
    return chapter(url)