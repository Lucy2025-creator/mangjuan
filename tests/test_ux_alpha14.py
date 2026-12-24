# -*- coding: utf-8 -*-
"""5.0.0-alpha.14 UX 静态契约测试：设置分区 / 推荐过滤 / 搜索状态 / 下载浮层 / Dock 缓存。

覆盖：
- 设置页六大分区、登录/反馈入口、版本号显示、既有控件 ID 不丢失；
- 推荐卡片 tag 精简、冷门语言过滤、SWR 缓存与并发去重；
- 搜索结果/关键词/滚动位置在 sessionStorage 保留并可恢复；
- 顶层悬浮更新进度条（.update-bar）已移除，软件内 #app-update 卡片保留；
- Dock 空闲预取与 MjUXCache 缓存暴露。
"""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

INDEX = (ROOT / "index.html").read_text(encoding="utf-8")
APP_JS = (ROOT / "app.js").read_text(encoding="utf-8")
APP_CSS = (ROOT / "style.css").read_text(encoding="utf-8")
SETTINGS_HTML = (ROOT / "settings.html").read_text(encoding="utf-8")
SETTINGS_JS = (ROOT / "settings.js").read_text(encoding="utf-8")
SETTINGS_CSS = (ROOT / "settings.css").read_text(encoding="utf-8")
DISCOVER_JS = (ROOT / "discover.js").read_text(encoding="utf-8")
DOCK_JS = (ROOT / "dock.js").read_text(encoding="utf-8")


class SettingsSectionTests(unittest.TestCase):
    """任务 2：设置页重新分区排版。"""

    EXPECTED_SECTIONS = ("阅读与外观", "来源与搜索", "翻译", "网络与更新", "账户与登录", "反馈与关于")

    def test_six_partitions_present(self):
        for title in self.EXPECTED_SECTIONS:
            self.assertIn(title, SETTINGS_HTML, f"缺少分区 {title}")

    def test_login_and_feedback_entries(self):
        self.assertIn('href="/login.html"', SETTINGS_HTML)
        self.assertIn('href="/feedback.html"', SETTINGS_HTML)

    def test_version_display_preserved(self):
        self.assertIn('id="update-version"', SETTINGS_HTML)
        self.assertIn("$('update-version')", SETTINGS_JS)

    def test_existing_control_ids_preserved(self):
        critical = (
            "personal-accent", "personal-custom-accent", "personal-font", "personal-font-scale",
            "personal-radius", "personal-glass", "personal-density", "personal-contrast",
            "personal-reduce-motion", "personal-eye-care", "personal-eye-warmth",
            "reader-fit", "reader-theme", "reader-brightness", "reader-gap", "personal-goal",
            "checkpoints-clear-finished", "search-languages", "search-wide", "personal-tags",
            "personal-langs", "translate-provider", "translate-host", "translate-model",
            "translate-model-preset", "translate-model-pref", "translate-key", "translate-language",
            "translate-strategy", "translate-quality", "translate-retries", "translate-glossary",
            "network-mode", "network-proxy", "network-auto", "network-probe", "network-suggest",
            "v2ray-diagnose", "network-scan", "v2ray-detect", "update-repo", "update-url",
            "update-auto", "check-update", "account-github", "account-push", "account-pull",
            "account-auto", "storage-migrate", "storage-rollback", "storage-export", "storage-import",
            "checkin-button", "achievement-button", "reward-list",
        )
        for node_id in critical:
            self.assertIn(f'id="{node_id}"', SETTINGS_HTML, f"既有控件 ID 丢失：{node_id}")

    def test_group_anchors_preserved(self):
        for anchor in ("taste", "translation", "updates", "account", "network", "storage", "diagnostics"):
            self.assertIn(f'id="{anchor}"', SETTINGS_HTML)

    def test_touch_target_css(self):
        self.assertIn("min-height: 44px", SETTINGS_CSS)

    def test_no_horizontal_overflow(self):
        # 分栏网格必须 minmax(0, 1fr)，避免长词/长链接撑出横向滚动。
        self.assertIn("minmax(0, 1fr)", SETTINGS_CSS)


class RecommendFilterTests(unittest.TestCase):
    """任务 3：主页推荐 tag 精简 + 冷门语言过滤 + 缓存去重。"""

    def test_mainstream_langs_kept(self):
        for code in ("zh", "hant", "ja", "ko", "en"):
            self.assertIn(f"code:'{code}'", DISCOVER_JS)

    def test_rare_langs_removed_from_fallback(self):
        for code in ("es", "fr", "de", "it", "pt", "ru", "id", "th", "vi"):
            self.assertNotIn(f"code:'{code}'", DISCOVER_JS)

    def test_rare_lang_items_filtered(self):
        self.assertIn("isMainLang", DISCOVER_JS)
        self.assertIn("MAIN_LANGS", DISCOVER_JS)

    def test_card_tags_capped(self):
        self.assertIn("genres.slice(0, 3)", DISCOVER_JS)
        self.assertIn("ratings.slice(0, 3)", DISCOVER_JS)

    def test_swr_cache_and_dedup(self):
        self.assertIn("mangjuan:recommend-swr", DISCOVER_JS)
        self.assertIn("localStorage", DISCOVER_JS)
        self.assertIn("inflight", DISCOVER_JS)
        self.assertIn("swrRead", DISCOVER_JS)
        self.assertIn("swrWrite", DISCOVER_JS)

    def test_initial_load_no_double_refresh(self):
        # 冷启动首屏只拉 quick 一跳，refresh=1 仅由用户切标签触发。
        self.assertIn("loadRecommend(currentTag, currentLang, false)", DISCOVER_JS)


class SearchStateTests(unittest.TestCase):
    """任务 4：搜索状态保留。"""

    def test_state_key_and_scroll_persist(self):
        self.assertIn("mangjuan:search-state", APP_JS)
        self.assertIn("scrollY", APP_JS)

    def test_state_saved_on_pagehide(self):
        self.assertIn("pagehide", APP_JS)
        self.assertIn("beforeunload", APP_JS)

    def test_restores_without_query_param(self):
        self.assertIn("if (!query) query = state.q", APP_JS)

    def test_restores_scroll_position(self):
        self.assertIn("window.scrollTo(0, restoreY)", APP_JS)

    def test_state_restores_results_and_status(self):
        self.assertIn("renderResults()", APP_JS)
        self.assertIn("已恢复，未重新搜索", APP_JS)


class DownloadOverlayTests(unittest.TestCase):
    """任务 5：顶层悬浮进度条移除，软件内下载卡片保留。"""

    def test_no_floating_update_bar_in_js(self):
        self.assertNotIn("watchAppVersion", APP_JS)
        self.assertNotIn("/api/app-version", APP_JS)
        # 不存在独立的顶层浮条 class 赋值；app-update-bar 是软件内卡片进度条，应保留。
        self.assertNotIn("'update-bar'", APP_JS)
        self.assertNotIn('"update-bar"', APP_JS)
        self.assertIn("app-update-bar", APP_JS)

    def test_no_floating_update_bar_in_css(self):
        self.assertNotIn(".update-bar", APP_CSS)
        self.assertIn("#app-update-bar", APP_CSS)

    def test_in_app_update_card_kept(self):
        self.assertIn('id="app-update"', INDEX)
        self.assertIn("app-update-bar", APP_JS)

    def test_no_top_fixed_download_overlay(self):
        # 根样式表不允许出现新的 fixed 顶层下载/进度浮层。
        for rule in re.findall(r"\.([a-zA-Z0-9_-]+)\s*\{[^}]*position:fixed", APP_CSS):
            self.assertNotIn(rule, ("update-bar", "download-bar", "top-progress", "fixed-overlay"))


class DockPerfTests(unittest.TestCase):
    """任务 1：Dock 切页缓存/去重/预取。"""

    def test_shared_cache_exposed(self):
        self.assertIn("window.MjUXCache", APP_JS)
        self.assertIn("getJSON", APP_JS)
        self.assertIn("sessionStorage", APP_JS)

    def test_dock_idle_prefetch(self):
        self.assertIn("prefetch", DOCK_JS)
        self.assertIn("requestIdleCallback", DOCK_JS)

    def test_noncritical_init_deferred(self):
        self.assertIn("whenIdle", APP_JS)
        self.assertIn("scheduleRenderResults", APP_JS)

    def test_no_duplicate_event_binding_pattern(self):
        # initialize 内的监听器只绑定一次；流式结果渲染走 rAF 合并。
        self.assertIn("resultsRenderQueued", APP_JS)


class BoundaryTests(unittest.TestCase):
    """改动边界：禁止改动的文件保持原状（静态标记存在即未被重写）。"""

    def test_forbidden_files_keep_markers(self):
        forbidden = {
            "server.py": "assets = {",
            "reader.js": "history",
            "appearance.js": "personal",
            "achievements.js": "record",
            "discovery.py": "def recommend",
        }
        for name, marker in forbidden.items():
            path = ROOT / name
            self.assertTrue(path.exists(), f"边界文件缺失：{name}")
            self.assertIn(marker, path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
