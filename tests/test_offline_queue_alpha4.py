# -*- coding: utf-8 -*-
"""5.0.0-alpha.4 离线增强：网络模式放行、任务删除清理、文字章正文哈希断点校验。

不发起真实网络请求：注入假的 reading/providers 模块驱动 `_run_job`。
"""
import hashlib
import json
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
    """假阅读器：可按 URL 切换图页/文字章。"""

    @staticmethod
    def chapter_id(source, url):
        return hashlib.md5(f"{source}|{url}".encode("utf-8")).hexdigest()

    @staticmethod
    def manifest(provider, url):
        if "text" in url:
            return {"mode": "text", "title": "文字章", "series": "离线作品", "url": url,
                    "text": "这是正文第一段。\n这是正文第二段。"}
        return {"mode": "image", "title": "第一话", "series": "离线作品", "count": 2,
                "url": url, "text": ""}

    @staticmethod
    def image(key, index, source=None, url=None):
        return "image/png", b"page-" + str(index).encode("ascii")


class OfflineAlpha4Tests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="mj-offline-a4-"))
        self.saved = (reader2.OFFLINE_DIR, reader2.NOTES_FILE)
        reader2.OFFLINE_DIR = self.root / "offline"
        reader2.NOTES_FILE = self.root / "reader-notes.json"
        reader2.reset_cache()
        # 套件内直接驱动领取/下载，不启动常驻后台线程，避免残留 worker 抢跑。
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

    # ---- 网络模式：wifi_only 在移动网络下等待，不被领取 ----
    def test_wifi_only_wait_on_cellular(self):
        reader2.pause()
        reader2.enqueue([
            {"source": "demo", "url": "https://example.com/ch/1", "wifi_only": True},
            {"source": "demo", "url": "https://example.com/ch/2", "wifi_only": False},
        ])
        reader2.set_network_mode("cellular")
        self.assertEqual(reader2.network_mode(), "cellular")

        jobs = list(reader2._STATE["jobs"].values())
        self.assertEqual([reader2._network_allows(j) for j in jobs], [False, True])
        status = reader2.status()
        self.assertEqual(status["waiting_network"], 1)

        # 临时解除暂停、停掉后台线程，直接驱动领取，避免与 worker 抢跑
        reader2._WORKER = None
        reader2._STATE["paused"] = False
        job = reader2._next_job()
        self.assertIsNotNone(job)
        self.assertEqual(job["url"], "https://example.com/ch/2")

        wifi_job = next(j for j in reader2._STATE["jobs"].values() if j["wifi_only"])
        self.assertEqual(wifi_job["state"], "queued")

        # 回到 Wi-Fi：wifi_only 任务可被领取
        reader2.set_network_mode("wifi")
        job2 = reader2._next_job()
        self.assertIsNotNone(job2)
        self.assertTrue(job2["wifi_only"])

    def test_offline_mode_blocks_all(self):
        reader2.pause()
        reader2.enqueue([{"source": "demo", "url": "https://example.com/ch/1"}])
        reader2.set_network_mode("offline")
        self.assertIsNone(reader2._next_job())
        reader2._WORKER = None
        reader2._STATE["paused"] = False
        reader2.set_network_mode("any")
        self.assertIsNotNone(reader2._next_job())

    # ---- 删除任务：队列/索引移除并清理临时包 ----
    def test_delete_job_removes_queue_and_tmp(self):
        reader2.pause()
        reader2.enqueue([{"source": "demo", "url": "https://example.com/ch/1"}])
        job = next(iter(reader2._STATE["jobs"].values()))
        tmp = reader2.OFFLINE_DIR / f"{job['key']}.tmp"
        reader2.OFFLINE_DIR.mkdir(parents=True, exist_ok=True)
        tmp.write_bytes(b"partial")

        self.assertTrue(reader2.delete_job(job["id"]))
        self.assertNotIn(job["id"], reader2._STATE["jobs"])
        self.assertNotIn(job["id"], reader2._STATE["order"])
        self.assertFalse(tmp.exists())
        # 重复删除返回 False
        self.assertFalse(reader2.delete_job(job["id"]))

    # ---- 文字章：正文哈希写入离线包，整章保存完整性可校验 ----
    def test_text_chapter_hash_saved(self):
        self._install_fake_reader()
        reader2.pause()
        job = reader2.enqueue([{"source": "demo", "url": "https://example.com/text/1"}])[0]
        reader2._run_job(job)
        self.assertEqual(job["state"], "done")

        path = reader2._offline_path(job["key"])
        with zipfile.ZipFile(path) as book:
            meta = json.loads(book.read("mangjuan.json"))
            text = book.read("text.txt").decode("utf-8")
        self.assertEqual(meta["mode"], "text")
        self.assertEqual(meta["text_hash"], hashlib.sha256(text.encode("utf-8")).hexdigest())
        self.assertIn("正文第一段", text)

    def test_text_hash_mismatch_resume_overwrites(self):
        self._install_fake_reader()
        reader2.pause()
        job = reader2.enqueue([{"source": "demo", "url": "https://example.com/text/1"}])[0]
        tmp = reader2.OFFLINE_DIR / f"{job['key']}.tmp"
        reader2.OFFLINE_DIR.mkdir(parents=True, exist_ok=True)
        # 上次中断暂存了旧正文（哈希与新抓取不一致）
        with zipfile.ZipFile(tmp, "w") as book:
            book.writestr("text.txt", "旧正文")

        reader2._run_job(job)
        self.assertEqual(job["state"], "done")
        with zipfile.ZipFile(reader2._offline_path(job["key"])) as book:
            meta = json.loads(book.read("mangjuan.json"))
            text = book.read("text.txt").decode("utf-8")
        self.assertEqual(meta["text_hash"], hashlib.sha256(text.encode("utf-8")).hexdigest())
        self.assertIn("正文第一段", text)


if __name__ == "__main__":
    unittest.main()
