# -*- coding: utf-8 -*-
"""5.0.0-alpha.8 离线断点加固：读完清理、重复键、并发合并、SQLite 往返。

不发起真实网络；断点记录走 userdata，SQLite 中枢往返走 storage。
"""
import shutil
import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import reader2  # noqa: E402
import storage  # noqa: E402
import userdata  # noqa: E402


class OfflineAlpha8Base(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="mj-off-a8-"))
        self.saved = (reader2.OFFLINE_DIR, reader2.NOTES_FILE, userdata.PATH,
                      storage.ROOT, storage.DB_PATH, storage.BACKUP_DIR, storage.PREFS_PATH)
        reader2.OFFLINE_DIR = self.root / "offline"
        reader2.NOTES_FILE = self.root / "reader-notes.json"
        userdata.PATH = self.root / "userdata.json"
        storage.ROOT = self.root
        storage.DB_PATH = self.root / "hub.sqlite3"
        storage.BACKUP_DIR = self.root / "storage-backups"
        storage.PREFS_PATH = self.root / "source-prefs.json"
        reader2.reset_cache()
        self._saved_ensure_worker = reader2._ensure_worker
        reader2._ensure_worker = lambda: None

    def tearDown(self):
        reader2._ensure_worker = self._saved_ensure_worker
        reader2.reset_cache()
        (reader2.OFFLINE_DIR, reader2.NOTES_FILE, userdata.PATH,
         storage.ROOT, storage.DB_PATH, storage.BACKUP_DIR, storage.PREFS_PATH) = self.saved
        shutil.rmtree(self.root, ignore_errors=True)


class CheckpointHardeningTests(OfflineAlpha8Base):
    def test_done_flag_set_when_finished(self):
        result = userdata.record_text_checkpoint("demo", "https://x/1", 9, 9)
        self.assertTrue(result["done"])
        cp = userdata.read_text_checkpoint("demo", "https://x/1")
        self.assertTrue(cp["done"])

    def test_unfinished_checkpoint_not_marked_done(self):
        userdata.record_text_checkpoint("demo", "https://x/2", 2, 9)
        cp = userdata.read_text_checkpoint("demo", "https://x/2")
        self.assertFalse(cp["done"])

    def test_clear_finished_checkpoints(self):
        userdata.record_text_checkpoint("demo", "https://x/1", 9, 9)
        userdata.record_text_checkpoint("demo", "https://x/2", 2, 9)
        result = userdata.clear_finished_checkpoints()
        self.assertEqual(result["cleared"], 1)
        self.assertIsNone(userdata.read_text_checkpoint("demo", "https://x/1"))
        self.assertIsNotNone(userdata.read_text_checkpoint("demo", "https://x/2"))

    def test_duplicate_key_upsert_no_duplicate(self):
        userdata.record_text_checkpoint("demo", "https://x/3", 1, 9)
        userdata.record_text_checkpoint("demo", "https://x/3", 4, 9)
        data = userdata.export_data()
        self.assertEqual(len(data["text_checkpoints"]), 1)
        self.assertEqual(data["text_checkpoints"]["demo|https://x/3"]["paragraph"], 4)

    def test_empty_identifier_rejected(self):
        result = userdata.record_text_checkpoint("", "", 1, 9)
        self.assertFalse(result["ok"])

    def test_concurrent_record_read_no_corruption(self):
        def worker(i):
            for step in range(20):
                userdata.record_text_checkpoint("demo", f"https://x/{i}", step, 9)
                userdata.read_text_checkpoint("demo", f"https://x/{i}")

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        data = userdata.export_data()["text_checkpoints"]
        self.assertEqual(len(data), 6)
        for row in data.values():
            self.assertEqual(row["paragraph_count"], 9)

    def test_sqlite_roundtrip_preserves_done_flag(self):
        userdata.record_text_checkpoint("demo", "https://x/4", 9, 9)
        storage.ensure_enabled(sources=[])
        reloaded = storage.load_userdata()
        cp = reloaded["text_checkpoints"]["demo|https://x/4"]
        self.assertEqual(cp["paragraph"], 9)
        self.assertTrue(cp["done"])

    def test_import_merge_keeps_finished_flag(self):
        userdata.record_text_checkpoint("demo", "https://x/5", 3, 9)
        remote = {"userdata": {"text_checkpoints": {
            "demo|https://x/5": {"provider": "demo", "url": "https://x/5", "paragraph": 9,
                                  "paragraph_count": 9, "text_hash": "h", "title": "五",
                                  "series": "作品", "done": True, "updated": 200.0}}}}
        userdata.import_data(remote, merge=True)
        cp = userdata.read_text_checkpoint("demo", "https://x/5")
        self.assertEqual(cp["paragraph"], 9)
        self.assertTrue(cp["done"])


class QueuePriorityPersistenceTests(OfflineAlpha8Base):
    def test_priority_persists_across_reload(self):
        tasks = [
            {"source": "demo", "url": "https://example.com/h", "title": "高", "priority": "high"},
            {"source": "demo", "url": "https://example.com/n", "title": "普通", "priority": "normal"},
            {"source": "demo", "url": "https://example.com/l", "title": "低", "priority": "low"},
        ]
        reader2.enqueue(tasks)
        reader2.reset_cache()
        reader2._load_queue()
        jobs = {j["url"]: j for j in reader2._STATE["jobs"].values()}
        self.assertEqual(jobs["https://example.com/h"]["priority"], "high")
        self.assertEqual(jobs["https://example.com/n"]["priority"], "normal")
        self.assertEqual(jobs["https://example.com/l"]["priority"], "low")

    def test_chinese_priority_normalized_on_reload(self):
        reader2.enqueue([{"source": "demo", "url": "https://example.com/zh",
                          "title": "中文", "priority": "高"}])
        reader2.reset_cache()
        reader2._load_queue()
        jobs = list(reader2._STATE["jobs"].values())
        self.assertEqual(jobs[0]["priority"], "high")

    def test_over_limit_enqueue_rejected(self):
        many = [{"source": "demo", "url": f"https://example.com/{i}", "title": str(i)}
                for i in range(reader2.MAX_TASKS + 1)]
        with self.assertRaises(ValueError):
            reader2.enqueue(many)

    def test_duplicate_series_dedup_summary(self):
        tasks = [
            {"source": "demo", "url": "https://example.com/s1", "title": "系列", "series": "甲"},
            {"source": "demo", "url": "https://example.com/s2", "title": "系列", "series": "甲"},
            {"source": "demo", "url": "https://example.com/s3", "title": "新系列", "series": "乙"},
        ]
        first = reader2.bulk_enqueue(tasks)
        self.assertEqual(first["queued"], 3)
        second = reader2.bulk_enqueue([tasks[0], tasks[2]])
        self.assertEqual(second["queued"], 0)


if __name__ == "__main__":
    unittest.main()
