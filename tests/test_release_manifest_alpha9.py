# -*- coding: utf-8 -*-
"""5.0.0-alpha.9 发布链单测：内嵌快照同步 + 产物清单校验（离线，不访问网络/不碰 APK）。

覆盖：
- prepare_embedded_manifest.py：版本解析、规范 URL、快照字段（sha256/size 占位 null）、
  外部清单版本一致才拷文案、差异检测；
- verify_release_artifacts.py：内嵌快照占位值不判不一致、版本/URL 陈旧记 WARN、
  规范地址推导。
"""
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

import prepare_embedded_manifest as prepare  # noqa: E402
import verify_release_artifacts as verify  # noqa: E402


GRADLE_SAMPLE = """
android {
    defaultConfig {
        versionCode 50009
        versionName "5.0.0-alpha.9"
    }
}
"""


class PrepareSnapshotTest(unittest.TestCase):
    def test_parse_gradle_version(self):
        code, name = prepare.parse_gradle_version(GRADLE_SAMPLE)
        self.assertEqual(code, 50009)
        self.assertEqual(name, "5.0.0-alpha.9")

    def test_parse_gradle_version_missing(self):
        with self.assertRaises(ValueError):
            prepare.parse_gradle_version("versionName \"x\"")

    def test_canonical_urls(self):
        urls = prepare.canonical_urls("5.0.0-alpha.9")
        self.assertEqual(
            urls["apkUrl"],
            "https://github.com/Lucy2025-creator/mangjuan/releases/download/"
            "v5.0.0-alpha.9/mangjuan-5.0.0-alpha.9.apk")
        self.assertEqual(urls["mirrorUrl"], urls["apkUrl"])
        self.assertEqual(
            urls["releaseUrl"],
            "https://github.com/Lucy2025-creator/mangjuan/releases/tag/v5.0.0-alpha.9")

    def test_snapshot_placeholder_digest(self):
        ext = {"versionCode": 50009, "versionName": "5.0.0-alpha.9",
               "changelog": "fix", "published": "2026-12-21", "apkUrl": ""}
        snap = prepare.build_snapshot(50009, "5.0.0-alpha.9", ext)
        self.assertIsNone(snap["sha256"])
        self.assertIsNone(snap["size"])
        self.assertEqual(snap["versionCode"], 50009)
        self.assertEqual(snap["versionName"], "5.0.0-alpha.9")
        self.assertEqual(snap["changelog"], "fix")
        self.assertEqual(snap["published"], "2026-12-21")

    def test_snapshot_external_stale_clears_changelog(self):
        # 外部清单仍是上一版：不沿用旧版文案，避免离线回退展示错误更新说明
        ext = {"versionCode": 50008, "versionName": "5.0.0-alpha.8",
               "changelog": "alpha.8 旧文案", "published": "2026-12-20",
               "apkUrl": ""}
        snap = prepare.build_snapshot(50009, "5.0.0-alpha.9", ext)
        self.assertEqual(snap["changelog"], "")
        self.assertIsNone(snap["published"])
        # 版本与规范 URL 仍指向当前构建版本
        self.assertIn("alpha.9", snap["apkUrl"])
        self.assertNotIn("alpha.8", snap["apkUrl"])

    def test_diff_snapshot_detects_stale(self):
        expected = prepare.build_snapshot(50009, "5.0.0-alpha.9", {})
        stale = dict(expected)
        stale["versionCode"] = 50007
        stale["versionName"] = "5.0.0-alpha.7"
        problems = prepare.diff_snapshot(expected, stale)
        self.assertTrue(any("versionCode" in p for p in problems))
        self.assertTrue(any("versionName" in p for p in problems))

    def test_diff_snapshot_match(self):
        expected = prepare.build_snapshot(50009, "5.0.0-alpha.9", {})
        self.assertEqual(prepare.diff_snapshot(expected, dict(expected)), [])


class VerifyEmbeddedTest(unittest.TestCase):
    def setUp(self):
        verify.RESULTS.clear()

    def _levels(self):
        return [r["level"] for r in verify.RESULTS]

    def test_placeholder_digest_not_flagged(self):
        snap = {
            "versionCode": 50009, "versionName": "5.0.0-alpha.9",
            "apkUrl": "https://github.com/Lucy2025-creator/mangjuan/releases/download/"
                      "v5.0.0-alpha.9/mangjuan-5.0.0-alpha.9.apk",
            "sha256": None, "size": None,
        }
        badging = {"versionCode": 50009, "versionName": "5.0.0-alpha.9"}
        verify.compare_embedded(snap, badging, "deadbeef", 12345, snap["apkUrl"])
        self.assertIn(verify.LEVEL_OK, self._levels())
        self.assertNotIn(verify.LEVEL_WARN, self._levels())
        self.assertNotIn(verify.LEVEL_FAIL, self._levels())

    def test_stale_version_warns(self):
        snap = {
            "versionCode": 50007, "versionName": "5.0.0-alpha.7",
            "apkUrl": "https://github.com/Lucy2025-creator/mangjuan/releases/download/"
                      "v5.0.0-alpha.7/mangjuan-5.0.0-alpha.7.apk",
            "sha256": None, "size": None,
        }
        badging = {"versionCode": 50009, "versionName": "5.0.0-alpha.9"}
        verify.compare_embedded(snap, badging, "deadbeef", 12345,
                                verify._canonical_apk_url("5.0.0-alpha.9"))
        self.assertIn(verify.LEVEL_WARN, self._levels())

    def test_real_digest_mismatch_warns(self):
        snap = {
            "versionCode": 50009, "versionName": "5.0.0-alpha.9",
            "apkUrl": "https://github.com/Lucy2025-creator/mangjuan/releases/download/"
                      "v5.0.0-alpha.9/mangjuan-5.0.0-alpha.9.apk",
            "sha256": "0" * 64, "size": 1,
        }
        badging = {"versionCode": 50009, "versionName": "5.0.0-alpha.9"}
        verify.compare_embedded(snap, badging, "f" * 64, 999, snap["apkUrl"])
        self.assertIn(verify.LEVEL_WARN, self._levels())

    def test_canonical_url_uses_external_org(self):
        url = verify._canonical_apk_url(
            "5.0.0-alpha.9",
            "https://github.com/OtherOrg/other-repo/releases/download/v1/a.apk")
        self.assertIn("OtherOrg/other-repo", url)
        self.assertIn("mangjuan-5.0.0-alpha.9.apk", url)

    def test_placeholder_check(self):
        self.assertTrue(verify._is_placeholder(None))
        self.assertTrue(verify._is_placeholder(""))
        self.assertTrue(verify._is_placeholder(0))
        self.assertFalse(verify._is_placeholder("0" * 64))


if __name__ == "__main__":
    unittest.main()
