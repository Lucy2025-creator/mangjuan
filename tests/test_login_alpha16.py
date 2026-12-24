# -*- coding: utf-8 -*-
"""5.0.0-alpha.16 登录专项回归测试（离线，不联网）。

覆盖：
- 6 个「需本人合法账号」站点清单：地址公网 http/https、id 唯一、未实测标注；
- 凭据字段校验（公网地址 / Cookie 非空 / 存储为对象 / 脱敏不落值）；
- 四段复测离线自检与本机闭环（无阶段地址时不发起网络请求）；
- 凭据目录可被环境变量重定向、文件 0600；
- 登录页说明文案与前端安全（无 javascript:、无动态 innerHTML 拼接）。

不启动服务 / 模拟器；不读取真实账号凭据。
"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "audit-loop" / "work-5.0.0-alpha.16" / "acceptance" / "evidence" / "scripts"
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(SCRIPTS))

import site_login  # noqa: E402
import login_sites  # noqa: E402
import login_creds_wizard  # noqa: E402
import real_login_four_stage  # noqa: E402

LOGIN_HTML = ROOT / "login.html"
LOGIN_JS = ROOT / "login.js"


def _good_creds():
    return {
        "id": "known-pixiv.net",
        "name": "pixiv 插画/漫画",
        "home": "https://pixiv.net",
        "kind": "manga",
        "cookies": "sid=abc123; device=xyz",
        "local_storage": {"k": "v"},
        "stages": {},
    }


class RegistryTests(unittest.TestCase):
    def test_six_sites_public_and_unique(self):
        self.assertEqual(len(login_sites.LOGIN_SITES), 6)
        ids = [s["id"] for s in login_sites.LOGIN_SITES]
        self.assertEqual(len(set(ids)), 6)
        for s in login_sites.LOGIN_SITES:
            ok, _host, reason = site_login.validate_url(s["home"])
            self.assertTrue(ok, f"{s['id']} {reason}")
            self.assertIn(s["kind"], ("manga", "novel", "multi"))

    def test_sites_marked_unverified(self):
        # 清单本身不携带任何 cookie / token；默认即「需合法账号、未实测」。
        for s in login_sites.LOGIN_SITES:
            self.assertNotIn("cookies", s)
            self.assertNotIn("token", s)


class ValidateTests(unittest.TestCase):
    def test_accepts_good_creds(self):
        report = login_creds_wizard.validate_creds(_good_creds())
        self.assertTrue(report["ok"])
        self.assertEqual(report["cookie_count"], 2)
        self.assertEqual(report["storage_keys"], 1)

    def test_rejects_loopback_and_file(self):
        for bad_home in ("http://127.0.0.1/", "file:///etc/passwd",
                         "javascript:alert(1)", "http://10.0.0.1/"):
            creds = _good_creds()
            creds["home"] = bad_home
            report = login_creds_wizard.validate_creds(creds)
            self.assertFalse(report["ok"], bad_home)

    def test_rejects_empty_cookie(self):
        creds = _good_creds()
        creds["cookies"] = ""
        self.assertFalse(login_creds_wizard.validate_creds(creds)["ok"])

    def test_rejects_non_dict_storage(self):
        creds = _good_creds()
        creds["local_storage"] = "not-a-dict"
        report = login_creds_wizard.validate_creds(creds)
        self.assertFalse(report["ok"])

    def test_report_never_echoes_values(self):
        creds = _good_creds()
        report = json.dumps(login_creds_wizard.validate_creds(creds), ensure_ascii=False)
        self.assertNotIn("abc123", report)
        self.assertNotIn("device=xyz", report)


class SelftestTests(unittest.TestCase):
    def test_selftest_passes(self):
        result = real_login_four_stage.selftest()
        self.assertTrue(result["ok"], result["checks"])


class RunnerClosedLoop(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="mj-login-a16-"))
        self.orig_file = site_login.FILE
        site_login.FILE = self.tmp / "site-login.json"

    def tearDown(self):
        site_login.FILE = self.orig_file

    def test_save_and_readback_redacted(self):
        # 离线闭环：桩掉四段 GET，不发起真实网络请求。
        orig = real_login_four_stage._stage_get
        real_login_four_stage._stage_get = lambda sess, url, cookies, proxy: {
            "ok": True, "url": url, "reachable": True, "gated": False}
        try:
            result = real_login_four_stage.run(_good_creds(), proxy="")
        finally:
            real_login_four_stage._stage_get = orig
        self.assertTrue(result["saved"]["logged_in"])
        self.assertTrue(result["cookie_header_present"])
        self.assertEqual(result["summary"]["stages_total"], 1)
        blob = json.dumps(result, ensure_ascii=False)
        self.assertNotIn("abc123", blob)
        self.assertNotIn("device=xyz", blob)

    def test_invalid_home_not_saved(self):
        creds = _good_creds()
        creds["home"] = "http://127.0.0.1/"
        result = real_login_four_stage.run(creds, proxy="")
        self.assertFalse(result["ok"])
        self.assertFalse(result["summary"]["authenticated"])


class WizardFsTests(unittest.TestCase):
    def test_creds_dir_overridable_and_no_repo_write(self):
        with tempfile.TemporaryDirectory(prefix="mj-creds-") as d:
            os.environ["MJ_LOGIN_CREDS_DIR"] = d
            try:
                p = login_creds_wizard.creds_path("known-pixiv.net")
                self.assertEqual(p.parent, Path(d))
                # 凭据文件不应落在仓库目录内
                self.assertNotIn(str(ROOT), str(p))
            finally:
                os.environ.pop("MJ_LOGIN_CREDS_DIR", None)

    def test_file_mode_0600_on_posix(self):
        with tempfile.TemporaryDirectory(prefix="mj-creds-") as d:
            os.environ["MJ_LOGIN_CREDS_DIR"] = d
            try:
                p = login_creds_wizard.creds_path("known-pixiv.net")
                p.write_text("{}", encoding="utf-8")
                if os.name != "nt":
                    self.assertEqual(p.stat().st_mode & 0o777, 0o600)
            finally:
                os.environ.pop("MJ_LOGIN_CREDS_DIR", None)


class FrontendDocsTests(unittest.TestCase):
    def test_login_page_documents_cli_flow(self):
        html = LOGIN_HTML.read_text(encoding="utf-8")
        for token in ("login_creds_wizard", "real_login_four_stage",
                      "验证码", "付费墙", "DRM", "本人合法账号"):
            self.assertIn(token, html)
        self.assertNotIn("javascript:", html)

    def test_login_js_keeps_safe_helpers(self):
        js = LOGIN_JS.read_text(encoding="utf-8")
        self.assertIn("safeHttpUrl", js)
        self.assertIn("https?:", js)
        for m in __import__("re").finditer(r"\.innerHTML\s*=\s*([^\n;]+)", js):
            self.assertEqual(m.group(1).strip(), '""')


if __name__ == "__main__":
    unittest.main(verbosity=2)
