"""Read public DM5 and 极速漫画 pages through their browser viewers."""

import asyncio
import hashlib
import os
import re
from threading import BoundedSemaphore
from urllib.parse import urlsplit

import providers as p
import webview_bridge

SLOTS = BoundedSemaphore(2)
JISU = "https://www.1kkk.com"
JISU_WORK = r"/manhua[1-9]\d*/"
JISU_CHAPTER = r"/(?:(?:ch|vol)[0-9_]+-|other)[1-9]\d*/"


def jisu_results(tree):
    return [p.result(anchor.get("title"), p.absolute(JISU, anchor.get("href")), "comic")
            for anchor in tree.xpath('//*[@class="title"]/a[@title and @href]')
            if re.fullmatch(JISU_WORK, anchor.get("href"))]


def jisu_search(query):
    return jisu_results(p.retry_temporary(p.page, JISU + "/search", params={"title": query, "language": 1},
                                         redirects=False))


def _first_chapter(tree, url, base):
    """3.9.12：动漫屋新版作品页不再内嵌完整目录。

    旧版会把章节塞进 #chapterlistload；新版改成 /template-<mid>/ 动态加载，
    部分作品还会被版权方屏蔽。先读 DM5_COMIC_MID，再调用官方
    dm5.ashx?action=getfirstchapterurl 拿首话。拿到首话后阅读器可以靠
    章节页里的“下一章”继续读，不会整部卡死。
    """
    raw = tree.xpath('string(//script[contains(.,"DM5_COMIC_MID")])')
    match = re.search(r"DM5_COMIC_MID\s*=\s*\"?(\d+)", raw)
    if not match:
        return None
    mid = match[1]
    try:
        response = p.retry_temporary(
            p.fetch, base + "/dm5.ashx",
            params={"mid": mid, "lt": 1, "action": "getfirstchapterurl"},
            timeout=(4, 10), redirects=False, referer=url, max_bytes=200_000)
        payload = response.json()
    except (p.SourceError, ValueError, TypeError):
        return None
    key = str((payload or {}).get("urlkey") or "").strip()
    if not re.fullmatch(r"m[0-9]+", key):
        message = str((payload or {}).get("errormessage") or "").strip()
        if message:
            raise p.SourceError(f"原站限制：{message}")
        return None
    target = f"{base}/{key}/"
    return {"title": "第 1 话", "url": target, "lang": "zh"}


def directory(url):
    tree = p.retry_temporary(p.page, url, timeout=(5, 12), redirects=False)
    jisu = urlsplit(url).netloc == "www.1kkk.com"
    base, chapter_rule = (JISU, JISU_CHAPTER) if jisu else (p.DM5, p.DM5_CHAPTER)
    chapters = {}
    # 新版把章节放在 .chapteritem 里（旧版是 #chapterlistload）。
    for anchor in tree.xpath('//*[contains(@class,"chapteritem")]//a[@href] | '
                             '//*[@id="chapterlistload"]//ul[contains(@class,"detail-list-select")]//a[@href]'):
        target = p.absolute(url, anchor.get("href"))
        title = re.sub(r"\s*（\d+P）$", "", p.value(anchor, ".")) if jisu else p.value(anchor, ".")
        if title and re.fullmatch(re.escape(base) + chapter_rule, target):
            chapters[target] = {"title": title, "url": target, "lang": "zh"}
    if not chapters:
        first = _first_chapter(tree, url, base)
        if first:
            chapters[first["url"]] = first
        else:
            raise p.SourceError("这部作品没有公开的章节目录")
    start = p.absolute(url, p.value(tree, '//a[@class="btn-2" and contains(.,"开始阅读")]/@href' if jisu
                                   else '//a[contains(@class,"chapter-item") and contains(.,"开始阅读")]/@href'))

    def chapter_number(chapter):
        match = re.match(r"第\s*(\d+)(?:\.(\d+))?\s*[话話]", chapter["title"])
        return (0, int(match[1]), int(match[2] or "0")) if match else (1, 0, 0)

    ordered = sorted(reversed(list(chapters.values())), key=chapter_number)
    if start in chapters:
        ordered.remove(chapters[start])
        ordered.insert(0, chapters[start])
    title = p.value(tree, "//title").split("漫画_", 1)[0] if jisu else p.series_name(tree)
    return {"mode": "chapters", "title": title, "chapters": ordered,
            "language": "zh"}


def paged_directory(url, page):
    parts = urlsplit(url)
    if page != 1 or not re.fullmatch(JISU_WORK if parts.netloc == "www.1kkk.com" else p.DM5_WORK, parts.path):
        raise p.SourceError("动漫屋作品目录地址无效")
    return directory(url)


async def read_page(tab, url, responses):
    responses.clear()
    response = await tab.goto(url, wait_until="domcontentloaded", timeout=13000)
    if response is None or not response.ok or tab.url != url:
        raise p.SourceError("动漫屋未公开显示本页")
    jisu = urlsplit(url).netloc == "www.1kkk.com"
    metadata = await tab.evaluate("""isJisu => ({
        count: window.DM5_IMAGE_COUNT,
        number: Number(document.querySelector('.view-paging .current')?.textContent),
        locked: Boolean(document.querySelector('#view-chapterpay-btn')) ||
                (isJisu ? String(window.isVip).toLowerCase() !== 'false' :
                 String(window.DM5_ISNEED).toLowerCase() !== 'false' ||
                 String(window.isVip).toLowerCase() === 'true'),
        title: document.querySelector('meta[property="og:title"]')?.content || document.title,
        series: document.querySelector('a.view-btn-back')?.getAttribute('href') || '',
        label: document.querySelector('a.back + a')?.getAttribute('title') || '',
        previous: [...document.querySelectorAll('.view-paging a[href]')]
            .find(link => link.textContent.trim() === '上一章')?.getAttribute('href') || '',
        next: document.querySelector('a.view-btn-next')?.getAttribute('href') || '',
    })""", jisu)
    if metadata["locked"]:
        raise p.SourceError("这一话需要在原站验证访问权限")
    image = await tab.wait_for_function("""() => {
        const img = document.getElementById('cp_image');
        if (!img?.complete || img.naturalWidth < 160 || !img.currentSrc) return false;
        return img.currentSrc;
    }""", timeout=11000)
    address = await image.json_value()
    original = responses.get(address)
    if original is None or not original.ok:
        raise p.SourceError("动漫屋没有返回公开原图")
    media = original.headers.get("content-type", "").split(";", 1)[0].lower()
    length = original.headers.get("content-length", "")
    if length.isdecimal() and int(length) > 18 * 1024 * 1024:
        raise p.SourceError("动漫屋单页图片超过大小限制")
    data = await original.body()
    if not 0 < len(data) <= 18 * 1024 * 1024:
        raise p.SourceError("动漫屋没有返回有效大小的图片")
    return metadata, address, (media, data)


async def chapter(url, playwright, timeout_error):
    source_host = urlsplit(url).netloc
    base, work_rule = (JISU, JISU_WORK) if source_host == "www.1kkk.com" else (p.DM5, p.DM5_WORK)
    options = {"channel": "msedge"} if os.name == "nt" else {}
    async with playwright() as driver:
        browser = await driver.chromium.launch(**options)
        try:
            context = await browser.new_context()

            async def allow_source(route):
                parts = urlsplit(route.request.url)
                host = parts.hostname or ""
                if parts.scheme == "https" and (host == source_host or host.endswith(".cdndm5.com")):
                    await route.continue_()
                else:
                    await route.abort()

            await context.route("**/*", allow_source)

            async def open_tab():
                tab = await context.new_page()
                responses = {}

                def remember(response):
                    if response.request.resource_type == "image" and (urlsplit(response.url).hostname or "").endswith(".cdndm5.com"):
                        responses[response.url] = response

                tab.on("response", remember)
                return tab, responses

            async def load(tab, address, responses):
                try:
                    return await read_page(tab, address, responses)
                except timeout_error:
                    return await read_page(tab, address, responses)

            first, responses = await open_tab()
            metadata, image, data = await load(first, url, responses)
            count = metadata.get("count")
            if type(count) is not int or not 1 <= count <= 500:
                raise p.SourceError("动漫屋未返回有效页数")
            if metadata["number"] != 1:
                raise p.SourceError("动漫屋未返回章节首页")
            pages = [image] + [""] * (count - 1)
            captures = {0: data}
            total_bytes = len(data[1])
            pending = iter(range(2, count + 1))

            async def load_pages():
                nonlocal total_bytes
                tab, responses = await open_tab()
                for number in pending:
                    info, page_image, data = await load(tab, f"{url[:-1]}-p{number}/", responses)
                    if info.get("number") != number:
                        raise p.SourceError("动漫屋返回了其他页码")
                    pages[number - 1] = page_image
                    total_bytes += len(data[1])
                    if total_bytes > 256 * 1024 * 1024:
                        raise p.SourceError("动漫屋这一话超过 256 MB")
                    captures[number - 1] = data

            workers = [asyncio.create_task(load_pages()) for _ in range(min(3, count - 1))]
            try:
                await asyncio.gather(*workers)
            finally:
                for task in workers:
                    task.cancel()
                await asyncio.gather(*workers, return_exceptions=True)
        finally:
            await browser.close()
    order, seen_paths, seen_digests, repeats = [], {}, {}, []
    for number in range(1, count + 1):
        page = pages[number - 1]
        path = urlsplit(page).path
        digest = hashlib.sha256(captures[number - 1][1]).digest() if number - 1 in captures else b""
        repeated = path in seen_paths or (bool(digest) and digest in seen_digests)
        if repeated:
            repeats.append(number)
        seen_paths.setdefault(path, number)
        if digest:
            seen_digests.setdefault(digest, number)
        order.append(page)
    series = p.absolute(url, metadata["series"])
    return {"mode": "image", "title": metadata["title"].split("_在线漫画")[0].rstrip(",， "),
            "series": metadata["label"] or metadata["title"].split("漫画_", 1)[0],
            "series_url": series if re.fullmatch(re.escape(base) + work_rule, series) else "",
            "pages": order, "captured_images": captures, "language": "zh", "scope": "chapter",
            "page_repeats": repeats,
            **{key: p.absolute(url, metadata[key]) for key in ("previous", "next")}}


def _packed_value(text):
    """解 DM5 chapterfun.ashx 的 p,a,c,k,e,d 包，取 pix / pvalue。"""
    match = re.search(r"eval\(function\(p,a,c,k,e,d\)\{.*?\}\('(.*?)',(\d+),(\d+),'(.*?)'\.split\('\|'\),0,\{\}\)\)",
                      text or "", re.S)
    if not match:
        return ""
    payload, base, count, words = match.group(1), int(match.group(2)), int(match.group(3)), match.group(4).split("|")

    def token(number):
        def one(value):
            if value > 35:
                return chr(value + 29)
            if value > 9:
                return chr(value + 87)
            return str(value)
        result = ""
        while number:
            result = one(number % base) + result
            number //= base
        return result

    decoded = payload
    for index in range(count - 1, -1, -1):
        if index < len(words) and words[index]:
            decoded = re.sub(r"\b" + re.escape(token(index)) + r"\b", words[index], decoded)
    return decoded


def _field(html, name, default=""):
    match = re.search(name + r'\s*=\s*"?([^";]+)', html or "")
    return match.group(1) if match else default


def _http_pages(url):
    """3.9.12：不启浏览器，直接走 DM5 的 chapterfun.ashx 拿全部分页地址。

    DM5 新版章节页本身不内嵌图片，但 chapterfun.ashx 会按 cid/page/
    VIEWSIGN 返回 `var pix=...; var pvalue=[...]`。这比用 Playwright 逐页
    打开快一个数量级，也能在手机上直接工作。
    """
    from concurrent.futures import ThreadPoolExecutor
    from urllib.parse import urlsplit

    base = "https://www.1kkk.com" if urlsplit(url).netloc == "www.1kkk.com" else p.DM5
    response = p.retry_temporary(p.fetch, url, timeout=(5, 12), max_bytes=1_500_000,
                                 referer=base + "/", redirects=False)
    html = response.content.decode("utf-8", "replace")
    cid = _field(html, "DM5_CID")
    mid = _field(html, "DM5_MID")
    count = _field(html, "DM5_IMAGE_COUNT")
    sign = _field(html, "DM5_VIEWSIGN", "")
    sign_dt = _field(html, "DM5_VIEWSIGN_DT", "")
    if not (cid and mid and sign and count.isdecimal() and 1 <= int(count) <= 500):
        return None
    if _field(html, "DM5_ISNEED", "False").lower() == "true":
        raise p.SourceError("这一话需要在原站验证访问权限")

    def one(page):
        query = {"cid": cid, "page": page, "key": "", "language": 1, "gtk": 6,
                 "_cid": cid, "_mid": mid, "_dt": sign_dt, "_sign": sign}
        for attempt in range(2):
            try:
                text = p.fetch(base + "/chapterfun.ashx", params=query, timeout=(4, 10),
                               referer=url, redirects=False, max_bytes=300_000).content.decode("utf-8", "replace")
                decoded = _packed_value(text)
                decoded = decoded.replace("\\'", "'").replace('\\"', '"')
                pix = re.search(r'pix\s*=\s*"(.*?)"', decoded)
                values = re.search(r"pvalue\s*=\s*\[(.*?)\]", decoded, re.S)
                if not pix or not values:
                    continue
                root = pix.group(1).replace("\\/", "/")
                found = [part.replace("\\/", "/") for part in re.findall(r'"(.*?)"', values.group(1))]
                key = re.search(r"key\s*=\s*'([^']+)'", decoded)
                suffix = f"?cid={cid}&key={key.group(1)}" if key else f"?cid={cid}"
                if found:
                    return [root + found[0] + suffix]
            except (p.SourceError, ValueError, TypeError):
                pass
        raise p.SourceError(f"动漫屋第 {page} 页没有返回图片")
    numbers = list(range(1, int(count) + 1))
    with ThreadPoolExecutor(max_workers=16) as pool:
        groups = list(pool.map(one, numbers))
    pages = [image for group in groups for image in group]
    if not pages:
        return None
    title = _field(html, "DM5_CTITLE", "").split("_")[0] or "动漫屋"
    series_match = re.search(r'<a[^>]+class="[^"]*view-btn-back[^"]*"[^>]+href="([^"]+)"', html)
    if not series_match:
        series_match = re.search(r'<a[^>]+href="([^"]+)"[^>]+class="[^"]*view-btn-back[^"]*"', html)
    series = p.absolute(url, series_match.group(1)) if series_match else ""
    previous = next_url = ""
    for direction, label in (("previous", "上一章"), ("next", "下一章")):
        match = re.search(r'<a[^>]+href="([^"]+)"[^>]*>\s*' + label + r'\s*</a>', html)
        if match:
            value = p.absolute(url, match.group(1))
            if direction == "previous":
                previous = value
            else:
                next_url = value
    return {"mode": "image", "title": title, "series": title,
            "series_url": series if re.fullmatch(re.escape(base) + (JISU_WORK if base == JISU else p.DM5_WORK), series) else "",
            "pages": pages, "previous": previous, "next": next_url,
            "language": "zh", "scope": "chapter"}


def read_via_bridge(url):
    """手机端：用 WebView 桥拿到全部分页图地址，再自己下载。

    dm5 的图地址带服务端下发的 key（?cid=…&key=…），纯 HTTP 猜不出来，
    这也是它必须真浏览器的原因。桥里让页面逐页翻，把每页 #cp_image 的 src 记下来。
    """
    result = webview_bridge.fetch(url, webview_bridge.DM5_PAGES_JS, timeout_ms=150000)
    if not result.get("ok"):
        raise p.SourceError(f"动漫屋页面没读出来：{result.get('error') or '未知原因'}")
    value = result.get("value") or {}
    meta = value.get("meta") or {}
    pages = [page for page in (value.get("pages") or []) if isinstance(page, str)]
    if meta.get("locked"):
        raise p.SourceError("这一话需要在原站验证访问权限")
    if not pages:
        raise p.SourceError("动漫屋没有返回正文图页")
    total = int(meta.get("total") or 0)
    if total and len(pages) < total:
        raise p.SourceError(f"只拿到 {len(pages)}/{total} 页，可稍后重试")
    return {
        "mode": "image",
        "title": (meta.get("title") or "").split("_")[0] or "动漫屋",
        "series": meta.get("title") or "",
        "series_url": meta.get("series") or "",
        "language": "zh",
        "scope": "chapter",
        "layout": "scroll",
        "pages": pages,
        "previous": meta.get("previous") or "",
        "next": meta.get("next") or "",
    }


def read(url):
    parts = urlsplit(url)
    if re.fullmatch(JISU_WORK if parts.netloc == "www.1kkk.com" else p.DM5_WORK, parts.path):
        return directory(url)
    try:
        fast = _http_pages(url)
        if fast:
            return fast
    except p.SourceError:
        # 原站明确限制（付费/权限）直接给用户可理解的提示；
        # 其他解析失败再退回浏览器。
        raise
    except Exception:
        pass
    if webview_bridge.available():
        if not SLOTS.acquire(timeout=4):
            raise p.SourceError("动漫屋的阅读请求较多，请稍后重试")
        try:
            return read_via_bridge(url)
        finally:
            SLOTS.release()
    try:
        from playwright.async_api import Error, TimeoutError, async_playwright
    except ImportError as exc:
        raise p.SourceError("动漫屋内读需要安装 Playwright") from exc

    if not SLOTS.acquire(timeout=4):
        raise p.SourceError("动漫屋的阅读请求较多，请稍后重试")
    try:
        try:
            return asyncio.run(asyncio.wait_for(chapter(url, async_playwright, TimeoutError), 65))
        except (Error, asyncio.TimeoutError) as exc:
            raise p.SourceError("动漫屋页面未加载，请重试或打开原站") from exc
    finally:
        SLOTS.release()

