# -*- coding: utf-8 -*-
"""无忧书城（51shucheng.net）：中文网络小说免费阅读站。

- 搜索 GET /search?q=
- 作品 /{分类}/{slug}，目录同页（全部章节）
- 章节 /{分类}/{slug}/{id}.html → #neirong 正文
"""
import re
from urllib.parse import urlsplit

from lxml import html

import providers as p

SOURCE = "wysc"
HOST = "www.51shucheng.net"
BASE = f"https://{HOST}"
WORK = r"/([a-z]{2,12})/([a-z0-9_-]+)/?"
CHAPTER = r"/([a-z]{2,12})/([a-z0-9_-]+)/(\d+)\.html"
JUNK = re.compile(r"无忧书城|51shucheng|请记住本站|手机版阅读|本章未完|点击下一页")


def _clean(text):
    return re.sub(r"\s+", " ", (text or "").replace("\u00a0", " ")).strip()


def _work(url):
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.netloc != HOST:
        return None
    return re.fullmatch(WORK, parts.path)


def _chapter(url):
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.netloc != HOST:
        return None
    return re.fullmatch(CHAPTER, parts.path)


def search(query):
    response = p.retry_temporary(p.fetch, BASE + "/search", params={"q": query},
                                 timeout=(5, 20), max_bytes=3_000_000, referer=BASE + "/")
    tree = html.fromstring(response.content.decode("utf-8", "replace"))
    rows, seen = [], set()
    for article in tree.xpath('//article[contains(@class,"search-book")]'):
        link = article.xpath('.//h3/a[@href]')
        if not link:
            continue
        url = link[0].get("href", "").split("#", 1)[0]
        if not _work(url) or url in seen:
            continue
        seen.add(url)
        title = _clean(link[0].text_content())
        author = _clean("".join(article.xpath('.//*[contains(@class,"search-book-author")]//text()')))
        author = re.sub(r"^作者[:：]\s*", "", author)
        rows.append(p.result(title, url, "novel", author=author, access="start"))
    return rows[:20]


def directory(url):
    match = _work(url)
    if not match:
        raise p.SourceError("无忧书城 作品地址无效")
    category, slug = match.groups()
    base = f"{BASE}/{category}/{slug}"
    response = p.retry_temporary(p.fetch, base, timeout=(5, 20), max_bytes=5_000_000,
                                 referer=BASE + "/")
    tree = html.fromstring(response.content.decode("utf-8", "replace"))
    pattern = re.compile(rf"/{re.escape(category)}/{re.escape(slug)}/\d+\.html")
    chapters, seen = [], set()
    for anchor in tree.xpath('//a[@href]'):
        href = anchor.get("href", "").split("#", 1)[0]
        path = urlsplit(href).path if href.startswith("http") else href
        if not pattern.fullmatch(path) or path in seen:
            continue
        title = _clean(anchor.get("title") or anchor.text_content())
        if not title:
            continue
        seen.add(path)
        chapters.append({"title": title, "url": BASE + path, "lang": "zh", "locked": False})
    if not chapters:
        raise p.SourceError("无忧书城 这部作品没有公开章节")
    title = _clean(p.value(tree, "//h1")) or slug
    author = _clean(p.value(tree, '//*[contains(@class,"info")]//a[contains(@href,"/zuojia/") or contains(@href,"/author/")]'))
    image = p.value(tree, '//meta[@property="og:image"]/@content')
    return {"mode": "chapters", "title": title, "series": title, "series_url": base,
            "author": author, "image": image, "language": "zh",
            "chapters": chapters, "total_chapters": len(chapters), "directory_complete": True}


def read(url):
    match = _chapter(url)
    if not match:
        raise p.SourceError("无忧书城 章节地址无效")
    category, slug, number = match.groups()
    response = p.retry_temporary(p.fetch, url, timeout=(5, 20), max_bytes=5_000_000,
                                 referer=f"{BASE}/{category}/{slug}")
    tree = html.fromstring(response.content.decode("utf-8", "replace"))
    body = tree.xpath('//div[@id="neirong"]')
    if not body:
        raise p.SourceError("无忧书城 这一章没有公开正文")
    for discard in body[0].xpath(".//script | .//style | .//ins"):
        discard.drop_tree()
    text = "\n".join(line for line in (_clean(line) for line in body[0].text_content().splitlines())
                     if line and not JUNK.search(line))
    if len(text) < 120:
        raise p.SourceError("无忧书城 这一章正文为空")
    heading = _clean(p.value(tree, "//h1[contains(@class,'chapter-title')]")) or f"第 {number} 章"
    series = _clean(p.value(tree, "//*[contains(@class,'chapter-book-name')]//a"))
    previous = p.value(tree, '//a[contains(normalize-space(.),"上一章")]/@href')
    nxt = p.value(tree, '//a[contains(normalize-space(.),"下一章")]/@href')
    return {"mode": "text", "title": heading, "series": series or heading,
            "series_url": f"{BASE}/{category}/{slug}", "language": "zh",
            "scope": "novel-chapter", "text": text,
            "previous": p.absolute(url, previous) if previous else "",
            "next": p.absolute(url, nxt) if nxt else ""}
