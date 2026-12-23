"""Read public chapters from webcomic platforms and official archives."""

import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from urllib.parse import parse_qs, urlsplit

from lxml import etree

import providers as p
from chinese_comics import chapter_item, directory_item, source_url

GANMA = "https://ganma.jp"
UUID = r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}"
GANMA_SLUG = r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,99}"
GANMA_WORK = rf"/web/magazine/({GANMA_SLUG})"
GANMA_CHAPTER = rf"/web/reader/({GANMA_SLUG})/({UUID})/(?:0|[1-9]\d{{0,3}})"
GANMA_CDN = "d1bzi54d5ruxfk.cloudfront.net"
GANMA_IMAGE = rf"/story_({UUID})_pages_\d{{10,16}}_orig/([1-9]\d{{0,3}})\.(?:jpe?g|png|webp)"
GANMA_SECTIONS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday", "finished")

NAMI = "https://namicomi.com"
NAMI_API = "https://api.namicomi.com"
NAMI_ID = r"[a-zA-Z0-9]{8}"
NAMI_LOCALE = r"[a-z]{2,3}(?:-[a-zA-Z]{2,4})?"
NAMI_WORK = rf"/({NAMI_LOCALE})/title/({NAMI_ID})(?:/[a-zA-Z0-9_-]+)?/?"
NAMI_CHAPTER = rf"/({NAMI_LOCALE})/chapter/({NAMI_ID})/?"
NAMI_IMAGE = rf"/chapter/({NAMI_ID})/[a-f0-9]{{32}}/medium/([1-9]\d{{0,3}})-[a-f0-9]{{64}}\.(?:jpe?g|png|webp|gif|avif)"
NAMI_COMIC_TYPES = {"comic", "manga", "manhwa", "manwha", "manhua", "webtoon"}
NAMI_READER_RATINGS = {"safe", "suggestive"}
LACKADAISY = "https://lackadaisy.com"
LACKADAISY_WORK = "/archive.php"
LACKADAISY_CHAPTER = r"/comic\.php\?comicid=([1-9]\d{0,4})"
LACKADAISY_IMAGE = r"/comic/[a-zA-Z0-9_-]+\.(?:jpe?g|png|gif|webp)"
OFFICIAL_ARCHIVES = {
    "oots": {
        "title": "The Order of the Stick",
        "host": "www.giantitp.com",
        "work": "/comics/oots.html",
        "chapter": r"/comics/oots(\d{4,6})\.html",
        "links": '//a[starts-with(@href,"/comics/oots")]',
        "images": '//img[starts-with(@src,"https://i.giantitp.com/comics/oots/")]/@src',
        "image_host": "i.giantitp.com",
        "image_path": r"/comics/oots/[a-zA-Z0-9_.-]+\.(?:jpe?g|png|gif|webp)",
    },
    "questionablecontent": {
        "title": "Questionable Content",
        "host": "www.questionablecontent.net",
        "work": "/archive.php",
        "chapter": r"/view\.php\?comic=([1-9]\d{0,5})",
        "links": '//a[starts-with(@href,"view.php?comic=")]',
        "images": '//img[@id="strip"]/@src',
        "image_host": "www.questionablecontent.net",
        "image_path": r"/comics/[a-zA-Z0-9_.-]+\.(?:jpe?g|png|gif|webp)",
    },
    "xkcd": {
        "title": "xkcd",
        "host": "xkcd.com",
        "work": "/archive/",
        "chapter": r"/([1-9]\d{0,5})/",
        "links": '//div[@id="middleContainer"]/a[@title]',
        "images": '//div[@id="comic"]/img/@src',
        "image_host": "imgs.xkcd.com",
        "image_path": r"/comics/[a-zA-Z0-9_().-]+\.(?:jpe?g|png|gif|webp)",
    },
    "sandraandwoo": {
        "title": "Sandra and Woo",
        "host": "www.sandraandwoo.com",
        "work": "/archive/",
        "chapter": r"/\d{4}/\d{2}/\d{2}/[a-z0-9-]+/",
        "number_from_title": r"^\[(\d+)\]\s+",
        "links": '//a[contains(@href,"www.sandraandwoo.com/20")]',
        "images": '//img[starts-with(@src,"/comics/")]/@src',
        "image_host": "www.sandraandwoo.com",
        "image_path": r"/comics/(?:[a-zA-Z0-9_\[\]().'!-]|%(?:20|21|27|5[BbDd]))+\.(?:jpe?g|png|gif|webp)",
    },
    "awkwardzombie": {
        "title": "Awkward Zombie",
        "host": "www.awkwardzombie.com",
        "work": "/awkward-zombie/archive",
        "chapter": r"/comic/[a-z0-9][a-z0-9-]{0,150}",
        "request_timeout": (5, 15),
        "number_from_archive_line": r"^#([1-9]\d*),\s+\d{2}-\d{2}-\d{2}$",
        "links": '//div[@class="archive-line"]/div[@class="archive-title"]/a',
        "images": '//img[@id="cc-comic"]/@src',
        "image_host": "www.awkwardzombie.com",
        "image_path": r"/comics/[a-zA-Z0-9_.-]+\.(?:jpe?g|png|gif|webp)",
    },
    "qwantz": {
        "title": "Dinosaur Comics",
        "host": "www.qwantz.com",
        "work": "/archive.php",
        "chapter": r"/index\.php\?comic=([1-9]\d{0,5})",
        "links": '//li/a[starts-with(@href,"http://www.qwantz.com/index.php?comic=")'
                 ' or starts-with(@href,"https://www.qwantz.com/index.php?comic=")]',
        "images": '//img[@class="comic"]/@src',
        "image_host": "www.qwantz.com",
        "image_path": r"/comics/(?:guest/)?[a-zA-Z0-9_.-]+\.(?:jpe?g|png|gif|webp)",
    },
    "gunnerkrigg": {
        "title": "Gunnerkrigg Court",
        "host": "www.gunnerkrigg.com",
        "work": "/archives/",
        "chapter": r"/\?p=([1-9]\d{0,5})",
        "image_host": "www.gunnerkrigg.com",
        "image_path": r"/comics/\d{8}\.(?:jpe?g|png|gif|webp)",
    },
    "existentialcomics": {
        "title": "Existential Comics",
        "host": "existentialcomics.com",
        "work": "/archive",
        "chapter": r"/comic/([1-9]\d{0,5})",
        "links": '//a[starts-with(@href,"https://existentialcomics.com/comic/")]',
        "images": '//img[contains(concat(" ",normalize-space(@class)," ")," comicImg ")]/@src',
        "image_host": "static.existentialcomics.com",
        "image_path": r"/comics/[a-zA-Z0-9_.%()+-]+\.(?:jpe?g|png|gif|webp)",
    },
    "broccolisoup": {
        "title": "Broccoli Soup",
        "host": "politeandgood.com",
        "work": "/comic/archive",
        "chapter": r"/comic/([1-9]\d{0,4})",
        "links": '//li[@class="archive-page"]/a[span[@class="page-title"]]',
        "images": '//figure[@id="comic"]/img/@src | //figure[@id="comic"]/ol[@class="comic-images"]/li/img/@src',
        "image_host": "politeandgood.com",
        "image_path": r"/assets/images/comics/\d{12,24}/(?:[a-zA-Z0-9_.()+-]|%20)+\.(?:jpe?g|png|gif|webp)",
        "layout": "scroll",
        "request_timeout": (5, 12),
    },
    "swordscomic": {
        "title": "Swords",
        "host": "swordscomic.com",
        "work": "/archive/pages/",
        "chapter": r"/comic/[a-zA-Z0-9_-]{1,100}/",
        "links": '//a[@data-title and contains(concat(" ",normalize-space(@class)," ")," archive-tile ")]',
        "images": '//img[@id="comic-image"]/@src',
        "image_host": "swordscomic.com",
        "image_path": (r"/cdn-cgi/image/width=1440,format=auto/media/"
                       r"(?:Swords/images/)?[a-zA-Z0-9_.%()+-]+\.(?:jpe?g|png|gif|webp)"),
        "request_timeout": (5, 15),
    },
    "ksbd": {
        "title": "Kill Six Billion Demons",
        "host": "killsixbilliondemons.com",
        "work": "/",
        "chapter": r"/comic/[a-z0-9][a-z0-9-]{0,149}/",
        "images": '//*[@id="comic"]//img/@src',
        "chapter_title": '//h2[@class="post-title"]',
        "image_host": "killsixbilliondemons.com",
        "image_path": r"/wp-content/uploads/\d{4}/\d{2}/[a-zA-Z0-9_.%()+-]+\.(?:jpe?g|png|gif|webp)",
        "request_timeout": (5, 15),
    },
}


def gunnerkrigg_page(url):
    config = OFFICIAL_ARCHIVES["gunnerkrigg"]
    parts = urlsplit(url)
    return (parts.scheme == "https" and parts.netloc == config["host"] and not parts.fragment
            and re.fullmatch(config["chapter"], parts.path + "?" + parts.query))


@lru_cache(maxsize=4)
def gunnerkrigg_chapters(_cache_window):
    config = OFFICIAL_ARCHIVES["gunnerkrigg"]
    base = "https://" + config["host"]
    work = base + config["work"]
    tree = p.retry_temporary(p.page, work, redirects=False, timeout=(5, 12))
    chapters = []
    last_page = 0
    for anchor in tree.xpath('//a[@class="chapter_button"]'):
        address = p.absolute(work, anchor.get("href", ""))
        entry = gunnerkrigg_page(address)
        title = p.value(anchor, ".")
        values = anchor.xpath('following-sibling::*[1][self::select and @name="page"]/option/@value')
        if not entry or not title or not values or any(
                re.fullmatch(r"[1-9]\d{0,5}", value) is None for value in values):
            raise p.SourceError("Gunnerkrigg Court 官网页目格式变化")
        start = int(entry[1])
        if chapters and start <= chapters[-1][1]:
            raise p.SourceError("Gunnerkrigg Court 官网目录中的章首顺序无效")
        chapters.append(({"title": title, "url": address, "lang": "en", "number": str(len(chapters) + 1)}, start))
        last_page = max(last_page, start, *map(int, values))
    if not chapters or chapters[0][1] != 1:
        raise p.SourceError("Gunnerkrigg Court 官网未返回分话目录")
    # The dropdown excludes bonus and interstitial pages that the reader's arrows include.
    boundaries = [start for _, start in chapters[1:]] + [last_page + 1]
    return tuple((row, range(start, stop)) for (row, start), stop in zip(chapters, boundaries, strict=True))


def gunnerkrigg_read(url):
    config = OFFICIAL_ARCHIVES["gunnerkrigg"]
    base = "https://" + config["host"]
    work = base + config["work"]
    chapters = gunnerkrigg_chapters(int(time.time() // 900))
    if url == work:
        return {**directory_item(config["title"], [row for row, _ in chapters]), "language": "en",
                "public_archive": True, "directory_complete": True, "series_url": work}
    match = gunnerkrigg_page(url)
    if match:
        number = int(match[1])
        for index, (row, pages) in enumerate(chapters):
            if number in pages:
                previous = chapters[index - 1][0]["url"] if index else ""
                next_url = chapters[index + 1][0]["url"] if index + 1 < len(chapters) else ""
                page_urls = [f"{base}/?p={page}" for page in pages]
                return {**chapter_item(row["title"], config["title"], work, page_urls, previous, next_url),
                        "language": "en", "opening_page": number - pages[0]}
    raise p.SourceError("这一页没有出现在 Gunnerkrigg Court 官网的目录中")


def gunnerkrigg_image(url):
    number = int(gunnerkrigg_page(url)[1])
    tree = p.retry_temporary(p.page, url, redirects=False, timeout=(5, 12))
    images = tree.xpath('//img[@class="comic_image"]/@src')
    if len(images) != 1:
        raise p.SourceError("官网未返回该页的正文图像")
    address = p.absolute(url, images[0])
    config = OFFICIAL_ARCHIVES["gunnerkrigg"]
    parts = urlsplit(address)
    if (parts.scheme != "https" or parts.netloc != config["image_host"] or parts.fragment
            or not re.fullmatch(config["image_path"], parts.path) or not parts.path.startswith(f"/comics/{number:08d}.")
            or parts.query and not re.fullmatch(r"v=\d{1,12}", parts.query)):
        raise p.SourceError("官网返回的图像与所选页码不符")
    return address


def archive_image(source, url):
    if source == "gunnerkrigg":
        return bool(gunnerkrigg_page(url))
    config = OFFICIAL_ARCHIVES[source]
    parts = urlsplit(url)
    return (parts.scheme == "https" and parts.netloc == config["image_host"] and not parts.query
            and not parts.fragment and bool(re.fullmatch(config["image_path"], parts.path)))


def sitemap_locations(url, tag, timeout):
    response = p.retry_temporary(p.fetch, url, redirects=False, timeout=timeout)
    try:
        document = etree.fromstring(response.content, parser=etree.XMLParser(resolve_entities=False, no_network=True))
    except etree.XMLSyntaxError as exc:
        raise p.SourceError("官网站点地图格式变化") from exc
    return document.xpath(f'./*[local-name()="{tag}"]/*[local-name()="loc"]/text()')


def ksbd_directory(base, config):
    timeout = config["request_timeout"]
    sitemap = sitemap_locations(base + "/wp-sitemap.xml", "sitemap", timeout)
    pattern = re.compile(re.escape(base) + r"/wp-sitemap-posts-comic-([1-9]\d{0,3})\.xml")
    feeds = {int(match[1]): url for url in sitemap if (match := pattern.fullmatch(url))}
    if not feeds or set(feeds) != set(range(1, len(feeds) + 1)):
        raise p.SourceError("Kill Six Billion Demons 官网的分段图页目录不完整")
    chapters = [url for number in sorted(feeds) for url in sitemap_locations(feeds[number], "url", timeout)]
    chapter = re.compile(re.escape(base) + config["chapter"])
    if (not chapters or chapters[0] != base + "/comic/kill-six-billion-demons-chapter-1/"
            or len(set(chapters)) != len(chapters) or not all(chapter.fullmatch(url) for url in chapters)):
        raise p.SourceError("Kill Six Billion Demons 官网未返回完整的公开图页目录")
    return tuple({"title": url.rsplit("/", 2)[1].replace("-", " ").title(),
                  "url": url, "lang": "en", "number": str(number)}
                 for number, url in enumerate(chapters, 1))


@lru_cache(maxsize=6)
def archive_chapters(source, _cache_window):
    config = OFFICIAL_ARCHIVES[source]
    base = "https://" + config["host"]
    work = base + config["work"]
    if source == "ksbd":
        return ksbd_directory(base, config)
    tree = p.retry_temporary(p.page, work, redirects=False, max_bytes=5_000_000,
                             timeout=config.get("request_timeout", (4, 6)))
    rows = {}
    pattern = re.compile(re.escape(base) + config["chapter"])
    for anchor in tree.xpath(config["links"]):
        title = p.value(anchor, ".")
        href = anchor.get("href", "")
        if source == "qwantz":
            href = href.replace("http://www.qwantz.com/", base + "/", 1)
            caption = " ".join((anchor.tail or "").strip().removeprefix(":").split())
            if caption:
                title += " · " + caption
        address = p.absolute(work, href)
        match = pattern.fullmatch(address)
        if not title or not match:
            continue
        if source == "swordscomic":
            number = len(rows) + 1
            rows[number] = {"title": p.value(anchor, './strong') or title, "url": address,
                            "lang": "en", "number": str(number)}
            continue
        if line_pattern := config.get("number_from_archive_line"):
            marker = p.value(anchor, '../../div[@class="archive-date"]')
            if not (numbered := re.fullmatch(line_pattern, marker)):
                raise p.SourceError("官网档案的篇号格式变化")
            number = int(numbered[1])
        elif title_pattern := config.get("number_from_title"):
            numbered_title = re.match(title_pattern, title)
            if not numbered_title:
                continue
            number = int(numbered_title[1])
            title = title[numbered_title.end():]
        else:
            number = int(match[1])
        if line_pattern and number in rows and rows[number]["url"] != address:
            raise p.SourceError("官网档案含有重复篇号")
        if source == "questionablecontent":
            title = re.sub(r'^See #\d+: "(.*)" with newspost$', r"\1", title)
        rows[number] = {"title": f"{number} · {title}", "url": address, "lang": "en", "number": str(number)}
    if not rows or min(rows) != 1:
        raise p.SourceError("官网档案没有返回从第 1 篇开始的目录")
    if source == "swordscomic":
        archive_urls = {row["url"] for row in rows.values()}
        if rows[1]["url"] != base + "/comic/cover/" or len(archive_urls) != len(rows):
            raise p.SourceError("Swords 官网图页目录缺少封面或有重复条目")
    return tuple(rows[number] for number in sorted(rows))


def archive_read(source, url):
    if source == "gunnerkrigg":
        return gunnerkrigg_read(url)
    config = OFFICIAL_ARCHIVES[source]
    work = "https://" + config["host"] + config["work"]
    chapters = archive_chapters(source, int(time.time() // 900))
    if url == work:
        item = {**directory_item(config["title"], list(chapters)), "language": "en", "public_archive": True}
        if source in {"broccolisoup", "swordscomic", "ksbd"}:
            item["series_url"] = work
        return item
    position = next((index for index, row in enumerate(chapters) if row["url"] == url), None)
    if position is None:
        raise p.SourceError("这一篇没有出现在官网的档案目录中")
    tree = p.retry_temporary(p.page, url, redirects=False, timeout=config.get("request_timeout", (4, 6)))
    pages = [p.absolute(url, address) for address in tree.xpath(config["images"])]
    if source == "broccolisoup":
        pages = [address.replace(" ", "%20") for address in pages]
    if not pages:
        raise p.SourceError("这一篇需要使用原站查看器")
    if not all(archive_image(source, page) for page in pages):
        raise p.SourceError("官网档案返回的图页地址不符")
    previous = chapters[position - 1]["url"] if position else ""
    next_url = chapters[position + 1]["url"] if position + 1 < len(chapters) else ""
    title = p.value(tree, config["chapter_title"]) if "chapter_title" in config else ""
    return {**chapter_item(title or chapters[position]["title"], config["title"], work, pages, previous, next_url,
                           layout=config.get("layout", "")),
            "language": "en"}


def ganma_image(url):
    parts = urlsplit(url)
    query = parse_qs(parts.query)
    return (parts.scheme == "https" and parts.netloc == GANMA_CDN and not parts.fragment
            and bool(re.fullmatch(GANMA_IMAGE, parts.path)) and set(query) == {"Policy", "Signature", "Key-Pair-Id"}
            and all(len(values) == 1 and bool(re.fullmatch(r"[a-zA-Z0-9_~=-]{1,1500}", values[0]))
                    for values in query.values()))


def ganma_catalog():
    from playwright.sync_api import TimeoutError as BrowserTimeout, sync_playwright

    selector = 'a[href*="/web/magazine/"]:has(img[alt])'
    rows = {}
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="msedge", headless=True)
        try:
            tab = browser.new_page()
            for route in ["/web", *(f"/web/serial/{day}" for day in GANMA_SECTIONS)]:
                tab.goto(GANMA + route, wait_until="domcontentloaded", timeout=25_000)
                cards = tab.locator(selector)
                cards.first.wait_for(timeout=12_000)
                if route != "/web":
                    for _ in range(60):
                        before = cards.count()
                        tab.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                        try:
                            tab.wait_for_function("([s,n]) => document.querySelectorAll(s).length > n",
                                                  arg=[selector, before], timeout=3500)
                        except BrowserTimeout:
                            break
                entries = cards.evaluate_all('''anchors => anchors.map(a => [a.href,
                    [...a.querySelectorAll('img[alt]')].map(i => i.alt)])''')
                for address, names in entries:
                    target = source_url(GANMA, address, GANMA_WORK)
                    # Schedule cards can put a chapter thumbnail before the series cover.
                    title = next((name.strip() for name in reversed(names) if name.strip()
                                  and not re.match(r"第.*話|broad reach image", name)), "")
                    if title and target:
                        rows[target] = p.result(title, target, "comic")
                print(f"GANMA! {route}：检查 {len(entries)} 个网站书目卡片", flush=True)
        finally:
            browser.close()
    return list(rows.values())


@lru_cache(maxsize=64)
def ganma_directory(slug, _cache_window):
    work = f"{GANMA}/web/magazine/{slug}"
    tree = p.retry_temporary(p.page, work, redirects=False, max_bytes=6_000_000)
    chapters = {}
    for anchor in tree.xpath('//a[contains(@href,"/web/reader/")]'):
        target = source_url(GANMA, anchor.get("href"), GANMA_CHAPTER)
        match = re.fullmatch(GANMA_CHAPTER, urlsplit(target).path)
        title = re.sub(r"^\d{4}/\d{2}/\d{2}\s+配信\s*", "", p.value(anchor, "."))
        if match and match[1] == slug and title and not title.endswith("を読む"):
            chapters[match[2]] = {"title": title, "url": f"{GANMA}/web/reader/{slug}/{match[2]}/0", "lang": "ja"}
    series = p.value(tree, "//h1")
    if not series or not chapters:
        raise p.SourceError("GANMA! 没有提供公开网页章节")
    return series, chapters


def ganma_read(url):
    path = urlsplit(url).path
    work = re.fullmatch(GANMA_WORK, path)
    slug, requested = (work[1], "") if work else re.fullmatch(GANMA_CHAPTER, path).groups()
    series, chapters = ganma_directory(slug, int(time.time() // 300))
    if not requested:
        return {**directory_item(series, list(chapters.values())), "language": "ja"}
    if requested not in chapters:
        raise p.SourceError("这一话没有出现在 GANMA! 的公开网页目录中")
    target = chapters[requested]["url"]
    tree = p.retry_temporary(p.page, target, redirects=False, max_bytes=6_000_000)
    decoder = json.JSONDecoder()
    chunks = []
    for script in tree.xpath('//script[not(@src)]/text()'):
        if script.startswith("self.__next_f.push("):
            chunk, _ = decoder.raw_decode(script[len("self.__next_f.push("):])
            if len(chunk) > 1 and isinstance(chunk[1], str):
                chunks.append(chunk[1])
    state = "".join(chunks)
    units = re.search(r'"singleModeDisplayUnits":', state)
    count = re.search(r'"storyPageCount":([1-9]\d*)', state)
    if not units or not count:
        raise p.SourceError("GANMA! 网页没有提供这一话的正文")
    rows, _ = decoder.raw_decode(state[units.end():])
    pages = []
    for row in rows:
        address = row.get("url", "")
        match = re.fullmatch(GANMA_IMAGE, urlsplit(address).path) if ganma_image(address) else None
        if row.get("type") != "single_image" or not match or match.groups() != (requested, str(len(pages) + 1)):
            raise p.SourceError("GANMA! 返回的图页与当前章节或页码不符")
        pages.append(address)
    if len(pages) != int(count[1]):
        raise p.SourceError("GANMA! 返回的图页数量与阅读器标注不符")

    def adjacent(name):
        match = re.search(rf'"{name}StoryId":"({UUID})"', state)
        return chapters.get(match[1], {}).get("url", "") if match else ""

    vertical = '"isVerticalOnly":true' in state
    return {**chapter_item(chapters[requested]["title"], series, f"{GANMA}/web/magazine/{slug}", pages,
                           adjacent("previous"), adjacent("next"), layout="scroll" if vertical else ""),
            "language": "ja", "direction": "rtl"}


def nami_image(url):
    parts = urlsplit(url)
    return (parts.scheme == "https" and parts.netloc == "uploads.namicomi.com" and not parts.query
            and not parts.fragment and bool(re.fullmatch(NAMI_IMAGE, parts.path)))


def nami_api(path, **params):
    result = p.retry_temporary(p.api, NAMI_API + path, params=params,
                               redirects=False, timeout=(5, 20), max_bytes=8_000_000)
    if result.get("result") != "ok":
        raise p.SourceError("NamiComi 没有提供公开数据")
    return result


def nami_catalog():
    def batch(offset):
        result = nami_api("/title", limit=100, offset=offset)
        if result["meta"]["offset"] != offset:
            raise p.SourceError("NamiComi 返回的书目分页不符")
        return result

    first = batch(0)
    total = first["meta"]["total"]
    if type(total) is not int or not 1 <= total <= 20_000:
        raise p.SourceError("NamiComi 没有返回有效的书目总数")
    entities = first["data"]
    with ThreadPoolExecutor(max_workers=3) as pool:
        for result in pool.map(batch, range(100, total, 100)):
            entities.extend(result["data"])
    if len({item["id"] for item in entities}) != total:
        raise p.SourceError("NamiComi 书目分页缺失或含有重复记录")
    rows = []
    for item in entities:
        identifier, attrs = item["id"], item["attributes"]
        names = attrs["title"]
        title = names.get("en") or next(iter(names.values()), "")
        slug = attrs["slug"]
        if (not title or not re.fullmatch(NAMI_ID, identifier) or not re.fullmatch(r"[a-zA-Z0-9_-]+", slug)
                or attrs.get("state") != "published"):
            continue
        kind = "comic" if attrs["type"] in NAMI_COMIC_TYPES else "novel" if "novel" in attrs["type"] else "unknown"
        readable = kind == "comic" and attrs.get("contentRating") in NAMI_READER_RATINGS
        rows.append([title, f"{NAMI}/en/title/{identifier}/{slug}", kind, readable, list(names.values()),
                     attrs.get("publicationStatus") == "completed"])
    print(f"NamiComi 公共目录返回 {total:,} 个唯一编号，收录 {len(rows):,}", flush=True)
    return rows


@lru_cache(maxsize=128)
def nami_title(identifier, _cache_window):
    data = nami_api(f"/title/{identifier}")["data"]
    attrs = data["attributes"]
    if (data.get("id") != identifier or attrs.get("type") not in NAMI_COMIC_TYPES or attrs.get("state") != "published"
            or attrs.get("contentRating") not in NAMI_READER_RATINGS):
        raise p.SourceError("NamiComi 没有公开这一作品的漫画图页")
    return attrs


@lru_cache(maxsize=64)
def nami_feed(identifier, _cache_window):
    entries = {}
    seen = set()
    total = None
    for offset in range(0, 2000, 100):
        result = nami_api("/chapter", titleId=identifier, limit=100, offset=offset,
                          **{"order[volume]": "asc", "order[chapter]": "asc"})
        rows, meta = result["data"], result["meta"]
        if meta.get("offset") != offset or total not in (None, meta.get("total")):
            raise p.SourceError("NamiComi 返回的目录分页不符")
        total = meta["total"]
        for row in rows:
            attrs = row["attributes"]
            if row["id"] in seen:
                raise p.SourceError("NamiComi 目录分页含重复章节")
            seen.add(row["id"])
            if (attrs.get("state") == "published" and attrs.get("pages") and not attrs.get("workInProgress")
                    and re.fullmatch(NAMI_ID, row["id"])
                    and any(rel.get("type") == "title" and rel.get("id") == identifier for rel in row["relationships"])):
                entries[row["id"]] = attrs
        if len(seen) == total:
            return entries, len(entries) == total
        if len(rows) != 100:
            break
    raise p.SourceError("NamiComi 没有返回完整的目录分页")


def nami_complete_chapters(attrs, chapters, complete_feed):
    if not complete_feed or attrs.get("publicationStatus") != "completed":
        return []
    original = [row for row in chapters if row["lang"] == attrs["originalLanguage"]]
    if len(original) == 1 and original[0]["number"] in (None, "", "1"):
        return original
    if original and [row["number"] for row in original] == [str(n) for n in range(1, len(original) + 1)]:
        return original
    return []


def nami_read(url):
    path = urlsplit(url).path
    work = re.fullmatch(NAMI_WORK, path)
    locale, identifier = (work or re.fullmatch(NAMI_CHAPTER, path)).groups()
    requested = "" if work else identifier
    if requested:
        metadata = nami_api(f"/chapter/{requested}")["data"]
        identifier = next((rel["id"] for rel in metadata["relationships"] if rel.get("type") == "title"), "")
        if not re.fullmatch(NAMI_ID, identifier):
            raise p.SourceError("NamiComi 没有返回该章节对应的作品")
    cache_window = int(time.time() // 300)
    attrs = nami_title(identifier, cache_window)
    slug = attrs["slug"]
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", slug):
        raise p.SourceError("NamiComi 作品地址无效")
    series_url = f"{NAMI}/{locale}/title/{identifier}/{slug}"
    series = attrs["title"].get(locale) or attrs["title"].get("en") or next(iter(attrs["title"].values()))
    feed, complete_feed = nami_feed(identifier, cache_window)
    chapters = {}
    for key, entry in feed.items():
        number, name = entry.get("chapter"), entry.get("name")
        title = f"第 {number} 话" if number else "特别篇"
        chapters[key] = {"title": f"{title} · {name}" if name else title, "lang": entry["translatedLanguage"],
                         "url": f"{NAMI}/{locale}/chapter/{key}", "number": number,
                         "expected_pages": entry["pages"]}
    if not requested:
        rows = list(chapters.values())
        complete = nami_complete_chapters(attrs, rows, complete_feed)
        return {**directory_item(series, rows), "language": attrs["originalLanguage"],
                "series_url": series_url, "directory_complete": complete_feed,
                "complete_chapters": complete, "complete_directory": bool(complete) and complete == rows}
    if requested not in chapters:
        raise p.SourceError("这一话没有出现在 NamiComi 的公开目录中")
    target = chapters[requested]
    images = nami_api(f"/images/chapter/{requested}", newQualities="true")["data"]
    if images.get("baseUrl") != "https://uploads.namicomi.com" or not re.fullmatch(r"[a-f0-9]{32}", images["hash"]):
        raise p.SourceError("NamiComi 没有返回有效的公开图页地址")
    pages = []
    dimensions = []
    for row in images["medium"]:
        address = f'{images["baseUrl"]}/chapter/{requested}/{images["hash"]}/medium/{row["filename"]}'
        match = re.fullmatch(NAMI_IMAGE, urlsplit(address).path) if nami_image(address) else None
        if not match or match.groups() != (requested, str(len(pages) + 1)):
            raise p.SourceError("NamiComi 图页页码不连续")
        pages.append(address)
        size = re.fullmatch(r"([1-9]\d{0,4})x([1-9]\d{0,4})", row.get("resolution", ""))
        dimensions.append([int(size[1]), int(size[2])] if size else None)
    if len(pages) != feed[requested]["pages"]:
        raise p.SourceError("NamiComi 图页数量与章节标注不符")
    same_language = [row["url"] for row in chapters.values() if row["lang"] == target["lang"]]
    index = same_language.index(target["url"])
    previous = same_language[index - 1] if index else ""
    next_url = same_language[index + 1] if index + 1 < len(same_language) else ""
    return {**chapter_item(target["title"], series, series_url, pages, previous, next_url, layout="scroll"),
            "language": target["lang"], "page_dimensions": dimensions}


def lackadaisy_image(url):
    parts = urlsplit(url)
    return (parts.scheme == "https" and parts.netloc == "lackadaisy.com" and not parts.query
            and not parts.fragment and bool(re.fullmatch(LACKADAISY_IMAGE, parts.path)))


@lru_cache(maxsize=2)
def lackadaisy_directory(_cache_window):
    tree = p.retry_temporary(p.page, LACKADAISY + LACKADAISY_WORK, redirects=False)
    rows = {}
    for anchor in tree.xpath('//main//a[starts-with(@href,"comic.php?comicid=")]'):
        title = p.value(anchor, ".")
        address = source_url(LACKADAISY, anchor.get("href"), LACKADAISY_CHAPTER)
        if title and address:
            number = parse_qs(urlsplit(address).query)["comicid"][0]
            rows[address] = {"title": title, "url": address, "lang": "en", "number": number}
    if not rows:
        raise p.SourceError("Lackadaisy 官网未返回章节目录")
    return rows


def lackadaisy_read(url):
    work = LACKADAISY + LACKADAISY_WORK
    chapters = lackadaisy_directory(int(time.time() // 900))
    if url == work:
        return {**directory_item("Lackadaisy", list(chapters.values())), "language": "en", "public_archive": True}
    if url not in chapters:
        raise p.SourceError("这一页没有出现在 Lackadaisy 官网的档案目录中")
    tree = p.retry_temporary(p.page, url, redirects=False)
    pages = []
    for address in tree.xpath('//main//img[contains(@src,"/comic/")]/@src'):
        address = p.absolute(LACKADAISY, address)
        # The site's old links redirect from www to the canonical host.
        address = address.replace("https://www.lackadaisy.com/", LACKADAISY + "/", 1)
        if not lackadaisy_image(address):
            raise p.SourceError("Lackadaisy 返回的图页地址不符")
        pages.append(address)
    order = list(chapters)
    index = order.index(url)
    previous = order[index - 1] if index else ""
    next_url = order[index + 1] if index + 1 < len(order) else ""
    return {**chapter_item(chapters[url]["title"], "Lackadaisy", work, pages, previous, next_url), "language": "en"}


def directory(source, url, page):
    if page != 1:
        raise p.SourceError("目录页码无效")
    path = urlsplit(url).path
    if source in OFFICIAL_ARCHIVES:
        config = OFFICIAL_ARCHIVES[source]
        return archive_read(source, "https://" + config["host"] + config["work"])
    pattern, reader = {"ganma": (GANMA_WORK, ganma_read), "nami": (NAMI_WORK, nami_read),
                       "lackadaisy": (re.escape(LACKADAISY_WORK), lackadaisy_read)}[source]
    if not re.fullmatch(pattern, path):
        raise p.SourceError("目录地址无效")
    return reader(url)
