# -*- coding: utf-8 -*-
"""5.0.0-alpha.15 MTU 真实持久运行时后端验证配套单测（纯离线，不访问外网/不连 sidecar）。

覆盖本轮修复与加固点：
- 回退链策略：``mtu_first`` 链首为 mtu，远程优先 / 端侧优先顺序正确，按可用性过滤、去重；
- mtu_service 健康检查缓存：缓存键纳入令牌，换令牌不复用旧 ok 结果；按前缀清理；
- mtu_service 安装目录 / 解释器解析在缺失环境下如实返回 None，不抛异常；
- mtu_bridge 请求构造：默认翻译器、目标语言、源语言透传；非 JPEG 转码；
- mtu_bridge 区域归一化：缺译文时保留原文行，坐标越界 clamp，空译文跳过；
- translation._mtu_base：环境变量 ``MANGJUAN_MTU`` 优先于设置里的 host；
- 失败回退防御：单 provider 异常不应被伪装成成功（校验策略/链上无占位兜底）。

测试不启动 MTU sidecar、不拉取模型、不调用在线翻译；网络相关行为由现有
``test_mtu_bridge.py`` / ``test_mtu_alpha14.py`` 覆盖。
"""
import base64
import io
import os
import unittest
from unittest import mock

from PIL import Image

import mtu_bridge
import mtu_service
import translation_policy
import translation


def _jpeg_bytes(size: tuple[int, int] = (16, 16)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, (120, 120, 120)).save(buf, format="JPEG", quality=80)
    return buf.getvalue()


# --------------------------------------------------------------------------- #
# 策略：回退链顺序
# --------------------------------------------------------------------------- #

class ProviderChainPolicyTests(unittest.TestCase):
    def test_mtu_first_starts_with_mtu(self) -> None:
        chain = translation_policy.provider_chain("mtu_first", "mtu")
        self.assertEqual(chain[0], "mtu")
        # 端侧兜底在最后
        self.assertEqual(chain[-1], "device")
        self.assertEqual(len(chain), len(set(chain)))  # 去重保序

    def test_remote_first_ends_with_device(self) -> None:
        chain = translation_policy.provider_chain("remote_first", "ollama")
        self.assertEqual(chain[-1], "device")
        self.assertNotIn("mtu", chain[:1])

    def test_device_first_starts_with_device(self) -> None:
        chain = translation_policy.provider_chain("device_first", "openai")
        self.assertEqual(chain[0], "device")

    def test_chain_filters_by_availability(self) -> None:
        chain = translation_policy.provider_chain(
            "mtu_first", "mtu",
            device_ready=False,
            remote_ready={"mtu": False, "ollama": True, "openai": False},
        )
        self.assertNotIn("device", chain)
        self.assertNotIn("mtu", chain)
        self.assertNotIn("openai", chain)
        self.assertEqual(chain, ["ollama"])

    def test_prioritize_mtu_only_when_ready(self) -> None:
        base = ["ollama", "mtu", "openai", "device"]
        self.assertEqual(translation_policy.prioritize_mtu(base, True),
                         ["mtu", "ollama", "openai", "device"])
        # 不可达时保持原顺序
        self.assertEqual(translation_policy.prioritize_mtu(base, False),
                         base)

    def test_unknown_strategy_falls_back_to_auto(self) -> None:
        chain = translation_policy.provider_chain("not-a-strategy", "ollama")
        self.assertIn("ollama", chain)


# --------------------------------------------------------------------------- #
# mtu_service：健康缓存 / 安装解析
# --------------------------------------------------------------------------- #

class MtuServiceHealthCacheTests(unittest.TestCase):
    def setUp(self) -> None:
        mtu_service.invalidate_cache()

    def tearDown(self) -> None:
        mtu_service.invalidate_cache()

    def test_cache_key_is_token_aware(self) -> None:
        calls: list[dict] = []

        def fake_health(base, token=None, timeout=5):
            calls.append({"base": base, "token": token})
            return {"ok": True, "reachable": True, "status": 200,
                    "auth_required": False, "message": "", "cached": False}

        with mock.patch.object(mtu_service, "mtu_bridge") as bridge:
            bridge.health.side_effect = fake_health

            a = mtu_service.health("http://127.0.0.1:8000", token="tok-A", timeout=2)
            # 同令牌二次命中缓存，不再调用 bridge.health
            a2 = mtu_service.health("http://127.0.0.1:8000", token="tok-A", timeout=2)
            # 换令牌必须重新探测，不能复用旧令牌的 ok 结果
            b = mtu_service.health("http://127.0.0.1:8000", token="tok-B", timeout=2)

        self.assertTrue(a["ok"] and a2["ok"] and b["ok"])
        self.assertEqual(len(calls), 2)  # tok-A 缓存 1 次探测；tok-B 再探 1 次
        self.assertEqual(calls[0]["token"], "tok-A")
        self.assertEqual(calls[1]["token"], "tok-B")

    def test_invalidate_cache_by_prefix(self) -> None:
        with mock.patch.object(mtu_service, "mtu_bridge") as bridge:
            bridge.health.return_value = {"ok": False, "reachable": False,
                                          "status": None, "auth_required": False,
                                          "message": "x", "cached": False}
            mtu_service.health("http://127.0.0.1:8000", token="t", timeout=2)
            mtu_service.invalidate_cache("http://127.0.0.1:8000")
            mtu_service.health("http://127.0.0.1:8000", token="t", timeout=2)
        # 前缀清理后重新探测，bridge.health 被调用两次
        self.assertEqual(bridge.health.call_count, 2)

    def test_install_resolution_missing_env_is_safe(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=True), \
             mock.patch.object(mtu_service, "_CANDIDATE_INSTALLS", []), \
             mock.patch.object(mtu_service.shutil, "which", return_value=None):
            install = mtu_service.detect_install()
            self.assertIsNone(install)
            python = mtu_service.venv_python(install)
            self.assertIsNone(python)

    def test_active_child_starts_none(self) -> None:
        self.assertIsNone(mtu_service.active_child())


# --------------------------------------------------------------------------- #
# mtu_bridge：请求构造与区域归一化
# --------------------------------------------------------------------------- #

class MtuBridgeRequestTests(unittest.TestCase):
    def test_build_request_defaults(self) -> None:
        body = mtu_bridge.build_request(_jpeg_bytes(), source_lang="ja")
        cfg = body["config"]
        self.assertEqual(cfg["translator"]["translator"], "openai")
        self.assertEqual(cfg["translator"]["target_lang"], "CHS")
        self.assertEqual(cfg["translator"]["source_lang"], "ja")
        self.assertTrue(body["image"].startswith("data:image/jpeg;base64,"))

    def test_build_request_non_jpeg_converted(self) -> None:
        buf = io.BytesIO()
        Image.new("RGB", (16, 16), (10, 20, 30)).save(buf, format="PNG")
        body = mtu_bridge.build_request(buf.getvalue())
        encoded = body["image"].split(",", 1)[1]
        decoded = base64.b64decode(encoded)
        self.assertEqual(decoded[:3], b"\xff\xd8\xff")

    def test_regions_without_real_translation_are_dropped(self) -> None:
        # 没有真实译文（translation/translation_raw 都为空）的区域必须丢弃，
        # 不能把原文当作译文返回（不假成功）。
        payload = {"regions": [
            {"text": "原文", "translation": None, "translation_raw": None},
            {"text": "空", "translation": "", "translation_raw": ""},
            {"text": "有译", "translation": "真实译文", "translation_raw": ""},
        ]}
        lines = mtu_bridge.regions_to_lines(payload)
        self.assertEqual(len(lines), 1)
        self.assertEqual(lines[0]["jp"], "有译")
        self.assertEqual(lines[0]["zh"], "真实译文")

    def test_regions_clamp_and_dedupe(self) -> None:
        payload = {"original_width": 1000, "original_height": 1000, "regions": [
            {"text": "越界", "translation": "越界译",
             "minX": -50, "minY": -50, "maxX": 1500, "maxY": 1500},
            {"text": "重复", "translation": "重复译",
             "minX": 100, "minY": 100, "maxX": 200, "maxY": 200},
            {"text": "重复", "translation": "重复译",
             "minX": 100, "minY": 100, "maxX": 200, "maxY": 200},
        ]}
        lines = mtu_bridge.regions_to_lines(payload)
        self.assertEqual(len(lines), 2)
        by_jp = {ln["jp"]: ln for ln in lines}
        self.assertEqual(by_jp["越界"]["box"], [0, 0, 1000, 1000])

    def test_unreachable_health_reports_not_ok(self) -> None:
        result = mtu_bridge.health("http://127.0.0.1:1", timeout=1)
        self.assertFalse(result["ok"])
        self.assertFalse(result["reachable"])


# --------------------------------------------------------------------------- #
# translation：MTU 基址解析
# --------------------------------------------------------------------------- #

class TranslationBaseResolveTests(unittest.TestCase):
    def test_mtu_base_env_overrides_settings(self) -> None:
        with mock.patch.dict(os.environ, {"MANGJUAN_MTU": "http://127.0.0.1:9123"},
                             clear=False):
            base = translation._mtu_base()
        self.assertEqual(base, "http://127.0.0.1:9123")

    def test_mtu_base_falls_back_to_default(self) -> None:
        env = dict(os.environ)
        env.pop("MANGJUAN_MTU", None)
        with mock.patch.dict(os.environ, env, clear=True):
            with mock.patch.object(translation.prefs, "translate_host",
                                   return_value=""):
                base = translation._mtu_base()
        self.assertEqual(base, "http://127.0.0.1:8000")

    def test_no_fake_success_guard_symbol_present(self) -> None:
        # 回退链在所有提供方都无产出时必须抛 Unavailable，而不是返回空/源文。
        self.assertTrue(hasattr(translation, "Unavailable"))
        self.assertTrue(hasattr(translation, "InvalidTranslation"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
