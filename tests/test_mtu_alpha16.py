# -*- coding: utf-8 -*-
"""5.0.0-alpha.16 MTU 真实链路复测配套单测（离线 + 本地临时端口故障注入）。

覆盖本轮验证/加固点：
- 故障映射：500/503/401 -> MTUUnavailable；空区域 / 全空译文 / 坏 JSON / 截断 JSON
  -> MTUInvalid；连接拒绝 -> MTUUnavailable；读超时 -> MTUUnavailable 且不无限挂起；
- 不假成功：非中文（无汉字）残留在桥接层被丢弃；异常消息不泄漏 token；
- 健康缓存：不可达结果不缓存，sidecar 恢复后下次立即重新探测；MTU 不可用后失效缓存；
- 标点清洗：CJK presentation-form 兼容标点归一到标准中文标点；
- 产品链路：MTU 分支故障映射为 Unavailable/InvalidTranslation，不把桩响应当默认后端。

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

import requests
from PIL import Image

import mtu_bridge
import mtu_service
import translation
import translation_policy

#: 收集期捕获原始桥接函数；既有其它测试可能在未还原的情况下改写共享模块全局，
#: 本套件在 setUp 中恢复，避免跨用例污染。
_ORIGINAL_TRANSLATE_IMAGE = mtu_bridge.translate_image


def _jpeg_bytes(size: tuple[int, int] = (16, 16)) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", size, (120, 120, 120)).save(out, format="JPEG", quality=80)
    return out.getvalue()


def _payload(regions: list[dict]) -> dict:
    return {"original_width": 1000, "original_height": 1000, "regions": regions}


class _FaultState:
    """故障桩可变状态：按用例切换响应。"""

    def __init__(self) -> None:
        self.mode = "ok"
        self.status = 200
        self.payload: dict = {}
        self.raw_response: bytes | None = None
        self.slow_seconds = 0.0
        self.requests: list[dict] = []


class _FaultHandler(BaseHTTPRequestHandler):
    def log_message(self, *args) -> None:
        pass

    def _read_body(self) -> bytes:
        length = int(self.headers.get("Content-Length", 0) or 0)
        return self.rfile.read(length) if length else b""

    def do_GET(self) -> None:
        state: _FaultState = self.server.state  # type: ignore[attr-defined]
        state.requests.append({"method": "GET", "path": self.path})
        if state.slow_seconds:
            time.sleep(state.slow_seconds)
        self.send_response(state.status)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        if state.raw_response is not None:
            self.wfile.write(state.raw_response)
        else:
            self.wfile.write(json.dumps(state.payload, ensure_ascii=False).encode("utf-8"))

    def do_POST(self) -> None:
        state: _FaultState = self.server.state  # type: ignore[attr-defined]
        body = self._read_body()
        state.requests.append({"method": "POST", "path": self.path, "body": body})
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
# 桥接层故障映射
# --------------------------------------------------------------------------- #

class BridgeFaultMappingTests(_StubCase):
    def test_500_and_503_are_unavailable(self) -> None:
        for status in (500, 503, 504):
            self.state.status = status
            self.state.payload = {"error": {"message": "boom"}}
            with self.assertRaises(mtu_bridge.MTUUnavailable):
                mtu_bridge.translate_image(_jpeg_bytes(), base=self.base, token="x", timeout=5)

    def test_401_is_unavailable_without_token_leak(self) -> None:
        self.state.status = 401
        self.state.payload = {"detail": "unauthorized"}
        secret = "tok-leak-check-123"
        with self.assertRaises(mtu_bridge.MTUUnavailable) as ctx:
            mtu_bridge.translate_image(_jpeg_bytes(), base=self.base, token=secret, timeout=5)
        self.assertNotIn(secret, str(ctx.exception))

    def test_empty_regions_is_invalid(self) -> None:
        self.state.status = 200
        self.state.payload = _payload([])
        with self.assertRaises(mtu_bridge.MTUInvalid):
            mtu_bridge.translate_image(_jpeg_bytes(), base=self.base, timeout=5)

    def test_all_empty_translations_is_invalid(self) -> None:
        self.state.status = 200
        self.state.payload = _payload([
            {"text": "原文A", "translation": "", "translation_raw": ""},
            {"text": "原文B", "translation": None, "translation_raw": None},
        ])
        with self.assertRaises(mtu_bridge.MTUInvalid):
            mtu_bridge.translate_image(_jpeg_bytes(), base=self.base, timeout=5)

    def test_bad_json_is_invalid(self) -> None:
        self.state.status = 200
        self.state.raw_response = b"this is not json {{{"
        with self.assertRaises(mtu_bridge.MTUInvalid):
            mtu_bridge.translate_image(_jpeg_bytes(), base=self.base, timeout=5)

    def test_truncated_json_is_invalid(self) -> None:
        self.state.status = 200
        self.state.raw_response = (
            '{"regions":[{"text":"a","translation":"你好","minX":0,"minY":0,"maxX":100,'
        ).encode("utf-8")
        with self.assertRaises(mtu_bridge.MTUInvalid):
            mtu_bridge.translate_image(_jpeg_bytes(), base=self.base, timeout=5)

    def test_nonhan_residue_region_passthrough_then_cleaned(self) -> None:
        # 桥接层透传无汉字拟声词/拉丁残留；产品 clean_lines 负责丢弃（见回归用例）。
        self.state.status = 200
        self.state.payload = _payload([
            {"text": "GEHH", "translation": "geh",
             "minX": 100, "minY": 100, "maxX": 200, "maxY": 200},
            {"text": "原文", "translation": "真实译文",
             "minX": 300, "minY": 100, "maxX": 400, "maxY": 200},
        ])
        result = mtu_bridge.translate_image(_jpeg_bytes(), base=self.base, timeout=5)
        self.assertEqual(len(result["lines"]), 2)
        kept = translation.clean_lines(result["lines"], None, language="ja")
        self.assertEqual(len(kept), 1)
        self.assertEqual(kept[0]["zh"], "真实译文")

    def test_read_timeout_raises_unavailable_without_hang(self) -> None:
        self.state.status = 200
        self.state.payload = _payload([{"text": "a", "translation": "慢",
                                         "minX": 0, "minY": 0, "maxX": 100, "maxY": 100}])
        self.state.slow_seconds = 1.5
        started = time.perf_counter()
        with self.assertRaises(mtu_bridge.MTUUnavailable):
            mtu_bridge.translate_image(_jpeg_bytes(), base=self.base, timeout=0.6)
        elapsed = time.perf_counter() - started
        # 重试一次后快速失败：总耗时应远小于无上限挂起；两次读超时各 ~0.6s。
        self.assertLess(elapsed, 4.0)

    def test_connection_refused_is_unavailable(self) -> None:
        with self.assertRaises(mtu_bridge.MTUUnavailable):
            mtu_bridge.translate_image(_jpeg_bytes(), base="http://127.0.0.1:1", timeout=2)

    def test_punctuation_presentation_forms_normalized(self) -> None:
        self.state.status = 200
        self.state.payload = _payload([
            {"text": "原文", "translation": "果然︐这次很无聊︒",
             "minX": 100, "minY": 100, "maxX": 200, "maxY": 200},
        ])
        result = mtu_bridge.translate_image(_jpeg_bytes(), base=self.base, timeout=5)
        self.assertEqual(result["lines"][0]["zh"], "果然，这次很无聊。")


# --------------------------------------------------------------------------- #
# 健康缓存：不可达不缓存，恢复后立即重探
# --------------------------------------------------------------------------- #

class HealthCacheRecoveryTests(unittest.TestCase):
    def setUp(self) -> None:
        mtu_service.invalidate_cache()

    def tearDown(self) -> None:
        mtu_service.invalidate_cache()

    def test_unreachable_result_not_cached_and_recovery_reprobes(self) -> None:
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
        # 不可达结果未缓存：恢复后第二次调用重新探测，bridge.health 被调用两次。
        self.assertEqual(len(calls), 2)

    def test_failure_invalidation_drops_cached_ok(self) -> None:
        with mock.patch.object(mtu_service, "mtu_bridge") as bridge:
            bridge.health.return_value = {"ok": True, "reachable": True, "status": 200,
                                         "auth_required": False, "message": "ok"}
            mtu_service.health("http://127.0.0.1:8000", token="t", timeout=2)
            mtu_service.invalidate_cache("http://127.0.0.1:8000")
            mtu_service.health("http://127.0.0.1:8000", token="t", timeout=2)
        self.assertEqual(bridge.health.call_count, 2)


# --------------------------------------------------------------------------- #
# 产品链路：MTU 分支故障映射与回退链
# --------------------------------------------------------------------------- #

class ProductChainFaultTests(unittest.TestCase):
    def test_ask_vision_mtu_dead_port_maps_to_unavailable(self) -> None:
        encoded = base64.b64encode(_jpeg_bytes()).decode()
        with mock.patch.object(translation, "_mtu_base", return_value="http://127.0.0.1:1"), \
             mock.patch.object(translation, "_key", return_value=""):
            with self.assertRaises(translation.Unavailable):
                translation.ask_vision(encoded, "ja", "openai", provider="mtu")

    def test_mtu_failure_invalidates_health_cache(self) -> None:
        encoded = base64.b64encode(_jpeg_bytes()).decode()
        with mock.patch.object(translation, "_mtu_base", return_value="http://127.0.0.1:1"), \
             mock.patch.object(translation, "_key", return_value=""), \
             mock.patch.object(translation.mtu_service, "invalidate_cache") as invalidate, \
             mock.patch.object(translation.mtu_bridge, "translate_image",
                               side_effect=mtu_bridge.MTUUnavailable("refused")):
            with self.assertRaises(translation.Unavailable):
                translation.ask_vision(encoded, "ja", "openai", provider="mtu")
        invalidate.assert_called_once_with("http://127.0.0.1:1")

    def test_fallback_chain_order_preserves_remote_then_device(self) -> None:
        # 策略链：MTU 不可达时回退链仍保持 ollama/openai/device 顺序，不假成功。
        chain = translation_policy.provider_chain("auto", "ollama")
        self.assertEqual(chain, ["ollama", "openai", "mtu", "device"])
        mtu_first = translation_policy.provider_chain("mtu_first", "mtu")
        self.assertEqual(mtu_first, ["mtu", "ollama", "openai", "device"])


# --------------------------------------------------------------------------- #
# 译后清洗/术语表回归
# --------------------------------------------------------------------------- #

class CleanupRegressionTests(unittest.TestCase):
    def test_clean_lines_drops_nonhan_and_kana(self) -> None:
        lines = [
            {"jp": "ゴホッ", "zh": "geh", "box": [10, 10, 100, 100]},
            {"jp": "本を読む", "zh": "读书", "box": [200, 10, 300, 100]},
        ]
        kept = translation.clean_lines(lines, None, language="ja")
        self.assertEqual(len(kept), 1)
        self.assertEqual(kept[0]["zh"], "读书")

    def test_glossary_alias_substitution_is_conservative(self) -> None:
        import translation_glossary
        glossary = translation_glossary.normalize([
            {"term": "椎名", "target": "椎名", "aliases": ["椎名"], "note": "回归占位"},
        ])
        lines = [{"jp": "椎名", "zh": "椎名", "box": None}]
        out = translation_glossary.apply(lines, glossary, language="ja")
        self.assertEqual(out[0]["zh"], "椎名")


if __name__ == "__main__":
    unittest.main(verbosity=2)
