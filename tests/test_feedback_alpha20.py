# -*- coding: utf-8 -*-
"""5.0.0-alpha.20 反馈 GitHub 替代与自动回退定向测试（离线打桩，不访问公网）。"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import feedback  # noqa: E402


class Base(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="mj-fb-a20-"))
        self.saved = (feedback.HOME, feedback._QUEUE_FILE, feedback._CONFIG_FILE)
        feedback.HOME = self.root
        feedback._QUEUE_FILE = self.root / "feedback-outbox.json"
        feedback._CONFIG_FILE = self.root / "feedback-config.json"
        self._env = mock.patch.dict(os.environ, {}, clear=False)
        self._env.start()
        for key in ("GH_FEEDBACK_TOKEN", "GH_FEEDBACK_REPO", "GH_FEEDBACK_LABELS"):
            os.environ.pop(key, None)
        self.orig_ntfy, self.orig_gh = feedback.send_ntfy, feedback.send_github

    def tearDown(self):
        self._env.stop()
        feedback.HOME, feedback._QUEUE_FILE, feedback._CONFIG_FILE = self.saved
        feedback.send_ntfy, feedback.send_github = self.orig_ntfy, self.orig_gh


class ChannelStatusTests(Base):
    def test_status_reports_repo_and_manual_fallback_without_token(self):
        status = feedback.channels_status()
        self.assertFalse(status["github"])
        self.assertEqual(status["github_repo"], "Lucy2025-creator/mangjuan")
        self.assertEqual(status["github_issue_new_url"],
                         "https://github.com/Lucy2025-creator/mangjuan/issues/new")
        self.assertTrue(status["manual_fallback"])
        self.assertNotIn("token", json.dumps(status).lower())

    def test_custom_repo_env(self):
        os.environ["GH_FEEDBACK_REPO"] = "someone/other-repo"
        self.assertEqual(feedback.channels_status()["github_repo"], "someone/other-repo")

    def test_bad_repo_env_falls_back(self):
        os.environ["GH_FEEDBACK_REPO"] = "not a repo!!"
        self.assertEqual(feedback.channels_status()["github_repo"], feedback.REPO)


class ManualIssueUrlTests(Base):
    def test_encoded_title_body_and_fields(self):
        record = {
            "id": "abc123", "category": "bug", "message": "翻页卡顿 & 空白",
            "contact": "user@example.com", "page": "/reader", "version": "5.0.0-alpha.20",
        }
        url = feedback.github_issue_url(record)
        self.assertTrue(url.startswith(
            "https://github.com/Lucy2025-creator/mangjuan/issues/new?"))
        self.assertIn("title=", url)
        self.assertIn("body=", url)
        # URL 中不出现未编码空格或裸中文
        self.assertNotIn(" ", url)
        self.assertNotIn("翻页卡顿", url)
        from urllib.parse import parse_qs, urlparse
        qs = parse_qs(urlparse(url).query)
        self.assertIn("翻页卡顿 & 空白", qs["body"][0])
        self.assertIn("/reader", qs["body"][0])
        self.assertIn("user@example.com", qs["body"][0])
        self.assertIn("abc123", qs["body"][0])

    def test_custom_repo_and_labels(self):
        os.environ["GH_FEEDBACK_REPO"] = "owner/repo"
        os.environ["GH_FEEDBACK_LABELS"] = "feedback,bug"
        url = feedback.github_issue_url({"id": "x", "category": "source", "message": "m"})
        self.assertIn("https://github.com/owner/repo/issues/new?", url)
        self.assertIn("labels=feedback%2Cbug", url)


class AutoFallbackTests(Base):
    def test_auto_falls_back_to_github_when_token_present(self):
        os.environ["GH_FEEDBACK_TOKEN"] = "ghp_fake_token_for_test"
        calls = {"ntfy": 0, "gh": 0}

        def ntfy(record):
            calls["ntfy"] += 1
            return False, None, "ntfy timeout: 公网渠道响应超时"

        def gh(record):
            calls["gh"] += 1
            return True, "42", "https://github.com/Lucy2025-creator/mangjuan/issues/42"

        feedback.send_ntfy, feedback.send_github = ntfy, gh
        result = feedback.submit({"category": "bug", "message": "ntfy 挂了走 GitHub"})
        self.assertTrue(result["ok"])
        self.assertEqual(result["channel"], "github")
        self.assertEqual(result["external_id"], "42")
        self.assertEqual(calls, {"ntfy": 1, "gh": 1})
        row = feedback.list_history()[0]
        self.assertEqual(row["status"], "sent")
        self.assertEqual(row["channel"], "github")
        self.assertEqual(row["external_url"],
                         "https://github.com/Lucy2025-creator/mangjuan/issues/42")

    def test_auto_both_fail_queues_auto_and_retry_uses_github(self):
        os.environ["GH_FEEDBACK_TOKEN"] = "ghp_fake_token_for_test"

        def ntfy_fail(record):
            return False, None, "ntfy connection: 公网渠道连接失败"

        def gh_fail(record):
            return False, None, "github http: HTTP 503"

        feedback.send_ntfy, feedback.send_github = ntfy_fail, gh_fail
        result = feedback.submit({"category": "source", "message": "两边都失败"})
        self.assertFalse(result["ok"])
        self.assertTrue(result["queued"])
        self.assertIn("manual_issue_url", result)
        self.assertIn("github.com/Lucy2025-creator/mangjuan/issues/new", result["manual_issue_url"])
        row = feedback.list_history()[0]
        self.assertEqual(row["status"], "pending")
        self.assertEqual(row["channel"], "auto")
        self.assertIn("GitHub 备选也失败", row["last_error"])

        feedback.send_ntfy = ntfy_fail
        feedback.send_github = lambda r: (True, "43", "https://github.com/x/issues/43")
        outcome = feedback.retry_pending()
        self.assertEqual(outcome["sent"], 1)
        self.assertEqual(outcome["failed"], 0)
        row = feedback.list_history()[0]
        self.assertEqual(row["status"], "sent")
        self.assertEqual(row["channel"], "github")
        self.assertEqual(row["retries"], 1)
        self.assertEqual(row["external_url"], "https://github.com/x/issues/43")

    def test_auto_without_token_never_calls_github(self):
        called = {"gh": 0}
        feedback.send_ntfy = lambda r: (False, None, "ntfy timeout: 超时")
        feedback.send_github = lambda r: (called.__setitem__("gh", called["gh"] + 1)
                                          or (True, "1", "u"))
        result = feedback.submit({"message": "无 token"})
        self.assertFalse(result["ok"])
        self.assertTrue(result["queued"])
        self.assertEqual(called["gh"], 0)
        self.assertEqual(feedback.list_history()[0]["channel"], "auto")

    def test_auto_ntfy_success_does_not_call_github(self):
        os.environ["GH_FEEDBACK_TOKEN"] = "ghp_fake"
        called = {"gh": 0}
        feedback.send_ntfy = lambda r: (True, "ntfy-1", None)
        feedback.send_github = lambda r: (called.__setitem__("gh", called["gh"] + 1)
                                          or (True, "1", "u"))
        result = feedback.submit({"message": "ntfy 正常"})
        self.assertTrue(result["ok"])
        self.assertEqual(result["channel"], "ntfy")
        self.assertEqual(called["gh"], 0)

    def test_explicit_ntfy_failure_does_not_try_github(self):
        os.environ["GH_FEEDBACK_TOKEN"] = "ghp_fake"
        called = {"gh": 0}
        feedback.send_ntfy = lambda r: (False, None, "ntfy timeout: 超时")
        feedback.send_github = lambda r: (called.__setitem__("gh", called["gh"] + 1)
                                          or (True, "1", "u"))
        result = feedback.submit({"message": "只走 ntfy"}, channel="ntfy")
        self.assertFalse(result["ok"])
        self.assertTrue(result["queued"])
        self.assertEqual(called["gh"], 0)
        self.assertEqual(feedback.list_history()[0]["channel"], "ntfy")

    def test_github_channel_without_token_queues(self):
        result = feedback.submit({"message": "gh 无 token"}, channel="github")
        self.assertFalse(result["ok"])
        self.assertTrue(result["queued"])
        self.assertIn("GH_FEEDBACK_TOKEN", result["error"])


class SendGithubTests(Base):
    def _resp(self, status=201, payload=None, bad_json=False):
        resp = mock.Mock(status_code=status)
        if bad_json:
            resp.json.side_effect = ValueError("bad")
        else:
            resp.json.return_value = payload or {
                "number": 9, "html_url": "https://github.com/Lucy2025-creator/mangjuan/issues/9"}
        return resp

    def test_no_token(self):
        ok, ext, detail = feedback.send_github({"id": "x", "category": "bug", "message": "m"})
        self.assertFalse(ok)
        self.assertIsNone(ext)
        self.assertIn("GH_FEEDBACK_TOKEN", detail)

    def test_post_uses_repo_env_and_no_labels_by_default(self):
        os.environ["GH_FEEDBACK_TOKEN"] = "ghp_secret"
        os.environ["GH_FEEDBACK_REPO"] = "owner/repo"
        resp = self._resp()
        with mock.patch.object(feedback.requests, "post", return_value=resp) as post:
            ok, ext, detail = feedback.send_github({
                "id": "rid1", "category": "bug", "message": "正文", "page": "/x",
                "version": "v", "contact": ""})
        self.assertTrue(ok)
        self.assertEqual(ext, "9")
        self.assertEqual(detail, "https://github.com/Lucy2025-creator/mangjuan/issues/9")
        args, kwargs = post.call_args
        self.assertIn("https://api.github.com/repos/owner/repo/issues", args[0])
        self.assertNotIn("labels", kwargs["json"])
        self.assertEqual(kwargs["headers"]["Authorization"], "Bearer ghp_secret")

    def test_labels_opt_in(self):
        os.environ["GH_FEEDBACK_TOKEN"] = "ghp_secret"
        os.environ["GH_FEEDBACK_LABELS"] = "feedback, bug"
        with mock.patch.object(feedback.requests, "post", return_value=self._resp()) as post:
            feedback.send_github({"id": "r", "category": "other", "message": "m"})
        self.assertEqual(post.call_args.kwargs["json"]["labels"], ["feedback", "bug"])

    def test_invalid_json_returns_failure(self):
        os.environ["GH_FEEDBACK_TOKEN"] = "ghp_secret"
        with mock.patch.object(feedback.requests, "post", return_value=self._resp(bad_json=True)):
            ok, ext, detail = feedback.send_github({"id": "r", "category": "other", "message": "m"})
        self.assertFalse(ok)
        self.assertIn("invalid", detail)

    def test_422_returns_http_error_without_token(self):
        os.environ["GH_FEEDBACK_TOKEN"] = "ghp_secret"
        with mock.patch.object(feedback.requests, "post", return_value=self._resp(status=422)):
            ok, _, detail = feedback.send_github({"id": "r", "category": "other", "message": "m"})
        self.assertFalse(ok)
        self.assertIn("HTTP 422", detail)
        self.assertNotIn("ghp_secret", detail)

    def test_timeout_classified(self):
        os.environ["GH_FEEDBACK_TOKEN"] = "ghp_secret"
        with mock.patch.object(feedback.requests, "post",
                               side_effect=feedback.requests.Timeout()):
            ok, _, detail = feedback.send_github({"id": "r", "category": "other", "message": "m"})
        self.assertFalse(ok)
        self.assertIn("github timeout", detail)


class HookChannelTests(Base):
    class FakeHandler:
        def __init__(self):
            self.payload = None
            self.status = None

        def json(self, payload, status=200):
            self.payload = payload
            self.status = status

    def test_post_forwards_explicit_channel(self):
        os.environ["GH_FEEDBACK_TOKEN"] = "ghp_secret"
        feedback.send_github = lambda r: (True, "11", "https://github.com/x/11")
        handler = self.FakeHandler()
        handled = feedback.handle_feedback_request(
            handler, "/api/feedback",
            {"message": "经 gh", "channel": "github"}, method="POST")
        self.assertTrue(handled)
        self.assertEqual(handler.status, 200)
        self.assertEqual(handler.payload["channel"], "github")

    def test_post_invalid_channel_normalized_auto(self):
        feedback.send_ntfy = lambda r: (True, "n1", None)
        handler = self.FakeHandler()
        feedback.handle_feedback_request(
            handler, "/api/feedback", {"message": "m", "channel": "evil"}, method="POST")
        self.assertEqual(handler.payload["channel"], "ntfy")

    def test_config_includes_manual_repo(self):
        handler = self.FakeHandler()
        feedback.handle_feedback_request(handler, "/api/feedback/config", None, method="GET")
        self.assertIn("github_issue_new_url", handler.payload["channels"])


class StaticPageTests(unittest.TestCase):
    def test_feedback_html_has_manual_github_link_and_version(self):
        html = (ROOT / "feedback.html").read_text(encoding="utf-8")
        self.assertIn('id="feedback-github-manual"', html)
        self.assertIn("github.com/Lucy2025-creator/mangjuan/issues/new", html)
        self.assertIn('content="5.0.0-alpha.20"', html)

    def test_feedback_js_builds_prefilled_issue_url(self):
        js = (ROOT / "feedback.js").read_text(encoding="utf-8")
        self.assertIn("buildManualIssueUrl", js)
        self.assertIn("/api/feedback/config", js)
        self.assertIn("manual_issue_url", js)


if __name__ == "__main__":
    unittest.main(verbosity=2)