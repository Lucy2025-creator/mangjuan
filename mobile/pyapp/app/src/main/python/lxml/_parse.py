# -*- coding: utf-8 -*-
"""把 HTML 字节流建成 Node 树（够用即可，不追求完全符合 HTML5 解析规范）。"""
from __future__ import annotations

from html.parser import HTMLParser

from ._node import BLOCK, RAW_TEXT, VOID, Node


class _Builder(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = Node("#document")
        self.stack = [self.root]
        self.raw = None

    # ---- 内部 ----
    @property
    def current(self):
        return self.stack[-1]

    def _close_until(self, tag):
        for at in range(len(self.stack) - 1, 0, -1):
            if self.stack[at].tag == tag:
                del self.stack[at:]
                return True
        return False

    # ---- HTMLParser 回调 ----
    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if tag in BLOCK:
            # <p> 里再开块级元素时隐式闭合
            for node in reversed(self.stack[1:]):
                if node.tag == "p":
                    self._close_until("p")
                    break
                if node.tag in ("div", "section", "article", "body"):
                    break
        node = Node(tag, {k.lower(): (v if v is not None else "") for k, v in attrs}, self.current)
        self.current.children.append(node)
        if tag in VOID:
            return
        self.stack.append(node)
        if tag in RAW_TEXT:
            self.raw = tag

    def handle_startendtag(self, tag, attrs):
        tag = tag.lower()
        node = Node(tag, {k.lower(): (v if v is not None else "") for k, v in attrs}, self.current)
        self.current.children.append(node)

    def handle_endtag(self, tag):
        tag = tag.lower()
        if self.raw == tag:
            self.raw = None
        if tag in VOID:
            return
        self._close_until(tag)

    def handle_data(self, data):
        if not data:
            return
        self.current.children.append(data)


def parse_html(text):
    builder = _Builder()
    try:
        builder.feed(text or "")
        builder.close()
    except Exception:  # noqa: BLE001 - 畸形 HTML 尽力而为
        pass
    return builder.root
