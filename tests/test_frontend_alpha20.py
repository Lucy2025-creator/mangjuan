# -*- coding: utf-8 -*-
"""5.0.0-alpha.20 前端静态契约回归（离线，不起服务 / 不联网）。

覆盖本轮深链路实测走过的前端契约：
  - 搜索→进阅读器→返回的搜索状态保留（sessionStorage STATE_KEY）；
  - 推荐 tag 快切的序号守卫（recommendSeq，避免旧响应覆盖新 tag）；
  - 打卡状态读取 / 提交与刷新持久化（engagement.js）；
  - 阅读器断点续读状态机与译文面板钩子（reader.js）；
  - 登录自助复测 stub / real 双模式（login.html / login.js）；
  - 更新卡控件与失败回退文案（app.js / index.html）。

本文件只做源码契约断言；真实链路点击证据见
audit-loop/work-5.0.0-alpha.20/frontend-reader/evidence/deeplink-alpha20.json。
"""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APP = ROOT / "app.js"
DISCOVER = ROOT / "discover.js"
READER = ROOT / "reader.js"
ENGAGEMENT = ROOT / "engagement.js"
LOGIN_HTML = ROOT / "login.html"
LOGIN_JS = ROOT / "login.js"
INDEX = ROOT / "index.html"


def read(p: Path) -> str:
    return p.read_text(encoding="utf-8")


class SearchRetentionContract(unittest.TestCase):
    def setUp(self):
        self.text = read(APP)

    def test_search_state_saved_and_restored(self):
        self.assertIn("STATE_KEY = 'mangjuan:search-state'", self.text)
        self.assertIn("sessionStorage.setItem(STATE_KEY", self.text)
        self.assertIn("restoreSearchState", self.text)
        # 页面离开时保存，返回时恢复
        self.assertIn("pagehide", self.text)
        self.assertIn("beforeunload", self.text)

    def test_tag_switch_sequence_guard(self):
        # 快切 tag 时用序号丢弃过期响应，避免串数据（守卫在 discover.js）
        text = read(DISCOVER)
        self.assertIn("recommendSeq", text)
        self.assertIn("seq !== recommendSeq", text)

    def test_update_card_controls_and_fallback(self):
        self.assertIn("app-update-install", self.text)
        self.assertIn("重新下载", self.text)
        self.assertIn("mj-update-progress", self.text)


class ReaderContract(unittest.TestCase):
    def setUp(self):
        self.text = read(READER)

    def test_reader_state_hook(self):
        self.assertIn("__mjReaderState", self.text)

    def test_resume_checkpoint_keys(self):
        # 文字章断点段落 + 图片章页码都需持久化
        self.assertIn("textCheckpointCleared", self.text)
        self.assertIn("mangjuan:read:", self.text)

    def test_translation_panel_hooks(self):
        self.assertIn("translations", self.text)
        self.assertIn("close-translation", self.text)
        self.assertIn("translation-language", self.text)

    def test_chapter_fallback_on_directory(self):
        # 作品页打不开时自动回退目录取第一话
        self.assertIn("openTarget", self.text)
        self.assertIn("/api/contents", self.text)


class EngagementContract(unittest.TestCase):
    def setUp(self):
        self.text = read(ENGAGEMENT)

    def test_checkin_load_and_post(self):
        self.assertIn("/api/checkin", self.text)
        self.assertIn("method: 'POST'", self.text)
        self.assertIn("checked", self.text)

    def test_reload_reload_state(self):
        self.assertIn("visibilitychange", self.text)
        self.assertIn("load()", self.text)


class LoginSelfTestContract(unittest.TestCase):
    def test_login_panel_radios_and_runner(self):
        html = read(LOGIN_HTML)
        self.assertIn('name="selftest-mode"', html)
        self.assertIn('value="stub"', html)
        self.assertIn('value="real"', html)
        self.assertIn("selftest-run", html)
        js = read(LOGIN_JS)
        self.assertIn("selftest-mode", js)

    def test_no_forbidden_version_bump(self):
        for p in (APP, READER, ENGAGEMENT, LOGIN_JS):
            self.assertNotIn("50020", read(p))


class IndexUpdateCardContract(unittest.TestCase):
    def test_update_card_markup(self):
        html = read(INDEX)
        self.assertIn("app-update", html)
        self.assertIn("app-update-install", html)


if __name__ == "__main__":
    unittest.main(verbosity=2)
