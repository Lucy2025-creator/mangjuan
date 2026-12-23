"""NovelFull（novelfull.com）：英文轻小说/网文聚合站，目录分页、正文纯文字。

页面结构：
- 搜索 /search?keyword=… → <h3 class="truyen-title"><a href="/{slug}.html" title="书名">
- 作品 /{slug}.html → /{slug}/chapter-{n}(-{后缀}).html，目录分页 ?page=N
- 章节 → <div id="chapter-content" class="chapter-c">…</div>
"""

import re
from urllib.parse import urlsplit

import providers as p

SOURCE = "novelfull"
HOST = "novelfull.com"
BASE = f"https://{HOST}"
WORK = r"/([a-z0-9-]+)\.html"
CHAPTER = r"/([a-z0-9-]+)/chapter-(\d+)(?:-[a-z0-9-]+)?\.html"
MAX_PAGES = 40

SEARCH_RE = re.compile(r'<h3 class="truyen-title"[^>]*>.*?<a[^>]+href="/([a-z0-9-]+)\.html"[^>]*title="([^"]*)"', re.S)
TITLE_RE = re.compile(r"<title[^>]*>(.{0,200}?)</title>", re.S)
COVER_RE = re.compile(r'<img[^>]+src="(/uploads/[^"]+)"[^>]*class="cover"', re.I)


def _slug(url):
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.netloc != HOST:
        return ""
    match = re.fullmatch(WORK, parts.path)
    return match.group(1) if match else ""


def _clean_title(raw):
    title = re.sub(r"\s+", " ", raw or "").strip()
    title = re.sub(r"\s*[-|]\s*(NovelFull|Read.*Novel).*$", "", title, flags=re.I).strip()
    return re.sub(r"^Read\s+(.+?)\s+online free$", r"\1", title, flags=re.I).strip()


def search(query):
    response = p.retry_temporary(p.fetch, BASE + "/search", params={"keyword": query},
                                 timeout=(5, 15), max_bytes=3_000_000, referer=BASE + "/")
    html = response.content.decode("utf-8", "replace")
    results = {}
    for match in SEARCH_RE.finditer(html):
        slug, title = match.group(1), match.group(2)
        url = f"{BASE}/{slug}.html"
        if url in results:
            continue
        block = html[match.start():match.start() + 1200]
        cover = COVER_RE.search(block)
        author = re.search(r'<span class="author">.*?</span>\s*([^<]{2,60})</span>', block, re.S)
        results[url] = p.result(title or slug.replace("-", " ").title(), url, "novel",
                                author=(author.group(1).strip() if author else ""),
                                image=(BASE + cover.group(1)) if cover else "",
                                access="start")
    return list(results.values())[:20]


def _page_chapters(html, slug):
    rows = []
    for match in re.finditer(rf'href="(/{re.escape(slug)}/chapter-(\d+)(?:-([a-z0-9-]+))?\.html)"[^>]*>(.*?)</a>',
                             html, re.S):
        path, number, suffix, label = match.group(1), match.group(2), match.group(3), match.group(4)
        text = re.sub(r"<[^>]+>", "", label)
        text = re.sub(r"\s+", " ", text).strip()
        rows.append({"title": text or f"Chapter {number}", "number": number,
                     "url": BASE + path, "lang": "en", "locked": False})
    return rows


def _chapters(slug):
    collected = {}
    complete = True
    for page in range(1, MAX_PAGES + 1):
        params = {} if page == 1 else {"page": page}
        try:
            response = p.retry_temporary(p.fetch, f"{BASE}/{slug}.html", params=params,
                                         timeout=(5, 15), max_bytes=4_000_000, referer=BASE + "/")
        except p.SourceError:
            if page == 1:
                raise
            break
        rows = _page_chapters(response.content.decode("utf-8", "replace"), slug)
        fresh = [row for row in rows if row["number"] not in collected]
        for row in fresh:
            collected[row["number"]] = row
        if not fresh:
            break
    else:
        complete = False
    ordered = sorted(collected.values(), key=lambda row: int(row["number"]))
    return ordered, complete


def directory(url):
    slug = _slug(url)
    if not slug:
        raise p.SourceError("NovelFull 作品地址无效")
    chapters, complete = _chapters(slug)
    if not chapters:
        raise p.SourceError("NovelFull 这部作品没有公开章节")
    title = slug.replace("-", " ").title()
    try:
        response = p.retry_temporary(p.fetch, f"{BASE}/{slug}.html", timeout=(5, 12),
                                     max_bytes=3_000_000, referer=BASE + "/")
        found = TITLE_RE.search(response.content.decode("utf-8", "replace"))
        if found:
            title = _clean_title(found.group(1)) or title
    except p.SourceError:
        pass
    return {"mode": "chapters", "title": title, "series": title,
            "series_url": f"{BASE}/{slug}.html", "language": "en",
            "chapters": [row.copy() for row in chapters],
            "total_chapters": len(chapters), "directory_complete": complete}


def _inner_div(html, start):
    """从 <div id="chapter-content"> 起点按 div 深度切出内部 HTML。"""
    body_start = html.find(">", start) + 1
    depth = 1  # start 指向的这层 div 本身
    for match in re.finditer(r"<div\b|</div>", html[body_start:]):
        depth += 1 if match.group(0).startswith("<div") else -1
        if depth == 0:
            return html[body_start:body_start + match.start()]
    return html[body_start:]


def _plain(fragment):
    text = re.sub(r"<script.*?</script>|<style.*?</style>|<iframe.*?</iframe>", "", fragment,
                  flags=re.S | re.I)
    text = re.sub(r"<(?:br|/p)\s*/?>", "\n", text, flags=re.I)
    text = re.sub(r"<[^>]+>", "", text)
    text = text.replace("&nbsp;", " ").replace("&amp;", "&").replace("&quot;", '"')
    text = text.replace("&#39;", "'").replace("&lt;", "<").replace("&gt;", ">")
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.splitlines()]
    return "\n".join(line for line in lines if line)


def read(url):
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.netloc != HOST:
        raise p.SourceError("NovelFull 链接格式无效")
    if re.fullmatch(WORK, parts.path):
        return directory(url)
    match = re.fullmatch(CHAPTER, parts.path)
    if not match:
        raise p.SourceError("NovelFull 章节地址无效")
    response = p.retry_temporary(p.fetch, url, timeout=(5, 20), max_bytes=5_000_000,
                                 referer=BASE + "/")
    html = response.content.decode("utf-8", "replace")
    marker = html.find('id="chapter-content"')
    if marker < 0:
        raise p.SourceError("NovelFull 这一章没有公开正文")
    start = html.rfind("<div", 0, marker)
    body = _plain(_inner_div(html, start))
    if len(body) < 120:
        raise p.SourceError("NovelFull 这一章的正文为空或被截断")

    head = TITLE_RE.search(html)
    title = _clean_title(head.group(1)) if head else match.group(2)
    slug = match.group(1)
    number = int(match.group(2))
    neighbour = {
        "previous": f"{BASE}/{slug}/chapter-{number - 1}.html" if number > 1 else "",
        "next": f"{BASE}/{slug}/chapter-{number + 1}.html",
    }
    return {"mode": "text", "title": title or f"Chapter {number}", "series": title or slug,
            "series_url": f"{BASE}/{slug}.html", "language": "en",
            "scope": "novel-chapter", "text": body, **neighbour}
