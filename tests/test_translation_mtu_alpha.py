"""翻译后端升级（Manga Translator UI 兼容桥接）的集成单测。

只测试漫卷侧接线：设置白名单、健康探测、调用契约、异常映射、缓存键区分与
跳过 Google 二次改写；MTU HTTP 协议本身由 tests/test_mtu_bridge.py 覆盖。
所有用例使用临时目录/小图/伪响应，不访问外网。
"""
from __future__ import annotations

import base64
import io
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

import mtu_bridge
import settings as prefs
import translation


def _jpeg_bytes():
    output = io.BytesIO()
    Image.new("RGB", (60, 80), (240, 240, 240)).save(output, "JPEG")
    return output.getvalue()


class MtuSettingsTests(unittest.TestCase):
    def setUp(self):
        self.temp = Path(tempfile.mkdtemp(prefix="mj-mtu-settings-"))
        self.orig_file, self.orig_root = prefs.FILE, prefs.ROOT
        prefs.ROOT = self.temp
        prefs.FILE = self.temp / "settings.json"

    def tearDown(self):
        prefs.FILE, prefs.ROOT = self.orig_file, self.orig_root
        shutil.rmtree(self.temp, ignore_errors=True)

    def test_provider_mtu_allowed_with_default_host(self):
        prefs.save({"translate": {"provider": "mtu", "host": ""}})
        data = prefs.load()["translate"]
        self.assertEqual(data["provider"], "mtu")
        self.assertEqual(data["host"], prefs.MTU_DEFAULT_HOST)

    def test_provider_mtu_custom_host_and_token_preserved(self):
        prefs.save({"translate": {"provider": "mtu", "host": "http://192.168.1.9:8000/",
                                  "model": "sakura", "api_key": "session-token"}})
        data = prefs.load()["translate"]
        self.assertEqual(data["host"], "http://192.168.1.9:8000")
        self.assertEqual(data["model"], "sakura")
        self.assertEqual(data["api_key"], "session-token")
        self.assertEqual(prefs.translate_provider(), "mtu")


class _MtuBase(unittest.TestCase):
    def setUp(self):
        self.temp = Path(tempfile.mkdtemp(prefix="mj-mtu-trans-"))
        self.orig_root = translation.ROOT
        translation.ROOT = self.temp
        self.jpeg = _jpeg_bytes()
        self.encoded = base64.b64encode(self.jpeg).decode("ascii")

    def tearDown(self):
        translation.ROOT = self.orig_root
        shutil.rmtree(self.temp, ignore_errors=True)


class MtuModelStatusTests(_MtuBase):
    def setUp(self):
        super().setUp()
        self.provider = mock.patch.object(translation, "_provider", return_value="mtu")
        self.provider.start()
        self.addCleanup(self.provider.stop)

    def test_health_ok_returns_mtu_model(self):
        with mock.patch.object(translation, "_key", return_value=""), \
             mock.patch.object(translation, "_mtu_base", return_value="http://127.0.0.1:8000"), \
             mock.patch.object(translation, "_mtu_translator", return_value="openai"), \
             mock.patch.object(translation.mtu_bridge, "health",
                               return_value={"ok": True, "auth_required": False}) as health:
            models = translation.model_status()
        self.assertEqual(models, ["mtu:openai"])
        health.assert_called_once_with("http://127.0.0.1:8000", token="", timeout=5)

    def test_auth_required_without_token_is_unavailable(self):
        with mock.patch.object(translation, "_key", return_value=""), \
             mock.patch.object(translation, "_mtu_base", return_value="http://mtu.local:8000"), \
             mock.patch.object(translation.mtu_bridge, "health",
                               return_value={"ok": True, "auth_required": True}):
            with self.assertRaises(translation.Unavailable) as caught:
                translation.model_status()
        self.assertIn("会话令牌", str(caught.exception))

    def test_auth_required_with_token_is_ok(self):
        with mock.patch.object(translation, "_key", return_value="tok-123"), \
             mock.patch.object(translation, "_mtu_base", return_value="http://mtu.local:8000"), \
             mock.patch.object(translation, "_mtu_translator", return_value="sakura"), \
             mock.patch.object(translation.mtu_bridge, "health",
                               return_value={"ok": True, "auth_required": True}) as health:
            self.assertEqual(translation.model_status(), ["mtu:sakura"])
        health.assert_called_once_with("http://mtu.local:8000", token="tok-123", timeout=5)

    def test_unreachable_is_unavailable(self):
        with mock.patch.object(translation, "_key", return_value=""), \
             mock.patch.object(translation, "_mtu_base", return_value="http://mtu.local:8000"), \
             mock.patch.object(translation.mtu_bridge, "health",
                               return_value={"ok": False, "message": "连接被拒绝"}):
            with self.assertRaises(translation.Unavailable) as caught:
                translation.model_status()
        self.assertIn("连接被拒绝", str(caught.exception))


class MtuAskVisionTests(_MtuBase):
    def setUp(self):
        super().setUp()
        self.provider = mock.patch.object(translation, "_provider", return_value="mtu")
        self.provider.start()
        self.addCleanup(self.provider.stop)

    def test_ask_vision_contract_and_lines(self):
        upstream_lines = [{"jp": "本を読む", "zh": "读书", "box": [100, 100, 500, 500]}]
        with mock.patch.object(translation, "_key", return_value="tok"), \
             mock.patch.object(translation, "_mtu_base", return_value="http://mtu.local:8000"), \
             mock.patch.object(translation, "_mtu_translator", return_value="openai"), \
             mock.patch.object(translation.mtu_bridge, "translate_image",
                               return_value={"lines": upstream_lines, "meta": {}}) as call:
            lines = translation.ask_vision(self.encoded, "ja", "mtu:openai")
        self.assertEqual(lines, upstream_lines)
        args, kwargs = call.call_args
        self.assertEqual(args[0], self.jpeg)
        self.assertEqual(kwargs["base"], "http://mtu.local:8000")
        self.assertEqual(kwargs["token"], "tok")
        self.assertEqual(kwargs["source_lang"], "ja")
        self.assertEqual(kwargs["target_lang"], "CHS")
        self.assertEqual(kwargs["translator"], "openai")

    def test_auto_language_passed_as_auto(self):
        with mock.patch.object(translation, "_key", return_value=""), \
             mock.patch.object(translation, "_mtu_base", return_value="http://mtu.local:8000"), \
             mock.patch.object(translation, "_mtu_translator", return_value="openai"), \
             mock.patch.object(translation.mtu_bridge, "translate_image",
                               return_value={"lines": [], "meta": {}}) as call:
            translation.ask_vision(self.encoded, "auto", "mtu:openai")
        self.assertEqual(call.call_args.kwargs["source_lang"], "auto")

    def test_unavailable_and_invalid_errors_mapped(self):
        common = [mock.patch.object(translation, "_key", return_value=""),
                  mock.patch.object(translation, "_mtu_base", return_value="http://mtu.local:8000"),
                  mock.patch.object(translation, "_mtu_translator", return_value="openai")]
        for patch in common:
            patch.start()
            self.addCleanup(patch.stop)
        with mock.patch.object(translation.mtu_bridge, "translate_image",
                               side_effect=mtu_bridge.MTUUnavailable("HTTP 401 会话无效")):
            with self.assertRaises(translation.Unavailable):
                translation.ask_vision(self.encoded, "ja", "mtu:openai")
        with mock.patch.object(translation.mtu_bridge, "translate_image",
                               side_effect=mtu_bridge.MTUInvalid("响应缺少 regions")):
            with self.assertRaises(translation.InvalidTranslation):
                translation.ask_vision(self.encoded, "ja", "mtu:openai")
        with mock.patch.object(translation.mtu_bridge, "translate_image",
                               side_effect=mtu_bridge.MTUError("boom")):
            with self.assertRaises(translation.InvalidTranslation):
                translation.ask_vision(self.encoded, "ja", "mtu:openai")


class MtuCacheAndFlowTests(_MtuBase):
    def test_cache_key_differs_by_server_and_translator(self):
        with mock.patch.object(translation, "_provider", return_value="mtu"), \
             mock.patch.object(translation, "_mtu_base", return_value="http://a:8000"), \
             mock.patch.object(translation, "_mtu_translator", return_value="openai"):
            first = translation.cache_path_for("k" * 32, 1, None, "ja")
        with mock.patch.object(translation, "_provider", return_value="mtu"), \
             mock.patch.object(translation, "_mtu_base", return_value="http://b:8000"), \
             mock.patch.object(translation, "_mtu_translator", return_value="openai"):
            other_server = translation.cache_path_for("k" * 32, 1, None, "ja")
        with mock.patch.object(translation, "_provider", return_value="mtu"), \
             mock.patch.object(translation, "_mtu_base", return_value="http://a:8000"), \
             mock.patch.object(translation, "_mtu_translator", return_value="sakura"):
            other_translator = translation.cache_path_for("k" * 32, 1, None, "ja")
        self.assertNotEqual(first, other_server)
        self.assertNotEqual(first, other_translator)

    def test_translate_mtu_skips_google_polish_and_caches(self):
        raw_lines = [{"jp": "本を読む", "zh": "读书", "box": [100, 100, 500, 500]}]
        with mock.patch.object(translation, "_provider", return_value="mtu"), \
             mock.patch.object(translation, "_key", return_value=""), \
             mock.patch.object(translation, "_mtu_base", return_value="http://mtu.local:8000"), \
             mock.patch.object(translation, "_mtu_translator", return_value="openai"), \
             mock.patch.object(translation, "ensure_model", return_value=["mtu:openai"]), \
             mock.patch.object(translation.reading, "archive_path", return_value=None), \
             mock.patch.object(translation.reading, "image", return_value=("image/jpeg", self.jpeg)), \
             mock.patch.object(translation.mtu_bridge, "translate_image",
                               return_value={"lines": raw_lines, "meta": {}}) as bridge_call, \
             mock.patch.object(translation, "google_polish",
                               side_effect=AssertionError("MTU 译文不应被 Google 二次改写")):
            first = translation.translate("k" * 32, 0, language="ja")
            second = translation.translate("k" * 32, 0, language="ja")
        self.assertEqual(bridge_call.call_count, 1)
        self.assertFalse(first.get("cached"))
        self.assertEqual(first["model"], "mtu:openai")
        self.assertEqual(first["lines"][0]["zh"], "读书")
        self.assertEqual(first["lines"][0]["box"], [100, 100, 500, 500])
        self.assertTrue(second.get("cached"))
        self.assertEqual(second["lines"][0]["zh"], "读书")


if __name__ == "__main__":
    unittest.main()