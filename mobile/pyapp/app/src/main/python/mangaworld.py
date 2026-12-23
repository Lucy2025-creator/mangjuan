import re
import time
from functools import lru_cache
from urllib.parse import urlsplit

import providers as p


SOURCE = "ws-mangaworld"
HOST = "www.mangaworld.me"
BASE = f"https://{HOST}"
WORK = r"/manga/[1-9]\d*/[a-zA-Z0-9][a-zA-Z0-9%-]*"
CHAPTER = rf"({WORK})/read/([a-f0-9]{{24}})"
IMAGE = (r"/chapters/(?:[a-zA-Z0-9_%.-]+/)*[a-zA-Z0-9_%.-]+-([a-f0-9]{24})"
         r"/[a-zA-Z0-9_%.-]+\.(?:jpe?g|png|webp|gif|avif)")


def work_url(url):
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.netloc != HOST or parts.query or parts.fragment:
        return ""
    if re.fullmatch(WORK, parts.path):
        return url
    match = re.fullmatch(CHAPTER, parts.path)
    return BASE + match[1] if match else ""


def image_url(url, chapter_id=None):
    parts = urlsplit(url)
    if (parts.scheme != "https" or parts.netloc != "cdn.mangaworld.me" or parts.query
            or parts.fragment or len(url) > 4096):
        return False
    match = re.fullmatch(IMAGE, parts.path, re.IGNORECASE)
    return bool(match and (chapter_id is None or match[1] == chapter_id))


def search(query):
    tree = p.page(BASE + "/archive", params={"keyword": query}, timeout=(5, 12), redirects=False)
    rows = {}
    for link in tree.xpath('//main//a[@class="card-cover" and @title and @href]'):
        url = p.absolute(BASE, link.get("href"))
        title = p.value(link, "@title")
        if title and work_url(url) == url:
            rows[url] = p.result(title, url, "comic", image=p.cover(link, BASE), access="start")
    return list(rows.values())


def chapter_link(work, address):
    url = p.absolute(work, address)
    return url if url != work and work_url(url) == work else ""


@lru_cache(maxsize=40)
def series_contents(work, _cache_window):
    tree = p.retry_temporary(p.page, work, timeout=(5, 16), redirects=False)
    title = p.value(tree, '//h1[contains(@class,"manga-title")]')
    chapters = {}
    for link in tree.xpath('//a[@class="ch" and @href]'):
        url = chapter_link(work, link.get("href"))
        label = p.value(link, './span[@class="ch-label"]')
        if url and label:
            chapter = {"title": label, "url": url, "lang": "it"}
            number = re.fullmatch(r"Capitolo\s+(\d+(?:[.,]\d+)?)", label)
            if number:
                chapter["number"] = number[1]
            chapters[url] = chapter
    if not title or not chapters:
        raise p.SourceError("MangaWorld 未提供可识别的作品目录")
    first = chapter_link(work, p.value(tree, '//a[normalize-space(.)="Primo capitolo"]/@href'))
    last = chapter_link(work, p.value(tree, '//a[normalize-space(.)="Ultimo capitolo"]/@href'))
    complete = first == next(reversed(chapters)) and last == next(iter(chapters))
    return title, tuple(reversed(chapters.values())), complete


def directory(url, page=1):
    work = work_url(url)
    if not work or page != 1:
        raise p.SourceError("目录地址或页码无效")
    title, chapters, complete = series_contents(work, int(time.time() // 300))
    return {"mode": "chapters", "title": title, "series_url": work, "language": "it",
            "chapters": [chapter.copy() for chapter in chapters], "directory_complete": complete}


def read(url):
    work = work_url(url)
    if not work:
        raise p.SourceError("MangaWorld 链接格式无效")
    if url == work:
        return directory(work)

    tree = p.retry_temporary(p.page, url, timeout=(5, 16), redirects=False, referer=work)
    chapter_id = url.rsplit("/", 1)[-1]
    pages = [p.absolute(url, node.get("src")) for node in tree.xpath('//img[@data-reader-image]')]
    if not pages or len(set(pages)) != len(pages) or not all(image_url(page, chapter_id) for page in pages):
        raise p.SourceError("MangaWorld 未返回完整的正文图页")

    breadcrumb = {p.absolute(url, link.get("href")): p.value(link, ".")
                  for link in tree.xpath('//nav[@class="breadcrumb"]//a[@href]')}
    previous = p.value(tree, '//a[@class="reader-end-btn"]/@href')
    next_url = p.value(tree, '//a[@class="reader-end-btn is-next"]/@href')
    return {"mode": "image", "title": breadcrumb.get(url) or p.value(tree, "//h1"),
            "series": breadcrumb.get(work, ""), "series_url": work, "language": "it", "direction": "rtl",
            "pages": pages, "previous": chapter_link(work, previous), "next": chapter_link(work, next_url)}
