"""漫客栈（mkzhan.com）：搜索走服务端渲染的搜索页，目录与正文走公开 JSON 接口。

搜索页 https://www.mkzhan.com/search/?keyword=… 直接返回 .common-comic-item 结果；
目录 https://comic.mkzcdn.com/chapter/v1/?comic_id=… 与正文
https://comic.mkzcdn.com/chapter/content/?comic_id=…&chapter_id=… 无需登录签名。
"""

import re
from urllib.parse import urlsplit

import providers as p

SOURCE = "mkzhan"
HOST = "www.mkzhan.com"
BASE = f"https://{HOST}"
API = "https://comic.mkzcdn.com/"
IMAGE_HOST = "oss.mkzcdn.com"
WORK = r"/(\d{3,})/"
CHAPTER = r"/(\d{3,})/(\d+)/"
IMAGE = r"/(?:comic/page|image)/\d{8}/[a-z0-9]+-\d+x\d+\.(?:jpe?g|png|webp)"
COVER = r"/(?:comic/(?:page|cover)|image)/\d{8}/[a-z0-9]+-\d+x\d+\.(?:jpe?g|png|webp)"


def comic_id(url):
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.netloc != HOST or parts.query or parts.fragment:
        return ""
    match = re.fullmatch(WORK, parts.path) or re.fullmatch(CHAPTER, parts.path)
    return match[1] if match else ""


def work_url(url):
    cid = comic_id(url)
    return f"{BASE}/{cid}/" if cid else ""


def chapter_id(url):
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.netloc != HOST:
        return ""
    match = re.fullmatch(CHAPTER, parts.path)
    return match[2] if match else ""


def valid_image(url):
    parts = urlsplit(url)
    return (parts.scheme == "https" and parts.netloc == IMAGE_HOST and not parts.fragment
            and bool(re.fullmatch(IMAGE, parts.path)))


def _https_image(address):
    # 接口给的是 http://oss.mkzcdn.com/…，统一升到 https 再交给阅读器下载。
    if not isinstance(address, str):
        return ""
    address = address.replace("\\/", "/")
    if address.startswith("http://"):
        address = "https://" + address[len("http://"):]
    return address if valid_image(address) else ""


def _cover_url(address):
    if not isinstance(address, str):
        return ""
    address = address.replace("\\/", "/").split("!")[0]
    if address.startswith("http://"):
        address = "https://" + address[len("http://"):]
    parts = urlsplit(address)
    if parts.scheme == "https" and parts.netloc == IMAGE_HOST and re.fullmatch(COVER, parts.path):
        return address
    return ""


def search(query):
    tree = p.page(BASE + "/search/", params={"keyword": query}, timeout=(4, 12), referer=BASE + "/")
    # 漫客栈站内搜索没有命中时会返回「很遗憾…为您推荐以下漫画」的推荐列表，
    # 这些卡片的 DOM 与真实结果完全相同；不拦截就会把热门推荐冒充成搜索结果。
    box = tree.xpath('//div[contains(concat(" ", normalize-space(@class), " "), " search-page-wr ")]')
    if box and str(box[0].get("data-count") or "").strip() == "0":
        return []
    if "很遗憾，您搜索的内容暂时没有找到" in " ".join(tree.text_content().split()):
        return []
    results = {}
    for item in tree.xpath('//div[@class="common-comic-item"][@data-cid]'):
        cid = item.get("data-cid", "")
        if not cid.isdigit():
            continue
        url = f"{BASE}/{cid}/"
        title = p.value(item, './/p[@class="comic__title"]/a') or p.value(item, ".//img/@alt")
        if not title:
            continue
        cover = p.value(item, ".//img/@data-src") or p.value(item, ".//img/@src")
        cover = _cover_url(cover)
        author = p.value(item, './/p[@class="comic-feature"]')
        results[url] = p.result(title, url, "comic", author=author, image=cover, access="start")
    return list(results.values())[:20]


def _chapter_rows(cid, referer):
    data = p.retry_temporary(p.api, API + "chapter/v1/", params={"comic_id": cid},
                             timeout=(4, 12), max_bytes=2_000_000, referer=referer)
    if not isinstance(data, dict) or str(data.get("code")) != "200" or not isinstance(data.get("data"), list):
        raise p.SourceError("漫客栈未公开返回章节目录")
    rows = [row for row in data["data"] if isinstance(row, dict) and str(row.get("chapter_id", "")).isdigit()]

    def order(row):
        try:
            return (int(row.get("sort") or 0), int(row.get("chapter_id") or 0))
        except (TypeError, ValueError):
            return (0, 0)

    rows.sort(key=order)
    return rows


def _chapters(cid, rows):
    chapters = []
    seen = set()
    for row in rows:
        chid = str(row["chapter_id"])
        if chid in seen:
            continue
        seen.add(chid)
        number = str(row.get("number") or row.get("sort") or len(chapters) + 1)
        label = str(row.get("title") or row.get("title_alias") or f"第{number}话").strip()
        url = f"{BASE}/{cid}/{chid}/"
        chapters.append({"title": label, "number": number, "url": url, "lang": "zh",
                         "locked": str(row.get("is_vip")) == "1"})
    return chapters


def directory(url, page=1):
    cid = comic_id(url)
    if not cid or page != 1:
        raise p.SourceError("漫客栈目录地址或页码无效")
    work = f"{BASE}/{cid}/"
    rows = _chapter_rows(cid, work)
    chapters = _chapters(cid, rows)
    if not chapters:
        raise p.SourceError("漫客栈这部作品没有公开章节")
    title = f"漫客栈 {cid}"
    try:
        tree = p.retry_temporary(p.page, work, timeout=(4, 8), referer=BASE + "/")
        title = p.value(tree, '//h1[@class="comic-title"]') or p.value(tree, "//h1") or title
    except p.SourceError:
        pass  # 详情页偶尔超时，标题退回占位，不影响目录与阅读
    return {"mode": "chapters", "title": title, "series": title, "series_url": work,
            "language": "zh", "chapters": [row.copy() for row in chapters],
            "total_chapters": len(chapters), "directory_complete": True}


def read(url):
    cid = comic_id(url)
    if not cid:
        raise p.SourceError("漫客栈链接格式无效")
    work = f"{BASE}/{cid}/"
    chid = chapter_id(url)
    if not chid:
        return directory(work)

    rows = _chapter_rows(cid, work)
    chapters = _chapters(cid, rows)
    index = next((i for i, row in enumerate(chapters) if row["url"] == url), None)
    if index is None:
        raise p.SourceError("漫客栈章节不在公开目录里")
    current = chapters[index]

    data = p.retry_temporary(p.api, API + "chapter/content/", params={"comic_id": cid, "chapter_id": chid},
                             timeout=(4, 12), max_bytes=2_000_000, referer=url)
    if not isinstance(data, dict) or str(data.get("code")) != "200" or not isinstance(data.get("data"), list):
        raise p.SourceError("漫客栈这一话需要登录或付费，暂不能公开阅读")
    pages = []
    for row in data["data"]:
        image = _https_image(row.get("image", "")) if isinstance(row, dict) else ""
        if image and image not in pages:
            pages.append(image)
    if not pages:
        raise p.SourceError("漫客栈未公开返回这一话的图页")

    series = current["title"]
    return {"mode": "image", "title": current["title"], "series": series, "series_url": work,
            "language": "zh", "scope": "chapter", "layout": "scroll", "pages": pages,
            "previous": chapters[index - 1]["url"] if index > 0 else "",
            "next": chapters[index + 1]["url"] if index + 1 < len(chapters) else ""}
