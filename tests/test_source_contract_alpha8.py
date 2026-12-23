# -*- coding: utf-8 -*-
"""5.0.0-alpha.8 来源平台契约测试（离线、稳定、不依赖网络）。

覆盖：
- 适配器返回行结构：title/url/kind/author/image/aliases/access 字段类型与取值；
- URL 必须 http(s)、漫画/小说/多形态 kind 枚举；非法/成人/空壳行被拒绝；
- 同步包四段数据形状：userdata(progress/favorites/history/bookmarks)、settings、
  reader_notes、sources 的结构校验；
- 来源包注册一致性：sourcepack.normalize_pack 接受合法包、拒绝非法 id/home；
  禁用账本为集合；既有离线 fixture 契约回归通过。

注意：成人/非法词正则与 ``server.py`` 的 ``ADULT_WORDS`` 保持同一份口径，
server 模块不导入（避免加载索引/纠错池），口径变更时两处需同步。
"""
import re
import sys
import unittest
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import sourcepack  # noqa: E402
import source_contract  # noqa: E402

ADULT_WORDS = re.compile(
    r"(porn|hentai|manhwa18|manga18|xxx|nsfw|smut|lewd|erotic|babes|nude|naked"
    r"|onlyfans|fansly|camgirl|escort|milf|adult"
    r"|po18|p18|18禁|🔞|御书屋|肉文|h小说|成人小说网|hxspp|crxs|litu100|rule34"
    r"|禁漫|里番|无码|幼女|萝莉|人妻|乱伦|调教|海棠|寂寞书屋|情人游戏|耽美小说"
    r"|danmeirouwen|jmshuwu|qingrenyouxi)", re.I)

ALLOWED_KINDS = {"comic", "novel", "multi"}
REQUIRED_ROW_FIELDS = ("title", "url", "kind")


def validate_row(row):
    """校验单条搜索结果行，返回 (ok, reason)。"""
    if not isinstance(row, dict):
        return False, "结果行必须是对象"
    for field in REQUIRED_ROW_FIELDS:
        if field not in row:
            return False, f"缺少字段 {field}"
    title = row["title"]
    url = row["url"]
    kind = row["kind"]
    if not isinstance(title, str) or not title.strip():
        return False, "title 必须是非空字符串"
    if not isinstance(url, str) or not url.strip():
        return False, "url 必须是非空字符串"
    parsed = urlsplit(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return False, "url 必须是 http(s) 地址且含主机名"
    if not isinstance(kind, str) or kind not in ALLOWED_KINDS:
        return False, f"kind 必须是 {sorted(ALLOWED_KINDS)}"
    if "aliases" in row and not isinstance(row["aliases"], list):
        return False, "aliases 必须是列表"
    for field in ("author", "image", "read", "download", "access"):
        if field in row and not isinstance(row[field], (str, int, float)):
            return False, f"{field} 类型非法"
    if ADULT_WORDS.search(title) or ADULT_WORDS.search(parsed.hostname or ""):
        return False, "命中成人/非法内容词表"
    return True, ""


def validate_bundle_shape(bundle):
    """校验同步包四段数据形状，返回 (ok, reason)。"""
    if not isinstance(bundle, dict):
        return False, "数据包必须是对象"
    userdata = bundle.get("userdata")
    if not isinstance(userdata, dict):
        return False, "缺少 userdata 对象"
    if "progress" in userdata and not isinstance(userdata["progress"], dict):
        return False, "progress 必须是字典"
    for field in ("favorites", "history", "bookmarks"):
        if field in userdata and not isinstance(userdata[field], list):
            return False, f"{field} 必须是列表"
    if "settings" in bundle and not isinstance(bundle["settings"], dict):
        return False, "settings 必须是字典"
    if "reader_notes" in bundle and not isinstance(bundle["reader_notes"], dict):
        return False, "reader_notes 必须是字典"
    if "sources" in bundle and not isinstance(bundle["sources"], list):
        return False, "sources 必须是列表"
    return True, ""


class RowSchemaTests(unittest.TestCase):
    def test_valid_comic_row(self):
        ok, reason = validate_row({"title": "海贼王", "url": "https://example.com/onepiece",
                                   "kind": "comic", "author": "尾田", "aliases": ["One Piece"]})
        self.assertTrue(ok, reason)

    def test_valid_novel_and_multi_rows(self):
        for kind in ("novel", "multi"):
            ok, reason = validate_row({"title": "作品", "url": f"https://example.com/{kind}",
                                       "kind": kind})
            self.assertTrue(ok, reason)

    def test_missing_title_rejected(self):
        ok, reason = validate_row({"url": "https://example.com/x", "kind": "comic"})
        self.assertFalse(ok)
        self.assertIn("title", reason)

    def test_missing_url_rejected(self):
        ok, reason = validate_row({"title": "作品", "kind": "comic"})
        self.assertFalse(ok)
        self.assertIn("url", reason)

    def test_bad_url_scheme_rejected(self):
        for bad in ("ftp://example.com/x", "example.com/x", "javascript:alert(1)", ""):
            ok, reason = validate_row({"title": "作品", "url": bad, "kind": "comic"})
            self.assertFalse(ok, f"应拒绝: {bad}")

    def test_unknown_kind_rejected(self):
        ok, reason = validate_row({"title": "作品", "url": "https://example.com/x",
                                   "kind": "drama"})
        self.assertFalse(ok)
        self.assertIn("kind", reason)

    def test_aliases_type_rejected(self):
        ok, reason = validate_row({"title": "作品", "url": "https://example.com/x",
                                   "kind": "comic", "aliases": "not-list"})
        self.assertFalse(ok)
        self.assertIn("aliases", reason)

    def test_adult_title_and_host_rejected(self):
        for bad_title in ("Hentai 漫画", "18禁小说", "里番合集", "萝莉妹妹"):
            ok, reason = validate_row({"title": bad_title, "url": "https://example.com/x",
                                        "kind": "comic"})
            self.assertFalse(ok, f"应拒绝: {bad_title}")
        ok, _ = validate_row({"title": "正常作品", "url": "https://pornxxx.com/x", "kind": "comic"})
        self.assertFalse(ok)

    def test_empty_shell_row_rejected(self):
        ok, reason = validate_row({"title": "   ", "url": "https://example.com/", "kind": "comic"})
        self.assertFalse(ok)
        ok, reason = validate_row({"title": "作品", "url": "", "kind": "comic"})
        self.assertFalse(ok)


class BundleShapeTests(unittest.TestCase):
    def test_valid_bundle_shape(self):
        bundle = {"app": "mangjuan", "version": 2,
                  "userdata": {"progress": {"k1": {"page": 1}}, "favorites": [],
                               "history": [], "bookmarks": []},
                  "settings": {"reader": {"theme": "dark"}},
                  "reader_notes": {"version": 1, "chapters": {}},
                  "sources": [{"id": "demo", "name": "演示"}]}
        ok, reason = validate_bundle_shape(bundle)
        self.assertTrue(ok, reason)

    def test_missing_userdata_rejected(self):
        ok, reason = validate_bundle_shape({"settings": {}})
        self.assertFalse(ok)
        self.assertIn("userdata", reason)

    def test_non_list_favorites_rejected(self):
        bundle = {"userdata": {"favorites": {"url": "x"}}}
        ok, reason = validate_bundle_shape(bundle)
        self.assertFalse(ok)
        self.assertIn("favorites", reason)

    def test_non_dict_progress_rejected(self):
        bundle = {"userdata": {"progress": ["a"]}}
        ok, reason = validate_bundle_shape(bundle)
        self.assertFalse(ok)
        self.assertIn("progress", reason)


class RegistryGateTests(unittest.TestCase):
    def test_valid_pack_normalizes(self):
        pack = sourcepack.normalize_pack({
            "id": "demo-src", "name": "演示来源", "home": "https://example.com",
            "lang": "zh", "adapter": "generic", "enabled": True})
        self.assertEqual(pack["id"], "demo-src")
        self.assertEqual(pack["name"], "演示来源")
        self.assertTrue(pack["enabled"])
        self.assertTrue(pack["home"].startswith("https://"))

    def test_invalid_pack_id_rejected(self):
        with self.assertRaises(ValueError):
            sourcepack.normalize_pack({"id": "Bad ID!", "home": "https://example.com"})

    def test_invalid_pack_home_rejected(self):
        with self.assertRaises(ValueError):
            sourcepack.normalize_pack({"id": "demo", "home": "not-a-url"})

    def test_disabled_ids_is_set(self):
        disabled = sourcepack.disabled_ids()
        self.assertIsInstance(disabled, set)

    def test_existing_offline_fixtures_still_pass_contract(self):
        fixtures = source_contract.iter_fixtures()
        self.assertTrue(fixtures, "未加载到离线 fixture")
        for fixture in fixtures:
            with self.subTest(fixture=fixture["id"]):
                result = source_contract.check_fixture(fixture)
                self.assertTrue(result["ok"], f"{fixture['id']}: {result['error']}")


if __name__ == "__main__":
    unittest.main()
