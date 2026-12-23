import json
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import sourcepack  # noqa: E402
import storage  # noqa: E402
import userdata  # noqa: E402


class Storage4Tests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="mj40-"))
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
        (self.root / "settings.json").write_text(json.dumps({"reader": {"theme": "dark"}}, ensure_ascii=False),
                                                 encoding="utf-8")
        (self.root / "reader-notes.json").write_text(json.dumps({
            "version": 1, "chapters": {"c" * 32: [{"id": "n1", "type": "note", "paragraph": 1,
                                                    "text": "x", "note": "测试批注", "updated_at": 10}]}},
            ensure_ascii=False), encoding="utf-8")

    def tearDown(self):
        if storage.DB_PATH.exists():
            for suffix in ("", "-wal", "-shm"):
                Path(str(storage.DB_PATH) + suffix).unlink(missing_ok=True)
        (storage.ROOT, storage.DB_PATH, storage.BACKUP_DIR, storage.PREFS_PATH,
         sourcepack.PACK_DIR, sourcepack.CUSTOM_FILE, sourcepack.STATE_FILE,
         userdata.PATH) = self.saved
        shutil.rmtree(self.root, ignore_errors=True)

    def _seed(self):
        userdata.record_progress("jisu", "https://1kkk.com/1", 3, 20, series="作品A", series_url="https://1kkk.com/1")
        userdata.record_progress("dm5", "https://dm5.com/2", 7, 30, series="作品B", series_url="https://dm5.com/2")
        userdata.toggle_favorite({"url": "https://1kkk.com/1", "title": "作品A", "provider": "jisu"})
        userdata.record_search("海贼王")
        with userdata.LOCK:
            d = userdata._load()
            d["bookmarks"] = [{"id": "b1", "title": "作品A", "url": "https://1kkk.com/1", "page": 2,
                               "paragraph": 1, "text": "hello", "note": "书签", "updated_at": 50}]
            d["achievements"]["events"] = {"read": 5}
            userdata._save(d)

    def test_migrate_roundtrip_shelf_graph_and_rollback(self):
        self._seed()
        before = userdata.export_data()
        self.assertFalse(storage.active())
        result = storage.migrate(sources=[{"id": "jisu", "name": "极速漫画", "lang": "zh",
                                           "home": "https://www.1kkk.com"}])
        self.assertTrue(result["ok"])
        self.assertTrue(result["active"])
        self.assertTrue((storage.BACKUP_DIR / result["backup"]).is_file())
        counts = storage.status()["counts"]
        self.assertEqual(counts["progress"], 2)
        self.assertEqual(counts["favorites"], 1)
        self.assertEqual(counts["sources"], 1)
        self.assertEqual(counts["bookmarks"], 1)
        self.assertEqual(counts["search_history"], 1)
        self.assertEqual(counts["reader_notes"], 1)
        self.assertEqual(counts["achievement_events"], 1)
        self.assertEqual(storage.status()["integrity"], "ok")
        self.assertEqual(set(userdata.export_data()["progress"]), set(before["progress"]))

        # 迁移后写入走 SQLite，JSON 文件不再变
        userdata.record_progress("wuqi", "https://x/c", 1, 9, series="作品C", series_url="https://x/c")
        after = userdata.export_data()
        self.assertEqual(len(after["progress"]), 3)
        self.assertEqual(json.loads(userdata.PATH.read_text(encoding="utf-8"))["progress"].keys(),
                         before["progress"].keys())
        shelf = storage.list_shelf()
        self.assertEqual(shelf["total"], 3)
        self.assertTrue(any(item["favorited"] for item in shelf["items"]))
        wid = next(item["work_id"] for item in shelf["items"] if item["series"] == "作品A")
        graph = storage.graph_neighbors(wid)
        self.assertEqual(graph["title"], "作品A")
        self.assertTrue(graph["editions"])
        edition_id = graph["editions"][0]["id"]
        storage.upsert_chapters(edition_id, [{"url": "https://1kkk.com/1/1", "title": "第1话", "number": 1},
                                             {"url": "https://1kkk.com/1/2", "title": "第2话", "number": 2}])
        graph = storage.graph_neighbors(wid)
        self.assertEqual(graph["editions"][0]["chapters"], 2)

        # 回滚：JSON 恢复为迁移前，SQLite 停用并留档
        rolled = storage.rollback()
        self.assertTrue(rolled["ok"])
        self.assertFalse(storage.active())
        self.assertFalse(storage.DB_PATH.exists())
        self.assertTrue(any(storage.BACKUP_DIR.glob("rolledback-*.sqlite3")))
        restored = userdata.export_data()
        self.assertEqual(set(restored["progress"]), set(before["progress"]))
        self.assertEqual(restored["bookmarks"][0]["id"], "b1")

    def test_migrate_idempotent_force_and_empty(self):
        first = storage.migrate()
        self.assertTrue(first["ok"])
        second = storage.migrate()
        self.assertTrue(second.get("already"))
        third = storage.migrate(force=True)
        self.assertTrue(third["ok"])
        self.assertGreaterEqual(len(list(storage.BACKUP_DIR.glob("backup-*.zip"))), 2)
        self.assertEqual(storage.status()["counts"]["progress"], 0)

    def test_large_shelf_performance(self):
        with userdata.LOCK:
            d = userdata._load()
            now = time.time()
            for i in range(1200):
                d["progress"][f"k{i}"] = {"provider": "jisu", "url": f"https://x/w{i}", "page": i,
                                          "count": 100, "title": f"作品{i}", "series": f"作品{i}",
                                          "series_url": f"https://x/w{i}", "chapter_id": "", "updated": now + i}
            d["favorites"] = [{"url": f"https://x/w{i}", "title": f"作品{i}", "provider": "jisu",
                               "added": now + i} for i in range(300)]
            userdata._save(d)
        storage.migrate()
        started = time.monotonic()
        page = storage.list_shelf(limit=60, offset=0)
        elapsed = time.monotonic() - started
        self.assertEqual(page["total"], 1200)
        self.assertEqual(len(page["items"]), 60)
        self.assertEqual(page["items"][0]["title"], "作品1199")
        self.assertLess(elapsed, 2.0)
        loaded = userdata.export_data()
        self.assertEqual(len(loaded["progress"]), 1200)
        self.assertEqual(len(loaded["favorites"]), 300)


if __name__ == "__main__":
    unittest.main()