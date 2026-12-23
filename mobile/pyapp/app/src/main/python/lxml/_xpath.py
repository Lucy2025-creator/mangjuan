# -*- coding: utf-8 -*-
"""够用的 XPath 子集：providers.py 里那 71 条表达式全部覆盖。

支持：
  /  //  .  ..  *  @attr  text()
  谓词：位置、@attr、@attr="v"、contains()、starts-with()、normalize-space()、
        concat()、string()、count()、not()、and / or、.=..!= 比较、.//x 相对路径
  轴：self::  ancestor::（只这两个）
  顶层：并集 |、括号分组 (…)[1]
"""
from __future__ import annotations

from ._node import Node

QUOTES = "\"'"


# ---------- 拆分工具 ----------

def split_top(text, sep):
    """按 sep 拆分，忽略括号内与引号内的内容。"""
    parts, buf, depth, quote = [], "", 0, None
    at = 0
    while at < len(text):
        char = text[at]
        if quote:
            buf += char
            if char == quote:
                quote = None
            at += 1
            continue
        if char in QUOTES:
            quote = char
            buf += char
            at += 1
            continue
        if char in "([":
            depth += 1
        elif char in ")]":
            depth -= 1
        if depth == 0 and text.startswith(sep, at):
            parts.append(buf)
            buf = ""
            at += len(sep)
            continue
        buf += char
        at += 1
    parts.append(buf)
    return parts


def split_steps(path):
    parts, buf, depth, quote = [], "", 0, None
    for char in path:
        if quote:
            buf += char
            if char == quote:
                quote = None
            continue
        if char in QUOTES:
            quote = char
            buf += char
            continue
        if char in "([":
            depth += 1
        elif char in ")]":
            depth -= 1
        if char == "/" and depth == 0:
            parts.append(buf)
            buf = ""
            continue
        buf += char
    parts.append(buf)
    return parts


def unquote(text):
    text = (text or "").strip()
    if len(text) >= 2 and text[0] in QUOTES and text[-1] == text[0]:
        return text[1:-1]
    return text


def root_of(node):
    while node.parent is not None:
        node = node.parent
    return node


def elements(node):
    return [c for c in node.children if isinstance(c, Node)]


def descendants(node):
    out = [node]
    for child in elements(node):
        out.extend(descendants(child))
    return out


def parse_step(part):
    """把 'a[1][@x]' 拆成 ('a', ['1', '@x'])。"""
    name, predicates, buf, depth, quote = "", [], "", 0, None
    for char in part:
        if quote:
            buf += char
            if char == quote:
                quote = None
            continue
        if char in QUOTES:
            quote = char
            buf += char
            continue
        if char == "[":
            if depth == 0:
                name = buf.strip()
                buf = ""
            else:
                buf += char
            depth += 1
            continue
        if char == "]":
            depth -= 1
            if depth == 0:
                predicates.append(buf.strip())
                buf = ""
                continue
            buf += char
            continue
        buf += char
    if depth == 0:
        name = buf.strip() or name
    return name, predicates


# ---------- 求值 ----------

def evaluate(node, expression):
    expression = (expression or "").strip()
    if not expression:
        return []
    # 顶层 string(...) / count(...) 直接返回标量
    lowered = expression.lower()
    for func in ("string", "count", "normalize-space"):
        if lowered.startswith(func + "(") and expression.endswith(")") and _balanced(expression[len(func) + 1:-1]):
            return _call(func, [expression[len(func) + 1:-1]], node, 1, 1)
    out = []
    for part in _split_union(expression):
        part = part.strip()
        if not part:
            continue
        value = _eval_path(node, part)
        if isinstance(value, list):
            out.extend(value)
        else:
            out.append(value)
    if len(_split_union(expression)) > 1 and out and all(isinstance(item, Node) for item in out):
        out = _in_document_order(out)
    return out


def _in_document_order(nodes):
    """并集结果按文档顺序返回，并去掉重复（和 lxml 行为一致）。"""
    root = root_of(nodes[0])
    order, counter = {}, 0

    def walk(current):
        nonlocal counter
        order[id(current)] = counter
        counter += 1
        for child in elements(current):
            walk(child)

    walk(root)
    unique = {id(node): node for node in nodes}
    return sorted(unique.values(), key=lambda item: order.get(id(item), 0))


def _balanced(text):
    depth = 0
    quote = None
    for char in text:
        if quote:
            if char == quote:
                quote = None
            continue
        if char in QUOTES:
            quote = char
        elif char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
    return depth == 0


def _split_union(expression):
    parts, buf, depth, quote = [], "", 0, None
    for char in expression:
        if quote:
            buf += char
            if char == quote:
                quote = None
            continue
        if char in QUOTES:
            quote = char
            buf += char
            continue
        if char in "([":
            depth += 1
        elif char in ")]":
            depth -= 1
        if char == "|" and depth == 0:
            parts.append(buf)
            buf = ""
            continue
        buf += char
    parts.append(buf)
    return parts


def _eval_path(ctx, path):
    path = path.strip()
    if path in ("", "."):
        return [ctx]
    if path == "..":
        return [ctx.parent] if ctx.parent is not None else []
    if path.startswith("("):
        closing = _matching_paren(path, 0)
        if closing == -1:
            return []
        inner = path[1:closing]
        rest = path[closing + 1:]
        nodes = []
        for part in _split_union(inner):
            value = _eval_path(ctx, part.strip())
            nodes.extend(value if isinstance(value, list) else [value])
        # 紧跟的谓词
        while rest.startswith("["):
            end = _matching_bracket(rest, 0)
            if end == -1:
                break
            nodes = _apply_predicate(nodes, rest[1:end], ctx)
            rest = rest[end + 1:]
        if rest.startswith("//"):
            nodes = [n for node in nodes if isinstance(node, Node) for n in descendants(node)]
            rest = rest[2:]
        elif rest.startswith("/"):
            rest = rest[1:]
        if not rest:
            return nodes
        return _walk(nodes, rest)
    if path.startswith("//"):
        return _walk([root_of(ctx)], path[2:], first_descendant=True)
    if path.startswith(".//"):
        return _walk([ctx], path[2:], first_descendant=True)
    if path.startswith("./"):
        return _walk([ctx], path[2:])
    if path.startswith("/"):
        return _walk([root_of(ctx)], path[1:])
    return _walk([ctx], path)


def _matching_paren(text, start):
    depth, quote = 0, None
    for at in range(start, len(text)):
        char = text[at]
        if quote:
            if char == quote:
                quote = None
            continue
        if char in QUOTES:
            quote = char
        elif char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0:
                return at
    return -1


def _matching_bracket(text, start):
    depth, quote = 0, None
    for at in range(start, len(text)):
        char = text[at]
        if quote:
            if char == quote:
                quote = None
            continue
        if char in QUOTES:
            quote = char
        elif char == "[":
            depth += 1
        elif char == "]":
            depth -= 1
            if depth == 0:
                return at
    return -1


def _walk(nodes, path, first_descendant=False):
    steps = split_steps(path)
    current = [n for n in nodes if isinstance(n, Node)]
    if first_descendant:
        current = [d for node in current for d in descendants(node)]
    for index, raw in enumerate(steps):
        if raw == "":
            # '//' 段：取所有后代（含自身），下一步再选子节点
            if index == 0:
                continue
            current = [d for node in current for d in descendants(node)]
            continue
        raw = raw.strip()
        if not raw or raw == ".":
            continue
        if raw == "..":
            current = [n.parent for n in current if n.parent is not None]
            continue
        if raw == "text()":
            out = []
            for node in current:
                for child in node.children:
                    if isinstance(child, str) and child.strip():
                        out.append(child.strip())
            current = out
            continue
        if raw.startswith("@"):
            name = raw[1:].strip()
            current = [n.attrib[name] for n in current if isinstance(n, Node) and name in n.attrib]
            continue
        name, predicates = parse_step(raw)
        if name.startswith("self::"):
            wanted = name[len("self::"):]
            picked = [n for n in current if wanted == "*" or n.tag == wanted]
        elif name.startswith("ancestor::"):
            wanted = name[len("ancestor::"):]
            picked = []
            for node in current:
                parent = node.parent
                while parent is not None:
                    if wanted == "*" or parent.tag == wanted:
                        picked.append(parent)
                    parent = parent.parent
        else:
            picked = []
            for node in current:
                if not isinstance(node, Node):
                    continue
                for child in elements(node):
                    if name in ("*", child.tag):
                        picked.append(child)
        for predicate in predicates:
            picked = _apply_predicate(picked, predicate, None)
        current = picked
    return current


def _apply_predicate(nodes, predicate, _ctx):
    predicate = predicate.strip()
    if not predicate:
        return nodes
    if predicate.isdigit():
        index = int(predicate)
        return [nodes[index - 1]] if 0 < index <= len(nodes) else []
    kept = []
    total = len(nodes)
    for at, node in enumerate(nodes, 1):
        if _truth(node, predicate, at, total):
            kept.append(node)
    return kept


# ---------- 谓词表达式 ----------

def _truth(node, expression, position, size):
    value = _expr(node, expression, position, size)
    if isinstance(value, list):
        return bool(value)
    return bool(value)


def _expr(node, expression, position, size):
    expression = expression.strip()
    if not expression:
        return []
    or_parts = _split_keyword(expression, "or")
    if len(or_parts) > 1:
        return any(_truth(node, part, position, size) for part in or_parts)
    and_parts = _split_keyword(expression, "and")
    if len(and_parts) > 1:
        return all(_truth(node, part, position, size) for part in and_parts)
    for operator in ("!=", "="):
        pieces = _split_operator(expression, operator)
        if len(pieces) == 2:
            left = _string_value(_expr(node, pieces[0], position, size))
            right = _string_value(_expr(node, pieces[1], position, size))
            return (left != right) if operator == "!=" else (left == right)
    lowered = expression.lower()
    if lowered.startswith("self::"):
        wanted = expression[len("self::"):]
        return wanted == "*" or node.tag == wanted
    if expression.startswith("@"):
        return [node.attrib[expression[1:]]] if expression[1:] in node.attrib else []
    if expression == "text()":
        return [c.strip() for c in node.children if isinstance(c, str) and c.strip()]
    if expression == ".":
        return [node.text_content()]
    if expression[0] in QUOTES:
        return unquote(expression)
    if expression.replace(".", "", 1).isdigit():
        return float(expression)
    if lowered.startswith("position()"):
        return float(position)
    if lowered.startswith("last()"):
        return float(size)
    # 函数调用
    at = expression.find("(")
    if at > 0 and expression.endswith(")") and _balanced(expression[at + 1:-1]):
        name = expression[:at].strip().lower()
        return _call(name, _split_args(expression[at + 1:-1]), node, position, size)
    return _eval_path(node, expression)


def _call(name, args, node, position, size):
    if name in ("contains",):
        haystack = _string_value(_expr(node, args[0], position, size))
        needle = _string_value(_expr(node, args[1], position, size))
        return needle in haystack
    if name in ("starts-with", "startswith"):
        text = _string_value(_expr(node, args[0], position, size))
        prefix = _string_value(_expr(node, args[1], position, size))
        return text.startswith(prefix)
    if name == "normalize-space":
        target = args[0] if args and args[0].strip() else "."
        return " ".join(_string_value(_expr(node, target, position, size)).split())
    if name == "concat":
        return "".join(_string_value(_expr(node, arg, position, size)) for arg in args)
    if name == "string":
        target = args[0] if args else "."
        return _string_value(_expr(node, target, position, size))
    if name == "count":
        value = _expr(node, args[0], position, size)
        return float(len(value)) if isinstance(value, list) else (1.0 if value else 0.0)
    if name == "not":
        return not _truth(node, args[0], position, size)
    if name == "true":
        return True
    if name == "false":
        return False
    return []


def _split_args(text):
    return [part.strip() for part in split_top(text, ",")]


def _split_keyword(expression, keyword):
    parts, buf, depth, quote = [], "", 0, None
    marker = f" {keyword} "
    at = 0
    lowered = expression
    while at < len(lowered):
        char = lowered[at]
        if quote:
            buf += char
            if char == quote:
                quote = None
            at += 1
            continue
        if char in QUOTES:
            quote = char
            buf += char
            at += 1
            continue
        if char in "([":
            depth += 1
        elif char in ")]":
            depth -= 1
        if depth == 0 and lowered.startswith(marker, at):
            parts.append(buf)
            buf = ""
            at += len(marker)
            continue
        buf += char
        at += 1
    if parts:
        parts.append(buf)
        return parts
    return [expression]


def _split_operator(expression, operator):
    depth, quote = 0, None
    for at, char in enumerate(expression):
        if quote:
            if char == quote:
                quote = None
            continue
        if char in QUOTES:
            quote = char
            continue
        if char in "([":
            depth += 1
        elif char in ")]":
            depth -= 1
        elif depth == 0 and expression.startswith(operator, at):
            if operator == "=" and at and expression[at - 1] in "!<>":
                continue
            return [expression[:at], expression[at + len(operator):]]
    return [expression]


def _string_value(value):
    if isinstance(value, str):
        return value
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        return str(int(value)) if value == int(value) else str(value)
    if isinstance(value, list):
        if not value:
            return ""
        first = value[0]
        if isinstance(first, Node):
            return first.text_content()
        return _string_value(first)
    if isinstance(value, Node):
        return value.text_content()
    return str(value)
