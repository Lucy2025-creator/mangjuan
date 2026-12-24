# -*- coding: utf-8 -*-
"""5.0.0-alpha.14 站点登录专项契约测试。

不启动服务 / 模拟器；离线校验：会话持久化与脱敏、路由接线、原生登录桥、
UpdateChecker 不再弹顶层进度对话框、Web 资源根目录与 webroot 镜像一致。
"""
import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import site_login  # noqa: E402

SERVER = ROOT / "server.py"
PY_SERVER = ROOT / "mobile" / "pyapp" / "app" / "src" / "main" / "python" / "server.py"
JAVA = ROOT / "mobile" / "pyapp" / "app" / "src" / "main" / "java" / "com" / "mangjuan" / "reader"
MANIFEST = ROOT / "mobile" / "pyapp" / "app" / "src" / "main" / "AndroidManifest.xml"
WEBROOT = ROOT / "mobile" / "pyapp" / "app" / "src" / "main" / "assets" / "webroot"


def _read(p: Path) -> str:
    return p.read_text(encoding="utf-8")


class SessionPersistence(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="mj-login-a14-"))
        self.orig_file = site_login.FILE
        site_login.FILE = self.tmp / "site-login.json"

    def tearDown(self):
        site_login.FILE = self.orig_file

    def test_save_status_clear_cycle(self):
        res = site_login.save_session(
            "demo", "Demo站", "https://demo.example/login",
            "sid=abc123; token=secret9; Path=/", {"k": "v"}, "manual", "manga")
        self.assertTrue(res["ok"])
        self.assertTrue(res["logged_in"])
        self.assertEqual(res["cookie_count"], 2)
        self.assertEqual(res["storage_keys"], 1)
        # 状态回读不暴露任何 cookie / 存储值
        self.assertNotIn("abc123", json.dumps(res, ensure_ascii=False))
        self.assertNotIn("secret9", json.dumps(res, ensure_ascii=False))

        st = site_login.status("demo")
        self.assertTrue(st["logged_in"])
        self.assertNotIn("abc123", json.dumps(st, ensure_ascii=False))

        listed = site_login.list_sources([("demo", "Demo站", "https://demo.example/login", "manga")])
        self.assertEqual(len(listed["sites"]), 1)
        self.assertNotIn("secret9", json.dumps(listed, ensure_ascii=False))

        cleared = site_login.clear_session("demo")
        self.assertTrue(cleared["cleared"])
        self.assertFalse(site_login.status("demo")["logged_in"])

    def test_normalize_cookies_filters_attrs(self):
        cookies = site_login.normalize_cookies("sid=abc; Path=/; HttpOnly; token=xyz; ; =skip")
        self.assertEqual(cookies, {"sid": "abc", "token": "xyz"})
        self.assertEqual(site_login.cookie_header("sid=abc; token=xyz"), "sid=abc; token=xyz")

    def test_cookies_for_matches_host(self):
        site_login.save_session("demo", "Demo", "https://demo.example/", "sid=abc", {}, "manual")
        self.assertEqual(site_login.cookies_for("demo.example"), "sid=abc")
        self.assertEqual(site_login.cookies_for("other.example"), "")

    def test_persisted_file_is_json(self):
        site_login.save_session("demo", "Demo", "https://demo.example/", "sid=abc", {}, "manual")
        data = json.loads(site_login.FILE.read_text(encoding="utf-8"))
        self.assertIn("demo", data["sessions"])
        self.assertEqual(data["sessions"]["demo"]["source"], "manual")


class ServerWiring(unittest.TestCase):
    def test_routes_registered(self):
        text = _read(SERVER)
        for route in ("/api/site-login/sites", "/api/site-login/status",
                      "/api/site-login/probe", "/api/site-login/cookie",
                      "/api/site-login/import", "/api/site-login/logout"):
            self.assertIn(route, text)
        self.assertIn("import site_login", text)
        # POST 白名单包含登录写操作
        self.assertIn('"/api/site-login/cookie"', text)
        self.assertIn('"/api/site-login/import"', text)
        self.assertIn('"/api/site-login/logout"', text)

    def test_python_server_mirror(self):
        self.assertEqual(hashlib.sha256(SERVER.read_bytes()).hexdigest(),
                         hashlib.sha256(PY_SERVER.read_bytes()).hexdigest())


class UpdateProgressRemoved(unittest.TestCase):
    def test_no_native_progress_dialog(self):
        text = _read(JAVA / "UpdateChecker.java")
        self.assertNotIn("ProgressDialog", text)
        self.assertNotIn("dialog.dismiss", text)
        self.assertNotIn("dialog.setMessage", text)

    def test_in_page_progress_and_install_kept(self):
        text = _read(JAVA / "UpdateChecker.java")
        self.assertIn("dispatchProgress", text)
        self.assertIn("install(activity, target)", text)
        self.assertIn("mj-update-progress", text)


class AndroidBridge(unittest.TestCase):
    def test_manifest_registers_login_activity(self):
        text = _read(MANIFEST)
        self.assertIn(".LoginActivity", text)
        block = text.split(".LoginActivity")[1].split("/>")[0]
        self.assertIn("android:exported=\"false\"", block)

    def test_main_activity_adds_mjlogin(self):
        text = _read(JAVA / "MainActivity.java")
        self.assertIn('"MjLogin"', text)
        self.assertIn("LoginBridge", text)

    def test_login_bridge_methods(self):
        text = _read(JAVA / "LoginBridge.java")
        self.assertIn("openLogin", text)
        self.assertIn("logout", text)
        self.assertIn("@JavascriptInterface", text)

    def test_login_activity_does_not_inject_password_reader(self):
        text = _read(JAVA / "LoginActivity.java")
        # 只回读 CookieManager 与 localStorage；不读取 password / 表单字段
        self.assertNotIn("password", text.lower().replace("password save", ""))
        self.assertIn("CookieManager.getInstance().getCookie", text)
        self.assertIn("localStorage", text)


class WebAssets(unittest.TestCase):
    def test_login_page_mirrored(self):
        for name in ("login.html", "login.js"):
            self.assertEqual(
                hashlib.sha256((ROOT / name).read_bytes()).hexdigest(),
                hashlib.sha256((WEBROOT / name).read_bytes()).hexdigest(),
                f"{name} 根目录与 webroot 不一致")

    def test_server_serves_login_page(self):
        text = _read(SERVER)
        self.assertIn('"/login"', text)
        self.assertIn('"/login.js"', text)

    def test_login_js_calls_bridge_and_backend(self):
        text = _read(ROOT / "login.js")
        self.assertIn("MjLogin", text)
        self.assertIn("/api/site-login/sites", text)
        self.assertIn("/api/site-login/logout", text)
        self.assertIn("/api/site-login/import", text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
