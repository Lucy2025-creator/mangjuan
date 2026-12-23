# -*- coding: utf-8 -*-
"""纯 Python 的 HTML 树：给 lxml 兼容层用。

只做 providers.py / reading.py / webcomics.py 需要的那部分：
建树、父子兄弟、文本、属性、按标签迭代。
"""
from __future__ import annotations

VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link",
        "meta", "param", "source", "track", "wbr"}
RAW_TEXT = {"script", "style"}
# 这些标签开始时会隐式闭合未关闭的 <p>
BLOCK = {"address", "article", "aside", "blockquote", "div", "dl", "fieldset", "figure",
         "footer", "form", "h1", "h2", "h3", "h4", "h5", "h6", "header", "hr", "main",
         "nav", "ol", "p", "pre", "section", "table", "ul"}


class Node:
    __slots__ = ("tag", "attrib", "children", "parent", "tail")

    def __init__(self, tag, attrib=None, parent=None):
        self.tag = tag
        self.attrib = dict(attrib or {})
        self.children = []
        self.parent = parent
        self.tail = ""

    # ---- 基本访问 ----
    @property
    def text(self):
        for child in self.children:
            if isinstance(child, str):
                return child
            return ""
        return ""

    @text.setter
    def text(self, value):
        for index, child in enumerate(self.children):
            if isinstance(child, str):
                self.children[index] = value or ""
                return
        self.children.insert(0, value or "")

    def get(self, key, default=None):
        return self.attrib.get(key, default)

    def set(self, key, value):
        self.attrib[key] = value

    def keys(self):
        return list(self.attrib)

    def items(self):
        return list(self.attrib.items())

    def getparent(self):
        return self.parent

    def getnext(self):
        if not self.parent:
            return None
        siblings = [c for c in self.parent.children if isinstance(c, Node)]
        try:
            at = siblings.index(self)
        except ValueError:
            return None
        return siblings[at + 1] if at + 1 < len(siblings) else None

    def getprevious(self):
        if not self.parent:
            return None
        siblings = [c for c in self.parent.children if isinstance(c, Node)]
        try:
            at = siblings.index(self)
        except ValueError:
            return None
        return siblings[at - 1] if at else None

    # ---- 文本 ----
    def itertext(self):
        for child in self.children:
            if isinstance(child, str):
                if child:
                    yield child
            else:
                yield from child.itertext()
                if child.tail:
                    yield child.tail

    def text_content(self):
        return "".join(self.itertext())

    # ---- 结构改动（lxml 同义方法） ----
    def drop_tree(self):
        if self.parent is not None:
            siblings = self.parent.children
            for index, child in enumerate(siblings):
                if child is self:
                    if self.tail:
                        siblings.insert(index, self.tail)
                    del siblings[index]
                    break
            self.parent = None

    def iterancestors(self):
        node = self.parent
        while node is not None:
            yield node
            node = node.parent

    # ---- 遍历 ----
    def __iter__(self):
        return (child for child in self.children if isinstance(child, Node))

    def __len__(self):
        return sum(1 for _ in self)

    def __getitem__(self, index):
        return [c for c in self.children if isinstance(c, Node)][index]

    def iter(self, tag=None):
        if tag is None or self.tag == tag:
            yield self
        for child in self.children:
            if isinstance(child, Node):
                yield from child.iter(tag)

    def findall(self, path):
        return [node for node in self.xpath(path) if isinstance(node, Node)]

    def find(self, path):
        found = self.findall(path)
        return found[0] if found else None

    def append(self, node):
        node.parent = self
        self.children.append(node)

    def __repr__(self):
        return f"<Node {self.tag!r} attrs={len(self.attrib)}>"

    # ---- XPath ----
    def xpath(self, expression, **_ignored):
        from ._xpath import evaluate
        return evaluate(self, expression)
