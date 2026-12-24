# -*- coding: utf-8 -*-
"""5.0.0-alpha.15 站点登录安全与健壮性回归测试。

覆盖 alpha.15 本轮修复的显著 BUG：
- 非 http(s) scheme / 回环 / 内网 / 链路本地地址拒绝（SSRF / 导航注入防护）
- Cookie / localStorage 条目数、键值长度、全量体积与会话总数上限
- 损坏 JSON / 空文件 / 非法结构 / 非 UTF-8 字节的恢复
- 原子写（无残留临时文件）、并发保存不丢会话
- 跨重启持久化、状态响应脱敏、多站点隔离、过期会话裁剪、退出幂等
- 前端 login.js：scheme 校验、无桥降级、无动态 innerHTML 注入

不启动服务 / 模拟器；离线执行。
"""
import json
import os
import re
import sys
import tempfile
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import site_login  # noqa: E402

LOGIN_JS = ROOT / "login.js"
LOGIN_HTML = ROOT / "login.html"


class _TmpSession(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="mj-login-a15-"))
        self.orig_file = site_login.FILE
        site_login.FILE = self.tmp / "site-login.json"

    def tearDown(self):
        site_login.FILE = self.orig_file


class UrlValidationTests(_TmpSession):
    def test_rejects_non_http_schemes(self):
        for bad in ("file:///etc/passwd", "javascript:alert(1)",
                    "ftp://demo.example/x", "data:text/html,x", "ws://demo.example/"):
            with self.assertRaises(ValueError, msg=bad):
                site_login.save_session("bad", "Bad", bad, "a=b", {})

    def test_rejects_loopback_private_and_linklocal(self):
        for bad in ("http://127.0.0.1/", "http://127.1.2.3/", "http://localhost/",
                    "http://localhost:8080/", "http://[::1]/", "http://10.0.0.5/",
                    "http://172.16.9.9/", "http://192.168.1.2/",
                    "http://169.254.169.254/", "http://node1.local/",
                    "http://node.internal/"):
            with self.assertRaises(ValueError, msg=bad):
                site_login.save_session("bad", "Bad", bad, "a=b", {})

    def test_rejects_empty_and_hostless_url(self):
        for bad in ("", "   ", "https:///", "https:///path", "not a url"):
            with self.assertRaises(ValueError, msg=bad):
                site_login.save_session("bad", "Bad", bad, "a=b", {})

    def test_accepts_public_http_and_https(self):
        r = site_login.save_session("pub", "Pub", "https://demo.example/login",
                                    "sid=abc", {})
        self.assertTrue(r["ok"])
        r2 = site_login.save_session("pub2", "Pub2", "http://demo.example/",
                                     "sid=def", {})
        self.assertTrue(r2["ok"])

    def test_blocked_host_not_returned_as_cookie_target(self):
        site_login.save_session("pub", "Pub", "https://demo.example/", "sid=abc", {})
        self.assertEqual(site_login.cookies_for("127.0.0.1"), "")
        self.assertEqual(site_login.cookies_for("localhost"), "")
        self.assertEqual(site_login.cookies_for("10.1.2.3"), "")
        self.assertEqual(site_login.cookies_for(""), "")
        self.assertEqual(site_login.cookies_for(None), "")


class CapacityTests(_TmpSession):
    def test_caps_cookie_and_storage_counts(self):
        cookies = {f"c{i}": "v" for i in range(site_login.MAX_COOKIES_PER_SESSION + 10)}
        storage = {f"s{i}": "v" for i in range(site_login.MAX_STORAGE_KEYS + 10)}
        r = site_login.save_session("cap", "Cap", "https://demo.example/",
                                    cookies, storage)
        self.assertEqual(r["cookie_count"], site_login.MAX_COOKIES_PER_SESSION)
        self.assertEqual(r["storage_keys"], site_login.MAX_STORAGE_KEYS)

    def test_truncates_long_key_and_value(self):
        cookies = {"k" * (site_login.MAX_KEY_LEN + 40): "x" * (site_login.MAX_VALUE_LEN + 40)}
        r = site_login.save_session("len", "Len", "https://demo.example/", cookies, {})
        self.assertEqual(r["cookie_count"], 1)
        data = json.loads(site_login.FILE.read_text(encoding="utf-8"))
        stored = data["sessions"]["len"]["cookies"]
        key, value = next(iter(stored.items()))
        self.assertLessEqual(len(key), site_login.MAX_KEY_LEN)
        self.assertLessEqual(len(value), site_login.MAX_VALUE_LEN)

    def test_strips_control_chars_and_cookie_injection(self):
        cookies = {"sid": "ab;cd=ef\ngh", "token": "x\ry"}
        site_login.save_session("ctrl", "Ctrl", "https://demo.example/", cookies, {})
        data = json.loads(site_login.FILE.read_text(encoding="utf-8"))
        stored = data["sessions"]["ctrl"]["cookies"]
        self.assertNotIn(";", stored["sid"])
        self.assertNotIn("=", stored["sid"])
        self.assertNotIn("\n", stored["sid"])
        self.assertNotIn("\r", stored["token"])
        header = site_login.cookie_header("demo.example")
        self.assertNotIn("\n", header)
        self.assertNotIn("\r", header)

    def test_rejects_overall_size_overflow(self):
        # 80 × 4096 ≈ 320 KiB，超过 MAX_TOTAL_BYTES(256 KiB)
        big = {f"c{i}": "y" * 4096 for i in range(80)}
        with self.assertRaises(ValueError):
            site_login.save_session("big", "Big", "https://demo.example/", big, {})

    def test_rejects_too_many_sessions(self):
        orig = site_login.MAX_SESSIONS
        site_login.MAX_SESSIONS = 4
        try:
            for i in range(4):
                site_login.save_session(f"s{i}", f"S{i}", f"https://ex{i}.example/", "a=b", {})
            with self.assertRaises(ValueError):
                site_login.save_session("s4", "S4", "https://ex4.example/", "a=b", {})
        finally:
            site_login.MAX_SESSIONS = orig


class CorruptionRecoveryTests(_TmpSession):
    def _write(self, text):
        site_login.FILE.write_text(text, encoding="utf-8")

    def test_recovers_from_garbage_text(self):
        self._write("{not json !!!")
        self.assertEqual(site_login._load(), {"sessions": {}})
        site_login.save_session("ok", "Ok", "https://demo.example/", "sid=1", {})
        self.assertTrue(site_login.status("ok")["logged_in"])

    def test_recovers_from_empty_file(self):
        self._write("")
        self.assertEqual(site_login._load(), {"sessions": {}})
        site_login.save_session("ok", "Ok", "https://demo.example/", "sid=1", {})

    def test_recovers_from_non_object_json(self):
        self._write("[1, 2, 3]")
        self.assertEqual(site_login._load(), {"sessions": {}})
        self._write('{"sessions": "not-a-dict"}')
        self.assertEqual(site_login._load(), {"sessions": {}})

    def test_recovers_from_non_utf8_bytes(self):
        site_login.FILE.write_bytes(b"\xff\xfe\x00broken\xff\xfe")
        self.assertEqual(site_login._load(), {"sessions": {}})

    def test_drops_broken_session_entries(self):
        self._write(json.dumps({"sessions": {"good": {"cookies": {"a": "b"}},
                                            "bad": "not-a-dict"}}))
        data = site_login._load()
        self.assertIn("good", data["sessions"])
        self.assertNotIn("bad", data["sessions"])


class PersistenceAndConcurrencyTests(_TmpSession):
    def test_atomic_write_leaves_no_temp(self):
        site_login.save_session("t", "T", "https://demo.example/", "sid=1", {})
        leftovers = [p.name for p in self.tmp.iterdir() if p.name.endswith(".tmp")]
        self.assertEqual(leftovers, [])

    def test_concurrent_saves_no_loss(self):
        def worker(i):
            site_login.save_session(f"w{i}", f"W{i}", "https://demo.example/",
                                    f"sid=v{i}", {})
        threads = [threading.Thread(target=worker, args=(i,)) for i in range(16)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        data = json.loads(site_login.FILE.read_text(encoding="utf-8"))
        self.assertEqual(len(data["sessions"]), 16)
        leftovers = [p.name for p in self.tmp.iterdir() if p.name.endswith(".tmp")]
        self.assertEqual(leftovers, [])

    def test_persists_across_restart(self):
        site_login.save_session("persist", "Persist", "https://demo.example/",
                                "sid=keepme", {"k": "v"})
        # 模拟进程重启：模块 FILE 不变，直接从磁盘重新装载
        fresh = site_login._load()
        self.assertIn("persist", fresh["sessions"])
        st = site_login.status("persist")
        self.assertTrue(st["logged_in"])
        self.assertEqual(st["cookie_count"], 1)

    def test_file_mode_0600_on_posix(self):
        site_login.save_session("m", "M", "https://demo.example/", "sid=1", {})
        if os.name != "nt":
            mode = site_login.FILE.stat().st_mode & 0o777
            self.assertEqual(mode, 0o600)


class DesensitizationTests(_TmpSession):
    def test_status_list_probe_hide_values(self):
        site_login.save_session("redact", "Redact", "https://demo.example/",
                                "sid=abc123; token=topsecret", {"secret_key": "v"})
        st = site_login.status("redact")
        listed = site_login.list_sources([("redact", "Redact", "https://demo.example/", "manga")])
        blob = json.dumps({"st": st, "listed": listed}, ensure_ascii=False)
        self.assertNotIn("abc123", blob)
        self.assertNotIn("topsecret", blob)
        self.assertNotIn("secret_key", blob)
        self.assertNotIn("password", blob.lower())

    def test_no_password_field_stored(self):
        site_login.save_session("pw", "Pw", "https://demo.example/", "sid=1", {})
        data = json.loads(site_login.FILE.read_text(encoding="utf-8"))
        sess = data["sessions"]["pw"]
        for forbidden in ("password", "passwd", "pwd", "secret"):
            self.assertNotIn(forbidden, json.dumps(sess).lower())


class IsolationExpiryLogoutTests(_TmpSession):
    def test_multi_site_isolation(self):
        site_login.save_session("a", "A", "https://a.example/", "sid=aaa", {})
        site_login.save_session("b", "B", "https://b.example/", "sid=bbb", {})
        self.assertEqual(site_login.cookies_for("a.example"), "sid=aaa")
        self.assertEqual(site_login.cookies_for("b.example"), "sid=bbb")
        self.assertEqual(site_login.cookies_for("c.example"), "")

    def test_expired_session_not_used(self):
        site_login.save_session("old", "Old", "https://demo.example/", "sid=gone", {})
        data = site_login._load()
        data["sessions"]["old"]["updated_at_epoch"] = (
            site_login.time.time() - site_login.SESSION_TTL - 10)
        site_login._save(data)
        st = site_login.status("old")
        self.assertTrue(st["expired"])
        self.assertFalse(st["logged_in"])
        self.assertEqual(site_login.cookies_for("demo.example"), "")

    def test_legacy_session_without_epoch_not_expired(self):
        data = {"sessions": {"legacy": {"cookies": {"sid": "x"},
                                        "local_storage": {}, "home": "https://demo.example/"}}}
        site_login._save(data)
        st = site_login.status("legacy")
        self.assertFalse(st["expired"])
        self.assertTrue(st["logged_in"])

    def test_clear_expired(self):
        site_login.save_session("fresh", "Fresh", "https://demo.example/", "sid=1", {})
        site_login.save_session("old", "Old", "https://old.example/", "sid=2", {})
        data = site_login._load()
        data["sessions"]["old"]["updated_at_epoch"] = site_login.time.time() - site_login.SESSION_TTL - 10
        site_login._save(data)
        removed = site_login.clear_expired()
        self.assertEqual(removed["removed"], 1)
        self.assertTrue(site_login.status("fresh")["logged_in"])
        self.assertFalse(site_login.status("old")["logged_in"])

    def test_logout_is_idempotent(self):
        site_login.save_session("out", "Out", "https://demo.example/", "sid=1", {})
        first = site_login.clear_session("out")
        self.assertTrue(first["cleared"])
        second = site_login.clear_session("out")
        self.assertTrue(second["ok"])
        self.assertFalse(second["cleared"])
        self.assertFalse(site_login.status("out")["logged_in"])


class ProbeGuardTests(_TmpSession):
    def _seed_raw(self, home):
        site_login._save({"sessions": {"x": {"cookies": {"sid": "1"},
                                            "local_storage": {}, "home": home}}})

    def test_probe_refuses_blocked_url_without_network(self):
        self._seed_raw("http://127.0.0.1:8080/")
        result = site_login.probe("x")
        self.assertFalse(result["ok"])
        self.assertIn("地址无效", result["error"])
        self.assertFalse(result["probe"]["reachable"])

    def test_probe_refuses_non_http_without_network(self):
        self._seed_raw("file:///etc/passwd")
        result = site_login.probe("x")
        self.assertFalse(result["ok"])
        self.assertIn("地址无效", result["error"])

    def test_probe_missing_session(self):
        result = site_login.probe("nope")
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "无会话")


class FrontendJsTests(unittest.TestCase):
    def setUp(self):
        self.js = LOGIN_JS.read_text(encoding="utf-8")
        self.html = LOGIN_HTML.read_text(encoding="utf-8")

    def test_safe_url_helper_present(self):
        self.assertIn("safeHttpUrl", self.js)
        self.assertIn("https?:", self.js)
        self.assertIn("http", self.js)

    def test_home_link_uses_safe_url(self):
        self.assertIn("const homeUrl = safeHttpUrl(site.home)", self.js)
        self.assertIn("home.href = homeUrl ||", self.js)

    def test_no_dynamic_inner_html(self):
        # 唯一允许的 innerHTML 赋值应为清空（""），不得拼接站点数据
        for m in re.finditer(r"\.innerHTML\s*=\s*([^\n;]+)", self.js):
            self.assertEqual(m.group(1).strip(), '""')

    def test_bridge_capability_degrades(self):
        self.assertIn("typeof window.MjLogin", self.js)
        self.assertIn("typeof window.MjLogin.openLogin", self.js)
        self.assertIn("typeof BRIDGE.logout", self.js)
        self.assertIn("bridgeNote.hidden = false", self.js)

    def test_no_javascript_scheme_in_html(self):
        self.assertNotIn("javascript:", self.html)
        self.assertIn("login.js", self.html)

    def test_text_content_used_for_messages(self):
        self.assertIn("impState.textContent", self.js)
        self.assertIn("summary.textContent", self.js)


if __name__ == "__main__":
    unittest.main(verbosity=2)
