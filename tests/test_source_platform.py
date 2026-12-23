import json
import shutil
import unittest
from pathlib import Path

import sourcepack
import legado
import wpsites


class SourcePackTests(unittest.TestCase):
    def setUp(self):
        base = Path(__file__).resolve().parent.parent / ".test-tmp"
        base.mkdir(exist_ok=True)
        self.root = base / f"case-{id(self)}"
        if self.root.exists():
            shutil.rmtree(self.root)
        self.root.mkdir(parents=True)
        self.saved = {name: getattr(sourcepack, name)
                      for name in ("PACK_DIR", "CUSTOM_FILE", "STATE_FILE", "ADAPTER_DIR")}
        sourcepack.PACK_DIR = self.root
        sourcepack.CUSTOM_FILE = self.root / "custom.json"
        sourcepack.STATE_FILE = self.root / "state.json"
        sourcepack.ADAPTER_DIR = self.root / "adapters"

    def tearDown(self):
        for name, value in self.saved.items():
            setattr(sourcepack, name, value)
        shutil.rmtree(self.root, ignore_errors=True)

    def pack(self, **overrides):
        row = {"id": "ws-example", "name": "Example", "lang": "en",
               "home": "https://example.com", "theme": "wordpress",
               "adapter": "generic", "fixtures": {"query": "One Piece"}}
        row.update(overrides)
        return row

    def test_validate_pack_defaults_and_reject_bad_id(self):
        pack = sourcepack.normalize_pack(self.pack())
        self.assertEqual(pack["version"], 1)
        self.assertTrue(pack["enabled"])
        self.assertEqual(pack["fixtures"]["query"], "One Piece")
        with self.assertRaises(ValueError):
            sourcepack.normalize_pack(self.pack(id="../bad"))
        with self.assertRaises(ValueError):
            sourcepack.normalize_pack(self.pack(home="file:///tmp/x"))

    def test_upsert_increments_version_and_toggle_persists(self):
        first = sourcepack.upsert_custom(self.pack())
        self.assertEqual(first["version"], 1)
        second = sourcepack.upsert_custom(self.pack(name="Changed"))
        self.assertEqual(second["version"], 2)
        self.assertEqual(sourcepack.read_custom_packs()[0]["name"], "Changed")
        sourcepack.set_enabled("ws-example", False)
        self.assertEqual(sourcepack.disabled_ids(), {"ws-example"})
        self.assertFalse(sourcepack.read_custom_packs()[0]["enabled"])
        sourcepack.set_enabled("ws-example", True)
        self.assertEqual(sourcepack.disabled_ids(), set())

    def test_tier_never_marks_unverified_as_readable(self):
        pack = {"enabled": True, "adapter": "generic"}
        self.assertEqual(sourcepack.tier_of("ws-x", pack, {"ok": False, "stages": []}, {}), "C")
        self.assertEqual(sourcepack.tier_of("ws-x", pack, {"ok": True, "stages": []}, {}), "A")
        self.assertEqual(sourcepack.tier_of(
            "ws-x", {**pack, "adapter": "builtin"}, {"ok": True, "stages": []}, {}), "S")


class WpsitesSearchTests(unittest.TestCase):
    def test_relative_anchor_and_redirected_host_are_kept(self):
        html = ('<html><body>'
                '<a href="/en/manga/one-piece/">One Piece</a>'
                '<a href="https://mirror.example.net/manga/one-piece/">One Piece mirror</a>'
                '<a href="/about/">About</a>'
                '</body></html>')
        original_fetch = wpsites.fetch_html
        original_rest = wpsites.rest_search
        try:
            wpsites.fetch_html = lambda *args, **kwargs: html
            wpsites.rest_search = lambda *args, **kwargs: []
            rows = wpsites.search("One Piece", home="https://example.com", fast=True)
        finally:
            wpsites.fetch_html = original_fetch
            wpsites.rest_search = original_rest
        urls = {row["url"] for row in rows}
        self.assertIn("https://example.com/en/manga/one-piece/", urls)


class LegadoSearchTests(unittest.TestCase):
    def test_post_search_url_options_are_applied(self):
        html = ('<html><body><a href="/book/1/">诡秘之主</a>'
                '<a href="/book/2/">诡秘之主 番外</a></body></html>').encode("utf-8")

        class Response:
            content = html
            url = "https://example.com/search"
            status_code = 200

        captured = {}

        def fake_fetch(url, **kwargs):
            captured.update(url=url, **kwargs)
            return Response()

        original = legado.p.fetch
        legado.p.fetch = fake_fetch
        try:
            rows = legado.search(
                "诡秘之主", home="https://example.com",
                search_url="/search,{'method':'POST','body':'q={{key}}&x=1'}",
                charset="utf-8")
        finally:
            legado.p.fetch = original
        self.assertEqual(len(rows), 2)
        self.assertEqual(captured["url"], "https://example.com/search")
        self.assertIn(b"q=%E8%AF%A1%E7%A7%98%E4%B9%8B%E4%B8%BB", captured["data"])
        self.assertEqual(captured["extra_headers"]["Content-Type"],
                         "application/x-www-form-urlencoded")


if __name__ == "__main__":
    unittest.main()
