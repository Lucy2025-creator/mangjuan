# -*- coding: utf-8 -*-
"""マンガほっとWEB（web.mangahot.jp）来源包 Python 适配器。

- 搜索：/search/?keyword=… 结果页的 /works/detail.php?work_code=…
- 目录：作品页 /works/free.php?story_id=… 章节链接
- 章节：POST /works/fls.php（story_id + page_no）取得 base64 图页路径，
  图片前缀为 /app_img/。
"""
from __future__ import annotations

import base64
import json
import re
from urllib.parse import quote, urljoin, urlsplit

import providers as p

BASE = "https://web.mangahot.jp"
WORK = re.compile(r"/works/detail\.php\?work_code=([A-Za-z0-9_]+)")
CHAPTER = re.compile(r"/works/free\.php\?story_id=(\d+)")
TAG = re.compile(r"<[^>]+>")


def _text(value):
    return " ".join(TAG.sub(" ", value or "").replace("&nbsp;", " ").split())


def _page(url, **kwargs):
    response = p.retry_temporary(p.fetch, url, timeout=(5, 12), max_bytes=1_000_000,
                                 referer=BASE + "/", **kwargs)
    return response.content.decode("utf-8", "replace")


def search(query):
    html = _page(f"{BASE}/search/", params={"keyword": query})
    found, seen = [], set()
    for match in re.finditer(
            r'<a\s+href="(/works/detail\.php\?work_code=[A-Za-z0-9_]+)"[^>]*>(.*?)</a>',
            html, re.I | re.S):
        path, body = match.group(1), match.group(2)
        name = re.search(r'<div class="work_name">(.*?)</div>', body, re.I | re.S)
        title = _text(name.group(1) if name else "")
        if not title:
            title = _text(body)[:60]
        if not title or path in seen:
            continue
        seen.add(path)
        found.append(p.result(title, urljoin(BASE, path), "comic", access="work"))
        if len(found) >= 20:
            break
    return found


def directory(url, page=1):
    if int(page or 1) != 1:
        raise p.SourceError("マンガほっと只有一页目录")
    target = urljoin(BASE, url)
    parsed = urlsplit(target)
    if not parsed.path.endswith("/works/detail.php"):
        raise p.SourceError("マンガほっと作品地址无效")
    html = _page(target)
    chapters_by_id = {}
    # 同一个 story_id 在页面里可能出现两次（「最初から読む」按钮 + 话列表），
    # 只取后跟 episode_name 的那一条；用固定窗口读取，避免被内部嵌套的 <a> 截断。
    for match in re.finditer(r'<a\s+href="/works/free\.php\?story_id=(\d+)"[^>]*>', html, re.I):
        story_id = match.group(1)
        segment = html[match.end():match.end() + 4000]
        title_match = re.search(r'<div class="episode_name[^"]*">(.*?)</div>', segment,
                                re.I | re.S)
        if not title_match:
            continue
        title = _text(title_match.group(1))
        if title:
            chapters_by_id[story_id] = {"title": title,
                                        "url": f"{BASE}/works/free.php?story_id={story_id}",
                                        "number": int(story_id), "lang": "ja", "locked": False}
    chapters = list(chapters_by_id.values())
    chapters.sort(key=lambda row: row["number"])
    if not chapters:
        raise p.SourceError("マンガほっと没有公开的免费章节")
    title_match = re.search(r"<title[^>]*>(.*?)</title>", html, re.I | re.S)
    title = _text((title_match.group(1) if title_match else "").split("｜", 1)[0])
    return {"mode": "chapters", "title": title, "series": title, "series_url": target,
            "url": target, "chapters": chapters}


def chapter(url):
    match = CHAPTER.search(urljoin(BASE, url))
    if not match:
        raise p.SourceError("マンガほっと章节地址无效")
    story_id = match.group(1)
    page_url = f"{BASE}/works/free.php?story_id={story_id}"
    html = _page(page_url)
    title_match = re.search(r"<title[^>]*>(.*?)</title>", html, re.I | re.S)
    title = _text(title_match.group(1)) if title_match else ""
    images, seen = [], set()
    # 页面加载器按批读取；连续 3 批没有新图就停。
    stale = 0
    for page_no in range(1, 61):
        raw = _page(f"{BASE}/works/fls.php", data={"story_id": story_id, "page_no": str(page_no)})
        try:
            payload = json.loads(raw)
        except ValueError:
            break
        rows = payload.get("result") if isinstance(payload, dict) else None
        if not isinstance(rows, list):
            break
        fresh = 0
        for encoded in rows:
            if not isinstance(encoded, str):
                continue
            try:
                path = base64.b64decode(encoded).decode("utf-8", "replace").strip()
            except Exception:  # noqa: BLE001
                continue
            if not path or path in seen:
                continue
            image = urljoin(BASE, f"/app_img/{path.lstrip('/')}")
            if urlsplit(image).scheme not in {"http", "https"}:
                continue
            seen.add(path)
            images.append(image)
            fresh += 1
        stale = stale + 1 if not fresh else 0
        if stale >= 3:
            break
    if not images:
        raise p.SourceError("マンガほっと未返回这一话的公开图页")
    return {"mode": "image", "title": title, "pages": images, "series": ""}
