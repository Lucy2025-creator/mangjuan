"""Search catalogs and read anonymous web chapters from Chinese comics sites."""

import asyncio
import base64
import json
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache, partial
from threading import BoundedSemaphore, local
from urllib.parse import parse_qs, quote, unquote, urlsplit, urlunsplit

import requests

import providers as p
import webview_bridge

ZAIMANHUA = "https://manhua.zaimanhua.com"
ZAIMANHUA_WORK = r"/details/[1-9]\d*"
ZAIMANHUA_CHAPTER = r"/view/[a-zA-Z0-9_-]+/[1-9]\d*/[1-9]\d*"
KANMAN = "https://www.kanman.com"
KANMAN_WORK = r"/[1-9]\d*/"
KANMAN_CHAPTER = KANMAN_WORK + r"[a-zA-Z0-9-]+\.html"
KAOBEI = "https://www.kaobei.org"
KAOBEI_WORK = r"/(?!(?:author|tag|statics|template)/)[a-z0-9]+/[a-z0-9-]+/"
KAOBEI_CHAPTER = KAOBEI_WORK + r"[1-9]\d*\.html"
MANHUAREN = "https://www.manhuaren.com"
MANHUAREN_WORK = p.DM5_WORK + r"|/chapterlist[1-9]\d*/"
MANHUAREN_IMAGE = r"/\d+/\d+/([1-9]\d*)/[A-Za-z0-9_-]+\.(?:jpe?g|png|webp)"
MANHUAREN_SLOTS = BoundedSemaphore(2)
_MANHUAREN_IMAGE_TYPES = {"image/jpeg", "image/png", "image/webp"}
_MANHUAREN_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                 "(KHTML, like Gecko) Chrome/126.0 Safari/537.36")


def _manhuaren_session(browser_cookies, chapter_url):
    """带漫画人站点会话 cookie 的下载会话；CDN 校验 machinekey，缺 cookie 会 404。"""
    session = requests.Session()
    keep = {"ILUSER_MACHINEKEY", "SERVERID"}
    for cookie in browser_cookies or []:
        if cookie.get("name") in keep:
            session.cookies.set(cookie["name"], cookie["value"])
    if not session.cookies.get("ILUSER_MACHINEKEY"):
        # 浏览器会话里没带到 machinekey 时，先访问站点首页补领一次会话 cookie。
        try:
            home = session.get(MANHUAREN + "/", timeout=(4, 8),
                               headers={"User-Agent": _MANHUAREN_UA})
            if home.status_code != 200:
                raise p.SourceError("漫画人站点会话不可用")
        except requests.RequestException as exc:
            raise p.SourceError("漫画人站点会话不可用") from exc
    session.headers.update({"User-Agent": _MANHUAREN_UA, "Referer": chapter_url})
    return session
SF_COMICS = "https://manhua.sfacg.com"
DONGMANLA = "https://www.dongman.la"
DONGMANLA_WORK = r"/manhua/detail/[1-9]\d*/"
DONGMANLA_CHAPTER = r"/manhua/chapter/[1-9]\d*/[1-9]\d*/"
DONGMANLA_IMAGE_FOLDER = r"/[a-z0-9]/[a-zA-Z0-9_-]+/[a-zA-Z0-9_-]+/"
DINGMANHUA = "https://www.dingmanhua.com"
WMANHUA = "https://www.wmanhua.com"
NUMBERED_WORK = r"/comic/[1-9]\d*\.html"
NUMBERED_CHAPTER = r"/chapter/[1-9]\d*-[1-9]\d*\.html"
AISAMANHUA = "https://www.kaimanhua.com"
MANBEN = "https://www.manben.com"
MANBEN_WORK = r"/mh-[a-z0-9-]+/"
MANBEN_CHAPTER = r"/m[1-9]\d*/"
MANBEN_PAGES = ThreadPoolExecutor(max_workers=4)
MANWA = "https://manwa.me"
MANWA_WORK = r"/book/[1-9]\d*"
MANWA_CHAPTER = r"/chapter/[1-9]\d*"
MANWA_IMAGE = r"/static/upload\d*/book/id/[1-9]\d*/[1-9]\d*/[a-zA-Z0-9_-]+\.(?:webp|png|jpe?g)"
MANWA_SLOTS = BoundedSemaphore(2)
WMH1234 = "https://m.wmh1234.com"
WMH1234_READER = "https://reader.hqread.cc"
WMH1234_WORK = NUMBERED_WORK
WMH1234_CHAPTER = r"/comic/[1-9]\d*/[1-9]\d*\.html"
HIPMH = "https://m.hipmh.com"
HIPMH_READER = "https://reader.hipmh.top"
HIPMH_API = "https://hipapi1.s3file.top/v1"
HIPMH_WORK = r"/(?:zh/)?works/[A-Za-z0-9_]+-[a-zA-Z0-9-]+"
HIPMH_CHAPTER = r"/chapter/[A-Za-z0-9_-]{8,128}"
HIPMH_SLOTS = BoundedSemaphore(2)
BAOZI = "https://www.webmota.com"
BAOZI_READER = "https://www.twbzmg.com"
BAOZI_SLUG = r"[a-z0-9][a-z0-9_-]{0,149}"
BAOZI_WORK = rf"/comic/({BAOZI_SLUG})"
BAOZI_CHAPTER = rf"/comic/chapter/({BAOZI_SLUG})/(\d{{1,6}})_(\d{{1,6}})(?:_([2-9]|[1-9]\d))?\.html"
BAOZI_IMAGE = rf"/[sf]comic/({BAOZI_SLUG})/(\d{{1,6}})/(\d{{1,6}})-[a-zA-Z0-9-]+/([1-9]\d*)\.(?:jpe?g|png|webp)"
BZMH = "https://baozimh.org"
BZMH_API = "https://v2.apikk.top"
BZMH_SLUG = r"[a-z0-9][a-z0-9-]{0,149}"
BZMH_WORK = rf"/manga/({BZMH_SLUG})"
BZMH_CHAPTER = rf"/manga/({BZMH_SLUG})/([A-Za-z0-9_-]{{1,64}})"
BZMH_IMAGE = r"/scomic/[a-z0-9-]+/\d+/[A-Za-z0-9_-]+/[1-9]\d*\.(?:webp|png|jpe?g)"
BZMH_IMAGE_HOSTS = {"c-nd2-1.6wm.top", "c-nd3-1.6wm.top"}
BZMH_IN_ALPHA = "_-9876543210abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
BZMH_OUT_ALPHA = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
MANHUAGUI = "https://www.manhuagui.com"
MANHUAGUI_WORK = r"/comic/([1-9]\d{0,8})/"
MANHUAGUI_CHAPTER = MANHUAGUI_WORK + r"[1-9]\d{0,9}\.html"
MANHUAGUI_SLOTS = BoundedSemaphore(2)
DOGEMANGA = "https://dogemanga.com"
DOGEMANGA_ID = r"[A-Za-z0-9_-]{8}"
DOGEMANGA_WORK = rf"/m/{DOGEMANGA_ID}"
DOGEMANGA_CHAPTER = rf"/p/{DOGEMANGA_ID}"
DOGEMANGA_IMAGE = rf"/images/pages/{DOGEMANGA_ID}\.(?:jpe?g|png|webp)"
MANGASHE = "https://www.311s.com"
MANGASHE_WORK = r"/comic_([1-9]\d{0,8})\.html"
MANGASHE_CHAPTER = r"/chapter_([1-9]\d{0,8})_([1-9]\d{0,9})\.html"
MANGASHE_IMAGES = {
    "https://manhua.5um.net": r"/colatj/[a-zA-Z0-9%_.-]+/[\w%-]+/[a-zA-Z0-9_.%-]+\.(?:webp|png|jpe?g)",
    "https://manga.5um.net": r"/prod/\d+/\d+/\d+/[1-9]\d*_[a-f0-9]+\.(?:webp|png|jpe?g)",
}
HYPERGRYPH = "https://comic.hypergryph.com"
HYPERGRYPH_TOPICS = ("terra-historicus", "talos-ii-historicus")
HYPERGRYPH_WORK = r"/(terra-historicus|talos-ii-historicus)/comic/(\d{4})"
HYPERGRYPH_CHAPTER = HYPERGRYPH_WORK + r"/episode/(\d{4})"
HYPERGRYPH_IMAGE = r"/[a-f0-9]{32}/[A-Fa-f0-9]{8}/comic/pic/\d{8}/[a-f0-9]{32}\.(?:png|jpe?g|webp)"
HYPERGRYPH_PAGES = ThreadPoolExecutor(max_workers=6)
HYPERGRYPH_CONNECTIONS = local()
BH3 = "https://comic.bh3.com"
BH3_WORK = r"/book/([1-9]\d{0,7})"
BH3_CHAPTER = BH3_WORK + r"/([1-9]\d{0,5})"
BH3_IMAGE = r"/new_static_v2/comic/book/([1-9]\d{0,7})/([1-9]\d{0,5})/(\d{4,5})\.(?:png|jpe?g|webp)"
GENSHIN = "https://genshin.hoyoverse.com"
GENSHIN_API = "https://sg-public-api-static.hoyoverse.com/content_v2_user/app/a1b1f9d3315447cc/getContentList"
GENSHIN_EDITIONS = {
    "en": ("en-us", "en", "Genshin Impact"),
    "ja": ("ja-jp", "ja", "原神"),
    "zh-tw": ("zh-tw", "hant", "原神"),
    "ko": ("ko-kr", "ko", "원신"),
    "fr": ("fr-fr", "fr", "Genshin Impact"),
    "de": ("de-de", "de", "Genshin Impact"),
    "es": ("es-es", "es", "Genshin Impact"),
    "pt": ("pt-pt", "pt", "Genshin Impact"),
    "ru": ("ru-ru", "ru", "Genshin Impact"),
    "id": ("id-id", "id", "Genshin Impact"),
    "th": ("th-th", "th", "Genshin Impact"),
    "vi": ("vi-vn", "vi", "Genshin Impact"),
}
GENSHIN_WORK = r"/(" + "|".join(GENSHIN_EDITIONS) + r")/manga"
GENSHIN_CHAPTER = GENSHIN_WORK + r"/detail/([1-9]\d{0,7})(?:\?mute=1)?"
GENSHIN_IMAGES = {
    "webstatic.hoyoverse.com": r"/upload/uploadstatic/contentweb/\d{8}/[a-zA-Z0-9_-]+",
    "act-webstatic.hoyoverse.com": r"/upload/contentweb/\d{4}/\d{2}/\d{2}/[a-zA-Z0-9_-]+",
    "fastcdn.hoyoverse.com": r"/content-v2/hk4e/[1-9]\d{0,7}/[a-zA-Z0-9_-]+",
}
PEPPERCARROT = "https://www.peppercarrot.com"
PEPPERCARROT_EDITIONS = {
    "cn": ("zh", "小辣椒与萝卜头"),
    "ja": ("ja", "ペッパー＆キャロット"),
    "en": ("en", "Pepper&Carrot"),
}
PEPPERCARROT_WORK = "/webcomics/peppercarrot.html"
PEPPERCARROT_EPISODE = r"ep([0-9]{2,3})_[a-zA-Z0-9-]+"
PEPPERCARROT_CHAPTER = rf"/webcomic/({PEPPERCARROT_EPISODE})\.html"
PEPPERCARROT_IMAGE = (rf"/0_sources/({PEPPERCARROT_EPISODE})/low-res/"
                      r"(cn|ja|en)_Pepper-and-Carrot_by-David-Revoy_E([0-9]{2,3})P([0-9]{2,3})\.(?:jpg|gif)")
GSHE = "https://m.g-mh.org"
GSHE_WORK = r"/manga/([a-z0-9][a-z0-9-]{0,149})"
MH160 = "https://www.mh160mh.com"
MH160_WORK = r"/kanmanhua/([a-z0-9][a-z0-9-]{0,149})/"
MH160_CHAPTER = MH160_WORK + r"[1-9]\d{0,11}\.html"
MH160_CDN = "https://mhpic7fr.tgmhfc.uk"
MH160_LEGACY_CDN = "https://mhpic6.tgmhfc.uk"
MH160_IMAGE = r"/mh160tuku/[a-z0-9]+/[^/]+/[^/]+/(\d{4,5})\.(?:jpe?g|png|webp)"
TRIAL_CHAPTER = re.compile(r"试[看读阅]|試[看讀閱]|预览|預覽|VIP专享|VIP專享", re.I)


def source_url(base, href, pattern):
    url = p.absolute(base, href)
    if re.fullmatch(re.escape(base) + f"(?:{pattern})", url):
        return url
    return ""


def chapter_item(title, series, series_url, pages, previous="", next_url="", layout=""):
    if not pages or len(set(pages)) != len(pages):
        raise p.SourceError("来源没有提供可读的完整图页列表")
    return {"mode": "image", "title": title, "series": series, "series_url": series_url, "pages": pages,
            "previous": previous, "next": next_url, "layout": layout, "language": "zh", "scope": "chapter"}


def directory_item(title, chapters):
    if not chapters:
        raise p.SourceError("来源没有提供公开章节目录")
    return {"mode": "chapters", "title": title, "chapters": chapters, "language": "zh"}


def chapter_link(title, url):
    return {"title": title, "url": url, "lang": "zh"}


def zaimanhua_search(query):
    url = ZAIMANHUA + "/dynamic/" + quote(query, safe="")
    tree = p.retry_temporary(p.page, url, redirects=False)
    selector = '//a[starts-with(@href,"/details/") and normalize-space(.)]'
    return [p.result(p.value(a, "."), target, "comic")
            for a in tree.xpath(selector)
            if (target := source_url(ZAIMANHUA, a.get("href"), ZAIMANHUA_WORK))]


def zaimanhua_api(route, **params):
    data = p.retry_temporary(p.api, ZAIMANHUA + "/api/v1/comic2/" + route, redirects=False,
                             params={"channel": "pc", "app_name": "zmh", "version": "1.0.0",
                                     "timestamp": int(time.time() * 1000), "uid": 0, **params},
                             referer=ZAIMANHUA + "/", timeout=(5, 10), max_bytes=8_000_000)
    if data.get("errno") != 0 or not isinstance(data.get("data"), dict):
        raise p.SourceError("再漫画没有向匿名用户开放该内容")
    return data["data"]


def zaimanhua_chapters(comic):
    if comic.get("canRead") is not True:
        raise p.SourceError("再漫画没有向匿名用户开放这部作品")
    prefix = f'{ZAIMANHUA}/view/{comic["comicPy"]}/{comic["id"]}/'
    rows = {}
    for group in comic.get("chapterList") or []:
        for episode in reversed(group.get("data") or []):
            url = source_url(ZAIMANHUA, prefix + str(episode["chapter_id"]), ZAIMANHUA_CHAPTER)
            if url and episode.get("is_fee") is False:
                rows.setdefault(url, chapter_link(episode["chapter_title"], url))
    return list(rows.values())


def zaimanhua_read(url):
    if re.fullmatch(re.escape(ZAIMANHUA) + ZAIMANHUA_WORK, url):
        comic_id = int(url.rsplit("/", 1)[1])
        requested_chapter = None
    else:
        _, _, _, comic_id, requested_chapter = urlsplit(url).path.split("/")
        comic_id = int(comic_id)
    comic = zaimanhua_api("comic/detail", id=comic_id)["comicInfo"]
    if comic.get("id") != comic_id:
        raise p.SourceError("再漫画没有返回所请求的漫画")
    chapters = zaimanhua_chapters(comic)
    if requested_chapter is None:
        directory = directory_item(comic["title"], chapters)
        groups = comic.get("chapterList") or []
        status = comic.get("statusTagList") or []
        if len(groups) == 1:
            entries = groups[0].get("data") or []
            directory["complete_directory"] = (len(entries) == len(chapters) and bool(chapters)
                and comic.get("isFee") is False
                and any(tag.get("tagPy") == "yiwanjie" for tag in status)
                and chapters[-1]["url"].rsplit("/", 1)[-1] == str(comic.get("lastUpdateChapterId"))
                and has_complete_sequence(chapters))
        return directory
    chapter_urls = [chapter["url"] for chapter in chapters]
    if url not in chapter_urls:
        raise p.SourceError("这话没有出现在再漫画的公开章节目录中")
    index = chapter_urls.index(url)
    episode = zaimanhua_api("chapter/detail", comic_id=comic_id, chapter_id=requested_chapter)["chapterInfo"]
    if episode.get("comic_id") != comic_id or str(episode.get("chapter_id")) != requested_chapter:
        raise p.SourceError("再漫画没有返回所请求的章节")
    pages = episode.get("page_url")
    if not isinstance(pages, list) or not all(isinstance(page, str) for page in pages):
        raise p.SourceError("再漫画没有提供图页")
    return chapter_item(chapters[index]["title"], comic["title"], f"{ZAIMANHUA}/details/{comic_id}", pages,
                        chapter_urls[index - 1] if index else "",
                        chapter_urls[index + 1] if index + 1 < len(chapters) else "")


def kanman_search(query, base=KANMAN):
    response = p.retry_temporary(p.api, base + "/api/getsortlist/", params={"search_key": query},
                                 referer=base + "/sort/", redirects=False)
    return [p.result(row["comic_name"], f'{base}/{row["comic_id"]}/', "comic",
                     author=row.get("comic_author", ""), image=p.absolute(base, row.get("cover_img", "")))
            for row in response.get("data") or [] if str(row.get("comic_id", "")).isdigit()]


def kanman_read(url, base=KANMAN):
    if re.fullmatch(re.escape(base) + KANMAN_WORK, url):
        try:
            tree = p.retry_temporary(p.page, url, timeout=(5, 10), redirects=False)
        except p.SourceError as exc:
            if str(exc) != "HTTP 301":
                raise
            return kanman_directory_api(url, base)
        prefix = re.escape(url)
        all_links = tree.xpath('//*[contains(concat(" ",normalize-space(@class)," ")," chapter-list ")]'
                               '//li[not(contains(concat(" ",normalize-space(@class)," ")," lock "))]/a[@href]')
        chapters = {}
        for a in all_links:
            target = p.absolute(base, a.get("href"))
            title = p.value(a, ".")
            if title and re.fullmatch(prefix + r"[a-zA-Z0-9-]+\.html", target):
                chapters.setdefault(target, chapter_link(title, target))
        return directory_item(p.value(tree, "//h1"), list(chapters.values()))

    _, comic_id, filename = urlsplit(url).path.split("/")
    episode_id = filename.removesuffix(".html")
    comic, episode = kanman_episode(comic_id, episode_id, url, base)
    pages = episode.get("chapter_img_list")
    if (not isinstance(pages, list) or not all(isinstance(page, str) for page in pages)
            or episode.get("start_num") != 1 or episode.get("end_num") != len(pages)):
        raise p.SourceError("来源没有提供所请求章节的全部图页")
    series_url = f"{base}/{comic_id}/"

    def adjacent(key):
        chapter = comic.get(key) or {}
        address = series_url + str(chapter.get("chapter_newid", "")) + ".html"
        return source_url(base, address, KANMAN_CHAPTER) if chapter.get("price") == 0 else ""

    return chapter_item(episode["chapter_name"], comic["comic_name"], series_url, pages,
                        adjacent("prev_chapter"), adjacent("next_chapter"), layout="scroll")


def kanman_episode(comic_id, episode_id, url, base=KANMAN):
    response = p.retry_temporary(
        p.api, base + "/api/getchapterinfov2", referer=url, timeout=(5, 10), redirects=False,
        params={"comic_id": comic_id, "chapter_newid": episode_id, "isWebp": 1, "quality": 0},
    )
    comic = response.get("data") or {}
    episode = comic.get("current_chapter") or {}
    if response.get("status") != 0 or str(comic.get("comic_id")) != comic_id or episode.get("chapter_newid") != episode_id:
        raise p.SourceError("来源没有返回所请求的章节")
    if (comic.get("is_copyright") != 1 or episode.get("price") != 0 or episode.get("is_vip") != 0
            or episode.get("is_limit_days") != 0):
        raise p.SourceError("这话需要在原站验证访问权限")
    return comic, episode


def kanman_directory_api(url, base=KANMAN):
    comic_id = urlsplit(url).path.strip("/")
    response = p.retry_temporary(p.api, base + "/api/getchapterlist", params={"comic_id": comic_id},
                                 referer=base + "/sort/", timeout=(5, 10), redirects=False)
    chapters = {}
    if response.get("status") == 0 and isinstance(response.get("data"), list):
        for episode in reversed(response["data"]):
            episode_id = str(episode.get("chapter_newid", ""))
            if episode.get("price") == 0 and re.fullmatch(r"[a-zA-Z0-9-]+", episode_id):
                chapters.setdefault(episode_id, chapter_link(episode["chapter_name"], url + episode_id + ".html"))
    if not chapters:
        raise p.SourceError("来源没有提供公开章节目录")
    first = next(iter(chapters))
    comic, _ = kanman_episode(comic_id, first, chapters[first]["url"], base)
    return directory_item(comic["comic_name"], list(chapters.values()))


def kaobei_search(query):
    tree = p.retry_temporary(p.page, KAOBEI + "/statics/search.aspx", params={"key": query}, redirects=False)
    return kaobei_titles(tree)


def kaobei_titles(tree):
    rows = {}
    for a in tree.xpath('//*[@class="title"]/a[@title and normalize-space(.)]'):
        url = source_url(KAOBEI, a.get("href"), KAOBEI_WORK)
        if url:
            rows.setdefault(url, p.result(p.value(a, "."), url, "comic"))
    return list(rows.values())


def kaobei_read(url):
    tree = p.retry_temporary(p.page, url, timeout=(5, 10), redirects=False)
    if re.fullmatch(re.escape(KAOBEI) + KAOBEI_WORK, url):
        chapters = {}
        for a in tree.xpath('//ul[contains(concat(" ",normalize-space(@class)," ")," detail-list-select ")]//a[@href]'):
            target = source_url(KAOBEI, a.get("href"), KAOBEI_CHAPTER)
            if target and target.startswith(url):
                chapters[target] = chapter_link(p.value(a, "."), target)
        return directory_item(p.value(tree, "//title").split("漫画全集")[0], list(reversed(chapters.values())))

    script = "\n".join(tree.xpath("//script[not(@src)]/text()"))
    match = re.search(r'\bqTcms_S_m_murl_e\s*=\s*"([A-Za-z0-9+/=]+)"', script)
    label = re.search(r'\bqTcms_S_m_playm\s*=\s*"([^"\r\n]+)"', script)
    if not match or not label:
        raise p.SourceError("拷贝漫画没有提供公开图页")
    try:
        addresses = base64.b64decode(match[1], validate=True).decode("utf-8").split("$qingtiandy$")
    except ValueError as exc:
        raise p.SourceError("拷贝漫画的图页列表格式无效") from exc
    pages = []
    for address in addresses:
        parts = urlsplit(address)
        if parts.scheme not in {"http", "https"}:
            raise p.SourceError("拷贝漫画没有提供有效图页")
        pages.append(urlunsplit(parts._replace(scheme="https")))
    series_url = url.rsplit("/", 1)[0] + "/"

    def adjacent(name):
        href = p.value(tree, f'//a[contains(concat(" ",normalize-space(@class)," ")," {name} ")]/@href')
        target = source_url(KAOBEI, href, KAOBEI_CHAPTER)
        return target if target.startswith(series_url) else ""

    return chapter_item(label[1], p.value(tree, "//h1"), series_url, pages,
                        adjacent("prevC"), adjacent("nextC"))


def manhuaren_search(query):
    tree = p.retry_temporary(p.page, MANHUAREN + "/search/", params={"title": query}, redirects=False)
    return [p.result(a.get("title"), target, "comic", image=p.cover(a, MANHUAREN))
            for a in tree.xpath('//*[@class="book-list-cover"]/a[@title and @href]')
            if (target := source_url(MANHUAREN, a.get("href"), p.DM5_WORK))]


def manhuaren_image(url, chapter_id=""):
    parts = urlsplit(url)
    path = re.fullmatch(MANHUAREN_IMAGE, parts.path)
    return (parts.scheme == "https" and not parts.fragment
            and bool(re.fullmatch(r"manhua[a-z0-9-]+\.cdndm5\.com", parts.netloc))
            and bool(path and (not chapter_id or path[1] == chapter_id)))


def manhuaren_directory(url):
    tree = p.retry_temporary(p.page, url, timeout=(5, 10), redirects=False)
    chapters = {}
    start = tree.xpath('//a[contains(@class,"detail-bottom-btn") and @title and @href]')
    groups = tree.xpath('//ul[contains(concat(" ",normalize-space(@class)," ")," detail-list-select ")]')
    links = [a for group in groups for a in reversed(group.xpath('.//a[@href]'))]
    bonus = tree.xpath('//a[contains(@class,"detail-list-title-2") and @href]')
    for a in [*start, *links, *bonus]:
        target = source_url(MANHUAREN, a.get("href"), p.DM5_CHAPTER)
        if target:
            title = a.get("title") if a in start else p.value(a, ".")
            chapters.setdefault(target, chapter_link(title, target))
    title = p.series_name(tree).removeprefix("目录_").split("漫画_", 1)[0]
    return directory_item(title, list(chapters.values()))


async def manhuaren_browser(url, playwright):
    options = {"channel": "msedge"} if os.name == "nt" else {}
    async with playwright() as driver:
        browser = await driver.chromium.launch(**options)
        try:
            tab = await browser.new_page()
            chapter_id = re.fullmatch(r"/m(\d+)/", urlsplit(url).path)[1]

            async def allow_source(route):
                parts = urlsplit(route.request.url)
                host = parts.hostname or ""
                if parts.scheme == "https" and (host == "www.manhuaren.com" or host.endswith(".cdndm5.com")):
                    await route.continue_()
                else:
                    await route.abort()

            await tab.route("**/*", allow_source)
            response = await tab.goto(url, wait_until="commit", timeout=14000)
            if response is None or not response.ok or tab.url != url:
                raise p.SourceError("漫画人没有公开显示这一话")
            view = await tab.wait_for_function("""() => {
                const pages = window.newImgs;
                // 漫画人移动端正文图走懒加载，#cp_img img 的 currentSrc 在桌面/无头
                // 环境下可能一直为空；图列表以 window.newImgs 为准，可读性在 Python
                // 侧按会话下载校验，不再要求首张图 currentSrc 对齐。
                if (Array.isArray(pages) && pages.length) {
                    const links = [...document.querySelectorAll('a[href]')];
                    const href = label => links.find(a => a.textContent.trim() === label)?.getAttribute('href') || '';
                    return {pages, title: document.title, directory: href('目录'),
                            previous: href('上一章'), next: href('下一章')};
                }
            }""", timeout=12000)
            data = await view.json_value()
            pages = data["pages"]
            if not 1 <= len(pages) <= 500 or not all(
                isinstance(page, str) and manhuaren_image(page, chapter_id) for page in pages
            ):
                raise p.SourceError("漫画人没有提供有效的图页列表")
            # 漫画人 CDN 校验站点会话 cookie（ILUSER_MACHINEKEY/SERVERID），
            # 浏览器懒加载未必把正文图请求出来；这里把浏览器会话 cookie 带到
            # Python 会话里直接下载，避免依赖路由响应拦截。CDN 在本环境偏慢，
            # 前几页并行下载，只缓存阅读器首屏需要的页，其余保留 URL 由在线回退取。
            session = _manhuaren_session(await tab.context.cookies(), url)
            captures = {}
            total = 0
            capture_limit = min(len(pages), 4)

            def fetch_one(item):
                index, address = item
                try:
                    original = session.get(address, timeout=(5, 12))
                except requests.RequestException:
                    return index, None
                media = original.headers.get("content-type", "").split(";", 1)[0].lower()
                image = original.content
                if original.status_code != 200 or media not in _MANHUAREN_IMAGE_TYPES or len(image) < 200:
                    return index, None
                if len(image) > 18 * 1024 * 1024:
                    raise p.SourceError("漫画人单页图片超过大小限制")
                return index, (media, image)

            with ThreadPoolExecutor(max_workers=4) as pool:
                for index, payload in pool.map(fetch_one, list(enumerate(pages[:capture_limit]))):
                    if payload is None:
                        continue
                    captures[index] = payload
                    total += len(payload[1])
            if total > 64 * 1024 * 1024:
                raise p.SourceError("漫画人这一话超过当前在线图页缓存上限")
            if 0 not in captures:
                # 首图首轮被 CDN 限流/超时，单独再补两次（短间隔），避免偶发抖动判死整话。
                for _ in range(2):
                    _, retry_payload = fetch_one((0, pages[0]))
                    if retry_payload is not None:
                        captures[0] = retry_payload
                        total += len(retry_payload[1])
                        break
                    time.sleep(0.8)
            if 0 not in captures:
                raise p.SourceError("漫画人这一话正文图未能加载")
        finally:
            await browser.close()
    series, _, label = data["title"].partition("漫画_")
    directions = []
    for key in ("previous", "next"):
        link = re.fullmatch(r"javascript:pushHistory\('(/m[1-9]\d*/)'\);", data[key])
        directions.append(MANHUAREN + link[1] if link else "")
    directory = source_url(MANHUAREN, data["directory"], MANHUAREN_WORK)
    return {**chapter_item(label.split(",_", 1)[0] or series, series, directory, pages, *directions),
            "captured_images": captures}


MANHUAREN_BRIDGE_JS = r"""
async function(){
  var sleep = function(ms){ return new Promise(function(r){ setTimeout(r, ms); }); };
  var deadline = Date.now() + 25000;
  var pages = [];
  while (Date.now() < deadline) {
    if (Array.isArray(window.newImgs) && window.newImgs.length) { pages = window.newImgs.slice(); break; }
    await sleep(300);
  }
  var links = [].slice.call(document.querySelectorAll('a[href]'));
  var href = function(label){
    for (var i = 0; i < links.length; i++) {
      if ((links[i].textContent || '').trim() === label) return links[i].getAttribute('href') || '';
    }
    return '';
  };
  return {
    pages: pages,
    title: document.title,
    directory: href('目录'),
    previous: href('上一章'),
    next: href('下一章')
  };
}
"""


def manhuaren_via_bridge(url):
    """手机端：漫画人把全部分页放在 window.newImgs，用 WebView 桥读一次就够。"""
    chapter_id = re.fullmatch(r"/m(\d+)/", urlsplit(url).path)[1]
    out = webview_bridge.fetch(url, MANHUAREN_BRIDGE_JS, timeout_ms=70000)
    if not out.get("ok"):
        raise p.SourceError(f"漫画人页面没读出来：{out.get('error') or '未知原因'}")
    data = out.get("value") or {}
    pages = [page for page in (data.get("pages") or [])
             if isinstance(page, str) and manhuaren_image(page, chapter_id)]
    if not 1 <= len(pages) <= 500:
        raise p.SourceError("漫画人没有提供有效的图页列表")
    series, _, label = (data.get("title") or "").partition("漫画_")
    directions = []
    for key in ("previous", "next"):
        link = re.fullmatch(r"javascript:pushHistory\('(/m[1-9]\d*/)'\);", data.get(key) or "")
        directions.append(MANHUAREN + link[1] if link else "")
    directory = source_url(MANHUAREN, data.get("directory") or "", MANHUAREN_WORK)
    return chapter_item(label.split(",_", 1)[0] or series, series, directory, pages, *directions)


def manhuaren_read(url):
    if re.fullmatch(MANHUAREN_WORK, urlsplit(url).path):
        return manhuaren_directory(url)
    if webview_bridge.available():
        if not MANHUAREN_SLOTS.acquire(timeout=4):
            raise p.SourceError("漫画人的阅读请求较多，请稍后重试")
        try:
            return manhuaren_via_bridge(url)
        finally:
            MANHUAREN_SLOTS.release()
    try:
        from playwright.async_api import Error, async_playwright
    except ImportError as exc:
        raise p.SourceError("漫画人内读需要安装 Playwright") from exc
    if not MANHUAREN_SLOTS.acquire(timeout=4):
        raise p.SourceError("漫画人的阅读请求较多，请稍后重试")
    try:
        return asyncio.run(asyncio.wait_for(manhuaren_browser(url, async_playwright), timeout=60))
    except (Error, TimeoutError) as exc:
        raise p.SourceError("漫画人网页未加载，请重试") from exc
    finally:
        MANHUAREN_SLOTS.release()


def sf_comics_search(query):
    response = p.retry_temporary(p.api, SF_COMICS + "/ajax/common.ashx",
                                 params={"op": "search", "keyword": query}, redirects=False)
    rows = []
    for comic in response.get("data") or []:
        path = urlsplit(comic.get("url") or "").path
        if re.fullmatch(r"/mh/[A-Za-z0-9-]+/?", path):
            rows.append(p.result(comic["clearTitle"], SF_COMICS + path.rstrip("/") + "/", "comic"))
    return rows


def web_comic_titles(base, tree):
    if base == DONGMANLA:
        pattern = DONGMANLA_WORK
        selector = '//a[starts-with(@href,"/manhua/detail/") and normalize-space(.) and not(.//img)]'
        label = "."
    elif base == MANBEN:
        pattern = MANBEN_WORK
        selector = '//*[@class="title"]/a[starts-with(@href,"/mh-")]'
        label = "."
    elif base == WMANHUA:
        pattern = NUMBERED_WORK
        selector = '//a[starts-with(@href,"/comic/") and @class="book"]'
        label = "./h3"
    else:
        pattern = NUMBERED_WORK
        selector = '//a[starts-with(@href,"/comic/") and .//img]'
        label = './/*[contains(concat(" ",normalize-space(@class)," ")," manga-title ")]'
    results = {}
    for anchor in tree.xpath(selector):
        url = source_url(base, anchor.get("href"), pattern)
        title = p.value(anchor, label)
        if url and title:
            background = re.fullmatch(r"background-image:url\('([^']+)'\)", p.value(anchor, "./div/@style"))
            image = background[1] if background else p.value(anchor, ".//img/@data-src")
            results.setdefault(url, p.result(title, url, "comic", image=p.absolute(base, image) or p.cover(anchor, base)))
    return list(results.values())


def web_comic_search(base, query):
    if base == DONGMANLA:
        url, params = DONGMANLA + "/manhua/so/" + quote(query, safe="") + "/", None
    else:
        url, params = base + "/search", {"title" if base == MANBEN else "query": query}
    return web_comic_titles(base, p.retry_temporary(p.page, url, params=params, redirects=False))


def has_complete_sequence(chapters):
    if len(chapters) == 1:
        return bool(re.fullmatch(r"短篇|全[一1][话話卷册冊]", chapters[0]["title"]))
    numbers = set()
    units = set()
    for chapter in chapters:
        label = chapter["title"]
        match = re.match(r"^第?\s*(\d+)\s*([话話回卷])", label)
        if match:
            numbers.add(int(match[1]))
            units.add(match[2].replace("話", "话"))
        elif not re.match(r"^(第?\d+\.\d+[话話回]|番外|附录|附錄|序章|特别篇|特別篇|最终话|最終話|尾声|尾聲)", label):
            return False
    return (len(units) == 1 and numbers <= set(range(len(chapters) + 1))
            and set(range(1, max(numbers) + 1)) <= numbers)


def chapter_neighbour(tree, base, pattern, label):
    return source_url(base, p.value(tree, f'//a[normalize-space(.)="{label}"]/@href'), pattern)


def dongmanla_read(url):
    path = urlsplit(url).path
    if re.fullmatch(DONGMANLA_WORK, path):
        tree = p.retry_temporary(p.page, url, redirects=False)
        prefix = f"/manhua/chapter/{path.split('/')[3]}/"
        published = {}
        for a in tree.xpath('//*[@id="chapterList"]//a[@href]'):
            target = source_url(DONGMANLA, a.get("href"), DONGMANLA_CHAPTER)
            title = p.value(a, ".")
            if target and target.startswith(DONGMANLA + prefix) and title:
                published[target] = chapter_link(title, target)
        chapters = [chapter for chapter in reversed(published.values()) if not TRIAL_CHAPTER.search(chapter["title"])]
        data = directory_item(p.value(tree, "//h1"), chapters)
        count = re.search(r"(\d+)\s*个章节", p.value(tree, '//article[contains(@class,"detail-panel")]'))
        data["complete_directory"] = (p.value(tree, '//*[@class="status-pill"]') == "已完结"
                                      and bool(count) and len(chapters) == int(count[1])
                                      and has_complete_sequence(chapters))
        return data

    tree = p.retry_temporary(p.page, url + "all.html", redirects=False, referer=url)
    series_url = DONGMANLA + "/manhua/detail/" + path.split("/")[3] + "/"
    series = p.value(tree, f'//a[@href="{urlsplit(series_url).path}"]')
    title = p.value(tree, "//h1").removeprefix(series).strip()
    if TRIAL_CHAPTER.search(title):
        raise p.SourceError("原站将这话标为试看")
    pages = tree.xpath('//img[contains(concat(" ",normalize-space(@class)," ")," reader-img ")]/@data-src')
    expected = re.fullmatch(rf"(https://img\.dongman\.la{DONGMANLA_IMAGE_FOLDER})0001(\.[a-z]+(?:\?v=[\w-]+)?)",
                            pages[0]) if pages else None
    if not expected or any(page != f"{expected[1]}{index:04}{expected[2]}" for index, page in enumerate(pages, 1)):
        raise p.SourceError("动漫啦的整话图页编号不连续")
    same_work = rf"/manhua/chapter/{path.split('/')[3]}/[1-9]\d*/"
    return chapter_item(title, series, series_url, pages,
                        chapter_neighbour(tree, DONGMANLA, same_work, "上一章"),
                        chapter_neighbour(tree, DONGMANLA, same_work, "下一章"))


def numbered_directory(base, url, comic_id, tree):
    data = p.retry_temporary(p.api, f"{base}/comic/{comic_id}", payload={}, referer=url, redirects=False)
    rows = (data.get("data") or {}).get("chapters")
    if data.get("code") != 0 or not isinstance(rows, list):
        raise p.SourceError("来源没有返回完整的章节目录")
    ordered = reversed(rows) if base == DINGMANHUA else rows
    chapters = {}
    for row in ordered:
        chapter_id = str(row.get("id", ""))
        title = row.get("chapterName") or ""
        if str(row.get("contentId")) == comic_id and chapter_id.isdigit() and title and not TRIAL_CHAPTER.search(title):
            target = f"{base}/chapter/{comic_id}-{chapter_id}.html"
            chapters[target] = chapter_link(title, target)
    data = directory_item(p.value(tree, "//h1"), list(chapters.values()))
    status_selector = ('//*[contains(@class,"meta-status")]/span' if base == DINGMANHUA
                       else '//*[@class="profile-title"]/span')
    finished = p.value(tree, status_selector) in {"已完结", "完结", "已完結", "完結"}
    count = re.search(r"\d+", p.value(tree, '//*[@id="chapterCount"]'))
    data["complete_directory"] = (finished and len(chapters) == len(rows)
                                  and (base == DINGMANHUA or (bool(count) and int(count[0]) == len(rows)))
                                  and has_complete_sequence(data["chapters"]))
    return data


def numbered_read(base, url):
    tree = p.retry_temporary(p.page, url, redirects=False)
    match = re.fullmatch(r"/(?:comic|chapter)/(\d+)(?:-(\d+))?\.html", urlsplit(url).path)
    comic_id, episode_id = match.groups()
    if not episode_id:
        return numbered_directory(base, url, comic_id, tree)

    script = "\n".join(tree.xpath("//script[not(@src)]/text()"))
    series_url = f"{base}/comic/{comic_id}.html"
    if base == DINGMANHUA:
        count = re.search(r'\bvar num\s*=\s*eval\("([0-9]{1,3})"\)', script)
        root = re.search(r'\bvar pasd\s*=\s*"(https://[^"\s]+/)"', script)
        root = root[1] if root else ""
        heading = p.value(tree, "//h1").split(" - 免费漫画")[0]
        label, _, series = heading.partition(" ")
        previous, next_label = "上一章", "下一章"
    else:
        count = re.search(r"\bvar totalPages\s*=\s*parseInt\('([0-9]{1,3})'\)", script)
        parts = re.search(r"\bvar imgBaseUrl\s*=\s*'(https://[^'\s]+/)'\s*\+\s*\('([^']*)'\s*\|\|\s*'([^']+)'\)\s*\+\s*'/'", script)
        root = parts[1] + quote(parts[2] or parts[3], safe="-_().") + "/" if parts else ""
        label = p.value(tree, "//h1")
        series = p.value(tree, f'//a[@href="/comic/{comic_id}.html" and normalize-space(.)!="返回详情"]')
        previous, next_label = "上一话", "下一话"
    if not count or not root or TRIAL_CHAPTER.search(p.value(tree, "//h1")):
        raise p.SourceError("来源未提供公开的整话图页")
    pages = [f"{root}{index}.webp" for index in range(1, int(count[1]) + 1)]
    pattern = rf"/chapter/{comic_id}-[1-9]\d*\.html"
    return chapter_item(label, series, series_url, pages, chapter_neighbour(tree, base, pattern, previous),
                        chapter_neighbour(tree, base, pattern, next_label))


def manben_read(url):
    tree = p.retry_temporary(p.page, url, redirects=False)
    path = urlsplit(url).path
    if re.fullmatch(MANBEN_WORK, path):
        chapters = {}
        for group in tree.xpath('//*[@id="chapterlistload"]/*[@class="list"]'):
            for anchor in reversed(group.xpath('./a[@href]')):
                target = source_url(MANBEN, anchor.get("href"), MANBEN_CHAPTER)
                title = p.value(anchor, ".")
                if target and title and not TRIAL_CHAPTER.search(title):
                    chapters.setdefault(target, chapter_link(title, target))
        return directory_item(p.value(tree, "//title").split("_", 1)[0], list(chapters.values()))

    series_url = source_url(MANBEN, p.value(tree, '//*[@id="comicTitle"]//a[starts-with(@href,"/mh-")]/@href'), MANBEN_WORK)
    series = p.value(tree, '//*[@id="comicTitle"]//a[starts-with(@href,"/mh-")]')
    title = p.value(tree, '//*[@class="title-comicHeading"]')
    slots = tree.xpath('//*[contains(concat(" ",normalize-space(@class)," ")," myview ")]/ul/li[.//img[starts-with(@id,"mangaImg_")]]')
    if not series_url or not title or TRIAL_CHAPTER.search(title) or not 1 <= len(slots) <= 500:
        raise p.SourceError("漫本未提供公开的章节图页")
    chapter_id = path[2:-1]
    offsets = []
    end = 0
    for slot in slots:
        ids = slot.xpath('.//img[starts-with(@id,"mangaImg_")]/@id')
        start = end
        end += len(ids)
        if len(ids) not in (1, 2) or ids != [f"mangaImg_{i}" for i in range(start + 1, end + 1)]:
            raise p.SourceError("漫本的章节页面编号不连续")
        offsets.append((len(ids), end))
    if end > 500:
        raise p.SourceError("漫本的章节图页超出范围")

    def get_slot(number):
        expected_count, last_page = offsets[number - 1]
        response = p.retry_temporary(p.fetch, MANBEN + "/imageshow.ashx", referer=url, redirects=False,
                                     params={"cid": chapter_id, "page": number, "showtype": 1, "ispre": 0},
                                     max_bytes=32_000)
        match = re.fullmatch(r"\s*var chapterimage\s*=\s*(\{.*\});\s*", response.text)
        if not match:
            raise p.SourceError(f"漫本没有提供第 {last_page} 页")
        data = json.loads(match[1])
        images = data.get("Images")
        root = data.get("ImagePix") or ""
        if (data.get("PageIndex") != last_page or not isinstance(images, list) or len(images) != expected_count
                or not all(isinstance(image, str) and image.startswith("/") for image in images)
                or not re.fullmatch(r"https://[a-z0-9-]+\.cdndm5\.com/\d+/\d+/\d+", root)):
            raise p.SourceError(f"漫本返回的第 {last_page} 页数据不完整")
        return [root + address for address in images]

    pages = [page for batch in MANBEN_PAGES.map(get_slot, range(1, len(slots) + 1)) for page in batch]
    previous = p.value(tree, '//a[.//*[contains(@class,"imgFloat_1")]]/@href')
    next_url = p.value(tree, '//a[.//*[contains(@class,"imgFloat_2")]]/@href')
    return chapter_item(title, series, series_url, pages, source_url(MANBEN, previous, MANBEN_CHAPTER),
                        source_url(MANBEN, next_url, MANBEN_CHAPTER))


def wmh1234_titles(tree):
    rows = {}
    for card in tree.xpath('//a[contains(@class,"comic-card__link")]'):
        target = source_url(WMH1234, card.get("href"), WMH1234_WORK)
        title = p.value(card, './/*[contains(@class,"comic-card__title")]')
        if target and title:
            rows[target] = p.result(title, target, "comic", image=p.value(card, './/img/@data-src'))
    return list(rows.values())


def wmh1234_search(query):
    return wmh1234_titles(p.retry_temporary(p.page, WMH1234 + "/search", params={"key": query}, redirects=False))


def wmh1234_read(url):
    path = urlsplit(url).path
    if re.fullmatch(WMH1234_WORK, path):
        tree = p.retry_temporary(p.page, url, redirects=False)
        comic_id = path.rsplit("/", 1)[-1].split(".")[0]
        pattern = rf"/comic/{comic_id}/[1-9]\d*\.html"
        chapters = {}
        for link in reversed(tree.xpath('//*[@data-mint-chapters]/a[@href]')):
            chapter_url = source_url(WMH1234, link.get("href"), pattern)
            title = p.value(link, ".")
            if chapter_url and title:
                chapters[chapter_url] = chapter_link(title, chapter_url)
        return directory_item(p.value(tree, "//title").removesuffix(" - 漫画1234网"), list(chapters.values()))

    _, _, comic_id, filename = path.split("/")
    chapter_id = filename.split(".")[0]
    response = p.retry_temporary(p.fetch, url, redirects=False, redirect_statuses=(302,))
    if response.status_code == 302:
        target = source_url(WMH1234, response.headers.get("Location"), r"/go/[A-Za-z0-9_-]{8,128}")
        if not target:
            raise p.SourceError("漫画1234未返回有效的公开阅读入口")
        tree = p.retry_temporary(p.page, target, referer=url, redirects=False)
    else:
        tree = p.html.fromstring(response.content, parser=p.html.HTMLParser(encoding="utf-8"))
    reader = source_url(WMH1234_READER, p.value(tree, '//a[normalize-space(.)="点击继续阅读"]/@href'), r"/r/[A-Za-z0-9_-]{8,128}")
    if reader:
        tree = p.retry_temporary(p.page, reader, referer=url, redirects=False)
    section = tree.xpath('//*[@data-mint-reader]')
    if (not section or section[0].get("data-comic-id") != comic_id or section[0].get("data-chapter-id") != chapter_id
            or section[0].get("data-chapter-vip") != "0" or section[0].get("data-chapter-cion") != "0"):
        raise p.SourceError("漫画1234未公开提供这一话的正文")
    pages = section[0].xpath('.//img[contains(concat(" ",normalize-space(@class)," ")," reader-image ")]/@data-src')
    series_url = f"{WMH1234}/comic/{comic_id}.html"
    pattern = rf"/comic/{comic_id}/[1-9]\d*\.html"
    return chapter_item(p.value(tree, "//h1"), p.value(tree, '//*[@class="mint-reader-metadata"]'),
                        series_url, pages, chapter_neighbour(tree, WMH1234, pattern, "上一话"),
                        chapter_neighbour(tree, WMH1234, pattern, "下一话"))


def hipmh_api(route, **params):
    data = p.retry_temporary(p.api, HIPMH_API + route, params=params, referer=HIPMH + "/", redirects=False)
    if data.get("code") != 200 or not isinstance(data.get("data"), dict):
        raise p.SourceError("嬉皮漫画没有返回公开目录数据")
    return data["data"]


def hipmh_search(query):
    data = hipmh_api("/search", q=query, page=1, page_size=20)
    return [p.result(row["title"], target, "comic", aliases=row.get("alt_titles") or [],
                     image=p.absolute("https://cover.s3imgs.top/", row.get("vertical_image_url")))
            for row in data["data"] if row.get("title") and row.get("content_rating") == "safe"
            and (target := source_url(HIPMH, "/works/" + row["id"], HIPMH_WORK))]


def hipmh_directory(url, page):
    if not source_url(HIPMH, url, HIPMH_WORK):
        raise p.SourceError("嬉皮漫画的作品目录地址无效")
    tree = p.retry_temporary(p.page, url, redirects=False)
    mid = p.value(tree, '//*[@id="chapters-config"]/@data-mid')
    if not re.fullmatch(r"[A-Za-z0-9_-]{4,32}", mid):
        raise p.SourceError("嬉皮漫画未公开作品目录")
    data = hipmh_api("/manga/chapters", mid=mid, page=page, per_page=100, order="asc")
    last = data["total_pages"]
    if type(last) is not int or not 1 <= page <= last <= 100:
        raise p.SourceError("嬉皮漫画的目录页码无效")
    chapters = [chapter_link(row.get("title") or f'第 {row["chapter_number"]} 话', target)
                for row in data["items"]
                if (target := source_url(HIPMH_READER, "/chapter/" + row["hid"], HIPMH_CHAPTER))]
    return {**directory_item(p.value(tree, "//h1"), chapters), "pages": list(range(1, last + 1))}


def hipmh_adjacent(href):
    parts = urlsplit(p.absolute(HIPMH, href))
    if parts.netloc != "m.hipmh.com" or parts.path != "/chapter/go":
        return ""
    hid = parse_qs(parts.query).get("hid", [""])[0]
    return source_url(HIPMH_READER, "/chapter/" + hid, HIPMH_CHAPTER)


async def hipmh_browser(url, playwright):
    options = {"channel": "msedge"} if os.name == "nt" else {}
    async with playwright() as driver:
        browser = await driver.chromium.launch(**options)
        try:
            tab = await browser.new_page()

            async def allow_source(route):
                parts = urlsplit(route.request.url)
                if parts.scheme == "https" and (parts.netloc in {"reader.hipmh.top", "hipapi1.s3file.top"}
                        or re.fullmatch(r"hip-(?:tx|cf)-s?1\.s3imgs\.top", parts.netloc)):
                    await route.continue_()
                else:
                    await route.abort()

            await tab.route("**/*", allow_source)
            response = await tab.goto(url, wait_until="domcontentloaded", timeout=12000)
            if not response or not response.ok or tab.url != url:
                raise p.SourceError("嬉皮漫画未公开显示这个章节")
            await tab.wait_for_selector("#chapcontent img.chapter-image[data-src]", state="attached", timeout=14000)
            return await tab.locator('#chapcontent').evaluate("""section => {
                const links = [...document.querySelectorAll('a[href]')];
                const href = labels => links.find(link => labels.includes(link.textContent.trim()))?.href || '';
                return { pages: [...section.querySelectorAll('img.chapter-image')].map(img => img.dataset.src),
                    title: document.title.split(' - ')[0],
                    series: section.dataset.mangaTitle, seriesUrl: section.dataset.mangaPath,
                    previous: href(['上一話', '上一话']), next: href(['下一話', '下一话']) };
            }""")
        finally:
            await browser.close()


def hipmh_read(url):
    if source_url(HIPMH, url, HIPMH_WORK):
        item = hipmh_directory(url, 1)
        item["directory_pages"] = item.pop("pages")
        return item
    use_bridge = webview_bridge.available()
    if not use_bridge:
        try:
            from playwright.async_api import Error, async_playwright
        except ImportError as exc:
            raise p.SourceError("嬉皮漫画内读需要安装 Playwright") from exc
    if not HIPMH_SLOTS.acquire(timeout=4):
        raise p.SourceError("嬉皮漫画阅读请求较多，请稍后重试")
    try:
        if use_bridge:
            out = webview_bridge.fetch(url, webview_bridge.HIPMH_CHAPTER_JS, timeout_ms=45000)
            if not out.get("ok"):
                raise p.SourceError(f"嬉皮漫画页面没读出来：{out.get('error') or '未知原因'}")
            data = out.get("value") or {}
            if not data.get("pages"):
                raise p.SourceError("嬉皮漫画没有加载公开图页，请重试或打开原站")
        else:
            try:
                data = asyncio.run(asyncio.wait_for(hipmh_browser(url, async_playwright), timeout=32))
            except (Error, TimeoutError) as exc:
                raise p.SourceError("嬉皮漫画没有加载公开图页，请重试或打开原站") from exc
    finally:
        HIPMH_SLOTS.release()
    series_url = source_url(HIPMH, data["seriesUrl"], HIPMH_WORK)
    return chapter_item(data["title"] or "漫画章节", data["series"], series_url, data["pages"],
                        hipmh_adjacent(data["previous"]), hipmh_adjacent(data["next"]), layout="scroll")


def manwa_titles(tree):
    items = {}
    for anchor in tree.xpath('//a[@title and starts-with(@href,"/book/")]'):
        target = source_url(MANWA, anchor.get("href"), MANWA_WORK)
        title = anchor.get("title", "").strip()
        if target and title:
            cover = p.absolute(MANWA, p.value(anchor, ".//img/@data-original")) or p.cover(anchor, MANWA)
            items.setdefault(target, p.result(title, target, "comic", image=cover))
    return list(items.values())


def manwa_search(query):
    tree = p.retry_temporary(p.page, MANWA + "/search", params={"keyword": query}, redirects=False)
    return manwa_titles(tree)


async def manwa_images(url, pages, playwright):
    options = {"channel": "msedge"} if os.name == "nt" else {}
    async with playwright() as driver:
        browser = await driver.chromium.launch(**options)
        try:
            tab = await browser.new_page(viewport={"width": 1200, "height": 1300})

            async def allow_source(route):
                address = urlsplit(route.request.url)
                if address.scheme == "https" and address.netloc in {"manwa.me", "mwappimgs.cc"}:
                    await route.continue_()
                else:
                    await route.abort()

            await tab.route("**/*", allow_source)
            response = await tab.goto(url, wait_until="domcontentloaded", timeout=18000)
            if response is None or not response.ok or tab.url != url:
                raise p.SourceError("漫蛙未公开显示这话")
            captures = {}
            size = 0
            for number, address in enumerate(pages, 1):
                selector = f'img.content-img[data-sort="{number}"]'
                await tab.locator(selector).scroll_into_view_if_needed(timeout=8000)
                node = await tab.wait_for_function("""({ selector, address }) => {
                    const img = document.querySelector(selector);
                    if (!img?.complete || img.getAttribute('data-r-src') !== address || img.naturalWidth < 160 ||
                        !(img.currentSrc.startsWith('blob:') || img.currentSrc === address)) return false;
                    const canvas = document.createElement('canvas');
                    canvas.width = img.naturalWidth;
                    canvas.height = img.naturalHeight;
                    if (canvas.width * canvas.height > 30_000_000) return false;
                    canvas.getContext('2d').drawImage(img, 0, 0);
                    return canvas.toDataURL('image/webp', 0.94);
                }""", arg={"selector": selector, "address": address}, timeout=12000)
                encoded = await node.json_value()
                if not encoded.startswith("data:image/webp;base64,"):
                    raise p.SourceError(f"漫蛙第 {number} 页未能显示")
                content = base64.b64decode(encoded.split(",", 1)[1], validate=True)
                size += len(content)
                if not content or len(content) > 18 * 1024 * 1024 or size > 64 * 1024 * 1024:
                    raise p.SourceError("漫蛙的图页超过当前在线缓存限制")
                captures[number - 1] = ("image/webp", content)
            return captures
        finally:
            await browser.close()


def manwa_via_bridge(url, pages):
    """手机 WebView 桥：加载章节→逐页等站点解码→canvas 转 webp 带回。"""
    with webview_bridge.session():
        out = webview_bridge.fetch(url, webview_bridge.MANWA_LOAD_JS, timeout_ms=45000)
        if not out.get("ok") or not (out.get("value") or {}).get("ready"):
            raise p.SourceError("漫蛙页面没有加载出第一页，请重试或打开原站")
        captures = {}
        size = 0
        for number, address in enumerate(pages, 1):
            out = webview_bridge.eval_current(webview_bridge.manwa_page_js(number, address), timeout_ms=25000)
            encoded = out.get("value") if out.get("ok") else ""
            if not isinstance(encoded, str) or not encoded.startswith("data:image/webp;base64,"):
                raise p.SourceError(f"漫蛙第 {number} 页未能显示")
            content = base64.b64decode(encoded.split(",", 1)[1], validate=True)
            size += len(content)
            if not content or len(content) > 18 * 1024 * 1024 or size > 64 * 1024 * 1024:
                raise p.SourceError("漫蛙的图页超过当前在线缓存限制")
            captures[number - 1] = ("image/webp", content)
        return captures


def manwa_read(url):
    tree = p.retry_temporary(p.page, url, redirects=False)
    if re.fullmatch(MANWA_WORK, urlsplit(url).path):
        chapters = {}
        for anchor in tree.xpath('//*[@id="detail-list-select"]//a[@title and @href]'):
            target = source_url(MANWA, anchor.get("href"), MANWA_CHAPTER)
            title = anchor.get("title", "").strip()
            if target and title and not TRIAL_CHAPTER.search(title):
                chapters.setdefault(target, chapter_link(title, target))
        return directory_item(p.value(tree, "//title").removesuffix("-漫蛙漫画"), list(chapters.values()))

    series_url = source_url(MANWA, p.value(tree, '//*[@class="view-fix-top-bar"]//a[starts-with(@href,"/book/")]/@href'),
                            MANWA_WORK)
    series = p.value(tree, '//*[@class="view-fix-top-bar-center-right-book-name"]')
    title = p.value(tree, '//*[@class="view-fix-top-bar-center-right-chapter-name"]')
    images = tree.xpath('//img[contains(concat(" ",normalize-space(@class)," ")," content-img ")]')
    if not series_url or not title or TRIAL_CHAPTER.search(title) or not 1 <= len(images) <= 500:
        raise p.SourceError("漫蛙没有提供可公开阅读的图页")
    pages = []
    chapter_id = urlsplit(url).path.rsplit("/", 1)[1]
    book_id = urlsplit(series_url).path.rsplit("/", 1)[1]
    for number, image in enumerate(images, 1):
        address = image.get("data-r-src") or ""
        if (image.get("data-sort") != str(number)
                or not re.fullmatch(r"https://mwappimgs\.cc" + MANWA_IMAGE + r"(?:\?v=[0-9]+)?", address)
                or f"/book/id/{book_id}/{chapter_id}/" not in address):
            raise p.SourceError("漫蛙没有提供与当前章节匹配的图页列表")
        pages.append(address)
    previous = p.value(tree, '//a[@class="view-fix-bottom-bar-item-menu-prev"]/@href')
    next_url = p.value(tree, '//a[@class="view-fix-bottom-bar-item-menu-next"]/@href')
    item = chapter_item(title, series, series_url, pages, source_url(MANWA, previous, MANWA_CHAPTER),
                        source_url(MANWA, next_url, MANWA_CHAPTER))
    use_bridge = webview_bridge.available()
    if not use_bridge:
        try:
            from playwright.async_api import Error, async_playwright
        except ImportError as exc:
            raise p.SourceError("漫蛙内读需要安装 Playwright") from exc
    if not MANWA_SLOTS.acquire(timeout=4):
        raise p.SourceError("漫蛙阅读请求较多，请稍后重试")
    try:
        if use_bridge:
            item["captured_images"] = manwa_via_bridge(url, pages)
        else:
            try:
                item["captured_images"] = asyncio.run(asyncio.wait_for(manwa_images(url, pages, async_playwright), timeout=100))
            except (Error, TimeoutError) as exc:
                raise p.SourceError("漫蛙网页图页加载超时，请重试或打开原站") from exc
    finally:
        MANWA_SLOTS.release()
    return item


def baozi_search(query):
    tree = p.retry_temporary(p.page, BAOZI + "/search", params={"q": query}, redirects=False)
    return baozi_titles(tree)


def baozi_titles(tree):
    return [p.result(title, url, "comic")
            for anchor in tree.xpath('//a[@class="comics-card__info"]')
            if (title := anchor.get("aria-label"))
            and (url := source_url(BAOZI, anchor.get("href"), BAOZI_WORK))]


def baozi_image(url):
    parts = urlsplit(url)
    return (parts.scheme == "https" and not parts.query and not parts.fragment
            and bool(re.fullmatch(r"s[1-9]\d*(?:-[a-z0-9-]+)?\.bzcdn\.net|s[1-9]\d*\.baozimh\.com", parts.netloc))
            and bool(re.fullmatch(BAOZI_IMAGE, parts.path)))


def baozi_chapter_url(slug, section, number, part=1):
    suffix = f"_{part}" if part > 1 else ""
    return f"{BAOZI_READER}/comic/chapter/{slug}/{section}_{number}{suffix}.html"


def baozi_read(url):
    tree = p.retry_temporary(p.page, url, redirects=False)
    path = urlsplit(url).path
    if work := re.fullmatch(BAOZI_WORK, path):
        prefix = re.escape(f"/user/page_direct?comic_id={work[1]}&section_slot=")
        chapters = {}
        for anchor in tree.xpath('//a[@class="comics-chapters__item"]'):
            slot = re.fullmatch(prefix + r"(\d{1,6})&chapter_slot=(\d{1,6})", anchor.get("href", ""))
            title = p.value(anchor, ".")
            if slot and title and not TRIAL_CHAPTER.search(title):
                target = baozi_chapter_url(work[1], slot[1], slot[2])
                chapters.setdefault((int(slot[1]), int(slot[2])), {"title": title, "url": target, "lang": "hant"})
        return {**directory_item(p.value(tree, "//h1"), [chapters[slot] for slot in sorted(chapters)]),
                "language": "hant"}

    slug, section, number, _ = re.fullmatch(BAOZI_CHAPTER, path).groups()
    heading = p.value(tree, "//h1")
    parts = re.search(r"\s*\(1/([1-9]\d?)\)$", heading)
    count = int(parts[1]) if parts else 1
    series, _, title = heading[:parts.start() if parts else None].partition(" - ")
    if not title or TRIAL_CHAPTER.search(title):
        raise p.SourceError("包子漫画没有提供公开图页")
    image_slug = re.sub(r"_[a-z0-9]{6}$", "", slug)
    pages = {}
    image_folder = ""

    def adjacent(subpage, direction):
        return source_url(BAOZI_READER, p.value(subpage, f'//*[@id="{direction}-chapter"]/@href'), BAOZI_CHAPTER)

    def canonical(target):
        match = re.fullmatch(BAOZI_CHAPTER, urlsplit(target).path)
        return baozi_chapter_url(*match.groups()[:3]) if match and match[1] == slug else ""

    previous = canonical(adjacent(tree, "prev"))
    for part in range(1, count + 1):
        if part > 1:
            tree = p.retry_temporary(p.page, target, redirects=False)
            if not re.fullmatch(re.escape(f"{series} - {title}") + rf"\s*\({part}/{count}\)", p.value(tree, "//h1")):
                raise p.SourceError("包子漫画子页的章节或页码与目录不一致")
        images = tree.xpath('//amp-img[starts-with(@id,"chapter-img-") and @data-src]/@data-src')
        if not images:
            raise p.SourceError("包子漫画章节子页缺少图页")
        for address in images:
            image_path = urlsplit(address).path
            match = re.fullmatch(BAOZI_IMAGE, image_path) if baozi_image(address) else None
            if (not match or match[1] not in (slug, image_slug) or match[2] != section
                    or int(match[3]) not in {int(number), int(number) + 1}):
                raise p.SourceError("包子漫画返回了与当前章节不匹配的图页")
            folder = image_path.rpartition("/")[0]
            if image_folder and folder != image_folder:
                raise p.SourceError("包子漫画同一章节返回了不同的图册")
            image_folder = folder
            page = int(match[4])
            if page in pages and urlsplit(pages[page]).path != image_path:
                raise p.SourceError("包子漫画同一页码返回不同图页")
            pages.setdefault(page, address)
        target = adjacent(tree, "next")
        if part < count and target != baozi_chapter_url(slug, section, number, part + 1):
            raise p.SourceError("包子漫画章节子页不连续")
    if sorted(pages) != list(range(1, len(pages) + 1)):
        raise p.SourceError("包子漫画图页不连续")
    next_url = canonical(target)
    if next_url == url:
        raise p.SourceError("包子漫画章节缺少后续子页")
    scope = "preview" if re.fullmatch(r"预告|預告|预告篇|預告篇", title) else "chapter"
    return {**chapter_item(title, series, f"{BAOZI}/comic/{slug}", [pages[page] for page in sorted(pages)],
                           previous, next_url, layout="scroll"), "language": "hant", "scope": scope}


def bzmh_search(query):
    tree = p.retry_temporary(p.page, BZMH + "/s", params={"q": query}, redirects=False, referer=BZMH + "/")
    rows = []
    seen = set()
    for anchor in tree.xpath('//a[starts-with(@href,"/manga/")]'):
        title = p.value(anchor, ".")
        target = source_url(BZMH, anchor.get("href"), BZMH_WORK)
        if not title or not target or target in seen:
            continue
        seen.add(target)
        rows.append(p.result(title, target, "comic", image=p.cover(anchor, BZMH)))
    return rows


def bzmh_image(url):
    parts = urlsplit(url)
    path = unquote(parts.path)
    return (parts.scheme == "https" and parts.netloc in BZMH_IMAGE_HOSTS
            and not parts.query and not parts.fragment
            and ".." not in path.split("/")
            and bool(re.fullmatch(BZMH_IMAGE, path, re.IGNORECASE)))


def bzmh_api(path, params, referer):
    try:
        data = p.retry_temporary(p.api, BZMH_API + path, params=params, redirects=False,
                                 timeout=(6, 16), max_bytes=6_000_000,
                                 extra_headers={"Accept": "application/json", "Referer": BZMH + "/"})
    except p.SourceError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise p.SourceError("包子漫画接口暂时不可用") from exc
    if not isinstance(data, dict):
        raise p.SourceError("包子漫画接口返回格式异常")
    return data


def bzmh_decode_images(payload):
    if not isinstance(payload, dict):
        raise p.SourceError("包子漫画图页数据格式异常")
    encoded = payload.get("images")
    if (not isinstance(encoded, str) or not encoded.startswith("J7r") or not encoded.endswith("nQ")
            or "kD" not in encoded):
        raise p.SourceError("包子漫画图页数据格式异常")
    body = encoded[3:-2]
    total = len(body) - len("kD") - len("W4s")
    if total < 30:
        raise p.SourceError("包子漫画图页数据不完整")
    tail_size = total // 3
    first_size = (total - tail_size) // 2
    middle_size = total - tail_size - first_size
    if first_size <= 0 or middle_size <= 0 or tail_size <= 0:
        raise p.SourceError("包子漫画图页数据不完整")
    if body[first_size:first_size + 2] != "kD":
        raise p.SourceError("包子漫画图页校验失败")
    check_at = first_size + 2 + middle_size
    if body[check_at:check_at + 3] != "W4s":
        raise p.SourceError("包子漫画图页校验失败")
    first = body[:first_size]
    middle = body[first_size + 2:check_at]
    tail = body[check_at + 3:]
    if len(tail) != tail_size:
        raise p.SourceError("包子漫画图页长度异常")
    combined = tail + first + middle
    chunks = [combined[pos:pos + 7] for pos in range(0, len(combined), 7)]
    transformed = "".join(chunk[::-1] if index % 2 else chunk for index, chunk in enumerate(chunks))
    try:
        mapped = "".join(BZMH_OUT_ALPHA[BZMH_IN_ALPHA.index(char)] for char in transformed)
    except ValueError as exc:
        raise p.SourceError("包子漫画图页编码异常") from exc
    padding = "=" * ((4 - len(mapped) % 4) % 4)
    try:
        rows = json.loads(base64.urlsafe_b64decode(mapped + padding).decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise p.SourceError("包子漫画图页解码失败") from exc
    if not isinstance(rows, list) or not rows:
        raise p.SourceError("包子漫画没有提供公开图页")
    return rows


@lru_cache(maxsize=128)
def bzmh_directory(series_url, _cache_window):
    path = urlsplit(series_url).path
    work = re.fullmatch(BZMH_WORK, path)
    if not work:
        raise p.SourceError("包子漫画作品地址无效")
    tree = p.retry_temporary(p.page, series_url, redirects=False)
    mids = tree.xpath('//*[@id="mangachapters"]/@data-mid')
    mid = str(mids[0]).strip() if mids else ""
    if not mid.isdigit():
        raise p.SourceError("包子漫画没有提供公开章节目录")
    data = bzmh_api("/api/manga/get", {"mid": mid}, series_url)
    info = data.get("data") if data.get("status") else None
    if not isinstance(info, dict) or not isinstance(info.get("chapters"), list):
        raise p.SourceError("包子漫画没有提供公开章节目录")
    slug = str(info.get("slug") or work[1]).strip()
    if not re.fullmatch(BZMH_SLUG, slug):
        slug = work[1]
    series = " ".join(str(info.get("title") or p.value(tree, "//h1") or "").split())
    rows = []
    seen = set()
    for row in info.get("chapters") or []:
        attrs = row.get("attributes") if isinstance(row, dict) else None
        if not isinstance(attrs, dict):
            continue
        chapter_slug = str(attrs.get("slug") or "").strip()
        title = " ".join(str(attrs.get("title") or "").split())
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", chapter_slug) or not title:
            continue
        if TRIAL_CHAPTER.search(title) or "预告" in title or "預告" in title:
            continue
        target = f"{BZMH}/manga/{slug}/{chapter_slug}"
        if target in seen:
            continue
        seen.add(target)
        try:
            order = int(attrs.get("order") or 0)
        except (TypeError, ValueError):
            order = 0
        try:
            chapter_id = int(row.get("id") or 0)
        except (TypeError, ValueError):
            chapter_id = 0
        rows.append((order, chapter_id, target, title))
    if not series or not rows:
        raise p.SourceError("包子漫画没有提供公开章节目录")
    rows.sort(key=lambda item: (item[0], item[1]))
    return series, tuple((target, title) for _, _, target, title in rows)


def bzmh_read(url):
    path = urlsplit(url).path
    if re.fullmatch(BZMH_WORK, path):
        series, entries = bzmh_directory(url, int(time.time() // 900))
        return {**directory_item(series, [chapter_link(title, target) for target, title in entries]),
                "language": "hant"}
    match = re.fullmatch(BZMH_CHAPTER, path)
    if not match:
        raise p.SourceError("包子漫画章节地址无效")
    slug = match[1]
    tree = p.retry_temporary(p.page, url, redirects=False)
    nodes = tree.xpath('//*[@id="chapterContent"]')
    if not nodes:
        raise p.SourceError("包子漫画没有提供这一话的公开图页")
    node = nodes[0]
    mid = str(node.get("data-ms") or "").strip()
    chapter_id = str(node.get("data-cs") or "").strip()
    heading = " ".join(str(node.get("data-ct") or "").split())
    if not mid.isdigit() or not chapter_id.isdigit():
        raise p.SourceError("包子漫画没有提供这一话的公开图页")
    data = bzmh_api("/api/v2/chapter/getinfo", {"m": mid, "c": chapter_id}, url)
    info = (data.get("data") or {}).get("info") if data.get("status") else None
    if not isinstance(info, dict):
        raise p.SourceError("包子漫画没有提供这一话的公开图页")
    if str(info.get("slug") or slug) != slug:
        raise p.SourceError("包子漫画返回了与当前作品不匹配的章节")
    if str(info.get("mid") or mid) != mid:
        raise p.SourceError("包子漫画返回了与当前作品不匹配的章节")
    rows = bzmh_decode_images(info.get("images"))
    try:
        line_number = int((info.get("images") or {}).get("line") or 1)
    except (TypeError, ValueError):
        line_number = 1
    base = "https://c-nd2-1.6wm.top" if line_number == 2 else "https://c-nd3-1.6wm.top"
    pages = []
    orders = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        address = str(row.get("url") or "").strip()
        try:
            order = int(row.get("order") or 0)
        except (TypeError, ValueError):
            order = 0
        if not re.fullmatch(BZMH_IMAGE, address, re.IGNORECASE):
            raise p.SourceError("包子漫画返回了无效图页地址")
        folder_slug = address.split("/")[2] if address.startswith("/scomic/") else ""
        if folder_slug != slug:
            raise p.SourceError("包子漫画返回了与当前作品不匹配的图页")
        page_url = base + quote(address, safe="/-_.~")
        if not bzmh_image(page_url):
            raise p.SourceError("包子漫画返回了不受支持的图页地址")
        if order <= 0 or order in orders:
            raise p.SourceError("包子漫画图页序号异常")
        orders.append(order)
        pages.append((order, page_url))
    if not pages or sorted(orders) != list(range(1, len(pages) + 1)):
        raise p.SourceError("包子漫画图页不连续")
    pages = [page for _, page in sorted(pages)]
    series_url = f"{BZMH}/manga/{slug}"
    try:
        series, entries = bzmh_directory(series_url, int(time.time() // 900))
    except p.SourceError:
        series, entries = str(info.get("mangatitle") or ""), ()
    chapter_urls = [target for target, _ in entries]
    canonical = f"{BZMH}{path}"
    previous = next_url = ""
    if canonical in chapter_urls:
        position = chapter_urls.index(canonical)
        previous = chapter_urls[position - 1] if position > 0 else ""
        next_url = chapter_urls[position + 1] if position + 1 < len(chapter_urls) else ""
    title = " ".join(str(info.get("title") or heading or "").split())
    series = str(info.get("mangatitle") or series or "").strip()
    if not title or not series:
        raise p.SourceError("包子漫画章节信息不完整")
    return {**chapter_item(title, series, series_url, pages, previous, next_url, layout="scroll"),
            "language": "hant"}


def manhuagui_search(query):
    tree = p.retry_temporary(p.page, MANHUAGUI + "/s/" + quote(query, safe="") + ".html", redirects=False)
    return [p.result(title, url, "comic", image=p.cover(anchor, MANHUAGUI))
            for anchor in tree.xpath('//a[@class="bcover" and @title]')
            if (title := anchor.get("title"))
            and (url := source_url(MANHUAGUI, anchor.get("href"), MANHUAGUI_WORK))]


def manhuagui_image(url):
    parts = urlsplit(url)
    path = unquote(parts.path)
    return (parts.scheme == "https" and not parts.fragment
            and bool(re.fullmatch(r"[a-z0-9-]+\.hamreus\.com", parts.netloc))
            and bool(re.fullmatch(r"/ps\d/(?:[^/?#]+/)+[^/?#]+\.(?:jpe?g|png|webp)", path))
            and not {".", ".."}.intersection(path.split("/"))
            and bool(re.fullmatch(r"e=\d{10}&m=[A-Za-z0-9_-]+", parts.query)))


async def manhuagui_pages(url, count, playwright):
    options = {"channel": "msedge"} if os.name == "nt" else {}
    async with playwright() as driver:
        browser = await driver.chromium.launch(**options)
        try:
            tab = await browser.new_page()

            async def route_source(route):
                address = route.request.url
                parts = urlsplit(address)
                if parts.scheme == "https" and (parts.netloc in {"www.manhuagui.com", "cf.mhgui.com"}
                                                or manhuagui_image(address)):
                    await route.continue_()
                else:
                    await route.abort()

            await tab.route("**/*", route_source)
            response = await tab.goto(url, wait_until="domcontentloaded", timeout=16000)
            if not response or not response.ok or tab.url != url:
                raise p.SourceError("漫画柜没有公开显示这一话")
            dropdown = tab.locator("#pageSelect")
            await tab.wait_for_function("document.querySelector('#pageSelect')?.options.length > 0", timeout=10000)
            options = await dropdown.locator("option").evaluate_all("(nodes) => nodes.map(node => node.value)")
            if options != [str(page) for page in range(1, count + 1)]:
                raise p.SourceError("漫画柜章节目录的页数和查看器不同")
            pages = []
            for page in options:
                if page != "1":
                    await dropdown.select_option(page, timeout=6000)
                image = await tab.wait_for_function("""previous => {
                    const image = document.querySelector('#mangaFile');
                    return image?.complete && image.naturalWidth > 0 && image.currentSrc !== previous
                        ? image.currentSrc : false;
                }""", arg=pages[-1] if pages else "", timeout=8000)
                address = await image.json_value()
                if not manhuagui_image(address):
                    raise p.SourceError("漫画柜没有返回预期的图页地址")
                pages.append(address)
            return pages
        finally:
            await browser.close()


def manhuagui_read(url):
    path = urlsplit(url).path
    chapter = re.fullmatch(MANHUAGUI_CHAPTER, path)
    work_path = f"/comic/{chapter[1]}/" if chapter else path
    work_url = MANHUAGUI + work_path
    tree = p.retry_temporary(p.page, work_url, redirects=False)
    series = p.value(tree, "//h1")
    chapters = {}
    pattern = re.escape(work_path) + r"[1-9]\d{0,9}\.html"
    for group in tree.xpath('//div[starts-with(@id,"chapter-list-")]/ul'):
        for anchor in reversed(group.xpath(".//a[@title]")):
            target = source_url(MANHUAGUI, anchor.get("href"), pattern)
            title = anchor.get("title", "").strip()
            count = re.search(r"(\d+)p\s*$", p.value(anchor, "."))
            if target and title and count and not TRIAL_CHAPTER.search(title):
                chapters.setdefault(target, (title, int(count[1])))
    if not chapter:
        return directory_item(series, [chapter_link(title, target) for target, (title, _) in chapters.items()])
    if url not in chapters:
        raise p.SourceError("这一话没有出现在漫画柜的公开目录中")
    title, count = chapters[url]
    if not 1 <= count <= 500:
        raise p.SourceError("漫画柜没有返回有效的章节页数")
    if not MANHUAGUI_SLOTS.acquire(timeout=4):
        raise p.SourceError("漫画柜阅读请求较多，请稍后重试")
    try:
        if webview_bridge.available():
            out = webview_bridge.fetch(url, webview_bridge.MANHUAGUI_PAGES_JS,
                                      timeout_ms=min(240000, 12000 + count * 6000))
            if not out.get("ok"):
                raise p.SourceError(f"漫画柜页面没读出来：{out.get('error') or '未知原因'}")
            value = out.get("value") or {}
            pages = [page for page in (value.get("pages") or []) if manhuagui_image(page)]
            if len(pages) != count:
                raise p.SourceError(f"漫画柜只拿到 {len(pages)}/{count} 页，可稍后重试")
        else:
            try:
                from playwright.async_api import Error, TimeoutError, async_playwright
            except ImportError as exc:
                raise p.SourceError("漫画柜内读需要安装 Playwright") from exc
            try:
                pages = asyncio.run(asyncio.wait_for(manhuagui_pages(url, count, async_playwright), timeout=120))
            except (Error, TimeoutError) as exc:
                raise p.SourceError("漫画柜图页加载超时，请重试或打开原站") from exc
    finally:
        MANHUAGUI_SLOTS.release()
    links = list(chapters)
    position = links.index(url)
    return chapter_item(title, series, work_url, pages, links[position - 1] if position else "",
                        links[position + 1] if position + 1 < len(links) else "")


def dogemanga_search(query):
    tree = p.retry_temporary(p.page, DOGEMANGA + "/", params={"q": query}, redirects=False)
    return [p.result(title, url, "comic")
            for anchor in tree.xpath('//a[contains(@class,"site-card__manga-title")]')
            if (url := source_url(DOGEMANGA, anchor.get("href"), DOGEMANGA_WORK))
            and (title := p.value(anchor, "."))]


def dogemanga_read(url):
    tree = p.retry_temporary(p.page, url, redirects=False, max_bytes=9_000_000)
    series = p.value(tree, '//*[@class="site-navbar__title"]')
    if re.fullmatch(DOGEMANGA_WORK, urlsplit(url).path):
        chapters = {}
        for anchor in tree.xpath('//a[contains(@class,"site-manga-thumbnail__link")]'):
            title = p.value(anchor, ".")
            target = source_url(DOGEMANGA, anchor.get("href"), DOGEMANGA_CHAPTER)
            if title and target and not TRIAL_CHAPTER.search(title):
                chapters.setdefault(target, chapter_link(title, target))
        return directory_item(series, list(reversed(chapters.values())))

    series_url = source_url(DOGEMANGA, p.value(tree, '//*[@class="site-navbar__title"]/@href'), DOGEMANGA_WORK)
    images = tree.xpath('//img[contains(concat(" ",@class," ")," site-reader__image ")]')
    if not images or not series_url:
        raise p.SourceError("漫画狗没有提供公开图页")
    title = re.sub(r"\s*-\s*第\s*1\s*[頁页]\s*$", "", images[0].get("alt", ""))
    pages = []
    chapter_pages = []
    for index, image in enumerate(images):
        page_id = image.get("data-page-id", "")
        address = source_url(DOGEMANGA, image.get("data-page-image-url"), DOGEMANGA_IMAGE)
        expected = f"{DOGEMANGA}/p/{page_id}"
        if (not address or address.rsplit("/", 1)[1].split(".")[0] != page_id
                or image.get("data-page-index") != str(index) or image.get("data-page-url") != expected):
            raise p.SourceError("漫画狗的章节图页序号不连续")
        pages.append(address)
        chapter_pages.append(expected)
    if not title or TRIAL_CHAPTER.search(title) or url not in chapter_pages:
        raise p.SourceError("漫画狗未返回与指定链接对应的公开章节")
    previous = source_url(DOGEMANGA, p.value(tree, '//a[contains(@class,"site-reader__previous-link")]/@href'),
                          DOGEMANGA_CHAPTER)
    next_url = source_url(DOGEMANGA, p.value(tree, '//a[contains(@class,"site-reader__next-link")]/@href'),
                          DOGEMANGA_CHAPTER)
    return chapter_item(title, series, series_url, pages, previous, next_url)


def mangashe_result(card):
    anchor = card.xpath('.//h3/a[@title and @href]')
    if anchor and (url := source_url(MANGASHE, anchor[0].get("href"), MANGASHE_WORK)):
        return p.result(anchor[0].get("title"), url, "comic",
                        author=p.value(card, './/*[@class="comic-author"]'), image=p.cover(card, MANGASHE))
    return None


def mangashe_search(query):
    tree = p.retry_temporary(p.page, MANGASHE + "/search", params={"key": query}, redirects=False)
    return mangashe_titles(tree)


def mangashe_titles(tree):
    return [row for card in tree.xpath('//*[@class="comic-list"]/*[@class="comic-item"]')
            if (row := mangashe_result(card))]


def mangashe_image(url):
    parts = urlsplit(url)
    pattern = MANGASHE_IMAGES.get(f"{parts.scheme}://{parts.netloc}")
    return (bool(pattern and re.fullmatch(pattern, parts.path)) and not parts.query and not parts.fragment
            and not {".", ".."}.intersection(unquote(parts.path).split("/")))


def mangashe_read(url):
    tree = p.retry_temporary(p.page, url, redirects=False)
    path = urlsplit(url).path
    if work := re.fullmatch(MANGASHE_WORK, path):
        chapter_path = rf"/chapter_{work[1]}_[1-9]\d{{0,9}}\.html"
        chapters = {}
        for anchor in tree.xpath('//*[@id="chapter-list"]//a[@href]'):
            title = p.value(anchor, ".")
            target = source_url(MANGASHE, anchor.get("href"), chapter_path)
            if target and title and not TRIAL_CHAPTER.search(title):
                chapters.setdefault(target, chapter_link(title, target))
        return directory_item(p.value(tree, "//h1"), list(chapters.values()))

    work_id = re.fullmatch(MANGASHE_CHAPTER, path)[1]
    series, sep, full_title = p.value(tree, "//title").partition("阅读 - ")
    title = full_title.split(" - ", 1)[0]
    if not sep or not series or not title or TRIAL_CHAPTER.search(title):
        raise p.SourceError("漫画社没有返回公开章节标题")
    pages = []
    for number, img in enumerate(tree.xpath('//img[@class="comic-image"]'), 1):
        address = p.absolute(url, img.get("src"))
        if not mangashe_image(address) or not img.get("alt", "").endswith(f"第{number}张图"):
            raise p.SourceError("漫画社图页编号或地址不符合预期")
        pages.append(address)
    chapter_path = rf"/chapter_{work_id}_[1-9]\d{{0,9}}\.html"
    previous = source_url(MANGASHE, p.value(tree, '//a[contains(text(),"上一章")]/@href'), chapter_path)
    next_url = source_url(MANGASHE, p.value(tree, '//a[contains(text(),"下一章")]/@href'), chapter_path)
    return chapter_item(title, series, f"{MANGASHE}/comic_{work_id}.html", pages, previous, next_url, layout="scroll")


def hypergryph_catalog(topic):
    base = f"{HYPERGRYPH}/{topic}"
    tree = p.retry_temporary(p.page, base + "/", redirects=False)
    for script in tree.xpath('//script/text()'):
        if match := re.search(r"window\.g_initialProps\s*=\s*(\{[^\n]*\});", script):
            props = json.loads(match[1])
            if props["global"]["topicKey"] == topic:
                return [p.result(work["title"], f"{base}/comic/{work['cid']}", "comic", image=work.get("cover") or "",
                                 author=", ".join(work.get("authors") or []), aliases=[work.get("subtitle")])
                        for work in props["comic"]["comicList"]
                        if re.fullmatch(r"\d{4}", work.get("cid", "")) and work.get("title")]
    raise p.SourceError("鹰角记事社没有返回作品目录")


def hypergryph_api(path, params=None, session=None):
    data = p.retry_temporary(p.api, HYPERGRYPH + "/api/comic/" + path, redirects=False, params=params, session=session)
    if not isinstance(data.get("data"), dict):
        raise p.SourceError("鹰角记事社没有提供公开章节信息")
    return data["data"]


def hypergryph_read(url):
    path = urlsplit(url).path
    topic, comic_id, episode = re.fullmatch(HYPERGRYPH_WORK + r"(?:/episode/(\d{4}))?", path).groups()
    series_url = f"{HYPERGRYPH}/{topic}/comic/{comic_id}"
    work = hypergryph_api(comic_id)
    if work.get("cid") != comic_id:
        raise p.SourceError("鹰角记事社未返回所请求的作品")
    series = work["title"]
    chapters = {}
    for row in reversed(work["episodes"]):
        if re.fullmatch(r"\d{4}", row.get("cid", "")):
            title = " ".join(filter(None, (row.get("shortTitle"), row.get("title"))))
            chapters[f"{series_url}/episode/{row['cid']}"] = title
    if not episode:
        return directory_item(series, [chapter_link(title, target) for target, title in chapters.items()])
    if url not in chapters:
        raise p.SourceError("这一话没有出现在鹰角记事社的公开目录中")
    episode_path = f"{comic_id}/episode/{episode}"
    count = len(hypergryph_api(episode_path)["pageInfos"])
    if not 1 <= count <= 500:
        raise p.SourceError("鹰角记事社没有提供有效的章节页数")

    def page_address(number):
        if not hasattr(HYPERGRYPH_CONNECTIONS, "session"):
            HYPERGRYPH_CONNECTIONS.session = requests.Session()
        row = hypergryph_api(episode_path + "/page", {"pageNum": number}, HYPERGRYPH_CONNECTIONS.session)
        address = source_url("https://res01.hycdn.cn", row.get("url"), HYPERGRYPH_IMAGE)
        if row.get("pageNum") != number or not address:
            raise p.SourceError("鹰角记事社未返回对应序号的原图")
        return address

    pages = list(HYPERGRYPH_PAGES.map(page_address, range(1, count + 1)))
    links = list(chapters)
    position = links.index(url)
    layout = "scroll" if (work.get("readConfig") or {}).get("displayDirection") == "vertical" else ""
    return chapter_item(chapters[url], series, series_url, pages, links[position - 1] if position else "",
                        links[position + 1] if position + 1 < len(links) else "", layout=layout)


def bh3_catalog():
    tree = p.retry_temporary(p.page, BH3 + "/book", redirects=False)
    results = []
    for anchor in tree.xpath('//a[contains(@href,"enterBookApp")]'):
        match = re.search(r",\s*'(" + BH3_WORK + r")'\)$", anchor.get("href", ""))
        title = p.value(anchor, './/*[@class="container-title"]')
        if title and match:
            results.append(p.result(title, BH3 + match[1], "comic", image=p.cover(anchor, BH3)))
    return results


def bh3_read(url):
    work_id, requested = re.fullmatch(BH3_WORK + r"(?:/([1-9]\d{0,5}))?", urlsplit(url).path).groups()
    series_url = f"{BH3}/book/{work_id}"
    series_tree = p.retry_temporary(p.page, series_url, redirects=False)
    series = p.value(series_tree, '//*[@class="title"]')
    data = p.retry_temporary(p.api, series_url + "/get_chapter", redirects=False)
    if not series or not isinstance(data, list):
        raise p.SourceError("崩坏3官方站没有返回章节目录")
    chapters = {}
    for row in reversed(data):
        episode = row.get("chapterid", "")
        title = row.get("title", "")
        if (row.get("bookid") == work_id and re.fullmatch(r"[1-9]\d{0,5}", episode)
                and title and row.get("page", "").isdigit() and not TRIAL_CHAPTER.search(title)):
            chapters[episode] = title, int(row["page"])
    if not requested:
        item = directory_item(series, [chapter_link(title, f"{series_url}/{episode}")
                                       for episode, (title, _) in chapters.items()])
        titles = [title for title, _ in chapters.values()]
        item["complete_directory"] = len(chapters) == len(data) and (
            titles == ["短篇"] or any(re.match(r"^(?:最终|最終|完结|完結)[话話章]", title) for title in titles))
        return item
    if requested not in chapters:
        raise p.SourceError("这一话没有出现在崩坏3官方站的公开目录中")
    title, count = chapters[requested]
    tree = p.retry_temporary(p.page, url, redirects=False)
    pages = []
    for number, node in enumerate(tree.xpath('//img[contains(concat(" ",@class," ")," comic_img ")]'), 1):
        address = source_url("https://act-webstatic.mihoyo.com", node.get("data-original"), BH3_IMAGE)
        match = re.fullmatch(BH3_IMAGE, urlsplit(address).path) if address else None
        if not match or match[1] != work_id or match[2] != requested or int(match[3]) != number:
            raise p.SourceError("崩坏3官方站的章节图页不连续")
        pages.append(address)
    if len(pages) != count:
        raise p.SourceError("崩坏3官方站的原图与目录页数不一致")
    order = list(chapters)
    pos = order.index(requested)
    return chapter_item(title, series, series_url, pages, f"{series_url}/{order[pos - 1]}" if pos else "",
                        f"{series_url}/{order[pos + 1]}" if pos + 1 < len(order) else "")


def genshin_image(url):
    parts = urlsplit(url)
    pattern = GENSHIN_IMAGES.get(parts.netloc)
    return (parts.scheme == "https" and not parts.query and not parts.fragment and pattern is not None
            and bool(re.fullmatch(pattern + r"\.(?:png|jpe?g|webp)", parts.path)))


@lru_cache(maxsize=24)
def genshin_episodes(locale, _cache_window):
    chapter_rows = {}
    total = None
    for number in range(1, 11):
        response = p.retry_temporary(p.api, GENSHIN_API, redirects=False, max_bytes=4_000_000,
                                     params={"iAppId": 32, "iChanId": 401, "iPageSize": 20, "iPage": number,
                                             "sLangKey": GENSHIN_EDITIONS[locale][0], "iOrder": 6})
        data = response.get("data") or {}
        count, rows = data.get("iTotal"), data.get("list")
        if (response.get("retcode") != 0 or type(count) is not int or not 1 <= count <= 200
                or total not in (None, count) or not isinstance(rows, list) or not rows):
            raise p.SourceError("原神官网没有返回完整的公开章节目录")
        total = count
        for row in rows:
            identifier = str(row.get("iInfoId", ""))
            title = (row.get("sTitle") or "").strip()
            if (not re.fullmatch(r"[1-9]\d{0,7}", identifier) or identifier in chapter_rows
                    or "401" not in (row.get("sChanId") or ()) or not title):
                raise p.SourceError("原神官网章节目录含无效记录")
            chapter_rows[identifier] = (title, row.get("sExt"))
        if len(chapter_rows) == total:
            return tuple(chapter_rows.items())
        if len(chapter_rows) > total:
            break
    raise p.SourceError("原神官网返回的章节数量与目录不一致")


def genshin_read(url):
    parts = urlsplit(url)
    locale, requested = re.fullmatch(GENSHIN_WORK + r"(?:/detail/([1-9]\d{0,7}))?", parts.path).groups()
    _, language, series = GENSHIN_EDITIONS[locale]
    series_url = f"{GENSHIN}/{locale}/manga"
    episodes = dict(genshin_episodes(locale, int(time.time() // 1800)))
    links = {key: f"{series_url}/detail/{key}?mute=1" for key in episodes}
    if not requested:
        return {**directory_item(series, [{"title": title, "url": links[key], "lang": language}
                                          for key, (title, _) in episodes.items()]), "language": language}
    if requested not in episodes:
        raise p.SourceError("这一话没有出现在该语言版本的官方公开目录中")
    title, metadata = episodes[requested]
    try:
        rows = json.loads(metadata)["401_0"]
        pages = [row["url"] for row in rows if row.get("status") in (None, "success")]
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        raise p.SourceError("原神官网没有返回有效的图页列表") from exc
    if len(pages) != len(rows) or not all(isinstance(page, str) and genshin_image(page) for page in pages):
        raise p.SourceError("原神官网图页地址或数量不符合预期")
    order = list(links)
    position = order.index(requested)
    previous = links[order[position - 1]] if position else ""
    next_url = links[order[position + 1]] if position + 1 < len(order) else ""
    return {**chapter_item(title, series, series_url, pages, previous, next_url), "language": language}


def peppercarrot_image(url):
    parts = urlsplit(url)
    return (parts.scheme == "https" and parts.netloc == "www.peppercarrot.com"
            and not parts.query and not parts.fragment and bool(re.fullmatch(PEPPERCARROT_IMAGE, parts.path)))


@lru_cache(maxsize=12)
def peppercarrot_directory(locale, _cache_window):
    tree = p.retry_temporary(p.page, f"{PEPPERCARROT}/{locale}{PEPPERCARROT_WORK}", redirects=False)
    pattern = f"/{locale}" + PEPPERCARROT_CHAPTER
    chapters = {}
    for anchor in tree.xpath('//a[contains(@href,"/webcomic/ep")]'):
        title = p.value(anchor, ".")
        target = source_url(PEPPERCARROT, anchor.get("href"), pattern)
        if title and target:
            number = int(re.fullmatch(pattern, urlsplit(target).path)[2])
            chapters[number] = {"title": title, "url": target, "lang": PEPPERCARROT_EDITIONS[locale][0]}
    if not chapters or sorted(chapters) != list(range(1, max(chapters) + 1)):
        raise p.SourceError("Pepper&Carrot 官网的章节目录有缺话")
    return tuple(chapters[number] for number in sorted(chapters))


def peppercarrot_read(url):
    _, locale, path = urlsplit(url).path.split("/", 2)
    language, series = PEPPERCARROT_EDITIONS[locale]
    series_url = f"{PEPPERCARROT}/{locale}{PEPPERCARROT_WORK}"
    chapters = peppercarrot_directory(locale, int(time.time() // 1800))
    if url == series_url:
        return {**directory_item(series, list(chapters)), "language": language}
    episode, number = re.fullmatch(PEPPERCARROT_CHAPTER, "/" + path).groups()
    index = int(number) - 1
    if not 0 <= index < len(chapters) or chapters[index]["url"] != url:
        raise p.SourceError("这一话没有出现在该语种的官网目录中")
    tree = p.retry_temporary(p.page, url, redirects=False)
    pages = []
    for img in tree.xpath('//div[contains(concat(" ",normalize-space(@class)," ")," webcomic-page ")]//img'):
        address = p.absolute(PEPPERCARROT, img.get("src"))
        match = re.fullmatch(PEPPERCARROT_IMAGE, urlsplit(address).path) if peppercarrot_image(address) else None
        if not match or match.groups()[:4] != (episode, number, locale, number) or int(match[5]) != len(pages):
            raise p.SourceError("Pepper&Carrot 官网返回了不连续或语种不符的图页")
        pages.append(address)
    previous = chapters[index - 1]["url"] if index else ""
    next_url = chapters[index + 1]["url"] if index + 1 < len(chapters) else ""
    title = chapters[index]["title"] + " · David Revoy"
    return {**chapter_item(title, series, series_url, pages, previous, next_url, layout="scroll"), "language": language}


def gshe_titles(tree):
    selector = '//*[contains(concat(" ",normalize-space(@class)," ")," cardlist ")]//a[@href]'
    return [p.result(title, target, "comic") for anchor in tree.xpath(selector)
            if (title := p.value(anchor, "."))
            and (target := source_url(GSHE, anchor.get("href"), GSHE_WORK))]


def mh160_titles(tree):
    selector = '//*[contains(concat(" ",normalize-space(@class)," ")," mh-search-list ")]//h4/a[@href]'
    return [p.result(title, target, "comic") for anchor in tree.xpath(selector)
            if (title := p.value(anchor, "."))
            and (target := source_url(MH160, anchor.get("href"), MH160_WORK))]


def mh160_image(url):
    parts = urlsplit(url)
    path = unquote(parts.path)
    return (parts.scheme == "https" and parts.netloc in {"mhpic7fr.tgmhfc.uk", "mhpic6.tgmhfc.uk"}
            and not parts.query and not parts.fragment and not {".", ".."}.intersection(path.split("/"))
            and bool(re.fullmatch(MH160_IMAGE, path)))


@lru_cache(maxsize=128)
def mh160_directory(series_url, _cache_window):
    tree = p.retry_temporary(p.page, series_url, redirects=False)
    series = p.value(tree, '//meta[@property="og:novel:book_name"]/@content').removesuffix("漫画")
    pattern = re.escape(urlsplit(series_url).path) + r"[1-9]\d{0,11}\.html"
    chapters = {}
    selector = '//ul[starts-with(@id,"mh-chapter-list-")]//a[@href]'
    for anchor in reversed(tree.xpath(selector)):
        title = p.value(anchor, ".")
        target = source_url(MH160, anchor.get("href"), pattern)
        if target and title and not (TRIAL_CHAPTER.search(title) or "预告" in title or "預告" in title):
            chapters.setdefault(target, title)
    if not series or not chapters:
        raise p.SourceError("漫画160没有提供公开章节目录")
    return series, tuple(chapters.items())


def mh160_read(url):
    path = urlsplit(url).path
    work = re.fullmatch(MH160_WORK, path)
    slug = (work or re.fullmatch(MH160_CHAPTER, path))[1]
    series_url = f"{MH160}/kanmanhua/{slug}/"
    series, entries = mh160_directory(series_url, int(time.time() // 900))
    if work:
        return directory_item(series, [chapter_link(title, target) for target, title in entries])
    chapters = dict(entries)
    if url not in chapters:
        raise p.SourceError("该章节没有出现在漫画160的公开正文目录中")
    tree = p.retry_temporary(p.page, url, redirects=False)
    script = next((text for text in tree.xpath("//script/text()") if "var qTcms_Cur=" in text), "")
    current = re.search(r'var qTcms_Cur="([^"]+)";', script)
    identifier = re.search(r'var qTcms_S_p_id="([1-9]\d{0,11})";', script)
    images = re.search(r'var qTcms_S_m_murl_e="([A-Za-z0-9+/=]+)";', script)
    if not current or current[1] != path or not identifier or not images:
        raise p.SourceError("漫画160没有返回对应章节的图页")
    try:
        addresses = base64.b64decode(images[1], validate=True).decode("utf-8").split("$qingtiandy$")
    except ValueError as exc:
        raise p.SourceError("漫画160无法读取章节图页列表") from exc
    pages = []
    folder = addresses[0].rpartition("/")[0]
    cdn = MH160_CDN if int(identifier[1]) > 542724 else MH160_LEGACY_CDN
    for number, address in enumerate(addresses, 1):
        match = re.fullmatch(MH160_IMAGE, address)
        if not match or int(match[1]) != number or address.rpartition("/")[0] != folder:
            raise p.SourceError("漫画160图页序号或目录不一致")
        pages.append(cdn + quote(address, safe="/"))
    order = list(chapters)
    position = order.index(url)
    return chapter_item(chapters[url], series, series_url, pages, order[position - 1] if position else "",
                        order[position + 1] if position + 1 < len(order) else "")


DIRECTORIES = {
    "zaimanhua": (ZAIMANHUA_WORK, zaimanhua_read),
    "kanman": (KANMAN_WORK, kanman_read),
    "kaobei": (KAOBEI_WORK, kaobei_read),
    "manhuaren": (MANHUAREN_WORK, manhuaren_directory),
    "dongmanla": (DONGMANLA_WORK, dongmanla_read),
    "dingmanhua": (NUMBERED_WORK, partial(numbered_read, DINGMANHUA)),
    "wmanhua": (NUMBERED_WORK, partial(numbered_read, WMANHUA)),
    "aisamanhua": (KANMAN_WORK, partial(kanman_read, base=AISAMANHUA)),
    "manben": (MANBEN_WORK, manben_read),
    "manwa": (MANWA_WORK, manwa_read),
    "wmh1234": (WMH1234_WORK, wmh1234_read),
    "baozi": (BAOZI_WORK, baozi_read),
    "bzmh": (BZMH_WORK, bzmh_read),
    "manhuagui": (MANHUAGUI_WORK, manhuagui_read),
    "dogemanga": (DOGEMANGA_WORK, dogemanga_read),
    "mangashe": (MANGASHE_WORK, mangashe_read),
    "terra": (HYPERGRYPH_WORK, hypergryph_read),
    "talos": (HYPERGRYPH_WORK, hypergryph_read),
    "bh3": (BH3_WORK, bh3_read),
    "mh160": (MH160_WORK, mh160_read),
    **{f"genshin-{locale}": (f"/{locale}/manga", genshin_read) for locale in GENSHIN_EDITIONS},
    **{f"peppercarrot-{locale}": (f"/{locale}" + re.escape(PEPPERCARROT_WORK), peppercarrot_read)
       for locale in PEPPERCARROT_EDITIONS},
}


def directory(source, url, page):
    pattern, reader = DIRECTORIES[source]
    if page != 1 or not re.fullmatch(pattern, urlsplit(url).path):
        raise p.SourceError("目录地址或页码无效")
    return reader(url)
