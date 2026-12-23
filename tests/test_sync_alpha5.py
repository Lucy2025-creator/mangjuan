# -*- coding: utf-8 -*-
"""5.0.0-alpha.5：账户同步/局域网同步 conflict_policy 透传测试。"""
import hashlib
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


class SyncAlpha5Base(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="mj-sync-a5-"))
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

    def _local(self, page, updated):
        with userdata.LOCK:
            data = userdata._load()
            data["progress"]["p1"] = {"provider": "jisu", "url": "https://1kkk.com/a",
                                       "series": "冲突作品", "page": page, "count": 20,
                                       "updated": updated}
            userdata._save(data)

    def _remote(self, page, updated):
        bundle = storage.export_package()
        bundle["userdata"]["progress"]["p1"] = {
            "provider": "jisu", "url": "https://1kkk.com/a", "series": "冲突作品",
            "page": page, "count": 20, "updated": updated}
        bundle["manifest"] = storage._build_manifest(bundle)
        return bundle


class ConflictPolicyAccountTests(SyncAlpha5Base):
    def test_apply_remote_prefer_local_keeps_local(self):
        self._local(5, 200)
        result = account._apply_remote(self._remote(9, 150), conflict_policy="prefer_local")
        self.assertTrue(result["ok"])
        self.assertEqual(result["conflict_policy"], "prefer_local")
        self.assertEqual(userdata.export_data()["progress"]["p1"]["page"], 5)

    def test_apply_remote_prefer_remote_takes_remote(self):
        self._local(5, 200)
        result = account._apply_remote(self._remote(9, 150), conflict_policy="prefer_remote")
        self.assertTrue(result["ok"])
        self.assertEqual(result["conflict_policy"], "prefer_remote")
        self.assertEqual(userdata.export_data()["progress"]["p1"]["page"], 9)

    def test_apply_remote_invalid_policy_defaults_lww(self):
        self._local(5, 200)
        result = account._apply_remote(self._remote(9, 150), conflict_policy="bogus")
        self.assertEqual(result["conflict_policy"], "last_write_wins")
        self.assertEqual(userdata.export_data()["progress"]["p1"]["page"], 5)

    def test_sync_pull_passes_policy_to_apply_remote(self):
        self._local(5, 200)
        data = account._load()
        data["provider"] = "github"
        data["token"] = "test-token"
        account._save(data)
        bundle = self._remote(9, 150)
        envelope = {"app": "mangjuan"}
        with mock.patch.object(account, "_github_gist_pull", return_value=("gid1", envelope, "https://gist/x")), \
             mock.patch.object(account, "decrypt_bundle", return_value=bundle):
            result = account.sync_pull(conflict_policy="prefer_remote")
        self.assertTrue(result["ok"])
        self.assertEqual(result["conflict_policy"], "prefer_remote")
        self.assertEqual(userdata.export_data()["progress"]["p1"]["page"], 9)

    def test_lan_accept_envelope_policy(self):
        self._local(5, 200)
        bundle = self._remote(9, 150)
        with mock.patch.object(account, "lan_verify_code", return_value=True), \
             mock.patch.object(account, "decrypt_bundle", return_value=bundle):
            result = account.lan_accept_envelope({"envelope": True}, "pair-code",
                                                 conflict_policy="prefer_remote")
        self.assertTrue(result["ok"])
        self.assertEqual(result["direction"], "lan-receive")
        self.assertEqual(result["conflict_policy"], "prefer_remote")
        self.assertEqual(userdata.export_data()["progress"]["p1"]["page"], 9)


class BrowserRoundTripChecksumTests(SyncAlpha5Base):
    @staticmethod
    def _js_roundtrip(obj):
        """模拟浏览器 JSON.parse → JSON.stringify：整数值浮点变成整数（0.0→0）。"""
        if isinstance(obj, bool):
            return obj
        if isinstance(obj, float) and obj.is_integer():
            return int(obj)
        if isinstance(obj, dict):
            return {k: BrowserRoundTripChecksumTests._js_roundtrip(v) for k, v in obj.items()}
        if isinstance(obj, list):
            return [BrowserRoundTripChecksumTests._js_roundtrip(v) for v in obj]
        return obj

    def test_browser_roundtrip_keeps_checksum_and_signature(self):
        self._local(5.0, 200.0)
        bundle = storage.export_package(passphrase="pw-roundtrip")
        converted = self._js_roundtrip(bundle)
        self.assertIsInstance(converted["userdata"]["progress"]["p1"]["updated"], int)
        result = storage.import_package(converted, passphrase="pw-roundtrip", conflict_policy="prefer_remote")
        self.assertTrue(result["ok"], result.get("error"))
        self.assertTrue(result["checksum_verified"])

    def test_legacy_alpha4_manifest_still_accepted(self):
        self._local(5.0, 200.0)
        bundle = storage.export_package()
        sections = {k: hashlib.sha256(storage._legacy_canonical_bytes(bundle.get(k))).hexdigest()
                    for k in storage._EXPORT_SECTIONS}
        payload = {k: bundle.get(k) for k in storage._EXPORT_SECTIONS}
        manifest = {"algorithm": "sha256", "sections": sections,
                    "payload": hashlib.sha256(storage._legacy_canonical_bytes(payload)).hexdigest(),
                    "built": 123.456}
        manifest["signature"] = {"algorithm": "hmac-sha256",
                                 "value": storage._sign_manifest(manifest, "pw-legacy")}
        bundle["manifest"] = manifest
        result = storage.import_package(bundle, passphrase="pw-legacy")
        self.assertTrue(result["ok"], result.get("error"))
        self.assertTrue(result["checksum_verified"])


if __name__ == "__main__":
    unittest.main()
