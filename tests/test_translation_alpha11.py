# -*- coding: utf-8 -*-
"""5.0.0-alpha.11 翻译 / MTU 健壮性离线回归（不启动真实服务、不访问外网）。

覆盖：
- MTU 5xx 把上游错误明细带进异常信息（不回显 token）；
- 连接拒绝 / 非 JSON / 空区域 / 非 dict 响应映射到正确异常类型；
- 过期令牌 health 判定，且错误消息不含令牌原文；
- 请求体 config 递归合并与源语言 / 目标语言透传；
- translation.py 在 MTU 不可达时清晰回退 Unavailable，响应非法映射 InvalidTranslation；
- 翻译缓存脏条目容错回归（对齐 alpha.10 口径）。
"""
from __future__ import annotations

import base64
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import requests
from PIL import Image

import mtu_bridge
import translation
from mtu_bridge import MTUInvalid, MTUUnavailable, build_request, translate_image


def _jpeg_bytes() -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (48, 64), (235, 235, 235)).save(out, "JPEG")
    return out.getvalue()


class _FakeResp:
    def __init__(self, status=200, payload=None, text="", bad_json=False):
        self.status_code = status
        self._payload = payload
        self.text = text
        self._bad_json = bad_json

    def json(self):
        if self._bad_json:
            raise ValueError("malformed json")
        if self._payload is None:
            raise ValueError("no json")
        return self._payload


class _FakeSession:
    """记录请求参数的假 session；可按队列回放响应。"""

    def __init__(self, responses):
        self._responses = list(responses)
        self.trust_env = None
        self.posts = []
        self.gets = []

    def post(self, url, json=None, headers=None, timeout=None):
        self.posts.append({"url": url, "body": json, "headers": headers})
        return self._responses.pop(0)

    def get(self, url, headers=None, timeout=None):
        self.gets.append({"url": url, "headers": headers})
        return self._responses.pop(0)

    def close(self):
        pass


class MtuErrorDetailTests(unittest.TestCase):
    def test_5xx_carries_upstream_error_message(self):
        payload = {"error": {"message": "llama-server startup failed: out-of-memory",
                             "code": "api_error"}}
        session = _FakeSession([_FakeResp(500, payload=payload)])
        with self.assertRaises(MTUUnavailable) as caught:
            translate_image(_jpeg_bytes(), base="http://127.0.0.1:8000",
                            token="secret-token-xyz", session=session)
        msg = str(caught.exception)
        self.assertIn("HTTP 500", msg)
        self.assertIn("out-of-memory", msg)
        self.assertNotIn("secret-token-xyz", msg)

    def test_5xx_non_json_body_detail(self):
        session = _FakeSession([_FakeResp(500, text="boom-500", bad_json=True)])
        with self.assertRaises(MTUUnavailable) as caught:
            translate_image(_jpeg_bytes(), base="http://127.0.0.1:8000", session=session)
        self.assertIn("boom-500", str(caught.exception))

    def test_5xx_bare_response_has_no_suffix(self):
        session = _FakeSession([_FakeResp(500, payload={"error": {}})])
        with self.assertRaises(MTUUnavailable) as caught:
            translate_image(_jpeg_bytes(), base="http://127.0.0.1:8000", session=session)
        self.assertEqual(str(caught.exception), "上游服务内部错误（HTTP 500）")

    def test_connection_refused_maps_unavailable(self):
        session = _FakeSession([])
        def _post(*args, **kwargs):
            raise requests.ConnectionError("refused")
        session.post = _post
        with self.assertRaises(MTUUnavailable):
            translate_image(_jpeg_bytes(), base="http://127.0.0.1:8000", session=session)


class MtuInvalidPayloadTests(unittest.TestCase):
    def test_empty_regions_invalid(self):
        session = _FakeSession([_FakeResp(200, payload={"regions": []})])
        with self.assertRaises(MTUInvalid):
            translate_image(_jpeg_bytes(), base="http://127.0.0.1:8000", session=session)

    def test_non_dict_payload_invalid(self):
        session = _FakeSession([_FakeResp(200, payload=[1, 2, 3])])
        with self.assertRaises(MTUInvalid):
            translate_image(_jpeg_bytes(), base="http://127.0.0.1:8000", session=session)

    def test_bad_json_invalid(self):
        session = _FakeSession([_FakeResp(200, bad_json=True)])
        with self.assertRaises(MTUInvalid):
            translate_image(_jpeg_bytes(), base="http://127.0.0.1:8000", session=session)

    def test_region_without_translation_is_skipped(self):
        payload = {"original_width": 100, "original_height": 100, "regions": [
            {"text": "abc", "translation": ""},
            {"text": "def", "translation": "译文", "minX": 10, "minY": 10,
             "maxX": 90, "maxY": 90},
        ]}
        session = _FakeSession([_FakeResp(200, payload=payload)])
        result = translate_image(_jpeg_bytes(), base="http://127.0.0.1:8000", session=session)
        self.assertEqual(len(result["lines"]), 1)
        self.assertEqual(result["lines"][0]["jp"], "def")


class MtuRequestContractTests(unittest.TestCase):
    def test_build_request_merges_config_and_language(self):
        req = build_request(
            _jpeg_bytes(), source_lang="ko", target_lang="CHS",
            translator="openai", config={"translator": {"glossary": ["약"]}})
        self.assertTrue(req["image"].startswith("data:image/jpeg;base64,"))
        self.assertEqual(req["config"]["translator"]["source_lang"], "ko")
        self.assertEqual(req["config"]["translator"]["target_lang"], "CHS")
        self.assertEqual(req["config"]["translator"]["glossary"], ["약"])
        # 默认 OCR / 检测器仍被保留
        self.assertEqual(req["config"]["ocr"]["ocr"], "48px")

    def test_post_targets_translate_json_endpoint(self):
        session = _FakeSession([_FakeResp(200, payload={
            "original_width": 100, "original_height": 100,
            "regions": [{"text": "x", "translation": "译", "minX": 1, "minY": 1,
                         "maxX": 90, "maxY": 90}]})])
        translate_image(_jpeg_bytes(), base="http://127.0.0.1:8000",
                        token="tok", session=session)
        self.assertTrue(session.posts[0]["url"].endswith("/translate/json"))
        self.assertEqual(session.posts[0]["headers"]["X-Session-Token"], "tok")


class MtuHealthTokenTests(unittest.TestCase):
    def _session_with(self, root_status, check_valid):
        root = _FakeResp(root_status, payload={"need_setup": False})
        status = _FakeResp(200, payload={"need_setup": False})
        check = _FakeResp(200, payload={"valid": check_valid})
        return _FakeSession([root, status, check])

    def test_expired_token_reported_without_echo(self):
        session = self._session_with(200, False)
        with mock.patch.object(mtu_bridge, "requests") as req_mod:
            req_mod.Session.return_value = session
            state = mtu_bridge.health("http://127.0.0.1:8000", token="expired-token-1")
        self.assertFalse(state["ok"])
        self.assertTrue(state["auth_required"])
        self.assertNotIn("expired-token-1", state["message"])

    def test_valid_token_ok(self):
        session = self._session_with(200, True)
        with mock.patch.object(mtu_bridge, "requests") as req_mod:
            req_mod.Session.return_value = session
            state = mtu_bridge.health("http://127.0.0.1:8000", token="good-token-2")
        self.assertTrue(state["ok"])
        self.assertTrue(state["authenticated"])


class TranslationFallbackTests(unittest.TestCase):
    def setUp(self):
        self.temp = Path(tempfile.mkdtemp(prefix="mj-a11-fallback-"))
        self.orig_root = translation.ROOT
        translation.ROOT = self.temp

    def tearDown(self):
        translation.ROOT = self.orig_root
        import shutil
        shutil.rmtree(self.temp, ignore_errors=True)

    def _patch_mtu(self):
        return [
            mock.patch.object(translation, "_provider", return_value="mtu"),
            mock.patch.object(translation, "_mtu_base", return_value="http://127.0.0.1:8000"),
            mock.patch.object(translation, "_key", return_value="tok"),
            mock.patch.object(translation, "_mtu_translator", return_value="openai"),
        ]

    def test_mtu_unavailable_raises_unavailable(self):
        patches = self._patch_mtu()
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        with mock.patch.object(translation.mtu_bridge, "translate_image",
                               side_effect=MTUUnavailable("connect refused")):
            with self.assertRaises(translation.Unavailable):
                translation.ask_vision(base64.b64encode(_jpeg_bytes()).decode(), "ko",
                                       "mtu:openai", provider="mtu")

    def test_mtu_invalid_maps_invalid_translation(self):
        patches = self._patch_mtu()
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        with mock.patch.object(translation.mtu_bridge, "translate_image",
                               side_effect=MTUInvalid("bad payload")):
            with self.assertRaises(translation.InvalidTranslation):
                translation.ask_vision(base64.b64encode(_jpeg_bytes()).decode(), "ko",
                                      "mtu:openai", provider="mtu")


class CacheDirtyRegressionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="mj-a11-cache-"))
        self.path = self.tmp / "page.json"

    def test_dirty_lines_skipped_valid_kept(self):
        self.path.write_text(json.dumps({"lines": [
            {"jp": "Think fast!", "zh": "快点想！", "box": [92, 19, 214, 29]},
            "not-a-dict",
            {"jp": "missing-zh"},
            {"jp": "empty-zh", "zh": "   "},
            {"jp": "Nice catch.", "zh": "接住了！", "box": None},
        ]}, ensure_ascii=False), encoding="utf-8")
        result = translation.cached_result(self.path, "en")
        self.assertIsNotNone(result)
        self.assertEqual(len(result["lines"]), 2)
        self.assertTrue(result["cached"])

    def test_all_dirty_returns_none(self):
        self.path.write_text(json.dumps({"lines": ["x", {"jp": 1, "zh": 2}]}),
                             encoding="utf-8")
        self.assertIsNone(translation.cached_result(self.path, "en"))


if __name__ == "__main__":
    unittest.main()
