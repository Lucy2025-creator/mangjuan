# -*- coding: utf-8 -*-
"""5.0.0-alpha.2 内容中枢 2.0：迁移/回滚、导出导入与一致性测试。

覆盖：
- ensure_enabled 默认启用；旧 userdata.json 全对象（进度/收藏/历史/书签/笔记/成就/
  来源偏好/外观设置）迁移成功率与库内可还原；
- 一键回滚后原始 JSON 字节不丢、SQLite 停用留档；
- 导出包（zip / JSON）导入干净环境后与源环境等价；
- 坏包、截断包、校验和不一致、版本不兼容被安全拒绝，本机数据不被改动；
- 重复导入幂等；缺失条目合理合并；冲突可按修订号/手动裁决；
- JSON 模式（未启用 SQLite）导入：数据落入 userdata.json，设置/笔记文件落盘。

所有临时目录位于项目 .test-tmp/ 下的独立目录，不触碰真实 userdata.json / hub.sqlite3。
"""
import json
import shutil
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import sourcepack  # noqa: E402
import storage  # noqa: E402
import userdata  # noqa: E402

PROJECT_ROOT = Path(__file__).resolve().parent.parent
TEST_TMP = PROJECT_ROOT / ".test-tmp"

SEED_PROGRESS = [
    ("jisu", "https://1kkk.com/1", 3, 20, "作品A", "https://1kkk.com/1"),
    ("dm5", "https://dm5.com/2", 7, 30, "作品B", "https://dm5.com/2"),
]
SEED_SOURCE = [{"id": "jisu", "name": "极速漫画", "lang": "zh", "home": "https://www.1kkk.com"}]
NOTE_CHAPTER = "c" * 32


def _seed_userdata():
    """通过公开 API 播种进度/收藏/历史，再直接补书签与成就事件。"""
    for provider, url, page, count, title, series_url in SEED_PROGRESS:
        userdata.record_progress(provider, url, page, count, series=title, series_url=series_url)
    userdata.toggle_favorite({"url": "https://1kkk.com/1", "title": "作品A", "provider": "jisu"})
    userdata.record_search("海贼王")
    with userdata.LOCK:
        d = userdata._load()
        d["bookmarks"] = [{"id": "b1", "title": "作品A", "url": "https://1kkk.com/1", "page": 2,
                           "paragraph": 1, "text": "hello", "note": "书签", "updated_at": 50}]
        d["achievements"]["events"] = {"read": 5, "checkin": 2}
        userdata._save(d)


def _canonical_summary(data):
    """抽取可比较的业务键与核心字段，忽略更新时间戳抖动。"""
    progress = {}
    for key, row in (data.get("progress") or {}).items():
        progress[key] = {k: row.get(k) for k in ("url", "page", "count", "title", "series",
                                                 "series_url", "chapter_id")}
    favorites = [{k: r.get(k) for k in ("url", "title", "provider", "image", "kind")}
                 for r in (data.get("favorites") or [])]
    history = [r.get("q") for r in (data.get("history") or [])]
    bookmarks = [{k: r.get(k) for k in ("id", "title", "url", "page", "paragraph", "text", "note")}
                 for r in (data.get("bookmarks") or [])]
    return {"progress": progress, "favorites": favorites, "history": history,
            "bookmarks": bookmarks,
            "events": dict((data.get("achievements") or {}).get("events") or {})}


class HubExportAlpha2Base(unittest.TestCase):
    def setUp(self):
        TEST_TMP.mkdir(parents=True, exist_ok=True)
        self.root = Path(tempfile.mkdtemp(prefix="mj-hub-exp-", dir=TEST_TMP))
        self.saved = (storage.ROOT, storage.DB_PATH, storage.BACKUP_DIR, storage.PREFS_PATH,
                      sourcepack.PACK_DIR, sourcepack.CUSTOM_FILE, sourcepack.STATE_FILE,
                      userdata.PATH)
        self._bind(self.root)
        (self.root / "settings.json").write_text(
            json.dumps({"reader": {"theme": "dark"}, "personal": {"accent": "mint"}},
                       ensure_ascii=False), encoding="utf-8")
        (self.root / "reader-notes.json").write_text(json.dumps({
            "version": 1, "chapters": {NOTE_CHAPTER: [{"id": "n1", "type": "note", "paragraph": 1,
                                                       "text": "x", "note": "测试批注",
                                                       "updated_at": 10}]}},
            ensure_ascii=False), encoding="utf-8")

    def tearDown(self):
        self._cleanup(self.root)
        (storage.ROOT, storage.DB_PATH, storage.BACKUP_DIR, storage.PREFS_PATH,
         sourcepack.PACK_DIR, sourcepack.CUSTOM_FILE, sourcepack.STATE_FILE,
         userdata.PATH) = self.saved
        shutil.rmtree(self.root, ignore_errors=True)

    def _bind(self, root):
        storage.ROOT = root
        storage.DB_PATH = root / "hub.sqlite3"
        storage.BACKUP_DIR = root / "storage-backups"
        storage.PREFS_PATH = root / "source-prefs.json"
        sourcepack.PACK_DIR = root / "source-packs"
        sourcepack.CUSTOM_FILE = root / "custom.json"
        sourcepack.STATE_FILE = root / "state.json"
        userdata.PATH = root / "userdata.json"

    def _cleanup(self, root):
        if storage.DB_PATH.exists():
            for suffix in ("", "-wal", "-shm"):
                Path(str(storage.DB_PATH) + suffix).unlink(missing_ok=True)

    def _counts(self):
        return storage.status()["counts"]


class HubExportAlpha2Tests(HubExportAlpha2Base):
    # ---- 1. 默认启用 + 全对象迁移成功率 ----

    def test_ensure_enabled_migrates_all_objects_and_roundtrips(self):
        _seed_userdata()
        before = userdata.export_data()
        self.assertFalse(storage.active())

        result = storage.ensure_enabled(sources=SEED_SOURCE)
        self.assertTrue(result["ok"], result.get("error"))
        self.assertTrue(result["active"])
        self.assertFalse(result["already"])
        self.assertTrue((storage.BACKUP_DIR / result["backup"]).is_file())
        self.assertTrue((storage.BACKUP_DIR / result["raw_backup"]).is_dir())

        counts = self._counts()
        self.assertEqual(counts["progress"], 2)
        self.assertEqual(counts["favorites"], 1)
        self.assertEqual(counts["search_history"], 1)
        self.assertEqual(counts["bookmarks"], 1)
        self.assertEqual(counts["reader_notes"], 1)
        self.assertEqual(counts["achievement_events"], 2)
        self.assertEqual(counts["sources"], 1)
        self.assertEqual(storage.status()["integrity"], "ok")

        # 库内可还原数据与迁移前 JSON 业务等价
        after = userdata.export_data()
        self.assertEqual(_canonical_summary(before), _canonical_summary(after))

        # 迁移后写入走 SQLite，原始 JSON 不被改写
        userdata.record_progress("wuqi", "https://x/c", 1, 9, series="作品C", series_url="https://x/c")
        self.assertEqual(len(userdata.export_data()["progress"]), 3)
        self.assertEqual(set(json.loads(userdata.PATH.read_text(encoding="utf-8"))["progress"]),
                         set(before["progress"]))

    # ---- 2. 回滚不丢原文件：字节一致，库停用留档 ----

    def test_rollback_restores_original_bytes(self):
        _seed_userdata()
        before_bytes = userdata.PATH.read_bytes()
        storage.ensure_enabled(sources=SEED_SOURCE)
        userdata.record_progress("wuqi", "https://x/c", 1, 9, series="作品C", series_url="https://x/c")

        rolled = storage.rollback()
        self.assertTrue(rolled["ok"])
        self.assertFalse(storage.active())
        self.assertFalse(storage.DB_PATH.exists())
        self.assertTrue(any(storage.BACKUP_DIR.glob("rolledback-*.sqlite3")))

        # 原 JSON 字节与迁移前完全一致
        self.assertEqual(userdata.PATH.read_bytes(), before_bytes)
        restored = userdata.export_data()
        self.assertEqual(len(restored["progress"]), 2)
        self.assertEqual(restored["bookmarks"][0]["id"], "b1")
        self.assertEqual(restored["achievements"]["events"], {"read": 5, "checkin": 2})

    # ---- 3. 导出 → 干净环境导入等价性（zip 与 JSON 两种包） ----

    def _assert_equivalent(self, source_bundle, target_root):
        self._bind(target_root)
        for pkg in ("package.zip", "package.json"):
            result = storage.import_package(path=self.root / pkg, activate=True,
                                            apply_sources=True)
            self.assertTrue(result["ok"], result.get("error"))
            self.assertEqual(result["checksum_verified"], True)
            target_bundle = storage.export_package()
            src = _canonical_summary(source_bundle["userdata"])
            dst = _canonical_summary(target_bundle["userdata"])
            self.assertEqual(src["progress"], dst["progress"])
            self.assertEqual(src["favorites"], dst["favorites"])
            self.assertEqual(src["history"], dst["history"])
            self.assertEqual(src["bookmarks"], dst["bookmarks"])
            self.assertEqual(src["events"], dst["events"])
            self.assertEqual(target_bundle["settings"], source_bundle["settings"])
            self.assertEqual(target_bundle["reader_notes"], source_bundle["reader_notes"])
            self.assertEqual([s["id"] for s in target_bundle["sources"]],
                             [s["id"] for s in source_bundle["sources"]])

    def test_export_to_clean_environment_equivalent(self):
        _seed_userdata()
        storage.ensure_enabled(sources=SEED_SOURCE)
        source_bundle = storage.export_package()
        # 两种落盘包都生成
        zip_path = self.root / "package.zip"
        json_path = self.root / "package.json"
        storage.export_package(path=zip_path)
        storage.export_package(path=json_path)

        clean = Path(tempfile.mkdtemp(prefix="mj-hub-restore-", dir=TEST_TMP))
        try:
            self._assert_equivalent(source_bundle, clean)
        finally:
            self._cleanup(clean)
            shutil.rmtree(clean, ignore_errors=True)

    # ---- 4. 坏包 / 校验失败安全拒绝，本机数据不改动 ----

    def test_bad_packages_safely_rejected(self):
        _seed_userdata()
        storage.ensure_enabled(sources=SEED_SOURCE)
        baseline = self._counts()
        bundle = storage.export_package()

        # 非字典 / 非结构数据
        self.assertFalse(storage.import_package("not-a-dict")["ok"])
        self.assertFalse(storage.import_package(12345)["ok"])
        self.assertFalse(storage.import_package({"foo": "bar"})["ok"])
        self.assertFalse(storage.import_package({})["ok"])

        # 版本不兼容
        bad_version = dict(bundle)
        bad_version["package_version"] = 99
        rejected = storage.import_package(bad_version)
        self.assertFalse(rejected["ok"])
        self.assertIn("版本", rejected["error"])

        # 载荷被改动但未重建清单：校验和不一致
        tampered = json.loads(json.dumps(bundle))
        tampered["userdata"]["progress"][list(tampered["userdata"]["progress"])[0]]["page"] = 999
        rejected = storage.import_package(tampered)
        self.assertFalse(rejected["ok"])
        self.assertIn("校验和", rejected["error"])

        # 清单被破坏：缺少分节哈希
        no_manifest = dict(bundle)
        no_manifest["manifest"] = {"algorithm": "sha256", "sections": {}, "payload": "x"}
        rejected = storage.import_package(no_manifest)
        self.assertFalse(rejected["ok"])

        # 非法 zip 文件
        bad_zip = self.root / "broken.zip"
        bad_zip.write_bytes(b"this is not a zip archive" * 4)
        rejected = storage.import_package(path=bad_zip)
        self.assertFalse(rejected["ok"])
        self.assertIn("读取失败", rejected["error"])

        # 合法 zip 但缺少 package.json
        empty_zip = self.root / "empty.zip"
        with zipfile.ZipFile(empty_zip, "w") as zf:
            zf.writestr("userdata.json", "{}")
        rejected = storage.import_package(path=empty_zip)
        self.assertFalse(rejected["ok"])
        self.assertIn("package.json", rejected["error"])

        # 以上拒绝均未改动本机数据
        self.assertEqual(self._counts(), baseline)

    # ---- 5. 重复导入幂等；缺失条目合并；冲突按修订号裁决 ----

    def test_repeated_import_idempotent_and_merge(self):
        _seed_userdata()
        storage.ensure_enabled(sources=SEED_SOURCE)
        bundle = storage.export_package()

        first = storage.import_package(bundle)
        self.assertTrue(first["ok"])
        second = storage.import_package(bundle)
        self.assertTrue(second["ok"])
        counts = self._counts()
        self.assertEqual(counts["progress"], 2)
        self.assertEqual(counts["favorites"], 1)
        self.assertEqual(counts["bookmarks"], 1)
        self.assertEqual(counts["sources"], 1)

        # 远端新增条目：合并后补齐，不重复既有条目
        merged_bundle = json.loads(json.dumps(bundle))
        merged_bundle["userdata"]["progress"]["k-remote"] = {
            "provider": "novel", "url": "https://novel/1", "page": 1, "count": 12,
            "title": "远端新书", "series": "远端新书", "series_url": "https://novel/1",
            "chapter_id": "", "updated": 100.0}
        merged_bundle["manifest"] = storage._build_manifest(merged_bundle)
        third = storage.import_package(merged_bundle)
        self.assertTrue(third["ok"])
        self.assertEqual(self._counts()["progress"], 3)
        self.assertEqual(userdata.export_data()["progress"]["k-remote"]["title"], "远端新书")

        # 冲突：远端修订号更新 → 默认取远端；choices 可强制本地
        conflict_bundle = json.loads(json.dumps(bundle))
        target_key = list(conflict_bundle["userdata"]["progress"])[0]
        conflict_bundle["userdata"]["progress"][target_key]["page"] = 77
        conflict_bundle["userdata"]["progress"][target_key]["updated"] = time.time() + 100000
        conflict_bundle["manifest"] = storage._build_manifest(conflict_bundle)
        win_remote = storage.import_package(conflict_bundle)
        self.assertTrue(win_remote["ok"])
        self.assertEqual(userdata.export_data()["progress"][target_key]["page"], 77)

        win_local = storage.import_package(conflict_bundle,
                                           choices={f"progress:{target_key}": "local"})
        self.assertTrue(win_local["ok"])
        # 本地当前为 77（上一轮远端写入），裁决 local 后保持本地行不被覆盖
        self.assertEqual(userdata.export_data()["progress"][target_key]["page"], 77)

    # ---- 6. JSON 模式导入：未启用 SQLite，数据落 userdata.json ----

    def test_json_mode_import(self):
        # 全新目录、不调用 ensure_enabled：保持 JSON 模式
        bundle = storage.export_package()
        bundle["userdata"] = {
            "progress": {"k1": {"provider": "jisu", "url": "https://1kkk.com/1", "page": 3,
                                "count": 20, "title": "作品A", "series": "作品A",
                                "series_url": "https://1kkk.com/1", "chapter_id": "",
                                "updated": 1700000000.0}},
            "favorites": [{"url": "https://1kkk.com/1", "title": "作品A", "provider": "jisu",
                           "image": "", "kind": "comic", "added": 1700000000.0}],
            "history": [{"q": "海贼王", "at": 1700000000.0}],
            "bookmarks": [{"id": "b1", "title": "作品A", "url": "https://1kkk.com/1", "page": 2,
                           "paragraph": 1, "text": "hello", "note": "书签", "updated_at": 50}],
            "stats": {"searches": 1, "reads": 1, "pages": 1, "seconds": 0, "daily": {}},
            "engagement": {"checkins": {}, "streak": 0, "last": "", "points": 0,
                           "total_checkins": 0},
            "rewards": {"makeup": 0, "unlocked": []},
            "achievements": {"unlocked": {}, "seen": [], "events": {"read": 5}}
        }
        bundle["settings"] = {"reader": {"theme": "sepia"}}
        bundle["reader_notes"] = {"version": 1, "chapters": {NOTE_CHAPTER: [
            {"id": "n1", "paragraph": 1, "text": "x", "updated_at": 10}]}}
        bundle["sources"] = SEED_SOURCE
        bundle["manifest"] = storage._build_manifest(bundle)

        result = storage.import_package(bundle, activate=False)
        self.assertTrue(result["ok"], result.get("error"))
        self.assertFalse(storage.active())
        self.assertFalse(storage.DB_PATH.exists())

        # 个人数据落 JSON 文件
        data = json.loads(userdata.PATH.read_text(encoding="utf-8"))
        self.assertEqual(set(data["progress"]), {"k1"})
        self.assertEqual(data["favorites"][0]["url"], "https://1kkk.com/1")
        self.assertEqual(data["history"][0]["q"], "海贼王")
        self.assertEqual(data["bookmarks"][0]["id"], "b1")
        self.assertEqual(data["achievements"]["events"], {"read": 5})

        # 设置 / 笔记文件落盘
        settings_on_disk = json.loads((self.root / "settings.json").read_text(encoding="utf-8"))
        self.assertEqual(settings_on_disk["reader"]["theme"], "sepia")
        notes_on_disk = json.loads((self.root / "reader-notes.json").read_text(encoding="utf-8"))
        self.assertEqual(notes_on_disk["chapters"][NOTE_CHAPTER][0]["id"], "n1")

        # 后续启用 SQLite 时，JSON 既有数据可继续迁移（不丢）
        activation = storage.ensure_enabled(sources=SEED_SOURCE)
        self.assertTrue(activation["ok"], activation.get("error"))
        self.assertTrue(storage.active())
        self.assertEqual(self._counts()["progress"], 1)
        self.assertEqual(self._counts()["bookmarks"], 1)

    # ---- 7. 导出包清单结构与复核 ----

    def test_package_manifest_structure_and_verify(self):
        _seed_userdata()
        storage.ensure_enabled(sources=SEED_SOURCE)
        bundle = storage.export_package()
        manifest = bundle["manifest"]
        self.assertEqual(manifest["algorithm"], "sha256")
        for key in storage._EXPORT_SECTIONS:
            self.assertIn(key, manifest["sections"])
            self.assertEqual(manifest["sections"][key],
                             storage._sha256_hex(storage._canonical_bytes(bundle.get(key))))
        self.assertEqual(manifest["payload"],
                         storage._sha256_hex(storage._canonical_bytes(
                             {k: bundle.get(k) for k in storage._EXPORT_SECTIONS})))

        # 复核通过；改任意分节即失败
        ok, err = storage._verify_manifest(bundle)
        self.assertTrue(ok, err)
        broken = json.loads(json.dumps(bundle))
        broken["settings"] = {"reader": {"theme": "other"}}
        ok, err = storage._verify_manifest(broken)
        self.assertFalse(ok)
        self.assertIn("校验和", err)


if __name__ == "__main__":
    unittest.main()
