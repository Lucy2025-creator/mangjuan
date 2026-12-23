"""ComicK（comick.live）：3.9.12 新增的真实可读源。

数据接口在 comick.live 自身的 `/api/comics/...`，不依赖已被 Cloudflare 拦住的
`api.comick.io` 阅读接口：
- 搜索：`https://api.comick.dev/v1.0/search?q=...`（轻量 JSON）
- 目录：`https://comick.live/api/comics/{slug}/chapter-list?lang=en`
- 章节：`https://comick.live/api/comics/{slug}/{hid}-chapter-{chap}-{lang}`，返回 images
- 封面：`https://cdn1.comicknew.pictures/{slug}/covers/{b2key}`
"""

import json
import re
from urllib.parse import urlsplit

import providers as p

SOURCE = "comick"
HOST = "comick.live"
BASE = f"https://{HOST}"
API = "https://api.comick.dev"
WORK = r"/comic/([a-z0-9-]+)"
CHAPTER = r"/comic/[a-z0-9-]+/[A-Za-z0-9_-]+-chapter-[^/]+-[a-z]{2,5}"
IMAGE_HOSTS = {"cdn1.comicknew.pictures", "cdn.comicknew.pictures", "cdn.comick.pictures"}
IMAGE = r"/[a-z0-9-]+/[a-zA-Z0-9_./-]+\.(?:png|jpe?g|webp)"
JSON_HEADERS = {
    "Accept": "application/json, text/plain, */*",
    "Origin": "https://comick.live",
    "Referer": "https://comick.live/",
}


def _json(url, *, params=None, timeout=(5, 15), max_bytes=8_000_000):
    response = p.retry_temporary(
        p.fetch, url, params=params, timeout=timeout, max_bytes=max_bytes,
        referer="https://comick.live/", extra_headers=JSON_HEADERS)
    return json.loads(response.content.decode("utf-8", "replace"))


def _clean(text):
    return re.sub(r"\s+", " ", str(text or "")).strip()


def _work(url):
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.netloc != HOST:
        return ""
    match = re.fullmatch(WORK, parts.path)
    return match[1] if match else ""


def valid_image(url):
    parts = urlsplit(url)
    return (parts.scheme == "https" and parts.netloc in IMAGE_HOSTS
            and not parts.fragment and bool(re.fullmatch(IMAGE, parts.path)))


def search(query):
    rows = _json(f"{API}/v1.0/search", params={"q": query, "limit": 24})
    results = []
    seen = set()
    for row in rows if isinstance(rows, list) else []:
        slug = _clean(row.get("slug"))
        if not slug or slug in seen:
            continue
        seen.add(slug)
        title = _clean(row.get("title")) or slug.replace("-", " ").title()
        # 搜索结果里的 md_covers.b2key 不是公开封面路径；留空让封面补抓走作品页 OG，
        # 避免批量 404。真正读目录时作品页本身会给出 cdn1.../covers/xxx.webp。
        results.append(p.result(title, f"{BASE}/comic/{slug}", "comic", image="",
                                access="start"))
    return results[:20]


def directory(url, page=1):
    slug = _work(url)
    if not slug:
        raise p.SourceError("ComicK 作品地址无效")
    lang = "en"
    try:
        payload = _json(f"{BASE}/api/comics/{slug}/chapter-list", params={"lang": lang})
    except p.SourceError:
        # 有些作品只有日文/中文条目；用无 lang 的完整列表兜底。
        payload = _json(f"{BASE}/api/comics/{slug}/chapter-list")
    rows = payload.get("data") if isinstance(payload, dict) else []
    chapters = []
    for row in rows or []:
        hid = _clean(row.get("hid"))
        chap = _clean(row.get("chap"))
        row_lang = _clean(row.get("lang")) or lang
        if not hid or not chap:
            continue
        target = f"{BASE}/comic/{slug}/{hid}-chapter-{chap}-{row_lang}"
        label = f"第 {chap} 话"
        if row.get("title"):
            label += f" · {_clean(row['title'])}"
        chapters.append({"title": label, "url": target, "lang": row_lang})
    if not chapters:
        raise p.SourceError("ComicK 这个作品没有公开章节目录")
    return {"mode": "chapters", "title": slug.replace("-", " ").title(),
            "series_url": f"{BASE}/comic/{slug}", "chapters": chapters,
            "start": chapters[-1]["url"], "previous": "", "next": ""}


def read(url):
    parts = urlsplit(url)
    if not re.fullmatch(CHAPTER, parts.path):
        return directory(url)
    slug = parts.path.split("/")[2]
    tail = parts.path.rsplit("/", 1)[-1]
    payload = _json(f"{BASE}/api/comics/{slug}/{tail}")
    chapter = payload.get("chapter") if isinstance(payload, dict) else {}
    if not chapter:
        raise p.SourceError("ComicK 章节没有返回内容")
    pages = []
    for image in chapter.get("images") or []:
        target = _clean(image.get("url") if isinstance(image, dict) else image)
        if target and valid_image(target):
            pages.append(target)
    if not pages:
        raise p.SourceError("ComicK 这一话没有可读图页")
    list_rows = payload.get("chapterList") or []
    index = next((i for i, row in enumerate(list_rows) if row.get("hid") == chapter.get("hid")), -1)
    previous_url = next_url = ""
    if index >= 0:
        def target(row):
            return f"{BASE}/comic/{slug}/{row['hid']}-chapter-{row['chap']}-{row.get('lang') or 'en'}"
        if index + 1 < len(list_rows):
            previous_url = target(list_rows[index + 1])
        if index - 1 >= 0:
            next_url = target(list_rows[index - 1])
    comic = chapter.get("comic") or {}
    return {
        "mode": "image", "title": _clean(chapter.get("title")) or f"第 {chapter.get('chap')} 话",
        "series": _clean(comic.get("title")) or slug.replace("-", " ").title(),
        "series_url": f"{BASE}/comic/{slug}", "pages": pages,
        "previous": previous_url, "next": next_url, "url": url,
    }
