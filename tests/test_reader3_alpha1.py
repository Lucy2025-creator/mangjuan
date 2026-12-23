# -*- coding: utf-8 -*-
"""5.0.0-alpha.1 阅读器 3.0 测试：离线缓存、翻译缓存键、译文框布局静态校验。

所有离线/缓存用例都落在 .test-tmp 临时目录，不访问外网；
网络读取通过替换 reading.manifest / reading.image 的桩函数完成。
"""
import json
import shutil
import subprocess
import unittest
import zipfile
from pathlib import Path

import providers as p
import reading
import reader2
import translation

ROOT = Path(__file__).resolve().parent.parent
TMP = ROOT / ".test-tmp"


class OfflineCacheTests(unittest.TestCase):
    def setUp(self):
        TMP.mkdir(exist_ok=True)
        self.root = TMP / f"reader3-{id(self)}"
        self.root.mkdir(parents=True)
        self.saved = (reader2.OFFLINE_DIR, reader2.NOTES_FILE)
        reader2.OFFLINE_DIR = self.root / "offline"
        reader2.NOTES_FILE = self.root / "reader-notes.json"
        reader2.reset_cache()
        self._orig_manifest = reading.manifest
        self._orig_image = reading.image
        self._orig_ensure_worker = reader2._ensure_worker
        # 测试内不启动后台下载线程，由用例直接调用 _run_job，避免并发竞态。
        reader2._ensure_worker = lambda: None
        self.image_calls = []

    def tearDown(self):
        reader2.reset_cache()
        reader2.OFFLINE_DIR, reader2.NOTES_FILE = self.saved
        reading.manifest = self._orig_manifest
        reading.image = self._orig_image
        reader2._ensure_worker = self._orig_ensure_worker
        shutil.rmtree(self.root, ignore_errors=True)

    def _patch_reader(self, pages=2, text="正文段落。", fail_on=None):
        self.image_calls = []

        def manifest(source, url):
            return {"mode": "image", "count": pages, "title": "第一话",
                    "series": "作品A", "url": url, "text": text}

        def image(key, page, source="", url=""):
            self.image_calls.append(page)
            if fail_on is not None and page in fail_on:
                raise p.SourceError("模拟下载失败")
            return "image/png", bytes([page + 1, 2, 3])

        reading.manifest = manifest
        reading.image = image

    def _enqueue(self, url, **extra):
        task = {"source": "demo", "url": url, "title": "第一话", "series": "作品A"}
        task.update(extra)
        return reader2.enqueue([task])[0]

    def test_image_job_runs_and_saves_offline(self):
        self._patch_reader(pages=2)
        job = self._enqueue("https://example.com/ch/1")
        reader2._run_job(reader2._STATE["jobs"][job["id"]])
        item = reader2.chapter("demo", "https://example.com/ch/1")
        self.assertTrue(item["offline"])
        self.assertTrue(item["saved"])
        self.assertEqual(item["count"], 2)
        media, raw = reader2.image(item["id"], 0)
        self.assertEqual(media, "image/png")
        self.assertEqual(raw, b"\x01\x02\x03")
        self.assertIsNone(reader2.image(item["id"], 9))
        row = reader2._STATE["index"][item["id"]]
        self.assertFalse(row["wifi_only"])
        self.assertGreater(row["bytes"], 0)

    def test_wifi_only_flag_roundtrip(self):
        self._patch_reader(pages=1)
        job = self._enqueue("https://example.com/w", wifi_only=True)
        self.assertTrue(job["wifi_only"])
        reader2._run_job(reader2._STATE["jobs"][job["id"]])
        row = reader2._STATE["index"][job["key"]]
        self.assertTrue(row["wifi_only"])
        status = reader2.status()
        self.assertTrue(any(item["wifi_only"] for item in status["items"]))

    def test_retry_resumes_partial_download(self):
        self._patch_reader(pages=2)
        job = self._enqueue("https://example.com/resume")
        job_state = reader2._STATE["jobs"][job["id"]]
        reader2.OFFLINE_DIR.mkdir(parents=True, exist_ok=True)
        tmp = reader2.OFFLINE_DIR / f"{job['key']}.tmp"
        with zipfile.ZipFile(tmp, "w") as book:
            book.writestr("p0000.img", b"image/png\n\x01\x02\x03")
        job_state["state"] = "error"
        job_state["done"] = 1
        retried = reader2.retry(job["id"])
        self.assertEqual(retried["state"], "queued")
        reader2._run_job(job_state)
        self.assertEqual(job_state["done"], 2)
        # 断点续传：只补下载缺失的第 1 页，不重复拉第 0 页。
        self.assertEqual(self.image_calls, [1])
        item = reader2.chapter("demo", "https://example.com/resume")
        self.assertIsNotNone(item)
        self.assertEqual(item["count"], 2)

    def test_cancel_running_job_and_retry(self):
        self._patch_reader(pages=3)
        job = self._enqueue("https://example.com/cancel")
        job_state = reader2._STATE["jobs"][job["id"]]
        job_state["cancel"] = True
        reader2._run_job(job_state)
        self.assertEqual(job_state["state"], "cancelled")
        self.assertTrue((reader2.OFFLINE_DIR / f"{job['key']}.tmp").exists())
        reader2.retry(job["id"])
        reader2._run_job(job_state)
        self.assertEqual(job_state["state"], "done")
        self.assertEqual(job_state["done"], 3)

    def test_failed_job_retries_after_recover(self):
        self._patch_reader(pages=2, fail_on={0})
        job = self._enqueue("https://example.com/fail")
        job_state = reader2._STATE["jobs"][job["id"]]
        reader2._run_job(job_state)
        self.assertEqual(job_state["state"], "error")
        self.assertTrue(job_state["error"])
        # 恢复可用后重试成功。
        self._patch_reader(pages=2)
        reader2.retry(job["id"])
        reader2._run_job(job_state)
        self.assertEqual(job_state["state"], "done")
        self.assertEqual(job_state["done"], 2)

    def test_batch_remove_by_keys_and_series(self):
        series_by_url = {"https://example.com/a": "作品A", "https://example.com/b": "作品A",
                         "https://example.com/c": "作品B"}

        def manifest(source, url):
            return {"mode": "image", "count": 1, "title": "第一话",
                    "series": series_by_url[url], "url": url, "text": "正文。"}

        reading.manifest = manifest
        reading.image = lambda key, page, source="", url="": ("image/png", b"\x01\x02\x03")
        k1 = reader2._key("demo", "https://example.com/a")
        k2 = reader2._key("demo", "https://example.com/b")
        k3 = reader2._key("demo", "https://example.com/c")
        for url in series_by_url:
            job = self._enqueue(url, series=series_by_url[url])
            reader2._run_job(reader2._STATE["jobs"][job["id"]])
        self.assertEqual(reader2.remove_many([k1, k2]), 2)
        self.assertFalse((reader2.OFFLINE_DIR / f"{k1}.zip").exists())
        self.assertFalse((reader2.OFFLINE_DIR / f"{k2}.zip").exists())
        self.assertEqual(reader2.remove_series("作品B"), 1)
        self.assertFalse((reader2.OFFLINE_DIR / f"{k3}.zip").exists())

    def test_remove_many_skips_invalid_keys(self):
        self._patch_reader(pages=1)
        job = self._enqueue("https://example.com/keep")
        reader2._run_job(reader2._STATE["jobs"][job["id"]])
        removed = reader2.remove_many(["../bad", "", "not-a-key", job["key"]])
        self.assertEqual(removed, 1)

    def test_quota_trim_removes_least_recent(self):
        reader2.OFFLINE_DIR.mkdir(parents=True, exist_ok=True)
        reader2._STATE["loaded"] = True
        reader2._STATE["quota"] = 64 * 1024 * 1024
        reader2._STATE["index"] = {
            "a" * 32: {"key": "a" * 32, "bytes": 40 * 1024 * 1024, "last_access": 1, "created_at": 1},
            "b" * 32: {"key": "b" * 32, "bytes": 40 * 1024 * 1024, "last_access": 2, "created_at": 2},
        }
        for key in ("a" * 32, "b" * 32):
            (reader2.OFFLINE_DIR / f"{key}.zip").write_bytes(b"x")
        removed = reader2._trim_lru(keep="b" * 32)
        self.assertEqual(removed, ["a" * 32])
        self.assertIn("b" * 32, reader2._STATE["index"])

    def test_chapter_lookup_rejects_invalid_key(self):
        self.assertIsNone(reader2.chapter("../x", "https://example.com"))
        self.assertIsNone(reader2.image("../x", 0))
        with self.assertRaises(ValueError):
            reader2.remove("../x")

    def test_enqueue_validation(self):
        with self.assertRaises(ValueError):
            reader2.enqueue([])
        with self.assertRaises(ValueError):
            reader2.enqueue([{"source": "demo", "url": "ftp://x"}])
        with self.assertRaises(ValueError):
            reader2.enqueue([{"source": "demo", "url": "https://example.com/x"}] * 301)

    def test_clear_removes_packages_and_orphans(self):
        self._patch_reader(pages=1)
        job = self._enqueue("https://example.com/clear")
        reader2._run_job(reader2._STATE["jobs"][job["id"]])
        self.assertTrue((reader2.OFFLINE_DIR / f"{job['key']}.zip").is_file())
        self.assertEqual(reader2.clear(), 1)
        self.assertFalse((reader2.OFFLINE_DIR / f"{job['key']}.zip").exists())


class TranslationCacheKeyTests(unittest.TestCase):
    def setUp(self):
        TMP.mkdir(exist_ok=True)
        self.root = TMP / f"trans3-{id(self)}"
        self.root.mkdir(parents=True)
        self._orig_root = translation.ROOT
        translation.ROOT = self.root

    def tearDown(self):
        translation.ROOT = self._orig_root
        shutil.rmtree(self.root, ignore_errors=True)

    def test_cache_key_stable_for_same_inputs(self):
        p1 = translation.cache_path_for("k" * 32, 3, None, "ja")
        p2 = translation.cache_path_for("k" * 32, 3, None, "ja")
        self.assertEqual(p1, p2)
        self.assertEqual(p1.parent, self.root / "translation-cache")

    def test_cache_key_differs_by_model_provider_language_region(self):
        orig_model, orig_provider = translation._model, translation._provider
        try:
            translation._model = lambda: "model-a"
            translation._provider = lambda: "ollama"
            base = translation.cache_path_for("k" * 32, 1, None, "ja")

            translation._model = lambda: "model-b"
            self.assertNotEqual(base, translation.cache_path_for("k" * 32, 1, None, "ja"))

            translation._model = lambda: "model-a"
            translation._provider = lambda: "openai"
            self.assertNotEqual(base, translation.cache_path_for("k" * 32, 1, None, "ja"))

            self.assertNotEqual(base, translation.cache_path_for("k" * 32, 1, None, "en"))
            self.assertNotEqual(base, translation.cache_path_for("k" * 32, 1, [10, 20, 30, 40], "ja"))
        finally:
            translation._model, translation._provider = orig_model, orig_provider

    def test_is_cached_roundtrip_and_miss(self):
        path = translation.cache_path_for("k" * 32, 2, None, "ja")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"lines": [{"jp": "本", "zh": "书", "box": None}],
                                    "model": "x"}), encoding="utf-8")
        self.assertTrue(translation.is_cached("k" * 32, 2, "ja"))
        self.assertFalse(translation.is_cached("k" * 32, 3, "ja"))
        self.assertFalse(translation.is_cached("k" * 32, 2, "en"))

    def test_switching_model_invalidates_old_cache(self):
        orig_model, orig_provider = translation._model, translation._provider
        try:
            # 固定 provider=ollama：该用例验证 _model() 切换；MTU 后端的缓存键由
            # host+translator 组成（见 test_cache_key_differs_by_model_provider_language_region）。
            translation._provider = lambda: "ollama"
            translation._model = lambda: "model-a"
            path = translation.cache_path_for("k" * 32, 5, None, "ja")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({"lines": [{"jp": "a", "zh": "甲", "box": None}]}),
                            encoding="utf-8")
            self.assertTrue(translation.is_cached("k" * 32, 5, "ja"))
            translation._model = lambda: "model-b"
            self.assertFalse(translation.is_cached("k" * 32, 5, "ja"))
        finally:
            translation._model, translation._provider = orig_model, orig_provider


class Reader3LayoutStaticTests(unittest.TestCase):
    def test_reader3_layout_harness_passes(self):
        harness = ROOT / "tests" / "reader3_layout_check.js"
        proc = subprocess.run(["node", str(harness)], capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("modes", proc.stdout)

    def test_reader_js_exposes_pure_layout_functions(self):
        source = (ROOT / "reader.js").read_text(encoding="utf-8")
        for symbol in ("layoutTranslationBoxes", "boxToPx", "rectIou", "findFreeSlot"):
            self.assertIn(symbol, source)
        self.assertIn("window.MJReader3", source)


if __name__ == "__main__":
    unittest.main()
