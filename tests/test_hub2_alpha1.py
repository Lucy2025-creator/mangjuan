# -*- coding: utf-8 -*-
"""5.0.0-alpha.1 内容中枢 2.0 集成测试。

覆盖：
- ensure_enabled 默认启用 / 自动迁移（书架、进度、书签、笔记、搜索历史、成就、来源偏好、外观设置）；
- 迁移前强制 zip + 原文件备份，迁移失败自动回退且不丢原 userdata.json；
- 重复初始化幂等；损坏数据库隔离；并发开关安全；
- 导出/导入包格式与版本校验，重复导入幂等，备份可恢复。

所有临时目录位于项目 .test-tmp/ 下的独立目录，不触碰真实 userdata.json / hub.sqlite3。
"""
import json
import shutil
import sys
import tempfile
import threading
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


class Hub2Alpha1Tests(unittest.TestCase):
    def setUp(self):
        TEST_TMP.mkdir(parents=True, exist_ok=True)
        self.root = Path(tempfile.mkdtemp(prefix="mj-hub2-", dir=TEST_TMP))
        self.saved = (storage.ROOT, storage.DB_PATH, storage.BACKUP_DIR, storage.PREFS_PATH,
                      sourcepack.PACK_DIR, sourcepack.CUSTOM_FILE, sourcepack.STATE_FILE,
                      userdata.PATH)
        storage.ROOT = self.root
        storage.DB_PATH = self.root / "hub.sqlite3"
        storage.BACKUP_DIR = self.root / "storage-backups"
        storage.PREFS_PATH = self.root / "source-prefs.json"
        sourcepack.PACK_DIR = self.root / "source-packs"
        sourcepack.CUSTOM_FILE = self.root / "custom.json"
        sourcepack.STATE_FILE = self.root / "state.json"
        userdata.PATH = self.root / "userdata.json"
        (self.root / "settings.json").write_text(
            json.dumps({"reader": {"theme": "dark"}, "personal": {"accent": "mint"}},
                       ensure_ascii=False), encoding="utf-8")
        (self.root / "reader-notes.json").write_text(json.dumps({
            "version": 1, "chapters": {"c" * 32: [{"id": "n1", "type": "note", "paragraph": 1,
                                                   "text": "x", "note": "测试批注",
                                                   "updated_at": 10}]}},
            ensure_ascii=False), encoding="utf-8")

    def tearDown(self):
        if storage.DB_PATH.exists():
            for suffix in ("", "-wal", "-shm"):
                Path(str(storage.DB_PATH) + suffix).unlink(missing_ok=True)
        (storage.ROOT, storage.DB_PATH, storage.BACKUP_DIR, storage.PREFS_PATH,
         sourcepack.PACK_DIR, sourcepack.CUSTOM_FILE, sourcepack.STATE_FILE,
         userdata.PATH) = self.saved
        shutil.rmtree(self.root, ignore_errors=True)

    # ---- 辅助 ----

    def _seed(self):
        for provider, url, page, count, title, series_url in SEED_PROGRESS:
            userdata.record_progress(provider, url, page, count, series=title, series_url=series_url)
        userdata.toggle_favorite({"url": "https://1kkk.com/1", "title": "作品A", "provider": "jisu"})
        userdata.record_search("海贼王")
        with userdata.LOCK:
            d = userdata._load()
            d["bookmarks"] = [{"id": "b1", "title": "作品A", "url": "https://1kkk.com/1", "page": 2,
                               "paragraph": 1, "text": "hello", "note": "书签", "updated_at": 50}]
            d["achievements"]["events"] = {"read": 5}
            userdata._save(d)

    def _counts(self):
        return storage.status()["counts"]

    # ---- 1. 默认启用 + 全对象迁移 ----

    def test_ensure_enabled_migrates_all_objects(self):
        self._seed()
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
        self.assertEqual(counts["achievement_events"], 1)
        self.assertEqual(counts["sources"], 1)
        self.assertEqual(storage.status()["integrity"], "ok")

        # 迁移后写入走 SQLite，原始 JSON 不被改写
        userdata.record_progress("wuqi", "https://x/c", 1, 9, series="作品C", series_url="https://x/c")
        after = userdata.export_data()
        self.assertEqual(len(after["progress"]), 3)
        self.assertEqual(set(json.loads(userdata.PATH.read_text(encoding="utf-8"))["progress"]),
                         set(before["progress"]))

        # 导出包覆盖全部对象（原始两条进度均在，新增第三条不影响既有数据）
        bundle = storage.export_package()
        self.assertEqual(bundle["format"], storage.PACKAGE_FORMAT)
        self.assertEqual(bundle["package_version"], storage.PACKAGE_VERSION)
        self.assertTrue(set(before["progress"]).issubset(set(bundle["userdata"]["progress"])))
        self.assertEqual(bundle["settings"]["reader"]["theme"], "dark")
        self.assertEqual(bundle["reader_notes"]["chapters"]["c" * 32][0]["id"], "n1")
        self.assertEqual(bundle["sources"][0]["id"], "jisu")

    # ---- 2. 迁移后一键回滚，JSON 完整恢复 ----

    def test_migrate_then_rollback_recovers_json(self):
        self._seed()
        before = userdata.export_data()
        storage.ensure_enabled(sources=SEED_SOURCE)
        userdata.record_progress("wuqi", "https://x/c", 1, 9, series="作品C", series_url="https://x/c")

        rolled = storage.rollback()
        self.assertTrue(rolled["ok"])
        self.assertFalse(storage.active())
        self.assertFalse(storage.DB_PATH.exists())
        self.assertTrue(any(storage.BACKUP_DIR.glob("rolledback-*.sqlite3")))

        restored = userdata.export_data()
        self.assertEqual(set(restored["progress"]), set(before["progress"]))
        self.assertEqual(restored["bookmarks"][0]["id"], "b1")
        self.assertEqual(restored["achievements"]["events"], {"read": 5})

    # ---- 3. 重复初始化幂等 ----

    def test_ensure_enabled_idempotent(self):
        self._seed()
        first = storage.ensure_enabled(sources=SEED_SOURCE)
        self.assertTrue(first["ok"])
        second = storage.ensure_enabled(sources=SEED_SOURCE)
        self.assertTrue(second["ok"])
        self.assertTrue(second["already"])

        counts = self._counts()
        self.assertEqual(counts["progress"], 2)
        self.assertEqual(counts["favorites"], 1)
        self.assertEqual(counts["bookmarks"], 1)
        self.assertEqual(counts["sources"], 1)
        # 第二次不应再生成新的迁移备份
        self.assertEqual(len(list(storage.BACKUP_DIR.glob("backup-*.zip"))), 1)

    # ---- 4. 损坏数据库隔离；损坏 JSON 原样保留 ----

    def test_corrupt_db_is_quarantined_without_touching_json(self):
        self._seed()
        before_bytes = userdata.PATH.read_bytes()
        storage.DB_PATH.write_bytes(b"this is not a sqlite database" * 8)

        result = storage.ensure_enabled(sources=SEED_SOURCE)
        self.assertTrue(result["ok"], result.get("error"))
        self.assertTrue(result["active"])
        self.assertTrue(result["quarantined"])
        self.assertTrue(any(storage.BACKUP_DIR.glob("corrupt-*.sqlite3")))

        counts = self._counts()
        self.assertEqual(counts["progress"], 2)
        self.assertEqual(counts["favorites"], 1)
        # 原始 JSON 字节未被改动
        self.assertEqual(userdata.PATH.read_bytes(), before_bytes)

    def test_corrupt_userdata_json_is_backed_up_not_destroyed(self):
        garbage = b"{not valid json !!!"
        userdata.PATH.write_bytes(garbage)
        result = storage.ensure_enabled()
        # 损坏 JSON 按空白结构兜底迁移；原文件字节必须原样保留
        self.assertTrue(result["ok"])
        self.assertEqual(userdata.PATH.read_bytes(), garbage)
        raw_dir = storage.BACKUP_DIR / result["raw_backup"]
        self.assertTrue((raw_dir / "userdata.json").is_file())
        self.assertEqual((raw_dir / "userdata.json").read_bytes(), garbage)
        self.assertTrue(storage.active())
        self.assertEqual(self._counts()["progress"], 0)

    # ---- 5. 并发开关安全 ----

    def test_concurrent_ensure_enabled_and_rollback(self):
        self._seed()
        errors = []
        results = []
        barrier = threading.Barrier(8)

        def worker():
            barrier.wait()
            try:
                results.append(storage.ensure_enabled(sources=SEED_SOURCE))
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)

        threads = [threading.Thread(target=worker) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertFalse(errors, [str(e) for e in errors])
        self.assertTrue(all(r["ok"] for r in results))
        self.assertTrue(storage.active())
        # 只有一次真正迁移；行数据不重复
        counts = self._counts()
        self.assertEqual(counts["progress"], 2)
        self.assertEqual(counts["favorites"], 1)
        self.assertEqual(counts["bookmarks"], 1)

        # 并发回滚：最终回到 JSON 模式，数据可恢复
        rollback_errors = []

        def rollback_worker():
            try:
                storage.rollback()
            except RuntimeError:
                pass
            except Exception as exc:  # noqa: BLE001
                rollback_errors.append(exc)

        rthreads = [threading.Thread(target=rollback_worker) for _ in range(4)]
        for t in rthreads:
            t.start()
        for t in rthreads:
            t.join()
        self.assertFalse(rollback_errors, [str(e) for e in rollback_errors])
        self.assertFalse(storage.active())
        restored = userdata.export_data()
        self.assertEqual(len(restored["progress"]), 2)
        self.assertEqual(restored["bookmarks"][0]["id"], "b1")

    # ---- 6. 导出/导入包：版本校验、幂等、跨目录恢复 ----

    def test_import_package_idempotent_version_check_and_restore(self):
        self._seed()
        storage.ensure_enabled(sources=SEED_SOURCE)

        bundle = storage.export_package()
        # 重复导入幂等
        first = storage.import_package(bundle)
        self.assertTrue(first["ok"])
        second = storage.import_package(bundle)
        self.assertTrue(second["ok"])
        counts = self._counts()
        self.assertEqual(counts["progress"], 2)
        self.assertEqual(counts["favorites"], 1)
        self.assertEqual(counts["bookmarks"], 1)
        self.assertEqual(counts["sources"], 1)

        # 版本不兼容被拒绝，且不改动本机数据
        bad = dict(bundle)
        bad["package_version"] = 99
        rejected = storage.import_package(bad)
        self.assertFalse(rejected["ok"])
        self.assertIn("版本", rejected["error"])
        self.assertEqual(self._counts()["progress"], 2)

        # 结构不正确被拒绝
        self.assertFalse(storage.import_package("not-a-dict")["ok"])
        self.assertFalse(storage.import_package(12345)["ok"])

        # zip / json 数据包落盘后可导入
        zip_path = self.root / "package.zip"
        json_path = self.root / "package.json"
        storage.export_package(path=zip_path)
        storage.export_package(path=json_path)
        third = storage.import_package(path=zip_path)
        self.assertTrue(third["ok"])
        fourth = storage.import_package(path=json_path)
        self.assertTrue(fourth["ok"])

        # 跨目录恢复：全新空目录导入后数据齐全
        other = Path(tempfile.mkdtemp(prefix="mj-hub2-restore-", dir=TEST_TMP))
        try:
            storage.ROOT = other
            storage.DB_PATH = other / "hub.sqlite3"
            storage.BACKUP_DIR = other / "storage-backups"
            userdata.PATH = other / "userdata.json"
            restored = storage.import_package(path=zip_path)
            self.assertTrue(restored["ok"])
            self.assertEqual(restored["progress"], 2)
            self.assertEqual(restored["favorites"], 1)
            self.assertEqual(restored["bookmarks"], 1)
            other_bundle = storage.export_package()
            self.assertEqual(other_bundle["settings"]["reader"]["theme"], "dark")
            self.assertEqual(other_bundle["reader_notes"]["chapters"]["c" * 32][0]["id"], "n1")
        finally:
            if storage.DB_PATH.exists():
                for suffix in ("", "-wal", "-shm"):
                    Path(str(storage.DB_PATH) + suffix).unlink(missing_ok=True)
            shutil.rmtree(other, ignore_errors=True)

    # ---- 7. 备份 zip 可逐文件恢复 ----

    def test_backup_zip_recoverable(self):
        self._seed()
        before_bytes = userdata.PATH.read_bytes()
        result = storage.ensure_enabled(sources=SEED_SOURCE)
        backup = storage.BACKUP_DIR / result["backup"]
        with zipfile.ZipFile(backup) as zf:
            archived = zf.read("userdata.json")
        self.assertEqual(archived, before_bytes)

        # 从备份回滚后字节一致
        storage.rollback(result["backup"])
        self.assertEqual(userdata.PATH.read_bytes(), before_bytes)


if __name__ == "__main__":
    unittest.main()
