# -*- coding: utf-8 -*-
"""lxml.html 的替身。"""
from __future__ import annotations

from ._node import Node
from ._parse import parse_html
from .etree import HTMLParser, XMLParser

HTMLParser = HTMLParser
document_fromstring = parse_html


def fromstring(text, parser=None, base_url=None):
    if isinstance(text, bytes):
        for encoding in ("utf-8", "gb18030", "latin-1"):
            try:
                text = text.decode(encoding)
                break
            except UnicodeDecodeError:
                continue
        else:
            text = text.decode("utf-8", "replace")
    return parse_html(text or "")


def tostring(node, encoding="unicode", **_kwargs):
    from .etree import _render
    if isinstance(node, Node):
        return _render(node)
    return ""


def document_fromstring(text, parser=None, base_url=None):
    return fromstring(text, parser, base_url)


def Element(tag, attrib=None, **extra):
    return Node(tag, dict(attrib or {}, **extra))
