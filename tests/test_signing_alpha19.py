# -*- coding: utf-8 -*-
"""5.0.0-alpha.19 生产签名落地 / prod 渠道 / 备份恢复演练 离线契约测试。

不接触真实 keystore / 口令；覆盖：
  - 正式 keystore 生成参数（Production DN、RSA2048、有效期 ≥25 年）与保护约束；
  - prod 渠道环境变量、build.gradle 独立 applicationId 后缀、PS1 编排与产物命名；
  - verify 脚本 prod 渠道证书隔离、v2/v3 方案、debuggable=false 校验口径；
  - 误配置早失败、口令不入库、文档迁移/备份/恢复/轮换策略齐备。
"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT))

import signing_setup as signing  # noqa: E402
import verify_release_artifacts as verifyart  # noqa: E402

ALPHA_PIN = "04b5c519374a17881c1089f7db287da615f8dad04f78c857d3f49c225b6eb8ed"
GRADLE = ROOT / "mobile" / "pyapp" / "app" / "build.gradle"
PS1 = ROOT / "scripts" / "build_release_apk.ps1"
VERIFY = ROOT / "scripts" / "verify_release_artifacts.py"
DOC = ROOT / "docs" / "RELEASE_SIGNING.md"


class GenerationPolicyTests(unittest.TestCase):
    def test_default_dn_production(self):
        self.assertIn("Mangjuan Production", signing.DEFAULT_DN)
        self.assertIn("Release", signing.DEFAULT_DN)

    def test_validity_and_key_size(self):
        self.assertGreaterEqual(signing.DEFAULT_VALIDITY_DAYS, 25 * 365)
        self.assertEqual(signing.DEFAULT_KEY_SIZE, 2048)
        self.assertEqual(signing.DEFAULT_KEY_ALG, "RSA")

    def test_rejects_debug_keystore_name(self):
        from pathlib import Path as P
        with self.assertRaises(SystemExit):
            signing._ensure_not_debug(P("debug.keystore"))

    def test_keytool_args_pkcs12(self):
        from pathlib import Path as P
        args = signing.build_keytool_args(
            P("/x/release.keystore"), "pw", "mangjuan", "pw",
            "CN=Production", 10950, "RSA", 2048, P("/jdk/keytool"))
        self.assertIn("-storetype", args)
        self.assertIn("PKCS12", args)
        self.assertIn("-keysize", args)
        self.assertIn("2048", args)
        self.assertIn("-validity", args)

    def test_env_constants_match_gradle(self):
        gradle = GRADLE.read_text(encoding="utf-8")
        for var in (signing.ENV_KEYSTORE_PATH, signing.ENV_STORE_PASSWORD,
                    signing.ENV_KEY_ALIAS, signing.ENV_KEY_PASSWORD):
            self.assertIn(var, gradle, f"build.gradle 缺少 {var}")


class ProdChannelTests(unittest.TestCase):
    def setUp(self):
        self.gradle = GRADLE.read_text(encoding="utf-8")
        self.ps1 = PS1.read_text(encoding="utf-8")
        self.verify = VERIFY.read_text(encoding="utf-8")

    def test_gradle_prod_suffix_conditioned(self):
        self.assertIn("MANGJUAN_PROD_CHANNEL", self.gradle)
        self.assertIn("applicationIdSuffix", self.gradle)
        self.assertIn(".prod", self.gradle)

    def test_ps1_prod_switch_and_output(self):
        self.assertIn("ProdChannel", self.ps1)
        self.assertIn("MANGJUAN_PROD_CHANNEL", self.ps1)
        self.assertIn(".prod.apk", self.ps1)
        self.assertIn("--prod-channel", self.ps1)

    def test_ps1_misconfig_fails_early(self):
        self.assertIn("Test-Path -LiteralPath $ksPath", self.ps1)
        self.assertIn("外部正式 keystore 已配置但文件不存在", self.ps1)
        self.assertIn("MANGJUAN_STORE_PASSWORD", self.ps1)
        self.assertIn("MANGJUAN_KEY_PASSWORD", self.ps1)

    def test_ps1_does_not_hardcode_password(self):
        self.assertNotIn("MANGJUAN_STORE_PASSWORD=", self.ps1)

    def test_verify_prod_guard_and_alpha_pin(self):
        self.assertIn("ALPHA_DEBUG_PIN_SHA256", self.verify)
        self.assertIn("prod 渠道包误用 alpha", self.verify)
        self.assertIn("--prod-channel", self.verify)

    def test_classify_cert_source(self):
        self.assertEqual(
            verifyart.classify_cert_source(ALPHA_PIN, ALPHA_PIN),
            "alpha-debug(pinned)")
        self.assertEqual(
            verifyart.classify_cert_source("deadbeef", ALPHA_PIN),
            "external-or-changed")
        self.assertEqual(
            verifyart.classify_cert_source("deadbeef", None),
            "external-release-or-unpinned")


class EnvMisconfigTests(unittest.TestCase):
    def test_empty_env_only_warns(self):
        checks = signing.check_signing_env({})
        self.assertFalse(any(c["status"] == "FAIL" for c in checks))

    def test_keystore_configured_without_password_fails(self):
        checks = signing.check_signing_env(
            {signing.ENV_KEYSTORE_PATH: "D:/secrets/x.keystore"})
        self.assertTrue(any(c["status"] == "FAIL" for c in checks))

    def test_classify_mode(self):
        self.assertEqual(signing.classify_signing_mode({}), "alpha-debug-fallback")
        self.assertEqual(
            signing.classify_signing_mode({signing.ENV_KEYSTORE_PATH: "x.ks"}),
            "external-release")


class DocumentationTests(unittest.TestCase):
    def setUp(self):
        self.doc = DOC.read_text(encoding="utf-8")

    def test_migration_strategy_documented(self):
        for token in ("无法覆盖升级", "UPDATE_INCOMPATIBLE_SIGNATURE",
                      "卸载后重装", "双包名", "applicationIdSuffix", ".prod"):
            self.assertIn(token, self.doc, f"文档缺少 {token}")

    def test_backup_restore_rotation_documented(self):
        for token in ("离线", "备份", "恢复演练", "指纹核对", "轮换", "丢失"):
            self.assertIn(token, self.doc, f"文档缺少 {token}")

    def test_alpha_continuity_redline(self):
        self.assertIn("04b5c519", self.doc)
        self.assertIn("pinned", self.doc)


if __name__ == "__main__":
    unittest.main(verbosity=2)
