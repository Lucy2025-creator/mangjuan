# -*- coding: utf-8 -*-
"""5.0.0-alpha.11 安全桥 SPA 适配器：来源注册 → 搜索 → 目录 → 章节 → 首图/正文四段。

设计口径（与 spa_bridge.py / webview_bridge.py 一致）：

- 取页只走 webview_bridge.fetch_fixed / eval_fixed（Android Java fetchFixed/
  evalFixed；桌面无 Java 时降级 spa_bridge 的 Playwright 临时上下文），不开放
  任意 JS、不开放任意 host。
- 每个来源在 REGISTRY 内显式登记 home 与自有 CDN host；未登记的第三方跟踪/
  广告域名由桥接守卫拦截，不在这里放宽。
- 固定提取器只有 title_text / links / images；适配器只消费这三类只读结果。
- 遇到挑战/付费/不可达，如实抛出 SourceError 并带状态，不伪造正文或图片。

alpha.11 假阳性过滤口径：
- 链接：剔除广告/跟踪域名、导航/分类/分页/推荐锚点、空标题与外链。
- 章节正文图：仅保留登记在 image_hosts 的自有 CDN；剔除 logo/favicon/图标/
  占位图/加载图/头像/广告跟踪像素，以及登记为封面目录的路径。
- 搜索封面：仅保留登记在 cover_hosts 的图片；其余缩略图/占位图不进入结果。

四段对应：
  search(query)            -> fetch_fixed(搜索页, "links")，过滤作品锚点
  directory(work_url)      -> fetch_fixed(作品页, "links")，过滤章节锚点
  chapter(chapter_url)     -> fetch_fixed(章节页, "images") 取正文图；
                              eval_fixed("title_text") 取标题
  image(key, page)         -> 从会话缓存取页图，经 providers.fetch 带回
"""
from __future__ import annotations

import hashlib
import re
import threading
from urllib.parse import quote, urlsplit

import providers as p
import webbridge
import webview_bridge

#: 会话内章节图缓存：key -> {"pages": [...], "chapter": url, "item": {...}}
_PAGES: dict[str, dict] = {}
_LOCK = threading.Lock()
_PAGES_LIMIT = 48

# ---------------------------------------------------------------- 假阳性过滤规则

#: 广告/跟踪域名片段（host 子串匹配）；命中即丢弃链接。
_AD_HOST_PARTS = (
    "doubleclick", "googlesyndication", "googletag", "adsense", "adservice",
    "adsmg", "adcdn", "searchresultsworld", "cdn-fileserver", "whos.amung",
    "sharethis", "cookieadmin", "propellerads", "popads", "revenuehorizon",
    "publy", "a-cast", "mgid", "outbrain", "taboola", "safeframe",
)

#: 导航/分类/页脚锚点路径前缀；命中即不计作品或章节链接。
_NAV_PATH_PREFIXES = (
    "/announcements", "/bookmarks", "/dmca", "/privacy", "/terms", "/contact",
    "/about", "/genres", "/tags", "/followed", "/history", "/settings",
    "/browse", "/completed", "/manhwa", "/novels", "/feed", "/cookies",
    "/copyright", "/guides", "/community", "/library", "/purchase",
    "/refund", "/help", "/collections", "/character", "/characters",
    "/blog", "/author", "/authors", "/genre/", "/tag/", "/series?",
    "/browse?", "/?s=", "/search?",
)

#: 导航/推荐链接标题（归一化后整词匹配）。
_NAV_LINK_TITLES = {
    "browse", "app", "request", "contact", "home", "popular", "most recent",
    "latest", "next", "previous", "page", "sign in", "sign up", "share",
    "donate", "discord", "telegram", "follow", "bookmark", "search",
    "genres", "completed", "ongoing", "reading", "back", "read now",
    "add to bookmark", "advertisement", "ad", "all", "homepage", "latest updates",
}

#: 图片路径/文件名中出现即判为非正文图（logo、占位、跟踪像素、头像等）。
_IMAGE_BLOCK_TOKENS = (
    "logo", "favicon", "/icon", "placeholder", "/blank", "spacer", "loading",
    "pixel", "track", "bping", "bpv", "avatar", "dicebear", "/ad/", "/ads/",
)

#: 链接标题最短长度；过短的导航词不计作品名。
_MIN_LINK_TITLE = 2

#: 小说正文段落里要剔除的样板/导航/跟踪字样（子串匹配，casefold）。
_NOVEL_BOILERPLATE = (
    "email address", "save my name", "cookie", "novel ninja", "discord",
    "donate", "patreon", "ko-fi", "chapter list", "previous chapter",
    "next chapter", "leave a reply", "required fields", "subscribe",
    "visitorplugin", "novelupdates", "j-novel.club", "read last",
    "start reading", "read first", "chapter navigation",
)

#: 小说正文段落最短长度（短于该值的片段不计入正文）。
_MIN_NOVEL_PARA = 6


def _filter_novel_paras(paras: list[str]) -> list[str]:
    """剔除小说正文里的样板/导航/跟踪段落与过短片段，保留有序去重结果。"""
    out: list[str] = []
    seen: set[str] = set()
    for raw in paras or []:
        line = re.sub(r"\s+", " ", str(raw or "")).strip()
        if len(line) < _MIN_NOVEL_PARA:
            continue
        low = line.casefold()
        if any(token in low for token in _NOVEL_BOILERPLATE):
            continue
        if line in seen:
            continue
        seen.add(line)
        out.append(line)
    return out


#: 来源注册表。hosts 含 home 自身与自有 CDN；work_re / chapter_re 分别匹配
#: 作品页 / 章节页路径；image_hosts 为允许进入正文图清单的图片 CDN host；
#: cover_hosts 为允许进入搜索结果封面的图片 CDN host；body_excludes 为正文图
#: 路径内必须剔除的子串（logo、推荐封面等）。
REGISTRY: dict[str, dict] = {
    "spa-1manga": {
        "name": "1Manga",
        "home": "https://1manga.co/",
        "hosts": ["1manga.co", "thumb.mghcdn.com", "imgx.mghcdn.com"],
        "search_url": "https://1manga.co/search?q={q}",
        "work_re": re.compile(r"^/manga/([^/]+)/?$"),
        "chapter_re": re.compile(r"^/chapter/([^/]+)/chapter-([^/]+)/?$"),
        "image_hosts": {"imgx.mghcdn.com"},
        "cover_hosts": {"thumb.mghcdn.com"},
        "body_excludes": ("/logo.png",),
        # 设备端实测命中 Cloudflare Turnstile 挑战；不绕过、不降级。
        "known_challenge": True,
        "note": "桌面 SSR 四段通过；API36 设备端 CF Turnstile 挑战，未绕过。",
    },
    "spa-mangafire": {
        "name": "MangaFire",
        "home": "https://mangafire.to/",
        "hosts": ["mangafire.to", "s.mfcdn.nl"],
        "search_url": "https://mangafire.to/title/{q}",
        "work_re": re.compile(r"^/title/([^/]+)/?$"),
        "chapter_re": re.compile(r"^/title/([^/]+)/(?:chapter|volume)/([^/]+)/?$"),
        "image_hosts": {"s.mfcdn.nl"},
        "cover_hosts": {"s.mfcdn.nl"},
        "body_excludes": ("/poster/", "/logo"),
        # 纯 SPA 壳：静态 HTML 无锚点；API v2 要求匿名 token（403 missing_token），
        # 未反推令牌、不开放任意 JS。模式按渲染后路由登记，待设备复测。
        "unverified_pattern": True,
        "note": "API v2 403 missing_token；SPA 渲染后锚点 /title/... 待 API36 复测。",
    },
    "spa-asura": {
        "name": "Asura Scans",
        "home": "https://asurascans.com/",
        "hosts": ["asurascans.com", "cdn.asurascans.com"],
        "search_url": "https://asurascans.com/comics?query={q}",
        "work_re": re.compile(r"^/comics/([^/]+)/?$"),
        "chapter_re": re.compile(r"^/comics/([^/]+)/chapter/(\d+)/?$"),
        "image_hosts": {"cdn.asurascans.com"},
        "cover_hosts": {"cdn.asurascans.com"},
        # 章节页混入侧栏/封面缩略图（/asura-images/covers/）与站标，正文图只留 chapters/。
        "body_excludes": ("/covers/", "/logo.png", "/images/logo", "-160.webp", "-400.webp"),
        # alpha.10 API36 设备端严格四段通过；本轮回测不回归。
        "note": "alpha.10 API36 设备端四段通过（搜索→20 章→12 图→首图 WebP）。",
    },
    "spa-orion": {
        "name": "Orion Scans",
        "home": "https://orion-scans.com/",
        "hosts": ["orion-scans.com", "storage.orion-scans.com"],
        "search_url": "https://orion-scans.com/series?search={q}",
        "work_re": re.compile(r"^/series/([^/]+)/?$"),
        "chapter_re": re.compile(r"^/series/([^/]+)/chapter-([^/]+)/?$"),
        "image_hosts": {"storage.orion-scans.com"},
        "cover_hosts": {"storage.orion-scans.com"},
        "body_excludes": ("/settings/logo/", "/featured/"),
        "kind": "comic",
        "note": "通用幻想/职场漫画站；桌面预筛 200/SSR，待 API36 设备四段复测。",
    },
    "spa-magustoon": {
        "name": "MagusToon",
        "home": "https://magustoon.org/",
        "hosts": ["magustoon.org", "media.magustoon.org"],
        "search_url": "https://magustoon.org/series?search={q}",
        "work_re": re.compile(r"^/series/([^/]+)/?$"),
        "chapter_re": re.compile(r"^/series/([^/]+)/chapter-([^/]+)/?$"),
        "image_hosts": {"media.magustoon.org"},
        "cover_hosts": {"media.magustoon.org"},
        "body_excludes": ("/upload/cover_",),
        "kind": "comic",
        "note": "浪漫/复仇 manhwa；桌面预筛 200/SSR，待 API36 设备四段复测与内容抽查。",
    },
    "spa-novelninja": {
        "name": "NovelNinja",
        "home": "https://novelninja.xyz/",
        "hosts": ["novelninja.xyz"],
        "search_url": "https://novelninja.xyz/?s={q}&post_type=wp-manga",
        "work_re": re.compile(r"^/novel/([^/]+)/?$"),
        "chapter_re": re.compile(r"^/novel/([^/]+)/[^/]+/chapter-([^/]+)/?$"),
        "image_hosts": set(),
        "cover_hosts": {"novelninja.xyz"},
        "body_excludes": ("/logo",),
        "kind": "novel",
        "note": "轻小说/网文站；正文走 body_text 固定提取器取段落，API36 设备四段复测。",
    },
}


# ---------------------------------------------------------------- 基础工具


def _cfg(source: str) -> dict:
    cfg = REGISTRY.get(source)
    if not cfg:
        raise p.SourceError(f"未登记的 SPA 来源：{source}")
    return cfg


def _split(url: str) -> tuple[str, str]:
    """归一化 URL：返回 (小写 host, 去掉前导斜杠、折叠重复斜杠后的路径)。"""
    parts = urlsplit(url or "")
    host = (parts.netloc or "").lower()
    path = re.sub(r"/+", "/", parts.path or "")
    if path and not path.startswith("/"):
        path = "/" + path
    return host, path


def _work_slug(cfg: dict, url: str) -> str:
    _, path = _split(url)
    match = cfg["work_re"].match(path)
    return match.group(1) if match else ""


def _chapter_slug_no(cfg: dict, url: str) -> tuple[str, str]:
    _, path = _split(url)
    match = cfg["chapter_re"].match(path)
    if not match:
        return ("", "")
    slug = match.group(1) if match.lastindex >= 1 else ""
    no = match.group(2) if match.lastindex >= 2 else ""
    return slug, no


def _work_url_from_chapter(cfg: dict, chapter_url: str) -> str:
    host, _ = _split(chapter_url)
    slug, _ = _chapter_slug_no(cfg, chapter_url)
    if not host or not slug:
        return ""
    home_host = urlsplit(cfg["home"]).netloc.lower()
    if host not in cfg["hosts"] and host != home_host:
        return ""
    if "1manga" in host:
        prefix = "/manga/"
    elif "asurascans" in host:
        prefix = "/comics/"
    elif "mangafire" in host:
        prefix = "/title/"
    elif "novelninja" in host:
        prefix = "/novel/"
    else:
        # /series/<slug>（orion / magustoon）
        prefix = "/series/"
    return f"https://{host}{prefix}{slug}"


# ---------------------------------------------------------------- 链接/图片过滤


def _is_ad_host(host: str) -> bool:
    return any(part in host for part in _AD_HOST_PARTS)


def _is_nav_path(path: str) -> bool:
    return any(path.startswith(prefix) for prefix in _NAV_PATH_PREFIXES)


def _is_nav_title(title: str) -> bool:
    normalized = re.sub(r"\s+", " ", title.casefold()).strip()
    return normalized in _NAV_LINK_TITLES or len(normalized) < _MIN_LINK_TITLE


def _is_valid_work_link(cfg: dict, href: str, title: str) -> bool:
    """作品锚点白名单判定：host/路径/标题任一不满足即剔除。"""
    host, path = _split(href)
    if not host or not path:
        return False
    if _is_ad_host(host) or _is_nav_path(path):
        return False
    if _is_nav_title(title):
        return False
    if not cfg["work_re"].match(path):
        return False
    return True


def _is_valid_chapter_link(cfg: dict, href: str, title: str) -> bool:
    host, path = _split(href)
    if not host or not path:
        return False
    if _is_ad_host(host) or _is_nav_path(path):
        return False
    if _is_nav_title(title):
        return False
    if not cfg["chapter_re"].match(path):
        return False
    return True


def _is_blocked_image_path(path: str) -> bool:
    lowered = path.casefold()
    return any(token in lowered for token in _IMAGE_BLOCK_TOKENS)


def _is_body_image(cfg: dict, url: str) -> bool:
    """章节正文图：自有 CDN + 非 logo/占位/跟踪像素 + 非封面目录路径。"""
    host, path = _split(url)
    if not cfg["image_hosts"] or host not in cfg["image_hosts"]:
        return False
    if _is_blocked_image_path(path):
        return False
    if any(excluded.casefold() in path.casefold() for excluded in cfg.get("body_excludes", ())):
        return False
    return True


def _is_cover_image(cfg: dict, url: str) -> bool:
    """搜索结果封面：仅 cover_hosts；剔除 logo/占位/跟踪像素。"""
    host, path = _split(url)
    if not cfg["cover_hosts"] or host not in cfg["cover_hosts"]:
        return False
    return not _is_blocked_image_path(path)


# ---------------------------------------------------------------- 四段适配器


def search(source: str, query: str) -> list[dict]:
    """四段之「搜索」：桥接打开搜索页，从 links 提取器结果里过滤作品锚点。"""
    cfg = _cfg(source)
    q = (query or "").strip()
    if not q:
        raise p.SourceError("搜索关键词为空")
    url = cfg["search_url"].format(q=quote(q))
    env = webview_bridge.fetch_fixed(url, "links", extra_hosts=cfg["hosts"])
    if env["status"] != "ready":
        raise p.SourceError(
            f"{cfg['name']} 搜索未就绪：{env['status']} {env.get('reason', '')}")
    ql = q.casefold()
    seen: dict[str, dict] = {}
    for link in env["links"]:
        href = (link.get("url") or "").strip()
        title = (link.get("title") or "").strip()
        if not _is_valid_work_link(cfg, href, title):
            continue
        if ql not in title.casefold():
            continue
        if href in seen:
            continue
        cover = link.get("image") or ""
        if cover and not _is_cover_image(cfg, cover):
            cover = ""
        seen[href] = p.result(title, href, "comic",
                              image=cover, access="work")
    return list(seen.values())[:20]


def directory(source: str, work_url: str, page: int = 1) -> dict:
    """四段之「目录」：桥接打开作品页，从 links 提取器结果里过滤章节锚点。"""
    cfg = _cfg(source)
    if int(page or 1) != 1:
        raise p.SourceError(f"{cfg['name']} 目录只有一页")
    env = webview_bridge.fetch_fixed(work_url, "links", extra_hosts=cfg["hosts"])
    if env["status"] != "ready":
        raise p.SourceError(
            f"{cfg['name']} 目录未就绪：{env['status']} {env.get('reason', '')}")
    slug = _work_slug(cfg, work_url)
    chapters: list[dict] = []
    seen: set[str] = set()
    for link in env["links"]:
        href = (link.get("url") or "").strip()
        chapter_slug, no = _chapter_slug_no(cfg, href)
        if not no:
            continue
        # 去掉侧栏推荐的其它作品章节，只收当前作品。
        if slug and chapter_slug != slug:
            continue
        label = (link.get("title") or "").strip() or f"Chapter {no}"
        if href in seen:
            continue
        seen.add(href)
        chapters.append({"title": label, "number": no, "url": href,
                         "lang": "en", "locked": False})
    if not chapters:
        raise p.SourceError(f"{cfg['name']} 这部作品没有公开章节")

    def order(row: dict) -> float:
        try:
            return float(row["number"])
        except (TypeError, ValueError):
            return 0.0

    chapters.sort(key=order)
    title = (env.get("title") or "").strip() or slug.replace("-", " ").title()
    return {"mode": "chapters", "title": title, "series": title,
            "series_url": work_url, "language": "en", "chapters": chapters,
            "total_chapters": len(chapters), "directory_complete": True}


def chapter(source: str, chapter_url: str) -> dict:
    """四段之「章节」：漫画取正文图清单，小说取正文段落；缓存页图/正文。"""
    cfg = _cfg(source)
    kind = cfg.get("kind", "comic")
    pages: list[str] = []
    paragraphs: list[str] = []
    text = ""

    if kind == "novel":
        env_txt = webview_bridge.fetch_fixed(chapter_url, "body_text",
                                             extra_hosts=cfg["hosts"])
        if env_txt["status"] not in ("ready", "empty"):
            raise p.SourceError(
                f"{cfg['name']} 章节未就绪：{env_txt['status']} {env_txt.get('reason', '')}")
        paragraphs = _filter_novel_paras(env_txt.get("paragraphs") or [])
        if not paragraphs:
            raise p.SourceError(f"{cfg['name']} 这一话没有可读的正文")
        text = "\n".join(paragraphs)
    else:
        env_img = webview_bridge.fetch_fixed(chapter_url, "images",
                                             extra_hosts=cfg["hosts"])
        if env_img["status"] not in ("ready", "empty"):
            raise p.SourceError(
                f"{cfg['name']} 章节未就绪：{env_img['status']} {env_img.get('reason', '')}")
        for img in env_img["images"]:
            if _is_body_image(cfg, img) and img not in pages:
                pages.append(img)
        if not pages:
            raise p.SourceError(f"{cfg['name']} 这一话没有可读取的图页")

    work = _work_url_from_chapter(cfg, chapter_url)
    slug = _work_slug(cfg, work) or chapter_url.rstrip("/").rsplit("/", 1)[-1]
    series = slug.replace("-", " ").title()
    title = ""

    previous = next_url = ""
    neighbours: dict[str, str] = {}
    if work:
        try:
            data = directory(source, work)
            series = (data.get("series") or series).strip() or series
            urls = [row["url"] for row in data["chapters"]]
            if chapter_url in urls:
                index = urls.index(chapter_url)
                previous = urls[index - 1] if index > 0 else ""
                next_url = urls[index + 1] if index + 1 < len(urls) else ""
                neighbours = {"previous": previous, "next": next_url}
        except p.SourceError:
            neighbours = {}

    key = hashlib.sha256(f"{source}\n{chapter_url}".encode("utf-8")).hexdigest()[:32]
    item = {"id": key, "provider": source, "url": chapter_url,
            "mode": "image" if kind == "comic" else "text",
            "title": title or series, "series": series, "series_url": work,
            "language": "en", "scope": "chapter", "layout": "scroll",
            "count": len(pages) if kind == "comic" else len(paragraphs),
            "pages": list(pages), "text": text, "paragraphs": paragraphs,
            "previous": neighbours.get("previous", ""),
            "next": neighbours.get("next", ""), "previous_label": "上一话",
            "next_label": "下一话", "saved": False, "displayable": True}
    with _LOCK:
        _PAGES[key] = {"pages": pages, "chapter": chapter_url, "item": dict(item)}
        while len(_PAGES) > _PAGES_LIMIT:
            _PAGES.popitem(last=False)
    return item


def image(source: str, key: str, page: int) -> tuple[str, bytes]:
    """四段之「首图/正文图」：从会话缓存取页图，经 providers.fetch 带回二进制。"""
    with _LOCK:
        entry = _PAGES.get(key)
    if not entry:
        raise p.SourceError("请刷新阅读器后重试")
    pages = entry["pages"]
    if not 0 <= page < len(pages):
        raise p.SourceError("页码超出范围")
    body = p.retry_temporary(
        p.fetch, pages[page], timeout=(5, 20), max_bytes=webbridge.MAX_IMAGE,
        referer=entry["chapter"], redirects=True, allow_cross_site=True,
        extra_headers=webbridge.IMAGE_HEADERS).content
    if body.lstrip()[:1] == b"<":
        raise p.SourceError("来源返回了网页而不是漫画图（可能需要代理）")
    media = webbridge._sniff_image(body)
    if not media or len(body) < 100:
        raise p.SourceError("来源未返回受支持的漫画图片")
    return media, body


def supports(source: str) -> bool:
    return source in REGISTRY


def all_sources() -> list[str]:
    return list(REGISTRY.keys())


class Adapter:
    """SOURCE_ADAPTERS 适配壳：方法名与来源包适配器约定一致。"""

    def __init__(self, source: str):
        self.source = source

    def search(self, query: str) -> list[dict]:
        return search(self.source, query)

    def directory(self, url: str, page: int = 1) -> dict:
        return directory(self.source, url, page)

    def chapter(self, url: str) -> dict:
        return chapter(self.source, url)

    def image(self, key: str, page: int, source: str = "", url: str = "") -> tuple[str, bytes]:
        return image(self.source, key, page)
