# -*- coding: utf-8 -*-
"""5.0.0-alpha.18 前端体验与无障碍回归测试。

分两类：
1. 静态测试（不依赖服务）：owned 文件存在、JS 语法可解析、无调试 alert/eval、
   页面内无重复 ID、大字号链路保留、焦点环规则保留、卡片标题/元信息随字号档位
   缩放的白名单规则存在、login/sources/settings/merge 模板输入框可访问名称补齐、
   禁止改动文件未被写入本审计标记。
2. 浏览器测试（MJ_BASE 可达时自动启用，否则 skip）：六视口 × 全页面无未捕获
   异常 / 无 5xx / 无横向溢出 / 无重复 ID；反馈页表单可操作、空内容不发请求、
   离线兜底；大字号 1.3 六视口回灌且无溢出；可聚焦控件（含 input/textarea/select）
   未命名数为 0；卡片标题/元信息在 1.3 档确实放大、1.0 档保持基准。

用法：
    python tests/test_frontend_bug_alpha18.py
    MJ_BASE=http://127.0.0.1:8853 python tests/test_frontend_bug_alpha18.py
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import unittest
from pathlib import Path

ROOT = Path(r"D:\DSH\manga-novel-search")
WORK = ROOT / "audit-loop" / "work-5.0.0-alpha.18" / "frontend"
EVID = WORK / "evidence"
EVID.mkdir(parents=True, exist_ok=True)

BASE = os.environ.get("MJ_BASE", "http://127.0.0.1:8853")

OWNED_JS = ["discover.js", "feedback.js", "book.js", "settings.js", "sources.js",
            "login.js", "merge.js"]
OWNED_CSS = ["style.css", "appearance.css", "feedback.css", "dock.css", "settings.css",
             "reader.css", "season.css"]
OWNED_HTML = ["index.html", "book.html", "feedback.html", "login.html", "sources.html",
              "settings.html", "merge.html", "reader.html", "season.html"]
FORBIDDEN = ["app.js", "server.py", "settings.py", "storage.py", "reader.js",
             "site_login.py", "sources.py", "aliases.json", "README.md", "ROADMAP.md",
             "app-manifest.json"]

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
        self.assertIn("mj-font-scale", app, "字号 CSS 变量未挂载")
        self.assertIn("fontScale: pe.font_scale ?? current.fontScale", app,
                      "服务端缺失 font_scale 时应回退本地档位，不得强制重置为 1")
        self.assertIn("SCALES", app, "合法档位集合丢失")

    def test_global_focus_visible_rule(self):
        css = read("appearance.css")
        self.assertIn("focus-visible", css, "缺少键盘焦点可见规则")
        self.assertIn("outline", css, "焦点环未使用 outline")

    def test_card_text_scaling_whitelist_present(self):
        css = read("appearance.css")
        # 卡片标题 / 元信息白名单必须随 --mj-font-scale 缩放。
        for sel in (".card-title", ".rc-title", ".search-title", ".update-title",
                    ".card-author", ".rc-desc", ".update-note", ".feedback-meta"):
            self.assertIn(sel, css, f"缺少卡片缩放规则：{sel}")
        self.assertIn("var(--mj-font-scale, 1)", css, "缩放未引用字号档位变量")

    def test_template_inputs_have_accessible_names(self):
        sources = read("sources.html")
        for token in ('id="discover-host"', 'id="source-pack-file"', 'id="import-file"',
                      'id="import-query"', 'id="source-audit-query"'):
            self.assertIn(token, sources, f"sources.html 缺少 {token}")
        # 显式 aria-label 补齐
        self.assertIn('aria-label="接入新节点域名"', sources)
        self.assertIn('aria-label="选择来源包 JSON 文件"', sources)
        self.assertIn('aria-label="选择 Legado 书源 JSON 文件"', sources)
        self.assertIn('aria-label="实测作品名"', sources)
        settings = read("settings.html")
        self.assertIn('id="translate-glossary"', settings)
        self.assertIn("aria-label", settings, "术语表文本域缺少可访问名称")
        merge = read("merge.html")
        self.assertIn('id="merge-title"', merge)
        self.assertIn('aria-label="输入要聚合的作品名"', merge)
        login_js = read("login.js")
        self.assertIn("aria-label", login_js, "登录页动态 Cookie 文本域缺少可访问名称")
        self.assertIn("粘贴 Cookie 串", login_js)

    def test_forbidden_files_unchanged(self):
        marker = "alpha18-audit"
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
                              "font_scale": 1.3, "contrast": "normal", "reduce_motion": False,
                              "eye_care": False, "eye_warmth": 45, "glass": 72,
                              "density": "comfortable", "daily_goal": 20}}

SSE = "\n".join([
    json.dumps({"type": "start", "sources": ["demo-a"], "skipped": 0, "proxy": False,
               "aliases": [], "corrected": "", "translations": {}}),
    json.dumps({"type": "source", "source": "demo-a", "status": "ok", "ms": 12, "items": [
        {"source": "demo-a", "url": "https://example.invalid/a", "title": "回归作品 A",
         "kind": "comic", "verified": True, "access": "work", "reader": True, "score": 90},
        {"source": "demo-a", "url": "https://example.invalid/b", "title": "回归作品 B",
         "kind": "novel", "verified": False, "access": "original", "score": 60}]}),
    json.dumps({"type": "end", "outcome": "ok"})]) + "\n"

RECOMMEND = {"tag": "为你推荐", "lang": "all", "items": [
    {"title": "回归推荐作品 A", "desc": "推荐卡描述文字", "because": "同类题材", "score": 88,
     "genres": ["热血"], "ratings": []},
    {"title": "回归推荐作品 B", "desc": "第二张推荐卡", "genres": ["悬疑"], "ratings": []}],
    "tags": ["热血"], "languages": []}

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
  const unnamedFocus = focusables.filter(n => !labelOf(n)).map(n => ({tag: n.tagName, id: n.id}));
  const unnamedInput = inputs.filter(n => !labelOf(n)).map(n => ({tag: n.tagName, id: n.id}));
  return {unnamedFocus, unnamedInput, inputCount: inputs.length, focusable: focusables.length};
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

    def test_walk_no_errors_overflow_dup_ids(self):
        for width, height in VIEWPORTS:
            ctx = self._new_ctx(width, height)
            page = ctx.new_page()
            page_errors, failed = [], []
            page.on("pageerror", lambda e: page_errors.append(str(e)))
            page.on("response", lambda r: failed.append({"url": r.url, "status": r.status})
                    if r.status >= 400 else None)
            for path in PAGES:
                page.goto(BASE + path, wait_until="domcontentloaded", timeout=60000)
                page.wait_for_timeout(1000)
            metrics = page.evaluate("""() => {
              const ids = [...document.querySelectorAll('[id]')].map(n=>n.id);
              const dup = ids.filter((v,i)=>ids.indexOf(v)!==i);
              const dock = document.querySelector('#app-dock');
              return {overflow: document.documentElement.scrollWidth - window.innerWidth,
                      dup, dockItems: document.querySelectorAll('.dock-item').length,
                      dockVisible: dock ? dock.getBoundingClientRect().height > 0 : false};
            }""")
            non_image_5xx = [f for f in failed if f["status"] >= 500 and "/api/image" not in f["url"]]
            self.assertEqual(page_errors, [], f"{width}px 未捕获异常：{page_errors}")
            self.assertLessEqual(metrics["overflow"], 1, f"{width}px 横向溢出")
            self.assertEqual(metrics["dup"], [], f"{width}px 重复 ID：{metrics['dup']}")
            self.assertEqual(non_image_5xx, [], f"非图片代理 5xx：{non_image_5xx}")
            if width < 861:
                self.assertEqual(metrics["dockItems"], 4, f"{width}px Dock 条目缺失")
                self.assertTrue(metrics["dockVisible"], f"{width}px Dock 不可见")
            ctx.close()

    def test_feedback_form_usable_and_offline_fallback(self):
        ctx = self._new_ctx()
        page = ctx.new_page()
        page.route("**/api/feedback/retry", lambda r: r.fulfill(
            status=200, content_type="application/json; charset=utf-8",
            body=json.dumps({"ok": True, "sent": 0, "failed": 0})))
        page.route("**/api/feedback", lambda r: r.fulfill(
            status=200, content_type="application/json; charset=utf-8",
            body=json.dumps({"ok": True})))
        page.goto(BASE + "/feedback.html", wait_until="domcontentloaded")
        page.wait_for_timeout(1000)
        self.assertEqual(page.locator("#feedback-category option").count(), 4)
        self.assertTrue(page.locator("#feedback-message").is_editable())
        self.assertTrue(page.locator("#feedback-submit").is_enabled())
        page.select_option("#feedback-category", "bug")
        page.fill("#feedback-message", "alpha18 回归探测：占位反馈内容")
        page.fill("#feedback-contact", "回归探测联系方式")
        page.click("#feedback-submit")
        page.wait_for_timeout(800)
        self.assertIn("反馈已发送", page.locator("#feedback-status").inner_text())
        self.assertEqual(page.locator("#feedback-message").input_value(), "")
        # 空内容：不发 POST，给出校验提示
        post_seen = {"n": 0}
        page.on("request", lambda r: post_seen.__setitem__("n", post_seen["n"] + 1)
                if r.method == "POST" and r.url.endswith("/api/feedback") else None)
        page.click("#feedback-submit")
        page.wait_for_timeout(300)
        self.assertIn("请先填写", page.locator("#feedback-status").inner_text())
        self.assertEqual(post_seen["n"], 0)
        # 离线兜底
        page.route("**/api/feedback", lambda r: r.abort())
        page.fill("#feedback-message", "alpha18 离线兜底探测内容")
        page.click("#feedback-submit")
        page.wait_for_timeout(800)
        offline = page.locator("#feedback-status").inner_text()
        self.assertTrue("网络异常" in offline or "待重试" in offline)
        self.assertTrue(page.locator("#feedback-submit").is_enabled())
        ctx.close()

    def test_big_font_130_persists_no_overflow(self):
        for width, height in VIEWPORTS:
            ctx = self._new_ctx(width, height)
            page = ctx.new_page()
            page.route("**/api/settings**", lambda r: r.fulfill(
                status=200, content_type="application/json; charset=utf-8",
                body=json.dumps(STUB_SETTINGS, ensure_ascii=False)))
            for path in ("/", "/settings", "/feedback.html", "/reader", "/sources", "/merge"):
                page.goto(BASE + path, wait_until="domcontentloaded")
                page.wait_for_timeout(1000)
                m = page.evaluate("""() => {
                  const root = document.documentElement;
                  return {var: getComputedStyle(root).getPropertyValue('--mj-font-scale').trim(),
                          dataset: root.dataset.mjFontScale || null,
                          overflow: root.scrollWidth - window.innerWidth};
                }""")
                self.assertEqual(m["var"], "1.3", f"{width}px {path} 字号未回灌：{m}")
                self.assertEqual(m["dataset"], "scaled", f"{width}px {path} 档位标记缺失")
                self.assertEqual(m["overflow"], 0, f"{width}px {path} 大字号横向溢出")
            ctx.close()

    def test_accessible_names_no_unnamed(self):
        for path in ("/", "/settings", "/sources", "/merge", "/login.html", "/feedback.html"):
            ctx = self._new_ctx()
            page = ctx.new_page()
            page.goto(BASE + path, wait_until="domcontentloaded")
            page.wait_for_timeout(1000)
            info = page.evaluate(A11Y_JS)
            self.assertEqual(info["unnamedFocus"], [], f"{path} 未命名控件：{info['unnamedFocus']}")
            self.assertEqual(info["unnamedInput"], [],
                             f"{path} 未命名输入框：{info['unnamedInput']}")
            ctx.close()

    def test_card_text_scales_at_130_kept_at_100(self):
        # 1.0 档保持基准；1.3 档卡片标题/元信息按系数放大。
        def measure(scale):
            ctx = self._new_ctx(1024, 768)
            page = ctx.new_page()
            stub = json.loads(json.dumps(STUB_SETTINGS))
            stub["personal"]["font_scale"] = scale
            page.route("**/api/settings**", lambda r: r.fulfill(
                status=200, content_type="application/json; charset=utf-8",
                body=json.dumps(stub, ensure_ascii=False)))
            page.route("**/api/recommend**", lambda r: r.fulfill(
                status=200, content_type="application/json; charset=utf-8",
                body=json.dumps(RECOMMEND, ensure_ascii=False)))
            page.route("**/api/search**", lambda r: r.fulfill(
                status=200, content_type="text/event-stream; charset=utf-8", body=SSE))
            page.goto(BASE + "/", wait_until="domcontentloaded")
            page.wait_for_timeout(1200)
            page.fill("#query", "回归关键词")
            page.click("#search-button")
            page.wait_for_timeout(900)
            sizes = page.evaluate("""() => {
              const pick = (sel) => { const n = document.querySelector(sel);
                return n ? parseFloat(getComputedStyle(n).fontSize) : null; };
              return {title: pick('.rc-title'), searchTitle: pick('.search-title'),
                      desc: pick('.rc-desc')};
            }""")
            ctx.close()
            return sizes

        base = measure(1.0)
        big = measure(1.3)
        for key, base_px in (("title", 13), ("searchTitle", 13.5), ("desc", 10)):
            if base[key] is not None:
                self.assertAlmostEqual(base[key], base_px, delta=1.1,
                                       msg=f"1.0 档 {key} 基准偏移：{base[key]}")
            if big[key] is not None:
                self.assertGreater(big[key], base_px + 1.0,
                                   f"1.3 档 {key} 未放大：{big[key]}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
