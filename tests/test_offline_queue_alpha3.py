# -*- coding: utf-8 -*-
"""5.0.0-alpha.3 离线缓存：批量入队、暂停/恢复、仅重试失败、队列持久化、断点续传、LRU 保护。

不发起真实网络请求：通过注入假的 reading/providers 模块驱动 `_run_job`，
验证断点续传不重复下载已完成页、损坏临时包被清理、活跃任务不被配额淘汰。
"""
import json
import hashlib
import shutil
import sys
import tempfile
import types
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import reader2  # noqa: E402


class FakeReader:
    """假阅读器：固定 3 页，image 返回确定性字节。"""

    @staticmethod
    def chapter_id(source, url):
        return hashlib.md5(f"{source}|{url}".encode("utf-8")).hexdigest()

    @staticmethod
    def manifest(provider, url):
        return {"mode": "image", "title": "第一话", "series": "离线作品", "count": 3,
                "url": url, "text": ""}

    @staticmethod
    def image(key, index, source=None, url=None):
        return "image/png", b"page-" + str(index).encode("ascii")


class OfflineQueueAlpha3Tests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="mj-offline-a3-"))
        self.saved = (reader2.OFFLINE_DIR, reader2.NOTES_FILE)
        reader2.OFFLINE_DIR = self.root / "offline"
        reader2.NOTES_FILE = self.root / "reader-notes.json"
        reader2.reset_cache()
        # 套件内直接驱动 _run_job / _next_job，不启动常驻后台线程，避免残留 worker 抢跑。
        self._saved_ensure_worker = reader2._ensure_worker
        reader2._ensure_worker = lambda: None
        self._saved_modules = {}
        for mod in ("reading", "providers"):
            self._saved_modules[mod] = sys.modules.get(mod)

    def tearDown(self):
        reader2._ensure_worker = self._saved_ensure_worker
        reader2.reset_cache()
        reader2.OFFLINE_DIR, reader2.NOTES_FILE = self.saved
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

    def _make_tmp(self, target, pages):
        reader2.OFFLINE_DIR.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(target, "w") as book:
            for index in range(pages):
                book.writestr(f"p{index:04d}.img", b"old-" + str(index).encode())
        return target

    # ---- 批量入队去重合并 ----
    def test_bulk_enqueue_dedup_and_summary(self):
        reader2.pause()  # 暂停后台线程，避免与状态断言竞争
        tasks = [
            {"source": "demo", "url": "https://example.com/ch/1", "title": "第一话", "series": "作品"},
            {"source": "demo", "url": "https://example.com/ch/2", "title": "第二话", "series": "作品"},
        ]
        first = reader2.bulk_enqueue(tasks)
        self.assertEqual(first["queued"], 2)
        self.assertEqual(first["done"], 0)
        # 重复提交同一章节：不产生重复任务
        second = reader2.bulk_enqueue([tasks[0]])
        self.assertEqual(second["queued"], 0)
        self.assertEqual(second["done"], 0)
        status = reader2.status()
        self.assertEqual(status["queued"], 2)

    # ---- 暂停 / 恢复 ----
    def test_pause_resume_blocks_queue(self):
        reader2.pause()  # 先暂停，确保任务留在队列里不被后台线程领取
        reader2.enqueue([{"source": "demo", "url": "https://example.com/ch/1"}])
        self.assertTrue(reader2.is_paused())
        self.assertIsNone(reader2._next_job())
        status = reader2.status()
        self.assertTrue(status["paused"])
        reader2.resume()
        self.assertFalse(reader2.is_paused())
        job = reader2._next_job()
        self.assertIsNotNone(job)
        self.assertEqual(job["state"], "running")

    # ---- 仅重试失败/取消任务 ----
    def test_retry_all_only_requeues_failed(self):
        reader2.enqueue([{"source": "demo", "url": "https://example.com/ch/1"}])
        old = next(iter(reader2._STATE["jobs"].values()))
        reader2._STATE["jobs"].pop(old["id"])
        err_job = dict(old)
        err_job.update({"id": "err1", "state": "error", "error": "网络抖动"})
        reader2._STATE["jobs"]["err1"] = err_job
        reader2._STATE["order"] = ["err1"]

        done_job = {"id": "done1", "key": "b" * 32, "provider": "demo",
                    "url": "https://example.com/ch/9", "title": "已完成", "series": "作品",
                    "state": "done", "done": 1, "total": 1, "bytes": 1, "error": "",
                    "wifi_only": False, "attempts": 0, "skipped": 0,
                    "added_at": 1, "updated_at": 1}
        reader2._STATE["jobs"]["done1"] = done_job
        reader2._STATE["order"].append("done1")

        result = reader2.retry_all()
        self.assertEqual(result["retried"], 1)
        self.assertEqual(reader2._STATE["jobs"]["err1"]["state"], "queued")
        self.assertEqual(reader2._STATE["jobs"]["err1"]["error"], "")
        self.assertEqual(reader2._STATE["jobs"]["err1"]["attempts"], 1)
        self.assertEqual(reader2._STATE["jobs"]["done1"]["state"], "done")

    # ---- 队列跨重启持久化 ----
    def test_queue_persists_across_reset(self):
        reader2.pause()
        reader2.enqueue([
            {"source": "demo", "url": "https://example.com/ch/1", "title": "第一话"},
            {"source": "demo", "url": "https://example.com/ch/2", "title": "第二话"},
        ])
        self.assertTrue(reader2._queue_file().is_file())
        saved = json.loads(reader2._queue_file().read_text(encoding="utf-8"))
        self.assertEqual(len(saved["jobs"]), 2)

        # 模拟重启：清空内存后重新加载队列（先暂停，避免后台线程抢跑）
        reader2.reset_cache()
        reader2.pause()
        reader2._ensure_worker()
        status = reader2.status()
        self.assertEqual(status["queued"], 2)
        keys = {job["key"] for job in reader2._STATE["jobs"].values()}
        self.assertEqual(len(keys), 2)

    def test_interrupted_running_job_restored_as_queued(self):
        reader2.enqueue([{"source": "demo", "url": "https://example.com/ch/1"}])
        job = next(iter(reader2._STATE["jobs"].values()))
        job["state"] = "running"
        job["done"] = 2
        reader2._save_queue()
        reader2.reset_cache()
        reader2._load_index()
        restored = next(iter(reader2._STATE["jobs"].values()))
        self.assertEqual(restored["state"], "queued")
        self.assertEqual(restored["done"], 2)

    # ---- 断点续传：已有分页跳过，损坏临时包清理 ----
    def test_resume_skips_existing_pages(self):
        self._install_fake_reader()
        reader2.pause()  # 阻止后台线程抢跑，直接驱动 _run_job 验证续传
        reader2.enqueue([{"source": "demo", "url": "https://example.com/ch/1", "title": "第一话"}])
        job = next(iter(reader2._STATE["jobs"].values()))
        tmp = reader2.OFFLINE_DIR / f"{job['key']}.tmp"
        self._make_tmp(tmp, 2)

        reader2._run_job(job)
        self.assertEqual(job["state"], "done")
        self.assertEqual(job["skipped"], 2)
        self.assertEqual(job["done"], 3)
        self.assertTrue(reader2._offline_path(job["key"]).is_file())
        self.assertFalse(tmp.exists())

        # 损坏的临时包被清理，从头续传
        job2 = reader2.enqueue([{"source": "demo", "url": "https://example.com/ch/2"}])[0]
        bad_tmp = reader2.OFFLINE_DIR / f"{job2['key']}.tmp"
        bad_tmp.write_bytes(b"not a zip")
        self.assertEqual(reader2._existing_pages(bad_tmp), 0)
        self.assertFalse(bad_tmp.exists())

    # ---- LRU 配额淘汰不误删活跃任务 ----
    def test_lru_keeps_active_jobs(self):
        reader2.OFFLINE_DIR.mkdir(parents=True, exist_ok=True)
        reader2._STATE["loaded"] = True
        reader2._STATE["quota"] = 64 * 1024 * 1024
        reader2._STATE["index"] = {
            "a" * 32: {"key": "a" * 32, "bytes": 40 * 1024 * 1024, "last_access": 1, "created_at": 1},
            "b" * 32: {"key": "b" * 32, "bytes": 40 * 1024 * 1024, "last_access": 2, "created_at": 2},
        }
        for key in ("a" * 32, "b" * 32):
            (reader2.OFFLINE_DIR / f"{key}.zip").write_bytes(b"x")
        # b 是正在下载的活跃任务，配额紧张也不得删除
        reader2._STATE["jobs"]["job-b"] = {"id": "job-b", "key": "b" * 32, "state": "running",
                                           "done": 1, "total": 3}
        removed = reader2._trim_lru()
        self.assertEqual(removed, ["a" * 32])
        self.assertIn("b" * 32, reader2._STATE["index"])
        self.assertTrue((reader2.OFFLINE_DIR / ("b" * 32 + ".zip")).exists())

    # ---- 状态聚合字段 ----
    def test_status_aggregates_counts(self):
        reader2.pause()
        reader2.enqueue([{"source": "demo", "url": "https://example.com/ch/1"}])
        status = reader2.status()
        for field in ("queued", "running_jobs", "done_jobs", "error_jobs", "cancelled_jobs",
                      "skipped_pages", "paused"):
            self.assertIn(field, status)
        self.assertEqual(status["queued"], 1)
        self.assertEqual(status["skipped_pages"], 0)


if __name__ == "__main__":
    unittest.main()
