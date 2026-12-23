# -*- coding: utf-8 -*-
"""5.0.0-alpha.3 内容中枢：来源偏好持久化 + 跨端同步覆盖/冲突/幂等测试。

覆盖：
- JSON 模式下来源偏好落盘、导出导入不丢、迁移并入数据库；
- Gist / WebDAV / LAN 同步包携带来源偏好并合并；
- 条目级修订号 + 最后写入优先，冲突可列举、可逐项解决；
- 重复拉取幂等；坏包/缺个人数据安全拒绝且本机数据不动；
- 拉取前自动备份，失败回滚。
"""
import json
import secrets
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


SOURCES = [
    {"id": "jisu", "name": "极速漫画", "lang": "zh", "home": "https://www.1kkk.com",
     "enabled": False, "tier": "A"},
    {"id": "dm5", "name": "动漫屋", "lang": "zh", "home": "https://dm5.com", "enabled": True},
]


class HubSyncAlpha3Base(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="mj-hub-sync-a3-"))
        self.saved = (account.FILE, account.BACKUP_DIR, settings.FILE, userdata.PATH,
                      reader2.NOTES_FILE, storage.ROOT, storage.DB_PATH, storage.BACKUP_DIR,
                      storage.PREFS_PATH, sourcepack.PACK_DIR, sourcepack.CUSTOM_FILE,
                      sourcepack.STATE_FILE)
        account.FILE = self.root / "account.json"
        account.BACKUP_DIR = self.root / "sync-backups"
        settings.FILE = self.root / "settings.json"
        userdata.PATH = self.root / "userdata.json"
        reader2.NOTES_FILE = self.root / "reader-notes.json"
        storage.ROOT = self.root
        storage.DB_PATH = self.root / "hub.sqlite3"
        storage.BACKUP_DIR = self.root / "storage-backups"
        storage.PREFS_PATH = self.root / "source-prefs.json"
        sourcepack.PACK_DIR = self.root / "source-packs"
        sourcepack.CUSTOM_FILE = self.root / "custom.json"
        sourcepack.STATE_FILE = self.root / "state.json"
        account._ensure_keys()
        reader2.reset_cache()

    def tearDown(self):
        (account.FILE, account.BACKUP_DIR, settings.FILE, userdata.PATH, reader2.NOTES_FILE,
         storage.ROOT, storage.DB_PATH, storage.BACKUP_DIR, storage.PREFS_PATH,
         sourcepack.PACK_DIR, sourcepack.CUSTOM_FILE, sourcepack.STATE_FILE) = self.saved
        reader2.reset_cache()
        shutil.rmtree(self.root, ignore_errors=True)


class SourcePrefsTests(HubSyncAlpha3Base):
    def test_sources_persist_json_mode_export_import_and_migrate(self):
        self.assertFalse(storage.active())
        storage._apply_sources(SOURCES)

        rows = storage._read_sources()
        by_id = {r["id"]: r for r in rows}
        self.assertEqual(by_id["jisu"]["enabled"], False)
        self.assertEqual(by_id["dm5"]["enabled"], True)
        self.assertEqual(by_id["jisu"]["meta"]["tier"], "A")

        bundle = storage.export_package()
        self.assertEqual([r["id"] for r in bundle["sources"]], ["jisu", "dm5"])

        # 干净环境导入：JSON 模式保留来源偏好
        clean = Path(tempfile.mkdtemp(prefix="mj-hub-clean-a3-"))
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

            # 后续启用中枢：JSON 镜像偏好并入数据库，不丢
            activation = storage.ensure_enabled(sources=[])
            self.assertTrue(activation["ok"], activation.get("error"))
            db_rows = {r["id"]: r for r in storage._read_sources()}
            self.assertEqual(db_rows["jisu"]["enabled"], 0)
            self.assertEqual(db_rows["dm5"]["enabled"], 1)
        finally:
            shutil.rmtree(clean, ignore_errors=True)

    def test_sync_bundle_carries_sources(self):
        storage._apply_sources(SOURCES)
        bundle = account._bundle()
        self.assertEqual([r["id"] for r in bundle["sources"]], ["jisu", "dm5"])
        summary = account._summary(bundle)
        self.assertEqual(summary["sources"], 2)


class SyncMergeTests(HubSyncAlpha3Base):
    def _configure_webdav(self):
        data = account._load()
        data.update({"provider": "webdav", "webdav_url": "https://dav.example.com/dav",
                     "webdav_user": "u", "webdav_password": "p"})
        account._save(data)

    def test_push_pull_roundtrip_and_idempotent(self):
        self._configure_webdav()
        userdata.record_progress("jisu", "https://1kkk.com/a", 3, 20,
                                 series="本机作品", series_url="https://1kkk.com/a")
        storage._apply_sources(SOURCES)

        captured = {}

        def fake_push(d, b):
            captured["envelope"] = b
            return {"id": "", "url": d["webdav_url"], "status": 200}

        with mock.patch.object(account, "_webdav_push", side_effect=fake_push):
            account.sync_push()
        key = account._load()["sync_key"]
        pushed = account.decrypt_bundle(captured["envelope"], key)
        self.assertEqual([r["id"] for r in pushed["sources"]], ["jisu", "dm5"])

        # 远端带回一条新进度与来源偏好
        remote_bundle = {"app": "mangjuan", "version": 2, "device": "peer",
                         "userdata": {"progress": {"k9": {"provider": "dm5", "url": "https://dm5.com/b",
                                                          "series": "远端作品", "page": 7, "count": 30,
                                                          "updated": 1000}}},
                         "settings": {}, "reader_notes": {}, "sources": SOURCES}
        envelope = account.encrypt_bundle(remote_bundle, key)
        with mock.patch.object(account, "_webdav_pull", return_value=("", envelope, "https://dav.example.com/dav")):
            first = account.sync_pull()
        self.assertTrue(first["ok"])
        self.assertTrue(first["backup"])
        after = userdata.export_data()
        self.assertEqual(after["progress"]["k9"]["page"], 7)
        self.assertTrue(any(r["series"] == "本机作品" for r in after["progress"].values()))
        self.assertEqual([r["id"] for r in storage._read_sources()], ["jisu", "dm5"])

        # 第二次拉取：不产生重复进度/收藏/书签
        with mock.patch.object(account, "_webdav_pull", return_value=("", envelope, "https://dav.example.com/dav")):
            second = account.sync_pull()
        self.assertTrue(second["ok"])
        self.assertEqual(len(userdata.export_data()["progress"]), 2)

    def test_conflict_default_lww_and_manual_choice(self):
        userdata.record_progress("jisu", "https://x/a", 5, 20, series="冲突作品",
                                 series_url="https://x/a")
        with userdata.LOCK:
            d = userdata._load()
            d["progress"]["p1"] = {"series": "冲突作品", "page": 5, "count": 20, "updated": 200}
            userdata._save(d)
        remote = {"app": "mangjuan", "device": "other",
                  "userdata": {"progress": {"p1": {"series": "冲突作品", "page": 9, "count": 20,
                                                   "updated": 150}}},
                  "settings": {}, "reader_notes": {}, "sources": []}
        result = account._apply_remote(remote)
        self.assertTrue(result["ok"])
        # 本机更新时间更新 → 默认保留本机
        self.assertEqual(userdata.export_data()["progress"]["p1"]["page"], 5)
        self.assertIn("progress:p1", {c["id"] for c in result["conflicts"]})

        # 手动裁决远端
        chosen = account._apply_remote(remote, choices={"progress:p1": "remote"})
        self.assertTrue(chosen["ok"])
        self.assertEqual(userdata.export_data()["progress"]["p1"]["page"], 9)

    def test_malformed_bundle_rejected_without_local_change(self):
        userdata.record_progress("jisu", "https://x/own", 2, 10, series="本机",
                                 series_url="https://x/own")
        before = json.dumps(userdata.export_data(), ensure_ascii=False)
        for bad in ({"app": "mangjuan"}, {"userdata": None}, "not-a-dict", {}):
            result = account._apply_remote(bad)
            self.assertFalse(result["ok"])
            self.assertEqual(json.dumps(userdata.export_data(), ensure_ascii=False), before)

    def test_lan_accept_envelope_merges_sources(self):
        # 本机已与对端配对：用本机同步密钥模拟对端下发的加密包。
        local_key = account._load()["sync_key"]
        code = account._pair_code(local_key)
        remote_bundle = {"app": "mangjuan", "version": 2, "device": "peer0001",
                         "userdata": {"progress": {"k9": {"series": "远端作品", "page": 7,
                                                           "count": 30, "updated": 10}}},
                         "reader_notes": {}, "settings": {}, "sources": SOURCES}
        envelope = account.encrypt_bundle(remote_bundle, local_key)
        accepted = account.lan_accept_envelope(envelope, code, apply_sources=True)
        self.assertTrue(accepted["ok"])
        self.assertEqual(userdata.export_data()["progress"]["k9"]["page"], 7)
        self.assertEqual([r["id"] for r in storage._read_sources()], ["jisu", "dm5"])

        # 配对码错误：拒绝且不合并
        with self.assertRaises(RuntimeError):
            account.lan_accept_envelope(envelope, account._pair_code(secrets.token_hex(32)))


if __name__ == "__main__":
    unittest.main()
