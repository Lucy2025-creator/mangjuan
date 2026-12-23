"""MangaTaro's anonymous chapter list and comic reader."""

import json
import os
import re
import time
from functools import lru_cache
from html import unescape
from threading import BoundedSemaphore
from urllib.parse import parse_qs, urlsplit

import providers as p

SOURCE = "ws-mangataro"
HOST = "mangataro.org"
BASE = f"https://{HOST}"
WORK = r"/manga/[a-z0-9][a-z0-9-]*"
CHAPTER = r"/read/([a-z0-9][a-z0-9-]*)/ch[0-9a-z.-]+-([1-9]\d*)"
IMAGE = r"/storage/chapters/[a-f0-9]{32}/[a-zA-Z0-9][a-zA-Z0-9._-]*\.(?:jpe?g|png|webp|gif|avif)"
DIRECTORY_SLOTS = BoundedSemaphore(2)
DIRECTORY_BATCH = 500


def work_url(url):
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.netloc != HOST or parts.query or parts.fragment:
        return ""
    if re.fullmatch(WORK, parts.path):
        return url
    match = re.fullmatch(CHAPTER, parts.path)
    return f"{BASE}/manga/{match[1]}" if match else ""


def valid_image(url):
    parts = urlsplit(url)
    return (parts.scheme == "https" and parts.netloc in {HOST, "mangataro.yachts"}
            and not parts.query and not parts.fragment and bool(re.fullmatch(IMAGE, parts.path)))


def search(query):
    tree = p.page(BASE + "/", params={"s": query}, timeout=(4, 9), redirects=False)
    results = {}
    for anchor in tree.xpath('//a[@href and .//img[@alt]]'):
        url = p.absolute(BASE, anchor.get("href"))
        title = p.value(anchor, ".//img/@alt")
        if title and work_url(url) == url:
            results[url] = p.result(title, url, "comic", image=p.cover(anchor, BASE), access="start")
    return list(results.values())[:20]


def directory_response(response, offset):
    data = response.json()
    if not response.ok or not isinstance(data, dict) or data.get("success") is not True:
        raise p.SourceError("MangaTaro 未公开返回章节目录")
    total = data.get("total")
    rows = data.get("chapters")
    if (type(total) is not int or not 0 < total <= 30_000 or data.get("offset") != offset
            or not isinstance(rows, list) or len(rows) != min(DIRECTORY_BATCH, total - offset)
            or not all(isinstance(row, dict) for row in rows)
            or data.get("has_more") is not (offset + len(rows) < total)):
        raise p.SourceError("MangaTaro 目录页数或分页记录不一致")
    return total, rows


@lru_cache(maxsize=32)
def series_contents(work, _cache_window):
    try:
        from playwright.sync_api import Error as BrowserError, sync_playwright
    except ImportError as exc:
        raise p.SourceError("MangaTaro 目录需要浏览器组件，请运行漫卷启动脚本安装依赖") from exc

    def allow_source(route):
        parts = urlsplit(route.request.url)
        if (parts.scheme == "https" and parts.netloc == HOST
                and route.request.resource_type in {"document", "script", "fetch", "xhr"}):
            route.continue_()
        else:
            route.abort()

    options = {"channel": "msedge"} if os.name == "nt" else {}
    try:
        with DIRECTORY_SLOTS, sync_playwright() as driver:
            browser = driver.chromium.launch(**options)
            tab = browser.new_page(service_workers="block")
            tab.route("**/*", allow_source)
            response = tab.goto(work, wait_until="domcontentloaded", timeout=12_000)
            if response is None or not response.ok or tab.url != work:
                raise p.SourceError("MangaTaro 未打开公开作品页")
            title = (tab.locator("h1").first.text_content(timeout=3000) or "").strip()
            start = tab.locator("#start-reading-btn")
            expected = re.search(r"\(([0-9,]+)\)", start.text_content(timeout=3000) or "")
            first = start.get_attribute("href", timeout=3000)
            welcome = tab.locator("#close-welcome-modal")
            if welcome.is_visible():
                welcome.click(timeout=3000)
            chapter_list = tab.locator("#tab-chapters .chapter-list")
            manga_id = chapter_list.get_attribute("data-manga-id", timeout=3000)

            def is_directory(response):
                parts = urlsplit(response.url)
                return (parts.scheme == "https" and parts.netloc == HOST and parts.path == "/auth/manga-chapters"
                        and parse_qs(parts.query).get("manga_id") == [manga_id])

            with tab.expect_response(is_directory, timeout=10_000) as pending:
                tab.locator('[data-tab-target="#tab-chapters"]').click(timeout=4000)
            total, rows = directory_response(pending.value, 0)
            while len(rows) < total:
                tab.wait_for_function("""length =>
                    document.querySelectorAll('#tab-chapters .chapter-list a[data-chapter-id]').length === length
                    """, arg=len(rows), timeout=4000)
                with tab.expect_response(is_directory, timeout=8000) as pending:
                    chapter_list.evaluate("element => { element.scrollTop = element.scrollHeight; }")
                current_total, batch = directory_response(pending.value, len(rows))
                if current_total != total:
                    raise p.SourceError("MangaTaro 正在更新目录，请稍后重试")
                rows.extend(batch)
            browser.close()
    except (BrowserError, ValueError) as exc:
        raise p.SourceError("MangaTaro 公开目录加载失败") from exc

    chapters = {}
    for row in reversed(rows):
        url = row.get("url", "")
        number = str(row.get("chapter", ""))
        match = re.fullmatch(CHAPTER, urlsplit(url).path) if isinstance(url, str) else None
        if not match or work_url(url) != work or str(row.get("id")) != match[2] or url in chapters or not number:
            raise p.SourceError("MangaTaro 目录返回异常章节链接或话号")
        label = f"Chapter {number}"
        subtitle = unescape(row.get("title") or "").strip()
        if subtitle:
            label += f" - {subtitle}"
        chapters[url] = {"title": label, "number": number, "url": url, "lang": row.get("language") or "en"}

    complete = bool(expected and int(expected[1].replace(",", "")) == total and first == next(iter(chapters)))
    return title, tuple(chapters.values()), complete


def directory(url, page=1):
    work = work_url(url)
    if not work or page != 1:
        raise p.SourceError("MangaTaro 目录地址或页码无效")
    title, chapters, complete = series_contents(work, int(time.time() // 300))
    return {"mode": "chapters", "title": title, "series": title, "series_url": work,
            "language": "en", "chapters": [row.copy() for row in chapters],
            "total_chapters": len(chapters), "directory_complete": complete}


def read(url):
    work = work_url(url)
    if not work:
        raise p.SourceError("MangaTaro 链接格式无效")
    if url == work:
        return directory(work)

    tree = p.retry_temporary(p.page, url, timeout=(4, 10), redirects=False, referer=work)
    issue = None
    for payload in tree.xpath('//script[@type="application/ld+json"]/text()'):
        try:
            graph = json.loads(payload).get("@graph", [])
        except (AttributeError, ValueError):
            continue
        issue = next((row for row in graph if row.get("@type") == "ComicIssue" and row.get("url") == url), None)
        if issue:
            break
    series = issue.get("isPartOf", {}) if issue else {}
    chapter_id = p.value(tree, "//body/@data-chapter-id")
    if series.get("url") != work or chapter_id != re.fullmatch(CHAPTER, urlsplit(url).path)[2]:
        raise p.SourceError("MangaTaro 作品或章节编号与阅读地址不一致")

    data = p.retry_temporary(p.api, BASE + "/auth/chapter-content", params={"chapter_id": chapter_id},
                             timeout=(4, 10), max_bytes=500_000, redirects=False, referer=url)
    pages = data.get("images") if isinstance(data, dict) and data.get("success") is True else None
    if (not isinstance(pages, list) or not pages
            or not all(isinstance(image, str) and valid_image(image) for image in pages)
            or len(set(pages)) != len(pages)):
        raise p.SourceError("MangaTaro 未公开返回完整的正文图页")

    def adjacent(label):
        target = p.absolute(url, p.value(tree, f'//a[@title="{label}"]/@href'))
        return target if target not in {url, work} and work_url(target) == work else ""

    series_name = series.get("name", "")
    title = p.value(tree, '//*[@id="reader-media"]/@data-chapter-title').removeprefix(series_name).strip()
    return {"mode": "image", "title": title, "series": series_name, "series_url": work,
            "language": (issue.get("inLanguage") or "en").replace("_", "-").split("-", 1)[0],
            "scope": "chapter", "layout": "scroll", "pages": pages,
            "previous": adjacent("Previous Chapter"), "next": adjacent("Next Chapter")}
