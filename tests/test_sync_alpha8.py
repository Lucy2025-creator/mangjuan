# -*- coding: utf-8 -*-
"""5.0.0-alpha.8 跨端同步加固：边界字段、幂等、较新进度保留、策略持久化、向后兼容。

覆盖：
- storage.import_package 默认保留本机来源偏好；显式 apply_sources=True 才写入；
- 重复导入幂等（个人数据不产生重复行、计数稳定）；
- 跨端合并保留较新进度（LWW），旧修订号不覆盖本机；
- 非法 choices / 非法 bundle / 非法策略的容错；
- push 后 last_conflict_policy 落库并在 status 回显；
- 旧版明文包仍可合并。
"""
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import account  # noqa: E402
import reader2  # noqa: E402
import settings  # noqa: E402
import sourcepack  # noqa: E402
import storage  # noqa: E402
import userdata  # noqa: E402


class SyncAlpha8Base(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="mj-sync-a8-"))
        self.saved = (account.FILE, account.BACKUP_DIR, settings.FILE, userdata.PATH,
                      reader2.NOTES_FILE, storage.ROOT, storage.DB_PATH, storage.BACKUP_DIR,
                      storage.PREFS_PATH, sourcepack.STATE_FILE, sourcepack.CUSTOM_FILE)
        account.FILE = self.root / "account.json"
        account.BACKUP_DIR = self.root / "sync-backups"
        settings.FILE = self.root / "settings.json"
        userdata.PATH = self.root / "userdata.json"
        reader2.NOTES_FILE = self.root / "reader-notes.json"
        storage.ROOT = self.root
        storage.DB_PATH = self.root / "hub.sqlite3"
        storage.BACKUP_DIR = self.root / "storage-backups"
        storage.PREFS_PATH = self.root / "source-prefs.json"
        sourcepack.STATE_FILE = self.root / "state.json"
        sourcepack.CUSTOM_FILE = self.root / "custom.json"
        account._ensure_keys()
        reader2.reset_cache()

    def tearDown(self):
        (account.FILE, account.BACKUP_DIR, settings.FILE, userdata.PATH, reader2.NOTES_FILE,
         storage.ROOT, storage.DB_PATH, storage.BACKUP_DIR, storage.PREFS_PATH,
         sourcepack.STATE_FILE, sourcepack.CUSTOM_FILE) = self.saved
        reader2.reset_cache()
        shutil.rmtree(self.root, ignore_errors=True)

    def _local_progress(self, page, updated):
        with userdata.LOCK:
            data = userdata._load()
            data["progress"]["p1"] = {"provider": "jisu", "url": "https://1kkk.com/a",
                                       "series": "冲突作品", "page": page, "count": 20,
                                       "updated": updated}
            userdata._save(data)

    def _bundle(self, page, updated, sources=None, app="mangjuan", version=2):
        # 以真实导出包为骨架，确保 v2 校验和清单与分节哈希一致。
        base = storage.export_package()
        base["userdata"] = {"progress": {"p1": {
            "provider": "dm5", "url": "https://dm5.com/a", "series": "冲突作品",
            "page": page, "count": 20, "updated": updated}},
            "favorites": [], "history": [], "bookmarks": []}
        base["settings"] = {}
        base["reader_notes"] = {}
        base["sources"] = sources if sources is not None else [
            {"id": "dm5", "name": "动漫屋", "home": "https://dm5.com", "enabled": True}]
        base["app"] = app
        base["version"] = version
        base["manifest"] = storage._build_manifest(base)
        return base


class ImportPackageSourcesTests(SyncAlpha8Base):
    def test_default_import_preserves_local_source_prefs(self):
        storage._apply_sources([{"id": "jisu", "name": "极速漫画", "enabled": False}])
        result = storage.import_package(self._bundle(9, 150))
        self.assertTrue(result["ok"])
        self.assertFalse(result["sources_applied"])
        self.assertTrue(result["source_prefs_preserved"])
        rows = {r["id"]: r for r in storage._read_sources()}
        self.assertIn("jisu", rows)
        self.assertNotIn("dm5", rows)

    def test_explicit_apply_sources_imports_remote(self):
        storage._apply_sources([{"id": "jisu", "name": "极速漫画", "enabled": False}])
        result = storage.import_package(self._bundle(9, 150), apply_sources=True)
        self.assertTrue(result["ok"])
        self.assertTrue(result["sources_applied"])
        self.assertFalse(result["source_prefs_preserved"])
        rows = {r["id"]: r for r in storage._read_sources()}
        self.assertIn("dm5", rows)
        self.assertTrue(rows["dm5"]["enabled"])

    def test_activate_without_apply_sources_does_not_seed_remote(self):
        result = storage.import_package(self._bundle(9, 150), activate=True,
                                        apply_sources=False)
        self.assertTrue(result["ok"])
        self.assertFalse(result["sources_applied"])
        self.assertEqual({r["id"] for r in storage._read_sources()}, set())


class IdempotencyAndMergeTests(SyncAlpha8Base):
    def test_repeated_import_is_idempotent(self):
        bundle = self._bundle(9, 300.0)
        first = storage.import_package(bundle)
        second = storage.import_package(bundle)
        self.assertTrue(first["ok"] and second["ok"])
        progress = userdata.export_data()["progress"]
        self.assertEqual(len(progress), 1)
        self.assertEqual(progress["p1"]["page"], 9)

    def test_lww_keeps_newer_remote_progress(self):
        self._local_progress(5, 200.0)
        result = storage.import_package(self._bundle(9, 300.0), conflict_policy="last_write_wins")
        self.assertTrue(result["ok"])
        self.assertEqual(userdata.export_data()["progress"]["p1"]["page"], 9)

    def test_older_remote_does_not_overwrite_local(self):
        self._local_progress(5, 300.0)
        result = storage.import_package(self._bundle(9, 200.0), conflict_policy="last_write_wins")
        self.assertTrue(result["ok"])
        self.assertEqual(userdata.export_data()["progress"]["p1"]["page"], 5)

    def test_prefer_local_policy_keeps_local_on_conflict(self):
        self._local_progress(5, 200.0)
        result = storage.import_package(self._bundle(9, 300.0), conflict_policy="prefer_local")
        self.assertTrue(result["ok"])
        self.assertEqual(userdata.export_data()["progress"]["p1"]["page"], 5)


class BoundaryAndCompatTests(SyncAlpha8Base):
    def test_non_dict_choices_does_not_break_merge(self):
        self._local_progress(5, 200.0)
        result = storage.import_package(self._bundle(9, 300.0), choices="not-a-dict")
        self.assertTrue(result["ok"])
        self.assertEqual(result["conflict_policy"], "last_write_wins")

    def test_invalid_bundle_rejected_without_touching_local(self):
        self._local_progress(5, 200.0)
        rejected = storage.import_package({"foo": "bar"})
        self.assertFalse(rejected["ok"])
        self.assertTrue(rejected["error"])
        self.assertEqual(userdata.export_data()["progress"]["p1"]["page"], 5)

    def test_legacy_plaintext_bundle_still_merges(self):
        self._local_progress(5, 200.0)
        legacy = {"app": "mangjuan", "version": 2, "device": "old",
                  "userdata": {"progress": {"p1": {"provider": "dm5", "url": "https://dm5.com/a",
                                                   "series": "旧包", "page": 9, "count": 20,
                                                   "updated": 150.0}}},
                  "settings": {}, "reader_notes": {}, "sources": []}
        result = account._apply_remote(legacy)
        self.assertTrue(result["ok"], result.get("error"))
        self.assertEqual(userdata.export_data()["progress"]["p1"]["page"], 5)

    def test_unknown_policy_falls_back_to_lww(self):
        self._local_progress(5, 200.0)
        result = storage.import_package(self._bundle(9, 300.0), conflict_policy="bogus")
        self.assertEqual(result["conflict_policy"], "last_write_wins")

    def test_push_persists_last_conflict_policy(self):
        data = account._load()
        data["provider"] = "github"
        data["token"] = "test-token"
        account._save(data)
        with mock.patch.object(account, "_github_gist_push",
                               return_value={"id": "gid1", "url": "https://gist/x", "updated": ""}), \
             mock.patch.object(account, "_backup", return_value="bak.json"):
            result = account.sync_push(conflict_policy="prefer_remote")
        self.assertTrue(result["ok"])
        self.assertEqual(result["conflict_policy"], "prefer_remote")
        status = account.status()
        self.assertEqual(status["last_conflict_policy"], "prefer_remote")

    def test_sync_pull_records_policy(self):
        self._local_progress(5, 200.0)
        data = account._load()
        data["provider"] = "github"
        data["token"] = "test-token"
        account._save(data)
        with mock.patch.object(account, "_github_gist_pull",
                               return_value=("gid1", {"app": "mangjuan"}, "https://gist/x")), \
             mock.patch.object(account, "decrypt_bundle", return_value=self._bundle(9, 300.0)):
            result = account.sync_pull(conflict_policy="prefer_local")
        self.assertTrue(result["ok"])
        self.assertEqual(account.status()["last_conflict_policy"], "prefer_local")


if __name__ == "__main__":
    unittest.main()
