# -*- coding: utf-8 -*-
"""lxml.etree 的替身：只实现 providers.py / reading.py 用到的接口。"""
from __future__ import annotations

from ._node import Node
from ._parse import parse_html


class LxmlError(Exception):
    pass


class XMLSyntaxError(LxmlError):
    pass


class ParserError(LxmlError):
    pass


class XMLParser:
    def __init__(self, *args, **kwargs):
        self.encoding = kwargs.get("encoding") or "utf-8"
        self.recover = kwargs.get("recover", True)

    def __call__(self, *args, **kwargs):  # 兼容 parser(target) 调用
        return self


def fromstring(text, parser=None, base_url=None):
    if isinstance(text, bytes):
        for encoding in ((getattr(parser, "encoding", None) or "utf-8"), "utf-8", "gb18030", "latin-1"):
            try:
                text = text.decode(encoding)
                break
            except (UnicodeDecodeError, LookupError):
                continue
        else:
            text = text.decode("utf-8", "replace")
    if not (text or "").strip():
        raise XMLSyntaxError("空文档")
    return parse_html(text)


def tostring(node, encoding="unicode", **_kwargs):
    if isinstance(node, Node):
        return _render(node)
    if isinstance(node, str):
        return node.encode("utf-8") if encoding not in (None, "unicode") else node
    return ""


def _render(node):
    if not isinstance(node, Node):
        return str(node)
    attrs = "".join(f' {key}="{value}"' for key, value in node.attrib.items())
    inner = "".join(_render(child) if isinstance(child, Node) else str(child) for child in node.children)
    if node.tag in ("#document",):
        return inner
    return f"<{node.tag}{attrs}>{inner}</{node.tag}>"


class _Element:
    """给 isinstance 之类留个名字。"""
    pass


HTMLParser = XMLParser


def Element(tag, attrib=None, **extra):
    node = Node(tag, dict(attrib or {}, **extra))
    return node


def SubElement(parent, tag, attrib=None, **extra):
    node = Element(tag, attrib, **extra)
    parent.append(node)
    return node


def Comment(text=""):
    return f"<!--{text}-->"
