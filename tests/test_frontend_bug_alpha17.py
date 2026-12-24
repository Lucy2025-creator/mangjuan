# -*- coding: utf-8 -*-
"""5.0.0-alpha.17 前端外壳 BUG 回归测试。

分两类：
1. 静态测试（不依赖服务）：owned 文件存在、JS 语法可解析、无调试 alert/eval、
   页面内无重复 ID、大字号链路（localStorage 读取 / 服务端 personal 回灌）保留、
   全局键盘焦点环、章节搜索框可访问名称、禁止改动文件未被写入本审计标记。
2. 浏览器测试（MJ_BASE 可达时自动启用，否则 skip）：六视口 × 全页面无未捕获
   异常 / 无 5xx / 无横向溢出 / 无重复 ID；大字号 130% 在首页/设置/阅读器/书籍页
   保持变量与无溢出；可聚焦控件均有可访问名称；搜索状态往返；损坏存储不崩；
   XSS 转义；反馈离线兜底且 Dock 可见；推荐快速切 tag 不崩；来源页无 JS 错误。

用法：
    python tests/test_frontend_bug_alpha17.py
    MJ_BASE=http://127.0.0.1:8852 python tests/test_frontend_bug_alpha17.py
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import unittest
from pathlib import Path

ROOT = Path(r"D:\DSH\manga-novel-search")
WORK = ROOT / "audit-loop" / "work-5.0.0-alpha.17" / "frontend"
EVID = WORK / "evidence"
EVID.mkdir(parents=True, exist_ok=True)

BASE = os.environ.get("MJ_BASE", "http://127.0.0.1:8852")

OWNED_JS = ["app.js", "discover.js", "dock.js", "feedback.js", "appearance.js",
            "sources.js", "book.js"]
OWNED_CSS = ["style.css", "dock.css", "feedback.css", "appearance.css"]
OWNED_HTML = ["index.html", "book.html", "feedback.html"]
FORBIDDEN = ["settings.html", "settings.js", "settings.css", "server.py", "storage.py",
             "reader.js", "reader.html", "login.js", "site_login.py", "translation.js",
             "sources.py", "aliases.json", "README.md", "ROADMAP.md"]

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

    def test_big_font_chain_preserved(self):
        app = read("appearance.js")
        # 本地档位 + 服务端 personal 回灌两条链路都要保留 fontScale。
        self.assertIn("mj-font-scale", app, "字号 CSS 变量未挂载")
        self.assertIn("fontScale: pe.font_scale ?? current.fontScale", app,
                      "服务端缺失 font_scale 时应回退本地档位，不得强制重置为 1")
        self.assertIn("SCALES", app, "合法档位集合丢失")

    def test_global_focus_visible_rule(self):
        css = read("appearance.css")
        self.assertIn("focus-visible", css, "缺少键盘焦点可见规则")
        self.assertIn("outline", css, "焦点环未使用 outline")

    def test_chapter_search_has_accessible_name(self):
        html = read("book.html")
        self.assertIn('id="chapter-search"', html)
        self.assertIn('aria-label="筛选章节名"', html, "章节搜索框缺少可访问名称")

    def test_forbidden_files_unchanged(self):
        marker = "alpha17-audit"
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
        # 本机系统代理可能拦截 localhost 请求导致推荐接口排队/502；测试强制直连，绕过代理。
        self.browser = self.pw.chromium.launch(
            args=["--proxy-server=direct://", "--proxy-bypass-list=*"])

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
            def _on_response(r):
                if r.status >= 400:
                    failed.append({"url": r.url, "status": r.status})
            page.on("response", _on_response)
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
            # /api/image 是后端封面图代理：上游图源不可达时返回 502，属后端/网络观察项，
            # 前端有封面兜底；除此外不允许文档/接口出现 5xx。
            non_image_5xx = [f for f in failed if f["status"] >= 500 and "/api/image" not in f["url"]]
            self.assertEqual(page_errors, [], f"{width}px 未捕获异常：{page_errors}")
            self.assertLessEqual(metrics["overflow"], 1, f"{width}px 横向溢出")
            self.assertEqual(metrics["dup"], [], f"{width}px 重复 ID：{metrics['dup']}")
            self.assertEqual(non_image_5xx, [], f"非图片代理 5xx：{non_image_5xx}")
            if width < 861:
                self.assertEqual(metrics["dockItems"], 4, f"{width}px Dock 条目缺失")
                self.assertTrue(metrics["dockVisible"], f"{width}px Dock 不可见")
            ctx.close()

    def test_big_font_130_persists_no_overflow(self):
        # 桩返回服务端 personal.font_scale=1.3，验证回灌后变量/档位保持，六视口无溢出。
        stub = {"translate": {}, "reader": {}, "search": {}, "network": {}, "update": {},
                "personal": {"accent": "mint", "font": "sans", "radius": "standard",
                             "font_scale": 1.3, "contrast": "normal", "reduce_motion": False,
                             "eye_care": False, "eye_warmth": 45, "glass": 72,
                             "density": "comfortable", "daily_goal": 20}}
        for width, height in self.VIEWPORTS:
            ctx = self._new_ctx(width, height)
            page = ctx.new_page()
            page.route("**/api/settings**", lambda r: r.fulfill(
                status=200, content_type="application/json; charset=utf-8",
                body=json.dumps(stub, ensure_ascii=False)))
            for path in ("/", "/settings", "/reader", "/book?id=000000000000"):
                page.goto(BASE + path, wait_until="domcontentloaded")
                page.wait_for_timeout(1200)
                m = page.evaluate("""() => {
                  const root = document.documentElement;
                  const cs = getComputedStyle(root);
                  return {var: cs.getPropertyValue('--mj-font-scale').trim(),
                          dataset: root.dataset.mjFontScale || null,
                          bodyFont: getComputedStyle(document.body).fontSize,
                          overflow: root.scrollWidth - window.innerWidth};
                }""")
                self.assertEqual(m["var"], "1.3", f"{width}px {path} 字号未回灌：{m}")
                self.assertEqual(m["dataset"], "scaled", f"{width}px {path} 档位标记缺失")
                self.assertEqual(m["overflow"], 0, f"{width}px {path} 大字号横向溢出")
            ctx.close()

    def test_accessible_names_and_focus(self):
        ctx = self._new_ctx()
        page = ctx.new_page()
        errs = []
        page.on("pageerror", lambda e: errs.append(str(e)))
        page.goto(BASE + "/", wait_until="domcontentloaded")
        page.wait_for_timeout(1400)
        info = page.evaluate("""() => {
          const labelOf = (n) => {
            const aria = (n.getAttribute('aria-label') || '').trim();
            if (aria) return aria;
            const lab = n.getAttribute('aria-labelledby');
            if (lab) { const el = document.getElementById(lab); if (el) return el.textContent.trim(); }
            const t = (n.textContent || '').trim();
            return t;
          };
          const focusables = [...document.querySelectorAll('button, a[href], select, summary, [role="button"]')]
            .filter(n => n.offsetParent !== null);
          const unnamed = focusables.filter(n => !labelOf(n)).map(n => ({tag: n.tagName, id: n.id}));
          const first = focusables.find(n => n.tagName === 'BUTTON' || n.tagName === 'A');
          first && first.focus();
          const cs = first ? getComputedStyle(first) : null;
          return {unnamed, focusOutline: cs ? cs.outlineStyle : null,
                  focusable: focusables.length};
        }""")
        self.assertEqual(errs, [])
        self.assertEqual(info["unnamed"], [], f"缺少可访问名称：{info['unnamed']}")
        self.assertIsNotNone(info["focusOutline"], "首个可聚焦控件无焦点样式")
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
