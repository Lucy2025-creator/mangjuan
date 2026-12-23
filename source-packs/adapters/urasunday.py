# -*- coding: utf-8 -*-
"""裏サンデー（urasunday.com）来源包 Python 适配器。

四个入口都由官方公开页面解析：
- 搜索：连载/完结作品索引（站内没有独立搜索表单）按题名匹配；
- 目录：作品页的 /title/<id>/<episode> 章节链接；
- 章节：章节页内嵌的 secure/.../manga_page_high/*.webp 图页列表。
"""
from __future__ import annotations

import re
import time
import unicodedata
from urllib.parse import urljoin, urlsplit

import providers as p

BASE = "https://urasunday.com"
CATALOG_PAGES = (f"{BASE}/serial_title", f"{BASE}/complete_title")
WORK = re.compile(r"/title/(\d+)/?$")
CHAPTER = re.compile(r"/title/(\d+)/(\d+)/?$")
_CACHE = {"at": 0.0, "items": []}


def _norm(value):
    text = unicodedata.normalize("NFKC", value or "").casefold()
    return "".join(ch for ch in text if ch.isalnum())


def _page(url):
    response = p.retry_temporary(p.fetch, url, timeout=(5, 15), max_bytes=1_500_000,
                                 referer=BASE + "/")
    return response.content.decode("utf-8", "replace")


def _text(html):
    return " ".join(re.sub(r"<[^>]+>", " ", html or "").split())


def _catalog():
    if _CACHE["items"] and time.time() - _CACHE["at"] < 1800:
        return _CACHE["items"]
    rows, seen = [], set()
    for catalog in CATALOG_PAGES:
        try:
            html = _page(catalog)
        except (p.SourceError, OSError):
            continue
        for match in re.finditer(r'<a\s+href="(/title/(\d+))"[^>]*>\s*<img[^>]+alt="([^"]+)"',
                                 html, re.I | re.S):
            title = match.group(3).replace("作品サムネイル", "").strip("「」 ").strip()
            url = urljoin(BASE, match.group(1))
            if not title or url in seen:
                continue
            seen.add(url)
            rows.append((title, url))
    if rows:
        _CACHE.update(at=time.time(), items=rows)
    return rows


def search(query):
    key = _norm(query)
    if len(key) < 2:
        return []
    rows = []
    for title, url in _catalog():
        name = _norm(title)
        if name and (key in name or (len(name) >= 2 and name in key)):
            rows.append(p.result(title, url, "comic", access="work"))
        if len(rows) >= 20:
            break
    return rows


def directory(url, page=1):
    if int(page or 1) != 1:
        raise p.SourceError("裏サンデー只有一页目录")
    match = WORK.search(urlsplit(url).path)
    if not match:
        # 也允许直接传章节地址：先削回作品页
        chapter = CHAPTER.search(urlsplit(url).path)
        if not chapter:
            raise p.SourceError("裏サンデー作品地址无效")
        url = f"{BASE}/title/{chapter.group(1)}"
        match = WORK.search(urlsplit(url).path)
    work_id = match.group(1)
    html = _page(f"{BASE}/title/{work_id}")
    title_match = re.search(r'<meta\s+property="og:title"\s+content="([^"]+)"', html, re.I)
    title = title_match.group(1).strip() if title_match else ""
    chapters, seen = [], set()
    for item in re.finditer(
            rf'<a[^>]+href="(/title/{work_id}/(\d+))"[^>]*>(.*?)</a>', html, re.I | re.S):
        path, episode, label = item.group(1), int(item.group(2)), _text(item.group(3))
        if not label or path in seen:
            continue
        seen.add(path)
        chapters.append({"title": re.sub(r"^NEW\s*", "", label), "url": BASE + path,
                         "number": episode, "lang": "ja", "locked": False})
    chapters.sort(key=lambda row: row["number"])
    if not chapters:
        raise p.SourceError("裏サンデー没有返回公开章节目录")
    return {"mode": "chapters", "title": title, "series": title, "series_url": f"{BASE}/title/{work_id}",
            "url": f"{BASE}/title/{work_id}", "chapters": chapters}


def chapter(url):
    html = _page(url)
    pages, seen = [], set()
    # 章节页把读图器页表写在 const 数组里：{ src: 'https://urasunday.com/secure/.../1.webp?hash=…' }
    for match in re.finditer(
            r"src:\s*['\"](https://urasunday\.com/secure/[^'\"]+?"
            r"\.(?:webp|jpe?g|png)\?[^'\"]*)['\"]", html, re.I):
        image = match.group(1)
        if image not in seen:
            seen.add(image)
            pages.append(image)
    if not pages:
        for match in re.finditer(
                r"https://urasunday\.com/secure/[^\"'<> ]+?\.(?:webp|jpe?g|png)\?[^\"'<> ]*",
                html, re.I):
            image = match.group(0)
            if image not in seen:
                seen.add(image)
                pages.append(image)
    if not pages:
        raise p.SourceError("裏サンデー未返回这一话的公开图页")
    title_match = re.search(r"<title[^>]*>(.*?)</title>", html, re.S | re.I)
    title = " ".join(title_match.group(1).split()) if title_match else ""
    return {"mode": "image", "title": title, "pages": pages, "series": ""}
