import json
import shutil
import unittest
import zipfile
from pathlib import Path

import reading
import reader2
import userdata


class Reader2Alpha7Tests(unittest.TestCase):
    def setUp(self):
        base = Path(__file__).resolve().parent.parent / ".test-tmp"
        base.mkdir(exist_ok=True)
        self.root = base / f"reader2-alpha7-{id(self)}"
        self.root.mkdir(parents=True)
        self.saved = (reader2.OFFLINE_DIR, reader2.NOTES_FILE, userdata.PATH)
        reader2.OFFLINE_DIR = self.root / "offline"
        reader2.NOTES_FILE = self.root / "reader-notes.json"
        userdata.PATH = self.root / "userdata.json"
        reader2.reset_cache()
        # 单测不启动后台下载线程，避免与 _next_job 手动领取竞争。
        self.saved_ensure = reader2._ensure_worker
        reader2._ensure_worker = lambda: None

    def tearDown(self):
        reader2.reset_cache()
        reader2._ensure_worker = self.saved_ensure
        reader2.OFFLINE_DIR, reader2.NOTES_FILE, userdata.PATH = self.saved
        shutil.rmtree(self.root, ignore_errors=True)

    def make_chapter(self, source="demo", url="https://example.com/ch/1", mode="text"):
        key = reading.chapter_id(source, url)
        reader2.OFFLINE_DIR.mkdir(parents=True, exist_ok=True)
        meta = {"id": key, "provider": source, "url": url, "title": "第一话", "series": "作品",
                "mode": mode, "count": 1, "offline": True, "text_hash": "hash-001",
                "files": [["p0000.img"]]}
        with zipfile.ZipFile(reader2.OFFLINE_DIR / f"{key}.zip", "w") as book:
            book.writestr("mangjuan.json", json.dumps(meta, ensure_ascii=False))
        return key

    # ---- 文字章断点 ----

    def test_record_read_drop_checkpoint(self):
        ok = reader2.record_checkpoint(
            "demo", "https://example.com/ch/1", title="第一话", series="作品",
            paragraph=7, paragraph_count=42, text_hash="hash-001")
        self.assertTrue(ok["ok"])
        cp = reader2.read_checkpoint("demo", "https://example.com/ch/1", "作品", "第一话")
        self.assertIsNotNone(cp)
        self.assertEqual(cp["paragraph"], 7)
        self.assertEqual(cp["paragraph_count"], 42)
        self.assertEqual(cp["text_hash"], "hash-001")
        dropped = reader2.drop_checkpoint(ok["key"])
        self.assertTrue(dropped["ok"])
        self.assertIsNone(reader2.read_checkpoint("demo", "https://example.com/ch/1"))

    def test_no_checkpoint_returns_none_and_manifest_has_none(self):
        key = self.make_chapter()
        self.assertIsNone(reader2.read_checkpoint("demo", "https://example.com/ch/1"))
        item = reader2.chapter("demo", "https://example.com/ch/1")
        self.assertIsNone(item["checkpoint"])
        item2 = reader2.chapter_by_key(key)
        self.assertIsNone(item2["checkpoint"])

    def test_manifest_attaches_checkpoint_after_record(self):
        key = self.make_chapter()
        reader2.record_checkpoint(
            "demo", "https://example.com/ch/1", title="第一话", series="作品",
            paragraph=3, paragraph_count=20, text_hash="hash-001")
        item = reader2.chapter("demo", "https://example.com/ch/1")
        self.assertEqual(item["checkpoint"]["paragraph"], 3)
        item2 = reader2.chapter_by_key(key)
        self.assertEqual(item2["checkpoint"]["paragraph"], 3)

    # ---- 队列优先级 ----

    def test_priority_normalized_and_exposed(self):
        reader2.enqueue([
            {"source": "demo", "url": "https://example.com/high", "priority": "高"},
            {"source": "demo", "url": "https://example.com/normal", "priority": "普通"},
            {"source": "demo", "url": "https://example.com/low", "priority": "低"},
            {"source": "demo", "url": "https://example.com/legacy"},
        ])
        jobs = {j["url"]: j for j in reader2.status()["jobs"]}
        self.assertEqual(jobs["https://example.com/high"]["priority"], "high")
        self.assertEqual(jobs["https://example.com/normal"]["priority"], "normal")
        self.assertEqual(jobs["https://example.com/low"]["priority"], "low")
        self.assertEqual(jobs["https://example.com/legacy"]["priority"], "normal")

    def test_next_job_picks_high_before_normal_before_low(self):
        reader2.enqueue([
            {"source": "demo", "url": "https://example.com/low", "priority": "low"},
            {"source": "demo", "url": "https://example.com/high", "priority": "high"},
            {"source": "demo", "url": "https://example.com/normal", "priority": "normal"},
        ])
        first = reader2._next_job()
        second = reader2._next_job()
        third = reader2._next_job()
        self.assertEqual(first["url"], "https://example.com/high")
        self.assertEqual(second["url"], "https://example.com/normal")
        self.assertEqual(third["url"], "https://example.com/low")

    def test_bulk_enqueue_preserves_priority(self):
        result = reader2.bulk_enqueue([
            {"source": "demo", "url": "https://example.com/b1", "priority": "high"},
            {"source": "demo", "url": "https://example.com/b2", "priority": "low"},
        ])
        jobs = {j["url"]: j for j in result["jobs"]}
        self.assertEqual(jobs["https://example.com/b1"]["priority"], "high")
        self.assertEqual(jobs["https://example.com/b2"]["priority"], "low")

    def test_legacy_queue_row_defaults_to_normal(self):
        # 旧队列文件没有 priority 字段，恢复后应按普通优先级处理，不报错。
        reader2.OFFLINE_DIR.mkdir(parents=True, exist_ok=True)
        row = {"id": "legacy-1", "key": "a" * 32, "provider": "demo",
               "url": "https://example.com/legacy", "title": "旧任务", "series": "作品",
               "state": "queued", "done": 0, "total": 0, "bytes": 0, "error": "",
               "wifi_only": False, "attempts": 0, "skipped": 0,
               "added_at": 1, "updated_at": 1}
        (reader2.OFFLINE_DIR / "queue.json").write_text(
            json.dumps({"version": 1, "jobs": [row]}, ensure_ascii=False), encoding="utf-8")
        reader2._STATE["jobs"].clear()
        reader2._STATE["order"].clear()
        reader2._load_queue()
        job = reader2._STATE["jobs"]["legacy-1"]
        self.assertEqual(job["priority"], "normal")


if __name__ == "__main__":
    unittest.main()
