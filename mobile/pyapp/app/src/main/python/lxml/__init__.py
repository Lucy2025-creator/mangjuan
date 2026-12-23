# -*- coding: utf-8 -*-
"""lxml 兼容层（纯 Python）。

Chaquopy 装不了 lxml（没有 Android wheel，源码编译必然失败），所以这里用
标准库的 html.parser 建树 + 一个 XPath 子集求值器，覆盖 providers.py /
reading.py / webcomics.py 用到的全部表达式。
"""
from ._node import Node
from . import etree, html

__all__ = ["etree", "html", "Node"]
__version__ = "0.0-shim"
