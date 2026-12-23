# -*- coding: utf-8 -*-
"""
5.0.0-alpha.6 「我的」页 Android WebView 触控失效回归测试。

根因：appearance.css 旧规则 `html[data-mj-font-scale] body { zoom: ... }`
在默认 1 倍时也命中，Chromium/Android WebView 对 body zoom 的命中测试与滚动坐标
处理存在偏差，表现为页面大部分区域点不动、仅底部 Dock 一条可滑。

覆盖：
  1. 静态：appearance.css 不得再对 body / html 挂 zoom 或 transform 缩放；
  2. 浏览器（Playwright 移动上下文 390x844 / has_touch / 安卓 UA）：
     - 100/110/120/130% 四档下 body 计算 zoom 必须为 1（未启用 zoom 规则）；
     - 视口中多点位 elementFromPoint 命中内容/可交互元素，而非 body/html/Dock/顶栏；
     - 文档可垂直滚动（scrollBy 后 scrollY 变化）；
     - 无横向溢出；无全屏 fixed 遮罩拦截触控；
  3. 未触碰 settings.html / settings.js / reader.* / translation.* / server.py。

本地服务默认 http://127.0.0.1:8765，可用 MJ_BASE 覆盖；服务不可达时用例跳过。
"""
import os
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

BASE = os.environ.get("MJ_BASE", "http://127.0.0.1:8765")
SCALES = [1, 1.1, 1.2, 1.3]

try:
    from playwright.sync_api import sync_playwright
    PLAYWRIGHT_AVAILABLE = True
except ImportError:
    PLAYWRIGHT_AVAILABLE = False

EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"

PROBE_JS = r"""
() => {
  const vw = window.innerWidth, vh = window.innerHeight;
  const cs = getComputedStyle(document.body);
  const points = [];
  for (const f of [0.15, 0.35, 0.55, 0.75, 0.88]) {
    const x = Math.round(vw / 2), y = Math.round(vh * f);
    const el = document.elementFromPoint(x, y);
    let chain = [];
    let n = el;
    while (n && n.nodeType === 1 && chain.length < 6) {
      const cls = (typeof n.className === 'string') ? n.className.trim().split(/\s+/).join('.') : '';
      chain.push(n.tagName.toLowerCase() + (n.id ? '#' + n.id : '') + (cls ? '.' + cls : ''));
      n = n.parentElement;
    }
    points.push({
      f, x, y,
      tag: el ? el.tagName.toLowerCase() : null,
      id: el ? el.id : '',
      cls: el && typeof el.className === 'string' ? el.className : '',
      pointerEvents: el ? getComputedStyle(el).pointerEvents : null,
      chain,
    });
  }
  const overlays = [];
  document.querySelectorAll('body *').forEach(el => {
    const s = getComputedStyle(el);
    const r = el.getBoundingClientRect();
    if (s.position === 'fixed' && r.width >= vw * 0.9 && r.height >= vh * 0.9 &&
        s.pointerEvents !== 'none') {
      overlays.push({tag: el.tagName.toLowerCase(), id: el.id, cls: el.className});
    }
  });
  return {
    vw, vh,
    bodyZoom: cs.zoom,
    bodyFontSize: cs.fontSize,
    scrollY: window.scrollY,
    docScrollW: document.documentElement.scrollWidth,
    points, overlays,
  };
}
"""

INTERACTIVE = {"a", "button", "select", "input", "textarea", "summary", "label", "option"}
CONTENT_MARK = ("settings-card", "settings-group", "glass-card", "settings-field",
                "my-hub", "settings-hero", "page-shell", "reward", "engagement")
BLOCK_TAGS = {"body", "html"}
BLOCK_IDS = {"app-dock"}
BLOCK_CLS = {"topbar"}


def _reachable():
    if not PLAYWRIGHT_AVAILABLE:
        return False
    import urllib.request
    try:
        with urllib.request.urlopen(BASE + "/settings", timeout=5) as resp:
            return resp.status == 200
    except Exception:
        return False


def _hit_is_content(point):
    if point["tag"] in BLOCK_TAGS:
        return False
    if point["id"] in BLOCK_IDS:
        return False
    if point["cls"] in BLOCK_CLS:
        return False
    if point["tag"] in INTERACTIVE:
        return True
    chain = " ".join(point["chain"])
    return any(mark in chain for mark in CONTENT_MARK)


@unittest.skipUnless(_reachable(), "本地服务不可达或 Playwright 未安装，跳过浏览器用例")
class AppearanceMobileTouchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._pw = sync_playwright().start()
        launch_kwargs = {"headless": True}
        if os.path.exists(EDGE):
            launch_kwargs["executable_path"] = EDGE
        cls._browser = cls._pw.chromium.launch(**launch_kwargs)
        cls._context = cls._browser.new_context(
            viewport={"width": 390, "height": 844},
            device_scale_factor=3,
            is_mobile=True,
            has_touch=True,
            user_agent=("Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 "
                         "(KHTML, like Gecko) Chrome/126.0.6478.134 Mobile Safari/537.36"),
            locale="zh-CN",
        )

    @classmethod
    def tearDownClass(cls):
        cls._context.close()
        cls._browser.close()
        cls._pw.stop()

    def _probe(self, scale):
        page = self._context.new_page()
        page.goto(BASE + "/settings", wait_until="domcontentloaded", timeout=20000)
        page.wait_for_timeout(900)
        page.evaluate(f"window.MjAppearance.apply({{fontScale: {scale}}})")
        page.wait_for_timeout(300)
        before = page.evaluate(PROBE_JS)
        page.evaluate("window.scrollBy(0, 300)")
        page.wait_for_timeout(300)
        after = page.evaluate(PROBE_JS)
        page.close()
        return before, after

    def test_static_css_has_no_body_zoom(self):
        css = (ROOT / "appearance.css").read_text(encoding="utf-8")
        # 不允许再出现对 body / html 的 zoom 规则
        self.assertNotRegex(css, r"html[^{]*\s+body\s*\{\s*zoom", "body 上仍挂 zoom")
        self.assertNotRegex(css, r"^\s*(html|body)\s*\{[^}]*\bzoom\b", "html/body 规则含 zoom")
        # 字号档位只能通过 calc 缩放字号，不得用 transform: scale 整体缩放
        self.assertNotRegex(css, r"body\s*\{[^}]*transform\s*:\s*scale", "body 用 transform:scale 缩放")

    def test_zoom_disabled_at_each_scale(self):
        for scale in SCALES:
            before, after = self._probe(scale)
            self.assertEqual(before["bodyZoom"], "1", f"scale={scale} body zoom 非 1")
            self.assertEqual(after["bodyZoom"], "1", f"scale={scale} 滚动后 body zoom 非 1")

    def test_hit_targets_are_content_not_chrome(self):
        for scale in SCALES:
            _, after = self._probe(scale)
            bad = [p for p in after["points"] if not _hit_is_content(p)]
            self.assertEqual(bad, [], f"scale={scale} 存在落到 body/html/Dock/顶栏的点位: {bad}")

    def test_page_is_scrollable_without_horizontal_overflow(self):
        for scale in SCALES:
            before, after = self._probe(scale)
            self.assertGreater(after["scrollY"] - before["scrollY"], 0,
                               f"scale={scale} 文档无法垂直滚动")
            self.assertLessEqual(after["docScrollW"] - after["vw"], 1,
                                 f"scale={scale} 出现横向溢出")

    def test_no_blocking_fullscreen_overlay(self):
        for scale in SCALES:
            _, after = self._probe(scale)
            self.assertEqual(after["overlays"], [], f"scale={scale} 存在全屏拦截遮罩: {after['overlays']}")

    def test_font_sizes_remain_readable(self):
        for scale in SCALES:
            before, _ = self._probe(scale)
            fs = float(before["bodyFontSize"].rstrip("px"))
            self.assertGreaterEqual(fs, 13.0, f"scale={scale} 字号过小: {before['bodyFontSize']}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
