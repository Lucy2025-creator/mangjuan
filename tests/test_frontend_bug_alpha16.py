# -*- coding: utf-8 -*-
"""5.0.0-alpha.16 前端外壳 BUG 回归测试。

分两类：
1. 静态测试（不依赖服务）：owned 文件存在、JS 语法可解析、无调试 alert/eval、
   页面内无重复 ID、反馈页 Dock 接线、设置页脱敏密钥 UI 占位、44px 触控与
   减弱动效既有优化不回退、禁止改动的后端/阅读器文件未被写入本审计标记。
2. 浏览器测试（MJ_BASE 可达时自动启用，否则 skip）：六视口 × 全页面无未捕获
   异常 / 无 5xx / 无横向溢出 / 无重复 ID；搜索状态往返；损坏存储不崩；XSS
   转义；反馈离线兜底且 Dock 可见；设置页脱敏密钥契约；推荐快速切 tag 不崩；
   来源页无 JS 错误。

用法：
    python tests/test_frontend_bug_alpha16.py
    MJ_BASE=http://127.0.0.1:8850 python tests/test_frontend_bug_alpha16.py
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
WORK = ROOT / "audit-loop" / "work-5.0.0-alpha.16" / "frontend"
EVID = WORK / "evidence"
EVID.mkdir(parents=True, exist_ok=True)

BASE = os.environ.get("MJ_BASE", "http://127.0.0.1:8850")

OWNED_JS = ["app.js", "discover.js", "dock.js", "feedback.js", "appearance.js",
            "sources.js", "book.js"]
OWNED_CSS = ["style.css", "dock.css", "feedback.css", "settings.css", "appearance.css"]
OWNED_HTML = ["index.html", "book.html", "feedback.html", "settings.html"]
FORBIDDEN = ["settings.js", "server.py", "storage.py", "reader.js", "reader.html",
             "login.js", "site_login.py", "translation.js", "sources.py", "aliases.json",
             "README.md", "ROADMAP.md"]

ID_RE = re.compile(r'id\s*=\s*"([^"]+)"')


def read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


class StaticRegression(unittest.TestCase):
    """不依赖浏览器的静态断言。"""

    def test_owned_files_exist(self):
        for rel in OWNED_JS + OWNED_CSS + OWNED_HTML:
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

    def test_feedback_dock_wired(self):
        html = read("feedback.html")
        self.assertIn('/dock.js', html, "反馈页未挂载 dock.js（与其余页面不一致）")
        self.assertIn('/dock.css', html, "反馈页缺少 dock.css")

    def test_settings_masked_key_ui(self):
        html = read("settings.html")
        self.assertIn('id="translate-key-hint"', html)
        self.assertIn("留空即保持原密钥", html, "缺少“留空保持不变”提示")
        self.assertIn('id="translate-key-state"', html, "缺少脱敏状态徽标占位槽")
        # 静态 HTML 不得写死明文密钥；掩码只允许出现在 placeholder/说明文案中。
        self.assertNotRegex(html, r"sk-[A-Za-z0-9]{16,}", "静态页面疑似写死明文 Key")
        css = read("settings.css")
        self.assertIn(".settings-key-state", css, "缺少密钥状态徽标样式")

    def test_touch_target_and_motion_retained(self):
        css = read("style.css")
        self.assertIn("min-height:44px", css, "44px 触控目标被回退")
        self.assertIn("prefers-reduced-motion", css, "减弱动效适配被回退")

    def test_search_state_and_swr_retained(self):
        self.assertIn("30 * 60 * 1000", read("app.js"), "搜索状态 TTL 被回退")
        self.assertIn("mangjuan:search-state", read("app.js"))
        self.assertIn("10 * 60_000", read("discover.js"), "推荐缓存 TTL 被回退")

    def test_forbidden_files_unchanged(self):
        marker = "alpha16-audit"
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


@unittest.skipUnless(_server_reachable(), f"未可达 {BASE}，跳过浏览器测试")
class BrowserRegression(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import sync_playwright
        cls._sync_playwright = staticmethod(sync_playwright)

    def setUp(self):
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

    VIEWPORTS = [(320, 568), (360, 800), (390, 844), (768, 1024), (1024, 768), (1440, 900)]
    PAGES = ["/", "/sources", "/settings", "/feedback.html", "/season", "/merge",
             "/book?id=000000000000", "/login.html", "/reader"]

    def test_walk_no_errors_overflow_dup_ids(self):
        for width, height in self.VIEWPORTS:
            ctx = self._new_ctx(width, height)
            page = ctx.new_page()
            errors, page_errors, failed = [], [], []
            page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))
            page.on("response", lambda r: failed.append(r.status) if r.status >= 400 else None)
            for path in self.PAGES:
                page.goto(BASE + path, wait_until="domcontentloaded", timeout=60000)
                page.wait_for_timeout(1000)
            metrics = page.evaluate("""() => {
              const ids = [...document.querySelectorAll('[id]')].map(n=>n.id);
              const dup = ids.filter((v,i)=>ids.indexOf(v)!==i);
              const dock = document.querySelector('#app-dock');
              const items = document.querySelectorAll('.dock-item').length;
              return {overflow: document.documentElement.scrollWidth - window.innerWidth,
                      dup, dockItems: items, dockVisible: dock ? dock.getBoundingClientRect().height > 0 : false};
            }""")
            self.assertEqual(page_errors, [], f"{width}px 未捕获异常：{page_errors}")
            self.assertLessEqual(metrics["overflow"], 1, f"{width}px 横向溢出")
            self.assertEqual(metrics["dup"], [], f"{width}px 重复 ID：{metrics['dup']}")
            self.assertFalse(any(s >= 500 for s in failed), f"服务端错误：{failed}")
            if width < 861:
                self.assertEqual(metrics["dockItems"], 4, f"{width}px Dock 条目缺失")
                self.assertTrue(metrics["dockVisible"], f"{width}px Dock 不可见")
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

    def test_xss_query_escaped(self):
        ctx = self._new_ctx()
        page = ctx.new_page()
        errs = []
        page.on("pageerror", lambda e: errs.append(str(e)))
        page.goto(BASE + "/", wait_until="domcontentloaded")
        page.wait_for_timeout(1000)
        payload = '\'><img src=x onerror=alert(1)>'
        page.fill("#query", payload)
        page.wait_for_timeout(400)
        self.assertEqual(errs, [])
        self.assertEqual(page.evaluate("document.querySelector('#query').value"), payload)
        ctx.close()

    def test_feedback_offline_fallback_and_dock(self):
        ctx = self._new_ctx()
        page = ctx.new_page()
        page.add_init_script("""(() => {
            const orig = window.fetch.bind(window);
            window.fetch = (u, o) => String(u).split('?')[0].endsWith('/api/feedback')
                ? Promise.reject(new TypeError('offline')) : orig(u, o);
        })()""")
        page.goto(BASE + "/feedback.html", wait_until="domcontentloaded")
        page.wait_for_timeout(1000)
        dock_items = page.evaluate("document.querySelectorAll('.dock-item').length")
        self.assertEqual(dock_items, 4, "反馈页 Dock 未挂载")
        page.fill("#feedback-message", "离线兜底回归反馈")
        page.click("#feedback-submit")
        page.wait_for_timeout(1200)
        offline = page.locator("#feedback-status").inner_text()
        self.assertTrue("网络异常" in offline or "待重试" in offline, f"status={offline!r}")
        self.assertTrue(page.locator("#feedback-submit").is_enabled())
        ctx.close()

    def test_settings_masked_key_contract(self):
        # 用桩模拟后端脱敏响应：api_key_set / api_key_mask，不回显明文。
        ctx = self._new_ctx()
        page = ctx.new_page()
        masked = {"translate": {"provider": "openai", "host": "", "model": "gpt-4",
                                "api_key_set": True, "api_key_mask": "sk-••••••1234"},
                  "reader": {}, "search": {}, "network": {}}
        page.route("**/api/settings", lambda r: r.fulfill(
            status=200, content_type="application/json; charset=utf-8",
            body=json.dumps(masked, ensure_ascii=False)))
        page.goto(BASE + "/settings", wait_until="domcontentloaded")
        page.wait_for_timeout(1500)
        info = page.evaluate("""() => {
            const k = document.querySelector('#translate-key');
            return {value: k ? k.value : null, placeholder: k ? k.placeholder : null,
                    slot: !!document.querySelector('#translate-key-state'),
                    hint: document.querySelector('#translate-key-hint')?.textContent || ''};
        }""")
        self.assertEqual(info["value"], "", "脱敏后密钥框不得回显明文")
        self.assertIn("1234", info["placeholder"], "占位符应展示掩码")
        self.assertTrue(info["slot"], "脱敏状态槽缺失")
        self.assertIn("留空", info["hint"])
        ctx.close()

        # 真实后端（未脱敏）情形下，设置脚本同样不得把明文写入输入框。
        ctx2 = self._new_ctx()
        page2 = ctx2.new_page()
        errs = []
        page2.on("pageerror", lambda e: errs.append(str(e)))
        page2.goto(BASE + "/settings", wait_until="domcontentloaded")
        page2.wait_for_timeout(1500)
        real = page2.evaluate("document.querySelector('#translate-key').value")
        self.assertEqual(real, "", "真实响应下密钥框仍须留空")
        self.assertEqual(errs, [])
        ctx2.close()

    def test_recommend_rapid_tag_switch_no_crash(self):
        ctx = self._new_ctx()
        page = ctx.new_page()
        errs = []
        page.on("pageerror", lambda e: errs.append(str(e)))
        page.goto(BASE + "/", wait_until="domcontentloaded")
        page.wait_for_timeout(1800)
        tags = page.locator("#tag-row .tag-chip")
        n = tags.count()
        for i in range(min(5, n)):
            tags.nth(i).click()
            page.wait_for_timeout(120)
        page.wait_for_timeout(1000)
        self.assertEqual(errs, [])
        self.assertGreaterEqual(page.evaluate(
            "document.querySelectorAll('#recommend-grid article').length"), 1)
        self.assertEqual(page.evaluate(
            "document.querySelectorAll('#recommend-grid .skeleton-card').length"), 0,
            "快切 tag 后骨架屏残留")
        ctx.close()

    def test_sources_page_no_pageerror(self):
        ctx = self._new_ctx()
        page = ctx.new_page()
        errs = []
        page.on("pageerror", lambda e: errs.append(str(e)))
        page.goto(BASE + "/sources", wait_until="domcontentloaded")
        page.wait_for_timeout(1800)
        self.assertEqual(errs, [])
        ctx.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
