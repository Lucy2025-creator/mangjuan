"""通用网页阅读器。

3.9.14 的核心兜底：搜索层接入了大量 `ws-*` / Legado 站点，但以前只有
`CHAPTER_RULES` 里手写过的来源才能打开，其余来源全部统一报
“此链接的格式不受内置阅读器支持”。

这个模块不假设站点使用某套 CMS，而是在页面里做三件事：

1. 找同一站点下的章节链接，把作品页变成目录；
2. 找正文大图，按常见懒加载属性还原图页；
3. 如果页面没有图、但有成段正文，则返回 text 模式，给小说源用。

它不是“所有站点 100% 成功”的魔法，但至少不会再因为缺少手写正则而把
可访问的搜索结果直接判成不支持格式。
"""
from __future__ import annotations

import base64
import html
import json
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import unquote, urljoin, urlsplit

from lxml import etree

import providers as p

# 由 server.py 在建立 SOURCES 后注入：source -> 站点 home
HOMES: dict[str, str] = {}
MOBILE_USER_AGENT = ("Mozilla/5.0 (Linux; Android 13; Pixel 7) AppleWebKit/537.36 "
                     "(KHTML, like Gecko) Chrome/120.0.0.0 Mobile Safari/537.36")
# 3.9.30：搜索实际落在镜像域上的来源 → 该来源额外可用的域名集合。
# 国内小说站换域名很频繁，作品页常在镜像域上，不记下来目录会被判成站外链接。
MIRROR_HOSTS: dict[str, set[str]] = {}
MIRROR_FILE = Path(os.environ.get("MJ_ROOT") or Path(__file__).resolve().parent) / "mirror-hosts.json"
_MIRROR_LOCK = threading.Lock()
_MIRROR_MTIME = 0.0
_DIRECTORY_CACHE: dict[tuple[str, str, int], tuple[float, dict]] = {}
_DIRECTORY_LOCK = threading.Lock()
_DIRECTORY_TTL = 600
CHAPTER_HINT = re.compile(
    r"(?:第\s*[0-9一二三四五六七八九十百千零〇两]+\s*[话話回章卷节節]"
    r"|chapter\s*[-#:]?\s*\d+|episode\s*[-#:]?\s*\d+|ep\s*\.?\s*\d+"
    r"|ch\.?\s*\d+|\d+\s*[话話回章]|ตอนที่\s*\d+|cap(?:ítulo)?\s*\.?\s*\d+"
    r"|chương\s*\d+)",
    re.I,
)
# 页脚/侧栏这类链接永远不会是章节，按路径直接排除。
UTILITY_PATH = re.compile(
    r"/(?:f[-_]?a[-_]?q|help|about|privacy|terms|contact|agreement|feedback|download|"
    r"app|client|software|user|member|vip|pay|recharge|topup|notice|announce|"
    r"cookie|policy|support|donate|shop|store)(?:/|$|\.)",
    re.I,
)
CHAPTER_PATH = re.compile(
    r"(?:chapter|episode|read|view|page_direct)[^/]*[/_-]?\d+"
    r"|/manga/[^/]+/[0-9]+[^/]*/?$"
    r"|/m[1-9]\d*/$"
    r"|/\d{1,8}(?:\.html?)?/?$",
    re.I,
)
BAD_LINK = re.compile(
    r"(?:login|logout|signin|signup|register|account|profile|search|tag|category|author|"
    r"lostpassword|reset-password|forgot|wp-admin|wp-login|cart|checkout|"
    r"privacy|terms|about|contact|dmca|report|favou?r|bookmark|share|comment|"
    r"javascript:|mailto:|#)",
    re.I,
)
# 3.9.32：这里的 `ads` 以前会命中「uplo**ads**」——所有 /uploads/ 目录下的图页
# 都被当广告丢掉，这正是「章节里只剩广告、正片不见了」的主因之一。改成要独立成词。
BAD_IMAGE = re.compile(
    r"(?:logo|avatar|icon|banner|emoji|spinner|loading|placeholder|pixel|1x1|"
    r"advert|adsbygoogle|g-mh-lite|qr|share|wechat|favicon|blank|transparent|button|badge|"
    r"cover-small|thumbnail|dflazy|/themes/|site-assets|myid\.png)",
    re.I,
)
AD_PATH = re.compile(r"(?:^|[/_.-])ads?(?:[/_.-]|$)", re.I)
# 3.9.23：统计/广告像素常被当成正文图（例如 histats 的 0.gif），
# 一旦混进页表，阅读器就会整页“加载失败”。这里按域名和路径特征直接排除。
TRACKING_HOST = re.compile(
    r"(?:histats|google-analytics|googletagmanager|doubleclick|googlesyndication|"
    r"scorecardresearch|quantserve|hm\.baidu|cnzz|mmstat|atlas\.wang|mmstat\.com|"
    r"gstatic\.com/images|connect\.facebook|bat\.bing|clarity\.ms|"
    r"counter\.yadro|top\.mail\.ru|statcounter|clicky\.com|mixpanel|segment\.io)",
    re.I,
)
TRACKING_PATH = re.compile(
    r"(?:^|/)(?:0|1x1|blank|spacer|pixel|beacon|track|tracker|counter|stat|stats|"
    r"analytics|impression|viewed)(?:\.(?:gif|png|jpg|jpeg|webp))?$",
    re.I,
)
# WordPress 生成的缩略图（-212x300.jpg）属于列表页其它作品，不是这一话的正文页。
WP_THUMBNAIL = re.compile(r"-\d{2,4}x\d{2,4}\.(?:jpe?g|png|webp|gif|avif)$", re.I)
IMAGE_EXT = re.compile(r"\.(?:jpe?g|png|webp|gif|avif)(?:$|[?#])", re.I)
# 广告/推广容器：图片本身没有特征时，靠祖先节点的 class/id 认出来。
AD_BOX = re.compile(
    r"(?:^|[\s_-])(?:ads?|advert\w*|adsbygoogle|gg|guanggao|banner|promo\w*|sponsor\w*|"
    r"recommend\w*|tuiguang|notice|tips|popup|modal)(?:$|[\s_-])", re.I)
# 只放真正的广告网络。googleusercontent / blogspot / wp.com 虽然常被拿来放广告，
# 但大量东南亚、南美站点也正把图页托管在这些域名上，硬禁会误杀正片。
AD_HOST = re.compile(
    r"(?:doubleclick\.net|googlesyndication\.com|adservice\.google\.com|"
    r"taboola\.com|outbrain\.com|popads\.net|propellerads\.com|adsterra\.com|"
    r"exoclick\.com|juicyads\.com|histats\.com|statcounter\.com|clarity\.ms|hotjar\.com)", re.I)
# 这些域名既是图床也是广告位，不能一刀切禁掉，只能排到最后。
SUSPECT_HOST = re.compile(
    r"(?:googleusercontent\.com|blogspot\.com|wp\.com|gstatic\.com|googleapis\.com)", re.I)
# 正片容器：chapter / reader / content / chimg 这一类。命中就只认容器里的图。
READER_BOX = re.compile(
    r"(?:chapter|chimg|reader|reading|comic|manga|manhwa|page|content|view|image[-_]?list|"
    r"scans?|gallery|slides?)", re.I)


def _is_tracking_image(url: str) -> bool:
    if not url:
        return False
    parts = urlsplit(url)
    if TRACKING_HOST.search(parts.netloc or ""):
        return True
    if WP_THUMBNAIL.search(parts.path or ""):
        return True
    return bool(TRACKING_PATH.search(parts.path or ""))


def register(source: str, home: str):
    try:
        parts = urlsplit(home or "")
    except ValueError:
        return
    if parts.scheme in {"http", "https"} and parts.netloc:
        HOMES[source] = f"{parts.scheme}://{parts.netloc}".lower()


def supports(source: str) -> bool:
    return source in HOMES


def _load_mirror_hosts() -> None:
    global _MIRROR_MTIME
    try:
        _MIRROR_MTIME = MIRROR_FILE.stat().st_mtime
    except OSError:
        _MIRROR_MTIME = 0.0
    try:
        data = json.loads(MIRROR_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if isinstance(data, dict):
        for source, hosts in data.items():
            if isinstance(hosts, list) and hosts:
                MIRROR_HOSTS[str(source)] = {str(h).lower() for h in hosts if h}


def _refresh_mirror_hosts() -> None:
    """多进程场景（巡检脚本写、服务进程读）下按 mtime 重新加载镜像域表。"""
    try:
        mtime = MIRROR_FILE.stat().st_mtime
    except OSError:
        return
    if mtime > _MIRROR_MTIME:
        _load_mirror_hosts()


def _save_mirror_hosts() -> None:
    with _MIRROR_LOCK:
        try:
            payload = {source: sorted(hosts) for source, hosts in MIRROR_HOSTS.items() if hosts}
            MIRROR_FILE.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError:
            pass


_load_mirror_hosts()


def _site_domain(host: str) -> str:
    labels = host.split(".")
    if len(labels) >= 3 and labels[-2] in {"com", "co", "org", "net"} and labels[-1] in {
            "cn", "uk", "jp", "kr", "tw", "hk", "sg", "au", "nz"}:
        return ".".join(labels[-3:])
    return ".".join(labels[-2:]) if len(labels) >= 2 else host


def _hosts(source: str) -> set[str]:
    _refresh_mirror_hosts()
    home = HOMES.get(source, "")
    host = urlsplit(home).netloc.lower()
    if not host:
        return set(MIRROR_HOSTS.get(source) or ())
    bare = host[4:] if host.startswith("www.") else host
    hosts = {host, bare, "www." + bare, _site_domain(host)}
    # 3.9.30：国内小说站常年换域名，搜索页会跳到镜像域（yetianlian.com →
    # xyetianlian.com、xqishuta.com → xqishuta.org）。搜索命中后把镜像域
    # 记下来，否则作品在镜像域上会被 valid() 判成站外链接，目录直接空掉。
    for extra in MIRROR_HOSTS.get(source) or ():
        hosts.add(extra)
        hosts.add("www." + extra)
        hosts.add(_site_domain(extra))
    return hosts


def allow_host(source: str, url: str) -> None:
    """把搜索实际落到的域名记成该来源的可用域名，供 valid()/目录解析使用。"""
    try:
        host = urlsplit(url).netloc.lower()
    except ValueError:
        return
    if not host or not supports(source):
        return
    if host in _hosts(source):
        return
    hosts = MIRROR_HOSTS.setdefault(source, set())
    hosts.add(host[4:] if host.startswith("www.") else host)
    _save_mirror_hosts()


def valid(source: str, url: str) -> bool:
    if not supports(source) or not isinstance(url, str) or len(url) > 2048:
        return False
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    if parts.scheme not in {"http", "https"} or parts.fragment or not parts.path:
        return False
    host = parts.netloc.lower()
    home_host = urlsplit(HOMES.get(source, "")).netloc.lower()
    return host in _hosts(source) or (
        bool(home_host) and _site_domain(host) == _site_domain(home_host))


def is_chapter_like(url: str) -> bool:
    try:
        parts = urlsplit(url)
        raw = unquote(parts.path + ("?" + parts.query if parts.query else ""))
    except ValueError:
        return False
    return bool(re.search(
        r"(?:chapter|episode|page_direct|chapter_slot|/read(?:er)?/|/view/|/p/\d+"
        r"|ตอนที่|capítulo|chương|第\s*[0-9一二三四五六七八九十百千]+\s*[话話回章])",
        raw, re.I,
    )) or bool(re.search(r"/0_[0-9]+/?$", raw)) or bool(re.search(
        # 3.9.38：mangakatana 一类站把章节写成 /manga/slug.2010/c1978，以前认不出来，
        # 于是把章节页当作品页去解析目录，必然解析出 0 个章节。
        r"/c\d+(?:/)?$", raw, re.I)) or bool(re.search(
        # 3.9.32：中文小说站的章节页常写成 /yt116289/43396496.html（书号/8位章节号），
        # 以前认不出来，被当成作品页，于是把侧栏分类链接当成了目录。
        r"/[a-z]*\d{4,}/[a-z]?\d{6,}(?:\.s?html?)?$", raw, re.I)) or bool(re.search(
        # 4.2.5：有些小说站章节写成 /book/0/106/122723.html 或 /books/1/1.html，
        # 书号/中间目录/章节号 .html；以前认不出来，服务端会把它当作品页去解析侧栏目录。
        r"/(?:books?|novel|xiaoshuo)/\d+(?:/\d+)+\.s?html?$", raw, re.I)) or bool(re.search(
        # alpha.8：/mzwread/4379_1730838.html 这类「read 段前缀 + 书号_章节号」两段式，
        # 旧规则只认 /read/ 边界，整批中文镜像目录被误判成非章节。
        r"/[\w-]*read/\d+_\d+(?:\.s?html?)?$", raw, re.I))


def valid_image(url: str) -> bool:
    if not isinstance(url, str) or len(url) > 4096:
        return False
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    return (parts.scheme in {"http", "https"} and bool(parts.netloc)
            and not parts.fragment and bool(IMAGE_EXT.search(parts.path)))


def _text(node, path: str = ".") -> str:
    value = p.value(node, path) or ""
    return re.sub(r"\s+", " ", value).strip()


def _bridge_page(url: str):
    """Android WebView 兜底：HTTP/TLS 被站點攔住時，用系統 WebView 再取一次 HTML。

    3.9.17：部分中文站对 Python requests 的 TLS 指纹/UA 很敏感，端口和代理都
    通，但 `p.page` 仍会 403/超时。手机端已经有 WebView 桥，直接让 WebView
    加载页面并返回 outerHTML，能救回这类“能搜到、点开 fail to fetch”的来源。
    桌面没有 Java 桥时立即返回 None，不影响原链路。
    """
    try:
        import webview_bridge  # noqa: PLC0415
        if not webview_bridge.available():
            return None
        result = webview_bridge.fetch(
            url,
            "async function(){"
            "await new Promise(function(r){setTimeout(r,900);});"
            "return document.documentElement ? document.documentElement.outerHTML : '';"
            "}",
            timeout_ms=16000,
        )
        body = result.get("value") if isinstance(result, dict) else ""
        if not result.get("ok") or not isinstance(body, str) or len(body) < 300:
            return None
        return p.html.fromstring(body)
    except Exception:  # noqa: BLE001
        return None


def _page(source: str, url: str):
    # 3.9.15：大量 Legado 小说的裸域会 301 到 www/镜像域；通用阅读器需要
    # 跟随这种受控跨站跳转，否则会在目录阶段就报“来源跳转到了其他站点”。
    # 先直连一次，失败再用本机代理一次；不走 DoH/TLS 多级回退，
    # 避免一个慢站在用户点章节时叠出 100 秒以上的等待。
    try:
        return p.page(url, timeout=(4, 10), max_bytes=12_000_000, redirects=True,
                      allow_cross_site=True, preferred="direct", failover=False,
                      referer=HOMES.get(source, ""))
    except p.SourceError as first_exc:
        # 4.2.5：不少中文小说站对桌面 UA 直接返回 404/403，只给手机 UA 正常页
        # （笔趣阁/燃文系克隆模板）。先补一次手机 UA 直连，再走代理兜底。
        if str(first_exc).startswith(("HTTP 404", "HTTP 403")):
            try:
                return p.page(url, timeout=(4, 10), max_bytes=12_000_000, redirects=True,
                              allow_cross_site=True, preferred="direct", failover=False,
                              referer=HOMES.get(source, ""),
                              extra_headers={"User-Agent": MOBILE_USER_AGENT})
            except p.SourceError:
                pass
        try:
            return p.page(url, timeout=(4, 8), max_bytes=12_000_000, redirects=True,
                          allow_cross_site=True, preferred="proxy", failover=False,
                          referer=HOMES.get(source, ""))
        except p.SourceError:
            tree = _bridge_page(url)
            if tree is not None:
                return tree
            raise


def _title(tree, fallback: str = "") -> str:
    for expr in ("//meta[@property='og:title']/@content",
                 "//meta[@name='twitter:title']/@content",
                 "(//h1)[1]", "(//*[contains(@class,'title')])[1]", "//title"):
        value = p.value(tree, expr)
        if value and value.strip():
            value = re.sub(r"\s*[-|_]\s*(?:.*?)(?:漫画|小说|manga|comic|novel|阅读|在線|在线)?\s*$", "", value,
                           flags=re.I).strip()
            if value:
                return value
    return fallback


def _looks_like_page_image(url: str) -> bool:
    if not url or url.startswith(("data:", "blob:")):
        return False
    if _is_tracking_image(url):
        return False
    if BAD_IMAGE.search(url) or AD_PATH.search(urlsplit(url).path or "") or re.search(
            r"images-delivery|doubleclick|googlesyndication|ufabet|spacer|blank\.gif|"
            # 中文小说站侧栏推荐位常用 123s.jpg 小封面，或 /app/mm.png 站徽；
            # 它们混进章节图验后会把纯文字章节误判成「6 页漫画」。
            r"(?:^|/)\d{2,8}s\.(?:jpe?g|png|webp)$|/app/[^/]+\.(?:jpe?g|png|webp|gif)$|"
            r"/(?:erweima|qrcode|qr_code|mobile|wechat|weixin)[^/]*\.(?:png|jpe?g|webp|gif)$|"
            r"/(?:book|cover|coverimages?)/\d+x\d+/|/material_picture/",
            url, re.I) or AD_HOST.search(urlsplit(url).hostname or ""):
        return False
    path = urlsplit(url).path
    if IMAGE_EXT.search(path):
        return True
    # 有些站点图片没有扩展名，但路径里有 /image/、/page/；仍保留
    return bool(re.search(r"/(?:image|images|page|pages|pic|photo|upload|files)/", path))


def _page_number(url: str) -> int | None:
    """正片文件名几乎都带顺序号：001.jpg、..._003.webp。"""
    stem = urlsplit(url).path.rsplit("/", 1)[-1]
    stem = re.sub(r"\.[a-z0-9]{2,5}$", "", stem, flags=re.I)
    match = None if re.search(r"\d+x\d+$", stem) else re.search(r"(?<!\d)(\d{2,4})$", stem)
    return int(match.group(1)) if match else None


def _sequence_filter(urls: list[str]) -> list[str]:
    """一话里只要有一串带序号的图，站徽、封面、广告（都没有序号）就该被剔掉。"""
    numbered = [url for url in urls if _page_number(url) is not None]
    if len(numbered) >= 3 and len(numbered) < len(urls):
        return numbered
    return urls


def _drop_animations(urls: list[str]) -> list[str]:
    """漫画图页是 jpg/png/webp；一话里混进来的 .gif 基本是广告动图。"""
    still = [url for url in urls if not re.search(r"\.gif(?:$|[?#])", url, re.I)]
    return still if len(still) >= 3 else urls


def _demote_suspects(urls: list[str]) -> list[str]:
    """同页里最靠前的常常是站方塞的广告图；把它们挪到队尾，页码从正片开始。

    稳定排序，正片之间的相对顺序不变。
    """
    real = [url for url in urls if not SUSPECT_HOST.search(urlsplit(url).hostname or "")]
    suspect = [url for url in urls if SUSPECT_HOST.search(urlsplit(url).hostname or "")]
    if len(real) >= 3:
        return real + suspect
    return urls


def _dominant_host(urls: list[str]) -> list[str]:
    """正片通常集中在一个图床上（001.jpg、002.jpg…）；广告来自各处、数量少。

    保留张数最多的那个主机（以及同域镜像），只有它明显不占多数时才原样返回。
    """
    if len(urls) < 4:
        return urls
    groups: dict[str, list[str]] = {}
    for url in urls:
        host = (urlsplit(url).hostname or "").lower()
        groups.setdefault(host, []).append(url)
    host, best = max(groups.items(), key=lambda pair: len(pair[1]))
    if len(best) * 2 < len(urls):
        return urls
    keep = p._site(host) if host else ""
    return [url for url in urls
            if p._site((urlsplit(url).hostname or "").lower()) == keep] or urls


def _image_urls(tree, base: str) -> list[str]:
    urls: list[str] = []
    seen: set[str] = set()

    def in_ad_box(node) -> bool:
        """3.9.32：广告图地址往往一点特征都没有（/uploads/2024/05/xx.jpg），
        唯一稳定的线索是它挂在 ad/banner/sponsor 这类容器里。"""
        parent = node.getparent()
        depth = 0
        while parent is not None and depth < 4:
            marker = " ".join(filter(None, (parent.get("class") or "", parent.get("id") or "")))
            if marker and AD_BOX.search(marker):
                return True
            parent = parent.getparent()
            depth += 1
        return False

    def banner_sized(node) -> bool:
        try:
            width = int(re.sub(r"\D", "", node.get("width") or "") or 0)
            height = int(re.sub(r"\D", "", node.get("height") or "") or 0)
        except ValueError:
            return False
        return bool(width and height and (width, height) in p.AD_SIZES
                    or (width >= 240 and height and height < 120))

    def in_reader_box(node) -> bool:
        """正片几乎一定在 chapter/content/reader 这类容器里；广告散落在侧栏和正文之外。"""
        parent = node.getparent()
        depth = 0
        while parent is not None and depth < 5:
            marker = " ".join(filter(None, (parent.get("class") or "", parent.get("id") or "")))
            if marker and READER_BOX.search(marker):
                return True
            parent = parent.getparent()
            depth += 1
        return False

    def add(raw: str, alt: str = ""):
        raw = (raw or "").strip()
        # 有些站把 srcset 的 "2x" 描述符直接塞进 src："...png 2x"。
        raw = re.sub(r"\s+\d+(?:\.\d+)?[wx]$", "", raw).strip()
        if not raw or raw.startswith(("data:", "blob:")):
            return
        if alt and (BAD_IMAGE.search(alt) or re.search(r"loading|placeholder|logo|banner", alt, re.I)):
            return
        # srcset: 取最后一个候选，通常是最大图
        if "," in raw and (" " in raw or "w" in raw):
            raw = raw.split(",")[-1].strip().split(" ")[0]
        absolute = html.unescape(urljoin(base, raw))
        if not absolute.startswith(("https://", "http://")) or absolute in seen:
            return
        if not _looks_like_page_image(absolute):
            return
        seen.add(absolute)
        urls.append(absolute)

    boxed: list[str] = []
    for node in tree.xpath("//img | //source"):
        alt = (node.get("alt") or "").strip()
        if in_ad_box(node) or banner_sized(node):
            continue
        before = len(urls)
        # 懒加载站常见的顺序：data-original > data-src > src；src 经常只是占位图。
        for attr in ("data-original", "data-src", "data-lazy-src", "data-url",
                     "data-echo", "data-srcset", "srcset", "src"):
            add(node.get(attr) or "", alt)
        if len(urls) > before and in_reader_box(node):
            boxed.extend(urls[before:])

    # 3.9.32：章节页里同时混着正片和站方广告（广告往往挂在 blogger/图床域名上）。
    # 只要有一批图落在 chapter/reader 容器里，就只认这一批。
    if len(boxed) >= 2:
        return list(dict.fromkeys(boxed))

    if len(urls) >= 3:
        return _dominant_host(_sequence_filter(_demote_suspects(_drop_animations(urls))))

    # 3.9.15：不少站把图页 URL 塞在 JSON/JS 里，DOM 里只有一张占位图。
    # 只接受明确的图片扩展名或 /image/ 路径；且至少 2 张才当成正文，
    # 否则单张图很可能是封面或广告。
    script_urls: list[str] = []
    script_seen: set[str] = set()
    for script in tree.xpath("//script/text()"):
        if len(script) > 400_000:
            continue
        # 3.9.43：reader 站把图页列表写成 JSON（var pages=[{"url":"https:\/\/..."}]），
        # 反斜杠转义会让旧正则整段匹配不到，于是「一话只有一张图」。先还原一次。
        if "\\/" in script:
            script = script.replace("\\/", "/")
        for raw in re.findall(r"""["']([^"'\\\s<>]{4,600}\.(?:jpg|jpeg|png|webp|gif|avif)(?:\?[^"'\\\s<>]*)?)["']""",
                              script, re.I):
            if raw.startswith(("data:", "blob:")):
                continue
            absolute = html.unescape(urljoin(base, raw))
            if not _looks_like_page_image(absolute) or absolute in script_seen:
                continue
            script_seen.add(absolute)
            script_urls.append(absolute)
    if len(script_urls) > len(urls):
        return script_urls
    return urls


def _script_chapter_links(tree, source: str, base: str) -> list[dict]:
    """3.9.26：章节列表由前端渲染的站（Next.js/Nuxt/Vue），DOM 里没有章节 <a>，
    但章节地址常以字符串形式内嵌在 __NEXT_DATA__ / __NUXT__ / 初始化 JSON 里。
    只收同站、且落在章节特征路径上的地址，仍然要过首图实测。"""
    hosts = _hosts(source)
    out: list[dict] = []
    seen: set[str] = set()
    # 章节必须落在作品页的路径前缀下，避免把站点全局 JS 里出现的
    # /chapter/... 字样拼成“目录”（曾出现 /user-settings/ 凑出 21 章）。
    prefix = urlsplit(base).path.rstrip("/") + "/"
    for script in tree.xpath("//script/text()"):
        if len(script) > 800_000:
            continue
        for raw in re.findall(r"""["']([^"'\s<>]{4,300})["']""", script):
            if raw.startswith(("data:", "blob:", "javascript:", "#")):
                continue
            target = urljoin(base, html.unescape(raw))
            try:
                parts = urlsplit(target)
            except ValueError:
                continue
            if parts.scheme not in {"http", "https"} or parts.netloc.lower() not in hosts:
                continue
            if prefix and not parts.path.startswith(prefix):
                continue
            if target == base or target in seen or not is_chapter_like(target):
                continue
            seen.add(target)
            name = unquote(parts.path.rstrip("/").rsplit("/", 1)[-1]) or "chapter"
            out.append({"url": target, "title": name[:120]})
    # 只有一条多半是噪声（推荐位、站点导航），至少两条才当目录。
    return out if len(out) >= 2 else []


def _chapter_links(tree, source: str, base: str) -> list[dict]:
    links: list[dict] = []
    seen: set[str] = set()
    labels: set[str] = set()
    hosts = _hosts(source)
    for node in tree.xpath("//a[@href]"):
        href = html.unescape((node.get("href") or "").strip())
        if not href or href.startswith(("javascript:", "mailto:", "#")):
            continue
        target = urljoin(base, href)
        try:
            parts = urlsplit(target)
        except ValueError:
            continue
        # 3.9.15：不少 Legado/中文源只提供 http，不能只放行 https。
        if parts.scheme not in {"http", "https"} or parts.netloc.lower() not in hosts:
            continue
        if target == base or target in seen or BAD_LINK.search(target):
            continue
        # 3.9.42：页脚/侧栏的「帮助、关于、登录、客户端下载、用户协议」也会被章节
        # 正则命中（例如 tadu 的 /help/reader 被当成第 1 话），先按路径挡掉。
        if UTILITY_PATH.search(parts.path):
            continue
        label = _text(node) or node.get("title") or node.get("aria-label") or ""
        path = parts.path + ("?" + parts.query if parts.query else "")
        work_like = bool(re.search(
            r"/(?:book|books|novel|xiaoshuo|info|manga|comic|series)/\d+/?$", path, re.I))
        if not label:
            # 4.2.5：部分小说站的章节入口是图标链接（/read/1234/0.html，文字为空），
            # 旧逻辑直接跳过，只剩侧栏推荐；这里只对明确的阅读路径给占位标题。
            if CHAPTER_PATH.search(path) and not work_like and re.search(
                    r"/(?:read|chapter|episode|view)/", path, re.I):
                label = "章节"
            else:
                continue
        label = re.sub(r"\s+", " ", label).strip()
        if re.search(r"查看所有|所有章|目錄|目录|chapter\s*list|all\s+chapters", label, re.I):
            continue
        # 首页/目录页的“更新至第 N 话”是其它作品入口，不是这一部的章节。
        if re.search(r"更新至|最新话|開始閱讀|开始阅读|在线阅读|查看全部|更多", label):
            continue
        # 侧栏推荐作品的 /book/123/ 也是纯数字结尾；没有章节字样时不能当章节。
        if work_like and not CHAPTER_HINT.search(label):
            continue
        if not (CHAPTER_HINT.search(label) or CHAPTER_HINT.search(path)
                or CHAPTER_PATH.search(path)):
            continue
        if len(label) > 120:
            continue
        # 同一话在不同 section 的重复入口只保留第一个
        normalized = re.sub(r"\s+", "", label).lower()
        if normalized in labels:
            continue
        labels.add(normalized)
        seen.add(target)
        links.append({"url": target, "title": label[:120]})
    # 有些目录页把章节放在同一路径的递增页码里，上面已经覆盖；
    # 如果链接文字全是“阅读”，仍按路径筛选。
    # 有些站点会在作品页侧栏推荐其它作品（/2/、/3/），它们的链接文字
    # 也能被章节正则命中。若存在与当前作品同路径前缀的链接，只保留这一组；
    # 没有同前缀时再退回全量，兼容章节放在 /read/ 等独立路径的站点。
    # 3.9.26：DOM 里一个章节链接都没有时（前端渲染站），退到内嵌 JSON 里找。
    if not links:
        links = _script_chapter_links(tree, source, base)
    try:
        prefix = urlsplit(base).path.rstrip("/") + "/"
    except ValueError:
        prefix = ""
    if prefix and len(prefix) > 2:
        same_work = [item for item in links if urlsplit(item["url"]).path.startswith(prefix)]
        if same_work:
            links = same_work
    return links


def _text_body(tree) -> str:
    candidates = (
        "//article",
        "//*[contains(@class,'article-content')]",
        "//*[contains(@class,'chapter-content')]",
        "//*[contains(@class,'entry-content')]",
        "//*[contains(@class,'post-content')]",
        "//*[contains(@class,'novel-content')]",
        "//*[contains(@class,'read-content')]",
        "//*[contains(@class,'content')]",
        "//main",
        "//body",
    )
    for expr in candidates:
        nodes = tree.xpath(expr)
        if not nodes:
            continue
        for node in nodes:
            for discard in node.xpath(".//script | .//style | .//nav | .//footer | .//header"):
                discard.drop_tree()
            blocks = [b for b in node.xpath(".//p | .//h1 | .//h2 | .//h3 | .//h4")
                      if len(_text(b)) >= 8]
            text = "\n".join(_text(b) for b in blocks)
            if len(text) >= 150:
                return text
    return ""


def _novel_body(tree) -> str:
    """中文小说站的正文常常直接塞在一个没有语义类名的 div 里（class="text"），
    段落之间用 <br> 分隔，既没有 <p> 也没有 article，_text_body 抓不到。
    这里挑“汉字最多、导航词最少”的那一块，按 <br> 还原分段。
    """
    nav = re.compile(r"首页|排行|推荐|登录|注册|书架|目录|投票|章节列表|手机阅读|字体|"
                     r"最新网址|记住本站|最快更新|无广告|请收藏|天才一秒记住|"
                     r"上一章|下一章|上一回|下一回|返回目录|免责声明|版权所有|版权归|声明|"
                     r"扫码|二维码|关注公众号|书友群|QQ群|网站地图|本书仅供|学习交流|"
                     r"转载请保留|感谢您的阅读|本章未完|点击下一页|章节内容缺失|最新章节|"
                     r"previous chapter|next chapter|chapter list|disclaimer|all rights reserved|"
                     r"thanks for reading|advertisement|sponsor chapter|source:|translated by", re.I)
    punct_only = re.compile(r"^[\s\W_]+$", re.U)
    # alpha.11：分页标记行、单字号按钮行与整行工具按钮文案，不是正文段落。
    page_mark = re.compile(r"^\s*第\s*[\(（]?\s*\d+\s*/\s*\d+\s*[\)）]?\s*页\s*$")
    font_button = re.compile(r"^[大中小]$")
    button_term = re.compile(
        r"^(?:换手|关灯|存书签|全屏阅读|换肤|夜间模式|收藏本书|页面浏览|章节跳转|返回书页|"
        r"手机版|电脑版|朗读本章|听书本章)\s*(?:-->|→)?$", re.I)
    best, best_score = "", 0
    for node in tree.xpath("//div|//article|//section|//dd"):
        for discard in node.xpath(".//script | .//style | .//nav | .//footer | .//header"):
            discard.drop_tree()
        raw = etree.tostring(node, method="html", encoding="unicode") if hasattr(etree, "tostring") else ""
        plain = re.sub(r"\s+", " ", "".join(node.itertext())).strip()
        han = len(re.findall(r"[\u4e00-\u9fff]", plain))
        if han < 300:
            continue
        # 导航词占比高的块（侧栏、排行榜）直接排除
        noise = len(nav.findall(plain))
        score = han - noise * 40
        if score <= best_score:
            continue
        if raw:
            raw = re.sub(r"(?i)<br\s*/?>", "\n", raw)
            raw = re.sub(r"(?i)</p\s*>", "\n", raw)
            text = html.unescape(re.sub(r"<[^>]+>", "", raw))
        else:
            text = plain
        lines = [line.strip() for line in text.splitlines()]
        lines = [line for line in lines
                 if line and not punct_only.search(line) and not nav.search(line)
                 and not page_mark.search(line) and not font_button.search(line)
                 and not button_term.match(line)]
        joined = "\n".join(lines).strip()
        if len(joined) < 300:
            continue
        best, best_score = joined, score
    return best


def _script_base64_text(tree) -> str:
    """4.2.5：部分中文小说站把整章正文按段 base64 后写进 `<script>`（document.writeln(...)）。
    这些是页面自己要展示的正文，不是受保护内容；解码后按段落拼回来。"""
    parts: list[str] = []
    seen: set[str] = set()
    for raw in tree.xpath("//script/text()"):
        for token in re.findall(r"['\"]([A-Za-z0-9+/]{40,}={0,2})['\"]", raw or ""):
            try:
                blob = base64.b64decode(token + "=" * (-len(token) % 4)).decode("utf-8", "ignore")
            except Exception:  # noqa: BLE001
                continue
            if not re.search(r"[\u4e00-\u9fff]", blob):
                continue
            blob = re.sub(r"(?i)</p\s*>|<br\s*/?>", "\n", blob)
            plain = html.unescape(re.sub(r"<[^>]+>", "", blob))
            for line in plain.splitlines():
                line = re.sub(r"\s+", " ", line).strip()
                if len(line) >= 8 and line not in seen:
                    seen.add(line)
                    parts.append(line)
    return "\n".join(parts)


def _text_item(tree, source: str, url: str, title: str) -> dict | None:
    text = _text_body(tree)
    if len(text) < 150:
        text = _novel_body(tree)
    if len(text) < 150:
        return None
    item = {"mode": "text", "title": title or _title(tree), "text": text,
            "series": title or _title(tree), "series_url": url, "language": "",
            "scope": "web-original"}
    for key, words in (("previous", ("上一章", "上一回", "prev", "previous")),
                       ("next", ("下一章", "下一回", "next"))):
        for node in tree.xpath("//a[@href]"):
            label = (_text(node) + " " + (node.get("rel") or "")).lower()
            if any(word.lower() in label for word in words):
                target = urljoin(url, node.get("href") or "")
                if valid(source, target):
                    item[key] = target
                    break
    return item


SEQ_PAGE = re.compile(r"^(?P<dir>.*/)(?P<stem>[^/]*?)(?P<num>\d{1,4})\.(?P<ext>jpe?g|png|webp|gif)$", re.I)
IMAGE_MAGIC = (b"\xff\xd8\xff", b"\x89PNG", b"RIFF", b"GIF8", b"BM")


PAGE_LINK = re.compile(r"/(?:page|p)/\d{1,4}/?$", re.I)


def _expand_paged_reader(source: str, tree, url: str, images: list[str], limit: int = 60) -> list[str]:
    """reader 型站点把一话拆成 page/1、page/2… 每页一张图，首屏只有第 1 张。

    3.9.43：juinjutsureader / mangatellers 这类站的作品页只有一个 <img>，
    但顶栏有 page/1..page/N 的分页链接。顺着这些链接把剩余图页取回来，
    否则阅读器里一话只有一张图。
    """
    if len(images) > 3:
        return images
    links: dict[int, str] = {}
    for node in tree.xpath("//a[@href]"):
        href = node.get("href") or ""
        if not PAGE_LINK.search(href.split("?")[0]):
            continue
        absolute = urljoin(url, href)
        number = int(re.sub(r"\D", "", href.rstrip("/").rsplit("/", 1)[-1]) or 0)
        if number and absolute not in links.values():
            links.setdefault(number, absolute)
    if len(links) < 2:
        return images
    merged = list(images)
    seen = set(merged)
    misses = 0
    for number in sorted(links)[:limit]:
        target = links[number]
        if target in seen:
            continue
        if any(target == value for value in seen):
            continue
        try:
            block = _page(source, target)
            found = _image_urls(block, target)
        except Exception:  # noqa: BLE001
            found = []
        new = [item for item in found if item not in seen]
        if not new:
            misses += 1
            if misses >= 3:
                break
            continue
        misses = 0
        for item in new:
            if item not in seen:
                seen.add(item)
                merged.append(item)
    return merged


def _probe_numbered_pages(images: list[str], limit: int = 60) -> list[str]:
    """001.jpg / 00.jpg 这类连续编号图页：HTML 只给第一张，剩下的靠编号顺推。

    3.9.43：juinjutsureader、oriyami、mangatellers、ritharscans、kitsunedawn
    这一批阅读器的章节 HTML 里只有 `.../001.jpg`，其余图页由 JS 按 002、003
    依次拼出来。以前通用解析只能拿到 1 页，用户在阅读器里看到「一话只有一张
    图」。这里按编号探测：连续 2 个编号不存在就停，最多补 limit 张。
    """
    if not images:
        return images
    base_image = ""
    for value in images:
        match = SEQ_PAGE.match(urlsplit(value).path)
        if match and int(match.group("num")) <= 1 and not re.search(r"site-assets|/assets/", value):
            base_image = value
            break
    if not base_image:
        return images
    last = urlsplit(base_image).path
    match = SEQ_PAGE.match(last)
    if not match:
        return images
    width = len(match.group("num"))
    start = int(match.group("num"))
    if start > 1:
        return images
    prefix = f"{urlsplit(base_image).scheme}://{urlsplit(base_image).netloc}{match.group('dir')}{match.group('stem')}"
    ext = match.group("ext")
    added: list[str] = []
    misses = 0
    number = start + 1

    def exists(value: str) -> bool:
        try:
            raw = p.fetch(value, timeout=(3, 5), max_bytes=256, failover=False, referer=base_image)
            blob = getattr(raw, "content", raw)
            return isinstance(blob, (bytes, bytearray)) and bytes(blob[:4]).startswith(IMAGE_MAGIC)
        except Exception:  # noqa: BLE001
            return False

    # 3.9.43：一话动辄 30+ 页，串行探测会拖到十几秒；按 8 张一批并发探测。
    while number < start + limit and misses < 2:
        batch = [f"{prefix}{n:0{width}d}.{ext}"
                 for n in range(number, min(number + 8, start + limit))]
        with ThreadPoolExecutor(max_workers=8) as pool:
            verdicts = list(pool.map(exists, batch))
        hit = False
        for value, ok in zip(batch, verdicts):
            if ok:
                added.append(value)
                misses = 0
                hit = True
            else:
                if hit:
                    break
                misses += 1
                if misses >= 2:
                    break
        if not hit and misses >= 2:
            break
        number += 8
    if added:
        # 编号系列才是正片；顺手把 more.png、logo 这类站点图标剔掉。
        rest = [value for value in images
                if value != base_image and not re.search(r"site-assets|/assets/|more\.png$|logo", value, re.I)]
        return [base_image] + added + rest
    return images


def _image_item(tree, url: str, title: str) -> dict | None:
    images = _image_urls(tree, url)
    if not images:
        return None
    if len(images) <= 2 and len(_text_body(tree)) < 600:
        images = _probe_numbered_pages(images)
    # 少于 2 张时，如果正文也很长，优先当小说；否则仍当单页漫画。
    if len(images) == 1 and len(_text_body(tree)) >= 600:
        return None
    return {"mode": "image", "title": title or _title(tree), "series": title or _title(tree),
            "series_url": url, "language": "", "images": images,
            "pages": images, "scope": "web-original"}


def _next_text_page(tree, current: str, source: str) -> str:
    """4.2.5：部分中文小说站把一章切成 `xxx.html` / `xxx_1.html` / `xxx_2.html`，
    旧逻辑只读第一页（100-300 字）会误判为正文过短。只跟随同一章节文件的页号后缀。"""
    cur = urlsplit(current)
    cur_match = re.match(r"^(.*?)(?:_(\d+))?(\.s?html?)$", cur.path, re.I)
    if not cur_match:
        return ""
    stem, suffix = cur_match.group(1), cur_match.group(2)
    found_next = False
    for anchor in tree.iter("a"):
        href = (anchor.get("href") or "").strip()
        label = re.sub(r"\s+", "", "".join(anchor.itertext()))
        if not href or ("下一页" not in label and "下一章" not in label):
            continue
        candidate = urljoin(current, href)
        parts = urlsplit(candidate)
        if parts.netloc != cur.netloc or candidate == current:
            continue
        m = re.match(r"^(.*?)(?:_(\d+))?(\.s?html?)$", parts.path, re.I)
        if not m or m.group(1) != stem:
            continue  # 不同章节文件（例如直接指向下一章）不能当成本章分页
        if suffix is None and m.group(2) != "1":
            continue
        found_next = True
        return candidate
    return ""


# --- MangaBZ（dm5 家族打包 JS）专用解码 ---
_MANGABZ_HOST = "www.mangabz.com"
_MANGABZ_API = "https://www.mangabz.com/chapterimage.ashx"


def _packed_dm5(text: str) -> str:
    """解 dm5 / MangaBZ chapterimage.ashx 的 Dean-Edwards p,a,c,k,e,d 包。"""
    match = re.search(
        r"eval\(function\(p,a,c,k,e,d\)\{.*?\}\('(.*?)',(\d+),(\d+),'(.*?)'\.split\('\|'\),0,\{\}\)\)",
        text or "", re.S)
    if not match:
        return ""
    payload, base, count, words = (match.group(1), int(match.group(2)),
                                   int(match.group(3)), match.group(4).split("|"))

    def token(number: int) -> str:
        def one(value: int) -> str:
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


def _mangabz_field(html: str, name: str, default: str = "") -> str:
    match = re.search(name + r'\s*=\s*"?([^";]+)', html or "")
    return match.group(1) if match else default


def _mangabz_host(url: str) -> str:
    try:
        return (urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""


def _mangabz_chapter(url: str) -> dict:
    resp = p.retry_temporary(p.fetch, url, timeout=(5, 12), max_bytes=1_500_000,
                             redirects=False, referer=_MANGABZ_HOST)
    html = resp.content.decode("utf-8", "replace")
    cid = _mangabz_field(html, "MANGABZ_CID")
    mid = _mangabz_field(html, "MANGABZ_MID")
    count = _mangabz_field(html, "MANGABZ_IMAGE_COUNT")
    sign = _mangabz_field(html, "MANGABZ_VIEWSIGN", "")
    sign_dt = _mangabz_field(html, "MANGABZ_VIEWSIGN_DT", "")
    title = _mangabz_field(html, "MANGABZ_CTITLE", "")
    if not (cid and mid and count.isdecimal() and 1 <= int(count) <= 500):
        raise p.SourceError("MangaBZ 章节变量缺失")
    pages: list[str] = []
    seen: set[str] = set()
    batches = (int(count) + 1) // 2
    for page in range(1, batches + 1):
        query = {"cid": cid, "page": page, "key": "",
                 "_cid": cid, "_mid": mid, "_dt": sign_dt, "_sign": sign}
        text = ""
        for _ in range(2):
            try:
                text = p.fetch(_MANGABZ_API, params=query, timeout=(4, 10),
                               referer=url, redirects=False,
                               max_bytes=300_000).content.decode("utf-8", "replace")
                break
            except p.SourceError:
                continue
        decoded = _packed_dm5(text).replace("\\'", "'").replace('\\"', '"')
        pix = re.search(r'pix\s*=\s*"(.*?)"', decoded)
        values = re.search(r"pvalue\s*=\s*\[(.*?)\]", decoded, re.S)
        if not pix or not values:
            continue
        root = pix.group(1).replace("\\/", "/")
        found = [part.replace("\\/", "/") for part in re.findall(r'"(.*?)"', values.group(1))]
        key = re.search(r"key\s*=\s*'([^']+)'", decoded)
        suffix = f"?cid={cid}&key={key.group(1)}" if key else f"?cid={cid}"
        for part in found:
            address = root + part + suffix
            if address not in seen:
                seen.add(address)
                pages.append(address)
    if len(pages) < 2:
        raise p.SourceError("MangaBZ 没有返回正文图页")
    return {"mode": "image", "title": title or "MangaBZ", "series": title or "MangaBZ",
            "series_url": "", "language": "zh", "images": pages, "pages": pages,
            "scope": "chapter"}


def read(source: str, url: str) -> dict:
    if _mangabz_host(url) == _MANGABZ_HOST:
        try:
            return _mangabz_chapter(url)
        except p.SourceError:
            raise
        except Exception:
            pass
    tree = _page(source, url)
    title = _title(tree)
    # 3.9.30：中文小说站的章节页里也有二维码、图标、广告图，_image_item 会把它们
    # 当成漫画页，于是正文小说被当成"0 页漫画"。判据：图页很少（<=2 张）
    # 且正文够长 → 按小说给；真正的漫画页动辄十几页，不会误判。
    # 注意：_text_item 会原地剔除 <script>，必须先解 base64 正文。
    script_text = _script_base64_text(tree)
    text_item = _text_item(tree, source, url, title)
    image_item = _image_item(tree, url, title)
    if script_text and len(script_text) > len((text_item or {}).get("text") or ""):
        text_item = {"mode": "text", "title": title or _title(tree),
                     "text": script_text, "series": title or _title(tree),
                     "series_url": url, "language": ""}
    # 部分小说模板把正文 base64 写进 <script>（wpsites 已支持解码），而通用 DOM
    # 只能看到其中的导航/广告文本；当图页很少且文本不足时，借 wpsites 兜一层正文。
    if (not text_item or len(text_item.get("text") or "") < 600) and (
            not image_item or len(image_item.get("images") or []) <= 6):
        try:
            import wpsites
            fallback = wpsites.read(url, HOMES.get(source, ""))
        except Exception:  # noqa: BLE001
            fallback = None
        if (fallback and fallback.get("mode") == "text"
                and len(fallback.get("text") or "") >= 600):
            return {"mode": "text", "title": title or fallback.get("title") or "",
                    "text": fallback["text"], "series": fallback.get("series") or title,
                    "series_url": url, "language": ""}
    if text_item and len(text_item.get("text") or "") < 900:
        pieces = [text_item.get("text") or ""]
        seen_pages = {url}
        next_page = _next_text_page(tree, url, source)
        while next_page and next_page not in seen_pages and len(pieces) < 8:
            seen_pages.add(next_page)
            try:
                page_tree = _page(source, next_page)
                page_item = _text_item(page_tree, source, next_page, title)
            except p.SourceError:
                break
            page_text = (page_item or {}).get("text") or ""
            page_script = _script_base64_text(page_tree)
            if len(page_script) > len(page_text):
                page_text = page_script
            if not page_text.strip():
                break
            pieces.append(page_text)
            next_page = _next_text_page(page_tree, next_page, source)
        if len(pieces) > 1:
            text_item["text"] = "\n\n".join(piece.strip() for piece in pieces if piece.strip())
    if image_item and len(image_item.get("images") or []) <= 3:
        expanded = _expand_paged_reader(source, tree, url, image_item["images"])
        if len(expanded) > len(image_item["images"]):
            image_item["images"] = expanded
            image_item["pages"] = expanded
    if (text_item and len(text_item.get("text") or "") >= 600
            and (not image_item or len(image_item.get("images") or []) <= 2
                 or (len(text_item["text"]) >= 1000 and len(image_item.get("images") or []) <= 4))):
        return text_item
    if image_item:
        return image_item
    if text_item:
        return text_item
    # 有些作品页没有正文图，但有目录链接；交给 directory 处理。
    # 但如果当前 URL 本身就是章节页，侧栏推荐/目录链接不是这一话的内容，
    # 不能把别的作品或目录当成正文返回。
    if is_chapter_like(url):
        raise p.SourceError("该章节页没有可识别的漫画图页或正文")
    chapters = _chapter_links(tree, source, url)
    if chapters:
        # 3.9.40：章节页里通常只有「上一章 / 目录 / 下一章」，以前会原样当成目录返回，
        # 阅读器里于是显示一个点不开的空目录。过滤掉导航词，剩下的不足两话就不算目录。
        real = [chapter for chapter in chapters
                if not any(word in str(chapter.get("title") or "")
                           for word in ("上一章", "下一章", "上一回", "下一回", "上一话", "下一话",
                                        "目录", "返回目录", "章节目录", "作品详情", "简介", "首页"))]
        if len(real) >= 2:
            return {"mode": "chapters", "title": title, "series": title, "series_url": url,
                    "language": "", "chapters": real}
        raise p.SourceError("该章节页没有可识别的漫画图页或正文")
    raise p.SourceError("该来源页面没有可识别的漫画图页或正文")


RANGE_TITLE = re.compile(r"\d{1,5}\s*[-–—~至]{1,2}\s*\d{1,5}")


def _expand_ranges(source: str, chapters: list[dict], limit: int = 5) -> list[dict]:
    """把「第0000--0100章」这类分段入口展开成真正的章节。

    3.9.41：auwxw / 部分备份站的作品页只列最近几话，剩下的按每 100 章分成
    一条分段链接（/chapternum/40012/0_100.html）。阅读器里那几项点开又是目录，
    用户看不到前面的内容。这里顺着分段页取回章节并合并，最多取 limit 段。

    只在「目录本身很短（≤60 条）且分段入口 ≥2 条」时展开，避免把漫画站
    正常的『第1-2话』误当分段入口、给每个目录多打十几次请求。
    """
    if len(chapters) > 60:
        return chapters
    groups = []
    for item in chapters:
        url = str(item.get("url") or "")
        title = str(item.get("title") or "")
        if re.search(r"chapternum|chapterlist|/list/\d+_\d+|/\d+_\d+\.html$", url, re.I) \
                or ("章" in title and RANGE_TITLE.search(title)):
            groups.append(item)
    if len(groups) < 2:
        return chapters
    merged: list[dict] = []
    seen: set[str] = set()
    for item in chapters:
        if item in groups:
            continue
        if item["url"] not in seen:
            seen.add(item["url"])
            merged.append(item)
    for group in groups[:limit]:
        try:
            block = _page(source, group["url"])
        except (p.SourceError, OSError, ValueError):
            continue
        for chapter in _chapter_links(block, source, group["url"]):
            if chapter["url"] in seen or RANGE_TITLE.search(str(chapter.get("title") or "")):
                continue
            seen.add(chapter["url"])
            merged.append(chapter)
    return merged


def directory(source: str, url: str, page: int = 1) -> dict:
    if page != 1:
        raise p.SourceError("通用来源暂不支持目录翻页")
    key = (source, url, page)
    now = time.monotonic()
    with _DIRECTORY_LOCK:
        hit = _DIRECTORY_CACHE.get(key)
        if hit and now - hit[0] < _DIRECTORY_TTL:
            return hit[1].copy()
    tree = _page(source, url)
    title = _title(tree)
    chapters = _chapter_links(tree, source, url)
    # 目录页通常有多个章节链接，且这些链接不应是当前页自己。
    real_chapters = [item for item in chapters if item["url"] != url]
    real_chapters = _expand_ranges(source, real_chapters)
    # 4.2.5：笔趣阁/燃文系克隆站的作品页常只挂「最新章节」或一个「章节目录」入口，
    # 真正的目录在 /index/N/、/info/N/1/、/mulu_1.html 等单独页。章节目录入口不够时顺一次。
    if len(real_chapters) < 2:
        hint = ""
        origin = urlsplit(url).netloc
        for anchor in tree.iter("a"):
            href = (anchor.get("href") or "").strip()
            label = re.sub(r"\s+", "", "".join(anchor.itertext()))
            if not href or href.startswith(("#", "javascript:", "mailto:")):
                continue
            if not re.search(r"(?:章节目录|章節目錄|全部章节|全部章節|查看目录|查看目錄|点击目录|目錄|目录)$", label):
                continue
            if re.search(r"最新章节|最新章節", label):
                continue
            candidate = urljoin(url, href)
            if candidate != url and urlsplit(candidate).netloc == origin:
                hint = candidate
                break
        if hint:
            try:
                dir_tree = _page(source, hint)
                dir_chapters = [item for item in _chapter_links(dir_tree, source, hint)
                                if item["url"] != hint]
                dir_chapters = _expand_ranges(source, dir_chapters)
                if len(dir_chapters) > len(real_chapters):
                    real_chapters = dir_chapters
            except p.SourceError:
                pass
    if real_chapters:
        result = {"chapters": real_chapters, "title": title, "series": title,
                  "series_url": url, "language": "", "page": 1, "pages": [1]}
        with _DIRECTORY_LOCK:
            _DIRECTORY_CACHE[key] = (time.monotonic(), result.copy())
        return result
    # 单话作品/直接落在章节页：给一个指向自身的目录项，让阅读器仍能打开。
    item = _image_item(tree, url, title) or _text_item(tree, source, url, title)
    if item:
        # 作品页只有一张图通常是封面，不是一话正文；不要把封面当成
        # “单话作品”，否则会生成一个点进去仍然没有内容的假章节。
        if len(item.get("pages") or []) < 2 and not is_chapter_like(url):
            item = None
    if item:
        result = {"chapters": [{"url": url, "title": item["title"]}], "title": title,
                  "series": title, "series_url": url, "language": "", "page": 1, "pages": [1]}
        with _DIRECTORY_LOCK:
            _DIRECTORY_CACHE[key] = (time.monotonic(), result.copy())
        return result
    raise p.SourceError("该来源页面没有可识别的章节目录")
