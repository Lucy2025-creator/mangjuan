# -*- coding: utf-8 -*-
"""5.0.0-alpha.15 后端系统 BUG 回归测试。

覆盖：
- API 边界：未知路由 404、非法方法 405、非法 query 整型参数 400、坏 JSON 400、超大 body 413、
  空 body 不崩溃、路径穿越/静态资源边界、并发读写会话与存储无断连；
- SQLite 迁移/导入导出：损坏 DB 隔离、重复迁移幂等、损坏 JSON 保留、非字典个人数据拒绝导入、
  并发导入无损坏、settings/notes 非字典容错、原子写不留临时文件；
- 同步包解密：损坏/缺字段信封抛 RuntimeError，不泄漏 KeyError/TypeError。

所有临时目录位于项目 .test-tmp/ 下，不触碰真实 userdata.json / hub.sqlite3；测试服务器
绑定 127.0.0.1 临时端口，不占用 8765/8000/8080 等共享端口。
"""
import http.client
import json
import shutil
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import sourcepack  # noqa: E402
import storage  # noqa: E402
import userdata  # noqa: E402
import server  # noqa: E402
import account  # noqa: E402
import search_recall as sr  # noqa: E402

PROJECT_ROOT = Path(__file__).resolve().parent.parent
TEST_TMP = PROJECT_ROOT / ".test-tmp"
READER_HEADERS = {"X-Mangjuan": "reader", "Content-Type": "application/json"}


class BackendAlpha15HttpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        TEST_TMP.mkdir(parents=True, exist_ok=True)
        cls.root = Path(tempfile.mkdtemp(prefix="mj-backend-a15-", dir=TEST_TMP))
        cls.saved = (storage.ROOT, storage.DB_PATH, storage.BACKUP_DIR, storage.PREFS_PATH,
                     sourcepack.PACK_DIR, sourcepack.CUSTOM_FILE, sourcepack.STATE_FILE,
                     userdata.PATH)
        storage.ROOT = cls.root
        storage.DB_PATH = cls.root / "hub.sqlite3"
        storage.BACKUP_DIR = cls.root / "storage-backups"
        storage.PREFS_PATH = cls.root / "source-prefs.json"
        sourcepack.PACK_DIR = cls.root / "source-packs"
        sourcepack.CUSTOM_FILE = cls.root / "custom.json"
        sourcepack.STATE_FILE = cls.root / "state.json"
        userdata.PATH = cls.root / "userdata.json"

        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.thread.join(timeout=5)
        if storage.DB_PATH.exists():
            for suffix in ("", "-wal", "-shm"):
                Path(str(storage.DB_PATH) + suffix).unlink(missing_ok=True)
        (storage.ROOT, storage.DB_PATH, storage.BACKUP_DIR, storage.PREFS_PATH,
         sourcepack.PACK_DIR, sourcepack.CUSTOM_FILE, sourcepack.STATE_FILE,
         userdata.PATH) = cls.saved
        shutil.rmtree(cls.root, ignore_errors=True)

    # ---- 辅助 ----

    def call(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request(method, path, body=body, headers=dict(headers or {}))
        try:
            resp = conn.getresponse()
            data = resp.read()
            return resp.status, dict(resp.getheaders()), data
        finally:
            conn.close()

    def json_body(self, data):
        try:
            return json.loads(data.decode("utf-8"))
        except ValueError:
            return {}

    # ---- API 边界 ----

    def test_unknown_route_returns_404_json(self):
        status, _, data = self.call("GET", "/api/does-not-exist")
        self.assertEqual(status, 404)
        self.assertIn("error", self.json_body(data))

    def test_unsupported_method_returns_405(self):
        for method in ("DELETE", "PUT", "PATCH", "OPTIONS"):
            status, headers, data = self.call(method, "/api/me")
            self.assertEqual(status, 405, f"{method} 应返回 405")
            self.assertIn("Allow", headers)
            self.assertIn("error", self.json_body(data))

    def test_bad_integer_query_params_return_400(self):
        bad_endpoints = [
            "/api/progress?limit=abc",
            "/api/history?limit=xyz",
            "/api/shelf?limit=abc&offset=xyz",
            "/api/network/diagnose?limit=abc",
            "/api/network/suggest?limit=abc",
            "/api/recommend?limit=abc",
            "/api/updates?limit=abc",
            "/api/hot?limit=abc",
        ]
        for path in bad_endpoints:
            status, _, data = self.call("GET", path)
            self.assertEqual(status, 400, f"{path} 应返回 400，实际 {status}: {data[:120]!r}")
            self.assertIn("error", self.json_body(data))

    def test_valid_integer_query_params_clamp_and_succeed(self):
        status, _, _ = self.call("GET", "/api/progress?limit=99999")
        self.assertEqual(status, 200)
        status, _, _ = self.call("GET", "/api/shelf?limit=10&offset=5")
        self.assertEqual(status, 200)

    def test_malformed_json_body_returns_400(self):
        status, _, data = self.call("POST", "/api/progress", b"{not json", READER_HEADERS)
        self.assertEqual(status, 400)
        self.assertIn("error", self.json_body(data))

    def test_oversized_body_returns_413(self):
        status, _, data = self.call("POST", "/api/progress", b"x" * 9000, READER_HEADERS)
        self.assertEqual(status, 413)
        self.assertIn("error", self.json_body(data))

    def test_empty_body_does_not_crash(self):
        status, _, data = self.call("POST", "/api/progress", b"", READER_HEADERS)
        # 空 body 走既有参数校验路径，返回 400 而不是断连/500
        self.assertEqual(status, 400)
        self.assertIn("error", self.json_body(data))

    def test_post_without_reader_header_is_403(self):
        status, _, _ = self.call("POST", "/api/progress", b"{}", {"Content-Type": "application/json"})
        self.assertEqual(status, 403)

    def test_path_traversal_does_not_leak_file(self):
        for path in ("/../server.py", "/../../etc/passwd", "/style.css/../../server.py"):
            status, _, _ = self.call("GET", path)
            self.assertEqual(status, 404, f"{path} 不应命中静态文件")

    def test_concurrent_requests_no_dropped_connections(self):
        errors = []

        def worker():
            try:
                for path in ("/health", "/api/me", "/api/shelf?limit=20&offset=0",
                             "/api/progress?limit=10", "/api/history?limit=10"):
                    status, _, _ = self.call("GET", path)
                    if not isinstance(status, int):
                        errors.append((path, status))
            except Exception as exc:  # noqa: BLE001
                errors.append(("exc", repr(exc)))

        threads = [threading.Thread(target=worker) for _ in range(20)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=15)
        self.assertFalse(errors, errors)


class StorageAlpha15Tests(unittest.TestCase):
    def setUp(self):
        TEST_TMP.mkdir(parents=True, exist_ok=True)
        self.root = Path(tempfile.mkdtemp(prefix="mj-storage-a15-", dir=TEST_TMP))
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
        (self.root / "settings.json").write_text(json.dumps({"reader": {"theme": "dark"}}),
                                                 encoding="utf-8")
        (self.root / "reader-notes.json").write_text(
            json.dumps({"version": 1, "chapters": {"c1": [{"id": "n1", "text": "x",
                                                           "updated_at": 10}]}}),
            encoding="utf-8")

    def tearDown(self):
        if storage.DB_PATH.exists():
            for suffix in ("", "-wal", "-shm"):
                Path(str(storage.DB_PATH) + suffix).unlink(missing_ok=True)
        (storage.ROOT, storage.DB_PATH, storage.BACKUP_DIR, storage.PREFS_PATH,
         sourcepack.PACK_DIR, sourcepack.CUSTOM_FILE, sourcepack.STATE_FILE,
         userdata.PATH) = self.saved
        shutil.rmtree(self.root, ignore_errors=True)

    def _seed(self):
        userdata.record_progress("jisu", "https://1kkk.com/1", 3, 20, series="作品A",
                                 series_url="https://1kkk.com/1")
        userdata.toggle_favorite({"url": "https://1kkk.com/1", "title": "作品A", "provider": "jisu"})

    def test_corrupt_db_quarantined_and_migration_idempotent(self):
        self._seed()
        storage.DB_PATH.write_bytes(b"not a sqlite database" * 8)
        first = storage.ensure_enabled()
        self.assertTrue(first["ok"], first.get("error"))
        self.assertTrue(first["quarantined"])
        self.assertTrue(storage.active())
        second = storage.ensure_enabled()
        self.assertTrue(second["ok"])
        self.assertTrue(second["already"])
        counts = storage.status()["counts"]
        self.assertEqual(counts["progress"], 1)
        self.assertEqual(counts["favorites"], 1)

    def test_corrupt_userdata_json_preserved(self):
        garbage = b"{not valid json !!!"
        userdata.PATH.write_bytes(garbage)
        result = storage.ensure_enabled()
        self.assertTrue(result["ok"])
        self.assertEqual(userdata.PATH.read_bytes(), garbage)
        self.assertEqual(storage.status()["counts"]["progress"], 0)

    def test_import_rejects_non_dict_userdata(self):
        self._seed()
        storage.ensure_enabled()
        bundle = storage.export_package()
        bad = json.loads(json.dumps(bundle))
        bad["userdata"] = ["not", "a", "dict"]
        bad["manifest"] = storage._build_manifest(bad)
        rejected = storage.import_package(bad)
        self.assertFalse(rejected["ok"])
        self.assertIn("个人数据", rejected["error"])
        # 本机数据未被污染
        self.assertEqual(storage.status()["counts"]["progress"], 1)

    def test_import_tolerates_non_dict_settings_and_notes(self):
        self._seed()
        storage.ensure_enabled()
        bundle = storage.export_package()
        bad = json.loads(json.dumps(bundle))
        bad["settings"] = "oops"
        bad["reader_notes"] = 42
        bad["manifest"] = storage._build_manifest(bad)
        result = storage.import_package(bad)
        self.assertTrue(result["ok"], result.get("error"))

    def test_concurrent_import_package_no_corruption(self):
        self._seed()
        storage.ensure_enabled()
        bundle = storage.export_package()
        errors, results = [], []

        def worker():
            try:
                results.append(storage.import_package(bundle))
            except Exception as exc:  # noqa: BLE001
                errors.append(repr(exc))

        threads = [threading.Thread(target=worker) for _ in range(12)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=15)
        self.assertFalse(errors, errors)
        self.assertTrue(all(r["ok"] for r in results))
        self.assertEqual(storage.status()["counts"]["progress"], 1)
        self.assertEqual(storage.status()["counts"]["favorites"], 1)

    def test_atomic_write_leaves_no_tmp_files(self):
        self._seed()
        storage.ensure_enabled()
        storage.import_package(storage.export_package())
        leftovers = list(self.root.glob("**/*.tmp"))
        self.assertEqual(leftovers, [])

    def test_restart_reload_persists_data(self):
        self._seed()
        storage.ensure_enabled()
        # 模拟重启：重新从库装载个人数据
        reloaded = storage.load_userdata()
        self.assertEqual(len(reloaded["progress"]), 1)
        self.assertEqual(len(reloaded["favorites"]), 1)


class AccountAlpha15Tests(unittest.TestCase):
    def setUp(self):
        TEST_TMP.mkdir(parents=True, exist_ok=True)
        self.root = Path(tempfile.mkdtemp(prefix="mj-account-a15-", dir=TEST_TMP))
        self.saved_root, self.saved_file = account.ROOT, account.FILE
        account.ROOT = self.root
        account.FILE = self.root / "account.json"
        account._save(account._ensure_keys(account._load()))

    def tearDown(self):
        account.ROOT, account.FILE = self.saved_root, self.saved_file
        shutil.rmtree(self.root, ignore_errors=True)

    def test_decrypt_corrupt_envelope_raises_runtime_error(self):
        key = account._ensure_keys(account._load())["sync_key"]
        for bad in (None, "not-a-dict", {}, {"app": "mangjuan-encrypted"},
                    {"app": "mangjuan-encrypted", "nonce": "!!", "salt": "!!",
                     "ciphertext": "!!", "tag": "!!"}):
            with self.assertRaises(RuntimeError):
                account.decrypt_bundle(bad, key)

    def test_decrypt_tampered_ciphertext_rejected(self):
        data = account._ensure_keys(account._load())
        key = data["sync_key"]
        envelope = account.encrypt_bundle({"app": "mangjuan", "userdata": {}}, key)
        envelope["ciphertext"] = "AAAA"
        with self.assertRaises(RuntimeError):
            account.decrypt_bundle(envelope, key)


class SearchRecallCacheIsolationTests(unittest.TestCase):
    """search_recall 模块级别名索引缓存：跨测试同进程清空/替换后必须自愈重载。"""

    def setUp(self):
        self.saved_file = sr.ALIAS_FILE
        self.saved_cache = sr._ALIAS_CACHE

    def tearDown(self):
        sr.ALIAS_FILE = self.saved_file
        sr._ALIAS_CACHE = self.saved_cache
        sr.reset_alias_cache()

    def test_cleared_cache_self_heals_and_reloads(self):
        # 模拟既有坏文件用例 teardown：共享缓存被清空成 {}
        sr._ALIAS_CACHE = {}
        groups = sr.load_alias_groups()
        self.assertIsInstance(groups, list)
        self.assertGreater(len(groups), 0)
        for key in ("at", "groups", "index"):
            self.assertIn(key, sr._ALIAS_CACHE)

    def test_non_dict_cache_self_heals(self):
        sr._ALIAS_CACHE = None
        groups = sr.load_alias_groups()
        self.assertIsInstance(groups, list)
        self.assertIsInstance(sr._ALIAS_CACHE, dict)

    def test_reset_alias_cache_clears_then_reloads(self):
        sr.load_alias_groups()
        sr.reset_alias_cache()
        self.assertEqual(sr._ALIAS_CACHE["groups"], [])
        self.assertGreater(len(sr.load_alias_groups()), 0)

    def test_bad_file_then_real_file_recovers(self):
        TEST_TMP.mkdir(parents=True, exist_ok=True)
        bad = Path(tempfile.mkdtemp(dir=TEST_TMP)) / "aliases.json"
        bad.write_text("{not valid json", encoding="utf-8")
        sr.ALIAS_FILE = bad
        sr.reset_alias_cache()
        self.assertEqual(sr.load_alias_groups(), [])
        # 恢复真实文件后，缓存为空状态下必须重载回真实别名表
        sr.ALIAS_FILE = self.saved_file
        sr.reset_alias_cache()
        self.assertGreater(len(sr.load_alias_groups()), 0)

    def test_stale_reference_teardown_sequence_recovers(self):
        # 复刻既有测试按引用捕获 + clear 的隔离流程：后续读取不得 KeyError
        sr.load_alias_groups()
        old_ref = sr._ALIAS_CACHE
        sr._ALIAS_CACHE.update({"at": 0.0, "groups": [], "index": {}})
        try:
            pass
        finally:
            sr._ALIAS_CACHE.clear()
            sr._ALIAS_CACHE.update(old_ref)  # old_ref 此时已被清空
        self.assertGreater(len(sr.load_alias_groups()), 0)


if __name__ == "__main__":
    unittest.main()
