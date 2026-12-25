# -*- coding: utf-8 -*-
"""4.0.0 / 5.0.0 数据层：JSON → SQLite 迁移、自动备份、回滚、导出/导入与书架查询。

设计：
- 5.0.0-alpha.1：hub.sqlite3 默认启用入口 ensure_enabled()，首次使用且存在旧
  userdata.json 时自动迁移；迁移前强制生成可恢复备份（zip 包 + 原文件副本），
  迁移失败自动回退，原 userdata.json 不被改写。
- 5.0.0-alpha.2：导出/导入包带格式、版本号与 SHA-256 校验和（分节 + 整体载荷），
  导入前复核校验和，损坏/截断/不一致安全拒绝且不改动本机数据；包可导入新库
  （activate=True 先 ensure_enabled）或直接合入 JSON 模式；个人数据按条目级
  修订号 + 最后写入优先合并，支持手动裁决冲突。
- 激活后 userdata._load/_save 透明读写 SQLite，旧接口无需修改。
- 迁移前把 userdata.json / settings.json / reader-notes.json 和已有数据库打包备份；
  rollback() 还原 JSON 并把 SQLite 移到 storage-backups 留档，立即回到 JSON 模式。
- 导出/导入包兼容旧 account 同步包结构；旧版 v1 包无校验和时向后兼容放行。
"""
from __future__ import annotations

import hashlib
import hmac
import json
import math
import os
import shutil
import sqlite3
import threading
import time
import zipfile
from pathlib import Path

ROOT = Path(os.environ.get("MJ_ROOT") or Path(__file__).resolve().parent)
DB_PATH = ROOT / "hub.sqlite3"
BACKUP_DIR = ROOT / "storage-backups"
PREFS_PATH = ROOT / "source-prefs.json"


def _settings_path():
    return ROOT / "settings.json"


def _notes_path():
    return ROOT / "reader-notes.json"
LOCK = threading.RLock()
SCHEMA_VERSION = 1
PACKAGE_FORMAT = "manga-novel-hub"
PACKAGE_VERSION = 2
PACKAGE_SUPPORTED_VERSIONS = (1, 2)

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS works(
  id TEXT PRIMARY KEY, title TEXT NOT NULL DEFAULT '', aliases TEXT NOT NULL DEFAULT '[]',
  author TEXT NOT NULL DEFAULT '', lang TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT '',
  cover TEXT NOT NULL DEFAULT '', kind TEXT NOT NULL DEFAULT 'comic', updated REAL NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS editions(
  id TEXT PRIMARY KEY, work_id TEXT NOT NULL DEFAULT '', source TEXT NOT NULL DEFAULT '',
  source_name TEXT NOT NULL DEFAULT '', url TEXT NOT NULL DEFAULT '', title TEXT NOT NULL DEFAULT '',
  lang TEXT NOT NULL DEFAULT '', kind TEXT NOT NULL DEFAULT 'comic', extra TEXT NOT NULL DEFAULT '{}',
  updated REAL NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_editions_work ON editions(work_id);
CREATE TABLE IF NOT EXISTS sources(
  id TEXT PRIMARY KEY, name TEXT NOT NULL DEFAULT '', lang TEXT NOT NULL DEFAULT '',
  home TEXT NOT NULL DEFAULT '', enabled INTEGER NOT NULL DEFAULT 1, meta TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS chapters(
  id TEXT PRIMARY KEY, edition_id TEXT NOT NULL DEFAULT '', url TEXT NOT NULL DEFAULT '',
  title TEXT NOT NULL DEFAULT '', number REAL NOT NULL DEFAULT 0, read INTEGER NOT NULL DEFAULT 0,
  extra TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_chapters_edition ON chapters(edition_id);
CREATE TABLE IF NOT EXISTS progress(
  key TEXT PRIMARY KEY, work_id TEXT NOT NULL DEFAULT '', edition_id TEXT NOT NULL DEFAULT '',
  provider TEXT NOT NULL DEFAULT '', url TEXT NOT NULL DEFAULT '', page INTEGER NOT NULL DEFAULT 0,
  count INTEGER NOT NULL DEFAULT 0, title TEXT NOT NULL DEFAULT '', series TEXT NOT NULL DEFAULT '',
  series_url TEXT NOT NULL DEFAULT '', chapter_id TEXT NOT NULL DEFAULT '', seconds INTEGER NOT NULL DEFAULT 0,
  updated REAL NOT NULL DEFAULT 0, extra TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_progress_updated ON progress(updated DESC);
CREATE TABLE IF NOT EXISTS favorites(
  url TEXT PRIMARY KEY, work_id TEXT NOT NULL DEFAULT '', title TEXT NOT NULL DEFAULT '',
  provider TEXT NOT NULL DEFAULT '', image TEXT NOT NULL DEFAULT '', kind TEXT NOT NULL DEFAULT 'comic',
  added REAL NOT NULL DEFAULT 0, extra TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_favorites_added ON favorites(added DESC);
CREATE TABLE IF NOT EXISTS bookmarks(
  id TEXT PRIMARY KEY, work_id TEXT NOT NULL DEFAULT '', title TEXT NOT NULL DEFAULT '',
  url TEXT NOT NULL DEFAULT '', page INTEGER NOT NULL DEFAULT 0, paragraph INTEGER NOT NULL DEFAULT 0,
  text TEXT NOT NULL DEFAULT '', note TEXT NOT NULL DEFAULT '', color TEXT NOT NULL DEFAULT '',
  updated_at REAL NOT NULL DEFAULT 0, extra TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS achievement_events(
  event TEXT PRIMARY KEY, count INTEGER NOT NULL DEFAULT 0, updated REAL NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS search_history(
  query TEXT PRIMARY KEY, at REAL NOT NULL DEFAULT 0, extra TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS reader_notes(
  id TEXT PRIMARY KEY, chapter TEXT NOT NULL DEFAULT '', payload TEXT NOT NULL DEFAULT '{}',
  updated_at REAL NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_reader_notes_chapter ON reader_notes(chapter);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL DEFAULT '{}');
"""

COUNT_TABLES = ("works", "editions", "sources", "chapters", "progress", "favorites",
                "bookmarks", "achievement_events", "search_history", "reader_notes")


def _connect(path=None):
    target = Path(path or DB_PATH)
    target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(target), timeout=15, check_same_thread=False)
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
    except sqlite3.Error:
        try:
            conn.close()
        except sqlite3.Error:
            pass
        raise
    return conn


def _init(conn):
    conn.executescript(SCHEMA)
    conn.execute("INSERT OR IGNORE INTO meta(key, value) VALUES('schema_version', ?)", (str(SCHEMA_VERSION),))


def _meta_get(conn, key, default=""):
    row = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default


def _meta_set(conn, key, value):
    conn.execute("INSERT INTO meta(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                 (key, str(value)))


def active():
    """是否处于 SQLite 模式（数据库存在且未被回滚）。"""
    conn = None
    try:
        if not DB_PATH.is_file():
            return False
        conn = _connect()
        return _meta_get(conn, "active", "0") == "1"
    except sqlite3.Error:
        return False
    finally:
        if conn is not None:
            try:
                conn.close()
            except sqlite3.Error:
                pass


def _work_id(series_url, title, fallback=""):
    basis = (series_url or title or fallback or "").strip().lower()
    if not basis:
        return ""
    return "w-" + hashlib.sha1(basis.encode("utf-8")).hexdigest()[:16]


def _edition_id(provider, url, fallback=""):
    basis = (f"{provider}|{url}" if url else fallback or "").strip()
    if not basis:
        return ""
    return "e-" + hashlib.sha1(basis.encode("utf-8")).hexdigest()[:16]


def _j(value, default="{}"):
    try:
        return json.dumps(value, ensure_ascii=False)
    except (TypeError, ValueError):
        return default


def load_userdata():
    """从 SQLite 还原 userdata 字典（与 JSON 模式字段完全一致）。"""
    conn = _connect()
    try:
        data = {}
        extra_raw = _meta_get(conn, "userdata_extra", "")
        if extra_raw:
            try:
                data = json.loads(extra_raw)
            except ValueError:
                data = {}
        data["progress"] = {}
        for row in conn.execute("SELECT * FROM progress ORDER BY updated DESC"):
            data["progress"][row["key"]] = {
                "provider": row["provider"], "url": row["url"], "page": row["page"], "count": row["count"],
                "title": row["title"], "series": row["series"], "series_url": row["series_url"],
                "chapter_id": row["chapter_id"], "updated": row["updated"],
            }
        data["favorites"] = []
        for row in conn.execute("SELECT * FROM favorites ORDER BY added DESC"):
            item = {"title": row["title"], "url": row["url"], "provider": row["provider"],
                    "image": row["image"], "kind": row["kind"], "added": row["added"]}
            try:
                item.update({k: v for k, v in json.loads(row["extra"] or "{}").items() if k not in item})
            except ValueError:
                pass
            data["favorites"].append(item)
        data["history"] = []
        for row in conn.execute("SELECT * FROM search_history ORDER BY at DESC"):
            item = {"q": row["query"], "at": row["at"]}
            try:
                item.update({k: v for k, v in json.loads(row["extra"] or "{}").items() if k not in item})
            except ValueError:
                pass
            data["history"].append(item)
        data["bookmarks"] = []
        for row in conn.execute("SELECT * FROM bookmarks ORDER BY updated_at DESC"):
            item = {"id": row["id"], "title": row["title"], "url": row["url"], "page": row["page"],
                    "paragraph": row["paragraph"], "text": row["text"], "note": row["note"],
                    "color": row["color"], "updated_at": row["updated_at"]}
            try:
                item.update({k: v for k, v in json.loads(row["extra"] or "{}").items() if k not in item})
            except ValueError:
                pass
            data["bookmarks"].append(item)
        events = {row["event"]: row["count"] for row in conn.execute("SELECT event, count FROM achievement_events")}
        if "achievements" not in data or not isinstance(data["achievements"], dict):
            data["achievements"] = {"unlocked": {}, "seen": [], "events": {}}
        data["achievements"].setdefault("unlocked", {})
        data["achievements"].setdefault("seen", [])
        data["achievements"]["events"] = events
        checkpoints = data.get("text_checkpoints")
        data["text_checkpoints"] = checkpoints if isinstance(checkpoints, dict) else {}
        return data
    finally:
        conn.close()


def save_userdata(data):
    """写入 SQLite（单事务）。同时把作品/版本派生表同步到 works/editions。"""
    if not isinstance(data, dict):
        return
    now = time.time()
    with LOCK:
        conn = _connect()
        try:
            _init(conn)
            with conn:
                conn.execute("DELETE FROM progress")
                conn.execute("DELETE FROM favorites")
                conn.execute("DELETE FROM search_history")
                conn.execute("DELETE FROM bookmarks")
                conn.execute("DELETE FROM achievement_events")
                work_rows = {}
                edition_rows = {}
                for key, row in (data.get("progress") or {}).items():
                    if not isinstance(row, dict):
                        continue
                    wid = _work_id(row.get("series_url") or "", row.get("series") or "", row.get("title") or key)
                    eid = _edition_id(row.get("provider") or "", row.get("url") or "", key)
                    conn.execute(
                        "INSERT INTO progress(key, work_id, edition_id, provider, url, page, count, title, series,"
                        " series_url, chapter_id, seconds, updated, extra) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (key, wid, eid, row.get("provider") or "", row.get("url") or "", int(row.get("page") or 0),
                         int(row.get("count") or 0), row.get("title") or "", row.get("series") or "",
                         row.get("series_url") or "", row.get("chapter_id") or "",
                         int(row.get("seconds") or 0), float(row.get("updated") or 0), "{}"))
                    if wid:
                        work_rows[wid] = {"title": row.get("series") or row.get("title") or "",
                                          "kind": row.get("kind") or "comic", "updated": float(row.get("updated") or 0)}
                    if eid:
                        edition_rows[eid] = {"work_id": wid, "source": row.get("provider") or "",
                                             "url": row.get("url") or "", "title": row.get("title") or "",
                                             "kind": row.get("kind") or "comic",
                                             "updated": float(row.get("updated") or 0)}
                for row in data.get("favorites") or []:
                    if not isinstance(row, dict) or not (row.get("url") or "").strip():
                        continue
                    url = row["url"].strip()
                    wid = _work_id(url, row.get("title") or "", url)
                    eid = _edition_id(row.get("provider") or "", url, url)
                    known = {k: row[k] for k in row if k not in {"title", "url", "provider", "image", "kind", "added"}}
                    conn.execute(
                        "INSERT OR REPLACE INTO favorites(url, work_id, title, provider, image, kind, added, extra)"
                        " VALUES(?,?,?,?,?,?,?,?)",
                        (url, wid, row.get("title") or "", row.get("provider") or "", row.get("image") or "",
                         row.get("kind") or "comic", float(row.get("added") or 0), _j(known)))
                    work_rows.setdefault(wid, {"title": row.get("title") or "", "kind": row.get("kind") or "comic",
                                               "updated": float(row.get("added") or 0)})
                    edition_rows.setdefault(eid, {"work_id": wid, "source": row.get("provider") or "",
                                                  "url": url, "title": row.get("title") or "",
                                                  "kind": row.get("kind") or "comic",
                                                  "updated": float(row.get("added") or 0)})
                for row in data.get("history") or []:
                    if not isinstance(row, dict) or not (row.get("q") or "").strip():
                        continue
                    known = {k: row[k] for k in row if k not in {"q", "at"}}
                    conn.execute("INSERT OR REPLACE INTO search_history(query, at, extra) VALUES(?,?,?)",
                                 (row["q"].strip(), float(row.get("at") or 0), _j(known)))
                for row in data.get("bookmarks") or []:
                    if not isinstance(row, dict) or not row.get("id"):
                        continue
                    known = {k: row[k] for k in row if k not in {"id", "title", "url", "page", "paragraph",
                                                                 "text", "note", "color", "updated_at"}}
                    conn.execute(
                        "INSERT OR REPLACE INTO bookmarks(id, work_id, title, url, page, paragraph, text, note,"
                        " color, updated_at, extra) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                        (str(row["id"]), _work_id(row.get("url") or "", row.get("title") or ""),
                         row.get("title") or "", row.get("url") or "", int(row.get("page") or 0),
                         int(row.get("paragraph") or 0), row.get("text") or "", row.get("note") or "",
                         row.get("color") or "", float(row.get("updated_at") or row.get("updated") or 0), _j(known)))
                for event, count in ((data.get("achievements") or {}).get("events") or {}).items():
                    if isinstance(count, (int, float)):
                        conn.execute("INSERT OR REPLACE INTO achievement_events(event, count, updated) VALUES(?,?,?)",
                                     (str(event), int(count), now))
                for wid, info in work_rows.items():
                    conn.execute(
                        "INSERT INTO works(id, title, kind, updated) VALUES(?,?,?,?) "
                        "ON CONFLICT(id) DO UPDATE SET title=CASE WHEN excluded.title<>'' THEN excluded.title ELSE works.title END,"
                        " kind=excluded.kind, updated=MAX(works.updated, excluded.updated)",
                        (wid, info["title"], info["kind"], info["updated"]))
                for eid, info in edition_rows.items():
                    conn.execute(
                        "INSERT INTO editions(id, work_id, source, url, title, kind, updated) VALUES(?,?,?,?,?,?,?) "
                        "ON CONFLICT(id) DO UPDATE SET work_id=excluded.work_id, source=excluded.source,"
                        " url=excluded.url, title=CASE WHEN excluded.title<>'' THEN excluded.title ELSE editions.title END,"
                        " kind=excluded.kind, updated=MAX(editions.updated, excluded.updated)",
                        (eid, info["work_id"], info["source"], info["url"], info["title"], info["kind"], info["updated"]))
                extra = {key: data.get(key) for key in ("stats", "engagement", "rewards",
                                                        "text_checkpoints") if key in data}
                achievements = data.get("achievements") if isinstance(data.get("achievements"), dict) else {}
                extra["achievements"] = {"unlocked": achievements.get("unlocked") or {},
                                         "seen": achievements.get("seen") or []}
                _meta_set(conn, "userdata_extra", _j(extra))
                _meta_set(conn, "userdata_updated", now)
        finally:
            conn.close()


def _backup_zip():
    """打包备份现有 JSON 文件与数据库；返回 zip 文件名。"""
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    name = f"backup-{stamp}-{int(time.time() * 1000) % 1000:03d}.zip"
    target = BACKUP_DIR / name
    tmp = target.with_suffix(".tmp")
    files = []
    for candidate in (ROOT / "userdata.json", _settings_path(), _notes_path(),
                      ROOT / "account.json", DB_PATH):
        if candidate.is_file():
            files.append((candidate, candidate.name))
    with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for path, arc in files:
            zf.write(path, arc)
        zf.writestr("backup.json", json.dumps({"created": time.time(), "files": [a for _, a in files]},
                                              ensure_ascii=False))
    tmp.replace(target)
    try:
        backups = sorted(BACKUP_DIR.glob("backup-*.zip"), key=lambda p: p.stat().st_mtime, reverse=True)
        for old in backups[8:]:
            old.unlink(missing_ok=True)
    except OSError:
        pass
    return name


def _raw_backup():
    """原文件字节副本：与 zip 互为冗余，确保迁移前原始数据可逐文件恢复。

    返回备份目录名；没有任何可备份文件时返回空字符串。
    """
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    stamp = f"{time.strftime('%Y%m%d-%H%M%S')}-{int(time.time() * 1_000_000) % 1_000_000:06d}"
    raw_dir = BACKUP_DIR / f"raw-{stamp}"
    copied = []
    for candidate in (ROOT / "userdata.json", _settings_path(), _notes_path(), ROOT / "account.json"):
        if candidate.is_file():
            raw_dir.mkdir(parents=True, exist_ok=True)
            shutil.copy2(candidate, raw_dir / candidate.name)
            copied.append(candidate.name)
    return raw_dir.name if copied else ""


def _read_json(path, default):
    try:
        value = json.loads(Path(path).read_text(encoding="utf-8"))
        return value if isinstance(value, type(default)) else default
    except (OSError, ValueError):
        return default


def _quarantine_corrupt_db():
    """若已有数据库损坏，归档留档并清除旁证文件，绝不触碰 JSON 原文件。"""
    if not DB_PATH.is_file():
        return ""
    corrupt = True
    conn = None
    try:
        conn = sqlite3.connect(str(DB_PATH), timeout=5, check_same_thread=False)
        row = conn.execute("PRAGMA quick_check").fetchone()
        corrupt = not row or row[0] != "ok"
    except sqlite3.Error:
        corrupt = True
    finally:
        if conn is not None:
            try:
                conn.close()
            except sqlite3.Error:
                pass
    if not corrupt:
        return ""
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    archived = BACKUP_DIR / f"corrupt-{time.strftime('%Y%m%d-%H%M%S')}-{int(time.time() * 1_000_000) % 1_000_000:06d}.sqlite3"
    try:
        for suffix in ("-wal", "-shm"):
            side = Path(str(DB_PATH) + suffix)
            if side.exists():
                side.unlink(missing_ok=True)
        DB_PATH.replace(archived)
        return archived.name
    except OSError:
        # 损坏库无法移走时直接删除以便重建；JSON 原文件不受影响。
        try:
            DB_PATH.unlink(missing_ok=True)
        except OSError:
            pass
        return ""


def _do_migrate(sources, backup_name):
    """执行迁移主体：读取 JSON → 初始化 SQLite → 写入各对象表。"""
    data = _read_json(ROOT / "userdata.json", {})
    notes = _read_json(_notes_path(), {})
    settings_data = _read_json(_settings_path(), {})
    if not isinstance(data, dict) or not data:
        # 没有旧 userdata 时按空结构初始化，确保表齐全。
        data = {"progress": {}, "favorites": [], "history": [], "bookmarks": [],
                "stats": {"searches": 0, "reads": 0, "pages": 0, "seconds": 0, "daily": {}},
                "engagement": {"checkins": {}, "streak": 0, "last": "", "points": 0, "total_checkins": 0},
                "rewards": {"makeup": 0, "unlocked": []},
                "achievements": {"unlocked": {}, "seen": [], "events": {}}}
    conn = None
    try:
        conn = _connect()
        _init(conn)
        with conn:
            _meta_set(conn, "active", "1")
            _meta_set(conn, "migrated_at", time.time())
            _meta_set(conn, "backup", backup_name)
            _meta_set(conn, "package_version", PACKAGE_VERSION)
            conn.execute("DELETE FROM settings")
            for key, value in (settings_data or {}).items():
                conn.execute("INSERT OR REPLACE INTO settings(key, value) VALUES(?,?)",
                             (str(key), _j(value, "null")))
        # 入参来源偏好 + JSON 模式期间落盘的镜像偏好一并并入数据库，避免迁移丢偏好。
        prefs_rows = _read_prefs_json()
        merged = {row["id"]: row for row in prefs_rows}
        if isinstance(sources, list):
            for row in sources:
                clean = _normalize_source_row(row)
                if clean:
                    merged[clean["id"]] = clean
        with conn:
            _upsert_sources(conn, list(merged.values()))
        with conn:
            chapters = notes.get("chapters") if isinstance(notes, dict) else {}
            if isinstance(chapters, dict):
                for chapter, rows in chapters.items():
                    if not isinstance(rows, list):
                        continue
                    for row in rows:
                        if isinstance(row, dict) and row.get("id"):
                            conn.execute(
                                "INSERT OR REPLACE INTO reader_notes(id, chapter, payload, updated_at) VALUES(?,?,?,?)",
                                (f"{chapter}:{row['id']}", str(chapter), _j(row),
                                 float(row.get("updated_at") or row.get("created_at") or 0)))
    finally:
        if conn is not None:
            try:
                conn.close()
            except sqlite3.Error:
                pass
    save_userdata(data)
    _verify_migration(data)
    return data


def _verify_migration(data):
    """迁移后一致性复核：源端非空对象必须在库中可还原。

    对比进度键、收藏地址、历史查询、书签编号；源端有而库端全空即判定迁移失败，
    抛出异常由 ensure_enabled 自动回退，原 userdata.json 保持不变。
    """
    db = load_userdata()
    src_progress = data.get("progress") or {}
    db_progress = db.get("progress") or {}
    if src_progress and not set(src_progress).issubset(set(db_progress)):
        raise RuntimeError("迁移后进度数据不完整")
    src_favs = {r.get("url") for r in (data.get("favorites") or []) if isinstance(r, dict)}
    db_favs = {r.get("url") for r in (db.get("favorites") or []) if isinstance(r, dict)}
    if src_favs and not src_favs.issubset(db_favs):
        raise RuntimeError("迁移后收藏数据不完整")
    src_hist = {r.get("q") for r in (data.get("history") or []) if isinstance(r, dict)}
    db_hist = {r.get("q") for r in (db.get("history") or []) if isinstance(r, dict)}
    if src_hist and not src_hist.issubset(db_hist):
        raise RuntimeError("迁移后搜索历史不完整")
    src_bm = {str(r.get("id")) for r in (data.get("bookmarks") or []) if isinstance(r, dict)}
    db_bm = {str(r.get("id")) for r in (db.get("bookmarks") or []) if isinstance(r, dict)}
    if src_bm and not src_bm.issubset(db_bm):
        raise RuntimeError("迁移后书签数据不完整")


def migrate(sources=None, force=False):
    """迁移 JSON 数据到 SQLite。已有激活数据库且非 force 时直接返回当前状态。"""
    with LOCK:
        if active() and not force:
            return {"ok": True, "already": True, **status()}
        backup = _backup_zip()
        _raw_backup()
        _do_migrate(sources, backup)
        status_info = status()
        return {"ok": True, "backup": backup, **status_info}


def ensure_enabled(sources=None, force=False):
    """5.0.0-alpha.1 默认启用入口（幂等、线程安全）。

    - 已激活：直接返回状态，不重复迁移。
    - 首次使用：先归档损坏数据库，再强制生成 zip + 原文件备份，然后自动迁移；
      迁移过程中任何异常都会从刚生成的备份回退，原 userdata.json 保持字节不变。
    返回 {"ok": bool, "already": bool, "rolled_back": bool, ...状态/错误信息}。
    """
    with LOCK:
        if active() and not force:
            return {"ok": True, "already": True, "rolled_back": False, **status()}
        quarantined = _quarantine_corrupt_db()
        backup = _backup_zip()
        raw = _raw_backup()
        try:
            _do_migrate(sources, backup)
            return {"ok": True, "already": False, "rolled_back": False,
                    "backup": backup, "raw_backup": raw, "quarantined": quarantined,
                    **status()}
        except Exception as exc:  # noqa: BLE001 迁移失败必须自动回退，不能丢原文件
            try:
                rollback(backup)
            except Exception:  # noqa: BLE001 回滚失败时至少停用 SQLite，保留原始 JSON
                try:
                    conn = _connect()
                    with conn:
                        _meta_set(conn, "active", "0")
                    conn.close()
                except sqlite3.Error:
                    pass
            return {"ok": False, "already": False, "rolled_back": True,
                    "backup": backup, "raw_backup": raw, "quarantined": quarantined,
                    "error": f"{type(exc).__name__}: {exc}"}


def rollback(backup_name=None):
    """回滚到最近一次迁移前备份：还原 JSON 文件，停用并把 SQLite 移到 storage-backups。"""
    with LOCK:
        backups = sorted(BACKUP_DIR.glob("backup-*.zip"), key=lambda p: p.stat().st_mtime, reverse=True) \
            if BACKUP_DIR.is_dir() else []
        if not backups:
            raise RuntimeError("没有可回滚的迁移备份")
        target = next((p for p in backups if p.name == backup_name), backups[0]) if backup_name else backups[0]
        arc_map = {"userdata.json": ROOT / "userdata.json", "settings.json": _settings_path(),
                   "reader-notes.json": _notes_path(), "account.json": ROOT / "account.json"}
        restored = []
        with zipfile.ZipFile(target) as zf:
            names = set(zf.namelist())
            for arc, out in arc_map.items():
                if arc not in names:
                    continue
                data = zf.read(arc)
                tmp = out.with_suffix(out.suffix + ".tmp")
                tmp.write_bytes(data)
                tmp.replace(out)
                restored.append(arc)
        # 冗余兜底：zip 缺项时从最近的 raw 原文件副本恢复。
        for arc, out in arc_map.items():
            if arc in restored:
                continue
            raws = sorted(BACKUP_DIR.glob("raw-*"), key=lambda p: p.stat().st_mtime, reverse=True)
            for raw in raws:
                candidate = raw / arc
                if candidate.is_file():
                    shutil.copy2(candidate, out)
                    restored.append(arc)
                    break
        moved = ""
        if DB_PATH.is_file():
            BACKUP_DIR.mkdir(parents=True, exist_ok=True)
            archived = BACKUP_DIR / f"rolledback-{time.strftime('%Y%m%d-%H%M%S')}.sqlite3"
            try:
                for suffix in ("-wal", "-shm"):
                    side = Path(str(DB_PATH) + suffix)
                    if side.exists():
                        side.unlink(missing_ok=True)
                DB_PATH.replace(archived)
                moved = archived.name
            except OSError:
                # 无法移动时至少停用 SQLite 模式，让旧 JSON 立即生效。
                try:
                    conn = _connect()
                    with conn:
                        _meta_set(conn, "active", "0")
                    conn.close()
                except sqlite3.Error:
                    pass
        return {"ok": True, "backup": target.name, "restored": restored, "moved_db": moved,
                "active": active()}


def status():
    backups = []
    if BACKUP_DIR.is_dir():
        backups = [{"name": p.name, "size": p.stat().st_size, "modified": int(p.stat().st_mtime)}
                   for p in sorted(BACKUP_DIR.glob("backup-*.zip"), key=lambda p: p.stat().st_mtime, reverse=True)][:8]
    base = {"active": active(), "db_path": str(DB_PATH), "db_exists": DB_PATH.is_file(),
            "db_size": DB_PATH.stat().st_size if DB_PATH.is_file() else 0,
            "backups": backups, "schema_version": SCHEMA_VERSION}
    if not DB_PATH.is_file():
        return base
    try:
        conn = _connect()
        try:
            counts = {table: conn.execute(f"SELECT COUNT(*) c FROM {table}").fetchone()["c"]
                      for table in COUNT_TABLES}
            base.update({"counts": counts, "migrated_at": float(_meta_get(conn, "migrated_at", "0") or 0),
                         "integrity": conn.execute("PRAGMA quick_check").fetchone()[0]})
            base["migrated"] = bool(base["migrated_at"])
        finally:
            conn.close()
    except sqlite3.Error as exc:
        base["error"] = str(exc)
    return base


# ---- 内容中枢读写辅助（供 4.0 内容图谱/书架使用） ----

def upsert_work(work_id, *, title="", aliases=None, author="", lang="", status="", cover="", kind="comic"):
    with LOCK:
        conn = _connect()
        try:
            _init(conn)
            with conn:
                conn.execute(
                    "INSERT INTO works(id, title, aliases, author, lang, status, cover, kind, updated)"
                    " VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET"
                    " title=COALESCE(NULLIF(excluded.title,''), works.title),"
                    " aliases=excluded.aliases, author=COALESCE(NULLIF(excluded.author,''), works.author),"
                    " lang=COALESCE(NULLIF(excluded.lang,''), works.lang),"
                    " status=COALESCE(NULLIF(excluded.status,''), works.status),"
                    " cover=COALESCE(NULLIF(excluded.cover,''), works.cover),"
                    " kind=excluded.kind, updated=excluded.updated",
                    (work_id, title, _j(aliases or [], "[]"), author, lang, status, cover, kind, time.time()))
            return {"ok": True, "id": work_id}
        finally:
            conn.close()


def upsert_edition(edition_id, work_id, *, source="", source_name="", url="", title="", lang="", kind="comic", extra=None):
    with LOCK:
        conn = _connect()
        try:
            _init(conn)
            with conn:
                conn.execute(
                    "INSERT INTO editions(id, work_id, source, source_name, url, title, lang, kind, extra, updated)"
                    " VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET work_id=excluded.work_id,"
                    " source=excluded.source, source_name=excluded.source_name, url=excluded.url,"
                    " title=CASE WHEN excluded.title<>'' THEN excluded.title ELSE editions.title END,"
                    " lang=excluded.lang, kind=excluded.kind, extra=excluded.extra, updated=excluded.updated",
                    (edition_id, work_id, source, source_name, url, title, lang, kind, _j(extra or {}), time.time()))
            return {"ok": True, "id": edition_id}
        finally:
            conn.close()


def upsert_chapters(edition_id, chapters):
    """写入或更新某版本的章节表；返回写入数量。"""
    rows = [row for row in (chapters or []) if isinstance(row, dict) and (row.get("url") or row.get("title"))]
    with LOCK:
        conn = _connect()
        try:
            _init(conn)
            with conn:
                for index, row in enumerate(rows):
                    url = str(row.get("url") or "")
                    cid = str(row.get("id") or _edition_id(edition_id, url, f"{index}:{row.get('title') or ''}"))
                    conn.execute(
                        "INSERT INTO chapters(id, edition_id, url, title, number, read, extra) VALUES(?,?,?,?,?,?,?)"
                        " ON CONFLICT(id) DO UPDATE SET title=excluded.title, number=excluded.number,"
                        " read=MAX(chapters.read, excluded.read), extra=excluded.extra",
                        (cid, edition_id, url, str(row.get("title") or ""), float(row.get("number") or index),
                         1 if row.get("read") else 0,
                         _j({k: v for k, v in row.items() if k not in {"id", "url", "title", "number", "read"}})))
            return {"ok": True, "edition": edition_id, "count": len(rows)}
        finally:
            conn.close()


def list_shelf(limit=200, offset=0):
    """书架列表：进度按更新时间倒序，带收藏标记与作品身份。"""
    with LOCK:
        conn = _connect()
        try:
            _init(conn)
            favs = {row["url"] for row in conn.execute("SELECT url FROM favorites")}
            rows = conn.execute("SELECT * FROM progress ORDER BY updated DESC LIMIT ? OFFSET ?",
                                (int(limit), int(offset))).fetchall()
            items = []
            for row in rows:
                item = dict(row)
                item["favorited"] = row["url"] in favs
                items.append(item)
            total = conn.execute("SELECT COUNT(*) c FROM progress").fetchone()["c"]
            return {"items": items, "total": total}
        finally:
            conn.close()


def graph_neighbors(work_id):
    """内容图谱基础查询：返回作品及其所有版本/来源。"""
    with LOCK:
        conn = _connect()
        try:
            _init(conn)
            work = conn.execute("SELECT * FROM works WHERE id=?", (work_id,)).fetchone()
            if not work:
                return None
            editions = [dict(row) for row in conn.execute("SELECT * FROM editions WHERE work_id=?", (work_id,))]
            for edition in editions:
                edition["chapters"] = conn.execute("SELECT COUNT(*) c FROM chapters WHERE edition_id=?",
                                                   (edition["id"],)).fetchone()["c"]
            item = dict(work)
            item["aliases"] = _read_json_str(item.get("aliases"), [])
            item["editions"] = editions
            return item
        finally:
            conn.close()


def _read_json_str(raw, default):
    try:
        return json.loads(raw) if raw else default
    except ValueError:
        return default


# ---- 5.0.0-alpha.2 导出/导入包：版本校验、SHA-256 校验和、幂等、可恢复 ----

_EXPORT_SECTIONS = ("userdata", "settings", "reader_notes", "sources")


def _normalize_numbers(obj):
    """把整数值浮点归一为整数，保证浏览器 JSON 往返（0.0→0）不改变校验和。"""
    if isinstance(obj, bool):
        return obj
    if isinstance(obj, float) and math.isfinite(obj) and obj.is_integer():
        return int(obj)
    if isinstance(obj, dict):
        return {k: _normalize_numbers(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_normalize_numbers(v) for v in obj]
    return obj


def _legacy_canonical_bytes(obj):
    """alpha.4 及更早版本的确定性 JSON 字节（保留 0.0 与 0 的区别），用于向后兼容验签。"""
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _canonical_bytes(obj):
    """确定性 JSON 字节（键排序、无多余空白、整数浮点归一），供校验和计算与复核。"""
    return _legacy_canonical_bytes(_normalize_numbers(obj))


def _sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _hmac_hex(data: bytes, passphrase: str) -> str:
    return hmac.new(passphrase.encode("utf-8"), data, hashlib.sha256).hexdigest()


def _manifest_without_signature(manifest):
    return {k: v for k, v in manifest.items() if k != "signature"}


def _sign_manifest(manifest, passphrase):
    """对清单（不含签名字段）做 HMAC-SHA256；返回签名值。"""
    return _hmac_hex(_canonical_bytes(_manifest_without_signature(manifest)), passphrase)


def _build_manifest(bundle, passphrase=None):
    """为导出包生成 SHA-256 清单：分节哈希 + 整体载荷哈希。

    清单本身不计入载荷，避免自引用；导入时按同一规范化方式复核，
    发现截断/损坏/传输不一致即安全拒绝，不改动本机数据。
    提供 passphrase 时附加 HMAC-SHA256 签名（manifest.signature）。
    """
    sections = {}
    payload = {}
    for key in _EXPORT_SECTIONS:
        value = bundle.get(key)
        payload[key] = value
        sections[key] = _sha256_hex(_canonical_bytes(value))
    manifest = {"algorithm": "sha256", "sections": sections,
                "payload": _sha256_hex(_canonical_bytes(payload)),
                "built": time.time()}
    if passphrase:
        manifest["signature"] = {"algorithm": "hmac-sha256",
                                 "value": _sign_manifest(manifest, passphrase)}
    return manifest


def _verify_manifest(bundle, passphrase=None):
    """复核 v2 包校验和与可选 HMAC 签名。返回 (ok, error)。

    - 缺少/损坏清单：拒绝；
    - 任一分节或整体载荷哈希不一致：拒绝；
    - 清单带签名但未给 passphrase / 签名不匹配：拒绝；
    - 旧版 v1 包无清单时放行（向后兼容），调用方需知晓其未经校验和复核。
    """
    version = bundle.get("package_version", bundle.get("version"))
    try:
        major = int(version) if version is not None else 0
    except (TypeError, ValueError):
        return False, f"同步包版本号无效（version={version!r}）"
    if major < 2:
        return True, None
    manifest = bundle.get("manifest")
    if not isinstance(manifest, dict) or manifest.get("algorithm") != "sha256":
        return False, "数据包缺少校验和清单，拒绝导入"
    sections = manifest.get("sections") or {}
    payload = {}
    for key in _EXPORT_SECTIONS:
        value = bundle.get(key)
        payload[key] = value
        expected = sections.get(key)
        if expected is not None:
            accepted = {_sha256_hex(_canonical_bytes(value)), _sha256_hex(_legacy_canonical_bytes(value))}
            if expected not in accepted:
                return False, f"数据包校验和不一致（{key}），拒绝导入"
    if manifest.get("payload"):
        accepted_payload = {_sha256_hex(_canonical_bytes(payload)), _sha256_hex(_legacy_canonical_bytes(payload))}
        if manifest["payload"] not in accepted_payload:
            return False, "数据包整体校验和不一致，拒绝导入"
    signature = manifest.get("signature")
    if signature is not None:
        if not passphrase:
            return False, "数据包已签名但未提供校验口令，拒绝导入"
        expected = signature.get("value")
        actual = _sign_manifest(manifest, passphrase)
        if not hmac.compare_digest(str(expected or ""), actual):
            return False, "数据包签名校验失败，拒绝导入"
    return True, None


# ---- 5.0.0-alpha.1 导出/导入包（版本校验、幂等、可恢复） ----

def _read_userdata():
    """当前生效的个人数据：SQLite 优先，不可读时回退 JSON 文件。"""
    if active():
        try:
            return load_userdata()
        except sqlite3.Error:
            pass
    return _read_json(ROOT / "userdata.json", {})


def _read_settings():
    return _read_json(_settings_path(), {})


def _sanitize_export_settings(settings_data):
    """导出包脱敏：剔除 translate 块里的密钥真值，避免备份/同步包携带令牌。"""
    if not isinstance(settings_data, dict):
        return settings_data
    clean = dict(settings_data)
    tr = clean.get("translate")
    if isinstance(tr, dict):
        tr = dict(tr)
        tr.pop("api_key", None)
        clean["translate"] = tr
    return clean


def _read_notes():
    return _read_json(_notes_path(), {})


def _normalize_source_row(row):
    """规整来源偏好行；非法行返回 None。统一字段：id/name/lang/home/enabled/meta。"""
    if not isinstance(row, dict):
        return None
    source_id = str(row.get("id") or row.get("source") or "").strip()
    if not source_id:
        return None
    existing_meta = row.get("meta") if isinstance(row.get("meta"), dict) else {}
    meta = dict(existing_meta)
    for key, value in row.items():
        if key not in {"id", "source", "name", "lang", "home", "enabled", "meta"}:
            meta[key] = value
    return {"id": source_id, "name": str(row.get("name") or ""), "lang": str(row.get("lang") or ""),
            "home": str(row.get("home") or ""), "enabled": bool(row.get("enabled", True)),
            "meta": meta}


def _ledger_set_enabled(source_id, enabled):
    """把 hub 层偏好回写既有来源账本（state.json / custom.json），best-effort。

    仅在来源包模块可用时调用；失败不阻断 hub 合并，避免两套状态长期不一致。
    """
    try:
        import sourcepack  # noqa: PLC0415
        sourcepack.set_enabled(source_id, bool(enabled), pack=None)
    except Exception:  # noqa: BLE001
        pass


def _ledger_disabled_ids():
    """既有账本里被禁用的来源 id 集合；账本不可用时返回空集。"""
    try:
        import sourcepack  # noqa: PLC0415
        return set(sourcepack.disabled_ids())
    except Exception:  # noqa: BLE001
        return set()


def _read_prefs_json():
    """JSON 模式下的来源偏好镜像（独立于来源账本，仅存 hub 层启停/备注）。"""
    raw = _read_json(PREFS_PATH, {})
    rows = raw.get("sources") if isinstance(raw, dict) else raw
    if not isinstance(rows, list):
        return []
    normalized = []
    seen = set()
    for row in rows:
        clean = _normalize_source_row(row)
        if clean and clean["id"] not in seen:
            seen.add(clean["id"])
            normalized.append(clean)
    return normalized


def _write_prefs_json(rows):
    _write_json_atomic(PREFS_PATH, {"version": 1, "sources": rows}, indent=1)


def _write_json_atomic(path, value, indent=None):
    """原子写 JSON：临时文件 + replace，避免崩溃/断电留下半写坏文件。

    临时文件名带线程编号，Windows 下并发写同一文件不会共用同一个临时句柄。
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=indent), encoding="utf-8")
    last = None
    for attempt in range(6):
        try:
            tmp.replace(path)
            return
        except PermissionError as exc:  # noqa: PERF203 Windows 瞬时占用
            last = exc
            time.sleep(0.02 * (attempt + 1))
    if last is not None:
        raise last


def _upsert_sources(conn, sources):
    """按业务键 upsert 来源偏好（SQLite 模式）。返回写入行数。"""
    count = 0
    for row in sources:
        clean = _normalize_source_row(row)
        if not clean:
            continue
        conn.execute(
            "INSERT OR REPLACE INTO sources(id, name, lang, home, enabled, meta) VALUES(?,?,?,?,?,?)",
            (clean["id"], clean["name"], clean["lang"], clean["home"],
             1 if clean["enabled"] else 0, _j(clean["meta"], "{}")))
        count += 1
    return count


def _read_sources():
    disabled = _ledger_disabled_ids()
    if not active():
        rows = _read_prefs_json()
    else:
        conn = _connect()
        try:
            rows = [dict(row) for row in conn.execute(
                "SELECT id, name, lang, home, enabled, meta FROM sources")]
        finally:
            conn.close()
    for row in rows:
        if row.get("id") in disabled:
            row["enabled"] = False
    return rows


def export_package(path=None, sources=None, passphrase=None):
    """导出带格式与版本号的数据包。

    - path 为 None：返回 bundle 字典；
    - path 以 .zip 结尾：写入压缩包（内含 package.json 与原始 JSON 文件）；
    - 其他扩展名：写入纯 JSON 数据包。
    - passphrase 非空时为清单附加 HMAC-SHA256 签名；密钥不落盘、不写入包内。
    """
    data = _read_userdata()
    settings_data = _sanitize_export_settings(_read_settings())
    notes = _read_notes()
    sources_list = sources if isinstance(sources, list) else _read_sources()
    bundle = {
        "format": PACKAGE_FORMAT,
        "package_version": PACKAGE_VERSION,
        "app": "mangjuan",
        "version": PACKAGE_VERSION,
        "created": time.time(),
        "userdata": data,
        "settings": settings_data,
        "reader_notes": notes,
        "sources": sources_list,
    }
    bundle["manifest"] = _build_manifest(bundle, passphrase=passphrase)
    if not path:
        return bundle
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(target.suffix + ".tmp")
    if target.suffix.lower() == ".zip":
        with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("package.json", json.dumps(bundle, ensure_ascii=False))
            for arc, payload in (("userdata.json", json.dumps(data, ensure_ascii=False)),
                                 ("settings.json", json.dumps(settings_data, ensure_ascii=False)),
                                 ("reader-notes.json", json.dumps(notes, ensure_ascii=False))):
                zf.writestr(arc, payload)
    else:
        tmp.write_text(json.dumps(bundle, ensure_ascii=False), encoding="utf-8")
    tmp.replace(target)
    return {"ok": True, "path": str(target), "format": target.suffix.lstrip("."),
            "package_version": PACKAGE_VERSION}


def _validate_bundle(bundle, passphrase=None):
    """校验格式、版本与校验和/签名；返回 (remote_userdata, error)。"""
    if not isinstance(bundle, dict):
        return None, "同步包格式不正确"
    fmt = bundle.get("format")
    version = bundle.get("package_version", bundle.get("version"))
    if fmt:
        if fmt != PACKAGE_FORMAT and bundle.get("app") != "mangjuan":
            return None, "同步包格式不正确"
    else:
        # 兼容旧版无 format 的原始 userdata/包装对象，但拒绝任意无关字典（如 {"foo":"bar"}）。
        legacy_keys = {"userdata", "progress", "favorites", "bookmarks", "history",
                       "shelf", "settings", "notes", "reader_notes", "achievements",
                       "search_history", "sources"}
        if bundle.get("app") != "mangjuan" and not (legacy_keys & set(bundle.keys())):
            return None, "同步包格式不正确（缺少 format 标识）"
    if version is not None and version not in PACKAGE_SUPPORTED_VERSIONS:
        return None, f"同步包版本不兼容（version={version}）"
    if "userdata" in bundle and not isinstance(bundle["userdata"], dict):
        return None, "同步包里的个人数据格式不正确"
    ok, checksum_error = _verify_manifest(bundle, passphrase)
    if not ok:
        return None, checksum_error
    remote = bundle.get("userdata") if isinstance(bundle.get("userdata"), dict) else bundle
    if not isinstance(remote, dict):
        return None, "同步包里没有个人数据"
    return remote, None


def _notes_chapters(notes):
    """兼容 reader-notes.json 包装结构与旧 account 扁平笔记结构。"""
    if not isinstance(notes, dict):
        return {}
    return notes.get("chapters") if isinstance(notes.get("chapters"), dict) else notes


def _apply_settings(settings_data):
    """应用导入包设置：非密钥字段合入；本机密钥按“包内提供有效新值才采用，否则保留”。

    远端/备份包可能已脱敏（无 api_key）或携带旧令牌；导入不得把本机现有密钥清空，
    也不允许空占位/掩码串覆盖本机密钥。
    """
    if not isinstance(settings_data, dict):
        return
    local = _read_settings()
    merged = dict(local) if isinstance(local, dict) else {}
    local_tr = local.get("translate") if isinstance(local.get("translate"), dict) else {}
    incoming_tr = settings_data.get("translate")
    if isinstance(incoming_tr, dict):
        merged_tr = dict(local_tr)
        for key, value in incoming_tr.items():
            if key == "api_key":
                continue
            merged_tr[key] = value
        incoming_key = incoming_tr.get("api_key")
        if isinstance(incoming_key, str) and incoming_key.strip():
            merged_tr["api_key"] = incoming_key.strip()[:200]
        else:
            merged_tr["api_key"] = local_tr.get("api_key", "")
        merged["translate"] = merged_tr
    for key, value in settings_data.items():
        if key != "translate":
            merged[key] = value
    _write_json_atomic(_settings_path(), merged)
    if active():
        conn = _connect()
        try:
            with conn:
                for key, value in merged.items():
                    conn.execute("INSERT OR REPLACE INTO settings(key, value) VALUES(?,?)",
                                 (str(key), _j(value, "null")))
        finally:
            conn.close()


def _apply_notes(notes):
    chapters = _notes_chapters(notes)
    if not chapters:
        return
    _write_json_atomic(_notes_path(), {"version": 1, "chapters": chapters})
    if active():
        conn = _connect()
        try:
            with conn:
                for chapter, rows in chapters.items():
                    if not isinstance(rows, list):
                        continue
                    for row in rows:
                        if isinstance(row, dict) and row.get("id"):
                            conn.execute(
                                "INSERT OR REPLACE INTO reader_notes(id, chapter, payload, updated_at)"
                                " VALUES(?,?,?,?)",
                                (f"{chapter}:{row['id']}", str(chapter), _j(row),
                                 float(row.get("updated_at") or row.get("created_at") or 0)))
        finally:
            conn.close()


def _apply_sources(sources, *, deleted=False):
    """落盘来源偏好：SQLite 模式 upsert 入库；JSON 模式写入 source-prefs.json 镜像。

    两种模式都按业务键合并（同名 id 覆盖，保留其它字段），重复导入不产生重复行；
    导入包在未启用中枢时也不丢来源偏好，后续迁移自动并入数据库。
    偏好同时回写既有来源账本，避免 hub 镜像与 state.json 两套状态不一致。
    deleted=True（或行内 ``deleted=True``）时清除对应 hub 偏好与账本禁用标记。
    """
    if not isinstance(sources, list):
        return
    clean_rows = []
    for raw in sources:
        row = _normalize_source_row(raw)
        if not row:
            continue
        row_deleted = deleted or (isinstance(raw, dict) and raw.get("deleted"))
        if row_deleted:
            remove_source_pref(row["id"])
            continue
        clean_rows.append(row)
    if not clean_rows:
        return
    if active():
        conn = _connect()
        try:
            with conn:
                _upsert_sources(conn, clean_rows)
        finally:
            conn.close()
    else:
        existing = {row["id"]: row for row in _read_prefs_json()}
        for row in clean_rows:
            existing[row["id"]] = row
        _write_prefs_json(list(existing.values()))
    for row in clean_rows:
        _ledger_set_enabled(row["id"], row["enabled"])


def remove_source_pref(source_id):
    """删除某来源在 hub 层的偏好（镜像/数据库）；账本禁用标记一并清除。

    返回是否移除了已有偏好。
    """
    source_id = str(source_id or "").strip()
    if not source_id:
        return False
    removed = False
    if active():
        conn = _connect()
        try:
            with conn:
                cur = conn.execute("DELETE FROM sources WHERE id = ?", (source_id,))
                removed = cur.rowcount > 0
        finally:
            conn.close()
    else:
        rows = _read_prefs_json()
        kept = [row for row in rows if row["id"] != source_id]
        removed = len(kept) != len(rows)
        _write_prefs_json(kept)
    _ledger_set_enabled(source_id, True)
    return removed


def _remove_source_pref(source_id):
    remove_source_pref(source_id)


def import_package(bundle=None, merge=True, choices=None, path=None, activate=False,
                   passphrase=None, conflict_policy="last_write_wins", apply_sources=False):
    """导入数据包（幂等、冲突可裁决、校验和/签名复核）。

    - bundle：数据包字典；path：.zip / .json 数据包文件路径，二者二选一。
    - 格式/版本/校验和/签名校验失败返回 {"ok": False, "error": ...}，不改动本机数据。
    - activate=True：目标环境尚未启用 SQLite 时先 ensure_enabled，把包导入新库；
      默认 False，包按当前模式合入（SQLite 模式写库，JSON 模式写 userdata.json）。
    - passphrase：已签名包的校验口令；签名包缺口令/口令错误一律拒绝。
    - conflict_policy：last_write_wins（默认）/ prefer_local / prefer_remote。
    - apply_sources：默认 False，**不**把包里的来源偏好写入本机（保留本机偏好）；
      仅显式 True 时才 upsert 本机来源偏好。activate 分支也按同一语义：False 时
      不以包里来源播种新库。返回结果带 ``sources_applied`` / ``source_prefs_preserved``。
    - 个人数据合并复用 userdata.import_data（条目级修订号 + 冲突策略 + 手动裁决，
      choices 可逐项覆盖）；设置/笔记按业务键 upsert，重复导入不产生重复行。
    """
    if path is not None:
        target = Path(path)
        try:
            if target.suffix.lower() == ".zip":
                with zipfile.ZipFile(target) as zf:
                    if "package.json" not in zf.namelist():
                        return {"ok": False, "error": "数据包缺少 package.json 清单", "conflicts": []}
                    bundle = json.loads(zf.read("package.json").decode("utf-8"))
            else:
                bundle = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, ValueError, zipfile.BadZipFile, KeyError) as exc:
            return {"ok": False, "error": f"数据包读取失败：{type(exc).__name__}", "conflicts": []}
    remote, error = _validate_bundle(bundle, passphrase=passphrase)
    if error:
        return {"ok": False, "error": error, "conflicts": [], "checksum_verified": False}
    if conflict_policy not in {"last_write_wins", "prefer_local", "prefer_remote"}:
        conflict_policy = "last_write_wins"
    sources_applied = bool(apply_sources)
    # 整段导入串行化：并发导入会竞争 settings/notes/prefs 落盘文件，Windows 下
    # 无锁并发 replace 临时文件会抛 PermissionError 13。
    with LOCK:
        if activate and not active():
            seed_sources = bundle.get("sources") if apply_sources else []
            activation = ensure_enabled(sources=seed_sources)
            if not activation.get("ok"):
                return {"ok": False, "error": f"启用 SQLite 中枢失败：{activation.get('error')}",
                        "conflicts": [], "checksum_verified": True}
        import userdata as _userdata  # noqa: PLC0415
        result = _userdata.import_data(remote, merge=merge, choices=choices, policy=conflict_policy)
        if not result.get("ok"):
            result["checksum_verified"] = True
            result["sources_applied"] = sources_applied
            result["source_prefs_preserved"] = not sources_applied
            return result
        _apply_settings(bundle.get("settings"))
        _apply_notes(bundle.get("reader_notes"))
        if sources_applied:
            _apply_sources(bundle.get("sources"))
        result["package_version"] = PACKAGE_VERSION
        result["checksum_verified"] = True
        result["conflict_policy"] = conflict_policy
        result["sources_applied"] = sources_applied
        result["source_prefs_preserved"] = not sources_applied
        return result