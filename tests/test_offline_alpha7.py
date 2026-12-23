# -*- coding: utf-8 -*-
"""5.0.0-alpha.7 离线：文字章段落断点记录、多作品批量入队去重汇总。

不发起真实网络请求：注入假的 reading/providers 模块驱动 reader2 既有队列；
断点记录走 userdata（reader2 阅读器侧集成点见报告）。
"""
import hashlib
import shutil
import sys
import tempfile
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import reader2  # noqa: E402
import storage  # noqa: E402
import userdata  # noqa: E402


class FakeReader:
    @staticmethod
    def chapter_id(source, url):
        return hashlib.md5(f"{source}|{url}".encode("utf-8")).hexdigest()

    @staticmethod
    def manifest(provider, url):
        if "text" in url:
            return {"mode": "text", "title": "文字章", "series": "离线作品", "url": url,
                    "text": "第一段。\n第二段。\n第三段。"}
        return {"mode": "image", "title": "第一话", "series": "离线作品", "count": 2,
                "url": url, "text": ""}

    @staticmethod
    def image(key, index, source=None, url=None):
        return "image/png", b"page-" + str(index).encode("ascii")


class OfflineAlpha7Base(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="mj-offline-a7-"))
        self.saved = (reader2.OFFLINE_DIR, reader2.NOTES_FILE, userdata.PATH)
        reader2.OFFLINE_DIR = self.root / "offline"
        reader2.NOTES_FILE = self.root / "reader-notes.json"
        userdata.PATH = self.root / "userdata.json"
        reader2.reset_cache()
        # 本套件直接驱动 _run_job，不启动常驻后台线程，避免残留 worker 抢跑其它套件队列。
        self._saved_ensure_worker = reader2._ensure_worker
        reader2._ensure_worker = lambda: None
        self._saved_modules = {}
        for mod in ("reading", "providers"):
            self._saved_modules[mod] = sys.modules.get(mod)

    def tearDown(self):
        reader2._ensure_worker = self._saved_ensure_worker
        reader2.reset_cache()
        reader2.OFFLINE_DIR, reader2.NOTES_FILE, userdata.PATH = self.saved
        for mod, original in self._saved_modules.items():
            if original is None:
                sys.modules.pop(mod, None)
            else:
                sys.modules[mod] = original
        shutil.rmtree(self.root, ignore_errors=True)

    def _install_fake_reader(self):
        fake_providers = types.ModuleType("providers")
        fake_providers.SourceError = type("SourceError", (Exception,), {})
        sys.modules["providers"] = fake_providers
        sys.modules["reading"] = FakeReader


class TextCheckpointTests(OfflineAlpha7Base):
    def test_record_read_drop_checkpoint(self):
        result = userdata.record_text_checkpoint(
            "jisu", "https://x/text/1", paragraph=3, paragraph_count=10,
            text_hash="abc", title="第一章", series="作品甲")
        self.assertTrue(result["ok"])
        checkpoint = userdata.read_text_checkpoint("jisu", "https://x/text/1")
        self.assertIsNotNone(checkpoint)
        self.assertEqual(checkpoint["paragraph"], 3)
        self.assertEqual(checkpoint["paragraph_count"], 10)
        self.assertEqual(checkpoint["text_hash"], "abc")
        self.assertEqual(checkpoint["series"], "作品甲")
        userdata.drop_text_checkpoint(result["key"])
        self.assertIsNone(userdata.read_text_checkpoint("jisu", "https://x/text/1"))

    def test_checkpoint_does_not_roll_backward(self):
        userdata.record_text_checkpoint("jisu", "https://x/text/2", 5, 10)
        userdata.record_text_checkpoint("jisu", "https://x/text/2", 2, 10)
        checkpoint = userdata.read_text_checkpoint("jisu", "https://x/text/2")
        self.assertEqual(checkpoint["paragraph"], 5)

    def test_checkpoint_merge_keeps_newer_farther(self):
        userdata.record_text_checkpoint("jisu", "https://x/text/3", 2, 10)
        remote = {"userdata": {"text_checkpoints": {
            "jisu|https://x/text/3": {"provider": "jisu", "url": "https://x/text/3",
                                        "paragraph": 4, "paragraph_count": 10,
                                        "text_hash": "h", "title": "三", "series": "作品",
                                        "updated": 200}}}}
        result = userdata.import_data(remote, merge=True)
        self.assertTrue(result["ok"])
        checkpoint = userdata.read_text_checkpoint("jisu", "https://x/text/3")
        self.assertEqual(checkpoint["paragraph"], 4)

    def test_checkpoint_merge_keeps_local_when_remote_older(self):
        userdata.record_text_checkpoint("jisu", "https://x/text/4", 6, 10)
        remote = {"userdata": {"text_checkpoints": {
            "jisu|https://x/text/4": {"provider": "jisu", "url": "https://x/text/4",
                                        "paragraph": 3, "paragraph_count": 10,
                                        "text_hash": "h", "title": "四", "series": "作品",
                                        "updated": 50}}}}
        userdata.import_data(remote, merge=True)
        checkpoint = userdata.read_text_checkpoint("jisu", "https://x/text/4")
        self.assertEqual(checkpoint["paragraph"], 6)


class BulkSeriesEnqueueTests(OfflineAlpha7Base):
    def test_multi_work_bulk_dedup_summary(self):
        reader2.pause()
        tasks = [
            {"source": "demo", "url": "https://example.com/a/1", "title": "甲1", "series": "作品甲"},
            {"source": "demo", "url": "https://example.com/a/2", "title": "甲2", "series": "作品甲"},
            {"source": "demo", "url": "https://example.com/b/1", "title": "乙1", "series": "作品乙"},
        ]
        first = reader2.bulk_enqueue(tasks)
        self.assertEqual(first["queued"], 3)
        self.assertEqual(first["done"], 0)
        # 重复提交：不产生重复任务，归入 existing
        second = reader2.bulk_enqueue([tasks[0], tasks[2]])
        self.assertEqual(second["queued"], 0)
        self.assertEqual(second["existing"], 2)
        status = reader2.status()
        self.assertEqual(status["queued"], 3)

    def test_text_chapter_offline_package_and_checkpoint(self):
        self._install_fake_reader()
        reader2.pause()
        job = reader2.enqueue([{"source": "demo", "url": "https://example.com/text/1"}])[0]
        reader2._run_job(job)
        self.assertEqual(job["state"], "done")
        # 阅读器侧记录断点（reader2 集成点：续传时按段落恢复）
        userdata.record_text_checkpoint("demo", "https://example.com/text/1", 1, 3,
                                         title="文字章", series="离线作品")
        checkpoint = userdata.read_text_checkpoint("demo", "https://example.com/text/1")
        self.assertEqual(checkpoint["paragraph"], 1)
        self.assertEqual(checkpoint["paragraph_count"], 3)


class StorageCheckpointRoundtripTests(unittest.TestCase):
    """SQLite 中枢（hub.sqlite3）下 text_checkpoints 必须随 extra Blob 持久化并回读。"""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="mj-storage-a7-"))
        self.saved = (storage.ROOT, storage.DB_PATH, storage.BACKUP_DIR, storage.PREFS_PATH)
        storage.ROOT = self.root
        storage.DB_PATH = self.root / "hub.sqlite3"
        storage.BACKUP_DIR = self.root / "storage-backups"
        storage.PREFS_PATH = self.root / "source-prefs.json"

    def tearDown(self):
        (storage.ROOT, storage.DB_PATH, storage.BACKUP_DIR, storage.PREFS_PATH) = self.saved
        shutil.rmtree(self.root, ignore_errors=True)

    def test_checkpoints_persist_roundtrip(self):
        data = {
            "progress": {}, "favorites": [], "history": [], "bookmarks": [],
            "text_checkpoints": {
                "demo|https://x/1": {"provider": "demo", "url": "https://x/1", "paragraph": 2,
                                      "paragraph_count": 9, "text_hash": "h", "title": "t",
                                      "series": "s", "updated": 1.0}},
            "stats": {"searches": 0, "reads": 0, "pages": 0, "seconds": 0, "daily": {}},
            "engagement": {"checkins": {}, "streak": 0, "last": "", "points": 0},
            "rewards": {"makeup": 0, "unlocked": []},
            "achievements": {"unlocked": {}, "seen": [], "events": {}},
        }
        storage.save_userdata(data)
        reloaded = storage.load_userdata()
        self.assertIn("text_checkpoints", reloaded)
        self.assertEqual(reloaded["text_checkpoints"]["demo|https://x/1"]["paragraph"], 2)
        self.assertEqual(reloaded["text_checkpoints"]["demo|https://x/1"]["text_hash"], "h")


if __name__ == "__main__":
    unittest.main()