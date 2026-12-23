# -*- coding: utf-8 -*-
"""对比 lxml 兼容层与真 lxml 的结果，用来确认 71 条表达式没跑偏。

用法：
  python compare_lxml.py shim page.html out.json
  python compare_lxml.py real page.html out.json
"""
import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
PROVIDERS = REPO / "providers.py"


def expressions():
    text = PROVIDERS.read_text(encoding="utf-8")
    found = re.findall(r'\.xpath\(\s*("""|\'\'\'|"|\')(.*?)\1', text, re.S)
    return [item[1] for item in found]


def main():
    mode, page, out = sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3])
    if mode == "shim":
        sys.path.insert(0, str(Path(__file__).resolve().parent / "app" / "src" / "main" / "python"))
    from lxml import html as lxml_html

    tree = lxml_html.fromstring(page.read_bytes())
    results = {}
    for expr in expressions():
        try:
            value = tree.xpath(expr)
        except Exception as exc:  # noqa: BLE001
            results[expr] = {"error": type(exc).__name__}
            continue
        if isinstance(value, list):
            items = []
            for node in value:
                if hasattr(node, "tag"):
                    items.append({"tag": str(node.tag), "text": (node.text_content() or "")[:120]})
                else:
                    items.append({"str": str(node)[:120]})
            results[expr] = {"count": len(items), "items": items[:6]}
        else:
            results[expr] = {"value": str(value)[:200]}
    out.write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{mode}: {len(results)} 条表达式 -> {out}")


if __name__ == "__main__":
    main()
