# -*- coding: utf-8 -*-
"""3.10.0 / 5.0.0-alpha.1 来源契约测试入口。

在线四段契约（search → 目录 → 首话 → 首图或 ≥800 字正文）按来源落盘，
可直接作为发布闸门输入；离线 fixture 契约（`offline`）不访问网络，
用 mock 传输层校验内置适配器的解析链路，结果可重复。

用法：
  python source_contract.py list
  python source_contract.py test ws-example
  python source_contract.py test ws-example --query "它自己有的作品"
  python source_contract.py show ws-example
  python source_contract.py offline [source] [--fixtures tests/fixtures/alpha1]
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from contextlib import ExitStack
from pathlib import Path
from types import ModuleType
from urllib.parse import urlsplit
from unittest import mock

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

RESULT_FILE = ROOT / "source-contract-latest.json"
FIXTURE_DIR = ROOT / "tests" / "fixtures" / "alpha1"

REQUIRED_FIXTURE_KEYS = ("id", "category", "module", "transport", "search", "expect")


class FakeResponse:
    """离线伪响应：兼容 providers.fetch 调用方读取 .content / .ok / .json()。"""

    def __init__(self, payload):
        if isinstance(payload, bytes):
            self.content = payload
        else:
            self.content = str(payload).encode("utf-8")
        self.ok = True
        self.status_code = 200
        self.url = ""

    def json(self):
        return json.loads(self.content.decode("utf-8"))


def _resolve_module(name):
    """按模块名导入；支持 providers 别名 p。"""
    import importlib

    if name == "p":
        name = "providers"
    return importlib.import_module(name)


def _transport_value(spec, fixture):
    kind = str(spec.get("kind") or "json")
    payload = spec.get("payload", fixture.get("payload"))
    if kind == "html-tree":
        from lxml import html as lxml_html

        return lxml_html.fromstring(str(payload))
    if kind == "response-html":
        return FakeResponse(payload)
    if kind == "raw-html":
        return str(payload)
    # json / constant / 其它：原样返回 fixture 里给定的对象。
    return payload


def load_fixture(path):
    """读取并校验一个离线 fixture；非法 fixture 抛 ValueError。"""
    path = Path(path)
    try:
        fixture = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"fixture 无法解析: {path.name}: {exc}") from exc
    if not isinstance(fixture, dict):
        raise ValueError(f"fixture 必须是 JSON 对象: {path.name}")
    missing = [key for key in REQUIRED_FIXTURE_KEYS if key not in fixture]
    if missing:
        raise ValueError(f"fixture 缺字段 {missing}: {path.name}")
    if not isinstance(fixture["transport"], dict):
        raise ValueError(f"fixture transport 必须是对象: {path.name}")
    if not isinstance(fixture["search"], dict):
        raise ValueError(f"fixture search 必须是对象: {path.name}")
    if not isinstance(fixture["expect"], dict):
        raise ValueError(f"fixture expect 必须是对象: {path.name}")
    fixture["_path"] = str(path)
    return fixture


def iter_fixtures(root=None):
    """按文件名排序返回全部离线 fixture（dict 列表）。"""
    root = Path(root) if root else FIXTURE_DIR
    if not root.is_dir():
        return []
    fixtures = []
    for path in sorted(root.glob("*.json")):
        try:
            fixtures.append(load_fixture(path))
        except ValueError:
            continue
    return fixtures


def _patch_transport(stack, spec, fixture):
    """把 fixture 声明的传输层替换成离线伪实现，返回伪实现可调用对象。"""
    module = _resolve_module(str(spec.get("module") or fixture["module"]))
    attribute = str(spec.get("attribute") or "")
    if not attribute:
        raise ValueError("transport.attribute 不能为空")
    value = _transport_value(spec, fixture)

    def fake(*args, **kwargs):
        return value

    stack.enter_context(mock.patch.object(module, attribute, fake))
    return fake


def check_fixture(fixture):
    """跑单个离线 fixture：mock 传输层 → 调适配器 search → 校验结果行。

    返回结果 dict：{ok, source, category, rows, error, stage, fixture}。
    不访问网络；任何异常都会被收进 error，不向上抛。
    """
    result = {"ok": False, "source": str(fixture.get("id") or ""),
              "category": str(fixture.get("category") or ""),
              "rows": 0, "error": "", "stage": "search",
              "fixture": Path(fixture.get("_path") or "").name}
    try:
        module = _resolve_module(str(fixture["module"]))
        search = fixture["search"]
        func_name = str(search.get("func") or "search")
        func = getattr(module, func_name, None)
        if not callable(func):
            raise ValueError(f"适配器 {fixture['module']} 没有 {func_name}")
        kwargs = dict(search.get("kwargs") or {})
        with ExitStack() as stack:
            _patch_transport(stack, fixture["transport"], fixture)
            for extra in fixture.get("extra_transport") or []:
                _patch_transport(stack, extra, fixture)
            rows = func(**kwargs)
        if not isinstance(rows, list):
            raise ValueError(f"search 返回不是列表: {type(rows).__name__}")
        expect = fixture["expect"]
        min_rows = int(expect.get("min_rows") or 1)
        if len(rows) < min_rows:
            raise ValueError(f"结果不足 {min_rows} 条（实际 {len(rows)}）")
        home = str(expect.get("home") or kwargs.get("home") or "")
        for index, row in enumerate(rows):
            if not isinstance(row, dict):
                raise ValueError(f"第 {index} 条结果不是对象")
            title = str(row.get("title") or "").strip()
            url = str(row.get("url") or "").strip()
            if not title or not url:
                raise ValueError(f"第 {index} 条结果缺 title/url")
            if home:
                host = urlsplit(url).hostname or ""
                if host and host != urlsplit(home).hostname:
                    raise ValueError(f"结果域名越界: {url}")
        first = rows[0]
        if expect.get("title_contains"):
            if str(expect["title_contains"]) not in str(first.get("title") or ""):
                raise ValueError(f"标题不含 {expect['title_contains']!r}")
        if expect.get("url_contains"):
            if str(expect["url_contains"]) not in str(first.get("url") or ""):
                raise ValueError(f"链接不含 {expect['url_contains']!r}")
        result["rows"] = len(rows)
        result["ok"] = True
    except Exception as exc:  # noqa: BLE001 - 契约闸门需要可读失败原因
        result["error"] = f"{type(exc).__name__}: {exc}"[:200]
    return result


def load_results():
    try:
        data = json.loads(RESULT_FILE.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("results"), dict):
            return data
    except (OSError, ValueError, TypeError):
        pass
    return {"schema": 1, "results": {}}


def save_result(source, result, pack):
    data = load_results()
    data["generated"] = time.strftime("%Y-%m-%d %H:%M:%S")
    stages = {str(stage.get("name")): bool(stage.get("ok"))
              for stage in result.get("stages") or [] if stage.get("name")}
    data["results"][source] = {
        "source": source,
        "ok": bool(result.get("ok")),
        "stage": result.get("stage") or ("done" if result.get("ok") else "search"),
        "error": str(result.get("error") or "")[:200],
        "stages": stages,
        "mode": result.get("mode") or ("text" if result.get("text") else ""),
        "work": result.get("work") or "",
        "chapter": result.get("chapter") or "",
        "pages": result.get("pages") or 0,
        "ms": result.get("ms") or 0,
        "query": result.get("query") or pack.get("fixtures", {}).get("query") or "",
        "pack_version": pack.get("version"),
        "tier": result.get("contract", {}).get("tier") or pack.get("tier"),
        "capabilities": result.get("contract", {}).get("capabilities")
        or pack.get("capabilities") or {},
        "at": int(time.time()),
    }
    tmp = RESULT_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(RESULT_FILE)
    return data["results"][source]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["list", "test", "show", "export", "import",
                                            "toggle", "offline"])
    parser.add_argument("source", nargs="?")
    parser.add_argument("--query", default="")
    parser.add_argument("--out", default="")
    parser.add_argument("--fixtures", default="")
    parser.add_argument("--disable", action="store_true")
    args = parser.parse_args()

    if args.action == "offline":
        fixtures = iter_fixtures(args.fixtures or None)
        if args.source:
            fixtures = [row for row in fixtures if row["id"] == args.source]
            if not fixtures:
                print(f"没有找到离线 fixture: {args.source}")
                return 2
        passed = 0
        for fixture in fixtures:
            row = check_fixture(fixture)
            mark = "OK" if row["ok"] else "--"
            print(f"{mark:2} {row['category']:22} {row['source']:28} "
                  f"rows={row['rows']} {row['error']}")
            passed += int(row["ok"])
        print(f"离线契约：{passed}/{len(fixtures)} 通过")
        return 0 if passed == len(fixtures) else 1

    try:
        import server
    except Exception as exc:  # noqa: BLE001
        print(f"无法加载 server.py: {exc}")
        return 2
    if args.action == "list":
        payload = server.source_packs_payload()
        for pack in payload["packs"]:
            mark = "OK" if (pack.get("verified") or {}).get("ok") else "--"
            print(f"{mark:2} {pack['tier']} {pack['source']:9} {pack['id']:32} "
                  f"v{pack['version']} {pack['name'][:28]} | {(pack.get('fixtures') or {}).get('query', '')[:24]}")
        print(f"共 {len(payload['packs'])} 个来源包")
        return 0
    if args.action in {"import", "toggle"}:
        if not args.source:
            print("需要文件路径（import）或来源 id（toggle）")
            return 2
        if args.action == "import":
            path = Path(args.source)
            if not path.is_file():
                print("文件不存在:", path)
                return 2
            body = json.loads(path.read_text(encoding="utf-8"))
            url = "http://127.0.0.1:8765/api/source-packs/import"
        else:
            body = {"id": args.source, "enabled": not args.disable}
            url = "http://127.0.0.1:8765/api/source-packs/toggle"
        request = __import__("urllib.request", fromlist=["Request"]).Request(
            url, data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-Mangjuan": "reader"},
            method="POST")
        from urllib.request import urlopen
        try:
            with urlopen(request, timeout=120) as response:  # noqa: S310
                payload = json.loads(response.read().decode("utf-8"))
        except Exception as exc:  # noqa: BLE001
            print("请求失败:", exc)
            return 2
        print(json.dumps(payload, ensure_ascii=False, indent=2)[:4000])
        return 0 if payload.get("ok") else 1
    if not args.source:
        print("需要来源 id")
        return 2
    if args.source not in server.SOURCES:
        print("来源不存在")
        return 2
    if args.action == "show":
        print(json.dumps(server.source_pack_for(args.source), ensure_ascii=False, indent=2))
        return 0
    if args.action == "export":
        pack = server.source_pack_for(args.source)
        keep = ("id", "version", "name", "lang", "home", "theme", "adapter", "enabled",
                "capabilities", "fixtures", "tier", "novel", "search_url", "charset",
                "adapter_file", "category")
        canonical = {key: pack[key] for key in keep if pack.get(key) not in (None, "")}
        text = json.dumps({"schema": 1, "packs": [canonical]}, ensure_ascii=False, indent=2)
        if args.out:
            Path(args.out).write_text(text, encoding="utf-8")
            print(f"已导出来源包: {args.out}")
        else:
            print(text)
        return 0
    pack = server.source_pack_for(args.source)
    result = server.source_pack_test(args.source, args.query)
    row = save_result(args.source, result, pack)
    print(json.dumps(row, ensure_ascii=False, indent=2))
    return 0 if row.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
