"""Search, chapter lists and image manifests for the two MGH readers."""
import re
import time
from functools import lru_cache
from urllib.parse import quote, urlsplit

import providers as p


SOURCES = {
    "ws-mangakakalot": ("Mangakakalot.fun", "mangakakalot.fun"),
    "ws-1manga": ("1Manga.co", "1manga.co"),
}
CHECKED_TITLES = (
    ("Tales of Demons and Gods", "tales-of-demons-and-gods", ("妖神记", "妖神記", "Yaoshenji")),
    ("Tongari Booshi no Atorie", "tongari-booshi-no-atorie",
     ("Witch Hat Atelier", "尖帽子的魔法工房", "とんがり帽子のアトリエ")),
)
SLUG = r"[a-z0-9][a-z0-9_-]{0,199}"
WORK = rf"/manga/({SLUG})"
CHAPTER = rf"/chapter/({SLUG})/(chapter-[a-z0-9][a-z0-9._-]{{0,79}})"
IMAGE_HOST = "imgx.mghcdn.com"
IMAGE_PATH = rf"/({SLUG})/([a-zA-Z0-9][a-zA-Z0-9._-]{{0,79}})/(\d+)\.(?:jpe?g|png|webp|gif)"


def valid_image(url):
    parts = urlsplit(url)
    return (parts.scheme == "https" and parts.netloc == IMAGE_HOST and not parts.query
            and not parts.fragment and bool(re.fullmatch(IMAGE_PATH, parts.path)))


def base(source):
    return "https://" + SOURCES[source][1]


def page(source, url):
    return p.retry_temporary(p.page, url, redirects=False, referer=base(source) + "/", timeout=(4, 8))


def search(source, query):
    home = base(source)
    url = f"{home}/search?q={quote(query, safe='')}"
    tree = p.page(url, redirects=False, referer=home + "/", timeout=(3, 6))
    rows = {}
    pattern = re.compile(re.escape(home) + WORK)
    for node in tree.xpath('//h4[contains(concat(" ",normalize-space(@class)," ")," media-heading ")]/a'):
        title = p.value(node, ".")
        address = p.absolute(url, node.get("href", ""))
        if title and pattern.fullmatch(address):
            rows.setdefault(address, p.result(title, address, "comic"))
    return list(rows.values())[:12]


@lru_cache(maxsize=96)
def chapters(source, slug, _window):
    home = base(source)
    url = f"{home}/manga/{slug}"
    tree = page(source, url)
    rows = {}
    prefix = f"{home}/chapter/{slug}/"
    for node in tree.xpath('//li[contains(concat(" ",normalize-space(@class)," ")," list-group-item ")]'
                           '//a[contains(concat(" ",normalize-space(@class)," ")," _3pfyN ")]'):
        address = p.absolute(url, node.get("href", ""))
        match = re.fullmatch(CHAPTER, urlsplit(address).path)
        if match and address == prefix + match[2]:
            title = p.value(node, "./span[1]") or p.value(node, ".")
            rows.setdefault(address, {"url": address, "title": title or match[2]})
    if not rows:
        raise p.SourceError("原站未返回当前作品的章节目录")
    title = p.value(tree, "(//h1)[1]/text()[normalize-space()][1]")
    return title, tuple(reversed(rows.values()))


def read(source, url):
    path = urlsplit(url).path
    work_match = re.fullmatch(WORK, path)
    match = work_match or re.fullmatch(CHAPTER, path)
    if not match:
        raise p.SourceError("漫画链接格式不受支持")
    slug = match[1]
    work = f"{base(source)}/manga/{slug}"
    title, rows = chapters(source, slug, int(time.time() // 900))
    info = {"title": title, "series": title, "series_url": work, "language": "en"}
    if work_match:
        return {**info, "mode": "chapters", "chapters": list(rows)}
    position = next((index for index, row in enumerate(rows) if row["url"] == url), None)
    if position is None:
        raise p.SourceError("这话没有出现在当前作品的公开目录中")

    images = []
    folder = None
    for node in page(source, url).xpath('//img[contains(concat(" ",normalize-space(@class)," ")," PB0mN ")]'):
        address = p.absolute(url, node.get("data-src") or node.get("src") or "")
        if not valid_image(address):
            raise p.SourceError("章节正文包含无法识别的图像地址")
        image = re.fullmatch(IMAGE_PATH, urlsplit(address).path)
        parent = image[1], image[2]
        folder = folder or parent
        if parent != folder or int(image[3]) != len(images) + 1:
            raise p.SourceError("章节正文图像的目录或连续页码不符")
        images.append(address)
    if not images:
        raise p.SourceError("原站未返回这话的正文图像")
    return {**info, "mode": "image", "title": rows[position]["title"], "pages": images,
            "previous": rows[position - 1]["url"] if position else "",
            "next": rows[position + 1]["url"] if position + 1 < len(rows) else ""}
