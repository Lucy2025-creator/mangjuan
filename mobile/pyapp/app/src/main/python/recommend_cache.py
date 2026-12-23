# -*- coding: utf-8 -*-
"""推荐缓存分层（5.0.0-alpha.3：分层 + SWR + 批量预热 + 统计基准）。

分层结构：
- 内存层：进程内 OrderedDict LRU，命中即返回，不碰磁盘；
- 磁盘层：兼容现有 ``recommend-cache.json`` 扁平格式 ``{key: payload}``；
  新版本在 payload 内追加 ``cache_meta``（生成时间、层级、来源、格式版本），
  旧格式读取时自动补齐，不破坏既有读取逻辑。

Stale-While-Revalidate：
- 命中热缓存/磁盘缓存时立即返回旧值；``meta.stale`` 标记是否已过 TTL；
- 后台刷新由调用方（``discovery.recommend``）按需触发；``needs_revalidate``
  给出是否需要后台刷新的判定，缓存层本身不建线程。

预热 / 批量：
- ``warm(mapping)`` 批量写入（内存 + 磁盘，只落盘一次）；
- ``prime(keys)`` 把磁盘条目提前升入内存，切 tag 首屏不碰磁盘。

可解释元数据：每次 ``get`` 都记录命中层级、生成时间、年龄、是否陈旧、来源；
``stats()`` 返回分层命中统计、冷热条目数、平均年龄与最近条目明细，并记录冷启动
磁盘加载耗时，便于排查“切 tag 为什么快/慢”。
"""
from __future__ import annotations

import json
import re
import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any, Dict, Iterable, Mapping, Optional, Tuple, Union

CACHE_FORMAT_VERSION = 3
DEFAULT_TTL = 1800            # 30 分钟内视为新鲜
DEFAULT_STALE_TTL = 7 * 86400  # 超过该时间仍可兜底返回，但标记陈旧
DEFAULT_MAX_MEMORY = 64
DEFAULT_MAX_DISK: Optional[int] = None  # 磁盘层条目上限；None 表示不淘汰（显式传正整数才启用）


def normalize_key(key: Any) -> str:
    """缓存键归一化：去除所有空白字符（含首尾、内部空格/换行/制表符）。

    不做大小写折叠（标签含中文，ASCII 片段两端构造口径一致），避免同一查询因
    多余空格/换行产生重复缓存条目。
    """
    if key is None:
        return ""
    return re.sub(r"\s+", "", str(key))


class RecommendCache:
    """进程内 LRU + 磁盘 JSON 的分层推荐缓存，线程安全。"""

    def __init__(self, path, *, max_memory: int = DEFAULT_MAX_MEMORY,
                 max_disk: int = DEFAULT_MAX_DISK,
                 ttl: float = DEFAULT_TTL, stale_ttl: float = DEFAULT_STALE_TTL,
                 clock=time.time):
        self._path = Path(path)
        self._meta_path = self._path.with_suffix(self._path.suffix + ".meta.json")
        self._max_memory = max(1, int(max_memory))
        self._max_disk = max(1, int(max_disk)) if max_disk else None
        self._ttl = float(ttl)
        self._stale_ttl = float(stale_ttl)
        self._clock = clock
        self._lock = threading.RLock()
        # key -> (generated_at, payload)
        self._mem: OrderedDict[str, Tuple[float, Dict[str, Any]]] = OrderedDict()
        self._disk: Dict[str, Tuple[float, Dict[str, Any]]] = {}
        self._source_stamp = self._load_meta().get("source_stamp", 0)
        self._invalidated = 0
        self._stats: Dict[str, Any] = {
            "requests": 0, "hits_mem": 0, "hits_disk": 0, "miss": 0,
            "hits_stale": 0, "format_version": CACHE_FORMAT_VERSION,
            "entries": [], "cold_load_ms": 0.0,
        }
        self._load_disk()

    # ------------------------------------------------------------------ 元数据
    def _load_meta(self) -> Dict[str, Any]:
        try:
            data = json.loads(self._meta_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError, TypeError, AttributeError):
            return {}

    def _persist_meta(self) -> None:
        try:
            tmp = self._meta_path.with_suffix(".tmp")
            tmp.write_text(json.dumps({"source_stamp": self._source_stamp},
                                      ensure_ascii=False), encoding="utf-8")
            tmp.replace(self._meta_path)
        except OSError:
            pass

    def touch_source_stamp(self) -> int:
        """来源集合变更时盖戳：旧缓存条目按新 stamp 视为失效，供调用方判定刷新。"""
        with self._lock:
            self._source_stamp += 1
            self._persist_meta()
            return self._source_stamp

    # ------------------------------------------------------------------ 磁盘
    def _load_disk(self) -> None:
        started = time.perf_counter()
        try:
            saved = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError, AttributeError):
            saved = None
        if isinstance(saved, dict):
            for key, payload in saved.items():
                if not isinstance(payload, dict):
                    continue
                ts, payload = self._normalize(key, payload, layer="disk")
                self._disk[str(key)] = (ts, payload)
        self._stats["cold_load_ms"] = round((time.perf_counter() - started) * 1000, 3)

    def _normalize(self, key: str, payload: Dict[str, Any], *,
                  layer: str, source: str = "disk") -> Tuple[float, Dict[str, Any]]:
        meta = dict(payload.get("cache_meta") or {})
        generated_at = meta.get("generated_at")
        if not isinstance(generated_at, (int, float)):
            generated_at = self._clock()
        meta["generated_at"] = generated_at
        meta.setdefault("layer", layer)
        meta.setdefault("source", source)
        meta["version"] = CACHE_FORMAT_VERSION
        payload["cache_meta"] = meta
        return float(generated_at), payload

    def _persist(self) -> None:
        try:
            snapshot = {key: payload for key, (_, payload) in self._disk.items()}
            temporary = self._path.with_suffix(".tmp")
            temporary.write_text(json.dumps(snapshot, ensure_ascii=False), encoding="utf-8")
            temporary.replace(self._path)
        except (OSError, TypeError, ValueError):
            # 磁盘不可写时退化为纯内存缓存，不影响推荐链路。
            pass

    def _evict_if_needed(self) -> None:
        while len(self._mem) > self._max_memory:
            self._mem.popitem(last=False)

    def _evict_disk_if_needed(self) -> None:
        """磁盘层按生成时间 LRU 淘汰：超出上限先删最早生成的条目。"""
        if self._max_disk is None:
            return
        while len(self._disk) > self._max_disk:
            oldest = min(self._disk, key=lambda k: self._disk[k][0])
            self._disk.pop(oldest, None)
            self._mem.pop(oldest, None)

    # ------------------------------------------------------------------ 读写
    def get(self, key: str, *, refresh: bool = False,
            force: bool = False) -> Tuple[Optional[Dict[str, Any]], Dict[str, Any]]:
        """读取缓存首屏。

        返回 ``(payload, meta)``；未命中时 ``payload`` 为 None。
        ``meta`` 字段：``hit / layer / key / generated_at / age / stale / ttl /
        stale_ttl / source / refresh``。
        """
        with self._lock:
            key = normalize_key(key)
            self._stats["requests"] += 1
            if force:
                hit = None
            elif key in self._mem:
                self._mem.move_to_end(key)
                hit = self._mem[key]
                layer = "mem"
                self._stats["hits_mem"] += 1
            elif key in self._disk:
                hit = self._disk[key]
                self._mem[key] = hit
                self._evict_if_needed()
                layer = "disk"
                self._stats["hits_disk"] += 1
            else:
                hit = None
                layer = "miss"
                self._stats["miss"] += 1

            if hit is None:
                meta = {"hit": False, "layer": "miss", "key": key,
                        "generated_at": None, "age": None, "stale": None,
                        "ttl": self._ttl, "stale_ttl": self._stale_ttl,
                        "source": None, "refresh": bool(refresh)}
                self._record_entry(meta)
                return None, meta

            ts, payload = hit
            age = self._clock() - ts
            stale = age > self._ttl
            if stale:
                self._stats["hits_stale"] += 1
            meta = {"hit": True, "layer": layer, "key": key, "generated_at": ts,
                    "age": round(age, 3), "stale": stale, "ttl": self._ttl,
                    "stale_ttl": self._stale_ttl,
                    "source": (payload.get("cache_meta") or {}).get("source", "live"),
                    "refresh": bool(refresh)}
            self._record_entry(meta)
            return payload, meta

    def put(self, key: str, payload: Dict[str, Any], *, source: str = "live",
            generated_at: Optional[float] = None,
            sources: Optional[Iterable[str]] = None) -> Dict[str, Any]:
        """写入缓存（内存 + 磁盘），返回写入元数据。

        ``sources`` 可选：记录该推荐结果覆盖的来源 id 列表，供来源变更时精准失效。
        """
        if not isinstance(payload, dict):
            raise TypeError("payload 必须是 dict")
        with self._lock:
            key = normalize_key(key)
            clock_ts = generated_at if isinstance(generated_at, (int, float)) else self._clock()
            _, payload = self._normalize(key, payload, layer="mem", source=source)
            payload["cache_meta"]["generated_at"] = float(clock_ts)
            if sources is not None:
                payload["cache_meta"]["sources"] = sorted({str(s) for s in sources if s})
            self._mem[key] = (float(clock_ts), payload)
            self._disk[key] = (float(clock_ts), payload)
            self._evict_if_needed()
            self._evict_disk_if_needed()
            self._persist()
            meta = {"hit": True, "layer": "mem", "key": key, "generated_at": float(clock_ts),
                    "age": 0.0, "stale": False, "ttl": self._ttl,
                    "stale_ttl": self._stale_ttl, "source": source, "refresh": False}
            self._record_entry(meta)
            return meta

    def warm(self, items: Union[Mapping[str, Dict[str, Any]],
                               Iterable[Tuple[str, Dict[str, Any]]]],
             *, source: str = "warm") -> int:
        """批量预热：一次落盘写入多条；返回写入条数。"""
        if isinstance(items, Mapping):
            pairs = list(items.items())
        else:
            pairs = list(items)
        with self._lock:
            clock_ts = self._clock()
            count = 0
            seen = set()
            for raw_key, payload in pairs:
                if not isinstance(payload, dict):
                    continue
                key = normalize_key(raw_key)
                if not key or key in seen:
                    continue
                seen.add(key)
                _, payload = self._normalize(key, payload, layer="mem", source=source)
                payload["cache_meta"]["generated_at"] = float(clock_ts)
                self._mem[key] = (float(clock_ts), payload)
                self._disk[key] = (float(clock_ts), payload)
                self._evict_if_needed()
                self._evict_disk_if_needed()
                count += 1
            if count:
                self._persist()
            return count

    def prime(self, keys: Iterable[str]) -> int:
        """把磁盘条目提前升入内存（不写磁盘），返回提升条数。"""
        with self._lock:
            count = 0
            for raw_key in keys:
                key = normalize_key(raw_key)
                if key in self._disk and key not in self._mem:
                    self._mem[key] = self._disk[key]
                    self._evict_if_needed()
                    count += 1
            return count

    def peek(self, key: str) -> Optional[Dict[str, Any]]:
        """只读诊断：不更新命中统计，返回该 key 的元数据（无缓存时 None）。"""
        with self._lock:
            key = normalize_key(key)
            if key in self._mem:
                ts, _ = self._mem[key]
                layer = "mem"
            elif key in self._disk:
                ts, _ = self._disk[key]
                layer = "disk"
            else:
                return None
            age = self._clock() - ts
            return {"hit": True, "layer": layer, "key": key, "generated_at": ts,
                    "age": round(age, 3), "stale": age > self._ttl,
                    "ttl": self._ttl, "stale_ttl": self._stale_ttl}

    def discard(self, key: str) -> None:
        with self._lock:
            key = normalize_key(key)
            self._mem.pop(key, None)
            self._disk.pop(key, None)
            self._persist()

    def invalidate_source(self, source_id: str) -> int:
        """来源变更：剔除覆盖该来源的缓存条目，返回移除条数。"""
        source_id = str(source_id or "").strip()
        if not source_id:
            return 0
        removed = 0
        with self._lock:
            for key in list(self._disk.keys()):
                payload = self._disk[key][1]
                sources = (payload.get("cache_meta") or {}).get("sources") or []
                if source_id in {str(s) for s in sources}:
                    self._mem.pop(key, None)
                    self._disk.pop(key, None)
                    removed += 1
            if removed:
                self._invalidated += removed
                self._persist()
        return removed

    def invalidate_tag(self, tag: str) -> int:
        """按标签失效：剔除 payload.tag 等于给定标签的条目，返回移除条数。"""
        tag = str(tag or "").strip()
        if not tag:
            return 0
        removed = 0
        with self._lock:
            for key in list(self._disk.keys()):
                payload = self._disk[key][1]
                if str(payload.get("tag") or "") == tag:
                    self._mem.pop(key, None)
                    self._disk.pop(key, None)
                    removed += 1
            if removed:
                self._invalidated += removed
                self._persist()
        return removed

    def invalidate_all(self) -> int:
        """来源集合整体变更：清空内存与磁盘缓存并盖戳，返回移除条数。"""
        with self._lock:
            removed = len(self._disk)
            self.clear()
            self._invalidated += removed
            self.touch_source_stamp()
            return removed

    def clear(self) -> None:
        with self._lock:
            self._mem.clear()
            self._disk.clear()
            self._persist()

    def keys(self) -> Tuple[str, ...]:
        with self._lock:
            return tuple(self._disk.keys())

    def size(self) -> int:
        with self._lock:
            return len(self._disk)

    # ------------------------------------------------------------------ SWR 判定
    @staticmethod
    def needs_revalidate(meta: Optional[Dict[str, Any]]) -> bool:
        """命中缓存且已陈旧（或年龄超过 TTL）时，建议后台刷新。"""
        if not isinstance(meta, dict) or not meta.get("hit"):
            return False
        return bool(meta.get("stale"))

    # ------------------------------------------------------------------ 统计
    def _record_entry(self, meta: Dict[str, Any]) -> None:
        entries = self._stats["entries"]
        entries.append({k: meta.get(k) for k in
                        ("key", "layer", "generated_at", "age", "stale", "source")})
        if len(entries) > 50:
            del entries[:len(entries) - 50]

    def stats(self) -> Dict[str, Any]:
        """返回分层命中统计（副本），含最近 50 条读取明细与冷热条目数。"""
        with self._lock:
            ages = [self._clock() - ts for ts, _ in self._disk.values()]
            avg_age = round(sum(ages) / len(ages), 3) if ages else 0.0
            return {
                "requests": self._stats["requests"],
                "hits_mem": self._stats["hits_mem"],
                "hits_disk": self._stats["hits_disk"],
                "hits_stale": self._stats["hits_stale"],
                "miss": self._stats["miss"],
                "mem_entries": len(self._mem),
                "disk_entries": len(self._disk),
                "avg_age": avg_age,
                "cold_load_ms": self._stats["cold_load_ms"],
                "entries": self._stats["entries"][-50:],
                "format_version": self._stats["format_version"],
                "source_stamp": self._source_stamp,
                "invalidated": self._invalidated,
                "keys": list(self._disk.keys()),
            }
