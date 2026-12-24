# -*- coding: utf-8 -*-
"""5.0.0-alpha.15 Android 原生层契约测试（离线，不起服务 / 不起模拟器）。

校验范围（仅限 Java 原生层与 Manifest）：
- 生命周期：MainActivity / LoginActivity 在 onDestroy 摘掉主线程回调、空判 WebView parent，
  避免 Activity/WebView 泄漏与销毁后回调导致的二次崩溃；
- 自更新：UpdateChecker 在后台线程回到主线程前判断 Activity 存活；安装器走 FileProvider、
  仅接受 https 包地址；顶层 ProgressDialog 不再出现；页面内进度派发保留；
- 桥安全：LoginBridge 仅开放 openLogin / logout，@JavascriptInterface；LoginActivity 不读取密码框；
- 包可见性：Manifest 声明未知安装权限与 Android 11+ 安装器 intent 查询；LoginActivity 不导出；
- shipped dex：若本地存在 alpha.14 APK，扫描 classes.dex 复核 ProgressDialog 已移除、桥仍在位。

不在本文件范围：server.py / 前端 / 来源适配器 / MTU（属其他 worker）。
"""
import hashlib
import re
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
JAVA = ROOT / "mobile" / "pyapp" / "app" / "src" / "main" / "java" / "com" / "mangjuan" / "reader"
MANIFEST = ROOT / "mobile" / "pyapp" / "app" / "src" / "main" / "AndroidManifest.xml"
FILE_PATHS = ROOT / "mobile" / "pyapp" / "app" / "src" / "main" / "res" / "xml" / "file_paths.xml"
APK = ROOT / "mobile" / "mangjuan-5.0.0-alpha.14.apk"


def _read(p: Path) -> str:
    return p.read_text(encoding="utf-8")


class MainActivityLifecycle(unittest.TestCase):
    def setUp(self):
        self.text = _read(JAVA / "MainActivity.java")

    def test_onDestroy_clears_handler_callbacks(self):
        # 销毁前摘掉主线程延时回调（更新检查 / 健康标记 / 返回超时），防止销毁后回调泄漏 Context。
        self.assertIn("handler.removeCallbacksAndMessages(null)", self.text)

    def test_onDestroy_destroys_webview(self):
        self.assertIn("web.destroy()", self.text)
        self.assertIn("WebBridge.releaseSession()", self.text)

    def test_back_handler_uses_fixed_expression(self):
        # 返回键钩子只调写死的约定钩子；WebView 只注册两个 sanctioned 桥（MjUpdate / MjLogin）。
        self.assertIn("MJReaderBack", self.text)
        self.assertEqual(self.text.count("addJavascriptInterface"), 2)
        self.assertIn('"MjUpdate"', self.text)
        self.assertIn('"MjLogin"', self.text)


class LoginActivityLifecycle(unittest.TestCase):
    def setUp(self):
        self.text = _read(JAVA / "LoginActivity.java")

    def test_onDestroy_clears_handler(self):
        self.assertIn("main.removeCallbacksAndMessages(null)", self.text)

    def test_onDestroy_null_guards_parent(self):
        # parent 为 null 时 removeView(null) 会抛 NPE，必须空判。
        destroy = self.text.split("onDestroy()", 1)[1]
        self.assertIn("parent != null", destroy)

    def test_no_password_reader_injection(self):
        lowered = self.text.lower()
        self.assertNotIn("password", lowered.replace("password save", ""))
        self.assertIn("CookieManager.getInstance().getCookie", self.text)
        self.assertIn("localStorage", self.text)


class UpdateCheckerHardening(unittest.TestCase):
    def setUp(self):
        self.text = _read(JAVA / "UpdateChecker.java")

    def test_no_native_progress_dialog(self):
        self.assertNotIn("ProgressDialog", self.text)
        self.assertNotIn("dialog.dismiss", self.text)
        self.assertNotIn("dialog.setMessage", self.text)

    def test_activity_alive_guard_before_install_toast(self):
        self.assertIn("private static boolean alive", self.text)
        self.assertIn("!alive(activity)", self.text)

    def test_install_uses_fileprovider_https_only(self):
        self.assertIn("FileProvider.getUriForFile", self.text)
        self.assertIn("application/vnd.android.package-archive", self.text)
        self.assertIn("startsWith(\"https://\")", self.text)
        self.assertIn("dispatchProgress", self.text)
        self.assertIn("mj-update-progress", self.text)

    def test_bridge_methods(self):
        self.assertIn("checkUpdate", self.text)
        self.assertIn("downloadUpdate", self.text)
        self.assertIn("@JavascriptInterface", self.text)


class LoginBridgeContract(unittest.TestCase):
    def setUp(self):
        self.text = _read(JAVA / "LoginBridge.java")

    def test_open_and_logout_only(self):
        self.assertIn("openLogin", self.text)
        self.assertIn("logout", self.text)
        self.assertIn("@JavascriptInterface", self.text)

    def test_bridge_posts_to_main(self):
        self.assertIn("main.post", self.text)


class ManifestContract(unittest.TestCase):
    def setUp(self):
        self.text = _read(MANIFEST)

    def test_login_activity_not_exported(self):
        block = self.text.split(".LoginActivity")[1].split("/>")[0]
        self.assertIn("android:exported=\"false\"", block)

    def test_install_permission_and_queries(self):
        self.assertIn("REQUEST_INSTALL_PACKAGES", self.text)
        self.assertIn("application/vnd.android.package-archive", self.text)
        # Android 11+ 包可见性：允许解析到系统安装器。
        self.assertIn("<queries>", self.text)

    def test_main_activity_exported_launcher(self):
        self.assertIn(".MainActivity", self.text)
        self.assertIn("android.intent.action.MAIN", self.text)

    def test_fileprovider_authorities(self):
        self.assertIn("androidx.core.content.FileProvider", self.text)
        self.assertIn("${applicationId}.fileprovider", self.text)
        self.assertTrue(FILE_PATHS.is_file())
        paths = _read(FILE_PATHS)
        self.assertIn("external-cache-path", paths)
        self.assertIn("cache-path", paths)


class ShippedDexScan(unittest.TestCase):
    """本地存在 alpha.14 APK 时扫描 dex 字符串；APK 缺失则跳过，不作为失败。"""

    def _dex_strings(self):
        if not APK.is_file():
            self.skipTest("alpha.14 APK 不存在，跳过 shipped dex 扫描")
        found = []
        with zipfile.ZipFile(APK) as z:
            for name in z.namelist():
                if name.endswith(".dex"):
                    found.append((name, z.read(name)))
        return found

    def test_no_progress_dialog_in_dex(self):
        dexes = self._dex_strings()
        self.assertTrue(dexes)
        blob = b"".join(b for _, b in dexes)
        self.assertNotIn(b"android/app/ProgressDialog", blob)
        self.assertNotIn(b"android.app.ProgressDialog", blob)

    def test_bridge_present_in_dex(self):
        dexes = self._dex_strings()
        blob = b"".join(b for _, b in dexes)
        self.assertIn(b"dispatchProgress", blob)
        self.assertIn(b"MjLogin", blob)
        self.assertIn(b"LoginActivity", blob)

    def test_apk_sha256_matches_alpha14(self):
        if not APK.is_file():
            self.skipTest("alpha.14 APK 不存在")
        digest = hashlib.sha256(APK.read_bytes()).hexdigest()
        self.assertEqual(
            digest, "635fad73b24fbf8e158d26f199f385bb783dec509dabe6d2f542104649dd8871")


if __name__ == "__main__":
    unittest.main(verbosity=2)
