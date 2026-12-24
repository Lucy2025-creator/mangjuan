# -*- coding: utf-8 -*-
"""5.0.0-alpha.17 质量保守增强 + 稳定性/回退链配套单测（离线 + 本地临时端口桩）。

覆盖：
- 高频繁→简归一：表内字一一转换；拉丁字母/数字/未收录汉字/多义分化字原样保留；
- 既有标点归一、非中文/假名残留丢弃、术语表保守替换回归；
- 故障映射：5xx/401/连接拒绝 -> MTUUnavailable；空区域/坏 JSON/截断 JSON -> MTUInvalid；
  读超时重试后有界失败，不无限挂起；异常不泄漏 token；
- 健康缓存：不可达不缓存、恢复重探、MTU 不可用后失效；产品分支故障映射。

测试不启动真实 sidecar、不拉模型、不访问外网；故障服务为本机临时端口 HTTP 桩。
"""
from __future__ import annotations

import base64
import io
import json
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

from PIL import Image

import mtu_bridge
import mtu_service
import translation
import translation_policy

_ORIGINAL_TRANSLATE_IMAGE = mtu_bridge.translate_image


def _jpeg_bytes(size: tuple[int, int] = (16, 16)) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", size, (120, 120, 120)).save(out, format="JPEG", quality=80)
    return out.getvalue()


def _payload(regions: list[dict]) -> dict:
    return {"original_width": 1000, "original_height": 1000, "regions": regions}


class _FaultState:
    def __init__(self) -> None:
        self.mode = "ok"
        self.status = 200
        self.payload: dict = {}
        self.raw_response: bytes | None = None
        self.slow_seconds = 0.0


class _FaultHandler(BaseHTTPRequestHandler):
    def log_message(self, *args) -> None:
        pass

    def _read_body(self) -> bytes:
        length = int(self.headers.get("Content-Length", 0) or 0)
        return self.rfile.read(length) if length else b""

    def do_POST(self) -> None:
        state: _FaultState = self.server.state  # type: ignore[attr-defined]
        self._read_body()
        if state.slow_seconds:
            time.sleep(state.slow_seconds)
        self.send_response(state.status)
        if state.raw_response is not None:
            data = state.raw_response
            ctype = "text/plain; charset=utf-8"
        else:
            data = json.dumps(state.payload, ensure_ascii=False).encode("utf-8")
            ctype = "application/json"
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class _StubCase(unittest.TestCase):
    def setUp(self) -> None:
        mtu_bridge.translate_image = _ORIGINAL_TRANSLATE_IMAGE
        self.state = _FaultState()
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), _FaultHandler)
        self.httpd.state = self.state  # type: ignore[attr-defined]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        self.addCleanup(self._cleanup)

    def _cleanup(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=2)


# --------------------------------------------------------------------------- #
# 质量：繁简归一 / 标点 / 残留清洗
# --------------------------------------------------------------------------- #

class SimplifiedNormalizationTests(unittest.TestCase):
    def test_direct_pairs_converted(self) -> None:
        self.assertEqual(mtu_bridge._normalize_simplified("這個人來說話"), "这个人来说话")
        self.assertEqual(mtu_bridge._normalize_simplified("貓營免費動物園"), "猫营免费动物园")
        self.assertEqual(mtu_bridge._normalize_simplified("這麵館的飯菜很貴"), "这面馆的饭菜很贵")

    def test_latin_digits_and_unrecorded_han_untouched(self) -> None:
        self.assertEqual(mtu_bridge._normalize_simplified("AlphaLink 2026"), "AlphaLink 2026")
        self.assertEqual(mtu_bridge._normalize_simplified("WHAM! 嘭！"), "WHAM! 嘭！")
        # 未收录汉字保持原样，不做臆测转换。
        self.assertEqual(mtu_bridge._normalize_simplified("无法确认"), "无法确认")

    def test_ambiguous_meaning_chars_not_converted(self) -> None:
        # 多义/按语境分化字未收录，必须原样保留，避免误改。
        for ch in ("後", "髮", "餘", "著", "隻", "係", "鬆"):
            self.assertEqual(mtu_bridge._normalize_simplified(ch), ch)

    def test_clean_text_retains_punctuation_and_keeps_english(self) -> None:
        cleaned = mtu_bridge._clean_translation_text("果然︐這次很無聊︒Link 123")
        self.assertEqual(cleaned, "果然，这次很无聊。Link 123")

    def test_no_double_normalization_breaks_simplified(self) -> None:
        text = "这个已经是简体中文，数字 123，英文 OK。"
        self.assertEqual(mtu_bridge._normalize_simplified(text), text)


class ResidueAndGlossaryRegressionTests(unittest.TestCase):
    def test_clean_lines_drops_nonhan_and_kana(self) -> None:
        lines = [
            {"jp": "ゴホッ", "zh": "geh", "box": [10, 10, 100, 100]},
            {"jp": "本を読む", "zh": "读书", "box": [200, 10, 300, 100]},
            {"jp": "とくがわ", "zh": "市营とくがわ园", "box": [300, 10, 400, 100]},
        ]
        kept = translation.clean_lines(lines, None, language="ja")
        self.assertEqual(len(kept), 1)
        self.assertEqual(kept[0]["zh"], "读书")

    def test_glossary_alias_substitution_conservative(self) -> None:
        import translation_glossary
        glossary = translation_glossary.normalize([
            {"term": "椎名", "target": "椎名", "aliases": ["椎名"], "note": "回归占位"},
        ])
        lines = [{"jp": "椎名", "zh": "椎名", "box": None}]
        out = translation_glossary.apply(lines, glossary, language="ja")
        self.assertEqual(out[0]["zh"], "椎名")


# --------------------------------------------------------------------------- #
# 故障映射 / 健康缓存 / 产品链路
# --------------------------------------------------------------------------- #

class BridgeFaultMappingTests(_StubCase):
    def test_500_503_401_unavailable(self) -> None:
        for status in (500, 503, 504, 401):
            self.state.status = status
            self.state.payload = {"error": {"message": "boom"}}
            with self.assertRaises(mtu_bridge.MTUUnavailable):
                mtu_bridge.translate_image(_jpeg_bytes(), base=self.base, token="x", timeout=5)

    def test_empty_regions_and_bad_json_invalid(self) -> None:
        self.state.status = 200
        self.state.payload = _payload([])
        with self.assertRaises(mtu_bridge.MTUInvalid):
            mtu_bridge.translate_image(_jpeg_bytes(), base=self.base, timeout=5)
        self.state.raw_response = b"not json {{{"
        with self.assertRaises(mtu_bridge.MTUInvalid):
            mtu_bridge.translate_image(_jpeg_bytes(), base=self.base, timeout=5)

    def test_truncated_json_invalid(self) -> None:
        self.state.status = 200
        self.state.raw_response = (
            '{"regions":[{"text":"a","translation":"你好","minX":0,"minY":0,"maxX":100,'
        ).encode("utf-8")
        with self.assertRaises(mtu_bridge.MTUInvalid):
            mtu_bridge.translate_image(_jpeg_bytes(), base=self.base, timeout=5)

    def test_timeout_bounded_and_no_token_leak(self) -> None:
        self.state.status = 200
        self.state.payload = _payload([{"text": "慢", "translation": "慢",
                                        "minX": 0, "minY": 0, "maxX": 100, "maxY": 100}])
        self.state.slow_seconds = 1.5
        secret = "tok-leak-17"
        started = time.perf_counter()
        with self.assertRaises(mtu_bridge.MTUUnavailable) as ctx:
            mtu_bridge.translate_image(_jpeg_bytes(), base=self.base, token=secret, timeout=0.6)
        self.assertLess(time.perf_counter() - started, 4.0)
        self.assertNotIn(secret, str(ctx.exception))

    def test_connection_refused_unavailable(self) -> None:
        with self.assertRaises(mtu_bridge.MTUUnavailable):
            mtu_bridge.translate_image(_jpeg_bytes(), base="http://127.0.0.1:1", timeout=2)


class HealthCacheRecoveryTests(unittest.TestCase):
    def setUp(self) -> None:
        mtu_service.invalidate_cache()

    def tearDown(self) -> None:
        mtu_service.invalidate_cache()

    def test_unreachable_not_cached_and_recovery_reprobes(self) -> None:
        calls: list[dict] = []

        def probe(base, token=None, timeout=5):
            calls.append({"base": base, "token": token})
            if len(calls) == 1:
                return {"ok": False, "reachable": False, "status": None,
                        "auth_required": False, "message": "refused"}
            return {"ok": True, "reachable": True, "status": 200,
                    "auth_required": False, "message": "ok"}

        with mock.patch.object(mtu_service, "mtu_bridge") as bridge:
            bridge.health.side_effect = probe
            first = mtu_service.health("http://127.0.0.1:8000", token="t", timeout=2)
            second = mtu_service.health("http://127.0.0.1:8000", token="t", timeout=2)
        self.assertFalse(first["ok"])
        self.assertTrue(second["ok"])
        self.assertEqual(len(calls), 2)

    def test_invalidate_drops_cached_ok(self) -> None:
        with mock.patch.object(mtu_service, "mtu_bridge") as bridge:
            bridge.health.return_value = {"ok": True, "reachable": True, "status": 200,
                                         "auth_required": False, "message": "ok"}
            mtu_service.health("http://127.0.0.1:8000", token="t", timeout=2)
            mtu_service.invalidate_cache("http://127.0.0.1:8000")
            mtu_service.health("http://127.0.0.1:8000", token="t", timeout=2)
        self.assertEqual(bridge.health.call_count, 2)


class ProductChainFaultTests(unittest.TestCase):
    def test_dead_port_maps_to_unavailable(self) -> None:
        encoded = base64.b64encode(_jpeg_bytes()).decode()
        with mock.patch.object(translation, "_mtu_base", return_value="http://127.0.0.1:1"), \
             mock.patch.object(translation, "_key", return_value=""):
            with self.assertRaises(translation.Unavailable):
                translation.ask_vision(encoded, "ja", "openai", provider="mtu")

    def test_invalid_json_maps_to_invalid_translation(self) -> None:
        encoded = base64.b64encode(_jpeg_bytes()).decode()
        with mock.patch.object(translation.mtu_bridge, "translate_image",
                               side_effect=mtu_bridge.MTUInvalid("响应缺少 regions")):
            with self.assertRaises(translation.InvalidTranslation):
                translation.ask_vision(encoded, "ja", "openai", provider="mtu")

    def test_unavailable_invalidates_health_cache(self) -> None:
        encoded = base64.b64encode(_jpeg_bytes()).decode()
        with mock.patch.object(translation, "_mtu_base", return_value="http://127.0.0.1:1"), \
             mock.patch.object(translation, "_key", return_value=""), \
             mock.patch.object(translation.mtu_service, "invalidate_cache") as invalidate, \
             mock.patch.object(translation.mtu_bridge, "translate_image",
                               side_effect=mtu_bridge.MTUUnavailable("refused")):
            with self.assertRaises(translation.Unavailable):
                translation.ask_vision(encoded, "ja", "openai", provider="mtu")
        invalidate.assert_called_once_with("http://127.0.0.1:1")

    def test_fallback_chain_order_preserved(self) -> None:
        chain = translation_policy.provider_chain("auto", "ollama")
        self.assertEqual(chain, ["ollama", "openai", "mtu", "device"])
        mtu_first = translation_policy.provider_chain("mtu_first", "mtu")
        self.assertEqual(mtu_first, ["mtu", "ollama", "openai", "device"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
