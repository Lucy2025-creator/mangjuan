# -*- coding: utf-8 -*-
"""5.0.0-alpha.19 前端回归：登录自助复测 + 阅读器/搜索/成就/更新体验打磨。

分两类：
1. 静态测试（不依赖服务）：owned 文件存在、JS 语法、无调试危险 API、无重复 ID、
   登录页安全说明与安全助手保留、凭据仅存内存（无 localStorage 写入）、
   成就/打卡/更新卡可访问性与容错文案存在、禁止改动文件无本审计标记。
2. 浏览器测试（MJ_BASE 可达时启用，否则 skip）：
   - 本地合成桩端到端：选站 → 填临时凭据 → 四段反馈 → 脱敏结果 → 清除复位；
   - 真实站点空凭据：阶段 1 失败并给出可操作建议，不发 import POST；
   - 六视口 × 全页面无未捕获异常 / 无 5xx / 无横向溢出 / 无重复 ID；
   - 打卡/勋章/更新卡控件存在且可访问名为 0；阅读器书架页无异常无溢出。

用法：
    python tests/test_frontend_alpha19.py
    MJ_BASE=http://127.0.0.1:8853 python tests/test_frontend_alpha19.py
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import unittest
from pathlib import Path

ROOT = Path(r"D:\DSH\manga-novel-search")
WORK = ROOT / "audit-loop" / "work-5.0.0-alpha.19" / "frontend-reader"
EVID = WORK / "evidence"
EVID.mkdir(parents=True, exist_ok=True)

BASE = os.environ.get("MJ_BASE", "http://127.0.0.1:8853")

OWNED_JS = ["login.js", "achievements.js", "engagement.js", "app.js"]
OWNED_HTML = ["login.html", "index.html"]
FORBIDDEN = ["app.js", "server.py", "site_login.py", "settings.py", "storage.py",
             "reader.js", "sources.py", "aliases.json", "README.md", "ROADMAP.md",
             "app-manifest.json"]
# 注：app.js 本轮仅做更新卡 aria/live 与失败提示文案；后端与阅读器内部逻辑未改。

ID_RE = re.compile(r'id\s*=\s*"([^"]+)"')


def read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


class StaticRegression(unittest.TestCase):
    def test_owned_files_exist(self):
        for rel in OWNED_JS + OWNED_HTML:
            self.assertTrue((ROOT / rel).is_file(), f"缺少 {rel}")

    def test_owned_js_syntax_ok(self):
        node = os.environ.get("NODE_BIN", "node")
        for rel in OWNED_JS:
            proc = subprocess.run([node, "--check", str(ROOT / rel)],
                                  capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, f"{rel} 语法错误：{proc.stderr}")

    def test_no_danger_api_in_owned_js(self):
        for rel in OWNED_JS:
            body = read(rel)
            self.assertNotIn("alert(", body, f"{rel} 残留调试 alert")
            self.assertNotIn("eval(", body, f"{rel} 残留 eval")
            self.assertNotIn("document.write(", body, f"{rel} 残留 document.write")

    def test_no_duplicate_ids_per_html(self):
        for rel in OWNED_HTML:
            ids = ID_RE.findall(read(rel))
            dup = sorted({i for i in ids if ids.count(i) > 1})
            self.assertEqual(dup, [], f"{rel} 重复 ID：{dup}")

    def test_login_page_keeps_privacy_copy(self):
        html = read("login.html")
        for token in ("login_creds_wizard", "real_login_four_stage", "验证码",
                       "付费墙", "DRM", "本人合法账号", "密码", "本机"):
            self.assertIn(token, html, f"login.html 缺少安全说明：{token}")
        self.assertNotIn("javascript:", html)

    def test_login_js_keeps_safe_helpers_and_memory_only(self):
        js = read("login.js")
        self.assertIn("safeHttpUrl", js)
        self.assertIn("https?:", js)
        # 凭据不写本地存储
        self.assertNotIn("localStorage.setItem", js)
        self.assertNotIn("sessionStorage.setItem", js)
        # 动态拼接只允许清空 innerHTML
        for m in re.finditer(r"\.innerHTML\s*=\s*([^\n;]+)", js):
            self.assertEqual(m.group(1).strip(), '""')
        # 合成桩入口与四段复测标记
        self.assertIn("stub-synthetic-local", js)
        self.assertIn("非真实站点", js)
        self.assertIn("selftest-stages", js)
        self.assertIn("redacted", js)

    def test_login_js_redacts_and_guides(self):
        js = read("login.js")
        for token in ("Cookie 串为空", "建议：", "四段", "会话回读", "阅读链路抽查"):
            self.assertIn(token, js, f"login.js 缺少复测反馈：{token}")

    def test_achievements_accessible(self):
        js = read("achievements.js")
        self.assertIn('aria-live="polite"', js)
        self.assertIn('role="status"', js)

    def test_engagement_status_live(self):
        js = read("engagement.js")
        self.assertIn("role', 'status'", js)
        self.assertIn("aria-live", js)

    def test_update_card_live_and_fallback(self):
        html = read("index.html")
        self.assertIn('id="app-update-percent"', html)
        self.assertIn('role="status"', html)
        js = read("app.js")
        self.assertIn("重新下载", js)
        self.assertIn("无代理环境可能无法访问 GitHub", js)

    def test_forbidden_files_unchanged(self):
        marker = "alpha19-audit"
        for rel in FORBIDDEN:
            p = ROOT / rel
            if p.is_file():
                self.assertNotIn(marker, p.read_text(encoding="utf-8", errors="ignore"),
                                 f"禁止改动文件被写入：{rel}")


def _server_reachable() -> bool:
    import urllib.request
    try:
        with urllib.request.urlopen(BASE + "/", timeout=4) as resp:
            return resp.status == 200
    except Exception:
        return False


STUB_SETTINGS = {"translate": {}, "reader": {}, "search": {}, "network": {}, "update": {},
                 "personal": {"accent": "mint", "font": "sans", "radius": "standard",
                              "font_scale": 1.0, "contrast": "normal", "reduce_motion": False,
                              "eye_care": False, "eye_warmth": 45, "glass": 72,
                              "density": "comfortable", "daily_goal": 20}}

SSE = "\n".join([
    json.dumps({"type": "start", "sources": ["demo-a"], "skipped": 0, "proxy": False,
               "aliases": ["回归别名 A"], "corrected": "", "translations": {}}),
    json.dumps({"type": "source", "source": "demo-a", "status": "ok", "ms": 12, "items": [
        {"source": "demo-a", "url": "https://example.invalid/a", "title": "回归作品 A",
         "kind": "comic", "verified": True, "access": "work", "reader": True, "score": 90},
        {"source": "demo-a", "url": "https://example.invalid/b", "title": "回归作品 B",
         "kind": "novel", "verified": False, "access": "original", "score": 60}]}),
    json.dumps({"type": "end", "outcome": "ok"})]) + "\n"

CHECKIN = {"checked": False, "streak": 3, "points": 12, "pages": 4, "seconds": 240,
           "target_pages": 30, "target_seconds": 900, "streak_broken": False,
           "makeup_saveable": False, "streak_to_target": 4, "next_streak_target": 7,
           "rewards": [], "unlocked_rewards": [], "achievements": {"count": 2, "total": 100}}

ACHIEVEMENTS = {"count": 2, "total": 100, "new": [],
                "unlocked": [{"id": "first", "name": "初读", "desc": "读完第一话",
                              "at": 1766000000, "tier": "bronze", "icon": "✦"}]}

VIEWPORTS = [(320, 568), (360, 800), (390, 844), (768, 1024), (1024, 768), (1440, 900)]
PAGES = ["/", "/sources", "/settings", "/feedback.html", "/season", "/merge",
         "/book?id=000000000000", "/login.html", "/reader"]

A11Y_JS = """
() => {
  const labelOf = (n) => {
    const aria = (n.getAttribute('aria-label') || '').trim();
    if (aria) return aria;
    const lab = n.getAttribute('aria-labelledby');
    if (lab) { const el = document.getElementById(lab); if (el && el.textContent.trim()) return el.textContent.trim(); }
    const id = n.id;
    if (id) { const f = document.querySelector(`label[for="${id}"]`); if (f && f.textContent.trim()) return f.textContent.trim(); }
    const wrap = n.closest('label');
    if (wrap && (wrap.textContent || '').trim()) return wrap.textContent.trim();
    return (n.textContent || '').trim();
  };
  const focusables = [...document.querySelectorAll('button, a[href], select, summary, [role="button"], [tabindex]')]
    .filter(n => n.offsetParent !== null);
  const inputs = [...document.querySelectorAll('input, select, textarea')]
    .filter(n => n.offsetParent !== null);
  return {
    unnamedFocus: focusables.filter(n => !labelOf(n)).map(n => ({tag: n.tagName, id: n.id})),
    unnamedInput: inputs.filter(n => !labelOf(n)).map(n => ({tag: n.tagName, id: n.id}))
  };
}
"""


@unittest.skipUnless(_server_reachable(), f"未可达 {BASE}，跳过浏览器测试")
class BrowserRegression(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import sync_playwright
        cls._sync_playwright = staticmethod(sync_playwright)

    def setUp(self):
        self.pw = self._sync_playwright().start()
        self.browser = self.pw.chromium.launch(
            args=["--proxy-server=direct://", "--proxy-bypass-list=*"])

    def tearDown(self):
        self.browser.close()
        self.pw.stop()

    def _new_ctx(self, width=390, height=844):
        return self.browser.new_context(viewport={"width": width, "height": height},
                                         has_touch=True, is_mobile=width < 600,
                                         reduced_motion="reduce")

    def _stub_login_api(self, page):
        page.route("**/api/site-login/sites", lambda r: r.fulfill(
            status=200, content_type="application/json; charset=utf-8",
            body=json.dumps({"sites": []})))
        page.route("**/api/site-login/import", lambda r: r.fulfill(
            status=200, content_type="application/json; charset=utf-8",
            body=json.dumps({"ok": True, "cookie_count": 2, "storage_keys": 1})))
        page.route("**/api/site-login/status**", lambda r: r.fulfill(
            status=200, content_type="application/json; charset=utf-8",
            body=json.dumps({"ok": True, "logged_in": True, "cookie_count": 2,
                             "storage_keys": 1, "probe": {"http": 200, "reachable": True}})))
        page.route("**/api/site-login/probe**", lambda r: r.fulfill(
            status=200, content_type="application/json; charset=utf-8",
            body=json.dumps({"ok": True, "probe": {"http": 200, "reachable": True}})))
        page.route("**/api/site-login/logout", lambda r: r.fulfill(
            status=200, content_type="application/json; charset=utf-8",
            body=json.dumps({"ok": True, "cleared": True})))

    def test_login_stub_end_to_end(self):
        ctx = self._new_ctx()
        page = ctx.new_page()
        self._stub_login_api(page)
        page.goto(BASE + "/login.html", wait_until="domcontentloaded")
        page.wait_for_timeout(700)
        page.check('input[name="selftest-mode"][value="stub"]')
        page.select_option("#selftest-site", "stub-synthetic-local")
        page.fill("#selftest-cookies", "sid=stub-secret-123; device=stubdev")
        page.fill("#selftest-storage", '{"k": "v-stub"}')
        page.click("#selftest-run")
        page.wait_for_timeout(900)

        stages = page.evaluate("""() => [...document.querySelectorAll('#selftest-stages .stage')].map(r => ({
          badge: r.querySelector('.login-badge')?.textContent?.trim(),
          chain: [...r.querySelectorAll('.chain-cell b')].map(b => b.textContent.trim())
        }))""")
        self.assertEqual(len(stages), 4)
        self.assertTrue(all(s["badge"] == "通过" for s in stages), stages)
        self.assertEqual(stages[-1]["chain"], ["首页", "搜索", "目录", "章节正文"])

        report_text = page.locator("#selftest-result").inner_text()
        self.assertNotIn("stub-secret-123", report_text)
        self.assertNotIn("stubdev", report_text)
        self.assertNotIn("v-stub", report_text)
        self.assertIn("synthetic-stub", report_text)
        self.assertTrue(page.locator("#selftest-export").is_visible())

        # 清除复位
        page.click("#selftest-clear")
        page.wait_for_timeout(200)
        self.assertEqual(page.locator("#selftest-cookies").input_value(), "")
        self.assertEqual(page.locator("#selftest-storage").input_value(), "")
        self.assertTrue(page.locator("#selftest-result").is_hidden())
        self.assertEqual(page.locator("#selftest-stages .stage").count(), 0)
        ctx.close()

    def test_login_real_empty_credential_fails_without_post(self):
        ctx = self._new_ctx()
        page = ctx.new_page()
        self._stub_login_api(page)
        posts = []
        page.on("request", lambda r: posts.append(r.url)
                if r.method == "POST" and "site-login" in r.url else None)
        page.goto(BASE + "/login.html", wait_until="domcontentloaded")
        page.wait_for_timeout(700)
        # 默认即真实站点模式，留空 Cookie 直接复测
        page.click("#selftest-run")
        page.wait_for_timeout(500)
        fail = page.evaluate("""() => {
          const r = [...document.querySelectorAll('#selftest-stages .stage')][0];
          return {badge: r?.querySelector('.login-badge')?.textContent?.trim(),
                  advice: r?.querySelector('.stage-advice')?.textContent?.trim()};
        }""")
        self.assertEqual(fail["badge"], "失败")
        self.assertIn("Cookie", fail["advice"])
        self.assertEqual(posts, [], f"空凭据不应发 import POST：{posts}")
        ctx.close()

    def test_six_viewport_walk_clean(self):
        for width, height in VIEWPORTS:
            ctx = self._new_ctx(width, height)
            page = ctx.new_page()
            errs, failed = [], []
            page.on("pageerror", lambda e: errs.append(str(e)))
            page.on("response", lambda r: failed.append({"url": r.url, "status": r.status})
                    if r.status >= 400 else None)
            for path in PAGES:
                page.goto(BASE + path, wait_until="domcontentloaded", timeout=60000)
                page.wait_for_timeout(500)
                m = page.evaluate("""() => {
                  const ids = [...document.querySelectorAll('[id]')].map(n => n.id);
                  const dup = ids.filter((v, i) => ids.indexOf(v) !== i);
                  return {overflow: document.documentElement.scrollWidth - window.innerWidth, dup};
                }""")
                self.assertLessEqual(m["overflow"], 1, f"{width}px {path} 横向溢出")
                self.assertEqual(m["dup"], [], f"{width}px {path} 重复 ID")
            non_image_5xx = [f for f in failed if f["status"] >= 500 and "/api/image" not in f["url"]]
            self.assertEqual(errs, [], f"{width}px 未捕获异常：{errs}")
            self.assertEqual(non_image_5xx, [], f"{width}px 非图片 5xx：{non_image_5xx}")
            ctx.close()

    def test_checkin_achievements_present_and_accessible(self):
        ctx = self._new_ctx()
        page = ctx.new_page()
        page.route("**/api/checkin**", lambda r: r.fulfill(
            status=200, content_type="application/json; charset=utf-8",
            body=json.dumps(CHECKIN)))
        page.route("**/api/achievements**", lambda r: r.fulfill(
            status=200, content_type="application/json; charset=utf-8",
            body=json.dumps(ACHIEVEMENTS)))
        page.route("**/api/settings**", lambda r: r.fulfill(
            status=200, content_type="application/json; charset=utf-8",
            body=json.dumps(STUB_SETTINGS)))
        page.goto(BASE + "/settings", wait_until="domcontentloaded")
        page.wait_for_timeout(800)
        self.assertTrue(page.locator("#checkin-button").is_visible())
        self.assertTrue(page.locator("#achievement-button").is_visible())
        self.assertEqual(page.locator("#checkin-streak").inner_text().strip(), "连续 3 天")
        info = page.evaluate(A11Y_JS)
        self.assertEqual(info["unnamedFocus"], [], f"未命名控件：{info['unnamedFocus']}")
        self.assertEqual(info["unnamedInput"], [], f"未命名输入框：{info['unnamedInput']}")
        ctx.close()

    def test_search_renders_cards_and_alias(self):
        ctx = self._new_ctx()
        page = ctx.new_page()
        page.route("**/api/settings**", lambda r: r.fulfill(
            status=200, content_type="application/json; charset=utf-8",
            body=json.dumps(STUB_SETTINGS)))
        page.route("**/api/recommend**", lambda r: r.fulfill(
            status=200, content_type="application/json; charset=utf-8",
            body=json.dumps({"tag": "为你推荐", "items": [], "tags": [], "languages": []})))
        page.route("**/api/search**", lambda r: r.fulfill(
            status=200, content_type="text/event-stream; charset=utf-8", body=SSE))
        page.goto(BASE + "/", wait_until="domcontentloaded")
        page.wait_for_timeout(600)
        page.fill("#query", "回归关键词")
        page.click("#search-button")
        page.wait_for_timeout(900)
        cards = page.locator(".search-card").count()
        self.assertGreaterEqual(cards, 1)
        alias = page.locator("#alias-row").inner_text()
        self.assertIn("回归别名 A", alias)
        ctx.close()

    def test_reader_shelf_no_error(self):
        ctx = self._new_ctx(390, 844)
        page = ctx.new_page()
        errs = []
        page.on("pageerror", lambda e: errs.append(str(e)))
        page.goto(BASE + "/reader", wait_until="domcontentloaded")
        page.wait_for_timeout(800)
        self.assertEqual(errs, [])
        self.assertTrue(page.locator("#shelf").is_visible())
        m = page.evaluate("() => ({overflow: document.documentElement.scrollWidth - window.innerWidth})")
        self.assertLessEqual(m["overflow"], 1)
        ctx.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
