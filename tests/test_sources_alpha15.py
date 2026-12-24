# -*- coding: utf-8 -*-
"""alpha.15 离线回归：解析器 P1 正则回溯 / P2 scheme 白名单 / 别名扩充 / 闸门基线。

不发起网络请求；仅离线 fixture + 纯函数 + 账本快照核对。
"""
import json
import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import providers  # noqa: E402
import wpsites  # noqa: E402
import search_recall as sr  # noqa: E402


class P1AttrRegexBacktracking(unittest.TestCase):
    """P1：_ATTR_EQ 属性名量词限量 {0,80}，避免长文本上贪心回溯 O(n²)。"""

    def test_long_attr_run_does_not_backtrack(self):
        # 32KB 连续长“属性名”且无 =，旧量词会在每个位置贪心回退；限量后应线性可解。
        payload = "data-" + "a" * (32 * 1024) + " "
        start = time.perf_counter()
        out = wpsites._normalize_attrs(payload)
        elapsed = time.perf_counter() - start
        self.assertEqual(len(out), len(payload))
        self.assertLess(elapsed, 2.0, f"_normalize_attrs 32KB 耗时 {elapsed:.2f}s，疑似回溯")

    def test_longer_256kb_still_fast(self):
        payload = "x" * (256 * 1024) + " "
        start = time.perf_counter()
        wpsites._normalize_attrs(payload)
        self.assertLess(time.perf_counter() - start, 3.0)

    def test_normalization_still_collapses_space_before_eq(self):
        sample = '<a href = "/x/1" title = "y">link</a>'
        self.assertEqual(wpsites._normalize_attrs(sample),
                         '<a href="/x/1" title="y">link</a>')


class P2CleanPagesSchemeWhitelist(unittest.TestCase):
    """P2：clean_pages 仅保留相对地址与 http/https，剔可执行/内联/非图 scheme。"""

    def test_drops_javascript_mailto_tel_data_blob(self):
        urls = [
            "javascript:alert(1)",
            "mailto:ads@example.com",
            "tel:+123456",
            "data:image/gif;base64,R0lGODlhAQAB",
            "blob:https://img.example.com/001",
            "https://img.example.com/001.jpg",
            "//cdn.example.com/002.jpg",
            "/relative/003.jpg",
        ]
        cleaned = providers.clean_pages(urls)
        self.assertIn("https://img.example.com/001.jpg", cleaned)
        for dropped in ("javascript:alert(1)", "mailto:ads@example.com", "tel:+123456"):
            self.assertNotIn(dropped, cleaned)

    def test_relative_and_http_kept(self):
        cleaned = providers.clean_pages(["/a/001.jpg", "http://img.example.com/002.jpg"])
        self.assertEqual(cleaned, ["/a/001.jpg", "http://img.example.com/002.jpg"])


class P3CrossOriginHostPolicyDocumented(unittest.TestCase):
    """P3（观察项，保守保留）：跨域图链暂不按 base host 强校验。

    真实漫画站普遍走独立 CDN 域；强制同源会误杀合法图片。当前仅按广告域/缩略图/
    scheme 黑名单收口，跨域保留是有意为之，留待后续按白名单 CDN 收口。
    """

    def test_cross_origin_absolute_image_still_retained(self):
        cleaned = providers.clean_pages(["https://cdn.cross-origin.com/001.jpg"])
        self.assertEqual(cleaned, ["https://cdn.cross-origin.com/001.jpg"])


class Alpha15AliasExpansion(unittest.TestCase):
    """别名扩充：新增验收作品的中/英/日/简称可离线召回；无重复 zh 组。"""

    def test_groups_have_no_duplicate_zh(self):
        groups = sr.load_alias_groups()
        zh = [g["zh"] for g in groups]
        self.assertEqual(len(zh), len(set(zh)))

    def test_new_headline_titles_resolve_cross_language(self):
        cases = {
            "我推的孩子": ["Oshi no Ko", "推子", "推しの子"],
            "诡秘之主": ["Lord of the Mysteries", "LotM"],
            "斗破苍穹": ["Battle Through the Heavens"],
            "孤高之人": ["The Climber", "Kokou no Hito"],
        }
        for zh, variants in cases.items():
            for variant in variants:
                hit = sr.matching_alias(variant)
                self.assertIsNotNone(hit, f"{variant} 未召回")
                self.assertEqual(hit["zh"], zh, f"{variant} 归并到 {hit['zh']}，期望 {zh}")

    def test_existing_alias_kept(self):
        self.assertEqual(sr.matching_alias("脑洞学生会")["zh"], "脑洞学生会")
        # alpha.16 核对：旧误挂的 "The Student Council's Pet" 与本作无关，已剔除；
        # 官方英文名 Even the Student Council Has Its Holes! 归并同组。
        self.assertEqual(sr.matching_alias("Even the Student Council Has Its Holes!")["zh"],
                         "脑洞学生会")


class GateBaselineNotRegressed(unittest.TestCase):
    """闸门快照：alpha.15 不得低于 alpha.14 基线（registered/searchable/readable/novel）。"""

    BASELINE = {"registered": 1099, "searchable": 500, "readable": 337, "novel": 87}

    def test_metrics_at_least_alpha14_baseline(self):
        import server
        audit = json.loads((ROOT / "source-audit-latest.json").read_text(encoding="utf-8"))
        rows = [r for r in audit.get("results") or [] if isinstance(r, dict)]
        searchable = sum(1 for r in rows
                         if any(s.get("name") == "search" and s.get("ok")
                                for s in r.get("stages") or []))
        readable = [r for r in rows if r.get("ok")]
        novel = sum(1 for r in readable
                    if r.get("mode") == "text"
                    or any(s.get("name") == "chapter" and s.get("label") == "正文可读"
                           for s in r.get("stages") or []))
        metrics = {
            "registered": len(server.SOURCES) + len(server.SOURCE_DIRECTORY),
            "searchable": searchable,
            "readable": len(readable),
            "novel": novel,
        }
        for key, floor in self.BASELINE.items():
            self.assertGreaterEqual(metrics[key], floor, f"{key} 退化: {metrics[key]} < {floor}")


if __name__ == "__main__":
    unittest.main()
