# -*- coding: utf-8 -*-
"""通用站点适配器：把探测通过的新站点按主题（Madara / MangaThemesia / WordPress / 自研站）
用同一套规则接入，避免逐站写适配器。

三类页面：
- 检索：优先 WordPress 通用接口 /wp-json/wp/v2/search，退回 /?s=
- 作品页：收集章节链接
- 章节页：收集正文图地址
"""
import base64
import html as html_module
import json
import os
import re
import time
import unicodedata
from pathlib import Path
from urllib.parse import quote, unquote, urljoin, urlsplit

import providers as p

INDEX_DIR = Path(os.environ.get("MJ_ROOT") or Path(__file__).resolve().parent) / "index-cache"
INDEX_TTL = 3 * 86400
WORK_LOC = re.compile(r"/(?:manga|manhua|manhwa|comic|comics|serie|series|book|books|title|webtoon|story|novel|novels)/[^/?#]+/?$", re.I)
EPISODE_HINT = re.compile(r"/(?:chapter|chap|ch|episode|ep|read|view|volume)[-_/]", re.I)

IMAGE_PATTERN = re.compile(
    r'<img[^>]+(?:data-src|data-lazy-src|data-original|data-url|src)="\s*([^"\']+?\.(?:jpe?g|png|webp|gif)[^"\']*)"',
    re.I)
CHAPTER_PATTERN = re.compile(
    r'<a[^>]+href="([^"#]+?(?:chapter|chap|read|view|episode|ep-)[^"#]*)"[^>]*>(.*?)</a>',
    re.I | re.S)
WORK_PATTERN = re.compile(
    r'<a[^>]+href="(https?://[^"]*?/(?:manga|manhua|manhwa|comic|comics|series|book|novel|story|read)/[^"#?]+)"[^>]*>(.*?)</a>',
    re.I | re.S)
# 3.10：搜索结果里大量链接是相对地址，且不少站点仍用 http；
# 旧 WORK_PATTERN 只收绝对 https 链接，结果明明搜得到却解析成 0 条。
ANCHOR_PATTERN = re.compile(
    r'<a\b[^>]*\bhref=(["\'])(.+?)\1[^>]*>(.*?)</a>', re.I | re.S)
TAG = re.compile(r"<[^>]+>")
CHAPTER_HINT = re.compile(r"/(?:chapter|chap|read|view|episode|ep-)[^/]*", re.I)
WORK_HINT = re.compile(r"/(?:manga|manhua|manhwa|comic|series|book|story|novel|novels)/", re.I)
# 笔下文学类镜像：作品页 /b/<分类>/<书号>/，章节 /b/<分类>/<书号>/<章节号>.html
BXWORK_PATH = re.compile(r"^/b/\d+/\d+/?$")
# MangaBZ（dm5 家族）：作品页 /<mid>bz/，章节 /m<cid>/
MANGABZ_WORK = re.compile(r"^/\d+bz/?$")
# 笔趣阁类镜像：作品页 /<分类>/<书号>/，章节 /<分类>/<书号>/<章节号>.html
BIGU_WORK = re.compile(r"^/\d+/\d+/?$")


def text_of(html):
    return re.sub(r"\s+", " ", TAG.sub("", html or "")).strip()


# 3.9.29：search() 里所有网络异常以前都是裸 except: pass，结果被 Cloudflare 403
# 拦掉的站和"这个站真没有这本作品"在巡检里长得一模一样，统一显示成
# 「站内搜索没有匹配作品」。这里记下每个站最后一次真实失败原因，供巡检/UI 使用。
LAST_ERROR = {}
# 跟随重定向后真实落地的地址；作品页在镜像域上时，章节链接要按镜像域判断同站。
LAST_FETCH_URL = {}


def _remember(base, exc):
    LAST_ERROR[_site_key(base)] = str(exc or "")[:200]


def _site_key(value):
    """同一站点的 home/作品页/搜索页可能写法不同，按主机名归并。"""
    text = str(value or "").strip()
    if not text:
        return ""
    if "//" not in text:
        text = "https://" + text
    host = urlsplit(text).netloc.lower()
    return host[4:] if host.startswith("www.") else host


def last_error(home=""):
    return LAST_ERROR.get(_site_key(home), "")


def error_kind(text):
    """把网络异常翻译成用户能懂的类别，决定 UI 提示什么。"""
    value = str(text or "")
    if re.search(r"HTTP (?:403|401|429)", value) or "Cloudflare" in value or "Just a moment" in value:
        return "blocked"
    if re.search(r"HTTP 5\d\d", value):
        return "server"
    if "超时" in value or "timed out" in value.lower() or "timeout" in value.lower():
        return "timeout"
    if "SSL" in value or "证书" in value or "CERTIFICATE" in value:
        return "ssl"
    if "解析" in value or "getaddrinfo" in value or "Name or service" in value:
        return "dns"
    return ""


def _decode_html(raw, content_type=""):
    """4.2.3：老中文小说站大量是 GBK/GB2312 页面，旧逻辑硬按 UTF-8 解，
    结果所有汉字变成乱码，搜索、目录、正文三阶段全部被误判成空。"""
    raw = raw or b""
    if not raw:
        return ""
    candidates = []
    head = raw[:8192]
    meta = re.search(rb'charset\s*=\s*["\']?\s*([A-Za-z0-9_-]+)', head, re.I)
    if meta:
        candidates.append(meta.group(1).decode("ascii", "ignore").lower())
    header = re.search(r'charset\s*=\s*["\']?\s*([A-Za-z0-9_-]+)', content_type or "", re.I)
    if header:
        candidates.append(header.group(1).lower())
    candidates.extend(["utf-8", "gb18030", "big5"])
    seen = set()
    for enc in candidates:
        enc = "gb18030" if enc in {"gb2312", "gbk", "x-gbk"} else enc
        if not enc or enc in seen:
            continue
        seen.add(enc)
        try:
            text = raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
        if "\ufffd" in text:
            continue
        return _normalize_attrs(text)
    return _normalize_attrs(raw.decode("utf-8", "replace"))


# 部分国内小说模板把属性写成 `href ="..."`（= 前留空格），原有锚点正则要求
# `href="` 紧贴，导致相对章节链接整批漏判；统一把属性名与 = 之间的空白压掉。
# alpha.15 (P1)：属性名量词限量 {0,80}，避免长文本上 [\w:.-]* 贪心回溯 O(n²)；
# HTML 属性名实际远短于 80 字符，不改变匹配语义。
_ATTR_EQ = re.compile(r'([A-Za-z_:][\w:.-]{0,80})\s*=\s*("|\')')


def _normalize_attrs(text):
    if not text:
        return ""
    return _ATTR_EQ.sub(r"\1=\2", text)


def fetch_html(url, home="", timeout=(5, 20), retry=True, failover=True):
    try:
        return _fetch_html(url, home, timeout, retry, failover)
    except p.SourceError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise p.SourceError("站点暂时无法访问") from exc


def _fetch_html(url, home="", timeout=(5, 20), retry=True, failover=True):
    referer = home or f"{urlsplit(url).scheme}://{urlsplit(url).netloc}/"
    # 3.9.30：国内站换域名后作品页会被 302 到镜像域，以前一律按跨站拒绝，
    # 于是搜索能命中、点进目录就报「目录页没有可识别的章节链接」。
    # 作品页内容只用来抽章节链接，允许跟随；真正的站址由 LAST_FETCH_URL 回传。
    kwargs = {"timeout": timeout, "max_bytes": 4_000_000, "referer": referer, "redirects": True,
              "failover": failover, "allow_cross_site": True}
    response = p.retry_temporary(p.fetch, url, **kwargs) if retry else p.fetch(url, **kwargs)
    landed = str(getattr(response, "url", "") or url)
    LAST_FETCH_URL[_site_key(url)] = landed
    LAST_FETCH_URL[_site_key(landed)] = landed
    content_type = ""
    try:
        content_type = str(response.headers.get("Content-Type") or "")
    except Exception:  # noqa: BLE001
        pass
    return _decode_html(response.content, content_type)


REST_OFF = set()


def rest_search(query, base="", timeout=(2, 5)):
    """3.9.31：WordPress 站的 /wp-json/wp/v2/search 是最便宜的一条「另一种抓法」。

    这些站的搜索框常常由主题用 JS 现拼，`?s=` 返回的是「最新作品」或者空壳；
    而 wp-json 是同一份数据直接以 JSON 给出，一次请求就能拿到作品真地址。
    明确没有 wp-json 的站记进 REST_OFF，同一进程内不再重复试。
    """
    base = (base or "").rstrip("/")
    if not base:
        return []
    key = _site_key(base)
    if key in REST_OFF:
        return []
    parts = urlsplit(base)
    root = f"{parts.scheme or 'https'}://{parts.netloc}"
    try:
        raw = fetch_html(f"{root}/wp-json/wp/v2/search?search={quote(query)}&per_page=20",
                         base, timeout, retry=False, failover=False)
        rows = json.loads(raw)
    except Exception:  # noqa: BLE001
        REST_OFF.add(key)
        return []
    if not isinstance(rows, list):
        REST_OFF.add(key)
        return []
    candidates, works = [], []
    for row in rows:
        if not isinstance(row, dict):
            continue
        url = str(row.get("url") or "")
        if not url.startswith("http"):
            continue
        pair = (text_of(str(row.get("title") or "")), url)
        candidates.append(pair)
        if WORK_LOC.search(urlsplit(url).path):
            works.append(pair)
    if works:
        return works
    # 没有规整的作品路径：至少要求地址里带查询词，避免把「隐私政策」当作品
    tokens = [token for token in re.split(r"[\s:：\-_/]+", query.casefold()) if len(token) >= 3]
    return [pair for pair in candidates
            if tokens and any(token in _slug_key(pair[1]) for token in tokens)]


def index_search(query, base=""):
    """没有搜索接口的站点：用 sitemap 建的作品索引做本地匹配。"""
    base = (base or "").rstrip("/")
    if not base:
        return []
    works = index_of(base)
    key = _slug_key(query)
    if not key or len(key) < 3:
        return []
    hits = []
    for row in works:
        name = _slug_key(row["t"])
        if not name:
            continue
        if key == name:
            hits.append((2, row))
        elif len(key) >= 4 and (key in name or name in key):
            hits.append((1, row))
    hits.sort(key=lambda item: -item[0])
    out, seen = [], set()
    for _, row in hits[:8]:
        if row["u"] in seen:
            continue
        seen.add(row["u"])
        out.append(p.result(_pretty(row["t"]), row["u"], "comic", image=""))
    return out


def _slug_key(value):
    text = unicodedata.normalize("NFKC", value or "").casefold()
    return "".join(char for char in text if char.isalnum())


def _pretty(slug):
    text = re.sub(r"(_|-)+", " ", slug or "").strip()
    return re.sub(r"\s+\d+$", "", text).strip() or slug


def cached_index_search(query, base=""):
    """3.9.31：只读本地 sitemap 索引，不联网。宽搜时用它兜底不会拖慢一轮搜索。"""
    host = urlsplit((base or "").rstrip("/")).netloc.lower()
    if not host:
        return []
    try:
        data = json.loads((INDEX_DIR / f"{host}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return []
    if time.time() - float(data.get("built") or 0) > INDEX_TTL:
        return []
    key = _slug_key(query)
    if not key or len(key) < 3:
        return []
    out = []
    for row in data.get("works") or []:
        name = _slug_key(row.get("t") or "")
        if key == name or (len(key) >= 4 and key in name):
            out.append(p.result(_pretty(row.get("t") or ""), row.get("u") or "", "comic"))
        if len(out) >= 8:
            break
    return out


def index_of(base=""):
    base = (base or "").rstrip("/")
    host = urlsplit(base).netloc.lower()
    if not host:
        return []
    path = INDEX_DIR / f"{host}.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if time.time() - float(data.get("built") or 0) < INDEX_TTL:
            return data.get("works") or []
    except (OSError, ValueError, TypeError):
        pass
    works = build_index(base, host)
    try:
        INDEX_DIR.mkdir(exist_ok=True)
        path.write_text(json.dumps({"built": time.time(), "works": works}, ensure_ascii=False),
                        encoding="utf-8")
    except OSError:
        pass
    return works


CHAPTER_TAIL = re.compile(r"/(?:chapter|chap|ch|episode|ep)[-_]?\d+[^/]*/?$", re.I)


def build_index(base="", host="", limit=2500):
    host = host or urlsplit(base).netloc.lower()
    seen, works = set(), []
    queue = [f"{base}/sitemap.xml", f"{base}/wp-sitemap.xml", f"{base}/sitemap_index.xml"]
    fetched = 0
    while queue and fetched < 9 and len(works) < limit:
        target = queue.pop(0)
        fetched += 1
        try:
            raw = fetch_html(target, base)
        except Exception:  # noqa: BLE001
            continue
        locs = re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", raw)
        for loc in locs:
            loc = loc.replace("&amp;", "&").strip()
            parts = urlsplit(loc)
            if parts.netloc.lower() != host:
                continue
            path = parts.path
            if path.lower().endswith(".xml"):
                if len(queue) < 6:
                    queue.append(loc)
                continue
            if EPISODE_HINT.search(path):
                # 站点 sitemap 只列章节、不列作品时，从章节 URL 反推作品页
                parent = CHAPTER_TAIL.sub("/", path)
                if WORK_LOC.search(parent) and parent not in seen:
                    seen.add(parent)
                    works.append({"t": parent.strip("/").split("/")[-1], "u": f"{parts.scheme}://{parts.netloc}{parent}"})
                continue
            if (not WORK_LOC.search(path)
                    or loc in seen or len(seen) > 40000):
                continue
            if not path.lower().endswith(path.lower().split("/")[-1]) or "?" in loc:
                continue
            seen.add(loc)
            works.append({"t": path.strip("/").split("/")[-1], "u": loc})
            if len(works) >= limit:
                break
    return works


def image_near(html, start, end, base="", title="", url=""):
    """从搜索结果卡片附近取封面，且只接受与作品 slug/标题同名的图片。

    通用搜索页的侧栏经常把“最新作品”的封面放在结果旁边；如果不校验，
    会把《One Piece》配上《Martial Peak》的图，比没有封面更糟。
    """
    window = html[max(0, start - 1800):end + 900]
    slug = urlsplit(url).path.rstrip("/").rsplit("/", 1)[-1].lower()
    tokens = [token for token in re.split(r"[-_]+", slug) if len(token) >= 3]
    title_key = _slug_key(title)
    if title_key and len(title_key) >= 4:
        tokens.append(title_key)
    for tag in re.findall(r"<img\b[^>]*>", window, re.I):
        match = re.search(r'(?:data-src|data-lazy-src|data-original|src)="([^"]+)"', tag, re.I)
        if not match:
            continue
        address = match.group(1).strip()
        if not address or address.startswith(("data:", "blob:")):
            continue
        absolute = urljoin(base + "/", address)
        haystack = _slug_key(absolute)
        if tokens and not any(token in haystack for token in tokens):
            continue
        return absolute
    return ""


def search(query, home="", fast=False, search_url=""):
    base = (home or "").rstrip("/")
    if not base:
        return []
    # 搜索页可能 301 到 apex/www 或镜像域；以前的 add() 只认最初登记的 host 且只收
    # https，导致结果页明明有链接却全被丢掉。这里按可注册域名放行同站链接。
    allowed_sites = {p._site(urlsplit(base).hostname or "")}
    found, seen = [], set()
    # 3.10：候选探测阶段 2/4 秒超时把一批正常但响应 4–6 秒的站直接判成“空”。
    timeout = (3, 8) if fast else (5, 20)
    tokens = [token for token in re.split(r"[\s:：\-_/]+", query.casefold()) if len(token) >= 2]
    target = ""
    if search_url:
        target = urljoin(base + "/", search_url.replace("{query}", quote(query)))

    def remember_site(url):
        landed = LAST_FETCH_URL.get(_site_key(url)) or url
        hostname = urlsplit(landed).hostname or ""
        if hostname:
            allowed_sites.add(p._site(hostname))

    def relevant(title, url):
        """站内 ?s= 结果页常把「最新作品」侧栏一起带出来，不含查询词的直接丢。"""
        if not tokens:
            return True
        haystack = (title + " " + url).casefold().replace("-", " ")
        return any(token in haystack for token in tokens)

    def add(title, url, strict=False, image=""):
        url = urljoin(base + "/", url)
        url = url.split("#", 1)[0]
        parts = urlsplit(url)
        site = p._site(parts.hostname or "")
        if (url in seen or not title or parts.scheme not in {"http", "https"}
                or site not in allowed_sites or not parts.path.strip("/")):
            return
        if strict and not relevant(title, url):
            return
        seen.add(url)
        found.append(p.result(title, url, "comic", image=image))

    def collect(html, strict=True):
        # 旧规则保留：少数站的作品地址带多级路径，只有 WORK_PATTERN 能抓到。
        for match in WORK_PATTERN.finditer(html):
            title = text_of(match.group(2))
            add(title, match.group(1), strict=strict,
                image=image_near(html, match.start(), match.end(), base,
                                 title, match.group(1)))
        # 3.10：搜索结果中的相对地址/非标准绝对路径（/manga/slug、/title/slug）。
        for match in ANCHOR_PATTERN.finditer(html):
            href = html_module.unescape(match.group(2)).strip()
            if not href or href.startswith(("#", "javascript:", "mailto:")):
                continue
            absolute = urljoin(base + "/", href)
            path = urlsplit(absolute).path
            if re.match(r"/m[1-9]\d*/$", path):
                continue
            if path.endswith(".html"):
                continue
            if not (WORK_LOC.search(path) or WORK_HINT.search(path) or BXWORK_PATH.search(path)
                    or MANGABZ_WORK.search(path) or BIGU_WORK.search(path)):
                continue
            if EPISODE_HINT.search(path):
                continue
            title = text_of(match.group(3))
            add(title, absolute, strict=strict,
                image=image_near(html, match.start(), match.end(), base, title, absolute))

    def form_search():
        """4.2.5：不少中文站搜索框是 `<form action="/search.html" method="post"><input name="s">`，
        只打 `/?s=` 永远是空壳/最新列表。这里读主页真实表单动作，GET/POST 都试。"""
        try:
            home_html = fetch_html(base + "/", base, timeout, retry=False,
                                   failover=False)
        except Exception as exc:  # noqa: BLE001
            _remember(base, exc)
            return
        for form in re.findall(r"<form\b[\s\S]*?</form>", home_html, re.I)[:4]:
            act = re.search(r'action\s*=\s*["\']([^"\']*)', form, re.I)
            met = re.search(r'method\s*=\s*["\']([^"\']*)', form, re.I)
            names = [name for name in re.findall(
                r'<input\b[^>]*\bname\s*=\s*["\']([^"\']+)', form, re.I)
                if name.casefold() not in {"submit", "button", "searchsubmit"}]
            if not names:
                continue
            name = next((n for n in names if n.casefold() in
                         {"s", "q", "wd", "key", "keyword", "searchkey", "searchword"}),
                        names[0])
            action = (act.group(1) if act else "").strip() or (base + "/")
            if action.startswith(("#", "javascript:")) or "login" in action.casefold():
                continue
            action_url = urljoin(base + "/", action)
            parts = urlsplit(action_url)
            if (parts.scheme not in {"http", "https"}
                    or parts.hostname in {"", None}
                    or p._site(parts.hostname) not in allowed_sites):
                continue
            method = (met.group(1) if met else "GET").upper()
            try:
                if method == "POST":
                    resp = p.fetch(action_url, data={name: query}, timeout=timeout,
                                   max_bytes=2_000_000, referer=base + "/",
                                   redirects=True, allow_cross_site=True)
                    ctype = ""
                    try:
                        ctype = str(resp.headers.get("Content-Type") or "")
                    except Exception:  # noqa: BLE001
                        pass
                    page = _decode_html(resp.content, ctype)
                else:
                    page = fetch_html(f"{action_url}?{name}={quote(query)}", base,
                                      timeout, retry=False, failover=False)
            except Exception as exc:  # noqa: BLE001
                _remember(base, exc)
                continue
            remember_site(action_url)
            collect(page)
            if found:
                return

    if fast:
        # 候选源只用一次站内搜索，不再连着打 admin-ajax/wp-json；
        # 单站超时压到 4 秒，保证 1000 级来源表不会把整轮搜索拖到几分钟。
        try:
            html = fetch_html(target or f"{base}/?s={quote(query)}", base, timeout, retry=False, failover=False)
            remember_site(target or f"{base}/?s={quote(query)}")
            collect(html)
        except Exception as exc:  # noqa: BLE001
            _remember(base, exc)
        if not found:
            # 3.9.31：?s= 是空壳也还有 wp-json 这条路。以前候选源（fast）只打一次
            # ?s=，于是 200 多个活站被记成「站内搜索没有匹配作品」。
            for title, url in rest_search(query, base, timeout):
                add(title, url, strict=True)
        if not found:
            form_search()
        if not found:
            found.extend(row for row in cached_index_search(query, base)
                         if relevant(row["title"], row["url"]))
        return found[:8]

    if target:
        try:
            html = fetch_html(target, base, timeout)
            remember_site(target)
            collect(html)
        except Exception as exc:  # noqa: BLE001
            _remember(base, exc)
        if found:
            return found[:8]

    # 3.9.31：wp-json 比 admin-ajax 便宜也更免疫主题改版，先试它
    for title, url in rest_search(query, base, timeout):
        add(title, url, strict=True)

    try:
        # Madara 主题的搜索框走 admin-ajax，比 ?s= 准得多（?s= 常被主题改坏成"最新作品"）
        resp = p.fetch(f"{base}/wp-admin/admin-ajax.php",
                       data={"action": "wp-manga-search-manga", "title": query},
                       timeout=timeout, max_bytes=600_000, referer=base + "/")
        rows = json.loads(resp.content.decode("utf-8", "replace"))
        for row in (rows.get("data") or []) if isinstance(rows, dict) else []:
            if isinstance(row, dict) and row.get("url"):
                add(text_of(row.get("title") or row.get("label") or ""), row["url"])
    except Exception as exc:  # noqa: BLE001
        _remember(base, exc)
    if not found:
        try:
            search_page = f"{base}/?s={quote(query)}"
            html = fetch_html(search_page, base, timeout)
            remember_site(search_page)
            collect(html)
        except Exception as exc:  # noqa: BLE001
            _remember(base, exc)
    if not found:
        form_search()
    if not found and not fast:
        found = [row for row in index_search(query, base) if relevant(row["title"], row["url"])]
    return found[:8]


MADARA_ID = re.compile(
    r'(?:manga_id|post_id|data-post-id|data-manga-id|manga-id|data-id)["\'\s:=]+(\d+)', re.I)
NUMERIC_TAIL = re.compile(r'/(\d{1,8})(?:\.s?html?)?/?$')
# 这些链接文字是导航/工具入口，不是章节（"开始阅读""查看目录""最新章节"）。
ROW_JUNK = re.compile(r"^(?:开始阅读|繼續閱讀|继续阅读|查看目录|查看目錄|最新章节|最新章節|"
                      r"章节目录|章節目錄|目录|目錄|返回|上一页|下一页|加入书架|投票|推荐)$")
# 3.9.30：中文小说站的章节链接常常既没有 chapter 字样，也不是纯数字尾
# （/xiaoshuo/1686/36354119/、/Shtml23361.html），只能靠「第X章」这类链接文字认。
CHAPTER_LABEL = re.compile(
    r"(?:第\s*[0-9零〇一二三四五六七八九十百千万两]+\s*[章回节節话話]"
    r"|序章|楔子|番外|尾声|尾聲|终章|終章|后记|後記)",
    re.I,
)
NOVEL_NAV = re.compile(r"首页|排行|推荐|登录|注册|书架|目录|目錄|投票|章节列表|手机阅读|字体|上一章|下一章")
NOVEL_BLOCK = re.compile(
    r'<div[^>]+(?:id|class)=["\'](?:content|chaptercontent|booktext|htmlContent|read-content|'
    r'neirong|txt|text|yd_text2?|showtxt|article)[^"\']*["\'][^>]*>(.*?)</div>',
    re.I | re.S)


def _ajax_chapters_html(work_url, home, html):
    """3.9.27：章节列表由主题用 AJAX 拉的站，静态 HTML 里一个章节链接都没有。

    两套最常见的接口：
    - MangaThemesia / 新主题：POST `<作品页>/ajax/chapters/`
    - Madara：POST `/wp-admin/admin-ajax.php` action=manga_get_chapters&manga=<作品 ID>
    只认返回体里能解析出章节链接的结果，其余一律当作拿不到。
    """
    base = f"{urlsplit(work_url).scheme}://{urlsplit(work_url).netloc}"
    for suffix in ("/ajax/chapters/", "/ajax/chapters"):
        try:
            response = p.fetch(work_url.rstrip("/") + suffix, payload={}, timeout=(6, 15),
                               max_bytes=2_000_000, referer=work_url)
            text = response.content.decode("utf-8", "replace")
            if CHAPTER_PATTERN.search(text):
                return text
        except Exception:  # noqa: BLE001
            continue
    match = MADARA_ID.search(html)
    if not match:
        return ""
    try:
        response = p.fetch(f"{base}/wp-admin/admin-ajax.php",
                           data={"action": "manga_get_chapters", "manga": match.group(1)},
                           timeout=(6, 15), max_bytes=2_000_000, referer=work_url)
        text = response.content.decode("utf-8", "replace")
        if CHAPTER_PATTERN.search(text):
            return text
    except Exception:  # noqa: BLE001
        pass
    return ""


def directory(work_url, home=""):
    html = fetch_html(work_url, home)
    # 作品页可能被 302 到镜像域，按真实落地地址判断同站与 slug。
    landed = LAST_FETCH_URL.get(_site_key(work_url)) or work_url
    work_url = landed if landed.startswith(("http://", "https://")) else work_url
    work_host = urlsplit(work_url).netloc.lower()
    slug = urlsplit(work_url).path.rstrip("/").rsplit("/", 1)[-1]
    slug_key = re.sub(r"(?:_|-)\d+$", "", slug).lower()
    slug_key = re.sub(r"\.s?html?$", "", slug_key)
    # alpha.3：部分书号形如 /19_19078/all.html、/132_132467/，去掉尾号后只剩前导短号，
    # 章节链按书内号 19078 归位；把完整 slug、路径内所有 4 位以上数字号一并纳入作用域。
    _scope = {slug_key, slug.lower()}
    for _tok in re.findall(r"\d{4,}", urlsplit(work_url).path):
        _scope.add(_tok)
    scope_keys = {k for k in _scope if len(k) >= 2}

    def collect(source_html):
        rows, seen = [], set()
        for match in CHAPTER_PATTERN.finditer(source_html):
            url = urljoin(work_url, match.group(1))
            parts = urlsplit(url)
            # 3.9.30：国内小说站大量只有 http（kenshuzw.la、yetianlian…），
            # 以前只放行 https，整批站点的章节链接被判成无效，目录永远是空的。
            if (url in seen or parts.scheme not in {"http", "https"}
                    or parts.netloc.lower() != work_host
                    or parts.fragment or not parts.path.strip("/")):
                continue
            seen.add(url)
            label = text_of(match.group(2)) or url.rsplit("/", 1)[-1]
            if ROW_JUNK.search(label.strip()):
                continue
            rows.append({"title": label, "url": url})
        return rows

    def real_chapter(url):
        parts = urlsplit(url)
        if parts.scheme not in {"http", "https"} or parts.netloc.lower() != work_host:
            return False
        if url.rstrip("/") == work_url.rstrip("/") or not parts.path.strip("/"):
            return False
        path = parts.path.lower()
        if not any(k in path for k in scope_keys):
            return False
        if not is_chapter(url):
            return False
        # 区间/索引页（/chapternum/17435/0_100.html、all.html、list 目录）不是章节，
        # 需要再跟进一层才是真正的章节链接。
        if re.search(r"/chapternum/|/all\.html$|/list/\d", path):
            return False
        tail = path.rstrip("/").rsplit("/", 1)[-1]
        # 作品页/榜单/角色页尾段就是书号本身；章节 ID 应与书号不同，据此剔除。
        for tok in scope_keys:
            if re.fullmatch(rf"{re.escape(tok)}(?:\.s?html?)?", tail):
                return False
        return True

    def _real_count(rows):
        return sum(1 for r in rows if real_chapter(r["url"]))

    chapters = collect(html)
    if not chapters:
        # 主题用 AJAX 拉章节：静态页里没有，换接口再取一次
        extra = _ajax_chapters_html(work_url, home, html)
        if extra:
            chapters = collect(extra)
    if not chapters and slug_key and len(slug_key) > 2:
        # 有些站章节就是 /作品slug/12/ 这种数字尾，没有 chapter 字样
        rows, seen = [], set()
        for match in re.finditer(r'<a[^>]+href="([^"#]+)"[^>]*>(.*?)</a>', html, re.I | re.S):
            url = urljoin(work_url, match.group(1))
            parts = urlsplit(url)
            if (url in seen or parts.scheme not in {"http", "https"}
                    or parts.netloc.lower() != work_host
                    or not NUMERIC_TAIL.search(parts.path)):
                continue
            if slug_key not in parts.path.lower():
                continue
            if url.rstrip("/") == work_url.rstrip("/"):
                continue
            label = text_of(match.group(2)) or url.rsplit("/", 1)[-1]
            if ROW_JUNK.search(label.strip()):
                continue
            seen.add(url)
            rows.append({"title": label, "url": url})
        if len(rows) >= 2:
            chapters = rows
    if _real_count(chapters) < 2 and scope_keys:
        # alpha.3 补：两段式 /wapbook/<bookId>_<chapterId>.html、/<slug>/<章节ID>.html 这类
        # 目录链，前面 NUMERIC_TAIL / 分隔符话号规则都认不出；用 real_chapter 做成员判定，
        # 按书 ID 作用域限定并剔除作品页/榜单/角色页，避免把同站推荐位当章节。
        rows, seen = [], set()
        for match in re.finditer(r'<a[^>]+href=["\']([^"\'#]+)["\'][^>]*>(.*?)</a>', html, re.I | re.S):
            url = urljoin(work_url, match.group(1))
            if url in seen or not real_chapter(url):
                continue
            label = text_of(match.group(2)) or url.rsplit("/", 1)[-1]
            if ROW_JUNK.search(label.strip()):
                continue
            seen.add(url)
            rows.append({"title": label, "url": url})
        if len(rows) >= 2:
            chapters = rows  # 用真实章节链替换掉收集阶段混入的榜单/角色页行
    if not chapters and slug_key and len(slug_key) > 2:
        # 4.2.2：大量 WordPress/Madara 系的章节是 /manga/<slug>/bolum-1198/、
        # /manga/<slug>/ตอนที่-1203/ 这类「分隔符 + 话号」尾段，
        # 既没有 chapter 字样，NUMERIC_TAIL 也要求数字前必须是斜杠，两套规则都漏。
        rows, seen = [], set()
        work_path = urlsplit(work_url).path.rstrip("/").lower()
        for match in re.finditer(r'<a[^>]+href="([^"#]+)"[^>]*>(.*?)</a>', html, re.I | re.S):
            url = urljoin(work_url, match.group(1))
            parts = urlsplit(url)
            path = parts.path.rstrip("/").lower()
            if (url in seen or parts.scheme not in {"http", "https"}
                    or parts.netloc.lower() != work_host or not path):
                continue
            if not (path == work_path or path.startswith(work_path + "/")):
                continue
            if path.count("/") <= work_path.count("/"):
                continue
            tail = path.rsplit("/", 1)[-1]
            if not re.search(r"(?:[-_])(\d{1,8})(?:\.s?html?)?$", tail):
                continue
            label = text_of(match.group(2)) or tail
            if not label or len(label) > 80 or ROW_JUNK.search(label.strip()):
                continue
            seen.add(url)
            rows.append({"title": label, "url": url})
        if len(rows) >= 2:
            chapters = rows
    if not chapters:
        # 兜底：只靠链接文字认「第X章 / 序章 / 番外」。国内小说站的目录链接
        # 常常是 /xiaoshuo/1686/36354119/ 这种纯 ID 路径，前两条规则都认不出。
        rows, seen = [], set()
        for match in re.finditer(r'<a[^>]+href="([^"#]+)"[^>]*>(.*?)</a>', html, re.I | re.S):
            label = text_of(match.group(2))
            if not label or len(label) > 60 or not CHAPTER_LABEL.search(label):
                continue
            url = urljoin(work_url, match.group(1))
            parts = urlsplit(url)
            if (url in seen or parts.scheme not in {"http", "https"}
                    or parts.netloc.lower() != work_host
                    or parts.path.rstrip("/") in {"", "/"}):
                continue
            seen.add(url)
            rows.append({"title": label, "url": url})
        if len(rows) >= 2:
            chapters = rows
    _like_now = _real_count(chapters)
    if not chapters or _like_now < 2:
        # 最后一层：作品页只是简介页，章节在「目录/全部章节」这类入口页上。
        # alpha.3：作品页偶尔先被推荐/榜单链凑出几条非章节行，若章节像不足 2 条，
        # 仍然跟进真实目录入口，避免把榜单/角色页当成章节目录。
        # 只跟进一个紧邻的同站入口，避免被导航链带跑。
        entry = ""
        ENTRY_LABEL = re.compile(r"目录|目錄|章节列表|章節列表|全部章节|全部章節|chapter\s*list|全文阅读|全文閱讀|开始阅读|開始閱讀|立即阅读|点击阅读|进入阅读|查看目录|查看更多章节|章节目录", re.I)
        ENTRY_HREF = re.compile(r"/(?:du|list|xs-\d+|chapternum|wapbook)/|all\.html$", re.I)
        for match in re.finditer(r'<a[^>]+href=["\']([^"\'#]+)["\'][^>]*>(.*?)</a>', html, re.I | re.S):
            label = text_of(match.group(2))
            url = urljoin(work_url, match.group(1))
            parts = urlsplit(url)
            if parts.scheme not in {"http", "https"} or parts.netloc.lower() != work_host:
                continue
            if ENTRY_LABEL.search(label) or ENTRY_HREF.search(parts.path):
                entry = url
                break
        if entry:
            try:
                entry_html = fetch_html(entry, home)
                landed_entry = LAST_FETCH_URL.get(_site_key(entry)) or entry
                entry_host = urlsplit(landed_entry).netloc.lower()
                rows, seen = [], set()
                for match in re.finditer(r'<a[^>]+href=["\']([^"\'#]+)["\'][^>]*>(.*?)</a>', entry_html, re.I | re.S):
                    label = text_of(match.group(2))
                    url = urljoin(landed_entry, match.group(1))
                    parts = urlsplit(url)
                    if (url in seen or parts.scheme not in {"http", "https"}
                            or parts.netloc.lower() != entry_host or not parts.path.strip("/")):
                        continue
                    path = parts.path.lower()
                    tail = path.rstrip("/").rsplit("/", 1)[-1]
                    tail_is_bookid = any(
                        re.fullmatch(rf"{re.escape(tok)}(?:\.s?html?)?", tail) for tok in scope_keys)
                    in_scope = any(k in path for k in scope_keys)
                    is_real = in_scope and is_chapter(url) and not tail_is_bookid
                    if not is_real and not (label and len(label) <= 60 and CHAPTER_LABEL.search(label)):
                        continue
                    if not label or len(label) > 60:
                        label = url.rsplit("/", 1)[-1]
                    seen.add(url)
                    rows.append({"title": label, "url": url})
                if len(rows) >= 2:
                    chapters = rows
            except Exception:  # noqa: BLE001
                pass
    # 收尾清洗：各收集阶段残留的榜单/角色/作品页行，按 real_chapter 统一剔除；
    # 清洗后仍有 ≥2 条就用干净清单，否则保留原清单继续走排序/报错。
    _clean = [r for r in chapters if real_chapter(r["url"])]
    if len(_clean) >= 2:
        chapters = _clean
    if slug_key and len(slug_key) > 2:
        # alpha.3：baozi/纵横系章节常是 /<bookId>/<chapterId>.html、/<bookId>_<chapterId>.html，
        # 作品 slug 去掉 .html 后应按「书 ID 前缀」匹配，而不是要求 slug 整串出现在章节 URL 里，
        # 否则 /auread/17435_1718902.html 这类链会被误判成别的作品而丢掉。
        key = re.sub(r"\.s?html?$", "", slug_key)
        owned = [row for row in chapters if key and (
            key in row["url"].lower()
            or re.search(rf"/{re.escape(key)}[_/]", row["url"].lower()))]
        if owned:
            chapters = owned
    if not chapters:
        raise p.SourceError("这个站点的目录页没有可识别的章节链接")
    # 原站排序不可靠（广告话、乱序），能取到话号时按话号从小到大给。
    # 话号优先从 URL 末段取（chapter-12.5 / chap-7 / episode-3），标题里的数字常混日期。
    def number_of(row):
        tail = urlsplit(row["url"]).path.rstrip("/").rsplit("/", 1)[-1]
        match = (re.search(r"(?:chapter|chap|ch|episode|ep)[-_.]?(\d+(?:\.\d+)?)", tail, re.I)
                 or re.search(r"(\d+(?:\.\d+)?)$", tail)
                 or re.search(r"(\d+(?:\.\d+)?)", row["title"]))
        return float(match.group(1)) if match else None

    numbered = []
    for index, row in enumerate(chapters):
        num = number_of(row)
        if num is not None:
            numbered.append((num, index, row))
    if len(numbered) >= max(3, int(len(chapters) * 0.7)):
        numbers = sorted(num for num, _, _ in numbered)
        typical = numbers[len(numbers) // 2]
        if typical and typical < 2000:
            # 侧栏会把"章节 ID"当成话号链进来（如 chapter-404758.5），按量级剔除
            cleaned = [row for row in numbered if row[0] < typical * 20]
            if cleaned:
                numbered = cleaned
        best = {}
        for num, index, row in numbered:
            current = best.get(num)
            label = str(int(num)) if num == int(num) else str(num)
            # 同一话号出现多条时，取 URL 末段正好是该话号的那条（最干净）
            tail = urlsplit(row["url"]).path.rstrip("/").rsplit("/", 1)[-1]
            if current is None or re.fullmatch(rf"[a-z-]*[-_.]?{re.escape(label)}", tail, re.I):
                best[num] = row
        chapters = [best[num] for num in sorted(best)]
    else:
        chapters.reverse()
    return {"mode": "chapters", "title": "", "chapters": chapters, "series": work_url}


# alpha.6：正文里要剔除的导航/广告/版权/模板话术（整行匹配即丢，不在正文段落里做子串替换）。
# alpha.7：补英文译文站常见导航/版权/广告话术；只整行剔除，不打断长段落。
NOVEL_BOILERPLATE = re.compile(
    r"首页|排行|排行榜|推荐|登录|注册|书架|目录|目錄|投票|章节列表|手机阅读|字体|上一章|下一章|"
    r"上一回|下一回|上一话|下一话|返回目录|章节目录|浏览器阅读模式|章节内容缺失|点击下一页|"
    r"本章未完|请收藏|最新网址|最新章节|加入书签|免责声明|版权所有|版权归|声明|广告|推广|"
    r"扫码|二维码|关注公众号|书友群|QQ群|网站地图|本书仅供|学习交流|转载请保留|感谢您的阅读|"
    r"无弹窗|无广告|记住本站|最快更新|天才一秒记住|笔趣阁|笔趣閣|"
    r"previous chapter|next chapter|chapter list|back to chapter|return to chapter|"
    r"disclaimer|all rights reserved|thanks for reading|thank you for reading|"
    r"you are reading|bookmark this|recommend this chapter|advertisement|advertisements|"
    r"sponsor chapter|chapter navigation|source:|translated by|translation by|"
    r"上一章：|下一章：|本章未完，点击|最新网址：|记住本站：", re.I)

# 整行只剩标点/符号/空白的，属于模板残留，不算正文段落。
_PUNCT_ONLY = re.compile(r"^[\s\W_]+$", re.U)

# alpha.11：章首「第(1/3)页 / 第1/3页」分页标记行，不是正文。
_PAGE_MARK = re.compile(
    r"^\s*第\s*[\(（]?\s*\d+\s*/\s*\d+\s*[\)）]?\s*页\s*$")
# alpha.11：字号切换按钮常常只剩单字「大/中/小」。
_FONT_BUTTON = re.compile(r"^[大中小]$")
# alpha.11：章首工具按钮整行文案（整行相等才剔除，避免误伤含这些词的正文段落）。
_BUTTON_TERM = re.compile(
    r"^(?:换手|关灯|存书签|全屏阅读|换肤|夜间模式|收藏本书|页面浏览|章节跳转|返回书页|"
    r"手机版|电脑版|朗读本章|听书本章)\s*(?:-->|→)?$", re.I)

# alpha.9：部分中文镜像（如 mingzw/蚂蚁文学）把页面 <title> 塞进正文首部，
# 形如「第X章 标题_书名_站名」，用下划线拼段；这一行是面包屑标题，不是正文段落。
_CHAPTER_MARK = r"第\s*[0-9一二三四五六七八九十百千零两]+\s*[章回话节卷]"
_TITLE_BREADCRUMB = re.compile(
    r"^\s*(?:%s[^\n_]{0,28}|[^\n_]{0,28})(?:_[^\n_]{1,28}){1,3}\s*$" % _CHAPTER_MARK)
# alpha.11：另一类面包屑用书名号拼接，形如「第六十五章 嘱托-《书名》」。
_DASH_BREADCRUMB = re.compile(
    r"^\s*%s[^\n《》_-]{0,28}\s*[-—]\s*《[^》]{1,28}》\s*$" % _CHAPTER_MARK)
# 正文段落常以句号/问号/叹号/省略号/引号收尾；纯标题面包屑不带句读。
_PROSE_ENDING = re.compile(r"[。！？…」』“”\"!?…]$")


def _is_breadcrumb(line):
    """章节标题/书名面包屑行（无句读收尾）；长正文段落受 _PROSE_ENDING 保护不误伤。"""
    han = len(re.findall(r"[\u4e00-\u9fff]", line))
    if han > 60 or _PROSE_ENDING.search(line):
        return False
    return ("_" in line and _TITLE_BREADCRUMB.match(line)) or bool(_DASH_BREADCRUMB.match(line))


def _strip_title_breadcrumb(lines):
    """剔除正文首部的面包屑标题行；只剥头部连续的标题行，不动长段落。"""
    if not lines:
        return lines
    kept = list(lines)
    while kept and _is_breadcrumb(kept[0]):
        kept.pop(0)
    return kept


def _clean_novel_lines(text):
    lines = [re.sub(r"\s+", " ", line).strip() for line in (text or "").splitlines()]
    lines = [line for line in lines
             if line and not _PUNCT_ONLY.search(line)
             and not _PAGE_MARK.search(line) and not _FONT_BUTTON.search(line)
             and not _BUTTON_TERM.match(line)
             and not NOVEL_BOILERPLATE.search(line)]
    lines = _strip_title_breadcrumb(lines)
    return "\n".join(lines).strip()


def _decode_b64_blob(raw):
    """把一段 base64（可能 URL-safe、缺填充）解成明文；失败返回空串。"""
    raw = (raw or "").replace("-", "+").replace("_", "/")
    raw += "=" * (-len(raw) % 4)
    try:
        decoded = base64.b64decode(raw).decode("utf-8", "ignore")
    except Exception:
        return ""
    # 模板常见 decodeURIComponent(escape(atob(con)))，这里补一层 unquote 还原中文。
    return unquote(decoded)


def _script_base64_text(html):
    """部分小说模板（qsbs.bb / atob）把每段正文 base64 后写进 <script>；
    直接取可见文本只能拿到导航栏，之前整站因此被判成「没有正文图」。

    alpha.9：补一类「数组拼包」模板——正文被拆成一串短 base64 片段写进
    `new Array("…","…")`，JS 先拼接再 atob；单片段短于 24 字符会被旧规则漏掉。
    """
    chunks = []
    pattern = re.compile(
        r"(?:bb|atob|decode)\(\s*['\"]([A-Za-z0-9+/=_-]{24,})['\"]\s*\)", re.I)
    for match in pattern.finditer(html or ""):
        decoded = _decode_b64_blob(match.group(1))
        if not decoded or "<" not in decoded and len(re.findall(r"[\u4e00-\u9fff]", decoded)) < 8:
            continue
        cleaned = html_module.unescape(
            re.sub(r"(?s)<[^>]+>", "", re.sub(r"(?i)<br\s*/?>|</p\s*>|</div\s*>", "\n", decoded)))
        chunks.append(cleaned)
    # 数组拼包：把 new Array(...) 里所有引号片段拼回去再解码。
    array_pat = re.compile(r"new\s+Array\((.*?)\)", re.S)
    quoted_pat = re.compile(r"'([^']*)'|\"([^\"]*)\"")
    for arr in array_pat.finditer(html or ""):
        tokens = [q.group(1) or q.group(2) or "" for q in quoted_pat.finditer(arr.group(1))]
        tokens = [t for t in tokens if t]
        if len(tokens) < 2:
            continue
        decoded = _decode_b64_blob("".join(tokens))
        if len(re.findall(r"[\u4e00-\u9fff]", decoded)) < 8:
            continue
        cleaned = html_module.unescape(
            re.sub(r"(?s)<[^>]+>", "", re.sub(r"(?i)<br\s*/?>|</p\s*>|</div\s*>", "\n", decoded)))
        chunks.append(cleaned)
    if not chunks:
        return ""
    return _clean_novel_lines("\n".join(chunks))


def _tree_novel_text(html):
    """正则版 NOVEL_BLOCK 遇到嵌套 </div> 会提前截断正文；用 DOM 再兜一层。"""
    try:
        from lxml import etree, html as lxml_html
    except Exception:
        return ""
    try:
        tree = lxml_html.fromstring(html or "")
    except Exception:
        return ""
    best, best_han = "", 0
    for node in tree.xpath("//*[@id or @class]"):
        ident = ((node.get("id") or "") + " " + (node.get("class") or "")).lower()
        # alpha.3 补：中文小说模板另有 nr_body/nr_all/nr_nr/nr1/c_nr 这类正文容器，
        # 只认 content/chapter/read/text 会漏掉，导致章节页回落图片检测后无图报错。
        if not re.search(
                r"content|chapter|read|text|showtxt|article|txt|book|nr_body|nr_all|nr_nr|nr1|c_nr|"
                r"(?:^|\s)nr(?:\s|$)|(?:^|\s)box(?:\s|$)",
                ident):
            continue
        if len(node.xpath(".//a")) > 25:
            continue
        raw = etree.tostring(node, encoding="unicode", method="html")
        raw = re.sub(r"(?is)<script.*?</script>|<style.*?</style>", "", raw)
        raw = re.sub(r"(?i)<br\s*/?>|</p\s*>|</div\s*>|</h\d>", "\n", raw)
        text = _clean_novel_lines(html_module.unescape(re.sub(r"(?s)<[^>]+>", "", raw)))
        han = len(re.findall(r"[\u4e00-\u9fff]", text))
        if han > best_han:
            best, best_han = text, han
    return best if best_han >= 120 else ""


def _english_body(html_text: str) -> str:
    """英文译文站兜底：中文正文规则命中不到时，按通用阅读器挑英文成段正文，
    再走同一套整行清洗；词数不足 60 视为简介/导航，返回空串。"""
    try:
        import generic_reader  # 懒加载，避免模块导入循环
        from lxml import html as lxml_html
    except Exception:  # noqa: BLE001
        return ""
    try:
        tree = lxml_html.fromstring(html_text or "")
    except Exception:  # noqa: BLE001
        return ""
    body = generic_reader._text_body(tree) or generic_reader._novel_body(tree)
    cleaned = _clean_novel_lines(body)
    if len(re.findall(r"[A-Za-z]+", cleaned)) >= 60:
        return cleaned
    return ""


def novel_text(html):
    """从章节页里抠出中文/英文小说正文；不是小说页（漫画页）时返回空串。"""
    for match in NOVEL_BLOCK.finditer(html or ""):
        block = match.group(1)
        block = re.sub(r"(?i)<br\s*/?>", "\n", block)
        block = re.sub(r"(?i)</p\s*>", "\n", block)
        text = html_module.unescape(TAG.sub("", block))
        joined = _clean_novel_lines(text)
        if len(re.findall(r"[\u4e00-\u9fff]", joined)) >= 120:
            return joined
    scripted = _script_base64_text(html)
    if len(re.findall(r"[\u4e00-\u9fff]", scripted)) >= 120:
        return scripted
    tree_text = _tree_novel_text(html)
    if tree_text:
        return tree_text
    return _english_body(html)


IMAGE_JUNK = re.compile(
    r"logo|avatar|banner|icon|sprite|(?:^|[/_.-])ads?[/_.-]|loading|spinner|placeholder|blank|spacer|"
    r"noimg|no-image|error\.|1x1|lazy\.(?:gif|png)|default[-_](?:img|image)|"
    # 中文小说站侧栏推荐位小封面 123456s.jpg / 站徽 /app/mm.png，不能算章节图页
    r"(?:^|/)\d{2,8}s\.(?:jpe?g|png|webp)$|/app/[^/]+\.(?:jpe?g|png|webp|gif)$", re.I)
AD_HOST = re.compile(
    r"(?:doubleclick\.net|googlesyndication\.com|adservice\.google\.com|"
    r"taboola\.com|outbrain\.com|popads\.net|propellerads\.com|adsterra\.com|"
    r"exoclick\.com|juicyads\.com|histats\.com|statcounter\.com|clarity\.ms|hotjar\.com)", re.I)


SUSPECT_HOST = re.compile(
    r"(?:googleusercontent\.com|blogspot\.com|wp\.com|gstatic\.com|googleapis\.com)", re.I)


def _page_number(url):
    stem = urlsplit(url).path.rsplit("/", 1)[-1]
    stem = re.sub(r"\.[a-z0-9]{2,5}$", "", stem, flags=re.I)
    match = None if re.search(r"\d+x\d+$", stem) else re.search(r"(?<!\d)(\d{2,4})$", stem)
    return int(match.group(1)) if match else None


def _trim_ads(pages):
    """3.9.32：一批图里如果大多来自同一个图床、少数来自广告域名，只留正统那批。"""
    still = [url for url in pages if not re.search(r"\.gif(?:$|[?#])", url, re.I)]
    if len(still) >= 3:
        pages = still
    numbered = [url for url in pages if _page_number(url) is not None]
    if len(numbered) >= 3 and len(numbered) < len(pages):
        pages = numbered
    real = [url for url in pages
            if not SUSPECT_HOST.search(urlsplit(url).hostname or "")]
    if len(real) >= 3:
        pages = real + [url for url in pages if url not in real]
    if len(pages) < 4:
        return pages
    groups = {}
    for url in pages:
        host = (urlsplit(url).hostname or "").lower()
        groups.setdefault(host, []).append(url)
    host, best = max(groups.items(), key=lambda pair: len(pair[1]))
    if len(best) * 2 < len(pages):
        return pages
    return [url for url in pages
            if (urlsplit(url).hostname or "").lower() == host] or pages


def read(chapter_url, home=""):
    html = fetch_html(chapter_url, home)
    # 3.9.30：中文小说站的章节页里常混着二维码、图标、广告图，图页规则会把
    # 它们当成漫画页，正文小说就被判成"原站返回的不是图片"。
    # 判据：图页很少（<=2 张，通常就是站徽/二维码）且正文够长 → 按小说返回。
    text = novel_text(html)
    pages, seen = [], set()
    for match in IMAGE_PATTERN.finditer(html):
        raw = match.group(1).strip()
        # data:/blob: 内联图不是章节页；相对协议地址按章节页兜底。
        if raw.startswith(("data:", "blob:")):
            continue
        url = raw if raw.startswith(("http://", "https://")) else urljoin(chapter_url, raw)
        # 3.9.31：懒加载站的第一张常常是 loading.gif / placeholder.png，
        # 以前被当成"第一页"，取回来不是图片，整站被判成"原站返回的不是图片"。
        if IMAGE_JUNK.search(url):
            continue
        if AD_HOST.search(urlsplit(url).hostname or ""):
            continue
        if url in seen:
            continue
        seen.add(url)
        pages.append(url)
    # Next.js / SvelteKit 站点常把图页放进 JSON，HTML 里只有转义的 URL；
    # 例如 Schale Scans 是 .../pages/<id>/.../001.webp。补一层无扩展名锚点的兜底。
    if not pages:
        cleaned = html.replace("\\/", "/").replace("&quot;", '"')
        for match in re.finditer(
                r'https?://[^"\'<>\\ ]+/(?:pages|page|chapters|comics|uploads)/[^"\'<>\\ ]+'
                r'\.(?:jpe?g|png|webp|gif|avif)[^"\'<>\\ ]*', cleaned, re.I):
            url = match.group(0)
            if re.search(r"logo|avatar|banner|icon|sprite|(?:^|[/_.-])ads?[/_.-]|cover", url, re.I):
                continue
            if url not in seen:
                seen.add(url)
                pages.append(url)
    # alpha.9：乱码/占位正文（解码失败的二进制、导航话术）既达不到中文 120 字，
    # 也达不到英文 60 词，不能当作文字作品交回，避免假阳性进入可读账本。
    text_han = len(re.findall(r"[\u4e00-\u9fff]", text))
    text_words = len(re.findall(r"[A-Za-z]+", text))
    readable_text = len(text) >= 120 and (text_han >= 120 or text_words >= 60)
    if readable_text and len(pages) <= 2:
        return {"mode": "text", "title": "", "text": text, "series": ""}
    if not pages:
        raise p.SourceError("这个站点的章节页没有可识别的正文图")
    return {"mode": "image", "title": "", "pages": _trim_ads(pages), "series": ""}


def home_works(home="", limit=6):
    """首页上任意作品链接：用于"站点能不能内读"的可用性验证，不依赖具体题名。"""
    base = (home or "").rstrip("/")
    if not base:
        return []
    host = urlsplit(base).netloc.lower()
    html = fetch_html(base, base)
    found, seen = [], set()
    for match in WORK_PATTERN.finditer(html):
        url = urljoin(base + "/", match.group(1))
        parts = urlsplit(url)
        if (url in seen or parts.netloc.lower() != host or parts.scheme != "https"
                or parts.fragment or not parts.path.strip("/")):
            continue
        seen.add(url)
        found.append({"title": text_of(match.group(2))[:80] or url.rsplit("/", 1)[-1], "url": url})
        if len(found) >= limit:
            break
    return found


def is_chapter(url):
    path = urlsplit(url).path
    if CHAPTER_HINT.search(path) and not WORK_HINT.search(
            path.rsplit("/", 2)[-2] if path.count("/") > 1 else path):
        return True
    # 4.2.2：/manga/<slug>/bolum-1198/、/manga/<slug>/ตอนที่-1203/ 这类
    # 「作品路径 + 分隔符话号」的末尾段，同样是章节页而不是作品页。
    segments = [seg for seg in path.split("/") if seg]
    if len(segments) >= 3 and WORK_HINT.search(path):
        tail = segments[-1]
        if re.search(r"(?:[-_])\d{1,8}(?:\.s?html?)?$", tail) or re.fullmatch(r"\d{1,8}", tail):
            return True
    # alpha.3：中文小说站的章节常是 /<分类>/<bookId>/<chapterId>.html、/<slug>/<id>/ 这类
    # 纯数字尾，前面的规则（要求 chapter 字样或 manga/book 路径）会漏掉；要求路径至少三段，
    # 避免把 /<bookId>/ 这类作品页尾段误判成章节；尾段纯数字/数字.html 即判章节。
    if len(segments) >= 3 and re.fullmatch(r"\d{1,10}(?:\.s?html?)?", segments[-1]):
        return True
    # alpha.3 补：/wapbook/<bookId>_<chapterId>.html 这类两段式「书ID_章节ID」尾段，
    # 前面的规则既没有 chapter 字样、段数也不够，容易漏判；尾段为 数字_数字(.html) 即章节。
    if len(segments) == 2 and re.fullmatch(r"\d{1,10}_\d{1,10}(?:\.s?html?)?", segments[-1]):
        return True
    # alpha.3 补：/<slug>/<8~10 位章节ID>.html 这类两段式纯数字尾（纵横/笔趣镜像常见），
    # 首段为非数字 slug、尾段为 6~10 位数字即章节；短数字/数字ID 段留给作品页，避免误判。
    if len(segments) == 2 and not re.fullmatch(r"\d+", segments[0]) and re.fullmatch(
            r"\d{6,10}(?:\.s?html?)?", segments[-1]):
        return True
    # alpha.3 补：/<分类书号如132_132467>/<章节ID>.html，首段可含下划线/字母，
    # 尾段纯数字 5~10 位即章节；首段若是纯数字（分类/书号）则仍属作品页，不判章节。
    if len(segments) == 2 and not re.fullmatch(r"\d+", segments[0]) and re.fullmatch(
            r"\d{5,10}(?:\.s?html?)?", segments[-1]):
        return True
    # alpha.8：/mzwread/4379_1730838.html 这类「read 段 + 书号_章节号」两段式。
    if len(segments) == 2 and re.search(r"read$", segments[0], re.I) and re.fullmatch(
            r"\d+_\d+(?:\.s?html?)?", segments[-1]):
        return True
    return False
