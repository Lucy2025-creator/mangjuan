import asyncio
import json
import os
import re
import time
from functools import lru_cache
from threading import BoundedSemaphore
from urllib.parse import parse_qs, urljoin, urlsplit

import providers as p
import webview_bridge


HOST = "globalcomix.com"
BASE = f"https://{HOST}"
SOURCE = "globalcomix"
WORK = r"/c/([a-z0-9][a-z0-9-]{0,179})/?"
CHAPTER = r"/c/([a-z0-9][a-z0-9-]{0,179})/chapters/([a-z]{2,3}(?:-[a-z]{2,4})?)/([1-9]\d{0,7})/?"
READER = r"/read/([a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12})/1"
CDN = "reader-cdn.globalcomix.com"
VIEWER_HOSTS = {HOST, CDN, "api.globalcomix.com", "assets.globalcomix.com",
                "globalcomix-frontend.nyc3.cdn.digitaloceanspaces.com"}
IMAGE = r"/r/[A-Za-z0-9_-]{1,180}/p/([1-9]\d{0,3})/(?:desktop|mobile)\.webp"
STATE = re.compile(r"\bwindow\.__INITIAL_STATE__\s*=\s*")
SLOTS = BoundedSemaphore(2)
MAX_PAGES = 500
MAX_IMAGE = 18 * 1024 * 1024
PREFETCH_LIMIT = 56 * 1024 * 1024
PREFETCH_SECONDS = 12


def match_url(url, pattern):
    parts = urlsplit(url)
    if parts.scheme == "https" and parts.netloc == HOST and not (parts.query or parts.fragment):
        return re.fullmatch(pattern, parts.path)


def image_url(url):
    parts = urlsplit(url)
    return (parts.scheme == "https" and parts.netloc == CDN and not (parts.query or parts.fragment)
            and bool(re.fullmatch(IMAGE, parts.path)))


def initial_state(tree):
    for script in tree.xpath('//script[contains(text(), "window.__INITIAL_STATE__")]/text()'):
        marker = STATE.search(script)
        if marker:
            try:
                state, _ = json.JSONDecoder().raw_decode(script[marker.end():])
                return state["queries"]
            except (KeyError, TypeError, ValueError) as exc:
                raise p.SourceError("GlobalComix 的目录状态无法解析") from exc
    raise p.SourceError("GlobalComix 没有返回目录状态")


def query_payload(queries, key):
    for query in queries:
        if query.get("queryKey") == key:
            payload = query.get("state", {}).get("data", {}).get("data", {}).get("payload")
            if isinstance(payload, dict) and "results" in payload:
                return payload
    raise p.SourceError("GlobalComix 没有返回匹配的目录数据")


def open_release(row):
    return (row.get("is_free") is True and row.get("is_public_now") is True and row.get("is_open") == 1
            and row.get("is_published") == 1 and row.get("is_deleted") == 0 and row.get("premium_only") == 0)


@lru_cache(maxsize=96)
def series_contents(slug, _cache_window):
    work = f"{BASE}/c/{slug}"
    queries = initial_state(p.retry_temporary(p.page, work, timeout=(5, 14), redirects=False))
    comic = query_payload(queries, ["comicDetailsComic", slug])["results"]
    if isinstance(comic, list) and len(comic) == 1:
        comic = comic[0]
    if (not isinstance(comic, dict) or comic.get("slug") != slug or type(comic.get("id")) is not int
            or not comic.get("name") or not isinstance(comic.get("lang"), str)):
        raise p.SourceError("GlobalComix 返回了不同作品的数据")
    title, language = comic["name"], comic["lang"]
    payload = query_payload(queries, ["get-comic-releases", str(comic["id"]), language])
    rows = payload["results"]
    pagination = payload.get("pagination")
    if not isinstance(rows, list) or not isinstance(pagination, dict) or pagination.get("page") != 1:
        raise p.SourceError("GlobalComix 没有返回有效的发行目录")
    seen = set()
    releases = []
    for row in rows:
        number = row.get("order")
        release_language = row.get("lang_id")
        address = row.get("url")
        match = match_url(address, CHAPTER) if isinstance(address, str) else None
        if (not match or type(number) is not int or number in seen or row.get("comic_id") != comic["id"]
                or row.get("comic_slug") != slug or not isinstance(release_language, str)
                or match.groups() != (slug, release_language, str(number))):
            raise p.SourceError("GlobalComix 返回了不匹配的章节地址或重复话数")
        seen.add(number)
        title_label = row.get("title") or f"第 {number} 话"
        entry = {"title": title_label, "url": address, "lang": release_language, "number": number,
                 "locked": not open_release(row)}
        count = row.get("page_count")
        if type(count) is int and count > 0:
            entry["expected_pages"] = count
        releases.append((entry, row.get("read_url"), count))
    releases.sort(key=lambda release: release[0]["number"])
    complete = pagination.get("total_results") == len(releases) and pagination.get("total_pages") in (0, 1)
    return title, language, tuple(releases), complete, comic.get("status_name", "")


def directory(url, page=1):
    match = match_url(url, WORK) or match_url(url, CHAPTER)
    if not match or page != 1:
        raise p.SourceError("GlobalComix 目录地址或页码无效")
    slug = match[1]
    title, language, releases, complete, status = series_contents(slug, int(time.time() // 300))
    work = f"{BASE}/c/{slug}"
    chapters = [row.copy() for row, _, _ in releases if not row["locked"]]
    restricted = [row.copy() for row, _, _ in releases if row["locked"]]
    return {"mode": "chapters", "title": title, "series": title, "series_url": work, "language": language,
            "chapters": chapters, "restricted_chapters": restricted, "restricted_count": len(restricted),
            "total_chapters": len(releases), "directory_complete": complete,
            "complete_directory": complete and bool(chapters) and not restricted
            and str(status).casefold() in {"complete", "completed", "finished"}}


async def fetch_image(context, address):
    response = await context.request.get(address, timeout=15000, max_redirects=0)
    expected_media = "image/webp"
    if response.status in (302, 307, 308):
        try:
            target = urljoin(address, response.headers.get("location", ""))
            original, redirected = urlsplit(address), urlsplit(target)
            query = parse_qs(redirected.query, keep_blank_values=True)
            if (redirected.scheme != "https" or redirected.netloc != CDN or redirected.fragment
                    or redirected.path != original.path.removesuffix(".webp") + ".jpg"
                    or set(query) - {"source"} or len(query.get("source", [])) > 1):
                raise p.SourceError("GlobalComix 返回了不匹配的公开图页重定向")
        finally:
            await response.dispose()
        response = await context.request.get(target, timeout=15000, max_redirects=0)
        expected_media = "image/jpeg"
    try:
        media = response.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        size = response.headers.get("content-length", "")
        if not response.ok or media != expected_media or (size.isdecimal() and int(size) > MAX_IMAGE):
            raise p.SourceError("GlobalComix 未返回可读取的公开原图")
        data = await response.body()
        if not 0 < len(data) <= MAX_IMAGE:
            raise p.SourceError("GlobalComix 正文图页大小无效")
        return media, data
    finally:
        await response.dispose()


async def browser_chapter(driver, address, key, identity, count, only_page):
    from playwright.async_api import TimeoutError as BrowserTimeout

    options = {"channel": "msedge"} if os.name == "nt" else {}
    browser = await driver.chromium.launch(**options)
    try:
        context = await browser.new_context()

        async def allow_viewer(route):
            parts = urlsplit(route.request.url)
            if parts.scheme == "https" and parts.netloc in VIEWER_HOSTS:
                await route.continue_()
            else:
                await route.abort()

        await context.route("**/*", allow_viewer)
        page = await context.new_page()

        def chapter_response(response):
            parts = urlsplit(response.url)
            return (parts.scheme == "https" and parts.netloc == "api.globalcomix.com"
                    and parts.path == f"/v1/readV3/{key}")

        try:
            async with page.expect_response(chapter_response, timeout=20000) as expected:
                initial = await page.goto(address, wait_until="commit", timeout=16000)
                if initial is None or not initial.ok or page.url != address:
                    raise p.SourceError("GlobalComix 未返回这一话的公开播放器")
        except BrowserTimeout as exc:
            raise p.SourceError("GlobalComix 播放器或章节数据加载超时，请重试") from exc
        viewer = await expected.value
        if not viewer.ok:
            raise p.SourceError("GlobalComix 没有加载公开章节")
        row = (await viewer.json())["payload"]["results"]
        slug, language, number = identity
        objects = row.get("page_objects") or []
        if (row.get("key") != key or row.get("comic_slug") != slug or row.get("lang_id") != language
                or row.get("order") != number or row.get("page_count") != count or not open_release(row)
                or len(objects) != count or any(obj.get("order") != index or obj.get("is_page_paid") is not False
                                                or obj.get("display_paid_access_block") is not False
                                                for index, obj in enumerate(objects, 1))):
            raise p.SourceError("GlobalComix 未公开显示这一话的完整正文")
        try:
            await page.wait_for_function("""count =>
                document.querySelectorAll('img[alt^="Image for page "]').length === count""", arg=count, timeout=12000)
        except BrowserTimeout as exc:
            raise p.SourceError("GlobalComix 正文图页列表加载超时，请重试") from exc
        pages = await page.locator('img[alt^="Image for page "]').evaluate_all("""images =>
            images.map(image => [image.alt, image.src])""")
        if any(label != f"Image for page {index}" or not image_url(url)
               or re.fullmatch(IMAGE, urlsplit(url).path)[1] != str(index)
               for index, (label, url) in enumerate(pages, 1)):
            raise p.SourceError("GlobalComix 正文图页地址或顺序异常")
        pages = [url for _, url in pages]
        if only_page is not None:
            return await fetch_image(context, pages[only_page])
        first = await fetch_image(context, pages[0])
        captured = {0: first}
        total = len(first[1])
        deadline = asyncio.get_running_loop().time() + PREFETCH_SECONDS
        for start in range(1, len(pages), 4):
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                break
            jobs = [asyncio.create_task(fetch_image(context, url)) for url in pages[start:start + 4]]
            _, pending = await asyncio.wait(jobs, timeout=remaining)
            for job in pending:
                job.cancel()
            results = await asyncio.gather(*jobs, return_exceptions=True)
            for index, result in enumerate(results, start):
                if isinstance(result, tuple):
                    total += len(result[1])
                    if total > PREFETCH_LIMIT:
                        return pages, captured
                    captured[index] = result
            if pending:
                break
        return pages, captured
    finally:
        await browser.close()


def fetch_image_http(address):
    """纯 HTTP 取公开原图（桥拿到图地址后用），复刻 fetch_image 的重定向校验。"""
    import requests  # noqa: PLC0415
    headers = {"User-Agent": p.USER_AGENT, "Referer": BASE}
    response = requests.get(address, headers=headers, timeout=15, allow_redirects=False)
    expected = "image/webp"
    if response.status_code in (302, 307, 308):
        target = urljoin(address, response.headers.get("location", ""))
        original, redirected = urlsplit(address), urlsplit(target)
        query = parse_qs(redirected.query, keep_blank_values=True)
        if (redirected.scheme != "https" or redirected.netloc != CDN or redirected.fragment
                or redirected.path != original.path.removesuffix(".webp") + ".jpg"
                or set(query) - {"source"} or len(query.get("source", [])) > 1):
            raise p.SourceError("GlobalComix 返回了不匹配的公开图页重定向")
        response = requests.get(target, headers=headers, timeout=15, allow_redirects=False)
        expected = "image/jpeg"
    media = response.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    data = response.content
    if response.status_code != 200 or media != expected or not 0 < len(data) <= MAX_IMAGE:
        raise p.SourceError("GlobalComix 未返回可读取的公开原图")
    return media, data


def gc_via_bridge(address, count, only_page):
    """手机 WebView 桥：打开播放器→等正文图挂出→按 alt 序号取地址→HTTP 下载。"""
    out = webview_bridge.fetch(address, webview_bridge.globalcomix_pages_js(count), timeout_ms=50000)
    if not out.get("ok"):
        raise p.SourceError(f"GlobalComix 播放器没读出来：{out.get('error') or '未知原因'}")
    raw = (out.get("value") or {}).get("pages") or []
    pages = []
    for index, entry in enumerate(raw, 1):
        label, url = entry.get("alt", ""), entry.get("src", "")
        match = re.fullmatch(IMAGE, urlsplit(url).path) if image_url(url) else None
        if label != f"Image for page {index}" or not match or match[1] != str(index):
            raise p.SourceError("GlobalComix 正文图页地址或顺序异常")
        pages.append(url)
    if len(pages) != count:
        raise p.SourceError(f"GlobalComix 只拿到 {len(pages)}/{count} 页，请重试")
    if only_page is not None:
        return fetch_image_http(pages[only_page])
    first = fetch_image_http(pages[0])
    captured = {0: first}
    total = len(first[1])
    for index in range(1, min(len(pages), 8)):
        if total > PREFETCH_LIMIT:
            break
        try:
            media, data = fetch_image_http(pages[index])
        except p.SourceError:
            break
        total += len(data)
        captured[index] = (media, data)
    return pages, captured


def navigate(url, only_page=None):
    chapter = match_url(url, CHAPTER)
    if not chapter:
        raise p.SourceError("GlobalComix 章节地址无效")
    slug, language, number = chapter[1], chapter[2], int(chapter[3])
    title, _, releases, _, _ = series_contents(slug, int(time.time() // 300))
    current = next((index for index, (row, _, _) in enumerate(releases)
                    if row["lang"] == language and row["number"] == number), None)
    if current is None:
        raise p.SourceError("GlobalComix 目录没有这一话")
    row, address, count = releases[current]
    if row["locked"]:
        raise p.SourceError("GlobalComix 这一话需在原站解锁")
    viewer = match_url(address, READER) if isinstance(address, str) else None
    if not viewer or type(count) is not int or not 1 <= count <= MAX_PAGES:
        raise p.SourceError("GlobalComix 未返回公开阅读入口和页数")
    if only_page is not None and not 0 <= only_page < count:
        raise p.SourceError("页码超出范围")

    use_bridge = webview_bridge.available()
    if not use_bridge:
        try:
            from playwright.async_api import Error, async_playwright
        except ImportError as exc:
            raise p.SourceError("GlobalComix 内读需要安装 Playwright") from exc
    if not SLOTS.acquire(timeout=5):
        raise p.SourceError("GlobalComix 阅读请求较多，请稍后重试")

    async def load():
        async with async_playwright() as driver:
            return await browser_chapter(driver, address, viewer[1], (slug, language, number), count, only_page)

    try:
        if use_bridge:
            loaded = gc_via_bridge(address, count, only_page)
        else:
            try:
                loaded = asyncio.run(asyncio.wait_for(load(), 65))
            except (Error, TimeoutError, TypeError, ValueError, KeyError) as exc:
                raise p.SourceError("GlobalComix 播放器未完成加载，请重试或打开原站") from exc
    finally:
        SLOTS.release()
    if only_page is not None:
        return loaded
    pages, captured = loaded
    item = {"mode": "image", "title": row["title"], "series": title, "series_url": f"{BASE}/c/{slug}",
            "language": language, "scope": "chapter", "pages": pages, "captured_images": captured}
    for name, step in (("previous", -1), ("next", 1)):
        adjacent = current + step
        if 0 <= adjacent < len(releases):
            other = releases[adjacent][0]
            item[name] = other["url"]
            item[name + "_locked"] = other["locked"]
    return item


def read(url):
    return directory(url) if match_url(url, WORK) else navigate(url)
