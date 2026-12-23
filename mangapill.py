"""MangaPill（mangapill.com）：英文漫画聚合，搜索/目录/阅读全走服务端 HTML。

页面结构：
- 搜索 /search?q=… → <a href="/manga/{id}/{slug}"><figure><img alt="标题">
- 作品 /manga/{id}/{slug} → #chapters 里一串 /chapters/{id}-{cid}/{slug}，默认新→旧
- 章节 /chapters/{id}-{cid}/{slug} → <img data-src="https://cdn.readdetectiveconan.com/file/mangap/…">
"""

import re
from urllib.parse import urlsplit

import providers as p

SOURCE = "mangapill"
HOST = "mangapill.com"
BASE = f"https://{HOST}"
WORK = r"/manga/(\d+)/([a-z0-9-]+)"
CHAPTER = r"/chapters/(\d+)-(\d+)/([a-z0-9-]+)"
IMAGE = r"/file/mangap/(?:\d+/)+(?:[0-9a-f-]{20,}/)?\d+\.(?:png|jpe?g|webp)"

WORK_RE = re.compile(r'<a[^>]+href="(/manga/(\d+)/([a-z0-9-]+))"[^>]*>(.{0,800}?)</a>', re.S)
CHAPTER_RE = re.compile(r'href="(/chapters/\d+-\d+/[a-z0-9-]+)"[^>]*title="\s*([^"]*?)\s*"', re.I)
IMAGE_RE = re.compile(r'<img[^>]+(?:data-src|src)="\s*(https://cdn\.readdetectiveconan\.com/file/mangap/[^"]+?\.(?:png|jpe?g|webp)[^"]*)"', re.I)
NUMBER_RE = re.compile(r"(\d+(?:\.\d+)?)")


def _clean_title(value, slug):
    title = re.sub(r"\s+", " ", (value or "")).strip()
    if not title:
        return slug.replace("-", " ").title()
    half = len(title) // 2
    first, second = title[:half].strip(), title[half:].strip()
    if first and first == second:
        return first
    # alt 常见「标题 标题」，两个词以上且前半是后半前缀时也收一下
    if second and first.lower().startswith(second.lower()) and len(first) > len(second):
        return first
    return title


def valid_image(url):
    parts = urlsplit(url)
    return (parts.scheme == "https" and parts.netloc == "cdn.readdetectiveconan.com"
            and not parts.fragment and bool(re.fullmatch(IMAGE, parts.path)))


def _work(url):
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.netloc != HOST:
        return "", ""
    match = re.fullmatch(WORK, parts.path)
    return (match.group(1), match.group(2)) if match else ("", "")


def search(query):
    response = p.retry_temporary(p.fetch, BASE + "/search", params={"q": query},
                                 timeout=(5, 15), max_bytes=4_000_000, referer=BASE + "/")
    html = response.content.decode("utf-8", "replace")
    results = {}
    for match in WORK_RE.finditer(html):
        href, mid, slug, inner = match.group(1), match.group(2), match.group(3), match.group(4)
        if "figure" not in inner and "img" not in inner:
            continue
        alt = re.search(r'alt="([^"]*)"', inner)
        cover = re.search(r'(?:data-src|src)="\s*(https?://[^"]+)"', inner)
        url = BASE + href
        title = _clean_title(alt.group(1) if alt else "", slug)
        results[url] = p.result(title, url, "comic", image=cover.group(1) if cover else "",
                                access="start")
    return list(results.values())[:20]


def _chapters(mid, slug):
    response = p.retry_temporary(p.fetch, f"{BASE}/manga/{mid}/{slug}",
                                 timeout=(5, 18), max_bytes=6_000_000, referer=BASE + "/")
    html = response.content.decode("utf-8", "replace")
    rows, seen = [], set()
    for match in CHAPTER_RE.finditer(html):
        url = BASE + match.group(1)
        label = match.group(2)
        number = NUMBER_RE.search(label) or NUMBER_RE.search(match.group(1).rsplit("/", 1)[-1])
        key = number.group(1) if number else match.group(1)
        if key in seen:
            continue
        seen.add(key)
        rows.append({"title": label or f"Chapter {key}", "number": key, "url": url,
                     "lang": "en", "locked": False})
    # 站点默认新→旧；按话号升序才能「下一话」连贯
    def order(row):
        try:
            return float(row["number"])
        except (TypeError, ValueError):
            return 0.0

    rows.sort(key=order)
    return rows


def directory(url):
    mid, slug = _work(url)
    if not mid:
        raise p.SourceError("MangaPill 作品地址无效")
    chapters = _chapters(mid, slug)
    if not chapters:
        raise p.SourceError("MangaPill 这部作品没有公开章节")
    title = _clean_title("", slug)
    try:
        response = p.retry_temporary(p.fetch, f"{BASE}/manga/{mid}/{slug}",
                                     timeout=(5, 12), max_bytes=4_000_000, referer=BASE + "/")
        found = re.search(r"<title[^>]*>(.{0,160}?)</title>", response.content.decode("utf-8", "replace"), re.S)
        if found:
            title = re.sub(r"\s*[-|]\s*Mangapill.*$", "", found.group(1)).strip() or title
    except p.SourceError:
        pass
    work = f"{BASE}/manga/{mid}/{slug}"
    return {"mode": "chapters", "title": title, "series": title, "series_url": work,
            "language": "en", "chapters": [row.copy() for row in chapters],
            "total_chapters": len(chapters), "directory_complete": True}


def read(url):
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.netloc != HOST:
        raise p.SourceError("MangaPill 链接格式无效")
    work_match = re.fullmatch(WORK, parts.path)
    if work_match:
        return directory(url)
    if not re.fullmatch(CHAPTER, parts.path):
        raise p.SourceError("MangaPill 章节地址无效")
    response = p.retry_temporary(p.fetch, url, timeout=(5, 20), max_bytes=6_000_000,
                                 referer=BASE + "/")
    html = response.content.decode("utf-8", "replace")
    pages, seen = [], set()
    for match in IMAGE_RE.finditer(html):
        image = match.group(1)
        if image in seen or not valid_image(image):
            continue
        seen.add(image)
        pages.append(image)
    if not pages:
        raise p.SourceError("MangaPill 这一话没有可读取的图页")

    head = re.search(r"<title[^>]*>(.{0,160}?)</title>", html, re.S)
    title = re.sub(r"\s*[-|]\s*Mangapill.*$", "", head.group(1)).strip() if head else ""
    series_slug = parts.path.rsplit("-chapter-", 1)[0].rsplit("/", 1)[-1]
    series = re.sub(r"-chapter-.*$", "", title, flags=re.I) or series_slug.replace("-", " ").title()

    chapters = []
    try:
        mid = re.match(r"/(\d+)-", parts.path).group(1)
        chapters = _chapters(mid, series_slug)
    except (p.SourceError, AttributeError):
        pass
    index = next((i for i, row in enumerate(chapters) if row["url"] == url), None)
    neighbour = {}
    if index is not None:
        neighbour = {"previous": chapters[index - 1]["url"] if index > 0 else "",
                     "next": chapters[index + 1]["url"] if index + 1 < len(chapters) else ""}
    return {"mode": "image", "title": title or series, "series": series,
            "series_url": f"{BASE}/manga/{parts.path.split('/')[2]}/{series_slug}",
            "language": "en", "scope": "chapter", "layout": "scroll", "pages": pages, **neighbour}
