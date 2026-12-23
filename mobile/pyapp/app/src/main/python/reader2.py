"""3.11.0 阅读器 2.0 后端：离线下载队列/配额/LRU 清理，以及小说批注、高亮、书签持久化。

离线章节独立打包到 offline/<chapter_id>.zip，不依赖原站也不占用图页临时缓存；
阅读接口优先从离线包读取，因此断网也能打开和翻页。
"""
import hashlib
import json
import os
import re
import threading
import time
import uuid
import zipfile
from pathlib import Path

ROOT = Path(os.environ.get("MJ_ROOT") or Path(__file__).resolve().parent)
OFFLINE_DIR = ROOT / "offline"
NOTES_FILE = ROOT / "reader-notes.json"
DEFAULT_QUOTA_MB = 1536
MAX_TASKS = 300
MAX_NOTE_CHARS = 4000
KEY_RE = re.compile(r"^[a-f0-9]{32}$")
CHAPTER_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,96}$")
COLORS = {"yellow", "green", "blue", "pink"}

_LOCK = threading.RLock()
_WAKE = threading.Event()
_STATE = {"jobs": {}, "order": [], "index": {}, "quota": DEFAULT_QUOTA_MB * 1024 * 1024,
          "loaded": False, "paused": False, "network": "wifi"}
_WORKER = None
_NOTES = None

# 网络模式：wifi=仅 Wi-Fi；cellular=移动网络；offline=离线；any=不按网络放行。
_NETWORK_MODES = {"wifi", "cellular", "offline", "any"}

# 离线队列优先级：high 先于 normal 先于 low；同优先级保持入队顺序。
_PRIORITY_RANK = {"high": 0, "normal": 1, "low": 2}
_PRIORITY_ALIASES = {"高": "high", "高优先级": "high", "high": "high",
                     "普通": "normal", "中": "normal", "normal": "normal",
                     "低": "low", "低优先级": "low", "low": "low"}

# 任务队列持久化字段（不含可重新推导的瞬态）
_QUEUE_FIELDS = ("id", "key", "provider", "url", "title", "series", "state", "done", "total",
                 "bytes", "error", "wifi_only", "priority", "attempts", "skipped",
                 "added_at", "updated_at")


def _normalize_priority(value):
    p = str(value or "normal").strip().lower()
    return _PRIORITY_ALIASES.get(p, "normal")


def _quota_bytes():
    return int(_STATE["quota"])


def _load_index():
    if _STATE["loaded"]:
        return
    _STATE["loaded"] = True
    meta = OFFLINE_DIR / "index.json"
    try:
        data = json.loads(meta.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    if isinstance(data, dict):
        items = data.get("items")
        if isinstance(items, dict):
            _STATE["index"] = {k: v for k, v in items.items() if KEY_RE.match(k) and isinstance(v, dict)}
        try:
            quota_mb = int(data.get("quota_mb") or DEFAULT_QUOTA_MB)
            _STATE["quota"] = max(64, min(32768, quota_mb)) * 1024 * 1024
        except (TypeError, ValueError):
            pass
    _load_queue()


def _save_index():
    try:
        OFFLINE_DIR.mkdir(parents=True, exist_ok=True)
        tmp = OFFLINE_DIR / "index.json.tmp"
        payload = {"quota_mb": round(_quota_bytes() / (1024 * 1024)), "items": _STATE["index"]}
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, OFFLINE_DIR / "index.json")
    except OSError:
        pass


def _save_queue():
    """把待办/失败任务落盘，跨重启续传；已完成章节以 index.json 为准。"""
    try:
        OFFLINE_DIR.mkdir(parents=True, exist_ok=True)
        rows = [{k: job.get(k) for k in _QUEUE_FIELDS}
                for job in _STATE["jobs"].values()
                if job.get("state") in {"queued", "running", "error", "cancelled"}]
        tmp = _queue_file().with_suffix(".tmp")
        tmp.write_text(json.dumps({"version": 1, "jobs": rows}, ensure_ascii=False, indent=1),
                       encoding="utf-8")
        os.replace(tmp, _queue_file())
    except OSError:
        pass


def _load_queue():
    """启动/重启后恢复任务队列。中断的运行任务回到 queued，临时分页包保留以便断点续传。"""
    queue_path = _queue_file()
    try:
        data = json.loads(queue_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    rows = data.get("jobs") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        return
    for row in rows:
        if not isinstance(row, dict) or not row.get("id") or not row.get("key"):
            continue
        if row["key"] in _STATE["index"]:
            continue  # 章节已离线完成，不重复入队
        job = dict(row)
        if job.get("state") == "running":
            job["state"] = "queued"
        job["priority"] = _normalize_priority(job.get("priority"))
        job.setdefault("attempts", 0)
        job.setdefault("skipped", 0)
        job.setdefault("error", "")
        _STATE["jobs"][job["id"]] = job
        if job["id"] not in _STATE["order"]:
            _STATE["order"].append(job["id"])


def _now():
    return round(time.time(), 3)


def _key(source, url):
    import reading
    return reading.chapter_id(source, url)


def _offline_path(key):
    if not KEY_RE.match(str(key or "")):
        raise ValueError("离线章节编号无效")
    return OFFLINE_DIR / f"{key}.zip"


def _queue_file():
    return OFFLINE_DIR / "queue.json"


def _job_public(job):
    return {k: job.get(k) for k in (
        "id", "key", "provider", "url", "title", "series", "state", "done", "total",
        "bytes", "error", "wifi_only", "priority", "attempts", "skipped", "added_at", "updated_at")}


def _active_for(key):
    for job in _STATE["jobs"].values():
        if job.get("key") == key and job.get("state") in {"queued", "running"}:
            return job
    return None


def enqueue(tasks):
    """把章节加入离线队列。

    tasks: [{source,url,title,series,wifi_only,priority}]。
    wifi_only 为 True 时表示该章节只应在 Wi-Fi 环境下载（端侧/桥接层据此放行）；
    priority 为 high/normal/low（兼容中文高/普通/低），缺省 normal。
    返回新任务列表。
    """
    _load_index()
    if not isinstance(tasks, list) or not tasks or len(tasks) > MAX_TASKS:
        raise ValueError(f"一次提供 1 至 {MAX_TASKS} 个章节")
    created = []
    with _LOCK:
        for raw in tasks:
            if not isinstance(raw, dict):
                raise ValueError("任务格式错误")
            source = str(raw.get("source") or "").strip()
            url = str(raw.get("url") or "").strip()
            if not source or not url.startswith(("http://", "https://")):
                raise ValueError("章节缺少来源或链接")
            wifi_only = bool(raw.get("wifi_only"))
            priority = _normalize_priority(raw.get("priority"))
            key = _key(source, url)
            existing = _STATE["index"].get(key)
            if existing and _offline_path(key).is_file():
                existing["last_access"] = _now()
                existing["wifi_only"] = wifi_only
                job = {"id": "done-" + key[:8], "key": key, "provider": source, "url": url,
                       "title": existing.get("title") or raw.get("title") or "",
                       "series": existing.get("series") or raw.get("series") or "",
                       "state": "done", "done": existing.get("count", 1), "total": existing.get("count", 1),
                       "bytes": existing.get("bytes", 0), "error": "", "wifi_only": wifi_only,
                       "priority": priority,
                       "attempts": 0, "skipped": 0,
                       "added_at": _now(), "updated_at": _now()}
                created.append(job)
                continue
            active = _active_for(key)
            if active:
                active["wifi_only"] = wifi_only
                active["priority"] = priority
                created.append(active)
                continue
            job = {"id": uuid.uuid4().hex[:10], "key": key, "provider": source, "url": url,
                   "title": str(raw.get("title") or "")[:200], "series": str(raw.get("series") or "")[:200],
                   "state": "queued", "done": 0, "total": 0, "bytes": 0, "error": "",
                   "wifi_only": wifi_only, "priority": priority, "attempts": 0, "skipped": 0,
                   "added_at": _now(), "updated_at": _now()}
            _STATE["jobs"][job["id"]] = job
            _STATE["order"].append(job["id"])
            if len(_STATE["order"]) > 200:
                for old in _STATE["order"][:-160]:
                    if _STATE["jobs"].get(old, {}).get("state") not in {"queued", "running"}:
                        _STATE["jobs"].pop(old, None)
                _STATE["order"] = _STATE["order"][-160:]
            created.append(job)
        _save_index()
        _save_queue()
    _ensure_worker()
    return [_job_public(job) for job in created]


def bulk_enqueue(tasks):
    """批量入队（按系列/多章）：去重合并，返回分类汇总。

    返回 {"queued": 本次新排队数, "existing": 已在队/下载中数, "done": 已离线数, "jobs": [...]}。
    同一章节重复提交不会产生重复任务。
    """
    with _LOCK:
        before = set(_STATE["jobs"])
    public = enqueue(tasks)
    with _LOCK:
        new_ids = set(_STATE["jobs"]) - before
    queued = sum(1 for job in public if job["id"] in new_ids and job["state"] == "queued")
    existing = sum(1 for job in public if job["id"] not in new_ids and job["state"] != "done")
    done = sum(1 for job in public if job["state"] == "done")
    return {"queued": queued, "existing": existing, "done": done, "jobs": public}


def pause():
    """全局暂停下载：队列里的任务不再被领取，运行中的任务完成当前页后停止。"""
    with _LOCK:
        _STATE["paused"] = True
    return {"ok": True, "paused": True}


def resume():
    """恢复下载并唤醒后台线程。"""
    with _LOCK:
        _STATE["paused"] = False
    _WAKE.set()
    return {"ok": True, "paused": False}


def is_paused():
    return bool(_STATE.get("paused"))


def set_network_mode(mode):
    """设置当前连接类型，供 wifi_only 任务判断是否放行（可测试注入）。

    mode: wifi / cellular / offline / any；非法值回退为 wifi。
    变更后唤醒后台线程重新排队。
    """
    mode = str(mode or "").strip().lower()
    if mode not in _NETWORK_MODES:
        mode = "wifi"
    with _LOCK:
        _STATE["network"] = mode
    _WAKE.set()
    return {"ok": True, "network": mode}


def network_mode():
    return str(_STATE.get("network") or "wifi")


def _network_allows(job):
    """wifi_only 任务只在 Wi-Fi/any 下放行；offline 模式一律不下载。"""
    mode = network_mode()
    if mode == "offline":
        return False
    if mode == "any":
        return True
    if mode == "wifi":
        return True
    # cellular：非 wifi_only 的任务允许，wifi_only 等待回 Wi-Fi。
    return not bool(job.get("wifi_only"))


def _waiting_network(job):
    """该任务是否因网络条件不满足而排队等待（不阻断其它任务）。"""
    return bool(job.get("wifi_only")) and network_mode() == "cellular"


def _next_job():
    with _LOCK:
        if _STATE.get("paused"):
            return None
        eligible = []
        for index, job_id in enumerate(_STATE["order"]):
            job = _STATE["jobs"].get(job_id)
            if not job or job.get("state") != "queued":
                continue
            if not _network_allows(job):
                continue
            rank = _PRIORITY_RANK.get(_normalize_priority(job.get("priority")), 1)
            eligible.append((rank, index, job))
        if not eligible:
            return None
        eligible.sort(key=lambda item: (item[0], item[1]))
        job = eligible[0][2]
        job["state"] = "running"
        job["updated_at"] = _now()
        return job
    return None


def _ensure_worker():
    global _WORKER
    _load_index()
    with _LOCK:
        if _WORKER is not None and _WORKER.is_alive():
            return
        _WORKER = threading.Thread(target=_worker_loop, name="mangjuan-offline", daemon=True)
        _WORKER.start()


def _worker_loop():
    while True:
        job = _next_job()
        if job is None:
            _WAKE.wait(2.0)
            _WAKE.clear()
            continue
        _run_job(job)


def _cancelled(job):
    return job.get("cancel") or job.get("state") == "cancelled"


PAGE_ATTEMPTS = 3


def _existing_pages(tmp):
    """续传：统计上次中断的临时包里已保存到第几页。"""
    if not tmp.is_file():
        return 0
    try:
        with zipfile.ZipFile(tmp) as book:
            names = [n for n in book.namelist() if re.fullmatch(r"p\d{4}\.img", n)]
        if not names:
            return 0
        return max(int(n[1:5]) for n in names) + 1
    except (OSError, zipfile.BadZipFile, ValueError):
        tmp.unlink(missing_ok=True)
        return 0


def _text_hash(text):
    """正文 SHA-256，用于整章保存后的完整性断点校验。"""
    return hashlib.sha256(str(text).encode("utf-8")).hexdigest()


def _existing_text(tmp):
    """读取临时包暂存正文；损坏/缺失返回 None。"""
    if not tmp.is_file():
        return None
    try:
        with zipfile.ZipFile(tmp) as book:
            return book.read("text.txt").decode("utf-8")
    except (OSError, KeyError, UnicodeDecodeError, zipfile.BadZipFile):
        tmp.unlink(missing_ok=True)
        return None


def _fetch_page(reader, key, index, provider, url):
    """单页下载失败时短退避重试；三次都失败才向上抛。"""
    last = None
    for attempt in range(PAGE_ATTEMPTS):
        try:
            return reader.image(key, index, source=provider, url=url)
        except Exception as exc:  # noqa: BLE001 - 网络抖动/临时解码错误都可重试
            last = exc
            time.sleep(0.05 * (attempt + 1))
    raise last


def _run_job(job):
    import providers as p
    import reading as r
    key = job["key"]
    tmp = OFFLINE_DIR / f"{key}.tmp"
    try:
        OFFLINE_DIR.mkdir(parents=True, exist_ok=True)
        item = r.manifest(job["provider"], job["url"])
        mode = item.get("mode")
        if mode == "chapters":
            raise p.SourceError("这是作品目录，请选择具体章节下载")
        title = item.get("title") or job.get("title") or ""
        series = item.get("series") or job.get("series") or ""
        if mode == "image":
            count = int(item.get("count") or 0)
            if not 1 <= count <= 500:
                raise p.SourceError("章节页数异常，无法离线保存")
            with _LOCK:
                job["total"] = count
                job["title"] = title[:200]
                job["series"] = series[:200]
                job["updated_at"] = _now()
            start = _existing_pages(tmp)
            if start > count:
                start = 0
            with _LOCK:
                job["skipped"] = start
            if start:
                with zipfile.ZipFile(tmp, "a", zipfile.ZIP_STORED, allowZip64=True) as book:
                    for index in range(start, count):
                        if _cancelled(job):
                            raise InterruptedError("已取消")
                        media, raw = _fetch_page(r, key, index, job["provider"], item.get("url") or job["url"])
                        book.writestr(f"p{index:04d}.img", media.encode("ascii") + b"\n" + raw)
                        with _LOCK:
                            job["done"] = index + 1
                            job["updated_at"] = _now()
            else:
                with zipfile.ZipFile(tmp, "w", zipfile.ZIP_STORED, allowZip64=True) as book:
                    for index in range(count):
                        if _cancelled(job):
                            raise InterruptedError("已取消")
                        media, raw = _fetch_page(r, key, index, job["provider"], item.get("url") or job["url"])
                        book.writestr(f"p{index:04d}.img", media.encode("ascii") + b"\n" + raw)
                        with _LOCK:
                            job["done"] = index + 1
                            job["updated_at"] = _now()
            with zipfile.ZipFile(tmp) as book:
                files = [[n, "image/*"] for n in sorted(
                    n for n in book.namelist() if re.fullmatch(r"p\d{4}\.img", n))]
            meta = dict(item)
            meta.update({"id": key, "provider": job["provider"], "url": job["url"],
                         "title": title, "series": series, "mode": "image", "count": count,
                         "files": files, "offline": True})
        elif mode == "text":
            text = str(item.get("text") or "")
            if not text.strip():
                raise p.SourceError("正文为空，无法离线保存")
            text_hash = _text_hash(text)
            existing_text = _existing_text(tmp)
            if existing_text is not None and _text_hash(existing_text) != text_hash:
                existing_text = None  # 上次暂存正文已变化，整章重抓
            if existing_text is None:
                with zipfile.ZipFile(tmp, "w", zipfile.ZIP_STORED, allowZip64=True) as book:
                    book.writestr("text.txt", text)
            with _LOCK:
                job["total"] = job["done"] = 1
                job["title"] = title[:200]
                job["series"] = series[:200]
            meta = dict(item)
            meta.update({"id": key, "provider": job["provider"], "url": job["url"],
                         "title": title, "series": series, "mode": "text", "count": 1,
                         "text_hash": text_hash, "offline": True})
        else:
            raise p.SourceError("暂不支持离线保存该类型章节")
        if _cancelled(job):
            raise InterruptedError("已取消")
        # 最终包从临时分页重建，避免追加写入产生重复 manifest 条目。
        target = _offline_path(key)
        with zipfile.ZipFile(tmp, "r") as src, \
                zipfile.ZipFile(target, "w", zipfile.ZIP_STORED, allowZip64=True) as out:
            for name in src.namelist():
                if name == "mangjuan.json":
                    continue
                out.writestr(name, src.read(name))
            out.writestr("mangjuan.json", json.dumps(meta, ensure_ascii=False))
        tmp.unlink(missing_ok=True)
        size = target.stat().st_size
        with _LOCK:
            _STATE["index"][key] = {
                "key": key, "provider": job["provider"], "url": job["url"], "title": title[:200],
                "series": series[:200], "mode": mode, "count": job["done"], "bytes": size,
                "wifi_only": bool(job.get("wifi_only")),
                "created_at": job.get("added_at") or _now(), "last_access": _now(),
            }
            job.update({"state": "done", "done": job["done"], "total": job["total"], "bytes": size,
                        "error": "", "updated_at": _now()})
            _save_index()
            _save_queue()
            _trim_lru(keep=key)
    except InterruptedError:
        with _LOCK:
            job.update({"state": "cancelled", "updated_at": _now()})
            _save_queue()
    except Exception as exc:  # noqa: BLE001
        # 失败时保留临时分页包，retry() 重新排队后从断点续传。
        with _LOCK:
            job.update({"state": "error", "error": str(exc)[:240] or type(exc).__name__, "updated_at": _now()})
            _save_queue()


def _files_size(path):
    try:
        return path.stat().st_size
    except OSError:
        return 0


def _active_keys():
    """正在排队/下载中的章节编号；LRU 配额淘汰不得删除这些任务对应的包。"""
    return {job["key"] for job in _STATE["jobs"].values()
            if job.get("state") in {"queued", "running"}}


def _trim_lru(keep=""):
    """超过配额时按最近使用时间淘汰已完成离线包。调用方需持有锁。

    排队/下载中的任务及其包一律保留，避免误删活跃任务。
    """
    limit = _quota_bytes()
    used = sum(int(row.get("bytes") or 0) for row in _STATE["index"].values())
    if used <= limit:
        return []
    active = _active_keys()
    removed = []
    rows = sorted(_STATE["index"].items(), key=lambda kv: float(kv[1].get("last_access") or 0))
    for key, row in rows:
        if used <= limit * 0.9:
            break
        if key == keep or key in active:
            continue
        try:
            _offline_path(key).unlink(missing_ok=True)
        except (OSError, ValueError):
            continue
        used -= int(row.get("bytes") or 0)
        _STATE["index"].pop(key, None)
        removed.append(key)
    if removed:
        _save_index()
    return removed


def status():
    _load_index()
    with _LOCK:
        jobs = [_job_public(_STATE["jobs"][i]) for i in reversed(_STATE["order"]) if i in _STATE["jobs"]]
        items = sorted(_STATE["index"].values(), key=lambda row: float(row.get("created_at") or 0), reverse=True)
        used = sum(int(row.get("bytes") or 0) for row in items)
        by_state = {}
        for job in jobs:
            by_state[job["state"]] = by_state.get(job["state"], 0) + 1
        skipped_pages = sum(int(job.get("skipped") or 0) for job in jobs)
        waiting_network = sum(1 for job in jobs
                              if job.get("state") == "queued" and _waiting_network(job))
        return {
            "quota": _quota_bytes(),
            "used": used,
            "count": len(items),
            "items": items[:120],
            "jobs": jobs[:80],
            "running": bool(_WORKER and _WORKER.is_alive()),
            "paused": bool(_STATE.get("paused")),
            "network": network_mode(),
            "waiting_network": waiting_network,
            "queued": by_state.get("queued", 0),
            "running_jobs": by_state.get("running", 0),
            "done_jobs": by_state.get("done", 0),
            "error_jobs": by_state.get("error", 0),
            "cancelled_jobs": by_state.get("cancelled", 0),
            "skipped_pages": skipped_pages,
        }


def cancel(job_id):
    with _LOCK:
        job = _STATE["jobs"].get(str(job_id or ""))
        if not job:
            return False
        if job.get("state") == "queued":
            job["state"] = "cancelled"
            job["updated_at"] = _now()
            _save_queue()
            return True
        if job.get("state") == "running":
            job["cancel"] = True
            _save_queue()
            return True
        return False


def delete_job(job_id):
    """彻底删除队列/失败/取消/运行中的任务并清理临时包，不保留任务记录。

    与 cancel 的区别：cancel 仅标记取消、可 retry；delete_job 从队列中彻底移除，
    并删除对应的临时分页/正文包。已完成的正式离线包由 remove/remove_many 管理。
    """
    _load_index()
    with _LOCK:
        job = _STATE["jobs"].get(str(job_id or ""))
        if not job:
            return False
        if job.get("state") == "running":
            job["cancel"] = True
        key = job.get("key")
        _STATE["jobs"].pop(job["id"], None)
        if job["id"] in _STATE["order"]:
            _STATE["order"].remove(job["id"])
        if key:
            try:
                (OFFLINE_DIR / f"{key}.tmp").unlink(missing_ok=True)
            except OSError:
                pass
        _save_queue()
    return True


def remove(key):
    _load_index()
    if not KEY_RE.match(str(key or "")):
        raise ValueError("离线章节编号无效")
    with _LOCK:
        row = _STATE["index"].pop(key, None)
        try:
            _offline_path(key).unlink(missing_ok=True)
        except OSError:
            pass
        _save_index()
        return row is not None


def remove_many(keys):
    """批量删除离线章节；返回成功删除的数量。非法编号自动跳过。"""
    _load_index()
    removed = 0
    with _LOCK:
        for raw in keys or []:
            key = str(raw or "")
            if not KEY_RE.match(key):
                continue
            if _STATE["index"].pop(key, None) is not None:
                removed += 1
            try:
                _offline_path(key).unlink(missing_ok=True)
            except OSError:
                pass
        if removed:
            _save_index()
    return removed


def remove_series(series):
    """按作品名整批清理离线章节；返回删除数量。"""
    _load_index()
    target = str(series or "").strip().lower()
    if not target:
        return 0
    removed = 0
    with _LOCK:
        for key in list(_STATE["index"]):
            row = _STATE["index"][key]
            if str(row.get("series") or "").strip().lower() == target:
                _STATE["index"].pop(key, None)
                removed += 1
                try:
                    _offline_path(key).unlink(missing_ok=True)
                except OSError:
                    pass
        if removed:
            _save_index()
    return removed


def retry(job_id):
    """把失败/取消的任务重新排队；保留已下载分页，下次从断点续传。

    返回重新排队后的任务公开信息；找不到任务返回 None。
    """
    _load_index()
    with _LOCK:
        job = _STATE["jobs"].get(str(job_id or ""))
        if not job:
            return None
        if job.get("state") in {"queued", "running", "done"}:
            return _job_public(job)
        if job.get("state") not in {"error", "cancelled"}:
            return None
        job["state"] = "queued"
        job["cancel"] = False
        job["error"] = ""
        job["attempts"] = int(job.get("attempts") or 0) + 1
        job["updated_at"] = _now()
        if job["id"] not in _STATE["order"]:
            _STATE["order"].append(job["id"])
        _save_queue()
    _ensure_worker()
    return _job_public(job)


def retry_all():
    """仅把失败/已取消的任务重新排队（不动已完成/排队/下载中的任务）。

    保留已下载分页用于断点续传。返回 {"retried": 数量, "jobs": [...]}。
    """
    _load_index()
    retried = []
    with _LOCK:
        for job in _STATE["jobs"].values():
            if job.get("state") not in {"error", "cancelled"}:
                continue
            job["state"] = "queued"
            job["cancel"] = False
            job["error"] = ""
            job["attempts"] = int(job.get("attempts") or 0) + 1
            job["updated_at"] = _now()
            if job["id"] not in _STATE["order"]:
                _STATE["order"].append(job["id"])
            retried.append(_job_public(job))
        if retried:
            _save_queue()
    _ensure_worker()
    return {"retried": len(retried), "jobs": retried}


def clear():
    _load_index()
    removed = 0
    with _LOCK:
        for key in list(_STATE["index"]):
            try:
                _offline_path(key).unlink(missing_ok=True)
                removed += 1
            except (OSError, ValueError):
                pass
            _STATE["index"].pop(key, None)
        # 清理索引丢失的孤儿离线包，避免占着配额却删不掉。
        try:
            for path in OFFLINE_DIR.glob("*.zip"):
                if KEY_RE.match(path.stem):
                    path.unlink(missing_ok=True)
                    removed += 1
        except OSError:
            pass
        _STATE["jobs"] = {}
        _STATE["order"] = []
        _save_index()
        _save_queue()
    return removed


def set_quota(mb):
    try:
        value = int(mb)
    except (TypeError, ValueError):
        raise ValueError("配额必须是整数（MB）") from None
    if not 64 <= value <= 32768:
        raise ValueError("离线配额范围 64 至 32768 MB")
    _load_index()
    with _LOCK:
        _STATE["quota"] = value * 1024 * 1024
        _save_index()
        removed = _trim_lru()
        return {"quota": _STATE["quota"], "evicted": removed}


def _parse_chapter_zip(path):
    if not path.is_file():
        return None
    try:
        with zipfile.ZipFile(path) as book:
            return json.loads(book.read("mangjuan.json"))
    except (OSError, KeyError, ValueError, zipfile.BadZipFile):
        return None


# ---- 文字章阅读断点（SQLite extra 持久化，底层在 userdata.py）----

def read_checkpoint(provider, url, series="", title=""):
    """读取文字章断点；无断点或底层不可用时返回 None，不影响章节打开。"""
    try:
        import userdata
        return userdata.read_text_checkpoint(
            str(provider or ""), str(url or ""), str(series or ""), str(title or ""))
    except Exception:  # noqa: BLE001
        return None


def record_checkpoint(provider, url, title="", series="", paragraph=0,
                      paragraph_count=0, text_hash=""):
    """保存文字章断点（paragraph 从 0 起）。底层不可用时降级为 ok=False。"""
    try:
        import userdata
        return userdata.record_text_checkpoint(
            str(provider or ""), str(url or ""), int(paragraph or 0),
            int(paragraph_count or 0), str(text_hash or ""),
            str(title or ""), str(series or ""))
    except Exception:  # noqa: BLE001
        return {"ok": False}


def drop_checkpoint(key):
    """读完或换章时删除断点；底层不可用时降级为 ok=False。"""
    try:
        import userdata
        return userdata.drop_text_checkpoint(str(key or ""))
    except Exception:  # noqa: BLE001
        return {"ok": False}


def _attach_checkpoint(item):
    """把文字章断点挂到离线章节 manifest；无断点章节 checkpoint 为 None。"""
    if not item:
        return item
    item["checkpoint"] = read_checkpoint(
        item.get("provider"), item.get("url"), item.get("series"), item.get("title"))
    return item


def chapter(source, url):
    """按来源+链接查离线章节；命中时返回带 offline/saved 标记的 manifest。"""
    try:
        key = _key(source, url)
        path = _offline_path(key)
        item = _parse_chapter_zip(path)
    except Exception:  # noqa: BLE001
        return None
    if not item:
        return None
    _load_index()
    with _LOCK:
        if key in _STATE["index"]:
            _STATE["index"][key]["last_access"] = _now()
            _save_index()
    item["id"] = key
    item["saved"] = True
    item["offline"] = True
    return _attach_checkpoint(item)


def chapter_by_key(key):
    try:
        item = _parse_chapter_zip(_offline_path(key))
    except ValueError:
        return None
    if item:
        item["id"] = key
        item["saved"] = True
        item["offline"] = True
    return _attach_checkpoint(item)


def image(key, page):
    """从离线包读取图页。未命中返回 None。"""
    try:
        path = _offline_path(key)
        if not path.is_file():
            return None
        index = int(page)
        if not 0 <= index <= 9999:
            return None
        with zipfile.ZipFile(path) as book:
            raw = book.read(f"p{index:04d}.img")
        head, _, body = raw.partition(b"\n")
        media = head.decode("ascii")
        if media.startswith("image/") and body:
            return media, body
    except (OSError, ValueError, KeyError, UnicodeDecodeError, zipfile.BadZipFile):
        return None
    return None


# ---- 小说批注 / 高亮 / 书签 ----

def _load_notes():
    global _NOTES
    if _NOTES is not None:
        return _NOTES
    _NOTES = {}
    try:
        data = json.loads(NOTES_FILE.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("chapters"), dict):
            _NOTES = {str(k): v for k, v in data["chapters"].items() if isinstance(v, list)}
    except (OSError, ValueError):
        pass
    return _NOTES


def _save_notes():
    data = {"version": 1, "chapters": _load_notes()}
    try:
        tmp = NOTES_FILE.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, NOTES_FILE)
    except OSError:
        pass


def _check_chapter_id(chapter_id):
    if not CHAPTER_RE.match(str(chapter_id or "")):
        raise ValueError("章节编号无效")
    return str(chapter_id)


def notes_list(chapter_id):
    chapter_id = _check_chapter_id(chapter_id)
    with _LOCK:
        rows = [dict(row) for row in _load_notes().get(chapter_id, [])]
    rows.sort(key=lambda row: (int(row.get("paragraph") or 0), float(row.get("created_at") or 0)))
    return rows


def add_note(chapter_id, payload):
    chapter_id = _check_chapter_id(chapter_id)
    if not isinstance(payload, dict):
        raise ValueError("批注格式错误")
    kind = str(payload.get("type") or "").strip()
    if kind not in {"bookmark", "highlight", "note"}:
        raise ValueError("批注类型必须是 bookmark/highlight/note")
    try:
        page = max(0, int(payload.get("page") or 0))
        paragraph = int(payload.get("paragraph") if payload.get("paragraph") is not None else -1)
    except (TypeError, ValueError):
        raise ValueError("位置参数错误") from None
    text = str(payload.get("text") or "")[:MAX_NOTE_CHARS]
    note = str(payload.get("note") or "")[:MAX_NOTE_CHARS]
    if kind == "note" and not note.strip():
        raise ValueError("批注内容不能为空")
    if kind == "highlight" and not text.strip():
        raise ValueError("高亮内容不能为空")
    color = str(payload.get("color") or "yellow")
    if color not in COLORS:
        color = "yellow"
    row = {"id": uuid.uuid4().hex[:12], "type": kind, "page": page, "paragraph": paragraph,
           "text": text, "note": note, "color": color, "created_at": _now(), "updated_at": _now()}
    with _LOCK:
        chapters = _load_notes()
        rows = chapters.setdefault(chapter_id, [])
        if len(rows) >= 2000:
            raise ValueError("这一章保存的批注过多")
        rows.append(row)
        _save_notes()
    return dict(row)


def update_note(chapter_id, note_id, payload):
    chapter_id = _check_chapter_id(chapter_id)
    if not isinstance(payload, dict):
        raise ValueError("批注格式错误")
    with _LOCK:
        rows = _load_notes().get(chapter_id, [])
        target = next((row for row in rows if row.get("id") == note_id), None)
        if not target:
            return None
        if "note" in payload:
            target["note"] = str(payload.get("note") or "")[:MAX_NOTE_CHARS]
        if "text" in payload:
            target["text"] = str(payload.get("text") or "")[:MAX_NOTE_CHARS]
        if payload.get("color") in COLORS:
            target["color"] = payload["color"]
        target["updated_at"] = _now()
        _save_notes()
        return dict(target)


def delete_note(chapter_id, note_id):
    chapter_id = _check_chapter_id(chapter_id)
    with _LOCK:
        rows = _load_notes().get(chapter_id, [])
        kept = [row for row in rows if row.get("id") != note_id]
        if len(kept) == len(rows):
            return False
        if kept:
            _load_notes()[chapter_id] = kept
        else:
            _load_notes().pop(chapter_id, None)
        _save_notes()
        return True


def export_notes():
    """3.12.0：导出全部批注/高亮/书签供多端同步（深拷贝，不含其他数据）。"""
    with _LOCK:
        return {chapter: [dict(row) for row in rows] for chapter, rows in _load_notes().items()}


def import_notes(chapters, choices=None):
    """按记录更新时间合并云端批注；同一 id 冲突时默认取 updated_at 更新的一份。
    choices: {conflict_id: 'local'|'remote'} 用于手动裁决。返回冲突列表与总数。
    """
    if not isinstance(chapters, dict):
        return {"ok": False, "conflicts": [], "count": 0}
    choices = choices if isinstance(choices, dict) else {}
    conflicts = []
    with _LOCK:
        local = _load_notes()
        total = 0
        for chapter, remote_rows in chapters.items():
            if not CHAPTER_RE.match(str(chapter or "")) or not isinstance(remote_rows, list):
                continue
            current = list(local.get(chapter) or [])
            by_id = {str(row.get("id")): dict(row) for row in current if isinstance(row, dict) and row.get("id")}
            order = [str(row.get("id")) for row in current if isinstance(row, dict) and row.get("id")]
            for raw in remote_rows:
                if not isinstance(raw, dict) or not raw.get("id"):
                    continue
                note_id = str(raw.get("id"))
                remote_row = dict(raw)
                local_row = by_id.get(note_id)
                if local_row is None:
                    by_id[note_id] = remote_row
                    order.append(note_id)
                    continue
                compare_keys = ("type", "page", "paragraph", "text", "note", "color")
                differs = any(str(local_row.get(k, "")) != str(remote_row.get(k, "")) for k in compare_keys)
                if differs:
                    cid = f"note:{chapter}:{note_id}"
                    local_ts = float(local_row.get("updated_at") or local_row.get("created_at") or 0)
                    remote_ts = float(remote_row.get("updated_at") or remote_row.get("created_at") or 0)
                    winner = choices.get(cid) or ("remote" if remote_ts > local_ts else "local")
                    conflicts.append({"id": cid, "kind": "note", "chapter": chapter,
                                      "label": f"批注 · {local_row.get('text') or local_row.get('note') or note_id}"[:80],
                                      "local": local_row, "remote": remote_row,
                                      "local_ts": local_ts, "remote_ts": remote_ts,
                                      "default": "remote" if remote_ts > local_ts else "local"})
                    if winner == "remote":
                        by_id[note_id] = remote_row
            merged_rows = [by_id[i] for i in order if i in by_id]
            if merged_rows:
                local[chapter] = merged_rows
                total += len(merged_rows)
            elif chapter in local:
                local.pop(chapter, None)
        _save_notes()
    return {"ok": True, "conflicts": conflicts, "count": total}


def replace_notes(chapters):
    """3.12.0：同步冲突裁决前把本机批注恢复到同步前快照。"""
    clean = {}
    if not isinstance(chapters, dict):
        return {"ok": False, "count": 0}
    for chapter, rows in chapters.items():
        if not CHAPTER_RE.match(str(chapter or "")) or not isinstance(rows, list):
            continue
        kept = [dict(row) for row in rows if isinstance(row, dict) and row.get("id")]
        if kept:
            clean[str(chapter)] = kept
    with _LOCK:
        local = _load_notes()
        local.clear()
        local.update(clean)
        _save_notes()
    return {"ok": True, "count": sum(len(rows) for rows in clean.values())}


def reset_cache():
    """测试辅助：重新载入索引与批注文件路径。"""
    global _WORKER, _NOTES
    with _LOCK:
        _STATE.update({"jobs": {}, "order": [], "index": {}, "loaded": False,
                       "paused": False, "network": "wifi"})
        _NOTES = None
        _WORKER = None
        _WAKE.set()