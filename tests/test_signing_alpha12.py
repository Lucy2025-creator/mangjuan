# -*- coding: utf-8 -*-
"""5.0.0-alpha.12 签名决策落地契约（离线，不碰真实 keystore / 口令）。

覆盖：
- RELEASE_SIGNING.md 记录了 2026-12-24 决策：alpha/beta 沿用现证书，稳定版前完成正式密钥迁移；
- 迁移路径（沿用/卸载重装/双包名）、离线备份与恢复演练在文档中留档；
- signing_setup.check_signing_env 在未注入正式 keystore 时只给 WARN（alpha 允许），不出 FAIL；
- build.gradle 签名环境变量名与脚本常量一致。
"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import signing_setup as signing  # noqa: E402


class SigningDecisionDocTests(unittest.TestCase):
    def setUp(self):
        self.doc = (ROOT / "docs" / "RELEASE_SIGNING.md").read_text(encoding="utf-8")

    def test_decision_recorded(self):
        self.assertIn("决策已记录", self.doc)
        self.assertIn("2026-12-24", self.doc)
        self.assertIn("alpha / beta", self.doc)
        # alpha/beta 沿用现 pinned 证书
        self.assertRegex(self.doc, r"沿用现 pinned 调试证书")

    def test_migration_paths_documented(self):
        for token in ("卸载后重装", "双包名", "无法覆盖升级", "UPDATE_INCOMPATIBLE_SIGNATURE"):
            self.assertIn(token, self.doc, f"迁移方案缺少 {token}")

    def test_backup_and_restore_drill_documented(self):
        for token in ("离线加密介质", "恢复演练", "指纹核对", "签一个测试包验签"):
            self.assertIn(token, self.doc, f"备份/恢复演练缺少 {token}")

    def test_stable_release_key_precondition_documented(self):
        self.assertIn("稳定版", self.doc)
        self.assertIn("正式密钥", self.doc)


class SigningEnvPolicyTests(unittest.TestCase):
    def test_empty_env_only_warns_no_fail(self):
        checks = signing.check_signing_env({})
        self.assertFalse(any(c["status"] == "FAIL" for c in checks),
                         f"未注入正式 keystore 不应出 FAIL：{checks}")
        self.assertTrue(any(c["status"] == "WARN" for c in checks))

    def test_env_constants_match_gradle(self):
        gradle = (ROOT / "mobile" / "pyapp" / "app" / "build.gradle").read_text(encoding="utf-8")
        for var in (signing.ENV_KEYSTORE_PATH, signing.ENV_STORE_PASSWORD,
                    signing.ENV_KEY_ALIAS, signing.ENV_KEY_PASSWORD):
            self.assertIn(var, gradle, f"build.gradle 缺少 {var}")

    def test_verify_alias_default(self):
        self.assertEqual(signing.ENV_KEY_ALIAS, "MANGJUAN_KEY_ALIAS")


if __name__ == "__main__":
    unittest.main()
