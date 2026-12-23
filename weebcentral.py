"""Weeb Central（weebcentral.com）：英文站，搜索与正文图页都走 htmx 片段接口。"""

import re
from urllib.parse import urlsplit

import requests

import providers as p

SOURCE = "ws-weebcentral"
HOST = "weebcentral.com"
BASE = f"https://{HOST}"
WORK = r"/series/[A-Z0-9]{20,32}/[A-Za-z0-9][A-Za-z0-9._-]*"
CHAPTER = r"/chapters/[A-Z0-9]{20,32}"
IMAGE_HOSTS = {"scans-hot.planeptune.us", "scans.lastation.us", "temp.compsci88.com",
               "hot.planeptune.us", "cdn.weebcentral.com", "official.lowee.us"}
IMAGE = re.compile(r"/(?:manga|cover)/[^?#]+\.[a-z0-9]{2,5}", re.I)
PAGE_ALT = re.compile(r"Page\s+(\d+)", re.I)


def _fast_page(url, *, params=None, referer="", headers=None, timeout=(4, 12)):
    """Weeb Central 在国内直连很快；p.fetch 的代理/DoH 回退会把单页拖到 60 秒。
    先走一次纯直连，失败再交给统一 fetch 保留代理/DoH 兜底。"""
    try:
        request_headers = {"User-Agent": p.USER_AGENT}
        if referer:
            request_headers["Referer"] = referer
        if headers:
            request_headers.update(headers)
        response = requests.get(url, params=params, headers=request_headers,
                                timeout=timeout, allow_redirects=True)
        if response.status_code == 200 and len(response.content) >= 300:
            text = p.decode_html(response.content, response.headers)
            return p.html.fromstring(text)
    except (requests.RequestException, ValueError, p.etree.ParserError):
        pass
    return p.page(url, params=params, referer=referer,
                  extra_headers=headers, timeout=(6, 25), max_bytes=8_000_000)


def work_url(url):
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.netloc != HOST or parts.query or parts.fragment:
        return ""
    return url if re.fullmatch(WORK, parts.path) else ""


def valid_image(url):
    parts = urlsplit(url)
    return (parts.scheme == "https" and parts.netloc in IMAGE_HOSTS
            and not parts.fragment and bool(IMAGE.fullmatch(parts.path)))


def search(query):
    tree = _fast_page(BASE + "/search/data",
                  params={"text": query, "display_mode": "Full Display"},
                  referer=BASE + "/search")
    results = {}
    for anchor in tree.xpath('//a[@href]'):
        url = p.absolute(BASE, anchor.get("href"))
        if work_url(url) != url:
            continue
        title = p.value(anchor, ".//img/@alt") or p.value(anchor, "normalize-space(.)")
        title = re.sub(r"\s+cover$", "", title.strip(), flags=re.I)
        if title:
            results.setdefault(url, p.result(title, url, "comic", image=p.cover(anchor, BASE), access="start"))
    return list(results.values())[:24]


def chapter_rows(tree, work):
    rows = {}
    for anchor in tree.xpath('//a[@href]'):
        url = p.absolute(work, anchor.get("href"))
        parts = urlsplit(url)
        if parts.scheme != "https" or parts.netloc != HOST or not re.fullmatch(CHAPTER, parts.path):
            continue
        label = " ".join((anchor.text_content() or "").split())
        label = re.sub(r"\s*Last Read\s+\S+$", "", label).strip()
        number = re.search(r"(\d+(?:\.\d+)?)", label)
        rows[url] = {"title": label or "Chapter", "number": number[1] if number else "",
                     "url": url, "lang": "en"}
    return rows


def directory(url, page=1):
    work = work_url(url)
    if not work or page != 1:
        raise p.SourceError("Weeb Central 目录地址或页码无效")
    tree = _fast_page(work)
    series_id = urlsplit(work).path.split("/")[2]
    rows = {}
    try:  # 完整目录是独立片段，只有带上 htmx 头才返回章节链接
        full = _fast_page(f"{BASE}/series/{series_id}/full-chapter-list",
                      referer=work, headers={"HX-Request": "true"})
        rows = chapter_rows(full, work)
    except p.SourceError:
        rows = {}
    if not rows:
        rows = chapter_rows(tree, work)
    if not rows:
        raise p.SourceError("Weeb Central 未公开返回章节目录")
    title = p.value(tree, "//h1//text()") or p.value(tree, "//title/text()")
    title = re.sub(r"\s*\|\s*Weeb Central.*$", "", title).strip()
    chapters = list(rows.values())[::-1]
    return {"mode": "chapters", "title": title, "series": title, "series_url": work,
            "language": "en", "chapters": chapters,
            "total_chapters": len(chapters), "directory_complete": True}


def read(url):
    work = ""
    tree = _fast_page(url, referer=BASE + "/")
    for anchor in tree.xpath('//a[@href]'):
        candidate = p.absolute(url, anchor.get("href"))
        if work_url(candidate) == candidate:
            work = candidate
            break
    chapter_id = re.fullmatch(CHAPTER, urlsplit(url).path)
    if not chapter_id:
        raise p.SourceError("Weeb Central 章节地址无效")

    pages, seen = [], set()
    for index in range(1, 13):
        try:
            fragment = _fast_page(f"{BASE}{chapter_id[0]}/images",
                              params={"is_prev": "False", "reading_style": "long_strip",
                                      "current_page": index},
                              referer=url)
        except p.SourceError:
            break
        fresh = [image for image in fragment.xpath("//img/@src")
                 if valid_image(p.absolute(BASE, image)) and image not in seen]
        for image in fresh:
            seen.add(image)
            pages.append(image)
        expected = max((int(value) for value in fragment.xpath("//img/@alt") for value in PAGE_ALT.findall(value)),
                       default=0)
        if expected and len(pages) >= expected:
            break
        if not fresh:
            break
    if not pages:
        raise p.SourceError("Weeb Central 未公开返回正文图页")

    title = re.sub(r"\s*\|\s*Weeb Central.*$", "", p.value(tree, "//title/text()")).strip()
    series = re.sub(r"^Chapter\s+\S+\s*\|\s*", "", title).strip() or title
    return {"mode": "image", "title": title, "series": series, "series_url": work,
            "language": "en", "scope": "chapter", "layout": "scroll", "pages": pages,
            "previous": "", "next": ""}
