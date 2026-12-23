"""MangaTown / MangaFox / MangaHere 同族站点。

三家是同一套代码：
- 搜索：`?name=关键词&j=1`（MangaTown/MangaHere）或 `?title=关键词`（MangaFox）
- 作品：`/manga/{slug}/`，章节目录就在作品页
- 章节：`/manga/{slug}/c{话号}/`，往后的分页是 `/{n}.html`
- 图页：MangaTown/MangaHere 直接是 `<img class="image">`；
         MangaFox 藏在 packer 混淆的 `newImgs` 数组里，需要解包。
"""

import re
from urllib.parse import urlsplit

import providers as p

DIGITS = "0123456789abcdefghijklmnopqrstuvwxyz"

CONFIG = {
    "mangatown": {"host": "www.mangatown.com", "name": "MangaTown", "search": "name",
                  "image_hosts": {"zjcdn.mangahere.org", "zjcdn.mangatown.com"}},
    "mangahere": {"host": "www.mangahere.cc", "name": "MangaHere", "search": "title",
                  "image_hosts": {"zjcdn.mangahere.org"}},
    "fanfox": {"host": "fanfox.net", "name": "MangaFox", "search": "title",
               "image_hosts": {"zjcdn.mangafox.me", "fmcdn.mfcdn.net", "zjcdn.mangahere.org"}},
}
WORK = r"/manga/([a-z0-9_]+)/?"
CHAPTER = r"/manga/([a-z0-9_]+)/(?:v\d+/)?c(\d+(?:\.\d+)?)(?:/(\d+)\.html)?/?"
IMAGE = r"/store/manga/\d+/\d+[.\d]*/compressed/[a-z]\d+\.(?:jpe?g|png|webp)"
SOURCES = tuple(CONFIG)


def _config(source):
    return CONFIG.get(source) or {}


def _unpack(source_text):
    """还原 Dean Edwards packer。"""
    match = re.search(r"}\('(.*?)',(\d+),(\d+),'(.*?)'\.split\('\|'\)", source_text, re.S)
    if not match:
        return ""
    payload, radix, keys = match[1].replace("\\'", "'"), int(match[2]), match[4].split("|")

    def encode(number):
        digit = number % radix
        prefix = encode(number // radix) if number >= radix else ""
        return prefix + (chr(digit + 29) if digit > 35 else DIGITS[digit])

    table = {}
    for index, key in enumerate(keys):
        char = encode(index)
        table[char] = key or char
    return "".join(table.get(char, char) for char in payload)


def _host(source):
    return _config(source)["host"]


def _base(source):
    return f"https://{_host(source)}"


def work_of(source, url):
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.netloc not in {_host(source), f"www.{_host(source)}"}:
        return ""
    match = re.fullmatch(WORK, parts.path)
    return f"{_base(source)}/manga/{match[1]}/" if match else ""


def chapter_key(source, url):
    """归一化成 (slug, 话号)，用于翻页和相邻话。"""
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.netloc not in {_host(source), f"www.{_host(source)}"}:
        return None
    match = re.fullmatch(CHAPTER, parts.path)
    return (match[1], match[2]) if match else None


def valid_chapter(source, url):
    return bool(chapter_key(source, url))


def valid_image(source, url):
    parts = urlsplit(url)
    return (parts.scheme == "https" and parts.netloc in _config(source).get("image_hosts", set())
            and not parts.fragment and bool(re.fullmatch(IMAGE, parts.path)))


def search(source, query):
    key = _config(source)["search"]
    params = {key: query, "page": 1}
    if key == "name":
        params["j"] = "1"
    tree = p.page(_base(source) + "/search", params=params, timeout=(6, 18), max_bytes=800_000)
    results = {}
    for anchor in tree.xpath('//a[@href]'):
        href = p.absolute(_base(source), anchor.get("href") or "")
        work = work_of(source, href)
        title = " ".join(anchor.text_content().split())
        if not work or not title or work in results or len(title) < 1:
            continue
        if title in {"Completed", "Ongoing", "Read Now", "Latest", "Popular"}:
            continue
        # 结果卡片里的封面
        image = ""
        try:
            card = anchor.getparent()
            for _ in range(3):
                found = card.xpath('.//img[1]/@src')
                if found:
                    image = p.absolute(_base(source), found[0].split("?")[0])
                    break
                card = card.getparent()
        except AttributeError:
            pass
        results[work] = p.result(title, work, "comic", image=image, access="start")
    return list(results.values())[:24]


def _chapter_rows(source, work):
    tree = p.retry_temporary(p.page, work, timeout=(8, 30), max_bytes=1_500_000)
    slug = work_of(source, work).rstrip("/").rsplit("/", 1)[-1]
    rows, seen = [], set()
    for anchor in tree.xpath('//a[@href]'):
        href = p.absolute(_base(source), anchor.get("href") or "")
        parsed = chapter_key(source, href)
        if not parsed or parsed[0] != slug:
            continue
        label = " ".join(anchor.text_content().split())
        chapter = parsed[1]
        if not label or chapter in seen:
            continue
        # 只保留规范入口：/manga/{slug}/c{N}/ 或 /c{N}/1.html
        if re.search(r"/c\d+(?:\.\d+)?/\d+\.html$", href) and not href.endswith("/1.html"):
            continue
        seen.add(chapter)
        rows.append({"chapter": chapter, "title": label,
                     "url": f"{work}c{chapter}/", "point": float(chapter)})
    rows.sort(key=lambda row: row["point"])
    return rows


def directory(source, url, page=1):
    work = work_of(source, url)
    if not work or page != 1:
        raise p.SourceError("目录地址或页码无效")
    rows = _chapter_rows(source, work)
    if not rows:
        raise p.SourceError("这一站没有公开章节目录")
    tree = p.retry_temporary(p.page, work, timeout=(8, 25), max_bytes=1_500_000)
    title = p.value(tree, "//h1") or work.rstrip("/").rsplit("/", 1)[-1]
    chapters = []
    for row in rows:
        chapters.append({"title": row["title"], "number": row["chapter"],
                         "url": row["url"], "lang": "en", "locked": False})
    return {"mode": "chapters", "title": title, "series": title, "series_url": work,
            "language": "en", "chapters": chapters,
            "total_chapters": len(chapters), "directory_complete": True}


def _extract_images(source, text, referer):
    found = []
    plain = _unpack(text) if "split('|')" in text else text
    if plain:
        for match in re.findall(r"//[^\"'\s\\]+?\.(?:jpe?g|png|webp)\?token=[^\"'\s\\]+", plain):
            found.append("https:" + match if match.startswith("//") else match)
    for src in re.findall(r'<img[^>]+class="image"[^>]*src="([^"]+)"', text):
        found.append(p.absolute(referer, src))
    for src in re.findall(r'<img[^>]+src="([^"]+)"[^>]*class="image"', text):
        found.append(p.absolute(referer, src))
    clean = []
    for url in found:
        url = url.split("#")[0]
        if valid_image(source, url) and url not in clean:
            clean.append(url)
    return clean


def read(source, url):
    parsed = chapter_key(source, url)
    if not parsed:
        raise p.SourceError("链接格式无效")
    slug, chapter = parsed
    work = f"{_base(source)}/manga/{slug}/"
    if urlsplit(url).path.rstrip("/").endswith(f"c{chapter}") or not urlsplit(url).path.rsplit("/", 1)[-1].endswith(".html"):
        base = f"{work}c{chapter}"
    else:
        base = f"{work}c{chapter}"

    pages, tried = [], 0
    # 第 1 批：MangaTown 是 `c{N}/`，MangaFox 是 `c{N}/1.html`
    for first in (f"{base}/", f"{base}/1.html"):
        try:
            text = p.retry_temporary(p.fetch, first, timeout=(8, 30), max_bytes=1_500_000,
                                     referer=work).content.decode("utf-8", "ignore")
        except p.SourceError:
            continue
        for image in _extract_images(source, text, first):
            if image not in pages:
                pages.append(image)
    # 后续分页：/2.html /3.html …
    for number in range(2, 26):
        try:
            text = p.retry_temporary(p.fetch, f"{base}/{number}.html", timeout=(8, 25),
                                     max_bytes=1_500_000, referer=work).content.decode("utf-8", "ignore")
        except p.SourceError:
            break
        batch = _extract_images(source, text, f"{base}/{number}.html")
        fresh = [image for image in batch if image not in pages]
        if not fresh:
            break
        pages.extend(fresh)
        tried += 1
    if not pages:
        raise p.SourceError("这一站没有公开这一话的图页")

    rows = _chapter_rows(source, work)
    index = next((i for i, row in enumerate(rows) if row["chapter"] == chapter), None)
    previous = rows[index - 1]["url"] if index not in (None, 0) else ""
    following = rows[index + 1]["url"] if index is not None and index + 1 < len(rows) else ""
    return {"mode": "image", "title": f"{slug} {chapter}", "series": slug, "series_url": work,
            "language": "en", "scope": "chapter", "layout": "scroll", "pages": pages,
            "previous": previous, "next": following}
