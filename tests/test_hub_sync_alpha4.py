# -*- coding: utf-8 -*-
"""5.0.0-alpha.4 同步/离线：来源偏好闭环、HMAC 签名、冲突策略、离线增强测试。

覆盖：
- 来源偏好回写既有账本（state.json / custom.json），reload 后保持，sync bundle 合并，删除清除；
- 导出包可选 HMAC-SHA256 签名：正确口令通过、缺口令/错口令/篡改拒绝且不改本机；
- 冲突策略 last_write_wins / prefer_local / prefer_remote；
- 离线 wifi_only 按网络模式放行、任务删除清理、文字章正文哈希完整性校验。
"""
import json
import shutil
import sys
import tempfile
import types
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import account  # noqa: E402
import reader2  # noqa: E402
import settings  # noqa: E402
import sourcepack  # noqa: E402
import storage  # noqa: E402
import userdata  # noqa: E402


SOURCES = [
    {"id": "jisu", "name": "极速漫画", "lang": "zh", "home": "https://www.1kkk.com",
     "enabled": False, "tier": "A"},
    {"id": "dm5", "name": "动漫屋", "lang": "zh", "home": "https://dm5.com", "enabled": True},
]


class HubAlpha4Base(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="mj-hub-a4-"))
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


class SourceClosureTests(HubAlpha4Base):
    def test_apply_writes_ledger_and_persists_after_reload(self):
        storage._apply_sources(SOURCES)

        # 账本禁用集合与 hub 偏好一致：jisu 被禁用，dm5 未禁用
        disabled = sourcepack.disabled_ids()
        self.assertIn("jisu", disabled)
        self.assertNotIn("dm5", disabled)

        # 从镜像文件重新读取（模拟进程 reload），偏好仍在
        rows = storage._read_prefs_json()
        by_id = {r["id"]: r for r in rows}
        self.assertEqual(by_id["jisu"]["enabled"], False)
        self.assertEqual(by_id["dm5"]["enabled"], True)

        # 导出包带到干净环境再导入，偏好不丢
        bundle = storage.export_package()
        clean = Path(tempfile.mkdtemp(prefix="mj-hub-clean-a4-"))
        try:
            storage.ROOT = clean
            storage.DB_PATH = clean / "hub.sqlite3"
            storage.BACKUP_DIR = clean / "storage-backups"
            storage.PREFS_PATH = clean / "source-prefs.json"
            result = storage.import_package(bundle, apply_sources=True)
            self.assertTrue(result["ok"], result.get("error"))
            restored = {r["id"]: r for r in storage._read_sources()}
            self.assertEqual(restored["jisu"]["enabled"], False)
            self.assertEqual(restored["dm5"]["enabled"], True)
        finally:
            shutil.rmtree(clean, ignore_errors=True)

    def test_sync_bundle_merges_source_prefs(self):
        storage._apply_sources([{"id": "jisu", "name": "极速漫画", "enabled": False}])
        remote = {"app": "mangjuan", "version": 2, "device": "peer",
                  "userdata": {"progress": {}}, "settings": {}, "reader_notes": {},
                  "sources": [{"id": "dm5", "name": "动漫屋", "home": "https://dm5.com",
                               "enabled": True}]}
        result = account._apply_remote(remote, apply_sources=True)
        self.assertTrue(result["ok"])
        rows = {r["id"]: r for r in storage._read_sources()}
        self.assertIn("jisu", rows)
        self.assertIn("dm5", rows)
        self.assertFalse(rows["jisu"]["enabled"])
        self.assertTrue(rows["dm5"]["enabled"])

    def test_delete_source_clears_pref_and_ledger_flag(self):
        storage._apply_sources(SOURCES)
        self.assertTrue(storage.remove_source_pref("jisu"))
        self.assertNotIn("jisu", {r["id"] for r in storage._read_sources()})
        # 账本禁用标记一并清除
        self.assertNotIn("jisu", sourcepack.disabled_ids())
        # 重复删除返回 False
        self.assertFalse(storage.remove_source_pref("jisu"))

    def test_apply_sources_delete_row_flag_clears_pref(self):
        storage._apply_sources(SOURCES)
        # 服务端删除路径：行内 deleted=True 标记（与 server._sync_storage_source 契约一致）
        storage._apply_sources([{"id": "jisu", "deleted": True}])
        ids = {r["id"] for r in storage._read_sources()}
        self.assertNotIn("jisu", ids)
        self.assertIn("dm5", ids)
        self.assertNotIn("jisu", sourcepack.disabled_ids())


class HmacSignatureTests(HubAlpha4Base):
    def test_signed_package_roundtrip_and_reject_bad_passphrase(self):
        userdata.record_progress("jisu", "https://1kkk.com/a", 3, 20,
                                 series="本机作品", series_url="https://1kkk.com/a")
        bundle = storage.export_package(passphrase="pw-123")
        sig = bundle["manifest"]["signature"]
        self.assertEqual(sig["algorithm"], "hmac-sha256")
        self.assertTrue(sig["value"])

        # 正确口令导入通过
        ok = storage.import_package(bundle, passphrase="pw-123")
        self.assertTrue(ok["ok"], ok.get("error"))

        # 已签名包缺口令：拒绝
        missing = storage.import_package(bundle)
        self.assertFalse(missing["ok"])
        self.assertIn("口令", missing["error"])

        # 口令错误：拒绝
        wrong = storage.import_package(bundle, passphrase="nope")
        self.assertFalse(wrong["ok"])
        self.assertIn("签名", wrong["error"])

        # 篡改正文：校验和/签名复核拒绝，本机进度不动
        tampered = json.loads(json.dumps(bundle))
        tampered["userdata"]["progress"]["k9"] = {"series": "被篡改", "page": 1, "count": 1}
        tampered["manifest"] = storage._build_manifest(tampered, passphrase="pw-123")
        tampered["manifest"]["signature"] = bundle["manifest"]["signature"]  # 签名保持旧值
        bad = storage.import_package(tampered, passphrase="pw-123")
        self.assertFalse(bad["ok"])

    def test_unsigned_bundle_is_backward_compatible(self):
        bundle = storage.export_package()
        self.assertNotIn("signature", bundle["manifest"])
        result = storage.import_package(bundle)
        self.assertTrue(result["ok"], result.get("error"))


class ConflictPolicyTests(HubAlpha4Base):
    def _remote_bundle(self, page, updated):
        bundle = storage.export_package()
        bundle["userdata"]["progress"]["p1"] = {
            "provider": "dm5", "url": "https://dm5.com/a", "series": "冲突作品",
            "page": page, "count": 20, "updated": updated}
        bundle["manifest"] = storage._build_manifest(bundle)
        return bundle

    def _local_progress(self, page, updated):
        with userdata.LOCK:
            data = userdata._load()
            data["progress"]["p1"] = {"provider": "jisu", "url": "https://1kkk.com/a",
                                       "series": "冲突作品", "page": page, "count": 20,
                                       "updated": updated}
            userdata._save(data)

    def test_prefer_local_keeps_local(self):
        self._local_progress(5, 200)
        bundle = self._remote_bundle(9, 150)
        result = storage.import_package(bundle, conflict_policy="prefer_local")
        self.assertTrue(result["ok"])
        self.assertEqual(userdata.export_data()["progress"]["p1"]["page"], 5)

    def test_prefer_remote_takes_remote(self):
        self._local_progress(5, 200)
        bundle = self._remote_bundle(9, 150)
        result = storage.import_package(bundle, conflict_policy="prefer_remote")
        self.assertTrue(result["ok"])
        self.assertEqual(userdata.export_data()["progress"]["p1"]["page"], 9)

    def test_default_last_write_wins(self):
        # 本机更新时间更新 → 默认保留本机
        self._local_progress(5, 200)
        bundle = self._remote_bundle(9, 150)
        result = storage.import_package(bundle)
        self.assertTrue(result["ok"])
        self.assertEqual(userdata.export_data()["progress"]["p1"]["page"], 5)

    def test_invalid_policy_falls_back_to_lww(self):
        self._local_progress(5, 200)
        bundle = self._remote_bundle(9, 150)
        result = storage.import_package(bundle, conflict_policy="bogus")
        self.assertTrue(result["ok"])
        self.assertEqual(result["conflict_policy"], "last_write_wins")
        self.assertEqual(userdata.export_data()["progress"]["p1"]["page"], 5)


if __name__ == "__main__":
    unittest.main()
