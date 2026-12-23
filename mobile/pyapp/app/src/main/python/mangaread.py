"""MangaRead（mangaread.org）：WordPress + Madara 主题的英文漫画站。

搜索/目录复用 wpsites 的通用 WordPress 抓取；正文只认 Madara 的
/wp-content/uploads/WP-manga/data/… 路径，避免把站标和广告图当正文。
"""

import re
from urllib.parse import urlsplit

import providers as p
import wpsites

SOURCE = "mangaread"
HOST = "www.mangaread.org"
BASE = f"https://{HOST}"
HOME = BASE
WORK = r"/manga/([a-z0-9-]+)/?"
CHAPTER = r"/manga/([a-z0-9-]+)/(chapter-[a-z0-9-]+)/?"
IMAGE = r"/wp-content/uploads/WP-manga/data/[^?#]+\.(?:jpe?g|png|webp|gif)"

TITLE_RE = re.compile(r"<title[^>]*>(.{0,200}?)</title>", re.S)
IMAGE_RE = re.compile(r'<img[^>]+(?:data-src|src)="\s*(https://www\.mangaread\.org'
                      r'/wp-content/uploads/WP-manga/data/[^"]+?\.(?:jpe?g|png|webp|gif)[^"]*)"', re.I)


def valid_image(url):
    parts = urlsplit(url)
    return (parts.scheme == "https" and parts.netloc == HOST and not parts.fragment
            and bool(re.fullmatch(IMAGE, parts.path)))


def _title(html, fallback):
    found = TITLE_RE.search(html or "")
    if not found:
        return fallback
    return re.sub(r"\s*[-|]\s*MangaRead.*$", "", found.group(1)).strip() or fallback


def search(query):
    return wpsites.search(query, HOME)


def directory(url):
    parts = urlsplit(url)
    match = re.fullmatch(WORK, parts.path)
    if parts.netloc != HOST or not match:
        raise p.SourceError("MangaRead 作品地址无效")
    slug = match.group(1)
    data = wpsites.directory(f"{BASE}/manga/{slug}/", HOME)
    chapters = data.get("chapters") or []
    if not chapters:
        raise p.SourceError("MangaRead 这部作品没有公开章节")
    try:
        html = wpsites.fetch_html(f"{BASE}/manga/{slug}/", HOME)
        title = _title(html, slug.replace("-", " ").title())
    except p.SourceError:
        title = slug.replace("-", " ").title()
    for row in chapters:
        row.setdefault("lang", "en")
        row.setdefault("locked", False)
        row.setdefault("number", (re.search(r"(\d+(?:\.\d+)?)", row["url"].rsplit("/", 2)[-2]) or [None, ""])[1]
                       if row["url"].endswith("/") else "")
    return {"mode": "chapters", "title": title, "series": title,
            "series_url": f"{BASE}/manga/{slug}/", "language": "en",
            "chapters": chapters, "total_chapters": len(chapters), "directory_complete": True}


def read(url):
    parts = urlsplit(url)
    if parts.netloc != HOST:
        raise p.SourceError("MangaRead 链接格式无效")
    if re.fullmatch(WORK, parts.path):
        return directory(url)
    match = re.fullmatch(CHAPTER, parts.path)
    if not match:
        raise p.SourceError("MangaRead 章节地址无效")
    html = wpsites.fetch_html(url, HOME)
    pages, seen = [], set()
    for found in IMAGE_RE.finditer(html):
        image = found.group(1)
        if image in seen or not valid_image(image):
            continue
        seen.add(image)
        pages.append(image)
    if not pages:
        raise p.SourceError("MangaRead 这一话没有公开图页")
    slug, chapter = match.group(1), match.group(2)
    number = re.search(r"(\d+(?:\.\d+)?)", chapter)
    title = _title(html, f"{slug.replace('-', ' ').title()} {chapter.replace('-', ' ')}")
    previous = next_url = ""
    if number:
        value = number.group(1)
        if "." in value:
            previous = f"{BASE}/manga/{slug}/chapter-{value.split('.')[0]}-{value.split('.')[1]}/"
        elif int(value) > 1:
            previous = f"{BASE}/manga/{slug}/chapter-{int(value) - 1}/"
        next_url = f"{BASE}/manga/{slug}/chapter-{int(value) + 1}/"
    return {"mode": "image", "title": title, "series": title.rsplit(" Chapter", 1)[0],
            "series_url": f"{BASE}/manga/{slug}/", "language": "en", "scope": "chapter",
            "layout": "scroll", "pages": pages, "previous": previous, "next": next_url}
