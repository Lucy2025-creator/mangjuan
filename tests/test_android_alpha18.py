# -*- coding: utf-8 -*-
"""5.0.0-alpha.18 Android 签名链 / OEM WebView / 更新可达性契约（离线，不起服务 / 模拟器）。

范围（与主控任务边界对齐）：
- 签名方案：env 注入外部 keystore、缺失回退 alpha debug、v1/v2/v3、release 关闭 debuggable；
- 构建链：前置签名模式判定、误配置早失败、产物 signing.json 元数据、证书来源分类；
- WebView OEM 保守加固：文件/内容访问关闭、第三方 cookie 关闭、多窗口关闭、定位关闭、安全浏览；
- 更新可达性：不可达分类不冒充最新、lastUpdateCheck 桥、https-only 守卫保留；
- 不在本文件范围：server.py / 根前端 / 来源 / MTU / 版本号递增 / 发布 APK。
"""
import py_compile
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
JAVA = ROOT / "mobile" / "pyapp" / "app" / "src" / "main" / "java" / "com" / "mangjuan" / "reader"
GRADLE = ROOT / "mobile" / "pyapp" / "app" / "build.gradle"
MANIFEST = ROOT / "mobile" / "pyapp" / "app" / "src" / "main" / "AndroidManifest.xml"
PS1 = ROOT / "scripts" / "build_release_apk.ps1"
VERIFY = ROOT / "scripts" / "verify_release_artifacts.py"
PREPARE = ROOT / "scripts" / "prepare_embedded_manifest.py"

sys.path.insert(0, str(ROOT / "scripts"))
import signing_setup  # noqa: E402

CURRENT_VERSION_CODE = 50019
CURRENT_VERSION_NAME = "5.0.0-alpha.19"


def _read(p: Path) -> str:
    return p.read_text(encoding="utf-8")


class GradleSigningContract(unittest.TestCase):
    def setUp(self):
        self.gradle = _read(GRADLE)

    def test_version_not_bumped(self):
        """alpha.18 发布 bump 后版本号应为 50018 / 5.0.0-alpha.18。"""
        self.assertIn(f"versionCode {CURRENT_VERSION_CODE}", self.gradle)
        self.assertIn(f'versionName "{CURRENT_VERSION_NAME}"', self.gradle)

    def test_release_env_injection_and_fallback(self):
        for var in (signing_setup.ENV_KEYSTORE_PATH, signing_setup.ENV_STORE_PASSWORD,
                    signing_setup.ENV_KEY_ALIAS, signing_setup.ENV_KEY_PASSWORD):
            self.assertIn(var, self.gradle, f"build.gradle 缺少 {var}")
        # 回退分支仍指向 pinned debug.keystore（不伪造正式 keystore）
        self.assertIn('file("../../tools/debug.keystore")', self.gradle)

    def test_signing_schemes_explicit_and_release_debuggable_off(self):
        for scheme in ("enableV1Signing true", "enableV2Signing true", "enableV3Signing true"):
            self.assertIn(scheme, self.gradle)
        release_block = self.gradle.split("buildTypes {", 1)[1]
        self.assertIn("debuggable false", release_block)
        # 签名模式元数据暴露给编排脚本 / 产物元数据
        self.assertIn("project.ext.mangjuanSigningMode", self.gradle)
        self.assertIn("external-release", self.gradle)
        self.assertIn("alpha-debug-fallback", self.gradle)


class SigningSetupContract(unittest.TestCase):
    def test_classify_modes(self):
        self.assertEqual(signing_setup.classify_signing_mode({}), "alpha-debug-fallback")
        self.assertEqual(
            signing_setup.classify_signing_mode({signing_setup.ENV_KEYSTORE_PATH: "x.keystore"}),
            "external-release")

    def test_empty_env_only_warns_no_fail(self):
        checks = signing_setup.check_signing_env({})
        self.assertFalse(any(c["status"] == "FAIL" for c in checks))
        self.assertTrue(any(c["status"] == "WARN" for c in checks))

    def test_env_constants_match_gradle(self):
        for var in (signing_setup.ENV_KEYSTORE_PATH, signing_setup.ENV_STORE_PASSWORD,
                    signing_setup.ENV_KEY_ALIAS, signing_setup.ENV_KEY_PASSWORD):
            self.assertIn(var, _read(GRADLE))


class BuildOrchestrationContract(unittest.TestCase):
    def setUp(self):
        self.ps1 = _read(PS1)

    def test_signing_mode_banner_and_fallback_label(self):
        self.assertIn("external-release", self.ps1)
        self.assertIn("alpha-debug-fallback", self.ps1)
        self.assertIn("回退 alpha debug 证书", self.ps1)

    def test_misconfigured_external_keystore_fails_early(self):
        # 配置了外部 keystore 但文件缺失 / 口令缺失时必须早失败，不静默回退
        self.assertIn("Test-Path -LiteralPath $ksPath", self.ps1)
        self.assertIn("外部正式 keystore 已配置但文件不存在", self.ps1)
        self.assertIn("MANGJUAN_STORE_PASSWORD", self.ps1)
        self.assertIn("MANGJUAN_KEY_PASSWORD", self.ps1)

    def test_writes_signing_metadata(self):
        self.assertIn("signing.json", self.ps1)
        self.assertIn("certSha256", self.ps1)
        self.assertIn("signingMode", self.ps1)

    def test_pin_only_applied_in_fallback_mode(self):
        # 回退 debug 时 pin 当前调试证书；外部正式证书不 pin 调试指纹
        self.assertIn('$signingMode -eq "alpha-debug-fallback"', self.ps1)
        self.assertIn("--pin-cert-sha256", self.ps1)

    def test_no_password_in_metadata(self):
        # 签名元数据只写模式/路径/指纹，不得落库口令
        self.assertNotIn("MANGJUAN_STORE_PASSWORD=", self.ps1)
        self.assertNotIn("storePassword", self.ps1.split("signingMeta", 1)[1])


class VerifyScriptContract(unittest.TestCase):
    def test_classify_cert_source(self):
        self.assertEqual(signing_setup.classify_signing_mode({}), "alpha-debug-fallback")
        import verify_release_artifacts as verify
        pin = "04b5c519374a17881c1089f7db287da615f8dad04f78c857d3f49c225b6eb8ed"
        self.assertEqual(verify.classify_cert_source(pin, pin), "alpha-debug(pinned)")
        self.assertEqual(verify.classify_cert_source(pin, None), "external-release-or-unpinned")
        self.assertEqual(verify.classify_cert_source("abc", pin), "external-or-changed")
        self.assertEqual(verify.classify_cert_source(None, pin), "unknown")

    def test_signing_info_in_json_output(self):
        verify_text = _read(VERIFY)
        self.assertIn('"signing": signing_info', verify_text)


class UpdateReachabilityContract(unittest.TestCase):
    def setUp(self):
        self.text = _read(JAVA / "UpdateChecker.java")

    def test_https_only_guard_kept(self):
        self.assertIn('startsWith("https://")', self.text)
        self.assertIn("FileProvider.getUriForFile", self.text)
        self.assertNotIn("ProgressDialog", self.text)
        # 回环例外不得残留进正式源码
        self.assertNotIn("10.0.2.2", self.text)

    def test_unreachable_classification_present(self):
        for token in ("isNetworkUnreachable", "unreachable", "无法连接更新服务器，请检查网络或代理后重试"):
            self.assertIn(token, self.text)
        for ex in ("UnknownHostException", "ConnectException", "NoRouteToHostException",
                   "SocketTimeoutException", "SSLException"):
            self.assertIn(ex, self.text)

    def test_last_update_check_bridge_present(self):
        self.assertIn("lastUpdateCheck", self.text)
        self.assertIn("lastUpdateCheckJson", self.text)
        self.assertIn("\"status\"", self.text)
        self.assertIn("\"detail\"", self.text)

    def test_invalid_or_unreachable_do_not_refresh_throttle(self):
        # 节流时间戳只在成功拿到有效清单后写入
        self.assertIn('putLong("last_check"', self.text)


class MainActivityWebViewContract(unittest.TestCase):
    def setUp(self):
        self.text = _read(JAVA / "MainActivity.java")

    def test_credential_isolation_kept(self):
        self.assertIn("settings.setAllowFileAccess(false)", self.text)
        self.assertIn("settings.setAllowContentAccess(false)", self.text)
        self.assertIn("setAcceptThirdPartyCookies(web, false)", self.text)
        self.assertNotIn("10.0.2.2", self.text)

    def test_conservative_oem_hardening(self):
        self.assertIn("settings.setSupportMultipleWindows(false)", self.text)
        self.assertIn("settings.setGeolocationEnabled(false)", self.text)
        self.assertIn("settings.setSafeBrowsingEnabled(true)", self.text)
        # WebView 提供方（包名/版本）探测记录，便于诊断 OEM 缺 WebView
        self.assertIn("WebView.getCurrentWebViewPackage()", self.text)

    def test_mixed_content_retained_for_local_engine(self):
        # 主界面只加载本机引擎；混合内容策略保留（引擎代理回源），未改成无条件放开站外
        self.assertIn("MIXED_CONTENT_ALWAYS_ALLOW", self.text)


class WebBridgeDebugGateContract(unittest.TestCase):
    def setUp(self):
        self.text = _read(JAVA / "WebBridge.java")

    def test_debugging_only_for_debuggable_or_alpha_channel(self):
        # beta/稳定版不开放 WebView CDP；debug 构建与 -alpha 测试通道保留 smoke/M8 自动化
        self.assertIn("setWebContentsDebuggingEnabled(debuggable || alphaChannel)", self.text)
        self.assertIn('contains("-alpha")', self.text)
        self.assertIn("FLAG_DEBUGGABLE", self.text)


class ManifestContract(unittest.TestCase):
    def setUp(self):
        self.manifest = _read(MANIFEST)

    def test_permissions_declared(self):
        for perm in ("INTERNET", "ACCESS_NETWORK_STATE", "REQUEST_INSTALL_PACKAGES",
                     "POST_NOTIFICATIONS"):
            self.assertIn(f"android.permission.{perm}", self.manifest)

    def test_main_activity_only_launcher_exported(self):
        self.assertIn("android:exported=\"true\"", self.manifest)
        self.assertIn("android.intent.action.MAIN", self.manifest)
        self.assertIn("android.intent.category.LAUNCHER", self.manifest)
        # 未为 MainActivity 注册 VIEW 深链过滤器
        main_block = self.manifest.split(".MainActivity", 1)[1].split("</activity>", 1)[0]
        self.assertNotIn("android.intent.action.VIEW", main_block)

    def test_cleartext_retained_for_local_engine(self):
        self.assertIn("android:usesCleartextTraffic=\"true\"", self.manifest)


class SnapshotContract(unittest.TestCase):
    def test_embedded_snapshot_digest_placeholder(self):
        prepare = _read(PREPARE)
        self.assertIn('"sha256": None', prepare)
        self.assertIn('"size": None', prepare)


class ScriptsCompileContract(unittest.TestCase):
    def test_changed_scripts_compile(self):
        for rel in ("scripts/signing_setup.py", "scripts/verify_release_artifacts.py",
                    "scripts/prepare_embedded_manifest.py"):
            py_compile.compile(str(ROOT / rel), doraise=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
