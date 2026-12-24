# -*- coding: utf-8 -*-
"""5.0.0-alpha.17 登录专项回归测试（离线，不联网）。

覆盖：
- 6 个「需本人合法账号」站点清单：地址公网 http/https、id 唯一、未实测标注、字段/提示齐全；
- 凭据字段校验（公网地址 / Cookie 非空 / 存储为对象 / 脱敏不落值 / 登记站点匹配）；
- 四段复测离线自检；本地合成闭环（保存 → cookie 回读 → 四段桩测 → 退出/重启持久化）；
- 错误与产物不泄露凭据值；凭据目录可被环境变量重定向、文件不落仓库。

不启动服务 / 模拟器；不读取真实账号凭据。
"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "audit-loop" / "work-5.0.0-alpha.17" / "acceptance" / "evidence" / "scripts"
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(SCRIPTS))

# 同一 pytest 进程里更早收集的 test_login_alpha14/15/16 可能已从各自工作目录
# 导入同名模块（登录站点清单/向导/四段脚本）。这里按文件路径剔除旧缓存，
# 确保 alpha.17 测的是本工作包的脚本，而不受收集顺序影响。
for _name in ("login_sites", "login_creds_wizard", "real_login_four_stage"):
    _cached = sys.modules.get(_name)
    _file = getattr(_cached, "__file__", "") if _cached is not None else ""
    if _cached is not None and Path(_file).resolve().parent != SCRIPTS.resolve():
        del sys.modules[_name]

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
            self.assertIn("cookie", s.get("fields", []))
            self.assertTrue(s.get("hint"))

    def test_sites_marked_unverified(self):
        for s in login_sites.LOGIN_SITES:
            self.assertNotIn("cookies", s)
            self.assertNotIn("token", s)
            self.assertNotIn("password", s)


class ValidateTests(unittest.TestCase):
    def test_accepts_good_creds(self):
        report = login_creds_wizard.validate_creds(_good_creds())
        self.assertTrue(report["ok"])
        self.assertEqual(report["cookie_count"], 2)
        self.assertEqual(report["storage_keys"], 1)
        self.assertTrue(report["registry_match"])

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
        self.assertNotIn('"k": "v"', report)

    def test_mismatched_registry_home_flagged(self):
        creds = _good_creds()
        creds["home"] = "https://bilibili.com"
        report = login_creds_wizard.validate_creds(creds)
        self.assertFalse(report["ok"])
        self.assertFalse(report["registry_match"])


class SelftestTests(unittest.TestCase):
    def test_selftest_passes(self):
        result = real_login_four_stage.selftest()
        self.assertTrue(result["ok"], result["checks"])


class ClosedLoopTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="mj-login-a17-"))
        self.orig_file = site_login.FILE
        site_login.FILE = self.tmp / "site-login.json"

    def tearDown(self):
        site_login.FILE = self.orig_file

    def test_save_readback_redacted_and_stubbed_stages(self):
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
        self.assertNotIn('"k": "v"', blob)

    def test_invalid_home_not_saved(self):
        creds = _good_creds()
        creds["home"] = "http://127.0.0.1/"
        result = real_login_four_stage.run(creds, proxy="")
        self.assertFalse(result["ok"])
        self.assertFalse(result["summary"]["authenticated"])

    def test_persistence_roundtrip_restart_and_clear(self):
        rt = real_login_four_stage.persistence_roundtrip("known-pixiv.net")
        self.assertTrue(rt["saved"]["logged_in"])
        self.assertEqual(rt["saved"]["cookie_count"], 2)
        # 重启后从磁盘重新加载仍在线
        self.assertTrue(rt["after_restart"]["logged_in"])
        self.assertEqual(rt["after_restart"]["cookie_count"], 2)
        self.assertTrue(rt["cookie_header_present"])
        # 退出清空后不再在线
        self.assertTrue(rt["cleared"]["cleared"])
        self.assertFalse(rt["after_clear"]["logged_in"])
        blob = json.dumps(rt, ensure_ascii=False)
        self.assertNotIn("loopsid", blob)  # cookie 值不落盘报告
        self.assertNotIn("lptok", blob)
        self.assertNotIn('"k": "v"', blob)


class WizardFsTests(unittest.TestCase):
    def test_creds_dir_overridable_and_no_repo_write(self):
        with tempfile.TemporaryDirectory(prefix="mj-creds-") as d:
            os.environ["MJ_LOGIN_CREDS_DIR"] = d
            try:
                p = login_creds_wizard.creds_path("known-pixiv.net")
                self.assertEqual(p.parent, Path(d))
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
    def test_login_page_documents_cli_flow_and_privacy(self):
        html = LOGIN_HTML.read_text(encoding="utf-8")
        for token in ("login_creds_wizard", "real_login_four_stage",
                      "验证码", "付费墙", "DRM", "本人合法账号", "密码", "本机"):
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
