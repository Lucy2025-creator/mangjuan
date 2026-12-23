"""Build a compressed title index from publisher sitemaps and a public catalog."""

import csv
import gzip
import io
import json
import re
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from functools import partial
from html import unescape
from itertools import chain
from pathlib import Path
from urllib.parse import unquote, urlsplit

from lxml import etree

import chinese_comics as chinese
import mangataro
import mangaworld
import mghcomics
import webcomics
from dm5_reader import JISU, jisu_results
from providers import (
    DEX, DEX_API, DEX_ONESHOT, DEX_READER_LANGUAGES, DM5, DM5_WORK, JNC, NAVER, NAVER_API, SF_BOOK, WEBTOONS,
    WEBTOON_LOCALES, WUXIA, WUXIA_WORK, SourceError, api, dex_names, fetch, jnovel_cards,
    page, retry_temporary, value, wuxia_entry,
)

ROOT = Path(__file__).resolve().parent
TARGET = ROOT / "catalog.json.gz"
OFFICIAL_COMICS = {
    **{source: partial(chinese.hypergryph_catalog, topic)
       for source, topic in zip(("terra", "talos"), chinese.HYPERGRYPH_TOPICS, strict=True)},
    "bh3": chinese.bh3_catalog,
    "ganma": webcomics.ganma_catalog,
}
GIGA_CATALOGS = {
    "earthstar": ("https://comic-earthstar.com", ("/series", "/oneshot"),
                  "SeriesListItem_title__", "SeriesListItem_author__"),
    "gardo": ("https://comic-gardo.com", ("/series", "/series/completed", "/series/oneshot"),
              "SeriesListItem_series_title__", "SeriesListItem_author__"),
}

FEEDS = {
    **{key: [f"{WEBTOONS}/{locale}/sitemap.xml"] for key, locale in WEBTOON_LOCALES.items()},
    "wuxia": [WUXIA + "/sitemap-novels.xml"],
    "tapas": ["https://tapas.io/sitemap-comic.xml", "https://tapas.io/sitemap-novel.xml"],
    "aozora": ["https://www.aozora.gr.jp/index_pages/list_person_all_extended_utf8.zip"],
    "globalcomix": ["https://globalcomix.com/c/sitemap.xml"],
}

TITLES = {
    "tower-of-god": "Tower of God",
    "tapas/tbate-comic": "The Beginning After the End",
}


def parse_xml(data):
    parser = etree.XMLParser(resolve_entities=False, no_network=True)
    return etree.fromstring(data, parser=parser)


def sitemap(data):
    return [unescape(url.strip()) for url in parse_xml(data).xpath('//*[local-name()="loc"]/text()')]


def title_from_slug(slug):
    return unquote(slug).replace("-", " ").replace("_", " ").strip().title()


def giga_catalog(source):
    base, sections, title_class, author_class = GIGA_CATALOGS[source]
    works = {}
    for section in sections:
        tree = retry_temporary(page, base + section, timeout=(5, 15), redirects=False)
        rows = {}
        for card in tree.xpath('//a[contains(@class,"SeriesListItem_link__") and @href]'):
            title = value(card, f'.//*[contains(@class,"{title_class}")]')
            address = chinese.source_url(base, card.get("href"), r"/episode/\d+")
            if title and address:
                author = value(card, f'.//*[contains(@class,"{author_class}")]')
                rows[address] = [title, address, "comic", author]
        if not rows:
            raise SourceError(f"{base}{section} 没有返回作品目录")
        works.update(rows)
        print(f"{source} {section}: {len(rows)}", flush=True)
    return list(works.values())


def build_index(source, documents):
    if source == "aozora":
        rows = {}
        with zipfile.ZipFile(io.BytesIO(documents[0])) as archive:
            with archive.open("list_person_all_extended_utf8.csv") as table:
                for row in csv.DictReader(io.TextIOWrapper(table, encoding="utf-8-sig")):
                    if row["作品著作権フラグ"] != "なし" or not row["XHTML/HTMLファイルURL"]:
                        continue
                    rows[row["作品ID"]] = [row["作品名"], row["図書カードURL"], "classic",
                                         row["XHTML/HTMLファイルURL"], row["テキストファイルURL"],
                                         f'{row["姓"]}{row["名"]}', row["作品名読み"], row["副題"]]
        return list(rows.values())

    if source == "wuxia":
        urls = [url for url in sitemap(documents[0]) if re.fullmatch(re.escape(WUXIA) + WUXIA_WORK, url)]
        with ThreadPoolExecutor(max_workers=4) as pool:
            return list(pool.map(wuxia_index_row, dict.fromkeys(urls)))

    rows = {}
    for i, data in enumerate(documents):
        for url in sitemap(data):
            parts = urlsplit(url)
            if source in WEBTOON_LOCALES and parts.hostname == "www.webtoons.com":
                match = re.fullmatch(rf"/{WEBTOON_LOCALES[source]}/[\w%-]+/([\w%-]+)/list", parts.path)
                if not match or not re.fullmatch(r"title_no=\d+", parts.query):
                    continue
                slug = match[1]
            elif source == "tapas" and parts.hostname == "tapas.io":
                match = re.fullmatch(r"/series/([^/]+)/?", parts.path)
                if not match:
                    continue
                slug = match[1]
            elif source == "globalcomix" and parts.netloc == "globalcomix.com" and not parts.query:
                match = re.fullmatch(r"/c/([a-z0-9][a-z0-9-]*)/?", parts.path)
                if not match:
                    continue
                slug = match[1]
            else:
                continue
            title = TITLES.get(f"{source}/{slug}", TITLES.get(slug, title_from_slug(slug)))
            if not any(character.isalpha() for character in title):
                continue
            kind = "novel" if source == "tapas" and i == 1 else "comic"
            rows[url] = [title, url, kind]
    return list(rows.values())


def wuxia_index_row(url):
    slug = url.rsplit("/", 1)[1]
    try:
        item = wuxia_entry(page(url, timeout=(5, 12), redirects=False), "novel", slug)
    except SourceError:
        item = {}
    return [item.get("name") or title_from_slug(slug), url, "novel",
            (item.get("authorName") or {}).get("value", ""), (item.get("coverUrl") or {}).get("value", "")]


def download(url):
    for attempt in range(3):
        try:
            return fetch(url, timeout=(8, 24), max_bytes=13_000_000).content
        except SourceError as exc:
            if attempt == 2 or str(exc).startswith(("HTTP 403", "HTTP 429")):
                raise RuntimeError(f"{url}: {exc}") from exc


def naver_index():
    base = f"{NAVER_API}/finished"
    first = json.loads(download(base + "?page=1"))
    last = int(first["pageInfo"]["totalPages"])
    if not 1 <= last <= 500:
        raise RuntimeError("NAVER returned an invalid catalog page count")
    with ThreadPoolExecutor(max_workers=5) as pool:
        pages = pool.map(download, (f"{base}?page={n}" for n in range(2, last + 1)))
        finished = first["titleList"]
        for number, payload in enumerate(pages, start=2):
            section = json.loads(payload)
            if section["pageInfo"]["page"] != number or not section["titleList"]:
                raise RuntimeError(f"NAVER finished catalog missed page {number}")
            finished.extend(section["titleList"])
    current = json.loads(download(f"{NAVER_API}/weekday"))["titleListMap"]
    rows = {}
    for row in [*finished, *(item for day in current.values() for item in day)]:
        title_id = row["titleId"]
        if row["titleName"] and isinstance(title_id, int) and title_id > 0:
            rows[title_id] = [row["titleName"], f"{NAVER}/webtoon/list?titleId={title_id}", "comic",
                              row.get("author") or "", row.get("thumbnailUrl") or ""]
    return list(rows.values())


def jnovel_index():
    rows = {}
    for number in range(1, 201):
        tree = etree.HTML(download(f"{JNC}/series?page={number}"), parser=etree.HTMLParser(encoding="utf-8"))
        cards = jnovel_cards(tree)
        range_text = value(tree, '(//*[contains(@class,"pagination")]//*[contains(@class,"content")]/b)[1]')
        expected = f"{(number - 1) * 10 + 1}-{(number - 1) * 10 + len(cards)}"
        if not cards or range_text != expected or any(card["url"] in rows for card in cards):
            raise SourceError(f"J-Novel Club 第 {number} 页返回了不完整的系列目录")
        rows.update((card["url"], [card["title"], card["url"], card["kind"], card["image"]]) for card in cards)
        next_page = tree.xpath('(//*[contains(@class,"jcaxhW_pagination")])[1]'
                               '/*[@tabindex="0"][.//*[normalize-space(text())="Next"]]')
        if not next_page:
            return list(rows.values())
    raise SourceError("J-Novel Club 系列目录分页超过预期")


def kaobei_index():
    rows = {}
    for path in ("/all/", "/tag/26/"):
        url = chinese.KAOBEI + path
        first = retry_temporary(page, url, redirects=False)
        last = value(first, '//a[normalize-space(.)="尾页"]/@href')
        if not re.fullmatch(r"[1-9]\d{0,2}\.html", last):
            raise SourceError("拷贝漫画没有返回有效的末页")
        count = int(last.split(".")[0])
        seen = set()
        with ThreadPoolExecutor(max_workers=3) as pool:
            pages = pool.map(lambda number: retry_temporary(page, f"{url}{number}.html", redirects=False),
                             range(2, count + 1))
            for number, tree in enumerate(chain((first,), pages), 1):
                cards = chinese.kaobei_titles(tree)
                works = frozenset(card["url"] for card in cards)
                if not works or works in seen:
                    raise SourceError(f"拷贝漫画 {path} 第 {number} 页为空或重复")
                seen.add(works)
                rows.update((card["url"], [card["title"], card["url"], "comic"]) for card in cards)
    return list(rows.values())


def kanman_index(base=chinese.KANMAN):
    catalog = base + "/sort/"
    first = retry_temporary(page, catalog + "all.html", redirects=False)
    last = max((int(match[1]) for href in first.xpath("//a/@href")
                if (match := re.fullmatch(r"all_p([1-9]\d{0,2})\.html", href))), default=0)
    if last < 2:
        raise SourceError(f"{base} 未返回有效的目录页数")
    rows = {}
    with ThreadPoolExecutor(max_workers=3) as pool:
        pages = pool.map(lambda number: retry_temporary(page, f"{catalog}all_p{number}.html", redirects=False),
                         range(2, last + 1))
        seen = set()
        for number, tree in enumerate(chain((first,), pages), 1):
            cards = {url: value(a, ".") for a in tree.xpath('//*[@class="acgn-title"]/a[@href]')
                     if (url := chinese.source_url(base, a.get("href"), chinese.KANMAN_WORK))}
            works = frozenset(cards)
            if not works or works in seen:
                raise SourceError(f"{base} 目录第 {number} 页为空或重复")
            seen.add(works)
            rows.update((url, [title, url, "comic"]) for url, title in cards.items() if title)
    return list(rows.values())


WEB_COMIC_CATALOGS = {
    "dongmanla": chinese.DONGMANLA, "dingmanhua": chinese.DINGMANHUA,
    "wmanhua": chinese.WMANHUA, "manben": chinese.MANBEN, "manwa": chinese.MANWA, "jisu": JISU,
    "wmh1234": chinese.WMH1234, "hipmh": chinese.HIPMH, "gshe": chinese.GSHE, "mh160": chinese.MH160,
    "baozi": chinese.BAOZI, "mangashe": chinese.MANGASHE,
}


def manben_catalog_page(number):
    base = chinese.MANBEN
    data = retry_temporary(api, base + "/pagerdata.ashx", redirects=False, referer=base + "/mh-list/",
                           params={"t": 2, "pageindex": number, "sc": 1, "tsort": 0, "tagid": 0,
                                   "tst": 0, "tarea": 0, "tgroup": 0, "tnm": ""})
    if not isinstance(data, list):
        raise SourceError("漫本没有返回目录列表")
    return [{"title": row["Title"], "url": target} for row in data if row.get("Title")
            and (target := chinese.source_url(base, row.get("Url"), chinese.MANBEN_WORK))]


def web_comic_index(source, limit):
    base = WEB_COMIC_CATALOGS[source]
    if source == "baozi":
        url = base + "/classify"
        first = retry_temporary(page, url, redirects=False)
        total = max((int(match[1]) for href in first.xpath("//a/@href")
                     if (match := re.fullmatch(r"/classify\?page=([1-9]\d*)", href))), default=0)

        def load(number):
            return chinese.baozi_titles(retry_temporary(page, url, params={"page": number}, redirects=False))

        sections = [(chinese.baozi_titles(first), total, load)]
    elif source == "gshe":
        first = retry_temporary(page, base + "/manga", redirects=False)
        total = max((int(match[1]) for href in first.xpath("//a/@href")
                     if (match := re.fullmatch(r"/manga/page/([1-9]\d*)", href))), default=0)

        def load(number):
            return chinese.gshe_titles(retry_temporary(page, f"{base}/manga/page/{number}", redirects=False))

        sections = [(chinese.gshe_titles(first), total, load)]
    elif source == "mh160":
        url = base + "/kanmanhua/all/"
        first = retry_temporary(page, url, redirects=False)
        total = max((int(match[1]) for href in first.xpath("//a/@href")
                     if (match := re.fullmatch(r"([1-9]\d*)\.html", href))), default=0)

        def load(number):
            return chinese.mh160_titles(retry_temporary(page, f"{url}{number}.html", redirects=False))

        sections = [(chinese.mh160_titles(first), total, load)]
    elif source in {"wmh1234", "mangashe"}:
        titles = chinese.mangashe_titles if source == "mangashe" else chinese.wmh1234_titles
        first = retry_temporary(page, base + "/category/", redirects=False)
        total = max((int(match[1]) for url in first.xpath('//*[contains(@class,"pagination")]//a/@href')
                     if (match := re.fullmatch(r"/category/page/([1-9]\d*)", url))), default=0)

        def load(number):
            return titles(retry_temporary(page, f"{base}/category/page/{number}", redirects=False))

        sections = [(titles(first), total, load)]
    elif source == "hipmh":
        def fetch_page(number):
            data = chinese.hipmh_api("/mangas", sort="latest", page=number, per_page=50)
            rows = [{"title": row["title"], "url": target} for row in data["items"]
                    if row.get("title") and row.get("content_rating") == 1
                    and (target := chinese.source_url(base, "/works/" + row["mid"], chinese.HIPMH_WORK))]
            return rows, data["total_pages"]

        def load(number):
            return fetch_page(number)[0]

        first, total = fetch_page(1)
        sections = [(first, total, load)]
    elif source == "manben":
        first = retry_temporary(page, base + "/mh-list/", redirects=False)
        first_rows = chinese.web_comic_titles(base, first)
        low, high = 1, 16
        while high <= 4096 and manben_catalog_page(high):
            low, high = high, high * 2
        if high > 4096:
            raise SourceError("无法确认漫本的末页")
        while high - low > 1:
            middle = (high + low) // 2
            if manben_catalog_page(middle):
                low = middle
            else:
                high = middle
        sections = [(first_rows, low, manben_catalog_page)]
    elif source == "manwa":
        sections = []
        for sort in (-1, 0, 2):
            def load(number, order=sort):
                tree = retry_temporary(page, base + "/booklist", params={"page": number, "sort": order},
                                       redirects=False)
                return chinese.manwa_titles(tree)
            # Deeper pages can return HTTP 500. Search remains live across the site's catalog.
            sections.append((load(1), 200, load))
    elif source == "jisu":
        def load(number):
            route = "/manhua-list/" if number == 1 else f"/manhua-list-p{number}/"
            return jisu_results(retry_temporary(page, base + route, redirects=False))
        low, high = 1, 16
        while high <= 4096 and load(high):
            low, high = high, high * 2
        if high > 4096:
            raise SourceError("无法确认极速漫画总目录末页")
        while high - low > 1:
            middle = (high + low) // 2
            if load(middle):
                low = middle
            else:
                high = middle
        sections = [(load(1), low, load)]
    elif source == "dongmanla":
        sections = []
        for section in ("serial", "finish"):
            path = f"{base}/manhua/{section}/"
            first = retry_temporary(page, path, redirects=False)
            number = max((int(match[1]) for href in first.xpath("//a/@href")
                          if (match := re.fullmatch(r"([1-9]\d*)\.html", href))), default=0)
            def load(index, directory=path):
                tree = retry_temporary(page, f"{directory}{index}.html", redirects=False)
                return chinese.web_comic_titles(base, tree)
            sections.append((chinese.web_comic_titles(base, first), number, load))
    else:
        url = base + "/sort"
        first = retry_temporary(page, url, redirects=False)
        total = (value(first, '//*[@class="pager-input"]/@max') if source == "wmanhua"
                 else value(first, '//*[@class="pagination-info"]').rpartition("/")[2].strip())
        def load(number):
            params = {"page": number, "order": "desc"} if source == "wmanhua" else {"page": number, "category": 0, "tag": 0}
            return chinese.web_comic_titles(base, retry_temporary(page, url, params=params, redirects=False))
        sections = [(chinese.web_comic_titles(base, first), int(total or "0"), load)]

    rows = {}
    for first, total, load in sections:
        if not first or not 1 <= total <= 10000:
            raise SourceError(f"{source} 未返回有效的目录分页")
        numbers = list(range(2, total + 1))
        if 0 < limit < total:
            numbers = sorted({round(1 + i * (total - 1) / max(1, limit - 1))
                              for i in range(1, limit)})
        rows.update((item["url"], [item["title"], item["url"], "comic"]) for item in first)
        skipped = []
        with ThreadPoolExecutor(max_workers=4) as pool:
            for start in range(0, len(numbers), 8):
                batch = {pool.submit(load, n): n for n in numbers[start:start + 8]}
                for result in as_completed(batch):
                    try:
                        cards = result.result()
                        if not cards:
                            raise SourceError("目录页为空")
                    except SourceError as exc:
                        skipped.append(batch[result])
                        if str(exc) in {"HTTP 403", "HTTP 429"}:
                            raise SourceError(f"{source} 目录拒绝访问，停在第 {batch[result]} 页") from exc
                    else:
                        rows.update((item["url"], [item["title"], item["url"], "comic"]) for item in cards)
        print(f"{source} 已收录 {len(numbers) + 1 - len(skipped)}/{total} 页，读取失败页 {sorted(skipped)}", flush=True)
    return list(rows.values())


def zaimanhua_index():
    entries = [url for url in sitemap(download(chinese.ZAIMANHUA + "/sitemap.xml"))
               if re.fullmatch(re.escape(chinese.ZAIMANHUA) + chinese.ZAIMANHUA_WORK, url)]
    urls = list(dict.fromkeys(entries))

    def title_row(url):
        tree = retry_temporary(page, url, timeout=(5, 10), redirects=False)
        title = value(tree, '//meta[@property="og:title"]/@content').split("漫画 ", 1)[0].strip()
        if value(tree, '//meta[@property="og:type"]/@content') != "book" or not title:
            raise SourceError("详情没有返回漫画书名")
        return [title, url, "comic"]

    rows = []
    failures = []
    with ThreadPoolExecutor(max_workers=3) as pool:
        jobs = {pool.submit(title_row, url): url for url in urls}
        for job in as_completed(jobs):
            try:
                rows.append(job.result())
            except SourceError as exc:
                failures.append((jobs[job], str(exc)))
    if failures:
        print(f"再漫画站点地图：{len(rows)}/{len(urls)} 条取得书名，{len(failures)} 条详情失败", flush=True)
    return sorted(rows, key=lambda row: row[1])


def dm5_index():
    maps = []
    for url in sitemap(download(DM5 + "/sitemap.xml")):
        parts = urlsplit(url)
        if parts.netloc == urlsplit(DM5).netloc and re.fullmatch(r"/sitemap_\d+\.xml", parts.path):
            maps.append(DM5 + parts.path)
    if not maps:
        raise SourceError("动漫屋没有返回有效的子目录")

    rows = {}
    with ThreadPoolExecutor(max_workers=3) as pool:
        for address, data in zip(maps, pool.map(download, maps)):
            works = []
            for item in parse_xml(data).xpath("./item"):
                title = value(item, "./key")
                url = chinese.source_url(DM5, value(item, "./display/url"), DM5_WORK)
                if title and url:
                    works.append([title, url, "comic"])
            if not works:
                raise SourceError(f"动漫屋子目录为空：{address}")
            rows.update((row[1], row) for row in works)
    return list(rows.values())


def manhuaren_index(max_pages):
    host = chinese.MANHUAREN
    netloc = urlsplit(host).netloc

    def load(number):
        path = "/manhua-list/" if number == 1 else f"/manhua-list-p{number}/"
        tree = etree.HTML(download(host + path), parser=etree.HTMLParser(encoding="utf-8"))
        if "漫画大全" not in value(tree, "//title"):
            raise SourceError(f"漫画人第 {number} 页未返回漫画目录")
        rows = {}
        for anchor in tree.xpath('//*[@class="manga-list-2-title"]/a[@href]'):
            title = value(anchor, ".")
            href = urlsplit(anchor.get("href"))
            if title and re.fullmatch(DM5_WORK, href.path) and href.netloc in {"", netloc}:
                url = host + href.path
                rows[url] = [title, url, "comic"]
        return rows

    rows = {}
    seen = set()
    with ThreadPoolExecutor(max_workers=3) as pool:
        for start in range(1, max_pages + 1, 12):
            numbers = range(start, min(start + 12, max_pages + 1))
            for number, works in zip(numbers, pool.map(load, numbers)):
                if not works:
                    return list(rows.values())
                keys = frozenset(works)
                if keys in seen:
                    raise SourceError(f"漫画人第 {number} 页重复返回了目录内容")
                seen.add(keys)
                rows.update(works)
    return list(rows.values())


def sf_index():
    urls = [SF_BOOK + "/rank/"]
    pages = [*range(1, 41), *range(100, 1000, 100), *range(1000, 10001, 500)]
    urls.extend(f"{SF_BOOK}/List/default.aspx?PageIndex={number}" for number in pages)
    categories = [f"{SF_BOOK}/List/?tid={category}" for category in range(21, 30)]
    urls.extend(categories)
    netloc = urlsplit(SF_BOOK).netloc
    rows = {}
    with ThreadPoolExecutor(max_workers=3) as pool:
        for address, data in zip(urls, pool.map(download, urls)):
            tree = etree.HTML(data, parser=etree.HTMLParser(encoding="utf-8"))
            works = []
            for anchor in tree.xpath('//a[@href and normalize-space(.)]'):
                href = urlsplit(anchor.get("href"))
                if href.netloc in {"", netloc} and re.fullmatch(r"/Novel/\d+/", href.path):
                    works.append([value(anchor, "."), SF_BOOK + href.path, "novel"])
            if not works:
                if address in categories and value(tree, "//title") == "小说列表-SF轻小说":
                    continue
                raise SourceError(f"菠萝包没有返回公开书目：{address}")
            for row in works:
                rows.setdefault(row[1], row)
    return list(rows.values())


def dex_oneshot_index(languages, year=None):
    query = {"limit": 100, "includedTags[]": DEX_ONESHOT, "status[]": "completed",
             "contentRating[]": "safe", "originalLanguage[]": "ja",
             "availableTranslatedLanguage[]": languages, "order[year]": "asc", "order[createdAt]": "asc"}
    if year:
        query["year"] = year

    def fetch_page(offset):
        for attempt in range(3):
            try:
                return retry_temporary(api, DEX_API + "/manga", params={**query, "offset": offset},
                                       timeout=(5, 12), redirects=False)
            except SourceError as exc:
                if attempt == 2 or str(exc) not in {"HTTP 400", "HTTP 429"}:
                    raise SourceError(f"MangaDex 目录第 {offset // 100 + 1} 页：{exc}") from exc
                time.sleep(1 + attempt)

    first = fetch_page(0)
    total = first["total"]
    if type(total) is not int or not 0 < total <= 10000:
        raise SourceError("MangaDex 单篇漫画目录超出单次可分页范围")
    rows = {}
    identifiers = set()
    failed = []

    def collect(response):
        for item in response["data"]:
            identifier = item["id"]
            attrs = item["attributes"]
            identifiers.add(identifier)
            title, aliases = dex_names(attrs)
            if title:
                rows[identifier] = [title, f"{DEX}/title/{identifier}", "comic", aliases,
                                    str(attrs.get("year") or ""), attrs.get("lastChapter")]

    collect(first)
    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs = {pool.submit(fetch_page, offset): offset for offset in range(100, total, 100)}
        for job in as_completed(jobs):
            try:
                collect(job.result())
            except SourceError:
                failed.append(jobs[job] // 100 + 1)
    if len(identifiers) != total:
        print(f"MangaDex 取得 {len(identifiers)}/{total} 个目录编号，未取得的分页：{sorted(failed)}", flush=True)
    return sorted(rows.values(), key=lambda row: (row[4], row[1])), len(identifiers) == total


def main():
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("sources", nargs="*", metavar="SOURCE")
    parser.add_argument("--dex-japanese-only", action="store_true", help="只收录具有日文原版页面的单篇漫画")
    parser.add_argument("--dex-year", action="append", help="补齐指定年代，可重复指定。none 补齐无年份的记录")
    parser.add_argument("--manhuaren-pages", type=int, default=60, help="漫画人公开总目录的扫描页数")
    parser.add_argument("--web-comic-pages", type=int, default=0,
                        help="每个新漫画目录按页码均匀抽取的页数，0 收录全部分页")
    args = parser.parse_args()
    series = {f"genshin-{locale}": [[title, f"{chinese.GENSHIN}/{locale}/manga", "comic"]]
              for locale, (_, _, title) in chinese.GENSHIN_EDITIONS.items()}
    series.update({f"peppercarrot-{locale}": [[title, f"{chinese.PEPPERCARROT}/{locale}{chinese.PEPPERCARROT_WORK}", "comic"]]
                   for locale, (_, title) in chinese.PEPPERCARROT_EDITIONS.items()})
    series["lackadaisy"] = [["Lackadaisy", webcomics.LACKADAISY + webcomics.LACKADAISY_WORK, "comic"]]
    series.update({key: [[config["title"], "https://" + config["host"] + config["work"], "comic"]]
                   for key, config in webcomics.OFFICIAL_ARCHIVES.items()})
    series.update({key: [[title, f"{mghcomics.base(key)}/manga/{slug}", "comic", list(aliases)]
                         for title, slug, aliases in mghcomics.CHECKED_TITLES] for key in mghcomics.SOURCES})
    series[mangaworld.SOURCE] = [
        ["One Piece", mangaworld.BASE + "/manga/1708/one-piece", "comic"],
        ["One Piece: Roronoa Zoro falls into sea",
         mangaworld.BASE + "/manga/3301/one-piece-roronoa-zoro-falls-into-sea", "comic"],
    ]
    series[mangataro.SOURCE] = [
        ["Tales of Demons and Gods", mangataro.BASE + "/manga/tales-of-demons-and-gods", "comic"],
        ["One Piece", mangataro.BASE + "/manga/one-piece", "comic"],
    ]
    catalogs = [*FEEDS, "nami", "naver", "jnc", "dex", "kaobei", "kanman", "zaimanhua", "dm5", "manhuaren", "sf",
                "aisamanhua", *WEB_COMIC_CATALOGS, *OFFICIAL_COMICS, *GIGA_CATALOGS, *series]
    names = args.sources or catalogs
    if set(names) - set(catalogs):
        parser.error("Unknown catalog. Choose " + ", ".join(catalogs))
    if any(not re.fullmatch(r"\d{4}|none", year) for year in args.dex_year or []):
        parser.error("--dex-year 需要四位年份或 none")
    if args.manhuaren_pages < 1 or args.web_comic_pages < 0:
        parser.error("--manhuaren-pages 应为正整数")
    index = {source: series[source] for source in names if source in series}
    with ThreadPoolExecutor(max_workers=8) as pool:
        feeds = {key: FEEDS[key] for key in names if key in FEEDS}
        maps = {key: pool.submit(download, urls[0]) for key, urls in feeds.items() if key in WEBTOON_LOCALES}
        for key, job in maps.items():
            prefix = re.escape(f"{WEBTOONS}/{WEBTOON_LOCALES[key]}/")
            feeds[key] = [url for url in sitemap(job.result()) if re.fullmatch(prefix + r"sitemap_\d+\.xml", url)]
        pending = {key: [pool.submit(download, url) for url in urls] for key, urls in feeds.items()}
        index.update({source: build_index(source, [job.result() for job in jobs]) for source, jobs in pending.items()})
    if "naver" in names:
        index["naver"] = naver_index()
    if "nami" in names:
        index["nami"] = webcomics.nami_catalog()
    if "jnc" in names:
        index["jnc"] = jnovel_index()
    if "kaobei" in names:
        index["kaobei"] = kaobei_index()
    if "kanman" in names:
        index["kanman"] = kanman_index()
    if "aisamanhua" in names:
        index["aisamanhua"] = kanman_index(chinese.AISAMANHUA)
    for source in GIGA_CATALOGS.keys() & set(names):
        try:
            index[source] = giga_catalog(source)
        except SourceError as exc:
            print(f"{source} 更新失败，保留此前索引。{exc}", flush=True)
    with ThreadPoolExecutor(max_workers=4) as pool:
        official = {source: pool.submit(OFFICIAL_COMICS[source]) for source in names if source in OFFICIAL_COMICS}
        jobs = {pool.submit(web_comic_index, source, args.web_comic_pages): source
                for source in names if source in WEB_COMIC_CATALOGS}
        for job in as_completed(jobs):
            source = jobs[job]
            try:
                index[source] = job.result()
            except SourceError as exc:
                print(f"{source} 更新失败，保留此前索引。{exc}", flush=True)
        for source, job in official.items():
            index[source] = [[row["title"], row["url"], "comic"] for row in job.result()]
    if "zaimanhua" in names:
        index["zaimanhua"] = zaimanhua_index()
    if "dm5" in names:
        index["dm5"] = dm5_index()
    if "manhuaren" in names:
        index["manhuaren"] = manhuaren_index(args.manhuaren_pages)
    if "sf" in names:
        index["sf"] = sf_index()
    complete_dex = True
    if "dex" in names:
        languages = ("ja",) if args.dex_japanese_only else DEX_READER_LANGUAGES
        complete_dex = not (args.dex_japanese_only or args.dex_year)
        dex = []
        for year in args.dex_year or [None]:
            try:
                rows, complete = dex_oneshot_index(languages, year)
            except SourceError as exc:
                print(f"MangaDex {year or '全部年份'}：{exc}", flush=True)
                complete_dex = False
            else:
                dex.extend(rows)
                complete_dex &= complete
        index["dex"] = dex
    if any(not rows for rows in index.values()):
        raise RuntimeError("A catalog was empty. Existing index was preserved.")
    previous = {}
    if TARGET.exists():
        with gzip.open(TARGET, "rt", encoding="utf-8") as archive:
            previous = json.load(archive)
    if not complete_dex:
        index["dex"] = list({row[1]: row for row in previous.get("dex", []) + index["dex"]}.values())
    for source in ("zaimanhua", "dm5", "manhuaren", "sf", "ganma", *WEB_COMIC_CATALOGS):
        if source in index:
            index[source] = list({row[1]: row for row in previous.get(source, []) + index[source]}.values())
    payload = json.dumps({**previous, **index}, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    temporary = TARGET.with_suffix(".tmp")
    temporary.write_bytes(gzip.compress(payload, mtime=0))
    temporary.replace(TARGET)
    for source, rows in index.items():
        print(f"{source}: {len(rows):,}")


if __name__ == "__main__":
    main()
