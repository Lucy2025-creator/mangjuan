# -*- coding: utf-8 -*-
"""5.0.0-alpha.9 Android 安全 WebView / SPA 桥离线回归测试（不访问网络）。

覆盖：
- 白名单判定：登记 host 放行、子域放行、非白名单拒绝、file:/javascript:/data:/content: 拒绝；
- 固定提取器封闭：仅 title_text / links / images，未知提取器 blocked，不调任意 JS；
- 凭据隔离：Java 桥接视图不注册 JavascriptInterface、关第三方 cookie / 表单 / 文件访问；
- 结果解析：blocked / timeout / unreachable / challenge / empty / ready 分类；
- legacy 兼容：旧 fetch / eval_current 通道保留，导航前仍先过白名单；
- 无 Java 环境 available()=False，无副作用。

说明：Java WebSettings 的真实取值在离线单测里无法实例化，本测试以源码契约断言为准；
真机 / 模拟器取值证据见 audit-loop/work-5.0.0-alpha.9/android-spa/report.md。
"""
import json
import unittest
from pathlib import Path

import spa_bridge
import webview_bridge

ROOT = Path(__file__).resolve().parent.parent
JAVA_BRIDGE = ROOT / "mobile" / "pyapp" / "app" / "src" / "main" / "java" \
        / "com" / "mangjuan" / "reader" / "WebBridge.java"
PY_BRIDGE = ROOT / "webview_bridge.py"


class _FakeBridge:
    """记录对 Java 桥的调用；按固定返回值回放，避免依赖 Android 运行时。"""

    def __init__(self):
        self.calls = []
        self.fetch_fixed_return = '{"ok":true,"value":{"title":"T","text_len":12,"snippet":"hello world"}}'
        self.eval_fixed_return = '{"ok":true,"value":[]}'
        self.fetch_return = '{"ok":true,"value":{"pages":["https://x/a.jpg"]}}'
        self.eval_current_return = '{"ok":true,"value":"data:image/webp"}'

    def isReady(self):
        return True

    def registerAllowHosts(self, csv):
        self.calls.append(("registerAllowHosts", csv))

    def fetchFixed(self, url, extractor, timeout_ms):
        self.calls.append(("fetchFixed", url, extractor, timeout_ms))
        return self.fetch_fixed_return

    def evalFixed(self, extractor, timeout_ms):
        self.calls.append(("evalFixed", extractor, timeout_ms))
        return self.eval_fixed_return

    def fetch(self, url, js, timeout_ms):
        self.calls.append(("fetch", url, js, timeout_ms))
        return self.fetch_return

    def evalCurrent(self, js, timeout_ms):
        self.calls.append(("evalCurrent", js, timeout_ms))
        return self.eval_current_return

    def selfTest(self):
        return '{"ok":true,"value":{"ready":true}}'

    def vpnStatus(self):
        return '{"ok":true,"active":false}'


class WhitelistTest(unittest.TestCase):
    def setUp(self):
        self.allow = list(spa_bridge.load_allowlist())

    def test_registered_host_allowed(self):
        self.assertTrue(spa_bridge.is_allowed("https://www.mingzw.net/mzwbook/1.html", self.allow))

    def test_subdomain_allowed(self):
        self.assertTrue(spa_bridge.is_allowed("https://sub.mingzw.net/x", self.allow))

    def test_non_whitelist_rejected(self):
        self.assertFalse(spa_bridge.is_allowed("https://evil.example/x", self.allow))

    def test_non_http_protocols_rejected(self):
        for url in ("file:///etc/passwd", "javascript:alert(1)",
                    "data:text/html,<b>x</b>", "content://media/external",
                    "about:blank"):
            with self.subTest(url=url):
                self.assertFalse(spa_bridge.is_allowed(url, self.allow))

    def test_webview_bridge_shares_spa_allowlist(self):
        self.assertEqual(set(webview_bridge.allow_hosts()), set(spa_bridge.load_allowlist()))

    def test_guard_url_returns_reason(self):
        allowed, reason = webview_bridge.guard_url("https://evil.example/")
        self.assertFalse(allowed)
        self.assertTrue(reason)
        allowed, _ = webview_bridge.guard_url("https://www.mingzw.net/")
        self.assertTrue(allowed)


class ExtractorClosureTest(unittest.TestCase):
    def test_registry_is_closed_set(self):
        self.assertEqual(webview_bridge.EXTRACTOR_NAMES,
                         ("title_text", "links", "images", "body_text"))
        self.assertEqual(set(spa_bridge.EXTRACTORS),
                         {"title_text", "links", "images", "body_text"})

    def test_fetch_fixed_unknown_extractor_blocked(self):
        fake = _FakeBridge()
        webview_bridge._bridge = lambda: fake
        res = webview_bridge.fetch_fixed("https://www.mingzw.net/", "inject_arbitrary")
        self.assertFalse(res["ok"])
        self.assertEqual(res["status"], "blocked")
        self.assertIn("未知提取器", res["reason"])
        self.assertFalse(any(c[0] == "fetchFixed" for c in fake.calls))

    def test_eval_fixed_unknown_extractor_blocked(self):
        fake = _FakeBridge()
        webview_bridge._bridge = lambda: fake
        res = webview_bridge.eval_fixed("steal_cookies")
        self.assertFalse(res["ok"])
        self.assertEqual(res["status"], "blocked")
        self.assertFalse(any(c[0] == "evalFixed" for c in fake.calls))

    def test_extra_fixed_host_allowed_but_arbitrary_rejected(self):
        fake = _FakeBridge()
        webview_bridge._bridge = lambda: fake
        # 探针显式登记的固定候选 host 放行；未登记 host 仍被拒。
        ok = webview_bridge.fetch_fixed("https://mangafire.to/", "title_text",
                                        extra_hosts={"mangafire.to"})
        self.assertTrue(ok["ok"])
        bad = webview_bridge.fetch_fixed("https://evil.example/", "title_text",
                                         extra_hosts={"mangafire.to"})
        self.assertFalse(bad["ok"])
        self.assertEqual(bad["status"], "blocked")

    def test_fetch_fixed_whitelist_rejected_before_bridge(self):
        fake = _FakeBridge()
        webview_bridge._bridge = lambda: fake
        res = webview_bridge.fetch_fixed("https://evil.example/", "title_text")
        self.assertFalse(res["ok"])
        self.assertEqual(res["status"], "blocked")
        self.assertFalse(fake.calls)

    def test_fetch_fixed_happy_path(self):
        fake = _FakeBridge()
        webview_bridge._bridge = lambda: fake
        res = webview_bridge.fetch_fixed("https://www.mingzw.net/", "title_text")
        self.assertTrue(res["ok"])
        self.assertEqual(res["status"], "ready")
        self.assertEqual(res["title"], "T")
        self.assertEqual(res["text_len"], 12)
        names = [c[0] for c in fake.calls]
        self.assertIn("fetchFixed", names)
        # ready 后补取 links / images
        self.assertIn("evalFixed", names)


class CredentialIsolationSourceTest(unittest.TestCase):
    """源码契约断言：桥接视图不挂 JS 接口、关闭持久化凭据能力。"""

    @classmethod
    def setUpClass(cls):
        cls.java = JAVA_BRIDGE.read_text(encoding="utf-8")
        cls.py = PY_BRIDGE.read_text(encoding="utf-8")

    def test_no_javascript_interface_on_bridge_view(self):
        self.assertNotIn("addJavascriptInterface", self.java)

    def test_third_party_cookies_disabled(self):
        self.assertIn("setAcceptThirdPartyCookies(web, false)", self.java)

    def test_form_data_and_password_disabled(self):
        self.assertIn("setSaveFormData(false)", self.java)
        self.assertIn("setSavePassword(false)", self.java)

    def test_file_and_content_access_disabled(self):
        self.assertIn("setAllowFileAccess(false)", self.java)
        self.assertIn("setAllowContentAccess(false)", self.java)

    def test_session_release_clears_cookies_and_cache(self):
        self.assertIn("releaseSession", self.java)
        self.assertIn("clearCache", self.java)
        self.assertIn("removeAllCookies", self.java)
        self.assertIn("clearFormData", self.java)

    def test_python_uses_safe_java_endpoints(self):
        self.assertIn("fetchFixed", self.py)
        self.assertIn("evalFixed", self.py)
        self.assertIn("registerAllowHosts", self.py)


class ResultParseTest(unittest.TestCase):
    def test_parse_ok(self):
        self.assertEqual(webview_bridge._parse('{"ok":true,"value":1}'),
                         {"ok": True, "value": 1})

    def test_parse_malformed(self):
        res = webview_bridge._parse("not-json")
        self.assertFalse(res["ok"])
        self.assertIn("无法解析", res["error"])

    def test_parse_non_dict(self):
        res = webview_bridge._parse('[1,2,3]')
        self.assertFalse(res["ok"])
        self.assertIn("结构异常", res["error"])

    def test_envelope_blocked_from_error(self):
        env = webview_bridge._fixed_envelope("https://x/",
                                             '{"ok":false,"error":"等待页面超时"}', "title_text")
        self.assertFalse(env["ok"])
        self.assertEqual(env["status"], "timeout")

    def test_envelope_unreachable(self):
        env = webview_bridge._fixed_envelope("https://x/",
                                             '{"ok":false,"error":"桥调用失败：ProxyError"}', "title_text")
        self.assertEqual(env["status"], "unreachable")

    def test_envelope_challenge(self):
        raw = '{"ok":true,"value":{"title":"Just a moment","text_len":18,"snippet":"checking your browser"}}'
        env = webview_bridge._fixed_envelope("https://x/", raw, "title_text")
        self.assertTrue(env["ok"])
        self.assertEqual(env["status"], "challenge")

    def test_envelope_empty(self):
        raw = '{"ok":true,"value":{"title":"","text_len":0,"snippet":""}}'
        env = webview_bridge._fixed_envelope("https://x/", raw, "title_text")
        self.assertEqual(env["status"], "empty")

    def test_envelope_links_and_images(self):
        links_raw = '{"ok":true,"value":[{"title":"A","url":"https://x/a"}]}'
        env = webview_bridge._fixed_envelope("https://x/", links_raw, "links")
        self.assertEqual(env["status"], "ready")
        self.assertEqual(len(env["links"]), 1)
        img_raw = '{"ok":true,"value":["https://x/1.jpg"]}'
        env = webview_bridge._fixed_envelope("https://x/", img_raw, "images")
        self.assertEqual(env["status"], "ready")
        self.assertEqual(len(env["images"]), 1)

    def test_classify_body_cases(self):
        self.assertEqual(spa_bridge.classify_body("", ""), "empty")
        self.assertEqual(spa_bridge.classify_body("Just a moment", "checking your browser"),
                         "challenge")
        self.assertEqual(spa_bridge.classify_body("MangaFire", "chapter text"), "ready")


class LegacyCompatTest(unittest.TestCase):
    def test_legacy_fetch_guarded_before_bridge(self):
        fake = _FakeBridge()
        webview_bridge._bridge = lambda: fake
        res = webview_bridge.fetch("https://evil.example/", "function(){return 1;}")
        self.assertFalse(res["ok"])
        self.assertFalse(fake.calls)

    def test_legacy_fetch_passes_js_when_allowed(self):
        fake = _FakeBridge()
        webview_bridge._bridge = lambda: fake
        res = webview_bridge.fetch("https://www.mingzw.net/", "function(){return 1;}")
        self.assertTrue(res["ok"])
        self.assertEqual(res["value"], {"pages": ["https://x/a.jpg"]})
        self.assertTrue(any(c[0] == "fetch" for c in fake.calls))

    def test_legacy_eval_current_channel(self):
        fake = _FakeBridge()
        webview_bridge._bridge = lambda: fake
        res = webview_bridge.eval_current("function(){return '';}")
        self.assertTrue(res["ok"])
        self.assertEqual(res["value"], "data:image/webp")
        self.assertTrue(any(c[0] == "evalCurrent" for c in fake.calls))

    def test_available_false_without_java(self):
        # 桌面环境没有 java 模块：available 必须 False，且不抛异常、不产生副作用。
        original = webview_bridge._bridge
        def _missing():
            raise ImportError("no java module on desktop")
        webview_bridge._bridge = _missing
        try:
            self.assertFalse(webview_bridge.available())
        finally:
            webview_bridge._bridge = original

    def test_self_test_and_vpn_status_degrade(self):
        def _missing():
            raise ImportError("no java")
        webview_bridge._bridge = _missing
        self.assertFalse(webview_bridge.self_test()["ok"])
        self.assertFalse(webview_bridge.vpn_status()["active"])


if __name__ == "__main__":
    unittest.main()
