import json
import shutil
import unittest
import zipfile
from pathlib import Path

import reading
import reader2


class Reader2Tests(unittest.TestCase):
    def setUp(self):
        base = Path(__file__).resolve().parent.parent / ".test-tmp"
        base.mkdir(exist_ok=True)
        self.root = base / f"reader2-{id(self)}"
        self.root.mkdir(parents=True)
        self.saved = (reader2.OFFLINE_DIR, reader2.NOTES_FILE)
        reader2.OFFLINE_DIR = self.root / "offline"
        reader2.NOTES_FILE = self.root / "reader-notes.json"
        reader2.reset_cache()

    def tearDown(self):
        reader2.reset_cache()
        reader2.OFFLINE_DIR, reader2.NOTES_FILE = self.saved
        shutil.rmtree(self.root, ignore_errors=True)

    def make_chapter(self, source="demo", url="https://example.com/ch/1", pages=2):
        key = reading.chapter_id(source, url)
        reader2.OFFLINE_DIR.mkdir(parents=True, exist_ok=True)
        meta = {"id": key, "provider": source, "url": url, "title": "第一话", "series": "作品",
                "mode": "image", "count": pages, "offline": True,
                "files": [[f"p{i:04d}.img"] for i in range(pages)]}
        with zipfile.ZipFile(reader2.OFFLINE_DIR / f"{key}.zip", "w") as book:
            for i in range(pages):
                book.writestr(f"p{i:04d}.img", b"image/png\n" + bytes([i + 1, 2, 3]))
            book.writestr("mangjuan.json", json.dumps(meta, ensure_ascii=False))
        return key

    def test_offline_chapter_and_image_lookup(self):
        key = self.make_chapter(pages=3)
        item = reader2.chapter("demo", "https://example.com/ch/1")
        self.assertTrue(item["offline"])
        self.assertTrue(item["saved"])
        self.assertEqual(item["count"], 3)
        media, raw = reader2.image(key, 2)
        self.assertEqual(media, "image/png")
        self.assertEqual(raw, b"\x03\x02\x03")
        self.assertIsNone(reader2.image(key, 9))
        self.assertIsNone(reader2.chapter("demo", "https://example.com/ch/999"))

    def test_image_rejects_invalid_key_and_page(self):
        self.assertIsNone(reader2.image("../x", 0))
        self.assertIsNone(reader2.image("a" * 32, -1))
        self.assertIsNone(reader2.image("a" * 32, 10000))

    def test_notes_crud_and_validation(self):
        rows = reader2.notes_list("ch-1")
        self.assertEqual(rows, [])
        row = reader2.add_note("ch-1", {"type": "highlight", "paragraph": 2, "text": "摘录", "color": "green"})
        self.assertEqual(row["type"], "highlight")
        note = reader2.add_note("ch-1", {"type": "note", "paragraph": 1, "text": "原文", "note": "想法"})
        bookmark = reader2.add_note("ch-1", {"type": "bookmark", "page": 3})
        self.assertEqual(len(reader2.notes_list("ch-1")), 3)
        updated = reader2.update_note("ch-1", note["id"], {"note": "改过的想法"})
        self.assertEqual(updated["note"], "改过的想法")
        self.assertTrue(reader2.delete_note("ch-1", row["id"]))
        self.assertFalse(reader2.delete_note("ch-1", row["id"]))
        remaining = reader2.notes_list("ch-1")
        self.assertEqual({r["id"] for r in remaining}, {note["id"], bookmark["id"]})
        with self.assertRaises(ValueError):
            reader2.add_note("ch-1", {"type": "note", "paragraph": 0, "note": " "})
        with self.assertRaises(ValueError):
            reader2.add_note("../bad", {"type": "bookmark"})
        with self.assertRaises(ValueError):
            reader2.notes_list("")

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
        self.assertFalse((reader2.OFFLINE_DIR / ("a" * 32 + ".zip")).exists())

    def test_set_quota_bounds(self):
        result = reader2.set_quota(256)
        self.assertEqual(result["quota"], 256 * 1024 * 1024)
        with self.assertRaises(ValueError):
            reader2.set_quota(10)
        with self.assertRaises(ValueError):
            reader2.set_quota("abc")

    def test_enqueue_validation_and_cancel(self):
        with self.assertRaises(ValueError):
            reader2.enqueue([])
        with self.assertRaises(ValueError):
            reader2.enqueue([{"source": "demo", "url": "ftp://x"}])
        with self.assertRaises(ValueError):
            reader2.enqueue([{"source": "demo", "url": "https://example.com/x"}] * 301)

    def test_clear_removes_packages(self):
        key = self.make_chapter(pages=1)
        self.assertTrue((reader2.OFFLINE_DIR / f"{key}.zip").is_file())
        self.assertEqual(reader2.clear(), 1)
        self.assertFalse((reader2.OFFLINE_DIR / f"{key}.zip").exists())


if __name__ == "__main__":
    unittest.main()