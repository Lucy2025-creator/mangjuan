# -*- coding: utf-8 -*-
"""Legado 书源的最小可用适配：只做「GET 搜索页 → 结果链接」这一层。

不复制 Legado 的整套规则引擎，也不假装支持详情/目录/正文规则：
搜索能命中就接入，点进作品后仍按原站网页阅读。
"""
from __future__ import annotations

import html
import re
from urllib.parse import quote, unquote, urljoin, urlsplit

import requests

import providers as p

TAG = re.compile(r"<[^>]+>")
ANCHOR = re.compile(r'<a([^>]*?)href=["\']([^"\']+)["\'][^>]*>(.*?)</a>', re.I | re.S)
CHAPTER = re.compile(r"/(?:chapter|chap|read|episode|mzwread)(?:[-_/]\d|/)", re.I)
IMG_ALT = re.compile(r"<img[^>]*\balt=[\"']([^\"']+)[\"']", re.I)
ANCHOR_TITLE = re.compile(r"\btitle=[\"']([^\"']+)[\"']", re.I)
GENERIC = re.compile(r"^(搜索|搜尋|search|结果|結果|首页|首頁|登录|登錄|注册|註冊|目录|目錄|全部|上一页|下一页|尾页|prev|next|relevance|latest|a-z|popular|new|top|completed|ongoing|sign\s*in|sign\s*up|log\s*in|register|series|search\s*results|查看详细|查看详情|详情|书架|收藏)$", re.I)
SEARCH_PATH = re.compile(r"(?:search|/s\.php|/so/|/tag/|keyword=|mzwlist|/list/|/mzwlist/)", re.I)


def _split_options(search_url):
    """3.10：拆出 Legado 的 `url,{method:'POST', body:'…'}` 形式。"""
    raw = str(search_url or "").strip().strip("'\"")
    match = re.match(r"^(.*?),(?=\s*\{)", raw, re.S)
    if match:
        return match.group(1).strip().strip("'\""), raw[match.end():]
    return raw, ""


def _option(options, name):
    match = re.search(r"['\"]?%s['\"]?\s*:\s*(['\"])(.*?)\1" % re.escape(name),
                      options or "", re.S)
    return match.group(2) if match else ""


def _text(value):
    return re.sub(r"\s+", " ", html.unescape(TAG.sub(" ", value or ""))).strip()


def search(query, home="", search_url="", charset="utf-8"):
    home = (home or "").rstrip("/")
    url_part, options = _split_options(search_url)
    url_part = (url_part or "").replace("{{key}}", "{query}").replace("{key}", "{query}")
    url_part = url_part.replace("{{query}}", "{query}").replace("{{page}}", "1").replace("{page}", "1")
    method = (_option(options, "method") or "GET").upper()
    body = (_option(options, "body") or "").replace("{{key}}", "{query}") \
        .replace("{key}", "{query}").replace("{{query}}", "{query}")
    option_charset = _option(options, "charset")
    if option_charset:
        charset = option_charset
    if not home or not url_part or method not in {"GET", "POST"}:
        return []
    if "{query}" not in url_part and "{query}" not in body:
        return []
    encoded = quote(query)
    target = urljoin(home + "/", url_part.replace("{query}", encoded))
    if method == "POST" and not body:
        return []
    if method == "POST" and body:
        # Legado 的 body 常是 urlencoded 表单；按书源 charset 编码查询词。
        codec = "gb18030" if (charset or "").lower() in {"gb2312", "gbk"} else (charset or "utf-8")
        try:
            body = body.replace("{query}", quote(query, encoding=codec, errors="replace"))
            body = body.replace("{{key}}", quote(query, encoding=codec, errors="replace"))
            data = body.replace("{{page}}", "1").replace("{page}", "1").encode(codec, "replace")
        except LookupError:
            data = body.replace("{query}", encoded).encode("utf-8")
        content_type = "application/json" if body.lstrip().startswith("{") \
            else "application/x-www-form-urlencoded"
    else:
        data = None
        content_type = ""
    try:
        # 3.9.30：国内小说站大量换域名，搜索页会被 302 到镜像域
        # （yetianlian.com → xyetianlian.com、kenshuwx.com → kenshuzw.la）。
        # 以前把这种跳转当跨站拒绝，整批站全报“来源跳转到了其他站点”不可用。
        # 搜索结果只用于取链接，允许跟随，随后按跳转后的域名过滤站内链接。
        headers = {"Referer": home + "/"}
        if content_type:
            headers["Content-Type"] = content_type
        request_kwargs = {"timeout": (3, 8), "max_bytes": 2_500_000, "referer": home + "/",
                          "redirects": True, "failover": False, "allow_cross_site": True,
                          "extra_headers": headers}
        if method == "POST":
            request_kwargs["data"] = data
        response = p.fetch(target, **request_kwargs)
        codec = "gb18030" if (charset or "").lower() in {"gb2312", "gbk"} else (charset or "utf-8")
        text = response.content.decode(codec, "replace")
    except Exception as exc:  # noqa: BLE001
        # 个别书源在公共出口上会被拦成 404；保留一次直连兜底，仍失败才算源不可用。
        try:
            fallback_headers = {"User-Agent": "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36",
                                "Referer": home + "/"}
            fallback_headers.update(headers)
            response = requests.request(method, target, timeout=(3, 8), verify=False,
                                        headers=fallback_headers, data=data)
            if response.status_code >= 400:
                raise p.SourceError(f"HTTP {response.status_code}")
            codec = "gb18030" if (charset or "").lower() in {"gb2312", "gbk"} else (charset or "utf-8")
            text = response.content.decode(codec, "replace")
        except Exception as fallback:
            raise p.SourceError(f"书源搜索失败: {type(exc).__name__} {exc} @ {target}") from fallback
    # 跳转后的真实站址才是“本站”，否则镜像域的搜索结果会被整批过滤掉。
    landed = str(getattr(response, "url", "") or target)
    base_url = landed if landed.startswith(("http://", "https://")) else target
    host = p._site(urlsplit(base_url).hostname)
    found, seen = [], set()
    for attrs, href, body in ANCHOR.findall(text):
        url = urljoin(base_url, html.unescape(href))
        # 结果标题可能只在 <a title="…"> 或封面 <img alt="…"> 里，正文文本为空也要兜住。
        title = _text(body)
        if not title:
            attr_title = ANCHOR_TITLE.search(attrs)
            title = attr_title.group(1) if attr_title else ""
        if not title:
            alt = IMG_ALT.search(body)
            title = alt.group(1) if alt else ""
        title = _text(title)
        if not title or len(title) > 120 or url in seen:
            continue
        if GENERIC.search(title) or re.match(r"^(搜索|搜尋)\s*[:：]", title):
            continue
        if p._site(urlsplit(url).hostname) != host or CHAPTER.search(urlsplit(url).path):
            continue
        if SEARCH_PATH.search(urlsplit(url).path + "?" + urlsplit(url).query):
            continue
        if query.casefold() not in title.casefold() and query.casefold() not in unquote(url).casefold():
            continue
        seen.add(url)
        thumb = re.search(r"<img[^>]+(?:data-original|data-src|src)=[\"']([^\"']+)[\"']", body, re.I)
        found.append(p.result(title[:100], url, "novel",
                              image=p.media_absolute(target, html.unescape(thumb[1])) if thumb else ""))
        if len(found) >= 6:
            break
    return found
