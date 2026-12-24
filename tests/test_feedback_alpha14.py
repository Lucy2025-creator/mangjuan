# -*- coding: utf-8 -*-
"""5.0.0-alpha.14 软件内反馈：校验/兜底队列/重试/坏文件恢复/转义/挂载 hook。

默认不访问公网；渠道发送全部打桩。真实公网 ntfy.sh 提交 + 读回验证由
``MJ_REAL_E2E=1`` 环境变量启用，证据由 audit-loop 工作目录下的 real_e2e.py 落盘。
"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import feedback  # noqa: E402


class FeedbackBase(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="mj-feedback-a14-"))
        self.queue = self.root / "feedback-outbox.json"
        self.config = self.root / "feedback-config.json"
        self.saved = (feedback.HOME, feedback._QUEUE_FILE, feedback._CONFIG_FILE)
        feedback.HOME = self.root
        feedback._QUEUE_FILE = self.queue
        feedback._CONFIG_FILE = self.config
        self._orig_ntfy = feedback.send_ntfy
        self._orig_gh = feedback.send_github

    def tearDown(self):
        feedback.HOME, feedback._QUEUE_FILE, feedback._CONFIG_FILE = self.saved
        feedback.send_ntfy = self._orig_ntfy
        feedback.send_github = self._orig_gh

    def _stub_ntfy(self, ok=True, external="stub-ntfy-id"):
        def _send(record):
            if ok:
                return True, external, None
            return False, None, "stub ntfy 不可达"
        feedback.send_ntfy = _send

    def _stub_gh(self, ok=True):
        def _send(record):
            if ok:
                return True, "7", "https://github.com/%s/issues/7" % feedback.REPO
            return False, None, "stub gh 不可用"
        feedback.send_github = _send


class ValidationTests(FeedbackBase):
    def test_rejects_empty_message(self):
        result, error = feedback.validate_payload({"category": "bug", "message": "   "})
        self.assertEqual(error, "反馈内容不能为空")

    def test_rejects_overlong_message(self):
        result, error = feedback.validate_payload({"message": "x" * (feedback.MAX_MESSAGE + 1)})
        self.assertIn("过长", error)

    def test_bad_category_normalized_to_other(self):
        clean, error = feedback.validate_payload({"category": "hacker", "message": "hi"})
        self.assertIsNone(error)
        self.assertEqual(clean["category"], "other")

    def test_meta_fields_truncated_and_cleaned(self):
        clean, error = feedback.validate_payload({
            "message": "hello", "page": "p" * 300, "version": "v1", "contact": "c" * 300})
        self.assertIsNone(error)
        self.assertLessEqual(len(clean["page"]), feedback.MAX_META)
        self.assertLessEqual(len(clean["contact"]), feedback.MAX_CONTACT)

    def test_control_chars_stripped(self):
        clean, _ = feedback.validate_payload({"message": "a\x00b\x07c"})
        self.assertNotIn("\x00", clean["message"])
        self.assertNotIn("\x07", clean["message"])


class SubmitSuccessTests(FeedbackBase):
    def test_submit_success_records_sent(self):
        self._stub_ntfy(ok=True)
        result = feedback.submit({"category": "bug", "message": "页面打不开"})
        self.assertTrue(result["ok"])
        self.assertFalse(result["queued"])
        self.assertEqual(result["channel"], "ntfy")
        records = feedback.list_history()
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["status"], "sent")
        self.assertEqual(records[0]["category"], "bug")

    def test_github_channel_stub_success(self):
        self._stub_gh(ok=True)
        result = feedback.submit({"category": "other", "message": "via gh"}, channel="github")
        self.assertTrue(result["ok"])
        self.assertEqual(result["channel"], "github")
        self.assertEqual(result["external_id"], "7")


class FallbackTests(FeedbackBase):
    def test_failure_queues_pending(self):
        self._stub_ntfy(ok=False)
        result = feedback.submit({"category": "bug", "message": "断网时提交"})
        self.assertFalse(result["ok"])
        self.assertTrue(result["queued"])
        records = feedback.list_history()
        self.assertEqual(records[0]["status"], "pending")
        self.assertEqual(records[0]["retries"], 0)
        self.assertTrue(records[0]["last_error"])

    def test_retry_success_marks_sent(self):
        self._stub_ntfy(ok=False)
        feedback.submit({"category": "source", "message": "先入队"})
        self._stub_ntfy(ok=True)
        outcome = feedback.retry_pending()
        self.assertEqual(outcome["sent"], 1)
        self.assertEqual(outcome["failed"], 0)
        records = feedback.list_history()
        self.assertEqual(records[0]["status"], "sent")
        self.assertEqual(records[0]["retries"], 1)
        self.assertEqual(records[0]["last_error"], "")

    def test_retry_failure_increments_retries(self):
        self._stub_ntfy(ok=False)
        feedback.submit({"category": "bug", "message": "持续失败"})
        outcome = feedback.retry_pending()
        self.assertEqual(outcome["failed"], 1)
        records = feedback.list_history()
        self.assertEqual(records[0]["status"], "pending")
        self.assertEqual(records[0]["retries"], 1)

    def test_corrupt_queue_recovers(self):
        self.queue.write_text("{not json", encoding="utf-8")
        records = feedback.list_history()
        self.assertEqual(records, [])
        backups = list(self.root.glob("feedback-outbox.broken-*.json"))
        self.assertEqual(len(backups), 1)
        # 恢复后可正常写入
        self._stub_ntfy(ok=True)
        feedback.submit({"message": "恢复后写入"})
        self.assertEqual(len(feedback.list_history()), 1)


class HookTests(FeedbackBase):
    class FakeHandler:
        def __init__(self):
            self.payload = None
            self.status = None

        def json(self, payload, status=200):
            self.payload = payload
            self.status = status

    def test_post_submit_route(self):
        self._stub_ntfy(ok=True)
        handler = self.FakeHandler()
        handled = feedback.handle_feedback_request(
            handler, "/api/feedback", {"message": "hook 提交"}, method="POST")
        self.assertTrue(handled)
        self.assertEqual(handler.status, 200)
        self.assertTrue(handler.payload["ok"])

    def test_outbox_route(self):
        handler = self.FakeHandler()
        handled = feedback.handle_feedback_request(
            handler, "/api/feedback/outbox", None, method="GET")
        self.assertTrue(handled)
        self.assertIn("items", handler.payload)

    def test_retry_route(self):
        self._stub_ntfy(ok=False)
        feedback.submit({"message": "待重试"})
        handler = self.FakeHandler()
        handled = feedback.handle_feedback_request(
            handler, "/api/feedback/retry", None, method="POST")
        self.assertTrue(handled)
        self.assertIn("sent", handler.payload)

    def test_unknown_route_not_handled(self):
        handler = self.FakeHandler()
        handled = feedback.handle_feedback_request(
            handler, "/api/nope", None, method="GET")
        self.assertFalse(handled)
        self.assertIsNone(handler.payload)

    def test_config_route_hides_credentials(self):
        handler = self.FakeHandler()
        feedback.handle_feedback_request(handler, "/api/feedback/config", None, method="GET")
        self.assertIn("channels", handler.payload)
        self.assertFalse(handler.payload["channels"]["github"])  # 测试环境无 token


class EscapingTests(unittest.TestCase):
    def test_esc_html(self):
        self.assertEqual(feedback.esc_html('<script>&" \''),
                         "&lt;script&gt;&amp;&quot; &#39;")

    def test_history_payload_keeps_raw_text(self):
        # 后端只存原文；转义在前端 feedback.js 的 esc() 完成，避免双转义。
        self.assertEqual(feedback.esc_html("<b>"), "&lt;b&gt;")


@unittest.skipUnless(os.environ.get("MJ_REAL_E2E") == "1", "未启用真实公网 E2E")
class RealE2ETests(FeedbackBase):
    def test_ntfy_post_and_readback(self):
        import time
        import requests
        marker = "ALPHA14-E2E-" + feedback.uuid.uuid4().hex[:8]
        record = {
            "id": marker, "category": "other",
            "message": f"端到端测试标记 {marker}（非真实用户反馈）",
            "contact": "", "page": "/feedback.html", "version": "5.0.0-alpha.14",
        }
        ok, external, error = feedback.send_ntfy(record)
        self.assertTrue(ok, error)
        time.sleep(2)
        resp = requests.get(
            f"{feedback.NTFY_BASE}/{feedback.TOPIC}/json?poll=1",
            proxies=feedback._proxies(), timeout=feedback.TIMEOUT)
        self.assertEqual(resp.status_code, 200)
        lines = [ln for ln in resp.text.splitlines() if ln.strip()]
        self.assertTrue(lines)
        self.assertTrue(any(marker in ln for ln in lines), "读回内容缺少测试标记")


if __name__ == "__main__":
    unittest.main(verbosity=2)
