# -*- coding: utf-8 -*-
"""把扩展来源（sources-extra.json）接到内置阅读器上。

之前扩展来源只在检索里露个名，点进阅读器就报"不支持"；这里给它们补上
目录 / 章节 / 图片三段桥接，形状与 reading.manifest 保持一致，
前端 reader.js 不用知道来源是原生还是扩展。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from collections import OrderedDict
from pathlib import Path
from threading import Lock
from urllib.parse import urlsplit

import providers as p
import wpsites

ROOT = Path(os.environ.get("MJ_ROOT") or Path(__file__).resolve().parent)
LOCK = Lock()
PAGES_CACHE: "OrderedDict[str, dict]" = OrderedDict()
PAGES_LIMIT = 48
MAX_IMAGE = 12 * 1024 * 1024
ADULT = re.compile(r"(porn|hentai|manhwa18|xxx|nsfw|smut|lewd|erotic|sex[- _]?parody)", re.I)
BLOCKED_HOSTS = {"arabmanhwa.com", "areakomik.com"}
IMAGE_TYPES = {"image/jpeg", "image/png", "image/webp", "image/gif", "image/avif"}
IMAGE_HEADERS = {
    "Accept": "image/avif,image/webp,image/apng,image/svg+xml,image/*,*/*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8,ja;q=0.7",
    "Sec-Fetch-Dest": "image",
    "Sec-Fetch-Mode": "no-cors",
    "Sec-Fetch-Site": "cross-site",
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
}


def _sniff_image(body):
    """不依赖 Content-Type 判断真实图格式；CDN 常把图标成 octet-stream。"""
    if body.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if body.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if body.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if len(body) > 12 and body[:4] == b"RIFF" and body[8:12] == b"WEBP":
        return "image/webp"
    if len(body) > 12 and body[4:8] == b"ftyp" and body[8:12] in (b"avif", b"avis"):
        return "image/avif"
    return ""


def _load(path, key="id"):
    try:
        rows = json.loads((ROOT / path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if isinstance(rows, dict):
        rows = list(rows.values())
    table = {}
    for row in rows:
        if isinstance(row, str):
            table[row] = globals().get("HOMES", {}).get(row, {"home": ""})
            continue
        if not isinstance(row, dict) or not row.get(key):
            continue
        table[row[key]] = row
    return table


HOMES = _load("sources-extra.json")
PRIORITY = _load("sources-extra-priority.json")
READABLE = _load("sources-extra-readable.json")


def is_extra(source):
    row = HOMES.get(source, {})
    return source.startswith("ws-") and bool(row.get("home")) and row.get("host") not in BLOCKED_HOSTS


def search_pool():
    """参与聚合检索的扩展源：已验收能内读的 + 人工挑过的优先源。"""
    keys = [key for key in READABLE if is_extra(key)]
    keys += [key for key in PRIORITY if is_extra(key) and key not in keys]
    return list(dict.fromkeys(keys))


SEARCH_SET = set(search_pool()[:30])
_STAMP = 0.0


def refresh():
    """扩展源清单在跑批时会一直变，热加载，省得每次重启十个服务。"""
    global HOMES, READABLE, PRIORITY, SEARCH_SET, _STAMP
    try:
        stamp = max((ROOT / name).stat().st_mtime
                    for name in ("sources-extra.json", "sources-extra-readable.json"))
    except OSError:
        return
    if stamp <= _STAMP:
        return
    HOMES = _load("sources-extra.json")
    READABLE = _load("sources-extra-readable.json")
    PRIORITY = _load("sources-extra-priority.json")
    SEARCH_SET = set(search_pool()[:30])
    _STAMP = stamp


def key_of(source, url):
    return hashlib.sha256(f"{source}\n{url}".encode("utf-8")).hexdigest()[:32]


def _work_url(chapter_url):
    """章节目录从作品页来：把章节 URL 去掉最后一段当作品页，取不到就算了。"""
    parts = urlsplit(chapter_url)
    segments = [seg for seg in parts.path.split("/") if seg]
    if len(segments) < 2:
        return ""
    return f"{parts.scheme}://{parts.netloc}/" + "/".join(segments[:-1]) + "/"


def directory(source, url):
    home = HOMES[source]["home"]
    data = wpsites.directory(url, home)
    chapters = data.get("chapters") or []
    return {"mode": "chapters", "title": data.get("title") or "", "series": url,
            "chapters": [{"title": row["title"], "url": row["url"]} for row in chapters]}


def _chapter_urls(rows):
    """过滤目录行，保留真正章节并按原顺序返回 URL。"""
    urls = []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        url = str(row.get("url") or "").strip()
        title = str(row.get("title") or "").strip()
        if not url or not wpsites.is_chapter(url):
            continue
        path = urlsplit(url).path.lower()
        if re.search(r"/(?:chapterlist|chapternum|chapter[-_]?list)(?:/|$)|/all\.html?$", path):
            continue
        if wpsites.ROW_JUNK.search(title):
            continue
        urls.append(url)
    return urls


def _first_real_chapter(rows):
    urls = _chapter_urls(rows)
    return urls[0] if urls else ""


def _work_chapter_urls(source, url, home):
    """作品页/目录页的章节列表；轻量目录不足时退化到通用阅读器。"""
    wps_urls = []
    try:
        wps_urls = _chapter_urls(wpsites.directory(url, home).get("chapters") or [])
    except (p.SourceError, OSError, ValueError):
        wps_urls = []
    if len(wps_urls) >= 2:
        return wps_urls
    try:
        import generic_reader
        if not generic_reader.supports(source):
            generic_reader.register(source, home.rstrip("/") + "/")
        rows = generic_reader.directory(source, url, 1).get("chapters") or []
        gen_urls = _chapter_urls(rows)
        if not gen_urls:
            gen_urls = [str(row.get("url") or "") for row in rows
                        if isinstance(row, dict) and str(row.get("url") or "").strip()]
        if len(gen_urls) > len(wps_urls):
            return gen_urls
    except Exception:  # noqa: BLE001
        pass
    return wps_urls


def _work_first_chapter(source, url, home):
    urls = _work_chapter_urls(source, url, home)
    return urls[0] if urls else ""


def open_chapter(source, url):
    home = HOMES[source]["home"]
    cache_key = key_of(source, url) if wpsites.is_chapter(url) else ""
    if cache_key:
        with LOCK:
            cached = PAGES_CACHE.get(cache_key)
            if cached and cached.get("item"):
                PAGES_CACHE.move_to_end(cache_key)
                return dict(cached["item"])
    directory_url = ""
    if wpsites.is_chapter(url) is False:
        # alpha.20：目录页/作品页才需要先取章节目录。旧逻辑只认以 / 结尾的
        # URL，潇湘书院等 /book/<id> 作品页会被误当章节页抓成 3 张假图。
        # 现在同时识别 WORK_HINT 路径，并跳过“作品目录/chapterlist”伪章节。
        path = urlsplit(url).path
        if path.endswith("/") or wpsites.WORK_HINT.search(path):
            first = _work_first_chapter(source, url, home)
            if not first:
                raise p.SourceError("这个扩展来源没有可读章节")
            directory_url = url
            url = first
    page = wpsites.read(url, home)

    def neighbour_urls():
        if directory_url:
            return _work_chapter_urls(source, directory_url, home)
        work = _work_url(url)
        if not work:
            return []
        try:
            data = wpsites.directory(work, home)
            return [row["url"] for row in data.get("chapters") or []]
        except (p.SourceError, OSError, ValueError):
            return []

    # 3.9.30：中文小说站的章节页没有图页，只有正文。以前这里直接报
    # 「这一话没有可识别的正文图」，整批小说站在 App 里打不开。
    if (page.get("mode") or "") == "text":
        text = str(page.get("text") or "")
        key = key_of(source, url)
        neighbours = neighbour_urls()
        previous = next_url = ""
        if url in neighbours:
            index = neighbours.index(url)
            previous = neighbours[index - 1] if index > 0 else ""
            next_url = neighbours[index + 1] if index + 1 < len(neighbours) else ""
        return {"id": key, "provider": source, "url": url, "mode": "text", "text": text,
                "title": page.get("title") or urlsplit(url).path.rstrip("/").rsplit("/", 1)[-1],
                "series": HOMES[source].get("name", ""), "count": 0,
                "previous": previous, "next": next_url,
                "previous_label": "上一章", "next_label": "下一章",
                "saved": False, "displayable": True}
    pages = page.get("pages") or []
    if not pages:
        raise p.SourceError("这一话没有可识别的正文图")
    key = key_of(source, url)
    neighbours = neighbour_urls()
    previous = next_url = ""
    if url in neighbours:
        index = neighbours.index(url)
        previous = neighbours[index - 1] if index > 0 else ""
        next_url = neighbours[index + 1] if index + 1 < len(neighbours) else ""
    item = {"id": key, "provider": source, "url": url, "mode": "image",
            "title": page.get("title") or urlsplit(url).path.rstrip("/").rsplit("/", 1)[-1],
            "series": HOMES[source].get("name", ""), "count": len(pages),
            "previous": previous, "next": next_url,
            "previous_label": "上一话", "next_label": "下一话",
            "saved": False, "displayable": True}
    with LOCK:
        PAGES_CACHE[key] = {"pages": pages, "chapter": url, "item": dict(item)}
        PAGES_CACHE.move_to_end(key)
        while len(PAGES_CACHE) > PAGES_LIMIT:
            PAGES_CACHE.popitem(last=False)
    return item


def image(key, page, source="", url=""):
    with LOCK:
        entry = PAGES_CACHE.get(key)
        if entry:
            PAGES_CACHE.move_to_end(key)
    if not entry:
        if not is_extra(source) or not url:
            raise p.SourceError("请刷新阅读器后重试")
        open_chapter(source, url)
        with LOCK:
            entry = PAGES_CACHE.get(key)
    if not entry:
        raise p.SourceError("请刷新阅读器后重试")
    pages = entry["pages"]
    if not 0 <= page < len(pages):
        raise p.SourceError("页码超出范围")
    response = p.retry_temporary(p.fetch, pages[page], timeout=(5, 20), max_bytes=MAX_IMAGE,
                                 referer=entry["chapter"], redirects=True, allow_cross_site=True,
                                 extra_headers=IMAGE_HEADERS)
    types = {part.split(";", 1)[0].strip().lower()
             for part in response.headers.get("Content-Type", "").split(",")}
    body = response.content
    if body.lstrip()[:1] == b"<":
        raise p.SourceError("来源返回了网页而不是漫画图（可能需要代理）")
    media = next((value for value in types if value in IMAGE_TYPES), "")
    if not media or len(body) < 100:
        media = _sniff_image(body)
        if not media:
            raise p.SourceError("来源未返回受支持的漫画图片")
    return media, body


