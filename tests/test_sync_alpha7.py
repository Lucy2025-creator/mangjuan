# -*- coding: utf-8 -*-
"""5.0.0-alpha.7 账户同步：冲突结果明细、来源偏好保留、push 策略透传、旧端兼容。

覆盖：
- 默认导入不覆盖本机来源偏好；显式 apply_sources=True 才写入远端来源；
- 冲突结果 applied / skipped / conflict 计数明细，手动裁决后 skipped 归零；
- sync_push 回显冲突策略、零计数；非法策略回退 last_write_wins；
- 旧版明文包与不带新字段的请求仍可正常合并（向后兼容）。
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


class SyncAlpha7Base(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="mj-sync-a7-"))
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

    def _remote_bundle(self, page, updated, sources=None):
        return {"app": "mangjuan", "version": 2, "device": "peer0001",
                "userdata": {"progress": {"p1": {
                    "provider": "dm5", "url": "https://dm5.com/a", "series": "冲突作品",
                    "page": page, "count": 20, "updated": updated}},
                    "favorites": [], "history": [], "bookmarks": []},
                "settings": {}, "reader_notes": {},
                "sources": sources if sources is not None else [
                    {"id": "dm5", "name": "动漫屋", "home": "https://dm5.com", "enabled": True}]}


class SourcePrefsPreservedTests(SyncAlpha7Base):
    def test_default_import_keeps_local_source_prefs(self):
        storage._apply_sources([{"id": "jisu", "name": "极速漫画", "enabled": False}])
        result = account._apply_remote(self._remote_bundle(9, 150))
        self.assertTrue(result["ok"])
        self.assertTrue(result["source_prefs_preserved"])
        self.assertFalse(result["sources_applied"])
        rows = {r["id"]: r for r in storage._read_sources()}
        self.assertIn("jisu", rows)
        self.assertNotIn("dm5", rows)  # 远端来源默认不覆盖本机偏好
        self.assertFalse(rows["jisu"]["enabled"])

    def test_explicit_apply_sources_imports_remote(self):
        storage._apply_sources([{"id": "jisu", "name": "极速漫画", "enabled": False}])
        result = account._apply_remote(self._remote_bundle(9, 150), apply_sources=True)
        self.assertTrue(result["ok"])
        self.assertTrue(result["sources_applied"])
        self.assertFalse(result["source_prefs_preserved"])
        rows = {r["id"]: r for r in storage._read_sources()}
        self.assertIn("jisu", rows)
        self.assertIn("dm5", rows)
        self.assertTrue(rows["dm5"]["enabled"])

    def test_lan_accept_respects_apply_sources_flag(self):
        local_key = account._load()["sync_key"]
        code = account._pair_code(local_key)
        envelope = account.encrypt_bundle(self._remote_bundle(9, 150), local_key)
        accepted = account.lan_accept_envelope(envelope, code, apply_sources=True)
        self.assertTrue(accepted["ok"])
        self.assertTrue(accepted["sources_applied"])
        self.assertIn("dm5", {r["id"] for r in storage._read_sources()})


class ConflictBreakdownTests(SyncAlpha7Base):
    def test_conflict_counts_applied_skipped(self):
        self._local_progress(5, 200)
        result = account._apply_remote(self._remote_bundle(9, 150),
                                        conflict_policy="prefer_local")
        self.assertTrue(result["ok"])
        self.assertEqual(result["conflict"], 1)
        self.assertEqual(result["conflict_count"], 1)
        self.assertEqual(result["skipped"], 1)   # 仍待手动裁决
        self.assertEqual(result["applied"], 0)
        self.assertEqual(userdata.export_data()["progress"]["p1"]["page"], 5)

    def test_resolve_choice_zeros_skipped(self):
        self._local_progress(5, 200)
        bundle = self._remote_bundle(9, 150)
        account._apply_remote(bundle, conflict_policy="prefer_local")
        result = account.resolve_conflicts({"progress:p1": "remote"})
        self.assertTrue(result["ok"])
        self.assertEqual(result["conflict"], 1)
        self.assertEqual(result["skipped"], 0)
        self.assertEqual(result["applied"], 1)
        self.assertEqual(userdata.export_data()["progress"]["p1"]["page"], 9)

    def test_non_conflict_remote_row_applied(self):
        bundle = self._remote_bundle(9, 150)
        bundle["userdata"]["favorites"] = [{"url": "https://dm5.com/fav1", "title": "收藏"}]
        result = account._apply_remote(bundle)
        self.assertTrue(result["ok"])
        self.assertEqual(result["conflict"], 0)
        self.assertEqual(result["skipped"], 0)
        self.assertEqual(result["applied"], 2)  # 进度 + 收藏
        self.assertEqual(len(userdata.export_data()["favorites"]), 1)


class PushPolicyTests(SyncAlpha7Base):
    def test_push_echoes_policy_and_zero_counts(self):
        data = account._load()
        data["provider"] = "github"
        data["token"] = "test-token"
        account._save(data)
        bundle = self._remote_bundle(9, 150)
        with mock.patch.object(account, "_github_gist_push",
                               return_value={"id": "gid1", "url": "https://gist/x", "updated": ""}), \
             mock.patch.object(account, "_backup", return_value="bak.json"):
            result = account.sync_push(conflict_policy="prefer_remote", apply_sources=True)
        self.assertTrue(result["ok"])
        self.assertEqual(result["conflict_policy"], "prefer_remote")
        self.assertTrue(result["apply_sources"])
        self.assertEqual(result["applied"], 0)
        self.assertEqual(result["skipped"], 0)
        self.assertEqual(result["conflict"], 0)

    def test_invalid_policy_falls_back_lww(self):
        result = account._apply_remote(self._remote_bundle(9, 150), conflict_policy="bogus")
        self.assertEqual(result["conflict_policy"], "last_write_wins")

    def test_legacy_plaintext_bundle_still_accepted(self):
        self._local_progress(5, 200)
        legacy = {"app": "mangjuan", "version": 2, "device": "old",
                  "userdata": {"progress": {"p1": {"provider": "dm5", "url": "https://dm5.com/a",
                                                   "series": "旧包", "page": 9, "count": 20,
                                                   "updated": 150}}},
                  "settings": {}, "reader_notes": {}, "sources": []}
        result = account._apply_remote(legacy)
        self.assertTrue(result["ok"], result.get("error"))
        # LWW：本机更新时间更新，保留本机
        self.assertEqual(userdata.export_data()["progress"]["p1"]["page"], 5)

    def test_pull_threads_policy_and_apply_sources(self):
        self._local_progress(5, 200)
        data = account._load()
        data["provider"] = "github"
        data["token"] = "test-token"
        account._save(data)
        bundle = self._remote_bundle(9, 150)
        with mock.patch.object(account, "_github_gist_pull",
                               return_value=("gid1", {"app": "mangjuan"}, "https://gist/x")), \
             mock.patch.object(account, "decrypt_bundle", return_value=bundle):
            result = account.sync_pull(conflict_policy="prefer_remote", apply_sources=True)
        self.assertTrue(result["ok"])
        self.assertEqual(result["conflict_policy"], "prefer_remote")
        self.assertTrue(result["sources_applied"])
        self.assertEqual(userdata.export_data()["progress"]["p1"]["page"], 9)
        self.assertIn("dm5", {r["id"] for r in storage._read_sources()})


if __name__ == "__main__":
    unittest.main()
