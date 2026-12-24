import json
import re
import time
from decimal import Decimal
from functools import lru_cache
from html import unescape
from threading import BoundedSemaphore, Lock, local
from urllib.parse import parse_qs, quote, urljoin, urlsplit

import requests
from lxml import etree, html

import network
import tlsdirect

_FAST = local()


def set_fast(enabled=True):
    """搜索结果扇出时只走一条最快出口，避免一个死站把整轮宽搜拖进 30 秒。"""
    _FAST.value = bool(enabled)


def fast_mode():
    return bool(getattr(_FAST, "value", False))


class SourceError(Exception):
    pass


def header_value(value):
    """requests 只允许 latin-1 头；日文/中文 Referer 必须先百分号编码，否则整页图都会失败。"""
    text = str(value or "")
    if text.isascii():
        return text
    return quote(text, safe="/:?&=#%[]@!$'()*+,;~.-_")


# 3.9.31：以前这里是 "LocalReadingSearch/1.0 (personal, on-demand catalog search)"，
# Cloudflare / ModSecurity 一类 WAF 看到这种自报家门的 UA 直接 403，站点并不是坏了。
# 换成普通 Chrome UA + 一整套浏览器会带的标准头，才和「用浏览器打开」等价。
USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
BROWSER_HEADERS = {
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9,ja;q=0.8,en;q=0.7",
    "Cache-Control": "no-cache",
    "Pragma": "no-cache",
    "Upgrade-Insecure-Requests": "1",
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "none",
    "Sec-Fetch-User": "?1",
}
QQ = "https://ac.qq.com"
DM = "https://www.dongmanmanhua.cn"
WEBTOONS = "https://www.webtoons.com"
WEBTOON_LOCALES = {
    "webtoon": "en", "webtoon-tw": "zh-hant", "webtoon-es": "es",
    "webtoon-fr": "fr", "webtoon-de": "de", "webtoon-id": "id", "webtoon-th": "th",
}
WUXIA = "https://www.wuxiaworld.com"
WUXIA_WORK = r"/novel/[a-z0-9][a-z0-9-]*"
WUXIA_CHAPTER = WUXIA_WORK + r"/[a-z0-9][a-z0-9-]*"
WUXIA_DIRECTORY_SLOTS = BoundedSemaphore(2)
NAVER = "https://m.comic.naver.com"
NAVER_API = "https://comic.naver.com/api/webtoon/titlelist"
NAVER_WORK = r"/webtoon/list\?titleId=([1-9]\d*)"
NAVER_CHAPTER = r"/webtoon/detail\?titleId=([1-9]\d*)&no=([1-9]\d*)"
SF = "https://s.sfacg.com"
SF_BOOK = "https://book.sfacg.com"
KAKU = "https://kakuyomu.jp"
KAKU_WORK = r"/works/\d{1,24}"
KAKU_EPISODE = KAKU_WORK + r"/episodes/\d{1,24}"
NAROU = "https://ncode.syosetu.com"
NAROU_API = "https://api.syosetu.com/novelapi/api/"
NAROU_WORK = r"/n[0-9]{4}[a-z]{1,4}/"
NAROU_CHAPTER = NAROU_WORK + r"[1-9]\d*/"
ESTAR = "https://estar.jp"
LINOVEL = "https://www.linovelib.com"
JNC = "https://j-novel.club"
JNC_LABS = "https://labs.j-novel.club"
KADO = "https://comic-walker.com"
KADO_WORK = r"/detail/(KC_\d{6}_S)"
MAGA = "https://pocket.shonenmagazine.com"
GANGAN = "https://www.ganganonline.com"
STANDARD = "https://standardebooks.org"
GUTENBERG = "https://www.gutenberg.org"
DEX = "https://mangadex.org"
DEX_API = "https://api.mangadex.org"
DEX_READER_LANGUAGES = ("zh", "zh-hk", "ja", "en", "vi", "es", "es-la", "id", "pt-br",
                        "ru", "fr", "it", "ar", "tr", "uk", "hu", "th")
DEX_ONESHOT = "0234a31e-a729-4e28-9d6a-3f87c4966b9e"
NICO = "https://manga.nicovideo.jp"
DM5 = "https://www.dm5.com"
DM5_WORK = r"/manhua-[a-z0-9-]+/"
DM5_CHAPTER = r"/m[1-9]\d*/"
OGYAAA = "https://comic-ogyaaa.com"
BOOST = "https://comic-boost.com"
YAWA = "https://yawaspi.com"
ESSAY = "https://www.comic-essay.com"
ESSAY_WORK = r"/episode/(a?\d+)/"
ESSAY_CHAPTER = r"/read/(a?\d+)/(?:entry-)?(\d+)\.html"
OVERLAP_WORK = r"/Form/Product/ProductDetail\.aspx\?pid=(\d{13})"
OVERLAP_SAMPLE = r"/Form/Product/Reader\.aspx\?pid=(\d{13})"
OVERLAP_SITE = "https://over-lap.co.jp"
SQEX = "https://magazine.jp.square-enix.com"
SQEX_SAMPLE = r"/sqexnovel/tameshiyomi/[a-zA-Z0-9_-]+/"
PIXIV = "https://www.pixiv.net"
BORDER = "https://comicborder.com"
SAIZENSEN = "https://sai-zen-sen.jp"
SAI_WORK = r"/comics/(?:twi4/)?[a-zA-Z0-9-]+/"
SAI_EPISODE = r"/(?:comics/twi4/[a-zA-Z0-9-]+/\d{4}\.html|works/comics/[a-zA-Z0-9-]+/\d{2,4}/\d{2}\.html)"
SAI_IMAGE = (r"/(?:comics/twi4/[a-zA-Z0-9-]+/works/[a-zA-Z0-9_.-]+|"
             r"works/comics/[a-zA-Z0-9-]+/\d{2,4}/\d{2}\.res/\d{2,4})\.(?:jpe?g|png|webp|gif)")
SHINCHO = "https://www.shinchosha.co.jp"
SHINCHO_SAMPLE = r"/book/(\d{6})/preview/"


_OUTBOUND = {}
_OUTBOUND_LOCK = Lock()
_OUTBOUND_TTL = 600
FAILOVER_ERRORS = {
    "SSLError", "ConnectTimeout", "ReadTimeout", "ConnectionError", "ChunkedEncodingError",
    "ProxyError", "HTTP 403", "HTTP 451", "HTTP 502", "HTTP 503", "HTTP 504",
}


def _outbound_order(host, has_proxy):
    """这个域名先走哪个出口。境外站先代理，国内站先直连；学到的偏好记 10 分钟。"""
    if not has_proxy:
        return ["direct", "doh"]
    with _OUTBOUND_LOCK:
        row = _OUTBOUND.get(host)
    if row and time.time() - row[1] < _OUTBOUND_TTL:
        first = row[0]
        rest = [kind for kind in ("direct", "proxy", "doh") if kind != first]
        return [first] + rest
    domestic = host.endswith(".cn") or any(key in host for key in (
        "kuaikan", "dmzj", "manhuadui", "wenku8", "ciweimao", "69shu", "qidian",
        "jjwxc", "zongheng", "hongxiu", "sfacg", "linovel", "baozimh", "mkzhan",
        "dm5", "jisu", "manwa", "manhuagui", "qq.com", "bilibili",
        "51shucheng", "biquge365",
    ))
    return ["direct", "proxy", "doh"] if domestic else ["proxy", "direct", "doh"]


def _remember(host, kind):
    with _OUTBOUND_LOCK:
        if len(_OUTBOUND) > 2048:
            _OUTBOUND.clear()
        _OUTBOUND[host] = (kind, time.time())


_WARM_DEAD = {}
_WARM_LOCK = Lock()


def warm_fetch(url, *, params=None, timeout=(4, 8), max_bytes=4_000_000, allow_cross_site=False):
    """3.9.31 反爬兜底：先开一个会话把站点首页走一遍拿到 cookie，再带 cookie 请求目标页。

    一批站用的是「没有 cookie 就 403」的土办法（LK Cookie、简单 WAF）。浏览器能开是因为
    它先打开了首页；我们这边一次请求打过去就被挡。这里补上这一步。
    """
    parts = urlsplit(url)
    root = f"{parts.scheme}://{parts.netloc}/"
    with _WARM_LOCK:
        if _WARM_DEAD.get(parts.netloc, 0) > time.time():
            raise SourceError("HTTP 403")
    session = requests.Session()
    headers = {"User-Agent": USER_AGENT, **BROWSER_HEADERS}
    outbound = network.proxies()
    try:
        session.get(root, headers=headers, timeout=timeout, verify=False, proxies=outbound)
    except requests.exceptions.RequestException:
        pass
    request_headers = dict(headers)
    request_headers["Referer"] = header_value(root)
    request_headers["Sec-Fetch-Site"] = "same-origin"
    try:
        response = session.get(url, headers=request_headers, params=params, timeout=timeout,
                               stream=True, verify=False, allow_redirects=True,
                               proxies=outbound)
        return _read_response(response, url, max_bytes, (), allow_cross_site)
    except SourceError:
        with _WARM_LOCK:
            _WARM_DEAD[parts.netloc] = time.time() + 600
        raise
    except requests.exceptions.RequestException as exc:
        with _WARM_LOCK:
            _WARM_DEAD[parts.netloc] = time.time() + 600
        raise SourceError(type(exc).__name__) from exc


def fetch(url, *, params=None, payload=None, data=None, timeout=(4, 6), max_bytes=4_000_000,
          referer="", redirects=True, redirect_statuses=(), session=None, extra_headers=None,
          failover=True, allow_cross_site=False, preferred=""):
    headers = {"User-Agent": USER_AGENT, **BROWSER_HEADERS}
    if referer:
        headers["Referer"] = header_value(referer)
        headers["Sec-Fetch-Site"] = "same-origin"
    if extra_headers:
        headers.update({key: header_value(value) for key, value in extra_headers.items()})
    request = session.request if session is not None else requests.request
    base = {"params": params, "json": payload, "data": data, "headers": headers, "timeout": timeout,
            "stream": True, "allow_redirects": redirects}
    method = "GET" if payload is None and data is None else "POST"
    proxy = network.proxies()
    host = (urlsplit(url).hostname or "").lower()

    def attempt(outbound):
        try:
            # 部分站在本机代理链路上证书校验会失败，校验失败时才降级重试一次
            for verify in (True, False):
                try:
                    with request(method, url, proxies=outbound, verify=verify, **base) as response:
                        return _read_response(response, url, max_bytes, redirect_statuses,
                                              allow_cross_site)
                except requests.exceptions.SSLError:
                    if not verify:
                        raise SourceError("SSLError") from None
            raise SourceError("SSLError")
        except requests.exceptions.ProxyError:
            raise
        except requests.exceptions.RequestException as exc:
            raise SourceError(type(exc).__name__) from exc

    order = _outbound_order(host, proxy is not None)
    if preferred in {"direct", "proxy", "doh"} and (preferred != "proxy" or proxy is not None):
        order = [preferred]
    if fast_mode() or not failover:
        # 候选源宽搜：只走一条最快通道，避免一个死站为一轮搜索叠加 DoH 和直连重试。
        order = order[:1]
    errors = []
    for kind in order:
        if kind == "proxy" and proxy is None:
            continue
        try:
            if kind == "doh":
                # DoH 直连只适合无请求体的 GET。表单、POST 这类请求直接跳过 DoH，
                # 而不是把「DoH 通道不支持」暴露成用户看到的错误。
                if payload is not None or data is not None:
                    errors.append(SourceError("DoH 不支持带请求体的请求"))
                    continue
                response = tlsdirect.fetch(url, headers=headers, timeout=max(timeout[-1], 12),
                                           max_bytes=max_bytes, redirects=5 if not redirects else redirects)
                # 3.9.31：DoH 通道以前完全跳过状态码检查，Cloudflare 的 403 挑战页
                # 会被当成正常 HTML 交给解析器，表现为「搜到了但点开是空白」。
                if getattr(response, "status_code", 200) != 200:
                    raise SourceError(f"HTTP {getattr(response, 'status_code', 0)}")
            else:
                response = attempt(proxy if kind == "proxy" else None)
            _remember(host, kind)
            return response
        except requests.exceptions.ProxyError:
            # 代理自己挂了：标记失效，换直连
            network.invalidate()
            errors.append(SourceError("ProxyError"))
            continue
        except SourceError as exc:
            errors.append(exc)
            # 只有连不上/被出口拦这种错才值得换出口；404 之类换出口只会白等一遍
            if str(exc) not in FAILOVER_ERRORS:
                raise
        except Exception as exc:  # noqa: BLE001
            if kind != "doh":
                raise
            errors.append(SourceError(type(exc).__name__))
    # 3.9.31：所有出口都 403，再试一次「先拿 cookie 再请求」的浏览器式会话。
    if any(str(exc).startswith("HTTP 403") or str(exc).startswith("HTTP 429") for exc in errors):
        if method == "GET":
            try:
                return warm_fetch(url, params=params, timeout=(timeout[-1], max(timeout[-1], 10)),
                                  max_bytes=max_bytes, allow_cross_site=allow_cross_site)
            except (SourceError, requests.exceptions.RequestException):
                pass
    raise errors[0] if errors else SourceError("网络不可用")


def image_dimensions(data):
    """不打解码库读出图片宽高（PNG/JPEG/GIF/WEBP），用于识别横幅广告图。

    3.9.32：一批站的章节页里，第一张「图」其实是站方自己的广告横幅，
    取回来是合法图片，所以以前完全拦不住；只能靠尺寸判断——广告是宽的矮条，
    漫画页是竖的长条。
    """
    raw = bytes(data or b"")[:65536]
    try:
        if raw[:8] == b"\x89PNG\r\n\x1a\n" and len(raw) >= 24:
            return int.from_bytes(raw[16:20], "big"), int.from_bytes(raw[20:24], "big")
        if raw[:6] in {b"GIF87a", b"GIF89a"} and len(raw) >= 10:
            return int.from_bytes(raw[6:8], "little"), int.from_bytes(raw[8:10], "little")
        if raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
            chunk = raw[12:16]
            if chunk == b"VP8X" and len(raw) >= 30:
                width = int.from_bytes(raw[24:27], "little") + 1
                height = int.from_bytes(raw[27:30], "little") + 1
                return width, height
            if chunk == b"VP8 " and len(raw) >= 30:
                width = int.from_bytes(raw[26:28], "little") & 0x3FFF
                height = int.from_bytes(raw[28:30], "little") & 0x3FFF
                return width, height
            if chunk == b"VP8L" and len(raw) >= 25:
                bits = int.from_bytes(raw[21:25], "little")
                return (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1
        if raw[:2] == b"\xff\xd8":
            index = 2
            while index + 9 < len(raw):
                if raw[index] != 0xFF:
                    index += 1
                    continue
                marker = raw[index + 1]
                if marker in {0xD8, 0xD9} or 0xD0 <= marker <= 0xD7:
                    index += 2
                    continue
                length = int.from_bytes(raw[index + 2:index + 4], "big")
                if marker in {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}:
                    height = int.from_bytes(raw[index + 5:index + 7], "big")
                    width = int.from_bytes(raw[index + 7:index + 9], "big")
                    return width, height
                index += 2 + max(length, 2)
    except (IndexError, ValueError):
        return (0, 0)
    return (0, 0)


AD_SIZES = {(300, 250), (336, 280), (728, 90), (970, 90), (970, 250), (320, 100),
            (468, 60), (234, 60), (120, 600), (160, 600), (250, 250), (300, 100)}


def looks_like_banner(data):
    """宽而矮、或者正好是标准广告位尺寸的图，按广告/占位处理。"""
    width, height = image_dimensions(data)
    if not width or not height:
        return False
    if (width, height) in AD_SIZES:
        return True
    if height < 160 and width >= 240:
        return True
    # 3.9.32：960x300 这类超宽横条也按广告处理（正片单页几乎不会这么扁）
    if width >= 880 and height <= 320:
        return True
    return width >= 3 * height and height < 320


def _page_number(url):
    stem = urlsplit(url).path.rsplit("/", 1)[-1]
    stem = re.sub(r"\.[a-z0-9]{2,5}$", "", stem, flags=re.I)
    if re.search(r"\d+x\d+$", stem):
        return None
    match = re.search(r"(?<!\d)(\d{1,4})$", stem)
    return int(match.group(1)) if match else None


GY_AD_HOST = re.compile(
    r"(?:doubleclick\.net|googlesyndication\.com|adservice\.google\.com|taboola\.com|"
    r"outbrain\.com|popads\.net|propellerads\.com|adsterra\.com|exoclick\.com|"
    r"juicyads\.com|histats\.com|statcounter\.com|clarity\.ms|hotjar\.com)", re.I)
GY_SUSPECT_HOST = re.compile(
    r"(?:googleusercontent\.com|blogspot\.com|wp\.com|gstatic\.com|googleapis\.com)", re.I)


# alpha.6：URL 本身就是站徽/封面/占位/二维码/图标/广告横幅的图，统一清掉。
# alpha.7：补 poster/sticker/emoji/gift/coin/ticket/reward 等周边与装饰位；裸 thumb 目录/文件名一并剔除。
GY_URL_JUNK = re.compile(
    r"(?:logo|avatar|icon|banner|emoji|emoticon|sticker|spinner|loading|placeholder|spacer|"
    r"blank|1x1|pixel|advert|adsbygoogle|qr|qr_code|wechat|weixin|favicon|button|badge|"
    r"poster|gift|coin|ticket|reward|fanart|product|"
    r"cover[-_]?(?:small|thumb|icon)?|thumbnail|thumb[-_]?\d|/thumb/|thumb[-_]\d|"
    r"noimg|no-image|default[-_](?:img|image)|/app/[^/]+\.(?:jpe?g|png|webp|gif))", re.I)


def clean_pages(urls):
    """3.9.32：统一清一遍图页列表。

    站徽、封面、广告横幅常常和正片混在同一页 HTML 里，直接照 HTML 顺序取，
    每一话开头就是广告。这里按规则收口：
    1) 去掉 data:/blob: 内联占位与广告网络域名；
    2) 去掉 URL 自带站徽/封面/二维码/图标等 junk 关键词的图；
    3) 有 3 张以上非 gif 图时，丢掉 gif（基本是广告动图）；
    4) 有 3 张以上带顺序号的文件名时，只留带号的那批（站徽/封面没有号）；
    5) 图床域名可疑（googleusercontent 之类）的排到最后，别占住第一页。
    """
    seen, pages = set(), []
    for url in urls or []:
        if not url or url in seen:
            continue
        # alpha.15 (P2)：scheme 白名单，仅保留相对地址与 http/https；
        # 过滤 javascript:/data:/blob:/mailto:/tel: 等可执行/内联/非图链，与 media_absolute 收口一致。
        scheme = urlsplit(url).scheme.lower()
        if scheme and scheme not in {"http", "https"}:
            continue
        if url.startswith(("data:", "blob:")):
            continue
        if GY_AD_HOST.search(urlsplit(url).hostname or ""):
            continue
        if GY_URL_JUNK.search(urlsplit(url).path or ""):
            continue
        seen.add(url)
        pages.append(url)
    still = [url for url in pages if not re.search(r"\.gif(?:$|[?#])", url, re.I)]
    if len(still) >= 3:
        pages = still
    numbered = [url for url in pages if _page_number(url) is not None]
    if 3 <= len(numbered) < len(pages):
        pages = numbered
    real = [url for url in pages if not GY_SUSPECT_HOST.search(urlsplit(url).hostname or "")]
    if len(real) >= 3:
        pages = real + [url for url in pages if url not in real]
    return pages


def looks_like_thumbnail(data):
    width, height = image_dimensions(data)
    if not width or not height:
        return False
    # 3.9.41：卡到 200 会把 6 个来源的首图判成缩略图（实测都是能看的站），
    # 回到 160：只把真正的图标/小缩略图挡掉。
    return width < 160 or height < 160


def _site(hostname):
    """取可注册域名，用来判断 apex/www 之类的同站跳转。"""
    parts = (hostname or "").lower().strip(".").split(".")
    if len(parts) <= 2:
        return ".".join(parts)
    if parts[-2] in {"co", "com", "net", "org", "gov", "edu", "ac"} and len(parts[-1]) == 2:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def decode_html(data, headers=None):
    """按响应头、BOM、meta charset 和常见中日韩编码依次解码，避免 GBK/Shift-JIS 站点变乱码。"""
    if not data:
        return ""
    raw = bytes(data)
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw[3:].decode("utf-8", "replace")
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16", "replace")
    content_type = (headers or {}).get("Content-Type", "") if isinstance(headers, dict) else ""
    charset = ""
    if content_type:
        match = re.search(r"charset\s*=\s*([A-Za-z0-9_.:-]+)", content_type, re.I)
        if match:
            charset = match.group(1).strip().strip('"').lower()
    if not charset:
        match = re.search(br"<meta[^>]+charset\s*=\s*[\"']?([A-Za-z0-9_.:-]+)", raw[:4096], re.I)
        if match:
            charset = match.group(1).decode("ascii", "ignore").strip().lower()
    aliases = {
        "gb2312": "gb18030", "gbk": "gb18030", "x-gbk": "gb18030",
        "shift_jis": "shift_jis", "sjis": "shift_jis", "x-sjis": "shift_jis",
        "big5": "big5", "x-big5": "big5", "euc-jp": "euc_jp", "euc-kr": "euc_kr",
    }
    charset = aliases.get(charset, charset)
    candidates = [charset] if charset else []
    candidates += ["utf-8", "gb18030", "big5", "shift_jis", "euc_kr"]
    for encoding in candidates:
        if not encoding:
            continue
        try:
            text = raw.decode(encoding)
        except (LookupError, UnicodeDecodeError):
            continue
        if "\ufffd" not in text or encoding == "utf-8":
            return text
    return raw.decode("utf-8", "replace")


def _read_response(response, url, max_bytes, redirect_statuses, allow_cross_site=False):
    if response.status_code in redirect_statuses:
        return response
    if response.status_code != 200:
        raise SourceError(f"HTTP {response.status_code}")
    if (not allow_cross_site
            and _site(urlsplit(response.url).hostname) != _site(urlsplit(url).hostname)):
        raise SourceError("来源跳转到了其他站点")
    data = bytearray()
    truncated = False
    for chunk in response.iter_content(65536):
        data.extend(chunk)
        if len(data) > max_bytes:
            # 3.9.31：以前超限直接抛错，于是一个 800 KB 的首页被当成「站点坏了」，
            # 而我们要的只是前几屏的章节链接。截断后照常解析，只丢掉尾部。
            truncated = True
            del data[max_bytes:]
            break
    response._content = bytes(data)
    response.truncated = truncated
    return response


def retry_temporary(loader, url, **kwargs):
    temporary = {"ConnectTimeout", "ReadTimeout", "ConnectionError", "ProxyError", "HTTP 502", "HTTP 503", "HTTP 504"}
    attempts = 1 if fast_mode() else 3
    for attempt in range(attempts):
        try:
            return loader(url, **kwargs)
        except SourceError as exc:
            if str(exc) not in temporary or attempt == attempts - 1:
                raise
            # A short backoff avoids immediately repeating a busy upstream request.
            time.sleep(0.25 * (2 ** attempt))


def page(url, **kwargs):
    response = fetch(url, **kwargs)
    data = response.content
    if len(data) < 300:
        raise SourceError("来源未返回作品页面")
    text = decode_html(data, getattr(response, "headers", None))
    try:
        return html.fromstring(text)
    except (etree.ParserError, ValueError) as exc:
        raise SourceError("来源页面无法解析") from exc


def api(url, **kwargs):
    response = fetch(url, **kwargs)
    if hasattr(response, "json"):
        try:
            return response.json()
        except ValueError as exc:
            raise SourceError("来源未返回 JSON 数据") from exc
    # DoH 直连返回 tlsdirect.DirectResponse，没有 requests 的 .json()；
    # 直接按 text 解析，避免「'DirectResponse' object has no attribute 'json'」。
    try:
        return json.loads(getattr(response, "text", ""))
    except (TypeError, ValueError) as exc:
        raise SourceError("来源未返回 JSON 数据") from exc


def absolute(base, url):
    if not url:
        return ""
    result = urljoin(base, url)
    return result if urlsplit(result).scheme == "https" else ""


def media_absolute(base, url):
    """图片 CDN 常见 http；只用于封面，不允许被当成站外阅读链接。"""
    if not url:
        return ""
    value = str(url).strip()
    if value.startswith("//"):
        value = "https:" + value
    result = urljoin(base, value)
    return result if urlsplit(result).scheme in {"http", "https"} else ""


def value(tree, expression):
    return " ".join(tree.xpath(f"string({expression})").split())


def cover(node, base):
    return media_absolute(base, value(node, ".//img[1]/@data-original")
                          or value(node, ".//img[1]/@data-src")
                          or value(node, ".//img[1]/@src"))


_COVER_CACHE = {}
_COVER_LOCK = Lock()


def cover_from_page(url):
    """作品页没有在搜索结果里给封面时，从 OG/Twitter/JSON-LD 或首张主图补一张。
    只返回图片地址，不下载图片；真正的取图继续走 /api/image 代理。

    3.9.17：很多中文站的作品页第一张图是 header logo / readhistory-empty 占位，
    旧逻辑会把它当成封面返回，前端于是整片“没有封面”。这里改成候选打分：
    优先 og:image、带 180x240/450x600 这类真实封面尺寸的图，明确排除
    empty/readhistory/logo/avatar/二维码等占位图。
    """
    url = (url or "").strip()
    if not url.startswith(("http://", "https://")):
        return ""
    with _COVER_LOCK:
        if url in _COVER_CACHE:
            return _COVER_CACHE[url]

    bad = re.compile(
        r"(?:logo|avatar|icon|sprite|blank|placeholder|banner|default|noimage|nophoto|"
        r"qrcode|qr-|loading|readhistory|read-history|empty|moren|top-lb|share|gift|soman|"
        r"mrtx|spacer|pixel|1x1)", re.I)
    candidates = []

    def add(raw, node=None, base_score=0):
        image = media_absolute(url, raw)
        if not image or bad.search(image):
            return
        score = base_score
        path = urlsplit(image).path
        if re.search(r"(?:^|[/_\-])(?:1[0-9]{2,}|[2-9][0-9]{2,})x(?:1[0-9]{2,}|[2-9][0-9]{2,})(?:[/_.\-]|$)", path):
            score += 100
        if re.search(r"(?:cover|thumb|poster|main|detail|book)", image, re.I):
            score += 20
        if node is not None:
            try:
                width = int(re.sub(r"\D", "", node.get("width") or "0") or 0)
                height = int(re.sub(r"\D", "", node.get("height") or "0") or 0)
                if width >= 180 and height >= 180:
                    score += 90
                elif 0 < width <= 64 or 0 < height <= 64:
                    return
            except ValueError:
                pass
            alt = (node.get("alt") or "") + " " + (node.get("title") or "")
            if re.search(r"封面|cover|poster", alt, re.I):
                score += 60
        if score > 0 or base_score:
            candidates.append((score, image))

    try:
        tree = page(url, timeout=(3, 6), max_bytes=3_500_000, redirects=True)
        for expr in ('//meta[@property="og:image"]/@content',
                     '//meta[@property="og:image:url"]/@content',
                     '//meta[@name="twitter:image"]/@content',
                     '//meta[@name="twitter:image:src"]/@content',
                     '//link[@rel="image_src"]/@href'):
            for candidate in tree.xpath(expr):
                add(candidate, base_score=80)
        for node in tree.xpath('//img'):
            add(node.get("data-original") or node.get("data-src")
                or node.get("data-lazy-src") or node.get("src") or "", node=node)
        # 少数站点把封面放在 JSON-LD 的 image 字段里。
        raw = "\n".join(tree.xpath('//script[@type="application/ld+json"]/text()'))
        for match in re.finditer(r'"image"\s*:\s*(?:"([^"]+)"|\["([^"]+)"\])', raw):
            add(match.group(1) or match.group(2), base_score=70)
        image = max(candidates, key=lambda row: row[0])[1] if candidates else ""
    except (SourceError, OSError, ValueError, TypeError):
        image = ""
    with _COVER_LOCK:
        if len(_COVER_CACHE) > 2048:
            _COVER_CACHE.clear()
        _COVER_CACHE[url] = image
    return image


def result(title, url, kind, *, author="", image="", read="", download="", aliases=(), access="work"):
    return {"title": title, "url": url, "kind": kind, "author": author, "image": image,
            "read": read, "download": download, "aliases": list(filter(None, aliases)), "access": access}


def qq(query):
    tree = page(f"{QQ}/Comic/searchList/search/{quote(query, safe='')}")
    if tree.xpath('string(//title)').startswith('漫画在线阅读'):
        return []
    return [result(a.get("title"), absolute(QQ, a.get("href")), "comic", image=cover(a, QQ), access="start")
            for a in tree.xpath('//a[contains(@class,"mod_book_cover") and @title and @href]')]


def dongman(query):
    tree = page(f"{DM}/search", params={"keyword": query})
    return [result(value(a, './/*[contains(@class,"subj")]'), absolute(DM, a.get("href")), "comic",
                   author=value(a, './/*[contains(@class,"author")]'), image=cover(a, DM), access="start")
            for a in tree.xpath('//a[contains(@href,"/episodeList?titleNo=")]')]


def webtoon_search(query, locale):
    tree = page(f"{WEBTOONS}/{locale}/search", params={"keyword": query})
    return [result(value(a, './/strong[@class="title"]'), absolute(WEBTOONS, a.get("href")), "comic",
                   author=value(a, './/*[@class="author"]'), image=cover(a, WEBTOONS), access="start")
            for a in tree.xpath('//a[@data-title-no and contains(@href,"/list?title_no=")]')]


def dm5(query):
    tree = page(DM5 + "/search", params={"title": query, "language": 1})
    return [result(value(a, "@title"), absolute(DM5, a.get("href")), "comic", image=cover(a, DM5))
            for a in tree.xpath('//a[starts-with(@href,"/manhua-") and @title]')]


def nicomanga(query):
    tree = page(f"{NICO}/search/{quote(query, safe='')}")
    rows = {}
    for link in tree.xpath('//a[starts-with(@href,"/comic/")]'):
        match = re.fullmatch(r"/comic/(\d+)(?:\?[^#]*)?", link.get("href", ""))
        if not match:
            continue
        target = f"{NICO}/comic/{match[1]}"
        title = value(link, ".")
        if title:
            rows[target] = result(title, target, "comic", access="start")
    return list(rows.values())


@lru_cache(maxsize=1)
def ogyaaa(_query):
    tree = page(OGYAAA)
    rows = []
    for a in tree.xpath('//a[contains(@class,"SerialSeriesItem_serial_series_item_link")]'):
        href = absolute(OGYAAA, a.get("href"))
        title = value(a, './/*[contains(@class,"serial_series_title")]') or value(a, './/img/@alt')
        rows.append(result(title, href, "comic", image=cover(a, OGYAAA), read=href, access="start"))
    return rows


def boost(query):
    tree = page(BOOST + "/search", params={"q": query})
    return [result(value(a, "."), absolute(BOOST, a.get("href")), "comic", image=cover(a, BOOST))
            for a in tree.xpath('//a[starts-with(@href,"/content/")]') if value(a, ".")]


def comicborder(_query):
    tree = page(BORDER)
    return [result(value(a, 'text()[last()]'), a.get("href"), "comic", read=a.get("href"), access="start")
            for a in tree.xpath('//ul[contains(@class,"index-list-all")]//a[starts-with(@href,"https://comicborder.com/episode/")]')]


def yawaspi(_query):
    rows = {}
    for path in ("/series/index.html", "/completion/index.html"):
        tree = page(YAWA + path)
        for a in tree.xpath('//a[.//img[@alt] and starts-with(@href,"/")]'):
            href = absolute(YAWA, a.get("href"))
            if not re.fullmatch(r"https://yawaspi\.com/[a-zA-Z0-9_-]+/index\.html", href):
                continue
            title = value(a, './/strong') or value(a, './/img/@alt')
            if title:
                rows[href] = result(title, href, "comic", image=cover(a, YAWA), access="start")
    return list(rows.values())


def yawa_links(tree, url):
    part = urlsplit(url).path.split("/")[1]
    links = {}
    for a in tree.xpath('//a[contains(@href,"/comic/")]'):
        href = absolute(url, a.get("href"))
        if re.fullmatch(rf"{YAWA}/{re.escape(part)}/comic/\d{{3,4}}_\d{{3}}\.html", href):
            links[href] = value(a, ".")
    return sorted(links)


def yawa_reader(url):
    tree = retry_temporary(page, url, redirects=False)
    pages = tree.xpath('//img[starts-with(@src,"https://cdn.yawaspi.com/")]/@src')
    if not pages:
        raise SourceError("原站未公开这一话的漫画页")
    episode_links = yawa_links(tree, url)
    position = episode_links.index(url) if url in episode_links else -1
    title, _, series = series_name(tree).partition(" | ")
    return {"mode": "image", "title": title, "series": series.split(" | ")[0], "pages": pages, "direction": "rtl",
            "next": episode_links[position + 1] if 0 <= position < len(episode_links) - 1 else "",
            "previous": episode_links[position - 1] if position > 0 else ""}


def essay_reader(url):
    tree = retry_temporary(page, url, timeout=(5, 10), redirects=False)
    work = re.fullmatch(ESSAY_WORK, urlsplit(url).path)
    if work:
        chapters = {}
        for link in tree.xpath('//a[contains(@class,"episode-list__item--link")]'):
            href = absolute(url, link.get("href"))
            match = re.fullmatch(re.escape(ESSAY) + ESSAY_CHAPTER, href)
            if match and match[1] == work[1]:
                title = value(link, './/*[contains(@class,"episode-ttl")]') or value(link, ".")
                chapters[href] = {"title": title, "url": href, "lang": "ja"}
        if not chapters:
            raise SourceError("这一作品暂未公开可阅读章节")
        return {"mode": "chapters", "title": value(tree, "//h1"), "language": "ja",
                "chapters": list(reversed(chapters.values()))}
    pages = [absolute(url, source) for source in tree.xpath(
        '//*[contains(concat(" ",normalize-space(@class)," ")," episode-comic__image ")]/img/@src')]
    if not pages:
        raise SourceError("此章节没有公开漫画图片")
    title_parts = value(tree, "//title").split("|")
    return {"mode": "image", "title": value(tree, "//h1"),
            "series": title_parts[1].strip() if len(title_parts) > 1 else "",
            "language": "ja", "pages": pages, "layout": "scroll",
            "previous": absolute(url, value(tree, '//a[contains(@class,"_btn-pager-left")]/@href')),
            "next": absolute(url, value(tree, '//a[contains(@class,"_btn-pager-right")]/@href'))}


def overlap_preview(url):
    parts = urlsplit(url)
    path = parts.path + "?" + parts.query
    work = re.fullmatch(OVERLAP_WORK, path)
    if work:
        result = retry_temporary(fetch, url, redirects=False, redirect_statuses=(302,))
        if result.status_code == 302:
            location = urlsplit(result.headers.get("Location", ""))
            if (location.netloc != parts.netloc or location.path != parts.path or location.fragment
                    or parse_qs(location.query).get("pid") != [work[1]]):
                raise SourceError("出版社产品页跳转格式变化")
            result = retry_temporary(fetch, OVERLAP_SITE + location.path + "?" + location.query, redirects=False)
        tree = html.fromstring(result.content, parser=html.HTMLParser(encoding="utf-8"))
        sample = next((href for raw in tree.xpath('//a[contains(@href,"Reader.aspx")]/@href')
                       if (href := absolute(url, raw)) == f"{OVERLAP_SITE}/Form/Product/Reader.aspx?pid={work[1]}"), "")
        if not sample:
            raise SourceError("出版社没有列出公开试读")
        return {**overlap_preview(sample), "series": series_name(tree)}
    sample = re.fullmatch(OVERLAP_SAMPLE, path)
    if not sample:
        raise SourceError("出版社试读地址格式无效")
    tree = retry_temporary(page, url, redirects=False)
    pattern = rf"/Contents/Reader/{sample[1]}/(\d{{2,3}})\.jpe?g"
    pages = {}
    for raw in tree.xpath('//*[@id="js-Reader"]//img[contains(@class,"reader_img")]/@src'):
        match = re.fullmatch(pattern, raw, re.IGNORECASE)
        if match:
            pages[int(match[1])] = absolute(url, raw)
    if len(pages.keys() - {0, 1, 99}) < 3:
        raise SourceError("出版社未提供可读的试读页")
    # The publisher's carousel wraps the page list to move left from the covers.
    return {"mode": "image", "title": "公开试读", "pages": [pages[i] for i in sorted(pages)],
            "scope": "preview", "language": "ja", "direction": "rtl"}


def sf(query):
    tree = page(SF + "/", params={"Key": query, "S": 1})
    return [result(value(a, "."), a.get("href").rstrip("/") + "/", "novel", access="start")
            for a in tree.xpath('//a[starts-with(@href,"https://book.sfacg.com/Novel/")]')
            if re.fullmatch(r"https://book\.sfacg\.com/Novel/\d+/?", a.get("href"))]


def sf_directory_url(chapter):
    work = re.match(r"/Novel/\d+/", urlsplit(chapter).path)
    return SF_BOOK + work[0] + "MainIndex/" if work else ""


def sf_directory(url, number=1):
    path = urlsplit(url).path
    if number != 1 or not re.fullmatch(r"/Novel/\d+/MainIndex/", path):
        raise SourceError("菠萝包目录地址或页码无效")
    tree = retry_temporary(page, url, redirects=False)
    work_path = path.removesuffix("MainIndex/")
    links = tree.xpath('//*[contains(@class,"catalog-list")]//a[starts-with(@href,"/Novel/")]')
    if not links:
        links = tree.xpath('//a[starts-with(@href,"/Novel/")]')
    chapters = {}
    for anchor in links:
        href = anchor.get("href")
        if (re.fullmatch(re.escape(work_path) + r"\d+/\d+/?", href)
                and "vip" not in (anchor.get("class") or "").lower()
                and not anchor.xpath('.//*[contains(@class,"vip") or normalize-space(.)="VIP"]')):
            title = value(anchor, ".").lstrip("\ue905 ")
            volume = value(anchor, 'ancestor::*[@class="story-catalog"][1]/*[@class="catalog-hd"]')
            target = SF_BOOK + href.rstrip("/") + "/"
            chapters.setdefault(target, {"title": " · ".join(filter(None, (volume, title))),
                                         "url": target, "lang": "zh", "volume": volume, "label": title})
    if not chapters:
        raise SourceError("菠萝包没有返回公开章节")
    title = value(tree, f'//a[@href="{work_path}"]') or value(tree, "//title").split("目录列表", 1)[0]
    return {"mode": "chapters", "title": title, "chapters": list(chapters.values()), "language": "zh"}


def sf_reading_order(chapters):
    volume = re.compile(r"第\s*[一二三四五六七八九十零百〇两\d]+\s*[卷部篇]")
    supplementary = re.compile(r"阅读须知|漫画插图|作者的话|上架感言|请假条|角色设定|更新公告|人设(?:图|介绍)?(?:$|[\s（(])")
    main = [chapter for chapter in chapters
            if not supplementary.search(chapter["label"]) and not supplementary.search(chapter["volume"])]
    return sorted(main, key=lambda chapter: not volume.search(chapter["volume"]))


def pixiv_search(query, kind):
    section = "manga" if kind == "comic" else "novels"
    data = api(f"{PIXIV}/ajax/search/{section}/{quote(query, safe='')}",
               params={"word": query, "s_mode": "s_tc", "mode": "safe"}, referer=PIXIV + "/")
    if data.get("error"):
        raise SourceError("Pixiv 搜索没有返回结果")
    rows = data["body"]["manga" if kind == "comic" else "novel"]["data"]
    return [result(row["title"], pixiv_url(kind, row["id"]), kind, author=row.get("userName", ""),
                   read=pixiv_url(kind, row["id"]), aliases=[row.get("seriesTitle")], access="posted")
            for row in rows if row.get("xRestrict") == 0 and not row.get("isUnlisted")
            and re.fullmatch(r"[1-9]\d*", str(row.get("id", ""))) and row.get("title")]


def pixiv_url(kind, number):
    return f"{PIXIV}/artworks/{number}" if kind == "comic" else f"{PIXIV}/novel/show.php?id={number}"


def pixiv_reader(url, kind):
    number = url.rsplit("/", 1)[-1] if kind == "comic" else urlsplit(url).query.removeprefix("id=")
    endpoint = f"{PIXIV}/ajax/{'illust' if kind == 'comic' else 'novel'}/{number}"
    data = api(endpoint, referer=url, redirects=False)
    work = data.get("body")
    if (data.get("error") or not isinstance(work, dict) or work.get("xRestrict") != 0 or work.get("restrict") != 0
            or work.get("isLoginOnly") or work.get("isUnlisted")):
        raise SourceError("Pixiv 未匿名公开这部作品")
    if kind == "comic":
        if work.get("illustType") != 1:
            raise SourceError("此投稿不是漫画")
        pages = api(endpoint + "/pages", referer=url, redirects=False).get("body")
        if not isinstance(pages, list) or not pages or len(pages) != work.get("pageCount"):
            raise SourceError("Pixiv 没有返回完整的漫画页列表")
        return {"mode": "image", "title": work["title"], "pages": [page["urls"]["regular"] for page in pages],
                "direction": "rtl", "language": ""}
    body = work.get("content")
    if not isinstance(body, str) or not body.strip():
        raise SourceError("Pixiv 未返回公开小说正文")
    series = work.get("seriesNavData") or {}
    item = {"mode": "text", "title": work["title"], "text": body.replace("[newpage]", "\n\n"),
            "series": series.get("title", ""), "language": work.get("language", ""), "scope": "web-post"}
    for name, field in (("next", "next"), ("previous", "prev")):
        link = series.get(field) or {}
        if link.get("available") and re.fullmatch(r"[1-9]\d*", str(link.get("id", ""))):
            item[name] = pixiv_url(kind, link["id"])
    return item


def kakuyomu(query):
    tree = page(f"{KAKU}/search", params={"q": query})
    raw = tree.xpath('string(//script[@id="__NEXT_DATA__"])')
    if not raw:
        raise SourceError("作品数据结构已变化")
    state = json.loads(raw)["props"]["pageProps"]["__APOLLO_STATE__"]
    rows = []
    for key, item in state.items():
        if not key.startswith("Work:"):
            continue
        work = f'{KAKU}/works/{item["id"]}'
        chapter = state.get((item.get("firstPublicEpisodeUnion") or {}).get("__ref"), {})
        author = state.get((item.get("author") or {}).get("__ref"), {})
        rows.append(result(item["title"], work, "novel", author=author.get("activityName", ""),
                           aliases=[item.get("alternateTitle")], access="start" if chapter.get("id") else "work",
                           read=work if chapter.get("id") else ""))
    return rows


def kaku_directory(url, number=1):
    if number != 1:
        raise SourceError("目录页码无效")
    work = re.match(KAKU_WORK, urlsplit(url).path)
    if not work:
        raise SourceError("Kakuyomu 作品链接无效")
    return kaku_work(KAKU + work[0], int(time.time() // 300))


@lru_cache(maxsize=20)
def kaku_work(url, _cache_window):
    tree = retry_temporary(page, url, timeout=(5, 12), max_bytes=20_000_000, redirects=False)
    # 3.9.15：作品页只渲染前 8 话，完整章节表在 __NEXT_DATA__ 的
    # Apollo state（Episode:<id>）里；只扫 anchor 会把 91 话读成 8 话。
    chapters = {}
    raw = tree.xpath('string(//script[@id="__NEXT_DATA__"])')
    if raw:
        try:
            state = json.loads(raw).get("props", {}).get("pageProps", {}).get("__APOLLO_STATE__", {})
        except (TypeError, ValueError):
            state = {}
        for key, item in state.items() if isinstance(state, dict) else ():
            if not key.startswith("Episode:") or not isinstance(item, dict):
                continue
            episode = str(item.get("id") or "")
            if not episode:
                continue
            address = f"{url.rstrip('/')}/episodes/{episode}"
            chapters[address] = {"title": item.get("title") or f"第 {len(chapters) + 1} 话",
                                 "url": address, "lang": "ja",
                                 "published": item.get("publishedAt") or ""}
        # Apollo state 的 dict 顺序不保证按话数；按发布时间恢复顺序。
        chapters = dict(sorted(chapters.items(), key=lambda pair: pair[1].get("published", "")))
    if not chapters:
        pattern = re.compile(re.escape(url) + r"/episodes/\d{1,24}")
        for anchor in tree.xpath('//a[contains(@class,"WorkTocSection_link__")]'):
            address = absolute(url, anchor.get("href"))
            title = value(anchor, './/*[contains(@class,"WorkTocSection_title__")]')
            if pattern.fullmatch(address) and title:
                chapters[address] = {"title": title, "url": address, "lang": "ja"}
    if not chapters:
        raise SourceError("Kakuyomu 没有列出公开章节")
    return {"mode": "chapters", "title": value(tree, "//h1") or series_name(tree),
            "chapters": [{**chapter, "number": str(i)} for i, chapter in enumerate(chapters.values(), 1)],
            "language": "ja", "scope": "web-original"}


def jnovel(query):
    tree = page(f"{JNC}/series", params={"search": query}, timeout=(4, 8))
    return jnovel_cards(tree)


def jnovel_cards(tree):
    rows = []
    for a in tree.xpath('//a[@tabindex="-1" and starts-with(@href,"/series/") and .//img[@alt]]'):
        item_type = value(a, ".").lower()
        kind = "comic" if "manga" in item_type else "novel"
        rows.append(result(value(a, ".//img/@alt"), absolute(JNC, a.get("href")),
                           kind, image=cover(a, JNC), access="preview"))
    return rows


def giga(query, base):
    tree = page(f"{base}/search", params={"q": query})
    rows = []
    for item in tree.xpath('//li[@data-title or contains(@class,"SearchResultItem_li")]'):
        href = absolute(base, value(item, './/a[contains(@class,"main-link") or contains(@class,"ResultItem_main_link")]/@href'))
        if href:
            rows.append(result(value(item, './/*[contains(@class,"series-title") or contains(@class,"ResultItem_series_title")]') or item.get("data-title"),
                               href, "comic", author=value(item, './/*[contains(@class,"author")]'),
                               image=cover(item, base), read=href, access="start" if "/episode/" in href else "preview"))
    return rows


def magapoke(query):
    tree = page(f"{MAGA}/search/{quote(query, safe='')}")
    rows = []
    for item in tree.xpath('//li[contains(@class,"c-search-items__item")]'):
        chapter = absolute(MAGA, value(item, './/a[contains(@class,"--start")]/@href'))
        href = chapter or absolute(MAGA, value(item, './/a[@href]/@href'))
        rows.append(result(value(item, './/h4'), href.split("/episode/")[0], "comic", read=chapter,
                           author=value(item, './/*[contains(@class,"__name")]'), image=cover(item, MAGA),
                           access="start" if chapter else "work"))
    return rows


def kadocomi(query):
    tree = page(f"{KADO}/search", params={"keyword": query})
    rows = []
    for a in tree.xpath('//a[starts-with(@href,"/detail/") and .//*[contains(@class,"WorkCard_title")]]'):
        href = absolute(KADO, a.get("href"))
        direct = "/episodes/" in href
        rows.append(result(value(a, './/*[contains(@class,"WorkCard_title")]'), href.split("/episodes/")[0],
                           "comic", image=cover(a, KADO), read=href if direct else "",
                           access="start" if direct else "work"))
    return rows


def kadocomi_directory(url, number=1):
    path = url.removeprefix(KADO)
    if number != 1 or url != KADO + path or not (work_match := re.fullmatch(KADO_WORK, path)):
        raise SourceError("カドコミ作品目录链接无效")
    tree = retry_temporary(page, url, timeout=(4, 10), max_bytes=8_000_000, redirects=False)
    state = json.loads(tree.xpath('string(//script[@id="__NEXT_DATA__"])'))["props"]["pageProps"]
    data = next((query["state"]["data"] for query in state["dehydratedState"]["queries"]
                 if query["queryKey"][0] == "/api/contents/details/work"), None)
    if not data or data["work"]["code"] != work_match[1]:
        raise SourceError("カドコミ返回的作品编号与链接不一致")
    work = data["work"]
    first, latest = data["firstEpisodes"], data["latestEpisodes"]
    episodes = {}
    for row in [*first["result"], *reversed(latest["result"])]:
        if row.get("serviceId") == "web":
            episodes.setdefault(row["code"], row)
    web_count = len(episodes)
    # The public work page links the volume previews available in this view.
    previews = {link.split("?", 1)[0] for link in tree.xpath('//a[contains(@href,"/episodes/")]/@href')}
    volume_rows = [*data.get("comics", {}).get("result", []), data.get("firstComic"), data.get("latestComic")]
    for volume in filter(None, volume_rows):
        for row in volume.get("episodes", []):
            if row.get("serviceId") == "web_trial" and f"{path}/episodes/{row['code']}" in previews:
                episodes.setdefault(row["code"], row)
    prefix = work_match[1].removesuffix("_S")
    rows = []
    for code, row in episodes.items():
        if not re.fullmatch(rf"{prefix}\d{{10}}_E", code):
            raise SourceError("カドコミ返回了其他作品的章节编号")
        kind = ("unavailable" if row.get("isActive") is not True
                else "preview" if row["serviceId"] == "web_trial" else "public")
        rows.append({"title": row["title"].strip(), "url": f"{url}/episodes/{code}",
                     "lang": work.get("language") or "ja", "external_kind": kind})
    total = max(first["total"], latest["total"])
    return {"mode": "chapters", "scope": "external-directory", "title": work["title"],
            "series": work["title"], "series_url": url, "language": work.get("language") or "ja",
            "chapters": [], "external_chapters": rows, "total_chapters": total,
            "directory_complete": web_count == total}


def gangan(_query):
    tree = page(f"{GANGAN}/search")
    state = json.loads(tree.xpath('string(//script[@id="__NEXT_DATA__"])'))["props"]["pageProps"]
    return [result(item["name"], f'{GANGAN}/title/{item["titleId"]}', "comic", author=item.get("author", ""),
                   image=absolute(GANGAN, item.get("imageUrl")), access="start")
            for section in state["data"]["sections"] for item in section.get("titleLinks", [])]


def gigaviewer_reader(url):
    tree = page(url, timeout=(5, 12), max_bytes=8_000_000, redirects=False)
    raw = tree.xpath('string(//script[@id="episode-json"]/@data-value)')
    if not raw:
        raise SourceError("原站未公开这一话的漫画页")
    try:
        data = json.loads(raw)
    except ValueError as exc:
        raise SourceError("章节数据无法解析") from exc
    product = data.get("readableProduct") or {}
    structure = product.get("pageStructure") or {}
    if structure.get("choJuGiga") == "baku":
        raise SourceError("原站使用专用漫画查看器，请点「原站」阅读")
    pages = [item["src"] for item in structure.get("pages", [])
             if item.get("type") == "main" and item.get("src")]
    if not pages:
        raise SourceError("原站未公开这一话的漫画页")
    return {"mode": "image", "title": product.get("title", value(tree, "//title")),
            "pages": pages, "direction": structure.get("readingDirection", "rtl"),
            "series": (product.get("series") or {}).get("title", ""),
            "previous": product.get("prevReadableProductUri") or "",
            "next": product.get("nextReadableProductUri") or "",
            "free": value(tree, '(//a[contains(@class,"next-episode-free-link")])[1]/@href')}


def gigaviewer_directory(url):
    tree = page(url, timeout=(5, 12), max_bytes=8_000_000, redirects=False)
    allowed = re.escape("https://" + urlsplit(url).netloc)
    links = tree.xpath('//a[contains(@href,"/rss/series/")]/@href')
    feed = next((link for raw in links if re.fullmatch(allowed + r"/rss/series/\d+", link := absolute(url, raw))), "")
    if not feed:
        raise SourceError("这一话没有公开目录")
    data = fetch(feed, timeout=(5, 12), redirects=False).content
    try:
        root = etree.fromstring(data, parser=etree.XMLParser(resolve_entities=False, no_network=True))
    except etree.XMLSyntaxError as exc:
        raise SourceError("公开目录无法解析") from exc
    chapters = [{"title": row.findtext("title"), "url": row.findtext("link"), "lang": "ja"}
                for row in reversed(root.findall("./channel/item"))]
    return [item for item in chapters if item["title"] and re.fullmatch(allowed + r"/(?:episode|volume)/\d+", item["url"] or "")]


def series_name(tree):
    return value(tree, '//meta[@property="og:title"]/@content') or value(tree, "//title")


def webtoon_reader(url):
    tree = page(url, timeout=(5, 12), max_bytes=12_000_000, redirects=False)
    pages = []
    for image in tree.xpath('//img[contains(@class,"_images")]'):
        src = image.get("data-url") or image.get("data-src") or image.get("src", "")
        if src and "bg_transparency" not in src:
            pages.append(absolute(url, src))
    if not pages:
        raise SourceError("章节没有公开页面")
    series = value(tree, '//a[contains(@class,"subj")]')
    locale = urlsplit(url).path.split("/")[1]
    language = "zh" if urlsplit(url).netloc == "www.dongmanmanhua.cn" else {"zh-hant": "zh-hk"}.get(locale, locale)
    episode = value(tree, '//*[contains(concat(" ",normalize-space(@class)," ")," sub_title ")]')
    scope = "preview" if re.fullmatch(r"(?:series\s+)?(?:preview|trailer|teaser)|预告|預告", episode, re.I) else "chapter"
    return {"mode": "image", "title": series_name(tree) or value(tree, '//h1'),
            "series": series, "pages": pages, "layout": "scroll",
            "language": language, "scope": scope,
            "previous": absolute(url, value(tree, '//a[contains(@class,"_prevEpisode")]/@href')),
            "next": absolute(url, value(tree, '//a[contains(@class,"_nextEpisode")]/@href'))}


def webtoon_directory(url, number):
    parts = urlsplit(url)
    title_id = parse_qs(parts.query)["title_no"][0]
    # /<locale>/<genre>/<title>/list -> /<locale>/<genre>/<title>/list
    prefix = parts.path.rsplit("/", 1)[0].rstrip("/")
    base = f"https://{parts.netloc}{prefix}/list?title_no={title_id}"
    tree = retry_temporary(page, f"{base}&page={number}", redirects=False)
    locale = parts.path.split("/")[1]
    language = "zh" if parts.netloc == "www.dongmanmanhua.cn" else {"zh-hant": "zh-hk"}.get(locale, locale)
    chapters = []
    for link in tree.xpath('//*[@id="_listUl"]//li[@data-episode-no]/a[contains(@href,"/viewer?")]'):
        target = absolute(base, link.get("href"))
        if parse_qs(urlsplit(target).query).get("title_no") == [title_id]:
            chapters.append({"title": value(link, './/*[contains(@class,"subj")]') or value(link, "."),
                             "url": target, "lang": language})
    pages = {number}
    for link in tree.xpath('//*[contains(@class,"paginate")]//a[@href]/@href'):
        match = re.fullmatch(re.escape(base) + r"&page=([1-9]\d{0,3})", absolute(base, link))
        if match:
            pages.add(int(match[1]))
    if not chapters:
        raise SourceError("原站未公开这一页的章节目录")
    return {"chapters": chapters, "page": number, "pages": sorted(pages)}


def naver_detail(title_id, number):
    return f"{NAVER}/webtoon/detail?titleId={title_id}&no={number}"


def naver_directory(url, number):
    params = parse_qs(urlsplit(url).query)
    title_id = params["titleId"][0]
    base = f"{NAVER}/webtoon/list?titleId={title_id}"
    tree = retry_temporary(page, base, params={"page": number}, redirects=False)
    chapters = []
    for link in tree.xpath('//a[starts-with(@href,"/webtoon/detail?")]'):
        args = parse_qs(urlsplit(link.get("href")).query)
        episode = args.get("no", [""])[0]
        title = value(link, './/*[contains(concat(" ",normalize-space(@class)," ")," name ")]')
        if args.get("titleId") == [title_id] and re.fullmatch(r"[1-9]\d*", episode) and title:
            chapters.append({"title": title, "url": naver_detail(title_id, episode), "lang": "ko"})
    pages = {number}
    for link in tree.xpath('//a[starts-with(@href,"/webtoon/list?")]/@href'):
        args = parse_qs(urlsplit(link).query)
        page_number = args.get("page", [""])[0]
        if args.get("titleId") == [title_id] and re.fullmatch(r"[1-9]\d{0,3}", page_number):
            pages.add(int(page_number))
    if not chapters:
        raise SourceError("原站未公开这一页的章节目录")
    return {"chapters": chapters, "page": number, "pages": sorted(pages)}


def naver_reader(url):
    tree = retry_temporary(page, url, timeout=(5, 12), max_bytes=8_000_000, redirects=False)
    params = parse_qs(urlsplit(url).query)
    title_id, number = params["titleId"][0], params["no"][0]
    prefix = f"/{title_id}/{number}/"
    pages = [src for src in tree.xpath('//img[contains(@class,"toon_image") or contains(@class,"swiper-lazy")]/@data-src')
             if urlsplit(src).path.startswith((f"/mobilewebimg{prefix}", f"/webtoon{prefix}"))]
    if not pages:
        raise SourceError("NAVER 未公开此话的漫画页")
    title = series_name(tree)
    series = title.rsplit(" - ", 1)[0]
    scope = "preview" if value(tree, '//title').partition(" ::")[0] in {"예고편", "예고", "티저"} else "chapter"
    navigation = {}
    for script in tree.xpath('//script[contains(.,"prevArticle:") or contains(.,"nextArticle:")]/text()'):
        for direction, section in re.findall(r"(prev|next)Article:\s*\{([^}]+)\}", script):
            details = dict(re.findall(r"\b(titleId|no|chargeYn):\s*'([^']*)'", section))
            episode = details.get("no", "")
            if details.get("titleId") == title_id and details.get("chargeYn") == "N" and re.fullmatch(r"[1-9]\d*", episode):
                navigation["previous" if direction == "prev" else "next"] = naver_detail(title_id, episode)
    list_link = value(tree, '(//a[starts-with(@href,"/webtoon/list?") and contains(@href,"page=")])[1]/@href')
    directory_page = parse_qs(urlsplit(list_link).query).get("page", ["1"])[0]
    return {"mode": "image", "title": title, "series": series, "pages": pages, "layout": "scroll", "language": "ko",
            "scope": scope, "directory_page": int(directory_page) if re.fullmatch(r"[1-9]\d{0,3}", directory_page) else 1,
            **navigation}


def naver_first(url):
    tree = retry_temporary(page, url, redirects=False)
    title_id = parse_qs(urlsplit(url).query)["titleId"][0]
    first = value(tree, '//a[contains(@class,"_first_article_link") and @data-inspection-status="NORMAL"]/@data-article-no')
    if re.fullmatch(r"[1-9]\d*", first):
        return naver_detail(title_id, first)
    return naver_directory(url, 1)["chapters"][-1]["url"]


def sqex_preview(url):
    tree = retry_temporary(page, url, timeout=(5, 12), redirects=False)
    images = [src for src in tree.xpath(
        '(//*[contains(concat(" ",normalize-space(@class)," ")," fotorama ")])[1]//*[@data-img]/@data-img')
        if re.fullmatch(r"img/\d{3}\.jpg", src)]
    scripts = tree.xpath('//script[starts-with(@src,"/common/js/fotorama_pages")]/@src')
    viewer = next((version for script in scripts if (version := re.fullmatch(
        r"/common/js/fotorama_pages(_v110)?\.js(?:\?v=\d+)?", script))), None)
    if not images and viewer:
        settings = "\n".join(tree.xpath('//script[contains(.,"fr_pagenum")]/text()'))
        count = re.search(r"\bfr_pagenum\s*=\s*(\d{1,3})\s*;", settings)
        directory = re.search(r"""\bfr_dir\s*=\s*['"]([^'"]+)""", settings)
        if count and 3 <= int(count[1]) <= 450 and (not directory or directory[1] == "img/"):
            padding = re.search(r"\bfr_spacer\s*=\s*\[([\d,\s]*)\]", settings)
            omitted = set(map(int, re.findall(r"\d+", padding[1]))) if padding else set()
            last = int(count[1])
            if re.search(r"\bfr_ad\s*=\s*true\s*;", settings):
                omitted.add(last)
                if viewer[1]:
                    omitted.add(last - 1)
            images = [f"img/{i:03}.jpg" for i in range(1, last + 1) if i not in omitted]
    if len(images) < 3:
        raise SourceError("出版社的这一卷没有返回可内读的试读页")
    title = series_name(tree).removesuffix(" 試し読み | SQUARE ENIX")
    return {"mode": "image", "title": title, "series": title, "pages": [absolute(url, src) for src in images],
            "direction": "rtl", "language": "ja", "scope": "preview", "image_kind": "novel"}


TAPAS = "https://tapas.io"
TAPAS_WORK = r"/series/([a-zA-Z0-9_-]{1,180})(?:/info)?/?"
TAPAS_EPISODE = r"/episode/([1-9]\d{0,11})"


@lru_cache(maxsize=256)
def tapas_series(slug, _cache_window):
    work = f"{TAPAS}/series/{slug}"
    tree = retry_temporary(page, work + "/info", timeout=(4, 10), max_bytes=8_000_000, redirects=False)
    canonical = value(tree, '//link[@rel="canonical"]/@href')
    setup = value(tree, '//script[contains(.,"pandaWeb.series({")]')
    series_id = re.search(r"pandaWeb\.series\(\{[^}]*?\bseries:\s*\{\s*id:\s*([1-9]\d{0,11})\b", setup)
    if canonical.rstrip("/").casefold() != (work + "/info").casefold() or not series_id:
        raise SourceError("Tapas 作品页没有返回系列编号")
    title = series_name(tree).rsplit(" | Tapas", 1)[0].removeprefix("Read ").strip()
    since = value(tree, '//*[contains(concat(" ",normalize-space(@class)," ")," js-episode-loading-indicator ")]/@data-since')
    return series_id[1], title, since if re.fullmatch(r"\d{13}", since) else ""


@lru_cache(maxsize=192)
def tapas_episode_rows(series_id, number, work, since, _window=None):
    params = {"page": number, "sort": "OLDEST", "large": "true"}
    if since:
        params["since"] = since
    payload = retry_temporary(api, f"{TAPAS}/series/{series_id}/episodes",
                              params=params,
                              timeout=(4, 10), max_bytes=5_000_000, referer=work + "/info", redirects=False)
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, dict) or payload.get("code") != 200:
        raise SourceError("Tapas 没有返回话目录")
    rows, state = data.get("episodes"), data.get("pagination")
    if not isinstance(rows, list) or not isinstance(state, dict):
        raise SourceError("Tapas 没有返回话目录")
    total, limit = state.get("total"), state.get("max_limit")
    if (type(total) is not int or total < 0 or type(limit) is not int or not 1 <= limit <= 100):
        raise SourceError("Tapas 没有返回有效的目录页数")
    last = max(1, (total + limit - 1) // limit)
    if (not 1 <= number <= last <= 2000 or state.get("has_next") is not (number < last)
            or len(rows) != min(limit, max(0, total - (number - 1) * limit))):
        raise SourceError("Tapas 返回的目录分页与条目总数不符")
    return rows, total, last, limit


def tapas_public(row):
    return row.get("free") is True and not (row.get("must_pay") or row.get("early_access") or row.get("scheduled"))


def tapas_directory(url, number=1):
    parts = urlsplit(url)
    match = re.fullmatch(TAPAS_WORK, parts.path)
    if parts.scheme != "https" or parts.netloc != "tapas.io" or parts.query or parts.fragment or not match:
        raise SourceError("Tapas 目录链接无效")
    work = f"{TAPAS}/series/{match[1]}"
    series_id, title, since = tapas_series(match[1], int(time.time() // 600))
    rows, total, last, _ = tapas_episode_rows(series_id, number, work, since, int(time.time() // 600))
    chapters = []
    restricted = []
    seen = set()
    for row in rows:
        episode, scene = row.get("id"), row.get("scene")
        if (type(episode) is not int or episode < 1 or episode in seen or type(scene) is not int
                or scene < 1 or not isinstance(row.get("title"), str)):
            raise SourceError("Tapas 返回了无效或重复的章节编号")
        seen.add(episode)
        if row.get("scheduled"):
            continue
        entry = {"title": row["title"] or f"Episode {scene}", "url": f"{TAPAS}/episode/{episode}",
                 "lang": "en", "number": scene}
        if tapas_public(row):
            chapters.append(entry)
        else:
            restricted.append({**entry, "locked": True})
    return {"mode": "chapters", "title": title, "series": title, "series_url": work, "chapters": chapters,
            "url": work, "language": "en",
            "page": number, "directory_page": number, "total_chapters": total,
            "listed_open": len(chapters), "restricted": len(restricted), "restricted_count": len(restricted),
            "restricted_chapters": restricted, "directory_complete": len(chapters) + len(restricted) == len(rows),
            "directory_pages": list(range(1, last + 1)), "pages": list(range(1, last + 1))}


def tapas_navigation(work, episode, scene):
    match = re.fullmatch(re.escape(TAPAS) + TAPAS_WORK, work)
    if not match or not re.fullmatch(r"[1-9]\d{0,11}", episode) or not re.fullmatch(r"[1-9]\d{0,7}", scene):
        raise SourceError("Tapas 章节位置无效")
    episode, scene = int(episode), int(scene)
    work = f"{TAPAS}/series/{match[1]}"
    window = int(time.time() // 600)
    series_id, _, since = tapas_series(match[1], window)

    def rows_at(number):
        return tapas_episode_rows(series_id, number, work, since, window)

    _, _, last, limit = rows_at(1)
    low, high = 1, last
    number = min(last, (scene - 1) // limit + 1)
    while low <= high:
        rows = rows_at(number)[0]
        position = next((index for index, row in enumerate(rows) if row.get("id") == episode), None)
        if position is not None:
            break
        scenes = [row.get("scene") for row in rows]
        if not scenes or any(type(value) is not int for value in scenes):
            raise SourceError("Tapas 没有返回章节在目录中的位置")
        if scene < min(scenes):
            high = number - 1
        elif scene > max(scenes):
            low = number + 1
        else:
            raise SourceError("这话没有出现在该作品目录中")
        number = (low + high) // 2
    else:
        raise SourceError("这话没有出现在该作品目录中")

    result = {"directory_page": number}
    for field, step, entries in (("previous", -1, rows[:position][::-1]), ("next", 1, rows[position + 1:])):
        nearest = None
        for offset in range(3):
            other_page = number + offset * step
            if not 1 <= other_page <= last:
                break
            if offset:
                entries = rows_at(other_page)[0][::step]
            for row in entries:
                if row.get("scheduled"):
                    continue
                if type(row.get("id")) is not int or row["id"] <= 0:
                    raise SourceError("Tapas 返回了无效的章节编号")
                entry = {"url": f"{TAPAS}/episode/{row['id']}", "title": row.get("title", ""),
                         "locked": not tapas_public(row)}
                if nearest is None:
                    nearest = result[field] = entry
                if not entry["locked"]:
                    if entry is not nearest:
                        result[field + "_public"] = entry
                    break
            else:
                continue
            break
    return result


def tapas_reader(url):
    match = re.fullmatch(re.escape(TAPAS) + TAPAS_EPISODE, url)
    if not match:
        raise SourceError("Tapas 章节链接无效")
    payload = retry_temporary(api, url + "/info", timeout=(4, 10), redirects=False)
    detail = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(detail, dict) or payload.get("code") != 200 or detail.get("id") != int(match[1]):
        raise SourceError("Tapas 没有返回所选章节")
    if not tapas_public(detail):
        raise SourceError("这一话需要在原站解锁")
    tree = page(url, timeout=(5, 12), max_bytes=8_000_000, redirects=False)
    path = value(tree, '//a[contains(concat(" ",normalize-space(@class)," ")," nav-button ") and @data-ga-label="episode_w_tab"]/@href')
    series = re.fullmatch(TAPAS_WORK, path)
    title = detail.get("title") or series_name(tree)
    label = series_name(tree).rsplit(" | Tapas", 1)[0].removeprefix("Read ").removesuffix(" :: " + title)
    content = {"title": title, "series": label, "series_url": f"{TAPAS}/series/{series[1]}" if series else "",
               "language": "en"}
    if series and type(detail.get("scene")) is int and detail["scene"] > 0:
        content["episode_number"] = detail["scene"]
    for field, key in (("previous", "prev_ep_id"), ("next", "next_ep_id")):
        neighbour = detail.get(key)
        content[field] = f"{TAPAS}/episode/{neighbour}" if type(neighbour) is int and neighbour > 0 else ""
    images = tree.xpath('//img[contains(concat(" ",normalize-space(@class)," ")," content__img ")]')
    if images:
        pages = [img.get("data-src", "") for img in images]
        if images[0].get("data-contents-size") != str(len(pages)) or len(set(pages)) != len(pages):
            raise SourceError("Tapas 返回的图页数量不符或存在重复图页")
        return {**content, "mode": "image", "pages": pages, "layout": "scroll", "scope": "chapter"}
    body = tree.xpath('//article[contains(concat(" ",normalize-space(@class)," ")," ep-html-contents ")]'
                      ' | //*[contains(concat(" ",normalize-space(@class)," ")," episode__body ")]')
    return {**text_data(tree, body), **content, "scope": "novel-chapter"}


def text_data(tree, nodes):
    for node in nodes:
        for br in node.xpath('.//br'):
            br.tail = "\n" + (br.tail or "")
    body = "\n".join(node.text_content().strip() for node in nodes)
    body = "\n".join(line.strip() for line in body.splitlines() if line.strip())
    if not body:
        raise SourceError("章节没有公开文字")
    return {"mode": "text", "title": series_name(tree), "text": body}


def narou_entries(**filters):
    payload = retry_temporary(api, NAROU_API, params={"out": "json", "of": "t-n-w-gf", **filters},
                              timeout=(4, 7), redirects=False)
    if (not isinstance(payload, list) or not payload or not isinstance(payload[0], dict)
            or type(payload[0].get("allcount")) is not int):
        raise SourceError("小説家になろう没有返回作品列表")
    entries = []
    for entry in payload[1:]:
        path = "/" + entry.get("ncode", "").lower() + "/"
        if entry.get("title") and re.fullmatch(NAROU_WORK, path):
            entries.append((unescape(entry["title"]), NAROU + path, unescape(entry.get("writer", "")),
                            entry.get("general_firstup", "")[:7]))
    return payload[0]["allcount"], entries


def narou_search(query):
    if not re.search(r"[\u3040-\u30ff\u3400-\u9fff]", query):
        return []
    _, entries = narou_entries(word=query, title=1, order="hyoka", lim=30)
    return [result(title, url, "novel", author=author, access="original") for title, url, author, _ in entries]


def narou_directory(url, number=1, *, tree=None):
    path = re.match(NAROU_WORK, urlsplit(url).path)[0]
    work = NAROU + path
    if tree is None:
        tree = retry_temporary(page, work, params={"p": number} if number > 1 else None,
                               timeout=(5, 12), redirects=False)
    chapters = []
    for link in tree.xpath('//div[@class="p-eplist__sublist"]/a[@href]'):
        href = link.get("href")
        if re.fullmatch(NAROU_CHAPTER, href) and href.startswith(path):
            chapters.append({"title": value(link, "."), "url": NAROU + href, "lang": "ja"})
    match = next((int(q) for href in tree.xpath('//a[contains(@class,"c-pager__item--last")]/@href')
                  for q in parse_qs(urlsplit(href).query).get("p", []) if q.isdecimal()), number)
    if not chapters and number == 1 and tree.xpath('//div[@class="p-novel__body"]'):
        chapters.append({"title": value(tree, '//h1[@class="p-novel__title"]') or series_name(tree),
                         "url": work, "lang": "ja"})
    if not chapters or not number <= match <= 2000:
        raise SourceError("小説家になろう没有提供这一页的公开目录")
    return {"chapters": chapters, "pages": list(range(1, match + 1))}


def narou_reader(url):
    tree = retry_temporary(page, url, timeout=(5, 12), max_bytes=8_000_000, redirects=False)
    path = urlsplit(url).path
    work = NAROU + re.match(NAROU_WORK, path)[0]
    title = value(tree, '//h1[contains(@class,"p-novel__title")]') or series_name(tree)
    nodes = tree.xpath('//div[@class="p-novel__body"]')
    if not nodes and url == work:
        directory = narou_directory(url, tree=tree)
        return {"mode": "chapters", "title": title, "language": "ja", "scope": "web-original",
                "chapters": directory["chapters"], "directory_pages": directory["pages"]}
    for node in nodes:
        for discard in node.xpath('.//script | .//style | .//rp | .//rt'):
            discard.drop_tree()
    blocks = [block for node in nodes for block in node.xpath('.//p')]
    item = text_data(tree, blocks or nodes)
    series = value(tree, f'//*[contains(@class,"p-novel")]//a[@href="{urlsplit(work).path}" and not(contains(@class,"c-pager"))]')
    item.update(title=title, series=series or series_name(tree).split(" - ", 1)[0], series_url=work,
                language="ja", scope="web-original")
    if url != work:
        item["directory_page"] = (int(path.rstrip("/").rsplit("/", 1)[1]) - 1) // 100 + 1
        for key, suffix in (("next", "next"), ("previous", "before")):
            target = value(tree, f'//a[contains(@class,"c-pager__item--{suffix}")]/@href')
            if re.fullmatch(NAROU_CHAPTER, target) and target.startswith(urlsplit(work).path):
                item[key] = NAROU + target
    return item


def wuxia_entry(tree, entity, slug):
    data = tree.xpath('string(//script[contains(text(),"window.__REACT_QUERY_STATE__")])')
    try:
        state = json.JSONDecoder().raw_decode(data.partition("=")[2].lstrip())[0]
        return next((row["state"]["data"]["item"] for row in state["queries"]
                     if row["queryKey"][:2] == [entity, slug] and row["state"].get("data", {}).get("item")), {})
    except (ValueError, KeyError, TypeError, AttributeError):
        return {}


def wuxia_groups(novel):
    groups = novel.get("chapterInfo", {}).get("chapterGroups", [])
    return sorted((group for group in groups if group.get("title") and type(group.get("order")) is int),
                  key=lambda group: group["order"])


@lru_cache(maxsize=80)
def wuxia_novel(work, _cache_window):
    tree = retry_temporary(page, work, timeout=(5, 12), redirects=False)
    slug = work.rsplit("/", 1)[1]
    novel = wuxia_entry(tree, "novel", slug)
    if not novel.get("name"):
        raise SourceError("Wuxiaworld 没有返回作品资料")
    return novel


def wuxia_directory(url, number=1):
    path = urlsplit(url).path
    work = re.match(WUXIA_WORK, path)
    if not work:
        raise SourceError("Wuxiaworld 作品链接无效")
    return wuxia_volume(WUXIA + work[0], number, int(time.time() // 600))


@lru_cache(maxsize=80)
def wuxia_volume(work, number, _cache_window):
    from playwright.sync_api import Error as BrowserError, sync_playwright

    slug = work.rsplit("/", 1)[1]
    novel = wuxia_novel(work, _cache_window)
    groups = wuxia_groups(novel)
    if not 1 <= number <= len(groups):
        raise SourceError("Wuxiaworld 没有返回这一卷的公开目录")
    group = groups[number - 1]
    volume = group["title"]
    expected = (group.get("counts") or {}).get("total")
    prefix = f"/novel/{slug}/"
    try:
        with WUXIA_DIRECTORY_SLOTS, sync_playwright() as driver:
            browser = driver.chromium.launch(channel="msedge", headless=True)
            try:
                tab = browser.new_page()
                def allow_directory(route):
                    request = route.request
                    if (urlsplit(request.url).hostname in {"www.wuxiaworld.com", "api2.wuxiaworld.com"}
                            and request.resource_type not in {"image", "font", "media"}):
                        route.continue_()
                    else:
                        route.abort()
                tab.route("**/*", allow_directory)
                response = tab.goto(work, wait_until="domcontentloaded", timeout=16_000)
                if response is None or not response.ok or tab.url != work:
                    raise SourceError("原站未公开显示作品目录")
                tab.get_by_role("tab", name="Chapters", exact=True).click(timeout=8_000)
                heading = tab.locator(".MuiAccordionSummary-root").filter(
                    has=tab.get_by_text(volume, exact=True))
                panel = heading.locator("xpath=ancestor::*[contains(concat(' ', normalize-space(@class), ' '), ' MuiAccordion-root ')][1]")
                heading.click(timeout=8_000)
                links = panel.locator(f'a.group[href^="{prefix}"]')
                links.first.wait_for(timeout=10_000)
                rows = links.evaluate_all("""anchors => anchors.map(a => ({
                    path: a.getAttribute('href'),
                    title: a.querySelector('span')?.textContent.trim(),
                    open: a.querySelector('[role="status"]')?.childElementCount === 0
                })).reverse()""")
            finally:
                browser.close()
    except BrowserError as exc:
        raise SourceError("暂时无法读取原站的分卷目录，请重试或查看原站") from exc
    chapters = {}
    for row in rows:
        path = row["path"]
        if row.get("open") and row.get("title") and re.fullmatch(re.escape(prefix) + r"[a-z0-9][a-z0-9-]*", path):
            chapter = {"title": row["title"], "url": WUXIA + path, "lang": "en"}
            if match := re.match(r"Chapter\s+(\d+(?:\.\d+)?)\b", row["title"], re.I):
                chapter["number"] = match[1]
            chapters[path] = chapter
    sections = {i: group["title"] for i, group in enumerate(groups, 1)}
    return {"mode": "chapters", "title": novel["name"], "language": "en", "chapters": list(chapters.values()),
            "directory_page": number, "directory_pages": list(sections), "pages": list(sections), "sections": sections,
            "restricted_count": sum(not row["open"] for row in rows),
            "directory_complete": expected == len(rows) and len({row["path"] for row in rows}) == len(rows)
            and len(chapters) == sum(row["open"] for row in rows)}


def wuxia_reader(url):
    tree = retry_temporary(page, url, timeout=(5, 12), redirects=False)
    path = urlsplit(url).path
    slug = path.split("/")[2]
    chapter = wuxia_entry(tree, "chapter", slug)
    novel = wuxia_entry(tree, "novel", slug)
    if (chapter.get("slug") != path.rsplit("/", 1)[-1] or chapter.get("visible") is not True
            or chapter.get("pricingInfo", {}).get("isFree") is not True):
        raise SourceError("该章没有匿名开放的正文")
    body = '//div[contains(concat(" ",normalize-space(@class)," ")," chapter-content ")]'
    for control in tree.xpath(body + '//*[@aria-hidden="true" or self::button]'):
        control.drop_tree()
    item = text_data(tree, tree.xpath(body + '//p[not(ancestor::blockquote)] | ' + body + '//blockquote'))
    item.update(title=chapter.get("name") or item["title"], series=novel.get("name") or "",
                series_url=f"{WUXIA}/novel/{slug}", scope="novel-chapter", language="en")
    position = chapter.get("number") or {}
    if type(position.get("units")) is int and type(position.get("nanos")) is int:
        def number_value(field):
            return (field.get("units", 0), field.get("nanos", 0))
        for index, group in enumerate(wuxia_groups(novel), 1):
            if (number_value(group.get("fromChapterNumber") or {}) <= number_value(position)
                    <= number_value(group.get("toChapterNumber") or {})):
                item["directory_page"] = index
                break
    siblings = chapter.get("relatedChapterInfo") or {}
    for direction in ("previous", "next"):
        name = "prevChapter" if direction == "previous" else "nextChapter"
        other = siblings.get(name) or {}
        if other.get("visible") is not True or other.get("pricingInfo", {}).get("isFree") is not True:
            continue
        target = other.get("slug", "")
        if re.fullmatch(r"[a-z0-9][a-z0-9-]*", target):
            item[direction] = f"{WUXIA}/novel/{slug}/{target}"
    return item


def saizensen_slug(url):
    parts = urlsplit(url).path.strip("/").split("/")
    return parts[2] if parts[1] in {"twi4", "comics"} else parts[1]


def saizensen_chapters(tree, url):
    chapters = {}
    slug = saizensen_slug(url)
    for anchor in tree.xpath('//a[@href]'):
        target = absolute(url, anchor.get("href"))
        if not re.fullmatch(re.escape(SAIZENSEN) + SAI_EPISODE, target) or saizensen_slug(target) != slug:
            continue
        title = value(anchor, ".")
        if title:
            chapters.setdefault(target, {"title": title, "url": target, "lang": "ja"})
    return sorted(chapters.values(), key=lambda item: item["url"])


def saizensen_reader(url):
    tree = retry_temporary(page, url, timeout=(5, 12), max_bytes=8_000_000, redirects=False)
    path = urlsplit(url).path
    title = value(tree, '//meta[@property="og:title"]/@content').split(" | ")[0] or series_name(tree)
    if re.fullmatch(SAI_WORK, path):
        chapters = saizensen_chapters(tree, url)
        if not chapters:
            raise SourceError("作品没有列出公开章节")
        return {"mode": "chapters", "title": title, "chapters": chapters, "language": "ja"}
    folder, filename = path.rsplit("/", 1)
    basename = filename.removesuffix(".html")
    prefix = f"{folder}/works/{basename}." if path.startswith("/comics/") else f"{folder}/{basename}.res/"
    pages = [target for src in tree.xpath('//img[@src]/@src') if
             re.fullmatch(re.escape(SAIZENSEN) + SAI_IMAGE, target := absolute(url, src)) and
             urlsplit(target).path.startswith(prefix)]
    if not pages:
        raise SourceError("原站未公开此话的漫画页")
    chapters = saizensen_chapters(tree, url)
    previous = next((entry["url"] for entry in reversed(chapters) if entry["url"] < url), "")
    following = next((entry["url"] for entry in chapters if entry["url"] > url), "")
    series = re.search(r"『([^』]+)』", title)
    return {"mode": "image", "title": title, "series": series[1] if series else "",
            "pages": list(dict.fromkeys(pages)), "language": "ja", "direction": "rtl", "scope": "chapter",
            "previous": previous, "next": following}


def shincho_preview(url):
    if re.fullmatch(r"/book/\d{6}/", urlsplit(url).path):
        preview = url + "preview/"
        book = retry_temporary(page, url, timeout=(5, 12), redirects=False)
        if preview not in {absolute(url, href) for href in book.xpath('//a[@href]/@href')}:
            raise SourceError("出版社没有列出公开试读")
        return preview
    tree = retry_temporary(page, url, timeout=(5, 12), redirects=False)
    isbn = re.fullmatch(SHINCHO_SAMPLE, urlsplit(url).path)[1]
    pattern = rf"/images_v2/book/browsing/{isbn}/{isbn}_\d+\.jpg"
    pages = [absolute(url, src) for src in tree.xpath('//li[@class="mod-r-preview__item"]//img/@src')
             if re.fullmatch(pattern, src)]
    if not pages:
        raise SourceError("出版社没有返回公开试读页")
    title = value(tree, '//*[contains(@class,"mod-r-book__title")]') or series_name(tree)
    return {"mode": "image", "title": title, "series": title, "pages": list(dict.fromkeys(pages)),
            "language": "ja", "direction": "rtl", "scope": "preview", "image_kind": "novel"}


def jnovel_reader(url):
    tree = retry_temporary(page, url, timeout=(5, 12), max_bytes=8_000_000, redirects=False)
    path = urlsplit(url).path
    if path.startswith("/series/"):
        chapters = {}
        for link in tree.xpath('//a[normalize-space(.)="Preview"]'):
            href = absolute(url, link.get("href"))
            if not re.fullmatch(r"https://j-novel\.club/read/[a-z0-9-]+", href):
                continue
            volume = link.xpath('ancestor::*[.//h2][1]//h2[1]')
            title = value(volume[0], './text()[normalize-space(.)][1]') if volume else ""
            label = title or href.rsplit("/", 1)[-1].replace("-", " ")
            chapters[href] = {"title": label, "url": href, "lang": "en"}
        if not chapters:
            raise SourceError("J-Novel Club 没有列出公开试读")
        return {"mode": "chapters", "title": series_name(tree), "chapters": list(chapters.values()),
                "scope": "preview", "language": "en"}
    embedded = value(tree, '//iframe[@aria-label="Embedded Reader" and @src]/@src')
    if not re.fullmatch(re.escape(JNC_LABS) + r"/embed/v2/PRT-[A-Z0-9]+", embedded):
        raise SourceError("这一节没有匿名公开试读，请查看原站")
    info = retry_temporary(api, embedded + "/info.json", timeout=(5, 12), redirects=False)
    part = info.get("part", {})
    if info.get("anonymous") is not True or part.get("preview") is not True:
        raise SourceError("这一节没有匿名公开试读，请查看原站")
    document = retry_temporary(page, embedded + "/data.xhtml", timeout=(5, 12), max_bytes=8_000_000, redirects=False)
    blocks = document.xpath('//body//section//*[self::p or self::h1 or self::h2 or self::h3 or self::blockquote]')
    item = text_data(document, blocks)
    item.update(title=part.get("title") or item["title"], language="en", scope="preview")
    return item


def text_reader(url, source):
    if source == "aozora":
        raw = fetch(url, timeout=(5, 12), max_bytes=8_000_000, redirects=False).content
        tree = html.fromstring(raw)
    elif source == "kaku":
        tree = retry_temporary(page, url, timeout=(5, 12), max_bytes=8_000_000, redirects=False)
    else:
        tree = page(url, timeout=(5, 12), max_bytes=8_000_000, redirects=False)
    selectors = {
        "sf": '//*[contains(concat(" ",normalize-space(@class)," ")," article-content ")]',
        "kaku": '//*[contains(@class,"js-episode-body")]',
        "aozora": '//*[contains(@class,"main_text")]',
        "standard": '//main',
        "gutenberg": '//div[contains(concat(" ",normalize-space(@class)," ")," chapter ")]',
    }
    nodes = tree.xpath(selectors[source])
    if source == "sf" and not nodes and value(tree, "//title") in {"出错了", "糟糕,页面找不到了"}:
        raise SourceError("菠萝包原站返回章节错误页")
    if source == "gutenberg" and not nodes:
        nodes = tree.xpath('//body')
    for node in nodes:
        for discard in node.xpath('.//script | .//style | .//rp | .//rt'):
            discard.drop_tree()
    blocks = [block for node in nodes for block in node.xpath('.//p | .//h1 | .//h2 | .//h3 | .//h4')]
    item = text_data(tree, blocks or nodes)
    if source == "kaku":
        work = url.split("/episodes/", 1)[0]
        item.update(title=value(tree, '//*[contains(@class,"widget-episodeTitle")]') or item["title"],
                    series=value(tree, "//h1"), series_url=work, language="ja", scope="web-original")
        for key, anchor_id in (("previous", "contentMain-readPreviousEpisode"), ("next", "contentMain-readNextEpisode")):
            target = absolute(url, value(tree, f'//a[@id="{anchor_id}"]/@href').split("#", 1)[0])
            if re.fullmatch(re.escape(work) + r"/episodes/\d{1,24}", target):
                item[key] = target
    elif source == "sf":
        item["series"] = value(tree, '//*[contains(@class,"crumbs")]//a[contains(@href,"/Novel/")]')
        item["series_url"] = sf_directory_url(url)
        item["scope"] = "novel-chapter"
        item["next"] = absolute(url, value(tree, '//a[contains(normalize-space(.),"下一章")]/@href'))
        item["previous"] = absolute(url, value(tree, '//a[contains(normalize-space(.),"上一章")]/@href'))
    return item


def first_public_text(url, source):
    if source == "kakupublished":
        tree = page(url, timeout=(5, 12), redirects=False)
        pattern = re.escape(urlsplit(url).path) + r"/episodes/\d+"
    else:
        tree = page(url, timeout=(5, 12), max_bytes=8_000_000, redirects=False)
        pattern = r"/novels/\d+/viewer"
    for link in tree.xpath('//a[@href]/@href'):
        if re.fullmatch(pattern, link):
            return absolute(url, link + ("?page=1" if source == "estar" else ""))
    raise SourceError("目录没有提供公开原作正文链接")


def estar_reader(url):
    match = re.fullmatch(r"(/novels/\d+/viewer)\?page=(\d+)", urlsplit(url).path + "?" + urlsplit(url).query)
    if not match:
        raise SourceError("エブリスタ阅读地址无效")
    path, number = match[1], int(match[2])
    tree = page(url, timeout=(5, 12), max_bytes=9_000_000, redirects=False)
    actual = value(tree, '//input[@name="page_number"]/@value')
    if actual != str(number):
        raise SourceError("来源未提供请求的正文页")
    item = text_data(tree, tree.xpath('//*[@class="mainBody"]//*[contains(concat(" ",normalize-space(@class)," ")," content ") and @lang="ja"]'))
    item["title"] = value(tree, '//*[@class="mainBody"]//h1') or item["title"]
    item["series"] = series_name(tree).split(" - ")[0]
    item["scope"] = "web-original"
    controls = '(//div[@class="viewerPager"])[1]'
    for key, suffix, step in (("next", "-next", 1), ("previous", "-prev", -1)):
        if tree.xpath(f'{controls}//a[contains(@class,"{suffix}") and not(contains(@class,"-disabled"))]') and number + step > 0:
            item[key] = f"{ESTAR}{path}?page={number + step}"
    return item


def linovel_catalog():
    rows = {}
    for path in ("/", "/top.html"):
        tree = page(LINOVEL + path, timeout=(5, 12), redirects=False)
        for a in tree.xpath('//a[starts-with(@href,"/novel/") and normalize-space(text())]'):
            target = a.get("href")
            title = value(a, ".")
            if len(title) > 1 and re.fullmatch(r"/novel/\d+\.html", target):
                rows.setdefault(target, result(title, LINOVEL + target, "novel", access="work"))
    return list(rows.values())


def linovel_reader(url):
    tree = page(url, timeout=(5, 12), max_bytes=8_000_000, redirects=False)
    book = urlsplit(url).path.split("/")[2]
    if url.endswith("/catalog"):
        chapters = []
        for a in tree.xpath('//ul[contains(@class,"chapter-list")]//a'):
            title = value(a, ".")
            link = a.get("href", "")
            if title and title not in {"插图", "插圖", "封面", "彩图", "彩圖"} and re.fullmatch(rf"/novel/{book}/\d+\.html", link):
                chapters.append({"title": title, "url": LINOVEL + link, "lang": "zh"})
        if chapters:
            return {"mode": "chapters", "title": series_name(tree), "chapters": chapters}
        raise SourceError("来源没有返回可用的章节目录")
    if re.fullmatch(r"\d+\.html", book):
        return linovel_reader(f"{LINOVEL}/novel/{book[:-5]}/catalog")
    body = tree.xpath('//*[@id="TextContent"]')
    if not body or re.search(r"加[载載]失[败敗]|審核未通過|权限|權限", body[0].text_content()[-140:]):
        raise SourceError("来源未返回完整正文，可以打开原站检查")
    item = text_data(tree, body[0].xpath("./p") or body)
    item.update(title=value(tree, "//h1") or item["title"], language="zh")
    for key, label in (("next", "下一页"), ("previous", "上一页")):
        item[key] = absolute(url, value(tree, f'//a[normalize-space(.)="{label}"]/@href'))
    return item


def standard(query):
    tree = page(STANDARD + "/ebooks", params={"query": query})
    rows = []
    for a in tree.xpath('//a[starts-with(@href,"/ebooks/") and .//*[@property="schema:name"]]'):
        href = absolute(STANDARD, a.get("href"))
        title = value(a, './/*[@property="schema:name"]')
        slug = a.get("href").removeprefix("/ebooks/").replace("/", "_")
        card = next(iter(a.iterancestors("li")), a)
        rows.append(result(title, href, "classic", image=cover(card, STANDARD),
                           read=href + "/text/single-page", download=f"{href}/downloads/{slug}.epub", access="public"))
    return rows


def gutenberg(query):
    tree = page(GUTENBERG + "/ebooks/search/", params={"query": query})
    rows = []
    for a in tree.xpath('//li[contains(@class,"booklink")]/a[starts-with(@href,"/ebooks/")]'):
        number = a.get("href").rsplit("/", 1)[-1]
        if number.isdecimal():
            rows.append(result(value(a, './/*[contains(@class,"title")]'), f"{GUTENBERG}/ebooks/{number}",
                               "classic", author=value(a, './/*[contains(@class,"subtitle")]'),
                               read=f"{GUTENBERG}/cache/epub/{number}/pg{number}-images.html",
                               download=f"{GUTENBERG}/ebooks/{number}.epub3.images", access="public"))
    return rows


DEX_API_HEADERS = {
    "Accept": "application/json",
    "User-Agent": "MangjuanReader/4.2.3 (reader; API client)",
}


def dex_json(path, **kwargs):
    """4.1.4：MangaDex API 现在会对浏览器伪装请求返回 Anubis 验证页；
    改用干净的 API 客户端标识 + Accept: application/json，直接拿到 JSON。"""
    kwargs.setdefault("timeout", (6, 20))
    return retry_temporary(api, f"{DEX_API}{path}", extra_headers=DEX_API_HEADERS, **kwargs)


def dex_names(attrs):
    names = {key: name for alt in attrs["altTitles"] for key, name in alt.items()}
    names.update(attrs["title"])
    title = names.get("zh") or names.get("zh-hk") or names.get("en") or next(iter(names.values()), "")
    return title, list(dict.fromkeys(names.values()))


def mangadex(query):
    data = dex_json("/manga", params={"title": query, "limit": 12,
               "contentRating[]": ["safe", "suggestive"], "includes[]": "cover_art"})
    rows = []
    for entry in data["data"]:
        attrs = entry["attributes"]
        title, names = dex_names(attrs)
        work = f'{DEX}/title/{entry["id"]}'
        filename = next((x["attributes"].get("fileName", "") for x in entry["relationships"]
                         if x["type"] == "cover_art" and x.get("attributes")), "")
        languages = attrs.get("availableTranslatedLanguages")
        advertised = languages is None or bool(set(languages) & set(DEX_READER_LANGUAGES))
        rows.append({**result(title, work, "comic", aliases=names, access="work",
                              image=f'https://uploads.mangadex.org/covers/{entry["id"]}/{filename}.256.jpg' if filename else ""),
                     "compatible_languages": advertised})
    return rows


def dex_chapter(entry):
    data = entry["attributes"]
    name = f'第 {data["chapter"]} 话' if data.get("chapter") else "特别篇"
    title = f'{name} · {data["title"]}' if data.get("title") else name
    return {"title": title, "url": f'{DEX}/chapter/{entry["id"]}', "lang": data["translatedLanguage"],
            "number": data.get("chapter")}


def dex_metadata(identifier):
    return dex_cached_metadata(identifier, int(time.time() // 300))


@lru_cache(maxsize=256)
def dex_cached_metadata(identifier, _cache_window):
    return dex_json(f"/chapter/{identifier}", params={"includes[]": "manga"})["data"]


@lru_cache(maxsize=24)
def dex_reader_feed(identifier, languages, _cache_window):
    params = {"limit": 100, "order[chapter]": "asc", "translatedLanguage[]": languages,
              "contentRating[]": ["safe", "suggestive", "erotica"]}
    entries = []
    feed_complete = False
    for offset in range(0, 1000, 100):
        feed = dex_json(f"/manga/{identifier}/feed", params={**params, "offset": offset})
        entries.extend(entry for entry in feed["data"] if entry["attributes"].get("pages")
                       and entry["attributes"]["pages"] >= 5
                       and not entry["attributes"].get("isUnavailable"))
        if len(feed["data"]) < 100 or offset + 100 >= feed.get("total", 1001):
            feed_complete = offset + len(feed["data"]) == feed.get("total")
            break
    return tuple(entries), feed_complete


def dex_directory(url, page):
    if page != 1:
        raise SourceError("目录页码无效")
    kind, identifier = urlsplit(url).path.strip("/").split("/")
    current = dex_metadata(identifier) if kind == "chapter" else None
    languages = DEX_READER_LANGUAGES
    if current:
        identifier = next(relation["id"] for relation in current["relationships"] if relation["type"] == "manga")
        language = current["attributes"]["translatedLanguage"]
        if language not in languages:
            languages = (*languages, language)
    entries, feed_complete = dex_reader_feed(identifier, languages, int(time.time() // 300))
    if not entries:
        raise SourceError("MangaDex 目前没有返回可内读的章节")
    preference = {"zh": 0, "zh-hk": 0, "ja": 1, "en": 2, "vi": 3, "es": 4, "es-la": 4,
                  "id": 5, "pt-br": 5, "ru": 6, "fr": 7, "it": 7, "ar": 8, "tr": 8,
                  "uk": 9, "hu": 9, "th": 9}
    chapters = [dex_chapter(entry) for entry in entries]
    chapters.sort(key=lambda chapter: preference.get(chapter["lang"], 3))
    directory = {"mode": "chapters", "title": "选择章节", "chapters": chapters,
                 "feed_complete": feed_complete, "series_url": f"{DEX}/title/{identifier}"}
    if current:
        directory.update(dex_adjacent(entries, current))
    return directory


def dex_adjacent(entries, current):
    def number(entry):
        label = entry["attributes"].get("chapter") or ""
        return Decimal(label) if re.fullmatch(r"\d+(?:\.\d+)?", label) else None

    def groups(entry):
        return {relation["id"] for relation in entry["relationships"] if relation["type"] == "scanlation_group"}

    position = number(current)
    if position is None:
        return {}
    language = current["attributes"]["translatedLanguage"]
    current_groups = groups(current)
    choices = {}
    for entry in entries:
        candidate = number(entry)
        if candidate is None or candidate == position or entry["attributes"]["translatedLanguage"] != language:
            continue
        direction = "previous" if candidate < position else "next"
        rank = (abs(candidate - position), groups(entry) != current_groups)
        if direction not in choices or rank < choices[direction][0]:
            choices[direction] = (rank, dex_chapter(entry))
    adjacent = {}
    for direction, (rank, chapter) in choices.items():
        adjacent[direction] = chapter["url"]
        if rank[0] > 1:
            adjacent[f"{direction}_label"] = f'跳至第 {chapter["number"]} 话'
    return adjacent


def mangadex_reader(url):
    kind, identifier = urlsplit(url).path.strip("/").split("/")
    if kind == "title":
        return dex_directory(url, 1)
    metadata = dex_metadata(identifier)
    attrs = metadata["attributes"]
    if attrs.get("isUnavailable") or attrs.get("externalUrl") or not attrs.get("pages"):
        raise SourceError("MangaDex 未提供这一话的公开整话图页")
    response = dex_json(f"/at-home/server/{identifier}", params={"forcePort443": "true"})
    assets = response["chapter"]
    if len(assets["data"]) != attrs["pages"] or len(set(assets["data"])) != attrs["pages"]:
        raise SourceError("MangaDex 返回的图页与原站标注页数不符")
    pages = [f'{response["baseUrl"]}/data/{assets["hash"]}/{filename}' for filename in assets["data"]]
    item = dex_chapter(metadata)
    manga = next((relation for relation in metadata["relationships"] if relation["type"] == "manga"), {})
    series = manga.get("attributes", {}).get("title", {})
    return {"mode": "image", "title": item["title"], "pages": pages, "direction": "rtl", "language": item["lang"],
            "series": series.get("en") or next(iter(series.values()), ""),
            "series_url": f'{DEX}/title/{manga["id"]}' if manga else ""}


def anilist(query):
    document = """query ($search: String) { Page(perPage: 12) {
      media(type: MANGA, search: $search, isAdult: false) {
        id title { romaji english native } synonyms siteUrl format coverImage { medium }
      }
    } }"""
    data = api("https://graphql.anilist.co/", payload={"query": document, "variables": {"search": query}})
    return [result(x["title"].get("english") or x["title"].get("romaji"), x["siteUrl"],
                   "novel" if x["format"] == "NOVEL" else "comic", image=x["coverImage"]["medium"],
                   aliases=[*x["title"].values(), *x.get("synonyms", [])], access="catalog")
            for x in data["data"]["Page"]["media"]]


def kitsu(query):
    data = api("https://kitsu.io/api/edge/manga", params={"filter[text]": query, "page[limit]": 12})
    rows = []
    for item in data["data"]:
        x = item["attributes"]
        if x.get("ageRating") == "R18":
            continue
        rows.append(result(x["canonicalTitle"], f'https://kitsu.io/manga/{x["slug"]}',
                           "novel" if x["subtype"] == "novel" else "comic",
                           image=(x.get("posterImage") or {}).get("small", ""),
                           aliases=[*x["titles"].values(), *(x.get("abbreviatedTitles") or [])], access="catalog"))
    return rows


BOOKWALKER = "https://bookwalker.jp"
WATTPAD = "https://www.wattpad.com"
LEZHIN = "https://www.lezhin.com"
KAKAO_PAGE = "https://page.kakao.com"
KAKAO_SEARCH_API = "https://bff-page.kakao.com/api/gateway/api/v2/search/series"
BOMTOON = "https://www.bomtoon.com"
BOMTOON_SEARCH_API = "https://www.bomtoon.com/api/balcony-search-api/search"


def kakao_page(query):
    """KakaoPage 官方搜索 API：韩国网漫/网小说，跳过成人分级。"""
    data = api(KAKAO_SEARCH_API, params={
        "keyword": query, "category_uid": 0, "is_complete": "false",
        "sort_type": "ACCURACY", "page": 0, "size": 16,
    }, referer="https://page.kakao.com/")
    rows = []
    for item in ((data.get("result") or {}).get("list") or []):
        if int(item.get("age_grade") or 0) >= 19:
            continue
        title = str(item.get("title") or "").strip()
        identifier = item.get("series_id")
        if not title or not identifier:
            continue
        category = str(item.get("category") or "")
        kind = "novel" if "소설" in category or "노블" in category else "comic"
        rows.append(result(title, f"{KAKAO_PAGE}/content/{identifier}", kind,
                           author=str(item.get("authors") or ""),
                           access="work"))
    return rows[:12]


def bomtoon(query):
    """Bomtoon 官方搜索 API：韩国网漫/网小说，过滤成人内容。"""
    data = api(BOMTOON_SEARCH_API, params={
        "searchText": query, "contentsType": "ALL", "page": 0, "size": 24,
        "device": "WEB", "isExcludeAdult": "true", "onlyComplete": "false",
        "isSearchTool": "true", "sortType": "ACCURACY",
    }, referer="https://www.bomtoon.com/")
    rows = []
    for item in ((data.get("data") or {}).get("results") or []):
        if item.get("isAdult"):
            continue
        title = str(item.get("title") or "").strip()
        alias = str(item.get("alias") or "").strip()
        if not title or not alias:
            continue
        image = ""
        for thumb in item.get("thumbnail") or []:
            if thumb.get("thumbnailType") in {"MAIN", "MAIN_NON_ADULT"}:
                image = str(thumb.get("imagePath") or "")
                break
        kind = "novel" if item.get("contentsType") == "novel" else "comic"
        authors = item.get("author") or []
        if isinstance(authors, str):
            authors = [authors]
        rows.append(result(title, f"{BOMTOON}/detail/{alias}", kind,
                           author=", ".join(str(a) for a in authors[:2]), image=image,
                           access="work"))
    return rows[:12]


def lezhin(query):
    """Lezhin 官方搜索 API：韩国网络漫画/漫画平台，过滤成人条目。"""
    data = api(f"{LEZHIN}/lz-api/v2/advanced-search",
               params={"q": query, "t": "all", "order": "popular", "offset": 0, "limit": 16},
               referer="https://www.lezhin.com/ko/search")
    rows = []
    for item in data.get("data") or []:
        if item.get("adult"):
            continue
        title = str(item.get("title") or "").strip()
        alias = str(item.get("alias") or "").strip()
        identifier = item.get("id")
        if not title or not alias or not identifier:
            continue
        authors = [str(a.get("name") or "").strip() for a in item.get("artists") or []
                   if a.get("role") in {"writer", "scripter", "painter"}]
        image = f"https://ccdn.lezhin.com/v2/comics/{identifier}/images/wide?width=400"
        rows.append(result(title, f"{LEZHIN}/ko/comic/{alias}", "comic",
                           author=", ".join(authors[:2]), image=image, access="work"))
    return rows[:12]


def wattpad(query):
    """Wattpad 官方故事 API：真实可搜索的英文小说/同人小说平台。"""
    data = api(f"{WATTPAD}/api/v3/stories",
               params={"query": query, "limit": 12, "fields": "stories(id,title,cover,url,user,language)"})
    rows = []
    for story in data.get("stories") or []:
        title = str(story.get("title") or "").strip()
        url = str(story.get("url") or "").strip()
        if not title or not url.startswith("https://"):
            continue
        author = ((story.get("user") or {}).get("fullname")
                  or (story.get("user") or {}).get("name") or "")
        rows.append(result(title, url, "novel", author=author,
                           image=str(story.get("cover") or ""), access="work"))
    return rows[:12]


def bookwalker(query):
    """BOOK☆WALKER 官方书城搜索：漫画/轻小说发行目录层，可打开商品页。"""
    tree = page(f"{BOOKWALKER}/search/", params={"word": query})
    rows = []
    for link in tree.xpath('//a[contains(@class,"t-o-heading-book-title__link") and @href]')[:16]:
        title = " ".join(link.text_content().split())
        href = absolute(BOOKWALKER, link.get("href"))
        if not title or not href:
            continue
        card = link.xpath('ancestor::div[contains(@class,"t-c-tile-card")]')
        image = ""
        author = ""
        kind = "comic"
        if card:
            node = card[0]
            image = node.xpath('string(.//img[contains(@class,"t-o-thumbnail__img")]/@data-lazy-src)')
            author = " ".join(node.xpath('string(.//p[contains(@class,"--author")])').split())
            if "ラノベ" in node.text_content() or "ライトノベル" in node.text_content():
                kind = "novel"
        rows.append(result(title, href, kind, author=author, image=image, access="catalog"))
    return rows[:12]


def shikimori(query):
    """Shikimori 漫画目录 API：俄文/英文别名，适合作为跨语种检索补充。"""
    data = api("https://shikimori.io/api/mangas", params={"search": query, "limit": 12})
    rows = []
    for item in data if isinstance(data, list) else []:
        title = str(item.get("name") or item.get("russian") or "").strip()
        identifier = item.get("id")
        if not title or not identifier:
            continue
        image = (item.get("image") or {}).get("original") or ""
        if image.startswith("/"):
            image = "https://shikimori.io" + image
        rows.append(result(title, f"https://shikimori.io/mangas/{identifier}", "comic",
                           image=image, aliases=[item.get("russian") or ""], access="catalog"))
    return rows


def internetarchive(query):
    """Internet Archive 书目检索：只收 texts 媒体类型，可打开详情页。"""
    data = api("https://archive.org/advancedsearch.php",
               params={"q": f"title:({query}) AND mediatype:(texts) AND (subject:(manga) OR subject:(comic) OR subject:(light novel))",
                       "fl[]": ["identifier", "title", "creator", "year"],
                       "rows": 12, "page": 1, "output": "json"})
    rows = []
    for doc in (data.get("response") or {}).get("docs", []):
        identifier = str(doc.get("identifier") or "").strip()
        title = str(doc.get("title") or "").strip()
        if not identifier or not title:
            continue
        creator = doc.get("creator") or []
        if isinstance(creator, str):
            creator = [creator]
        rows.append(result(title, f"https://archive.org/details/{identifier}",
                           "novel", author=", ".join(creator[:2]), access="catalog"))
    return rows


def openlibrary(query):
    """Open Library 书目 API：轻小说/漫画英文版的书目层，不冒充正文源。"""
    data = api("https://openlibrary.org/search.json",
               params={"q": query, "limit": 12,
                       "fields": "key,title,author_name,cover_i,first_publish_year,subject"})
    rows = []
    for doc in data.get("docs", []):
        title = str(doc.get("title") or "").strip()
        key = str(doc.get("key") or "")
        if not title or not key.startswith("/works/"):
            continue
        subject = " ".join(doc.get("subject") or []).lower()
        kind = "comic" if "comic" in subject or "manga" in subject else "novel"
        cover = f"https://covers.openlibrary.org/b/id/{doc['cover_i']}-M.jpg" if doc.get("cover_i") else ""
        rows.append(result(title, "https://openlibrary.org" + key, kind,
                           author=", ".join((doc.get("author_name") or [])[:2]),
                           image=cover, access="catalog"))
    return rows


def manga_updates(query):
    data = api("https://api.mangaupdates.com/v1/series/search", payload={"search": query, "perpage": 12})
    return [result(x["title"], x["url"], "novel" if "novel" in (x.get("type") or "").lower() else "comic",
                   image=(x.get("image") or {}).get("url", {}).get("thumb", ""), aliases=[hit.get("hit_title")],
                   access="catalog")
            for hit in data["results"] for x in [hit["record"]]]


def resolve(source, url):
    if source == "wuxia":
        tree = retry_temporary(page, url, timeout=(5, 12), redirects=False)
        path = urlsplit(url).path
        return next((absolute(url, a.get("href")) for a in tree.xpath('//a[@href]')
                     if re.fullmatch(re.escape(path) + r"/[a-z0-9][a-z0-9-]*", a.get("href", ""))
                     and value(a, ".").casefold() == "start reading"), url)
    if source == "naver":
        return naver_first(url)
    if source == "tapas":
        chapters = tapas_directory(url)["chapters"]
        return chapters[0]["url"] if chapters else url
    if source == "yawa":
        episodes = yawa_links(page(url, redirects=False), url)
        return episodes[0] if episodes else url
    if source == "sf":
        directory_url = sf_directory_url(url)
        public = sf_reading_order(sf_directory(directory_url)["chapters"])
        return public[0]["url"] if public else directory_url
    tree = page(url, timeout=(4, 8))
    selectors = {
        "qq": '//a[contains(@class,"works-intro-view")]/@href',
        "dongman": '//a[contains(@class,"a:gofirst")]/@href',
        "webtoon": '//a[contains(@class,"btn_read") and contains(@href,"/viewer?")]/@href',
        "nami": '//a[contains(@class,"spotlight-cta") and contains(@href,"chapter/")]/@href',
        "jnc": '//a[starts-with(@href,"/read/") and contains(.,"Preview")]/@href',
    }
    if source == "gangan":
        links = tree.xpath('//a[contains(@href,"/chapter/")]/@href')
        return absolute(url, links[-1]) if links else url
    key = "webtoon" if source in WEBTOON_LOCALES else source
    return absolute(url, value(tree, selectors[key])) or url
