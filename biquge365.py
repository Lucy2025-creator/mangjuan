# -*- coding: utf-8 -*-
"""笔趣阁365（biquge365.net）：中文网文/轻小说免费阅读站。

- 搜索 POST /s.php（type=articlename&s=书名）
- 作品 /book/{id}/ → 全量目录 /newbook/{id}/（一次返回全部章节）
- 章节 /chapter/{id}/{chapter}.html → #txt 正文
"""
import re
from urllib.parse import urlsplit

from lxml import html

import providers as p

SOURCE = "biquge365"
HOST = "www.biquge365.net"
BASE = f"https://{HOST}"
WORK = r"/book/(\d+)/?"
CHAPTER = r"/chapter/(\d+)/(\d+)\.html"
CATALOG = BASE + "/newbook/{}/"
JUNK = re.compile(r"一秒记住|笔趣阁|biquge365|手机版阅读网址|请记住本站|更新快|无弹窗|章节报错")


def _work_id(url):
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.netloc != HOST:
        return ""
    match = re.fullmatch(WORK, parts.path)
    return match.group(1) if match else ""


def _chapter(url):
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.netloc != HOST:
        return None
    return re.fullmatch(CHAPTER, parts.path)


def _clean(text):
    return re.sub(r"\s+", " ", (text or "").replace("\u00a0", " ")).strip()


def search(query):
    response = p.retry_temporary(p.fetch, BASE + "/s.php",
                                 data={"type": "articlename", "s": query, "submit": ""},
                                 timeout=(5, 20), max_bytes=3_000_000, referer=BASE + "/")
    tree = html.fromstring(response.content)
    rows, seen = [], set()
    for item in tree.xpath('//ul[contains(@class,"search")]/li[not(contains(@class,"fen"))]'):
        link = item.xpath('.//span[contains(@class,"name")]/a[@href]')
        if not link:
            continue
        anchor = link[0]
        url = BASE + anchor.get("href", "")
        title = _clean(anchor.text_content())
        if not title or url in seen:
            continue
        seen.add(url)
        if re.search(r"全文免费阅读|最新章节免费阅读|无弹窗", title):
            continue
        author = _clean("".join(item.xpath('.//span[contains(@class,"zuo")]//text()')))
        rows.append(p.result(title, url, "novel", author=author, access="start"))
    return rows[:20]


def directory(url):
    book = _work_id(url)
    if not book:
        raise p.SourceError("笔趣阁365 作品地址无效")
    response = p.retry_temporary(p.fetch, CATALOG.format(book), timeout=(5, 25),
                                 max_bytes=6_000_000, referer=f"{BASE}/book/{book}/")
    tree = html.fromstring(response.content)
    rows = []
    for anchor in tree.xpath(f'//a[starts-with(@href,"/chapter/{book}/")]'):
        href = anchor.get("href", "")
        title = _clean(anchor.text_content())
        if not re.fullmatch(rf"/chapter/{book}/\d+\.html", href) or not title:
            continue
        if title in {"开始阅读", "最新章节目录"}:
            continue
        rows.append((href, title))
    if not rows:
        raise p.SourceError("笔趣阁365 这部作品没有公开章节")
    # 目录页开头会重复最新几章，保留最后一次出现以恢复从序章到最新的顺序
    unique, seen = [], set()
    for href, title in reversed(rows):
        if href in seen:
            continue
        seen.add(href)
        unique.append((href, title))
    unique.reverse()
    chapters = [{"title": title, "url": BASE + href, "lang": "zh", "locked": False}
                for href, title in unique]
    title = p.value(tree, '//meta[@property="og:novel:book_name"]/@content') or p.value(tree, "//h1")
    author = p.value(tree, '//meta[@property="og:novel:author"]/@content')
    cover = p.value(tree, '//meta[@property="og:image"]/@content')
    return {"mode": "chapters", "title": _clean(title) or f"笔趣阁365 · {book}",
            "series": _clean(title), "series_url": f"{BASE}/book/{book}/",
            "author": _clean(author), "image": cover, "language": "zh",
            "chapters": chapters, "total_chapters": len(chapters), "directory_complete": True}


def _catalog_order(book):
    return directory(f"{BASE}/book/{book}/")


def read(url):
    match = _chapter(url)
    if not match:
        raise p.SourceError("笔趣阁365 章节地址无效")
    book, number = match.group(1), match.group(2)
    response = p.retry_temporary(p.fetch, url, timeout=(5, 20), max_bytes=5_000_000,
                                 referer=f"{BASE}/book/{book}/")
    tree = html.fromstring(response.content)
    body = tree.xpath('//div[@id="txt"]')
    if not body:
        raise p.SourceError("笔趣阁365 这一章没有公开正文")
    for node in body:
        for discard in node.xpath(".//script | .//style"):
            discard.drop_tree()
    lines = []
    for line in body[0].text_content().splitlines():
        line = _clean(line)
        if line and not JUNK.search(line):
            lines.append(line)
    text = "\n".join(lines)
    if len(text) < 120:
        raise p.SourceError("笔趣阁365 这一章正文为空")
    heading = _clean(p.value(tree, "//h1")) or f"第 {number} 章"
    series = _clean(p.value(tree, '//meta[@property="og:novel:book_name"]/@content'))
    author = _clean(p.value(tree, '//meta[@property="og:novel:author"]/@content'))
    cover = p.value(tree, '//meta[@property="og:image"]/@content')
    if not series:
        series = re.split(r"[_—-]", _clean(p.value(tree, "//title")), 1)[0]
    previous = p.value(tree, '//div[@id="fanye"]//a[contains(normalize-space(.),"上一章")]/@href')
    nxt = p.value(tree, '//div[@id="fanye"]//a[contains(normalize-space(.),"下一章")]/@href')
    return {"mode": "text", "title": heading, "series": series or heading,
            "series_url": f"{BASE}/book/{book}/", "author": author, "image": cover,
            "language": "zh", "scope": "novel-chapter", "text": text,
            "previous": p.absolute(url, previous) if previous else "",
            "next": p.absolute(url, nxt) if nxt else ""}
