# -*- coding: utf-8 -*-
"""3.10.0 来源包：元数据、版本号、启停状态与本地导入/导出。

来源包只描述「如何接入」和「验收样本」，不携带抓取代码。通用/legado 类型仍走
现有的 wpsites / legado 适配器；需要自定义 Python 适配器时，文件只能放在
source-packs/adapters/ 下，由服务启动时按包里的 adapter_file 显式加载。

这个模块不 import server，避免循环依赖；内置来源的导出由 server 传入元数据。
"""
from __future__ import annotations

import importlib.util
import json
import re
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PACK_DIR = ROOT / "source-packs"
CUSTOM_FILE = PACK_DIR / "custom.json"
STATE_FILE = PACK_DIR / "state.json"
ADAPTER_DIR = PACK_DIR / "adapters"
SCHEMA = 1
ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,70}$")
LANG_SET = {"zh", "hant", "ja", "ko", "en", "es", "fr", "de", "it", "id", "th",
            "pt", "ru", "vi", "multi"}
ADAPTER_SET = {"generic", "legado", "builtin", "python"}
THEMES = {"wordpress", "madara", "mangareader", "mangareader2", "inventory", "loose",
          "unknown", "legado", "builtin"}


def _read(path, default):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data
    except (OSError, ValueError, TypeError):
        return default


def _write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(path)


def normalize_pack(raw, *, existing_version=0):
    """校验/补齐一个来源包。非法包抛出 ValueError，调用方转成可读错误。"""
    if not isinstance(raw, dict):
        raise ValueError("来源包必须是 JSON 对象")
    source = str(raw.get("id") or raw.get("source") or "").strip().lower()
    if not ID_RE.fullmatch(source):
        raise ValueError("来源 id 只能是小写字母、数字、-和_，且至少 2 位")
    home = str(raw.get("home") or raw.get("url") or "").strip()
    if not home.startswith(("http://", "https://")):
        raise ValueError("home 必须是 http(s) 地址")
    lang = str(raw.get("lang") or "en").strip().lower()
    if lang not in LANG_SET:
        lang = "en"
    adapter = str(raw.get("adapter") or raw.get("theme") or "generic").strip().lower()
    if adapter not in ADAPTER_SET:
        adapter = "generic"
    theme = str(raw.get("theme") or ("legado" if adapter == "legado" else
                                    "wordpress" if adapter == "generic" else "builtin")).strip().lower()
    if theme not in THEMES:
        theme = "unknown"
    try:
        version = int(raw.get("version") or (existing_version + 1 if existing_version else 1))
    except (TypeError, ValueError):
        version = 1
    version = max(1, version)
    capabilities = raw.get("capabilities")
    if not isinstance(capabilities, dict):
        capabilities = {}
    capabilities = {str(k): bool(v) for k, v in capabilities.items()}
    fixtures = raw.get("fixtures")
    if not isinstance(fixtures, dict):
        fixtures = {}
    if "query" in raw and "query" not in fixtures:
        fixtures["query"] = str(raw.get("query") or "")
    for key in ("query", "work", "chapter"):
        fixtures[key] = str(fixtures.get(key) or "").strip()
    enabled = raw.get("enabled")
    if enabled is None:
        enabled = not bool(raw.get("disabled"))
    pack = {
        "id": source,
        "version": version,
        "name": str(raw.get("name") or source).strip()[:120],
        "lang": lang,
        "home": home.rstrip("/"),
        "theme": theme,
        "adapter": adapter,
        "enabled": bool(enabled),
        "capabilities": capabilities,
        "fixtures": fixtures,
        "tier": str(raw.get("tier") or "").strip().upper()[:1],
        "novel": bool(raw.get("novel") or raw.get("kind") == "novel"),
    }
    for key in ("search_url", "charset", "adapter_file", "source", "kind", "category"):
        if raw.get(key) not in (None, ""):
            pack[key] = str(raw[key])
    return pack


def read_custom_packs():
    data = _read(CUSTOM_FILE, {"schema": SCHEMA, "packs": []})
    rows = data.get("packs") if isinstance(data, dict) else data
    return [row for row in (rows or []) if isinstance(row, dict) and row.get("id")]


def write_custom_packs(packs):
    _write(CUSTOM_FILE, {"schema": SCHEMA, "packs": packs})


def upsert_custom(pack, old=None):
    old = old if isinstance(old, dict) else None
    existing = read_custom_packs()
    version = int(old.get("version") or 0) if old else 0
    if old:
        version = max(version, int(old.get("version") or 0))
    normalized = normalize_pack(pack, existing_version=version)
    # 同 id 再导入：版本号递增；用户显式给的 version 小于旧版本时也保证递增。
    for index, row in enumerate(existing):
        if row.get("id") == normalized["id"]:
            normalized["version"] = max(normalized["version"], int(row.get("version") or 0) + 1)
            existing[index] = normalized
            break
    else:
        existing.append(normalized)
    write_custom_packs(existing)
    return normalized


def remove_custom(source):
    existing = read_custom_packs()
    kept = [row for row in existing if row.get("id") != source]
    write_custom_packs(kept)
    return len(existing) != len(kept)


def read_state():
    data = _read(STATE_FILE, {"disabled": [], "tiers": {}, "versions": {}, "updated": 0})
    if not isinstance(data, dict):
        data = {}
    data.setdefault("disabled", [])
    data.setdefault("tiers", {})
    data.setdefault("versions", {})
    return data


def write_state(state):
    state["updated"] = int(time.time())
    _write(STATE_FILE, state)


def disabled_ids():
    state = read_state()
    return {str(item) for item in state.get("disabled") or [] if item}


def set_enabled(source, enabled, pack=None):
    """启停来源并落盘；同时写回自定义包自身的 enabled 字段。"""
    state = read_state()
    disabled = {str(item) for item in state.get("disabled") or [] if item}
    if enabled:
        disabled.discard(source)
    else:
        disabled.add(source)
    state["disabled"] = sorted(disabled)
    write_state(state)
    if pack is None:
        for row in read_custom_packs():
            if row.get("id") == source:
                pack = row
                break
    if pack is not None:
        pack["enabled"] = bool(enabled)
        existing = read_custom_packs()
        for row in existing:
            if row.get("id") == source:
                row["enabled"] = bool(enabled)
        write_custom_packs(existing)
    return not source in disabled


def set_tier(source, tier, version=None):
    state = read_state()
    if tier:
        state["tiers"][source] = str(tier).upper()[:1]
    if version is not None:
        state["versions"][source] = int(version)
    write_state(state)


def load_python_adapter(pack):
    """按包里的 adapter_file 加载本地可信适配器；只允许 adapters/ 下的 .py 文件。"""
    name = str((pack or {}).get("adapter_file") or "").strip()
    if not name or Path(name).name != name or not name.endswith(".py"):
        raise ValueError("adapter_file 只能是 source-packs/adapters/ 下的 .py 文件名")
    path = ADAPTER_DIR / name
    if not path.is_file():
        raise ValueError(f"适配器不存在: {name}")
    spec = importlib.util.spec_from_file_location(f"mj_adapter_{pack['id'].replace('-', '_')}", path)
    if spec is None or spec.loader is None:
        raise ValueError(f"适配器无法加载: {name}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    if not callable(getattr(module, "search", None)):
        raise ValueError("Python 适配器必须提供 search(query) 函数")
    return module


def tier_of(source, pack, audit_row, confidence):
    """来源分层：S=内置且四段实测通过，A=任意来源四段通过，B=搜索通过但读取未通过，C=其余。

    这套分层只用于展示与调度；不会把未通过的源写成可读。
    """
    if not pack.get("enabled", True):
        return "C"
    ok = bool((audit_row or {}).get("ok"))
    search_ok = bool((audit_row or {}).get("stages")) and bool(
        next((stage.get("ok") for stage in (audit_row or {}).get("stages") or []
              if stage.get("name") == "search"), False))
    if ok:
        return "S" if pack.get("adapter") == "builtin" else "A"
    if search_ok or (confidence or {}).get("score", 0) >= 80:
        return "B"
    return "C"
