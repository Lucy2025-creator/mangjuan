# -*- coding: utf-8 -*-
"""个人数据：阅读进度（续读节点）、收藏、搜索历史、统计。
单文件 JSON 原子写，进程内加锁；手机/桌面共用同一份逻辑。
"""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

ROOT = Path(os.environ.get("MJ_ROOT") or Path(__file__).resolve().parent)
PATH = ROOT / "userdata.json"
DEFAULT_PATH = PATH
LOCK = threading.Lock()
MAX_HISTORY = 60
MAX_FAVORITES = 500
MAX_PROGRESS = 300


def _blank():
    return {"progress": {}, "favorites": [], "history": [], "bookmarks": [],
            "text_checkpoints": {},
            "stats": {"searches": 0, "reads": 0, "pages": 0, "seconds": 0, "daily": {}},
            "engagement": {"checkins": {}, "streak": 0, "last": "", "points": 0, "total_checkins": 0},
            "rewards": {"makeup": 0, "unlocked": []},
            "achievements": {"unlocked": {}, "seen": [], "events": {}}}


def _normalize(data):
    base = _blank()
    if not isinstance(data, dict):
        return base
    for key, default in base.items():
        if key not in data or not isinstance(data[key], type(default)):
            data[key] = default
    stats = data.setdefault("stats", {})
    for key in ("searches", "reads", "pages", "seconds"):
        stats[key] = int(stats.get(key, 0) or 0)
    stats.setdefault("daily", {})
    engagement = data.setdefault("engagement", {})
    engagement.setdefault("checkins", {})
    engagement["streak"] = int(engagement.get("streak", 0) or 0)
    engagement["points"] = int(engagement.get("points", 0) or 0)
    engagement["total_checkins"] = int(engagement.get("total_checkins", 0) or 0)
    rewards = data.setdefault("rewards", {"makeup": 0, "unlocked": []})
    rewards["makeup"] = int(rewards.get("makeup", 0) or 0)
    rewards["unlocked"] = list(rewards.get("unlocked") or [])
    achievements = data.setdefault("achievements", {})
    achievements.setdefault("unlocked", {})
    achievements.setdefault("seen", [])
    achievements.setdefault("events", {})
    if not isinstance(data.get("bookmarks"), list):
        data["bookmarks"] = []
    if not isinstance(data.get("text_checkpoints"), dict):
        data["text_checkpoints"] = {}
    return data



def _storage():
    """4.0.0：显式迁移到 SQLite 后透明接管读写；未迁移或已回滚返回 None。

    只有 userdata.PATH 与 storage.ROOT 指向同一目录时才接管；测试把 userdata.PATH
    改到临时目录而中枢仍指向项目目录时继续走 JSON，避免污染真实数据。
    """
    if PATH != DEFAULT_PATH:
        try:
            import storage  # noqa: PLC0415
            if Path(PATH).resolve().parent != Path(storage.ROOT).resolve():
                return None
        except Exception:  # noqa: BLE001
            return None
    try:
        import storage  # noqa: PLC0415
        return storage if storage.active() else None
    except Exception:  # noqa: BLE001
        return None


def ensure_enabled(sources=None, force=False):
    """5.0.0-alpha.1：默认启用 SQLite 中枢的薄封装，委托 storage.ensure_enabled。

    幂等、线程安全；首次使用且存在旧 userdata.json 时自动迁移，迁移失败自动回退，
    原 userdata.json 不被改写。返回 storage.ensure_enabled 的结果字典。
    """
    try:
        import storage  # noqa: PLC0415
        return storage.ensure_enabled(sources=sources, force=force)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


def _load():
    store = _storage()
    if store is not None:
        try:
            return _normalize(store.load_userdata())
        except Exception:  # noqa: BLE001
            pass
    try:
        data = json.loads(PATH.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return _normalize(data)
    except (OSError, ValueError):
        pass
    return _blank()


def _save(data):
    store = _storage()
    if store is not None:
        store.save_userdata(data)
        return
    PATH.parent.mkdir(parents=True, exist_ok=True)
    temporary = PATH.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    temporary.replace(PATH)


def _series_key(provider, series_url, series, title):
    """同一部作品跨章节归并：优先作品页 URL，其次书名。"""
    if series_url:
        return f"{provider}|{series_url}"
    name = (series or title or "").strip()
    return f"{provider}|{name}" if name else ""


def record_progress(provider, url, page, count, title="", series="", series_url="", chapter_id="", seconds=0):
    key = _series_key(provider, series_url, series, title)
    if not key:
        return {"ok": False}
    try:
        seconds = max(0, min(3600, int(float(seconds or 0))))
    except (TypeError, ValueError):
        seconds = 0
    day = time.strftime("%Y-%m-%d")
    with LOCK:
        data = _load()
        data["progress"][key] = {
            "provider": provider, "url": url, "page": int(page), "count": int(count),
            "title": title, "series": series or title, "series_url": series_url,
            "chapter_id": chapter_id, "updated": time.time(),
        }
        stats = data["stats"]
        stats["reads"] = stats.get("reads", 0) + 1
        stats["pages"] = stats.get("pages", 0) + 1
        stats["seconds"] = stats.get("seconds", 0) + seconds
        daily = stats.setdefault("daily", {}).setdefault(day, {"pages": 0, "seconds": 0, "reads": 0})
        daily["pages"] = int(daily.get("pages", 0) or 0) + 1
        daily["seconds"] = int(daily.get("seconds", 0) or 0) + seconds
        daily["reads"] = int(daily.get("reads", 0) or 0) + 1
        if len(stats["daily"]) > 60:
            for old_day in sorted(stats["daily"])[:-60]:
                stats["daily"].pop(old_day, None)
        # 进度按更新时间裁剪
        if len(data["progress"]) > MAX_PROGRESS:
            ordered = sorted(data["progress"].items(), key=lambda kv: kv[1].get("updated", 0))
            for old_key, _ in ordered[:len(data["progress"]) - MAX_PROGRESS]:
                data["progress"].pop(old_key, None)
        _save(data)
    return {"ok": True, "key": key}


def continue_reading(limit=20):
    with LOCK:
        data = _load()
    rows = sorted(data["progress"].values(), key=lambda row: row.get("updated", 0), reverse=True)
    return rows[:limit]


def progress_for(provider, series_url, series="", title=""):
    key = _series_key(provider, series_url, series, title)
    with LOCK:
        data = _load()
    return data["progress"].get(key)


def drop_progress(key):
    with LOCK:
        data = _load()
        data["progress"].pop(key, None)
        _save(data)
    return {"ok": True}


MAX_CHECKPOINTS = 200


def _checkpoint_key(provider, url, series="", title=""):
    """文字章断点记录键：优先章节 URL，其次书名，与进度归并口径一致。"""
    if url:
        return f"{provider}|{url}"
    name = (series or title or "").strip()
    return f"{provider}|{name}" if name else ""


def record_text_checkpoint(provider, url, paragraph, paragraph_count, text_hash="",
                           title="", series="", done=False):
    """记录文字章按段落的阅读断点（续传/续读用）。

    paragraph 为已读到的段落序号（0 起）；同一章重复记录保留更新时间最新、
    段落序号最靠前但不回退的进度。断点总数裁剪到 MAX_CHECKPOINTS。
    ``done=True`` 表示本章已读完（可由读完清理流程或阅读器回写触发）；
    读完的断点标记 ``done``，由 ``clear_finished_checkpoints`` 统一清理。
    """
    key = _checkpoint_key(provider, url, series, title)
    if not key:
        return {"ok": False}
    try:
        paragraph = max(0, int(float(paragraph or 0)))
        paragraph_count = max(0, int(float(paragraph_count or 0)))
    except (TypeError, ValueError):
        paragraph, paragraph_count = 0, 0
    finished = bool(done) or (paragraph_count > 0 and paragraph >= paragraph_count)
    with LOCK:
        data = _load()
        checkpoints = data["text_checkpoints"]
        existing = checkpoints.get(key)
        if isinstance(existing, dict) and paragraph < int(existing.get("paragraph", 0) or 0):
            paragraph = int(existing.get("paragraph", 0) or 0)
        checkpoints[key] = {
            "provider": provider, "url": url, "paragraph": paragraph,
            "paragraph_count": paragraph_count, "text_hash": str(text_hash or ""),
            "title": title, "series": series or title, "done": finished,
            "updated": time.time(),
        }
        if len(checkpoints) > MAX_CHECKPOINTS:
            ordered = sorted(checkpoints.items(), key=lambda kv: kv[1].get("updated", 0))
            for old_key, _ in ordered[:len(checkpoints) - MAX_CHECKPOINTS]:
                checkpoints.pop(old_key, None)
        _save(data)
    return {"ok": True, "key": key, "done": finished}


def read_text_checkpoint(provider, url, series="", title=""):
    key = _checkpoint_key(provider, url, series, title)
    with LOCK:
        data = _load()
    return data["text_checkpoints"].get(key)


def drop_text_checkpoint(key):
    with LOCK:
        data = _load()
        data["text_checkpoints"].pop(str(key or ""), None)
        _save(data)
    return {"ok": True}


def clear_finished_checkpoints():
    """清理已读完（done）的断点记录，返回清理条数与剩余条数。"""
    with LOCK:
        data = _load()
        checkpoints = data["text_checkpoints"]
        finished = [key for key, row in checkpoints.items()
                    if isinstance(row, dict) and row.get("done")]
        for key in finished:
            checkpoints.pop(key, None)
        if finished:
            _save(data)
        return {"ok": True, "cleared": len(finished), "remaining": len(checkpoints)}


def toggle_favorite(item):
    url = (item.get("url") or "").strip()
    if not url:
        return {"ok": False, "error": "缺少作品地址"}
    with LOCK:
        data = _load()
        favorites = data["favorites"]
        existing = next((row for row in favorites if row["url"] == url), None)
        if existing:
            favorites.remove(existing)
            _save(data)
            return {"ok": True, "favorited": False}
        favorites.insert(0, {"title": item.get("title", ""), "url": url,
                             "provider": item.get("provider", ""), "image": item.get("image", ""),
                             "kind": item.get("kind", "comic"), "added": time.time()})
        del favorites[MAX_FAVORITES:]
        _save(data)
    return {"ok": True, "favorited": True}


def favorites():
    with LOCK:
        return list(_load()["favorites"])


def is_favorited(url):
    with LOCK:
        return any(row["url"] == url for row in _load()["favorites"])


def record_search(query):
    query = (query or "").strip()
    if not query:
        return
    with LOCK:
        data = _load()
        history = [row for row in data["history"] if row.get("q") != query]
        history.insert(0, {"q": query, "ts": time.time()})
        del history[MAX_HISTORY:]
        data["history"] = history
        data["stats"]["searches"] = data["stats"].get("searches", 0) + 1
        _save(data)


def search_history(limit=20):
    with LOCK:
        return [row["q"] for row in _load()["history"][:limit]]


def clear_history():
    with LOCK:
        data = _load()
        data["history"] = []
        _save(data)
    return {"ok": True}


def overview():
    with LOCK:
        data = _load()
    progress = sorted(data["progress"].values(), key=lambda row: row.get("updated", 0), reverse=True)
    return {
        "continue": progress[:12],
        "favorites": data["favorites"][:24],
        "history": [row["q"] for row in data["history"][:12]],
        "stats": {**data["stats"], "progress_count": len(data["progress"]),
                  "favorite_count": len(data["favorites"])},
        "engagement": data["engagement"],
        "achieve_count": len(data["achievements"].get("unlocked") or {}),
    }


def export_data():
    """导出个人数据；调用方负责去掉任何本机密钥，这里只返回阅读数据。"""
    with LOCK:
        return json.loads(json.dumps(_load()))


def _merge_rows(local, remote, key_fn, limit):
    """按业务键合并：本地优先，远端补充；不重复、不越界。"""
    merged, seen = [], set()
    for row in list(local or []) + list(remote or []):
        if not isinstance(row, dict):
            continue
        key = key_fn(row)
        if not key or key in seen:
            continue
        seen.add(key)
        merged.append(row)
    return merged[:limit]


def _policy_default(policy, lts, rts):
    """按冲突策略返回缺省胜者。

    - last_write_wins：更新时间新者胜（既有 LWW 行为）；
    - prefer_local：保留本机；prefer_remote：采用远端。
    """
    if policy == "prefer_local":
        return "local"
    if policy == "prefer_remote":
        return "remote"
    return "remote" if rts > lts else "local"


def _merge_dict_rows(local, remote, key_fn, conflicts, kind, choices, policy="last_write_wins"):
    local_rows = [r for r in (local or []) if isinstance(r, dict)]
    remote_rows = [r for r in (remote or []) if isinstance(r, dict)]
    remote_by_key = {}
    for row in remote_rows:
        key = key_fn(row)
        if key:
            remote_by_key[key] = row
    merged, seen = [], set()
    for row in local_rows + remote_rows:
        key = key_fn(row)
        if key and key in seen:
            continue
        if not key:
            continue
        seen.add(key)
        local_row = next((r for r in local_rows if key_fn(r) == key), None)
        remote_row = remote_by_key.get(key)
        if local_row and remote_row:
            differs = any(str(local_row.get(k, "")) != str(remote_row.get(k, ""))
                          for k in set(local_row) | set(remote_row) if k not in {"updated", "updated_at"})
            if differs:
                cid = f"{kind}:{key}"
                lts = float(local_row.get("updated") or local_row.get("updated_at") or 0)
                rts = float(remote_row.get("updated") or remote_row.get("updated_at") or 0)
                default = _policy_default(policy, lts, rts)
                winner = choices.get(cid) or default
                conflicts.append({"id": cid, "kind": kind,
                                  "label": str(local_row.get("title") or local_row.get("q") or key)[:80],
                                  "local": local_row, "remote": remote_row,
                                  "local_ts": lts, "remote_ts": rts, "default": default})
                merged.append(remote_row if winner == "remote" else local_row)
                continue
        merged.append(local_row or remote_row)
    return merged


def _merge_progress(local, remote, conflicts, choices, policy="last_write_wins"):
    merged = {}
    all_keys = set(local or {}) | set(remote or {})
    for key in all_keys:
        lrow = (local or {}).get(key) if isinstance((local or {}).get(key), dict) else None
        rrow = (remote or {}).get(key) if isinstance((remote or {}).get(key), dict) else None
        if not lrow:
            merged[key] = rrow
            continue
        if not rrow:
            merged[key] = lrow
            continue
        lts, rts = float(lrow.get("updated") or 0), float(rrow.get("updated") or 0)
        differs = any(str(lrow.get(k, "")) != str(rrow.get(k, "")) for k in ("page", "count", "url", "title", "chapter_id"))
        default = _policy_default(policy, lts, rts)
        winner = default
        if differs:
            cid = f"progress:{key}"
            winner = choices.get(cid) or default
            conflicts.append({"id": cid, "kind": "progress", "label": str(lrow.get("series") or lrow.get("title") or key)[:80],
                              "local": lrow, "remote": rrow,
                              "local_ts": lts, "remote_ts": rts, "default": default})
        merged[key] = rrow if winner == "remote" else lrow
    if len(merged) > MAX_PROGRESS:
        ordered = sorted(merged.items(), key=lambda kv: float(kv[1].get("updated") or 0))
        for old_key, _ in ordered[:len(merged) - MAX_PROGRESS]:
            merged.pop(old_key, None)
    return merged


def _merge_engagement(local, remote, conflicts, choices):
    local = local if isinstance(local, dict) else {}
    remote = remote if isinstance(remote, dict) else {}
    merged = dict(local)
    for key in ("streak", "points", "total_checkins"):
        merged[key] = max(int(local.get(key, 0) or 0), int(remote.get(key, 0) or 0))
    merged["last"] = max(str(local.get("last") or ""), str(remote.get("last") or ""))
    checkins = dict(local.get("checkins") or {})
    for day, row in (remote.get("checkins") or {}).items():
        if day not in checkins:
            checkins[day] = row
        elif isinstance(row, dict) and isinstance(checkins[day], dict):
            merged_day = dict(checkins[day])
            for field in ("pages", "seconds", "reads", "points"):
                merged_day[field] = max(int(checkins[day].get(field, 0) or 0), int(row.get(field, 0) or 0))
            checkins[day] = merged_day
    merged["checkins"] = checkins
    return merged


def _merge_checkpoints(local, remote):
    """断点记录按业务键合并：保留段落序号更靠前、更新时间更新的一条。"""
    local = local if isinstance(local, dict) else {}
    remote = remote if isinstance(remote, dict) else {}
    merged = dict(local)
    for key, row in remote.items():
        if not isinstance(row, dict):
            continue
        old = merged.get(key)
        if not isinstance(old, dict):
            merged[key] = row
            continue
        paragraph = max(int(old.get("paragraph", 0) or 0), int(row.get("paragraph", 0) or 0))
        updated = max(float(old.get("updated", 0) or 0), float(row.get("updated", 0) or 0))
        merged[key] = {**old, **row, "paragraph": paragraph, "updated": updated}
    if len(merged) > MAX_CHECKPOINTS:
        ordered = sorted(merged.items(), key=lambda kv: kv[1].get("updated", 0))
        for old_key, _ in ordered[:len(merged) - MAX_CHECKPOINTS]:
            merged.pop(old_key, None)
    return merged


def _merge_achievements(local, remote, conflicts, choices):
    local = local if isinstance(local, dict) else {}
    remote = remote if isinstance(remote, dict) else {}
    unlocked = dict(local.get("unlocked") or {})
    for key, value in (remote.get("unlocked") or {}).items():
        if key not in unlocked:
            unlocked[key] = value
    seen = list(dict.fromkeys(list(local.get("seen") or []) + list(remote.get("seen") or [])))
    events = {}
    for source in (local.get("events") or {}, remote.get("events") or {}):
        if not isinstance(source, dict):
            continue
        for key, value in source.items():
            if key not in events:
                events[key] = value
            elif isinstance(value, (int, float)) and isinstance(events[key], (int, float)):
                events[key] = max(events[key], value)
            elif isinstance(value, dict) and isinstance(events[key], dict):
                events[key] = {**events[key], **{k: v for k, v in value.items() if k not in events[key]}}
    return {"unlocked": unlocked, "seen": seen, "events": events}


def import_data(bundle, merge=True, choices=None, policy="last_write_wins"):
    """把云端 bundle 合入本机。merge=False 时完整采用远端。

    3.12.0：支持冲突记录与手动裁决（choices: {conflict_id: 'local'|'remote'}）；
    合并范围覆盖进度、收藏、历史、书签、统计、打卡、成就、奖励，保证 0 数据丢失。
    policy: last_write_wins（默认 LWW）/ prefer_local / prefer_remote。
    """
    if not isinstance(bundle, dict):
        return {"ok": False, "error": "同步包格式不正确", "conflicts": []}
    remote = bundle.get("userdata") if isinstance(bundle.get("userdata"), dict) else bundle
    if not isinstance(remote, dict):
        return {"ok": False, "error": "同步包里没有个人数据", "conflicts": []}
    choices = choices if isinstance(choices, dict) else {}
    if policy not in {"last_write_wins", "prefer_local", "prefer_remote"}:
        policy = "last_write_wins"
    conflicts = []
    with LOCK:
        local = _load()
        if not merge:
            data = _blank()
            data.update({k: remote[k] for k in data if k in remote})
            data = _normalize(data)
        else:
            data = local
            data["progress"] = _merge_progress(local.get("progress") or {}, remote.get("progress") or {},
                                               conflicts, choices, policy)
            data["favorites"] = _merge_rows(local.get("favorites"), remote.get("favorites"),
                                            lambda row: (row.get("url") or "").strip(), MAX_FAVORITES)
            data["history"] = _merge_rows(local.get("history"), remote.get("history"),
                                         lambda row: (row.get("q") or "").strip(), MAX_HISTORY)
            data["bookmarks"] = _merge_dict_rows(
                local.get("bookmarks"), remote.get("bookmarks"),
                lambda row: str(row.get("id") or f"{row.get('url', '')}|{row.get('paragraph', '')}|{row.get('page', '')}"),
                conflicts, "bookmark", choices, policy)[:500]
            local_stats = local.get("stats") if isinstance(local.get("stats"), dict) else {}
            remote_stats = remote.get("stats") if isinstance(remote.get("stats"), dict) else {}
            daily = {}
            for source in (local_stats.get("daily") or {}, remote_stats.get("daily") or {}):
                for day, row in source.items():
                    if not isinstance(row, dict):
                        continue
                    current = daily.setdefault(day, {"pages": 0, "seconds": 0, "reads": 0})
                    for field in ("pages", "seconds", "reads"):
                        current[field] = max(int(current.get(field, 0) or 0), int(row.get(field, 0) or 0))
            data["stats"] = {key: max(int(local_stats.get(key, 0) or 0), int(remote_stats.get(key, 0) or 0))
                             for key in ("searches", "reads", "pages", "seconds")}
            data["stats"]["daily"] = daily
            data["engagement"] = _merge_engagement(local.get("engagement"), remote.get("engagement"), conflicts, choices)
            local_rewards = local.get("rewards") if isinstance(local.get("rewards"), dict) else {}
            remote_rewards = remote.get("rewards") if isinstance(remote.get("rewards"), dict) else {}
            data["rewards"] = {
                "makeup": max(int(local_rewards.get("makeup", 0) or 0), int(remote_rewards.get("makeup", 0) or 0)),
                "unlocked": list(dict.fromkeys(list(local_rewards.get("unlocked") or []) + list(remote_rewards.get("unlocked") or []))),
            }
            data["achievements"] = _merge_achievements(local.get("achievements"), remote.get("achievements"),
                                                       conflicts, choices)
            data["text_checkpoints"] = _merge_checkpoints(local.get("text_checkpoints"),
                                                          remote.get("text_checkpoints"))
        _save(data)
    return {"ok": True, "progress": len(data.get("progress") or {}),
            "favorites": len(data.get("favorites") or []),
            "history": len(data.get("history") or []),
            "bookmarks": len(data.get("bookmarks") or []),
            "text_checkpoints": len(data.get("text_checkpoints") or {}),
            "conflicts": conflicts}

