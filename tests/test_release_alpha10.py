# -*- coding: utf-8 -*-
"""5.0.0-alpha.10 发布工程化单测（离线，不访问网络、不碰历史 APK / pinned 证书）。

覆盖：
  * Gradle wrapper 文件存在性与 distributionUrl 配置；
  * 构建/校验/可复现/签名脚本的参数与纯函数逻辑；
  * 内嵌快照同步 / 校验逻辑不回归（占位 null、外部陈旧清文案、差异检测）；
  * signing_setup dry-run、临时证书路径、拒绝覆盖 debug.keystore、env 模板不含口令；
  * verify_reproducible_build 分级比对（CONTENT_IDENTICAL / DIFFERENT）；
  * build.gradle 环境变量名与签名脚本常量一致。
"""
import io
import json
import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
PYAPP = ROOT / "mobile" / "pyapp"
sys.path.insert(0, str(SCRIPTS))

import prepare_embedded_manifest as prepare  # noqa: E402
import verify_reproducible_build as repro  # noqa: E402
import signing_setup as signing  # noqa: E402


GRADLE_SAMPLE = """
android {
    defaultConfig {
        versionCode 50010
        versionName "5.0.0-alpha.10"
    }
}
"""


def _make_apk(path: Path, entries: dict[str, bytes]) -> None:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries.items():
            zf.writestr(name, data)


class WrapperLayoutTest(unittest.TestCase):
    def test_wrapper_files_present(self):
        for rel in ("gradlew", "gradlew.bat",
                    "gradle/wrapper/gradle-wrapper.jar",
                    "gradle/wrapper/gradle-wrapper.properties"):
            self.assertTrue((PYAPP / rel).exists(), f"缺失 wrapper 文件：{rel}")

    def test_properties_pins_gradle_8_7_and_local_distribution(self):
        props = (PYAPP / "gradle" / "wrapper" / "gradle-wrapper.properties").read_text(
            encoding="utf-8")
        # properties 文件里冒号被转义为 \:，还原后再判定
        props_norm = props.replace("\\:", ":")
        self.assertIn("distributionUrl", props_norm)
        self.assertIn("gradle-8.7", props_norm)
        # 离线优先：指向仓库内随工具链打包的本地分发包（file: URI）
        self.assertIn("file:/", props_norm)
        self.assertIn("gradle-8.7-bin.zip", props_norm)

    def test_wrapper_jar_is_regular_file(self):
        jar = PYAPP / "gradle" / "wrapper" / "gradle-wrapper.jar"
        self.assertGreater(jar.stat().st_size, 10_000)


class ScriptParametersTest(unittest.TestCase):
    def test_build_ps1_exposes_expected_switches(self):
        ps1 = (ROOT / "scripts" / "build_release_apk.ps1").read_text(encoding="utf-8")
        for switch in ("SkipVerify", "SkipPrepare", "StrictVerify", "NoClean",
                       "GradleTask"):
            self.assertIn(f"${switch}", ps1)

    def test_repro_cli_requires_both_apks(self):
        with self.assertRaises(SystemExit):
            repro.main(["--apk-a", "x.apk"])

    def test_signing_dry_run_returns_without_creating_keystore(self):
        with tempfile.TemporaryDirectory() as td:
            ks = Path(td) / "release.keystore"
            rc = signing.main(["generate", "--dry-run", "--keystore", str(ks)])
            self.assertEqual(rc, 0)
            self.assertFalse(ks.exists())

    def test_signing_refuses_debug_keystore_name(self):
        with self.assertRaises(SystemExit):
            signing.main(["generate", "--keystore", "debug.keystore"])

    def test_env_template_has_no_secret(self):
        lines = signing.env_template_lines("mobile/tools/release/x.keystore", "mangjuan")
        text = "\n".join(lines)
        for var in (signing.ENV_KEYSTORE_PATH, signing.ENV_STORE_PASSWORD,
                    signing.ENV_KEY_ALIAS, signing.ENV_KEY_PASSWORD):
            self.assertIn(var, text)
        # 口令留空，模板不得携带真实口令
        self.assertIn('MANGJUAN_STORE_PASSWORD=""', text)
        self.assertIn('MANGJUAN_KEY_PASSWORD=""', text)


class SigningPureFunctionsTest(unittest.TestCase):
    def test_resolve_passwords_from_env(self):
        store, key, generated = signing.resolve_passwords(
            None, None, {signing.ENV_STORE_PASSWORD: "env-store",
                        signing.ENV_KEY_PASSWORD: "env-key"})
        self.assertEqual(store, "env-store")
        self.assertEqual(key, "env-key")
        self.assertFalse(generated)

    def test_resolve_passwords_generated_shared(self):
        store, key, generated = signing.resolve_passwords(None, None, {})
        self.assertTrue(generated)
        self.assertEqual(store, key)
        self.assertGreaterEqual(len(store), 16)

    def test_build_keytool_args(self):
        args = signing.build_keytool_args(
            Path("x.keystore"), "pw", "alias", "kp", "CN=Test", 10950, "RSA", 2048,
            Path("keytool.exe"))
        self.assertIn("-genkeypair", args)
        self.assertIn("-storetype", args)
        self.assertIn("PKCS12", args)
        self.assertIn("alias", args)
        self.assertIn("RSA", args)
        self.assertIn("2048", args)

    def test_parse_fingerprints_normalized(self):
        out = ("SHA256: 04:B5:C5:19:37:4A:17:88:1C:10:89:F7:DB:28:7D:A6:"
               "15:F8:DA:D0:4F:78:C8:57:D3:F4:9C:22:5B:6E:B8:ED\n"
               "SHA1: A5:6A:CC:78:CE:28:14:7E:4C:A9:30:E6:92:2A:D7:A8:7B:C6:CB:8C")
        fp = signing.parse_fingerprints(out)
        self.assertEqual(fp["sha256"],
                         "04b5c519374a17881c1089f7db287da615f8dad04f78c857d3f49c225b6eb8ed")
        self.assertEqual(fp["sha1"],
                         "a56acc78ce28147e4ca930e6922ad7a87bc6cb8c")
        self.assertIsNone(fp["md5"])


class ManifestSnapshotRegressionTest(unittest.TestCase):
    def test_parse_version(self):
        code, name = prepare.parse_gradle_version(GRADLE_SAMPLE)
        self.assertEqual(code, 50010)
        self.assertEqual(name, "5.0.0-alpha.10")

    def test_snapshot_placeholder_digest(self):
        ext = {"versionCode": 50010, "versionName": "5.0.0-alpha.10",
               "changelog": "c", "published": "2026-12-22", "apkUrl": ""}
        snap = prepare.build_snapshot(50010, "5.0.0-alpha.10", ext)
        self.assertIsNone(snap["sha256"])
        self.assertIsNone(snap["size"])
        self.assertEqual(snap["changelog"], "c")
        self.assertEqual(snap["published"], "2026-12-22")

    def test_stale_external_clears_changelog(self):
        ext = {"versionCode": 50009, "versionName": "5.0.0-alpha.9",
               "changelog": "旧文案", "published": "2026-12-21", "apkUrl": ""}
        snap = prepare.build_snapshot(50010, "5.0.0-alpha.10", ext)
        self.assertEqual(snap["changelog"], "")
        self.assertIsNone(snap["published"])
        self.assertIn("alpha.10", snap["apkUrl"])

    def test_diff_detects_and_matches(self):
        expected = prepare.build_snapshot(50010, "5.0.0-alpha.10", {})
        self.assertEqual(prepare.diff_snapshot(expected, dict(expected)), [])
        stale = dict(expected)
        stale["versionName"] = "5.0.0-alpha.9"
        problems = prepare.diff_snapshot(expected, stale)
        self.assertTrue(any("versionName" in p for p in problems))


class ReproducibleCompareTest(unittest.TestCase):
    def test_content_identical_when_crc_match(self):
        with tempfile.TemporaryDirectory() as td:
            a, b = Path(td) / "a.apk", Path(td) / "b.apk"
            entries = {"classes.dex": b"dex-bytes", "assets/a.txt": b"hello"}
            _make_apk(a, entries)
            # B 写入不同的 zip 注释：归档字节不同，但条目集合与 CRC 不变
            with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as zf:
                zf.comment = b"archive-comment-b"
                for name, data in entries.items():
                    zf.writestr(name, data)
            ia, ib = repro.inspect_apk(a), repro.inspect_apk(b)
            result = repro.compare_apks(ia, ib)
            self.assertIn(result["verdict"], ("BIT_IDENTICAL", "CONTENT_IDENTICAL"))
            self.assertEqual(result["crc_diffs"], [])
            self.assertEqual(result["extra_in_a"], [])
            self.assertEqual(result["extra_in_b"], [])

    def test_different_when_entry_mutated(self):
        with tempfile.TemporaryDirectory() as td:
            a, b = Path(td) / "a.apk", Path(td) / "b.apk"
            _make_apk(a, {"x.txt": b"one"})
            _make_apk(b, {"x.txt": b"two-changed"})
            result = repro.compare_apks(repro.inspect_apk(a), repro.inspect_apk(b))
            self.assertEqual(result["verdict"], "DIFFERENT")
            self.assertTrue(result["crc_diffs"])

    def test_cli_exit_codes(self):
        with tempfile.TemporaryDirectory() as td:
            a, b = Path(td) / "a.apk", Path(td) / "b.apk"
            entries = {"x.txt": b"same"}
            _make_apk(a, entries)
            _make_apk(b, entries)
            self.assertEqual(repro.main(["--apk-a", str(a), "--apk-b", str(b)]), 0)
            _make_apk(b, {"x.txt": b"different"})
            self.assertEqual(repro.main(["--apk-a", str(a), "--apk-b", str(b)]), 1)

    def test_inspect_missing_apk_raises(self):
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(FileNotFoundError):
                repro.inspect_apk(Path(td) / "nope.apk")


class SigningTempCertIntegrationTest(unittest.TestCase):
    """真实 keytool 生成临时证书（仅审计临时目录），核对 keystore 落盘与指纹可读。"""

    def test_generate_temp_keystore_and_read_fingerprint(self):
        keytool = signing.locate_keytool(ROOT)
        if keytool is None:
            self.skipTest("未找到 JDK keytool.exe")
        with tempfile.TemporaryDirectory() as td:
            ks = Path(td) / "tmp-release.keystore"
            rc = signing.main([
                "generate", "--keystore", str(ks),
                "--alias", "mangjuan-test",
                "--store-password", "TempPass-alpha10",
                "--key-password", "TempPass-alpha10",
            ])
            self.assertEqual(rc, 0)
            self.assertTrue(ks.exists())
            self.assertGreater(ks.stat().st_size, 1000)
            fp = signing.read_fingerprints(ks, "TempPass-alpha10", keytool)
            self.assertEqual(len(fp["sha256"]), 64)
            self.assertTrue(fp["sha1"])
            # 临时测试证书不得等于 pinned 生产证书
            self.assertNotEqual(
                fp["sha256"],
                "04b5c519374a17881c1089f7db287da615f8dad04f78c857d3f49c225b6eb8ed")


class GradleEnvConsistencyTest(unittest.TestCase):
    def test_build_gradle_uses_signing_env_vars(self):
        gradle_text = (ROOT / "mobile" / "pyapp" / "app" / "build.gradle").read_text(
            encoding="utf-8")
        for var in (signing.ENV_KEYSTORE_PATH, signing.ENV_STORE_PASSWORD,
                    signing.ENV_KEY_ALIAS, signing.ENV_KEY_PASSWORD):
            self.assertIn(var, gradle_text, f"build.gradle 缺少环境变量 {var}")

    def test_signing_constants_match_gradle_names(self):
        self.assertEqual(signing.ENV_KEYSTORE_PATH, "MANGJUAN_KEYSTORE_PATH")
        self.assertEqual(signing.ENV_STORE_PASSWORD, "MANGJUAN_STORE_PASSWORD")
        self.assertEqual(signing.ENV_KEY_ALIAS, "MANGJUAN_KEY_ALIAS")
        self.assertEqual(signing.ENV_KEY_PASSWORD, "MANGJUAN_KEY_PASSWORD")


if __name__ == "__main__":
    unittest.main()
