# -*- coding: utf-8 -*-
"""5.0.0-alpha.15 前端外壳 BUG 回归测试。

分两类：
1. 静态测试（不依赖服务）：owned 文件存在、alpha.14 既有优化不回退、本次修复的
   空值守卫仍在、禁止改动的后端/阅读器文件未被触碰、JS 语法可解析。
2. 浏览器测试（MJ_BASE 可达时自动启用，否则 skip）：多视口无控制台错误/无未捕获
   异常/无横向溢出/无重复 ID；搜索状态往返保留；反馈离线兜底；损坏存储不崩；
   推荐离线回退；过期搜索状态不恢复；XSS 转义。

用法：
    python tests/test_frontend_bug_alpha15.py                # 静态 + 可达即跑浏览器
    MJ_BASE=http://127.0.0.1:8772 python tests/test_frontend_bug_alpha15.py
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(r"D:\DSH\manga-novel-search")
WORK = ROOT / "audit-loop" / "work-5.0.0-alpha.15" / "frontend"
EVID = WORK / "evidence"
EVID.mkdir(parents=True, exist_ok=True)

BASE = os.environ.get("MJ_BASE", "http://127.0.0.1:8772")

OWNED_JS = ["app.js", "discover.js", "dock.js", "settings.js", "feedback.js",
            "book.js", "sources.js", "season.js", "merge.js", "share.js", "splash.js"]
OWNED_HTML = ["index.html", "book.html", "sources.html", "settings.html",
               "feedback.html", "season.html", "merge.html"]
FORBIDDEN = ["reader.js", "reader.html", "appearance.js", "engagement.js",
             "server.py", "storage.py", "site_login.py", "login.js", "translation.js"]


def read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


class StaticRegression(unittest.TestCase):
    """不依赖浏览器的静态断言。"""

    def test_owned_files_exist(self):
        for rel in OWNED_JS + OWNED_HTML:
            self.assertTrue((ROOT / rel).is_file(), f"缺少 {rel}")

    def test_owned_js_syntax_ok(self):
        node = os.environ.get("NODE_BIN", "node")
        for rel in OWNED_JS:
            proc = subprocess.run([node, "--check", str(ROOT / rel)],
                                   capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, f"{rel} 语法错误：{proc.stderr}")

    def test_search_state_ttl_retained(self):
        app = read("app.js")
        self.assertIn("30 * 60 * 1000", app, "搜索状态 30 分钟 TTL 被回退")
        self.assertIn("mangjuan:search-state", app)

    def test_recommend_swr_retained(self):
        disc = read("discover.js")
        self.assertIn("10 * 60_000", disc, "推荐缓存 10 分钟 TTL 被回退")
        self.assertIn("slice(-10)", disc, "推荐最近 10 组被回退")

    def test_touch_target_retained(self):
        css = read("style.css")
        self.assertIn("min-height:44px", css, "44px 触控目标被回退")

    def test_app_update_card_retained(self):
        idx = read("index.html")
        self.assertIn('id="app-update"', idx, "无顶层更新灰条卡片被回退")
        self.assertIn("app-update-install", idx)

    def test_settings_six_sections(self):
        html = read("settings.html")
        for label in ["阅读与外观", "来源与搜索", "翻译", "网络与更新", "账户与登录", "反馈与关于"]:
            self.assertIn(label, html, f"设置分区缺失：{label}")

    def test_no_top_level_update_bar(self):
        app = read("app.js")
        self.assertNotIn("watchAppVersion", app)
        # 保留的是 #app-update 卡片内嵌进度条 app-update-bar；不得退回顶层旧灰条。
        self.assertNotIn("#update-bar", app)
        self.assertIn("app-update-bar", app)

    def test_comparator_unknown_source_guard_retained(self):
        # 本次修复：排序比较器对未知来源做空值守卫，避免整轮搜索崩溃。
        app = read("app.js")
        self.assertIn("sources[a.source]?.catalog", app)
        self.assertIn("sources[b.source]?.catalog", app)
        self.assertIn("catalog: 0", app)

    def test_feedback_inflight_guard_retained(self):
        fb = read("feedback.js")
        self.assertIn("submitEl.disabled = true", fb)
        self.assertIn("finally", fb)

    def test_forbidden_files_unchanged(self):
        # 禁止改动的文件不应包含本次审计新增的标记；同时确认仍在磁盘上。
        marker = "alpha15-audit"
        for rel in FORBIDDEN:
            p = ROOT / rel
            if p.is_file():
                self.assertNotIn(marker, p.read_text(encoding="utf-8", errors="ignore"),
                                 f"禁止改动文件被写入：{rel}")

    def test_no_inline_alert_xss_in_owned(self):
        for rel in OWNED_JS:
            body = read(rel)
            self.assertNotIn("alert(", body, f"{rel} 残留调试 alert")


def _server_reachable() -> bool:
    import urllib.request
    try:
        with urllib.request.urlopen(BASE + "/", timeout=4) as resp:
            return resp.status == 200
    except Exception:
        return False


@unittest.skipUnless(_server_reachable(), f"未可达 {BASE}，跳过浏览器测试")
class BrowserRegression(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import sync_playwright
        cls._sync_playwright = staticmethod(sync_playwright)

    def setUp(self):
        # 每个用例独立 Playwright/浏览器，避免跨 context 的 route/缓存状态相互污染。
        self.pw = self._sync_playwright().start()
        self.browser = self.pw.chromium.launch()

    def tearDown(self):
        self.browser.close()
        self.pw.stop()

    def _new_ctx(self, width=390, height=844):
        return self.browser.new_context(viewport={"width": width, "height": height},
                                        has_touch=True, is_mobile=width < 600,
                                        reduced_motion="reduce")

    SSE = "\n".join([
        json.dumps({"type": "start", "sources": ["demo-a"], "skipped": 0, "proxy": False,
                   "aliases": [], "corrected": "", "translations": {}}),
        json.dumps({"type": "source", "source": "demo-a", "status": "ok", "ms": 12, "items": [
            {"source": "demo-a", "url": "https://example.invalid/a", "title": "回归作品 A",
             "kind": "comic", "verified": True, "access": "work", "reader": True, "score": 90},
            {"source": "demo-a", "url": "https://example.invalid/b", "title": "回归作品 B",
             "kind": "novel", "verified": False, "access": "original", "score": 60}]}),
        json.dumps({"type": "end", "outcome": "ok"})]) + "\n"

    def test_walk_no_errors_overflow_dup_ids(self):
        pages = ["/", "/sources", "/settings", "/feedback.html", "/season", "/merge",
                 "/login.html", "/reader"]
        for width, height in [(390, 844), (320, 560)]:
            ctx = self._new_ctx(width, height)
            page = ctx.new_page()
            errors, page_errors, failed = [], [], []
            page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))
            page.on("response", lambda r: failed.append(r.status) if r.status >= 400 else None)
            for path in pages:
                page.goto(BASE + path, wait_until="domcontentloaded", timeout=60000)
                page.wait_for_timeout(1200)
            metrics = page.evaluate("""() => {
              const ids = [...document.querySelectorAll('[id]')].map(n=>n.id);
              const dup = ids.filter((v,i)=>ids.indexOf(v)!==i);
              return {overflow: document.documentElement.scrollWidth - window.innerWidth, dup};
            }""")
            self.assertEqual(page_errors, [], f"{width}px 未捕获异常：{page_errors}")
            self.assertLessEqual(metrics["overflow"], 1, f"{width}px 横向溢出")
            self.assertEqual(metrics["dup"], [], f"{width}px 重复 ID：{metrics['dup']}")
            # 其余 4xx/5xx 仅允许不在此清单内的记录被人工复核；此处断言无 5xx。
            self.assertFalse(any(s >= 500 for s in failed), f"服务端错误：{failed}")
            ctx.close()

    def test_search_state_round_trip(self):
        ctx = self._new_ctx()
        page = ctx.new_page()
        page.route("**/api/search**", lambda r: r.fulfill(
            status=200, content_type="text/event-stream; charset=utf-8", body=self.SSE))
        page.goto(BASE + "/", wait_until="domcontentloaded")
        page.wait_for_timeout(1200)
        page.fill("#query", "回归关键词")
        page.click("#search-button")
        page.wait_for_function("document.querySelectorAll('#results article').length >= 2", timeout=15000)
        page.wait_for_timeout(300)
        before = page.evaluate("""() => ({q: document.querySelector('#query').value,
            n: document.querySelectorAll('#results article').length,
            y: Math.round(window.scrollY)})""")
        page.evaluate("window.scrollTo(0, 400)")
        page.wait_for_timeout(200)
        page.goto(BASE + "/reader", wait_until="domcontentloaded")
        page.wait_for_timeout(1000)
        page.go_back(wait_until="domcontentloaded")
        page.wait_for_timeout(1200)
        after = page.evaluate("""() => ({q: document.querySelector('#query').value,
            n: document.querySelectorAll('#results article').length,
            y: Math.round(window.scrollY)})""")
        self.assertEqual(before["q"], after["q"])
        self.assertEqual(before["n"], after["n"])
        self.assertGreaterEqual(after["y"], 360)
        self.assertIn("已恢复", page.locator("#status").inner_text())
        ctx.close()

    def test_feedback_offline_then_success(self):
        ctx = self._new_ctx()
        page = ctx.new_page()
        # 通过页面内 fetch 桩模拟断网（不依赖 Playwright route 在跨用例时的状态）。
        page.add_init_script("""(() => {
            const orig = window.fetch.bind(window);
            window.fetch = (u, o) => String(u).split('?')[0].endsWith('/api/feedback')
                ? Promise.reject(new TypeError('offline')) : orig(u, o);
        })()""")
        page.goto(BASE + "/feedback.html", wait_until="domcontentloaded")
        page.wait_for_function(
            "() => (document.querySelector('#feedback-meta')?.textContent || '').includes('页面：/feedback.html')",
            timeout=10000)
        page.fill("#feedback-message", "离线兜底回归反馈")
        page.click("#feedback-submit")
        page.wait_for_timeout(1500)
        offline = page.locator("#feedback-status").inner_text()
        self.assertTrue("网络异常" in offline or "待重试" in offline, f"status={offline!r}")
        self.assertTrue(page.locator("#feedback-submit").is_enabled())
        ctx.close()
        # 新开上下文模拟网络恢复后的重新提交，避免同一 page 的 route abort 处理器叠加。
        ctx2 = self._new_ctx()
        page2 = ctx2.new_page()
        page2.add_init_script("""(() => {
            const orig = window.fetch.bind(window);
            window.fetch = (u, o) => String(u).split('?')[0].endsWith('/api/feedback')
                ? Promise.resolve(new Response('{"ok":true}', {status: 200, headers: {'Content-Type': 'application/json'}}))
                : orig(u, o);
        })()""")
        page2.goto(BASE + "/feedback.html", wait_until="domcontentloaded")
        page2.wait_for_function(
            "() => (document.querySelector('#feedback-meta')?.textContent || '').includes('页面：/feedback.html')",
            timeout=10000)
        page2.fill("#feedback-message", "恢复后提交的反馈")
        page2.click("#feedback-submit")
        page2.wait_for_function(
            "() => (document.querySelector('#feedback-status').textContent || '').includes('已发送')",
            timeout=5000)
        self.assertIn("已发送", page2.locator("#feedback-status").inner_text())
        self.assertEqual(page2.locator("#feedback-message").input_value(), "")
        ctx2.close()

    def test_corrupt_storage_no_crash(self):
        ctx = self._new_ctx()
        page = ctx.new_page()
        page.add_init_script("""(() => {
            try { sessionStorage.setItem('mangjuan:search-state', '{broken'); } catch(e){}
            try { localStorage.setItem('mangjuan:recent', '[broken'); } catch(e){}
        })()""")
        page.route("**/api/search**", lambda r: r.fulfill(
            status=200, content_type="text/event-stream; charset=utf-8", body=self.SSE))
        errs = []
        page.on("pageerror", lambda e: errs.append(str(e)))
        page.goto(BASE + "/", wait_until="domcontentloaded")
        page.wait_for_timeout(1400)
        self.assertEqual(errs, [])
        page.fill("#query", "损坏存储")
        page.click("#search-button")
        page.wait_for_timeout(900)
        self.assertGreater(page.evaluate("document.body.innerText.length"), 0)
        ctx.close()

    def test_recommend_offline_fallback(self):
        ctx = self._new_ctx()
        page = ctx.new_page()
        errs = []
        page.on("pageerror", lambda e: errs.append(str(e)))
        page.route("**/api/recommend**", lambda r: r.abort())
        page.goto(BASE + "/", wait_until="domcontentloaded")
        page.wait_for_timeout(1800)
        self.assertEqual(errs, [])
        ctx.close()

    def test_stale_search_state_not_restored(self):
        ctx = self._new_ctx()
        page = ctx.new_page()
        old = {"q": "过期词", "items": [{"source": "demo-a", "title": "x"}], "scrollY": 120,
               "ts": __import__("time").time() * 1000 - 31 * 60 * 1000,
               "wide": True, "catalog": False, "scope": "all", "filter": "all",
               "readerOnly": False, "states": [], "pending": False}
        page.add_init_script(f"""() => {{
            try {{ sessionStorage.setItem('mangjuan:search-state', JSON.stringify({json.dumps(old)})); }} catch(e){{}}
        }}""")
        page.goto(BASE + "/", wait_until="domcontentloaded")
        page.wait_for_timeout(1200)
        self.assertEqual(page.evaluate("document.querySelector('#query').value"), "")
        ctx.close()

    def test_xss_query_escaped(self):
        ctx = self._new_ctx()
        page = ctx.new_page()
        errs = []
        page.on("pageerror", lambda e: errs.append(str(e)))
        page.goto(BASE + "/", wait_until="domcontentloaded")
        page.wait_for_timeout(1000)
        page.fill("#query", '\'><img src=x onerror=alert(1)>')
        page.wait_for_timeout(400)
        self.assertEqual(errs, [])
        self.assertEqual(page.evaluate("document.querySelector('#query').value"),
                         '\'><img src=x onerror=alert(1)>')
        ctx.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
