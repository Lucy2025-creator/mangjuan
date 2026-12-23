# -*- coding: utf-8 -*-
"""5.0.0-alpha.1：内置适配器离线 fixture 契约测试。

不访问网络：传输层（fetch/page/_json 等）由 source_contract 的离线伪实现替换，
fixture 放在 tests/fixtures/alpha1/。每个内置适配器类别至少 1 个 fixture：

- generic-wp        generic/WordPress/Madara 主题（wpsites）
- legado            Legado 书源（legado）
- provider-json-api providers 内置 JSON API（mangadex）
- comic-json-module 专用 Comic JSON 模块（comick）
- comic-html-module 专用 HTML 漫画模块（weebcentral/mangaworld/mangataro/
                    mangapill/mkzhan/mangafamily/mghcomics）
- cn-comics         中文漫画族（chinese_comics.kaobei_search）
- novel-html-module 小说 HTML 模块（novelfull/biquge365/wysc）
- dm5-module        DM5/极速漫画（dm5_reader.jisu_search）
"""
import unittest

import source_contract

REQUIRED_CATEGORIES = {
    "generic-wp", "legado", "provider-json-api", "comic-json-module",
    "comic-html-module", "cn-comics", "novel-html-module", "dm5-module",
}


class AdapterContractFixtureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fixtures = source_contract.iter_fixtures()

    def test_fixtures_are_present(self):
        self.assertGreaterEqual(len(self.fixtures), len(REQUIRED_CATEGORIES))

    def test_every_required_category_has_fixture(self):
        covered = {row["category"] for row in self.fixtures}
        missing = REQUIRED_CATEGORIES - covered
        self.assertFalse(missing, f"缺少适配器类别 fixture: {missing}")

    def test_each_fixture_passes_offline_contract(self):
        self.assertTrue(self.fixtures, "没有加载到任何离线 fixture")
        for fixture in self.fixtures:
            with self.subTest(fixture=fixture["id"]):
                result = source_contract.check_fixture(fixture)
                self.assertTrue(result["ok"], f"{fixture['id']}: {result['error']}")
                self.assertGreaterEqual(result["rows"],
                                        int(fixture["expect"].get("min_rows") or 1))

    def test_fixture_schema_is_valid(self):
        for fixture in self.fixtures:
            with self.subTest(fixture=fixture["id"]):
                for key in source_contract.REQUIRED_FIXTURE_KEYS:
                    self.assertIn(key, fixture)
                self.assertIn(fixture["category"], REQUIRED_CATEGORIES)
                self.assertTrue(str(fixture["module"]))

    def test_malformed_fixture_is_rejected(self):
        bad = {"id": "bad", "category": "generic-wp"}  # 缺 transport/search/expect
        with self.assertRaises(ValueError):
            source_contract.load_fixture(_write_bad_fixture(bad))
        result = source_contract.check_fixture({
            "id": "bad", "category": "generic-wp", "module": "wpsites",
            "transport": {"module": "wpsites", "attribute": "fetch_html", "kind": "raw-html"},
            "search": {"func": "search", "kwargs": {"query": "x", "home": "https://example.com"}},
            "expect": {"min_rows": 1}, "payload": "<html></html>",
        })
        self.assertFalse(result["ok"])
        self.assertTrue(result["error"])


def _write_bad_fixture(payload):
    from pathlib import Path
    import json
    path = Path(__file__).resolve().parent.parent / ".test-tmp" / "bad-fixture.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


if __name__ == "__main__":
    unittest.main()
