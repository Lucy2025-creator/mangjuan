# -*- coding: utf-8 -*-
"""iReader 自定义规则书源适配器（规则驱动，Xpath + 有限字符串函数）。

支持字段规则（来自 iReader configs.json）：
- 单段 Xpath：`//div[@class="x"]/a/@href`
- 列表规则：`[Xpath, "substring-after(.,'字数：')" | "substring-before(.,'/')" | "@regex:/regex/"]`
- concat 拼接：`concat(.//a/text(), .//a/span)`
- 嵌套子规则：`_1` 子解析器（相对同一列表节点）

结果项协议统一为 dict：``{"title","url","author","image","kind"}``；
目录项：``{"title","url"}``；章节正文：``{"mode":"text","text":...}``。

不绕过登录/付费/验证码/CF；仅在登记 host 内解析，站外链接拒绝。
"""
from __future__ import annotations

import re
from urllib.parse import urljoin, urlsplit

import providers as p
from lxml import etree, html as lxml_html

TAG = re.compile(r"<[^>]+>")


def _tree(content: bytes | str, base: str):
    if isinstance(content, bytes):
        content = content.decode("utf-8", "replace")
    parser = etree.HTMLParser(remove_blank_text=False, recover=True)
    return lxml_html.fromstring(content, parser=parser)


def _xpath(node, expr: str) -> str:
    try:
        vals = node.xpath(expr)
    except etree.XPathError:
        return ""
    if isinstance(vals, list):
        return " ".join(str(v) for v in vals if v is not None).strip()
    return str(vals or "").strip()


def _apply_op(text: str, op: str) -> str:
    op = op.strip()
    m = re.match(r"substring-after\(\.,\s*['\"](.*?)['\"]\)", op)
    if m:
        return text.split(m.group(1), 1)[-1] if m.group(1) in text else ""
    m = re.match(r"substring-before\(\.,\s*['\"](.*?)['\"]\)", op)
    if m:
        return text.split(m.group(1), 1)[0] if m.group(1) in text else ""
    if op.startswith("@regex:"):
        pattern = op[len("@regex:"):].strip()
        mm = re.search(pattern, text)
        if not mm:
            return ""
        return mm.group(1) if mm.groups() else mm.group(0)
    return text


def _evaluate(node, spec) -> str:
    if spec is None:
        return ""
    if isinstance(spec, str):
        return _xpath(node, spec)
    if isinstance(spec, list):
        if not spec:
            return ""
        text = _xpath(node, spec[0])
        for op in spec[1:]:
            text = _apply_op(text, op)
        return text.strip()
    return ""


def _field(node, parser: dict, name: str, base: str) -> str:
    if name in parser:
        return _evaluate(node, parser[name])
    sub = parser.get("_1") or {}
    if name in sub:
        return _evaluate(node, sub[name])
    return ""


def _abs(base_url: str, href: str) -> str:
    href = (href or "").strip()
    if not href or href.startswith(("javascript:", "mailto:", "#")):
        return ""
    return urljoin(base_url + "/", href)


def _host_ok(base: str, url: str) -> bool:
    try:
        a, b = urlsplit(base).hostname or "", urlsplit(url).hostname or ""
        return p._site(a) == p._site(b)
    except ValueError:
        return False


def _search_results(tree, parser: dict, home: str) -> list[dict]:
    list_expr = parser.get("_list") or "//li"
    items = tree.xpath(list_expr)
    out, seen = [], set()
    for node in items:
        title = _field(node, parser, "bookName", home) or _field(node, parser, "title", home)
        href = (_field(node, parser, "dirURL", home) or _field(node, parser, "helpId", home)
                or _field(node, parser, "url", home))
        url = _abs(home, href)
        if not title or not url or url in seen:
            continue
        if not _host_ok(home, url):
            continue
        author = _field(node, parser, "author", home)
        image = _field(node, parser, "coverUrl", home)
        seen.add(url)
        out.append({"title": title[:120], "url": url, "author": author,
                    "image": _abs(home, image), "kind": "novel"})
    return out


def _build_url(url: str, params: dict, query: str) -> tuple[str, dict]:
    qp = {k: (v.replace("%@", query) if isinstance(v, str) else v) for k, v in params.items()}
    return url, qp


def search(query: str, home: str = "", rules: dict | None = None) -> list[dict]:
    rules = rules or {}
    sb = rules.get("searchBook") or {}
    url = sb.get("url", "")
    home = (home or rules.get("homeUrl", "")).rstrip("/")
    if not url or not home:
        return []
    _, qp = _build_url(url, sb.get("params") or {}, query)
    method = "POST" if sb.get("forGetMethod") is False else "GET"
    try:
        if method == "POST":
            resp = p.fetch(url, data=qp, timeout=(5, 15), failover=True, max_bytes=2_500_000)
        else:
            resp = p.fetch(url, params=qp, timeout=(5, 15), failover=True, max_bytes=2_500_000)
    except Exception as exc:  # noqa: BLE001
        raise p.SourceError(f"irule 搜索失败: {type(exc).__name__} {exc} @ {url}") from exc
    tree = _tree(resp.content, home)
    return _search_results(tree, sb.get("parser") or {}, home)


def directory(work_url: str, home: str = "", rules: dict | None = None) -> list[dict]:
    rules = rules or {}
    home = (home or rules.get("homeUrl", "")).rstrip("/")
    sd = rules.get("sourceDetail") or {}
    parser = sd.get("parser") or {}
    sub = parser.get("_1") or {}
    list_expr = sub.get("_list") or "//dd//a"
    try:
        resp = p.fetch(work_url, timeout=(5, 15), failover=True, max_bytes=2_500_000)
    except Exception as exc:  # noqa: BLE001
        raise p.SourceError(f"irule 目录失败: {type(exc).__name__} {exc} @ {work_url}") from exc
    tree = _tree(resp.content, work_url)
    nodes = tree.xpath(list_expr)
    out, seen = [], set()
    for node in nodes:
        title = _evaluate(node, sub.get("title") or "./a/text()")
        href = _evaluate(node, sub.get("url") or "./a/@href")
        url = _abs(work_url, href)
        if not title or not url or url in seen or not _host_ok(work_url, url):
            continue
        seen.add(url)
        out.append({"title": title[:120], "url": url})
    return out


def read(chapter_url: str, home: str = "", rules: dict | None = None) -> dict:
    rules = rules or {}
    cd = rules.get("chapterDetail") or {}
    parser = cd.get("parser") or {}
    content_expr = parser.get("content") or "//div[@id='content']"
    try:
        resp = p.fetch(chapter_url, timeout=(5, 15), failover=True, max_bytes=2_500_000)
    except Exception as exc:  # noqa: BLE001
        raise p.SourceError(f"irule 章节失败: {type(exc).__name__} {exc} @ {chapter_url}") from exc
    tree = _tree(resp.content, chapter_url)
    blocks = tree.xpath(content_expr)
    parts = []
    for node in blocks:
        txt = " ".join(node.xpath(".//text()"))
        if txt.strip():
            parts.append(txt.strip())
    text = "\n".join(parts)
    han = len(re.findall(r"[\u4e00-\u9fff]", text))
    words = len(re.findall(r"[A-Za-z]+", text))
    if len(text) >= 120 and (han >= 120 or words >= 60):
        return {"mode": "text", "title": "", "text": text, "series": ""}
    raise p.SourceError("irule 章节页没有可识别的正文")
