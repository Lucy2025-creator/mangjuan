import base64
import json
import os
import secrets
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import account  # noqa: E402
import network  # noqa: E402
import reader2  # noqa: E402
import settings  # noqa: E402
import sourcepack  # noqa: E402
import storage  # noqa: E402
import userdata  # noqa: E402


class NetworkSync312Tests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="mj312-"))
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
        reader2.reset_cache()

    def tearDown(self):
        (account.FILE, account.BACKUP_DIR, settings.FILE, userdata.PATH, reader2.NOTES_FILE,
         storage.ROOT, storage.DB_PATH, storage.BACKUP_DIR, storage.PREFS_PATH,
         sourcepack.PACK_DIR, sourcepack.CUSTOM_FILE, sourcepack.STATE_FILE) = self.saved
        shutil.rmtree(self.root, ignore_errors=True)

    # ---- 网络模式 ----
    def test_network_direct_mode_and_redaction(self):
        result = network.configure({"mode": "direct"})
        self.assertEqual(result.get("mode") or "direct", "direct")
        saved = settings.load()["network"]
        self.assertEqual(saved["mode"], "direct")
        self.assertEqual(network.resolve(force=True), "")
        with self.assertRaises(ValueError):
            network.configure({"mode": "bogus"})
        self.assertEqual(network.normalize_proxy("socks5://127.0.0.1:10808", "socks5"),
                         "socks5h://127.0.0.1:10808")
        self.assertEqual(network.normalize_proxy("127.0.0.1:7897", "http"), "http://127.0.0.1:7897")
        redacted = network.redact("proxy http://user:secret@127.0.0.1:7897 failed")
        self.assertNotIn("secret", redacted)
        self.assertIn("***@", redacted)

    def test_network_rejects_bad_proxy(self):
        with self.assertRaises(ValueError):
            network.configure({"mode": "http", "proxy": "not a proxy"})
        self.assertEqual(settings.load()["network"].get("mode", "auto"), "auto")

    # ---- 加密 ----
    def test_encrypt_roundtrip_tamper_and_wrong_key(self):
        key = secrets.token_hex(32)
        bundle = {"app": "mangjuan", "version": 2, "userdata": {"progress": {"k": {"page": 3}}},
                  "secret": "中文内容不可见"}
        envelope = account.encrypt_bundle(bundle, key)
        self.assertEqual(envelope["app"], "mangjuan-encrypted")
        raw = json.dumps(envelope, ensure_ascii=False)
        self.assertNotIn("中文内容", raw)
        self.assertNotIn("progress", raw)
        self.assertEqual(account.decrypt_bundle(envelope, key), bundle)
        # 密文被改动 → 拒绝
        bad = dict(envelope)
        cipher = bytearray(base64.b64decode(bad["ciphertext"]))
        cipher[0] ^= 1
        bad["ciphertext"] = base64.b64encode(bytes(cipher)).decode()
        with self.assertRaises(RuntimeError):
            account.decrypt_bundle(bad, key)
        # 错误密钥 → 拒绝
        with self.assertRaises(RuntimeError):
            account.decrypt_bundle(envelope, secrets.token_hex(32))
        # 旧明文包可读
        legacy = {"app": "mangjuan", "userdata": {}}
        self.assertEqual(account.decrypt_bundle(legacy, key), legacy)

    # ---- 配对码与备份 ----
    def test_pairing_code_backup_restore(self):
        st = account.status()
        self.assertTrue(account.SYNC_KEY_RE.match(account._load()["sync_key"]))
        code = account._pair_code(account._load()["sync_key"])
        self.assertEqual(account._key_from_code(code), account._load()["sync_key"])
        self.assertEqual(account._key_from_code(account._load()["sync_key"]), account._load()["sync_key"])
        self.assertEqual(st["fingerprint"], account._fingerprint(account._load()["sync_key"]))

        userdata.record_progress("jisu", "https://x/a", 4, 20, series="作品A", series_url="https://x/a")
        backup = account._backup("test")
        self.assertTrue((account.BACKUP_DIR / backup).is_file())
        raw = (account.BACKUP_DIR / backup).read_text(encoding="utf-8")
        self.assertNotIn("作品A", raw)
        userdata.clear_history()
        with userdata.LOCK:
            data = userdata._load()
            data["progress"] = {}
            userdata._save(data)
        result = account.restore_backup(backup)
        self.assertTrue(result["ok"])
        self.assertEqual(len(userdata.export_data()["progress"]), 1)

        info = account.pairing_info(8765)
        self.assertTrue(info["qr_svg"].startswith("<svg"))
        self.assertIn("mjpair://pair?", info["qr_payload"])
        self.assertEqual(info["fingerprint"], st["fingerprint"])

    def test_pairing_payload_format_check(self):
        with self.assertRaises(ValueError):
            account._key_from_code("!!!")
        with self.assertRaises(ValueError):
            account._key_from_code("ABCD")

    def test_pair_device_lan_with_mock_peer(self):
        # 先生成“对端”配对信息，再切换回本机文件完成配对
        peer_key = secrets.token_hex(32)
        code = account._pair_code(peer_key)
        fp = account._fingerprint(peer_key)
        payload = f"mjpair://pair?host=192.168.1.50&port=8765&code={code}&fp={fp}"
        with mock.patch.object(account, "_lan_request", return_value={
                "ok": True, "device_id": "peer0001", "fingerprint": fp}) as req:
            result = account.pair_device(payload)
        self.assertTrue(result["ok"])
        self.assertEqual(result["mode"], "lan")
        self.assertEqual(account._load()["sync_key"], peer_key)
        self.assertEqual(account._load()["peers"][0]["url"], "http://192.168.1.50:8765")
        self.assertFalse(account.status()["peers"][0].get("pairing_code"))
        args, kwargs = req.call_args
        self.assertEqual(args[1], "http://192.168.1.50:8765/api/account/lan/ping")

        # 对端下发密文包，本机可解密并合并
        peer_bundle = {"app": "mangjuan", "version": 2, "exported": 1, "device": "peer0001",
                       "userdata": {"progress": {"k9": {"series": "远端作品", "page": 7, "count": 30,
                                                       "updated": 10}}},
                       "reader_notes": {"c" * 32: [{"id": "n1", "type": "note", "paragraph": 1,
                                                   "text": "x", "note": "远端批注", "updated_at": 10}]}}
        envelope = account.encrypt_bundle(peer_bundle, peer_key)
        accepted = account.lan_accept_envelope(envelope, code)
        self.assertTrue(accepted["ok"])
        self.assertEqual(userdata.export_data()["progress"]["k9"]["page"], 7)
        self.assertEqual(reader2.export_notes()["c" * 32][0]["note"], "远端批注")
        with self.assertRaises(RuntimeError):
            account.lan_accept_envelope(envelope, account._pair_code(secrets.token_hex(32)))

    # ---- 冲突合并 ----
    def test_conflict_merge_zero_data_loss_and_manual_choice(self):
        # 本机数据
        with userdata.LOCK:
            data = userdata._load()
            data["progress"] = {"p1": {"series": "冲突作品", "page": 5, "count": 20, "updated": 200},
                                "p2": {"series": "仅本机", "page": 1, "count": 10, "updated": 100}}
            data["favorites"] = [{"url": "u1", "title": "本机收藏", "added": 10}]
            data["history"] = [{"q": "本机历史", "at": 10}]
            data["bookmarks"] = [{"id": "b1", "title": "书签", "page": 2, "updated_at": 50}]
            data["achievements"] = {"unlocked": {"a1": 10}, "seen": ["a1"], "events": {"read": 3}}
            data["engagement"] = {"checkins": {"2026-12-01": {"pages": 3}}, "streak": 2, "last": "2026-12-01",
                                  "points": 10, "total_checkins": 2}
            data["rewards"] = {"makeup": 1, "unlocked": ["r1"]}
            data["stats"] = {"searches": 4, "reads": 2, "pages": 20, "seconds": 30,
                             "daily": {"2026-12-01": {"pages": 3, "seconds": 10, "reads": 1}}}
            userdata._save(data)
        reader2.import_notes({"c" * 32: [{"id": "n1", "type": "note", "paragraph": 1, "text": "x",
                                         "note": "本机批注", "updated_at": 100}]})
        remote = {"app": "mangjuan", "version": 2, "device": "other",
                  "userdata": {"progress": {
                                   "p1": {"series": "冲突作品", "page": 9, "count": 20, "updated": 150},
                                   "p3": {"series": "仅远端", "page": 2, "count": 10, "updated": 120}},
                               "favorites": [{"url": "u2", "title": "远端收藏", "added": 20}],
                               "history": [{"q": "远端历史", "at": 20}],
                               "bookmarks": [{"id": "b1", "title": "书签", "page": 8, "updated_at": 90},
                                             {"id": "b2", "title": "远端书签", "page": 1, "updated_at": 60}],
                               "achievements": {"unlocked": {"a2": 20}, "seen": ["a2"], "events": {"read": 5}},
                               "engagement": {"checkins": {"2026-12-01": {"pages": 7}, "2026-12-02": {"pages": 2}},
                                              "streak": 4, "last": "2026-12-02", "points": 25, "total_checkins": 5},
                               "rewards": {"makeup": 2, "unlocked": ["r2"]},
                               "stats": {"searches": 2, "reads": 6, "pages": 50, "seconds": 10,
                                         "daily": {"2026-12-01": {"pages": 4, "seconds": 12, "reads": 0},
                                                   "2026-12-02": {"pages": 2, "seconds": 5, "reads": 1}}}},
                  "settings": {}, "reader_notes": {"c" * 32: [
                      {"id": "n1", "type": "note", "paragraph": 1, "text": "x", "note": "远端批注", "updated_at": 50},
                      {"id": "n2", "type": "highlight", "paragraph": 2, "text": "y", "updated_at": 80}]}}

        # 默认按更新时间：progress p1 本机新；bookmark b1 远端新；note n1 本机新
        result = userdata.import_data(remote, merge=True)
        self.assertTrue(result["ok"])
        kinds = {c["id"]: c for c in result["conflicts"]}
        self.assertIn("progress:p1", kinds)
        self.assertIn("bookmark:b1", kinds)
        self.assertEqual(kinds["progress:p1"]["default"], "local")
        self.assertEqual(kinds["bookmark:b1"]["default"], "remote")
        after = userdata.export_data()
        self.assertEqual(after["progress"]["p1"]["page"], 5)
        self.assertEqual(after["progress"]["p2"]["page"], 1)
        self.assertEqual(after["progress"]["p3"]["page"], 2)
        self.assertEqual({f["url"] for f in after["favorites"]}, {"u1", "u2"})
        self.assertEqual({h["q"] for h in after["history"]}, {"本机历史", "远端历史"})
        self.assertEqual({b["id"] for b in after["bookmarks"]}, {"b1", "b2"})
        self.assertEqual(after["bookmarks"][0]["page"], 8)
        self.assertEqual(set(after["achievements"]["unlocked"]), {"a1", "a2"})
        self.assertEqual(after["engagement"]["points"], 25)
        self.assertEqual(after["engagement"]["checkins"]["2026-12-01"]["pages"], 7)
        self.assertEqual(after["rewards"]["makeup"], 2)
        self.assertEqual(after["stats"]["pages"], 50)
        self.assertEqual(after["stats"]["daily"]["2026-12-01"]["pages"], 4)

        # 手动裁决：把本机书签重新改回 page=2，再选 local；p1 选远端
        with userdata.LOCK:
            d = userdata._load()
            d["bookmarks"] = [{"id": "b1", "title": "书签", "page": 2, "updated_at": 50}]
            userdata._save(d)
        userdata.import_data(remote, merge=True, choices={"progress:p1": "remote", "bookmark:b1": "local"})
        after = userdata.export_data()
        self.assertEqual(after["progress"]["p1"]["page"], 9)
        self.assertEqual(after["bookmarks"][0]["page"], 2)

        merged_notes, note_conflicts = account.merge_notes(
            reader2.export_notes(), remote["reader_notes"],
            choices={"note:" + "c" * 32 + ":n1": "remote"})
        rows = {r["id"]: r for r in merged_notes["c" * 32]}
        self.assertEqual(rows["n1"]["note"], "远端批注")
        self.assertEqual(rows["n2"].get("note", ""), "")
        self.assertEqual(len(note_conflicts), 1)
        self.assertEqual(note_conflicts[0]["kind"], "note")

    def test_manual_conflict_resolution_via_pending(self):
        account._ensure_keys()
        key = account._load()["sync_key"]
        with userdata.LOCK:
            d = userdata._load()
            d["bookmarks"] = [{"id": "b1", "title": "书签", "page": 2, "updated_at": 50}]
            d["progress"] = {"p1": {"series": "冲突作品", "page": 5, "count": 20, "updated": 200}}
            userdata._save(d)
        remote_bundle = {"app": "mangjuan", "version": 2, "device": "remote",
                         "userdata": {"progress": {"p1": {"series": "冲突作品", "page": 9,
                                                           "count": 20, "updated": 150}},
                                      "bookmarks": [{"id": "b1", "title": "书签", "page": 8,
                                                     "updated_at": 90}]},
                         "settings": {}, "reader_notes": {}}
        envelope = account.encrypt_bundle(remote_bundle, key)
        data = account._load()
        data.update({"provider": "github", "token": "t"})
        account._save(data)
        with mock.patch.object(account, "_github_gist_pull", return_value=("gid", envelope, "https://gist")):
            result = account.sync_pull()
        self.assertEqual(len(result["conflicts"]), 2)
        self.assertTrue(account.status()["has_pending_conflicts"])
        # 第一次只裁决书签：恢复同步前快照后按选择合并
        r1 = account.resolve_conflicts({"bookmark:b1": "local"})
        store = userdata.export_data()
        self.assertEqual(store["bookmarks"][0]["page"], 2)
        self.assertEqual(store["progress"]["p1"]["page"], 5)  # 默认按更新时间保留本机
        self.assertEqual([c["id"] for c in r1["conflicts"]], ["progress:p1"])
        self.assertTrue(account.status()["has_pending_conflicts"])
        r2 = account.resolve_conflicts({"bookmark:b1": "local", "progress:p1": "remote"})
        store = userdata.export_data()
        self.assertEqual(store["bookmarks"][0]["page"], 2)
        self.assertEqual(store["progress"]["p1"]["page"], 9)
        self.assertEqual(r2["conflicts"], [])
        self.assertFalse(account.status()["has_pending_conflicts"])

    def test_sync_pull_encrypted_and_auto_backup_restores(self):
        account._ensure_keys()
        key = account._load()["sync_key"]
        userdata.record_progress("jisu", "https://x/own", 2, 10, series="本机进度", series_url="https://x/own")
        remote_bundle = {"app": "mangjuan", "version": 2, "device": "remote",
                         "userdata": {"progress": {"far": {"series": "远端进度", "url": "https://x/far",
                                                           "page": 6, "count": 12, "updated": 999}}},
                         "settings": {}, "reader_notes": {}}
        envelope = account.encrypt_bundle(remote_bundle, key)
        data = account._load()
        data.update({"provider": "github", "token": "t"})
        account._save(data)
        with mock.patch.object(account, "_github_gist_pull", return_value=("gid", envelope, "https://gist")):
            result = account.sync_pull()
        self.assertTrue(result["ok"])
        self.assertTrue(result["backup"])
        store = userdata.export_data()
        own_rows = [row for row in store["progress"].values() if row.get("series") == "本机进度"]
        self.assertEqual(own_rows[0]["page"], 2)
        self.assertEqual(store["progress"]["far"]["page"], 6)
        # 错误密钥不得覆盖本机数据
        bad_envelope = account.encrypt_bundle(remote_bundle, secrets.token_hex(32))
        with mock.patch.object(account, "_github_gist_pull", return_value=("gid", bad_envelope, "https://gist")):
            with self.assertRaises(RuntimeError):
                account.sync_pull()
        self.assertEqual(userdata.export_data()["progress"]["far"]["page"], 6)


if __name__ == "__main__":
    unittest.main()