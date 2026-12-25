# -*- coding: utf-8 -*-
"""5.0.0-alpha.18 MTU 7B 专名/假名残留：检测/有限复译/回退/术语保护/缓存加固配套单测。

覆盖：
- 质量层：连续假名/谚文片段提取、按语种残留统计；纯中文/空文本不误报；
- 桥接层：逐行残留标注与聚合；异常稳定错误码；消息不泄漏令牌；
- 术语表：规范词占位保护、短别名不做子串替换、自映射跳过、整条精确匹配优先；
- 产品层：MTU 首版残留时有限复译并取更优版本；复译失败保留首版；未翻译行不触发复译；
  复译次数可配置为 0；
- 健康缓存：不可达不缓存；失效按规范化基址精确匹配，不误删同前缀键；令牌入键。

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
import translation_glossary
import translation_quality


def _jpeg_bytes(size: tuple[int, int] = (16, 16)) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", size, (120, 120, 120)).save(out, format="JPEG", quality=80)
    return out.getvalue()


def _payload(regions: list[dict]) -> dict:
    return {"original_width": 1000, "original_height": 1000, "regions": regions}


# --------------------------------------------------------------------------- #
# 质量层：残留片段提取与统计
# --------------------------------------------------------------------------- #

class ResidueDetailTests(unittest.TestCase):
    def test_kana_runs_extracted(self) -> None:
        self.assertEqual(translation_quality.kana_runs("市营とくがわ东どうぶっ园"),
                         ["とくがわ", "どうぶっ"])
        self.assertEqual(translation_quality.kana_runs("汪汪"), [])

    def test_hangul_runs_extracted(self) -> None:
        self.assertEqual(translation_quality.hangul_runs("안녕하세요"), ["안녕하세요"])
        self.assertEqual(translation_quality.hangul_runs("你好"), [])

    def test_source_residue_detail_by_language(self) -> None:
        ja = translation_quality.source_residue_detail("ja", "市营とくがわ园")
        self.assertTrue(ja["has_residue"])
        self.assertEqual(ja["kana"], 4)
        self.assertEqual(ja["hangul"], 0)

        ko = translation_quality.source_residue_detail("ko", "책을 읽어요")
        self.assertTrue(ko["has_residue"])
        self.assertEqual(ko["hangul"], 5)

        auto = translation_quality.source_residue_detail("auto", "가와 とく")
        self.assertTrue(auto["has_residue"])
        self.assertEqual(auto["kana"], 2)
        self.assertEqual(auto["hangul"], 2)

    def test_pure_chinese_not_flagged(self) -> None:
        for text in ("这里是免费动物园。", "读书", "AlphaLink 2026 是英文名", "", "   "):
            detail = translation_quality.source_residue_detail("ja", text)
            self.assertFalse(detail["has_residue"], msg=text)
            self.assertEqual(detail["kana"], 0)
            self.assertEqual(detail["hangul"], 0)

    def test_assess_score_unchanged_by_new_helper(self) -> None:
        # 新增统计辅助不改变既有打分口径：含假名行仍记 source_residue。
        lines = [{"jp": "本を読む", "zh": "市营とくがわ园", "box": None}]
        report = translation_quality.assess(lines, language="ja", provider="mtu")
        codes = {issue["code"] for issue in report["issues"]}
        self.assertIn("source_residue", codes)


# --------------------------------------------------------------------------- #
# 桥接层：残留标注 / 聚合 / 错误码
# --------------------------------------------------------------------------- #

class BridgeAnnotationTests(unittest.TestCase):
    def test_lines_carry_residue_annotation(self) -> None:
        payload = _payload([
            {"text": "原文A", "translation": "市营とくがわ东どうぶっ园",
             "minX": 0, "minY": 0, "maxX": 100, "maxY": 100},
            {"text": "原文B", "translation": "综合咨询柜台",
             "minX": 200, "minY": 0, "maxX": 300, "maxY": 100},
        ])
        lines = mtu_bridge.regions_to_lines(payload)
        self.assertEqual(len(lines), 2)
        by_zh = {ln["zh"]: ln for ln in lines}
        contaminated = by_zh["市营とくがわ东どうぶっ园"]
        clean = by_zh["综合咨询柜台"]
        self.assertEqual(contaminated["_residue"]["kana"], 8)
        self.assertEqual(clean["_residue"]["kana"], 0)
        agg = mtu_bridge.aggregate_residue(lines)
        self.assertEqual(agg, {"kana": 8, "hangul": 0})

    def test_residue_summary_pure_statistic(self) -> None:
        summary = mtu_bridge.residue_summary("市营とくがわ园")
        self.assertEqual(summary["kana"], 4)
        self.assertEqual(summary["hangul"], 0)
        self.assertIn("とくがわ", summary["kana_runs"])


class _FaultState:
    def __init__(self) -> None:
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


class BridgeFaultCodeTests(_StubCase):
    def _translate(self, token: str = "tok-alpha18"):
        return mtu_bridge.translate_image(_jpeg_bytes(), base=self.base,
                                         token=token, timeout=5)

    def test_5xx_maps_unavailable_with_code(self) -> None:
        for status, code in ((500, "unavailable.upstream"), (503, "unavailable.upstream"),
                             (504, "unavailable.upstream"), (401, "unavailable.auth"),
                             (403, "unavailable.auth")):
            self.state.status = status
            self.state.payload = {"error": {"message": "boom"}}
            with self.assertRaises(mtu_bridge.MTUUnavailable) as ctx:
                self._translate()
            self.assertEqual(ctx.exception.code, code)

    def test_404_422_bad_json_invalid_with_code(self) -> None:
        self.state.status = 404
        with self.assertRaises(mtu_bridge.MTUInvalid) as ctx:
            self._translate()
        self.assertEqual(ctx.exception.code, "invalid.endpoint")

        self.state.status = 422
        with self.assertRaises(mtu_bridge.MTUInvalid) as ctx:
            self._translate()
        self.assertEqual(ctx.exception.code, "invalid.request")

        self.state.status = 200
        self.state.raw_response = b"not json {{{"
        with self.assertRaises(mtu_bridge.MTUInvalid) as ctx:
            self._translate()
        self.assertEqual(ctx.exception.code, "invalid.json")

    def test_empty_regions_and_empty_lines_invalid(self) -> None:
        self.state.status = 200
        self.state.payload = _payload([])
        with self.assertRaises(mtu_bridge.MTUInvalid) as ctx:
            self._translate()
        self.assertEqual(ctx.exception.code, "invalid.regions")

        self.state.payload = _payload([
            {"text": "原文", "translation": "", "translation_raw": ""},
        ])
        with self.assertRaises(mtu_bridge.MTUInvalid) as ctx:
            self._translate()
        self.assertEqual(ctx.exception.code, "invalid.empty")

    def test_token_not_leaked_in_message(self) -> None:
        secret = "tok-secret-alpha18"
        self.state.status = 401
        self.state.payload = {"detail": "unauthorized"}
        with self.assertRaises(mtu_bridge.MTUUnavailable) as ctx:
            self._translate(token=secret)
        self.assertNotIn(secret, str(ctx.exception))

    def test_meta_aggregates_residue_on_success(self) -> None:
        self.state.status = 200
        self.state.payload = _payload([
            {"text": "原文", "translation": "市营とくがわ园",
             "minX": 0, "minY": 0, "maxX": 100, "maxY": 100},
        ])
        result = self._translate()
        self.assertEqual(result["meta"]["residue"], {"kana": 4, "hangul": 0})


# --------------------------------------------------------------------------- #
# 术语表：占位保护 / 防误改
# --------------------------------------------------------------------------- #

class GlossaryProtectionTests(unittest.TestCase):
    def _glossary(self):
        return translation_glossary.normalize([
            {"term": "动物园", "target": "动物园", "aliases": [], "note": "受保护规范词"},
            {"term": "动物园区", "target": "动物园区", "aliases": ["动物"], "note": "短别名子串"},
        ])

    def test_protected_target_not_corrupted_by_overlapping_alias(self) -> None:
        glossary = self._glossary()
        lines = [{"jp": "どうぶつえん", "zh": "动物园", "box": None}]
        out = translation_glossary.apply(lines, glossary, language="ja")
        # 已有的规范词“动物园”受占位保护，不被别名“动物”二次拆改。
        self.assertEqual(out[0]["zh"], "动物园")

    def test_two_char_alias_substring_replaced(self) -> None:
        glossary = self._glossary()
        lines = [{"jp": "どうぶつ", "zh": "动物真好玩", "box": None}]
        out = translation_glossary.apply(lines, glossary, language="ja")
        self.assertEqual(out[0]["zh"], "动物园区真好玩")

    def test_whole_line_exact_match_takes_priority(self) -> None:
        glossary = translation_glossary.normalize([
            {"term": "ワンピース", "target": "海贼王", "aliases": ["航海王"]},
        ])
        lines = [{"jp": "ワンピース", "zh": "航海王", "box": [1, 2, 3, 4]}]
        out = translation_glossary.apply(lines, glossary, language="ja")
        self.assertEqual(out[0]["zh"], "海贼王")
        self.assertEqual(out[0]["box"], [1, 2, 3, 4])

    def test_self_map_alias_skipped(self) -> None:
        glossary = translation_glossary.normalize([
            {"term": "椎名", "target": "椎名", "aliases": ["椎名"]},
        ])
        lines = [{"jp": "椎名", "zh": "椎名", "box": None}]
        out = translation_glossary.apply(lines, glossary, language="ja")
        self.assertEqual(out[0]["zh"], "椎名")

    def test_single_char_alias_not_substring_replaced(self) -> None:
        glossary = translation_glossary.normalize([
            {"term": "市", "target": "市营", "aliases": ["市"]},
        ])
        lines = [{"jp": "しえん", "zh": "市民", "box": None}]
        out = translation_glossary.apply(lines, glossary, language="ja")
        # 长度 1 的别名不做子串替换；整条不相等即保留原样。
        self.assertEqual(out[0]["zh"], "市民")


# --------------------------------------------------------------------------- #
# 产品层：MTU 有限复译 / 首版保底
# --------------------------------------------------------------------------- #

def _encoded_jpeg() -> str:
    return base64.b64encode(_jpeg_bytes()).decode("ascii")


class ProductResidueRetryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.patches = [
            mock.patch.object(translation, "_mtu_base", return_value="http://127.0.0.1:8000"),
            mock.patch.object(translation, "_key", return_value="tok"),
            mock.patch.object(translation, "_mtu_translator", return_value="openai"),
        ]
        for patch in self.patches:
            patch.start()
        self.addCleanup(self._stop)

    def _stop(self) -> None:
        for patch in self.patches:
            patch.stop()

    def _invoke(self, lines):
        with mock.patch.object(translation.mtu_bridge, "translate_image",
                               return_value={"lines": lines, "meta": {}}) as bridge:
            result = translation.ask_vision(_encoded_jpeg(), "ja", "openai", provider="mtu")
        return result, bridge

    def test_retry_picks_cleaner_candidate(self) -> None:
        first = [{"jp": "ここは市営とくがわ東どうぶっ園", "zh": "这里是市营とくがわ东どうぶっ园",
                  "box": None}]
        second = [{"jp": "ここは市営とくがわ東どうぶっ園", "zh": "这里是市营东动物园",
                   "box": None}]
        with mock.patch.object(translation.mtu_bridge, "translate_image",
                               side_effect=[{"lines": first, "meta": {}},
                                            {"lines": second, "meta": {}}]) as bridge:
            result = translation.ask_vision(_encoded_jpeg(), "ja", "openai", provider="mtu")
        self.assertEqual(bridge.call_count, 2)
        self.assertEqual(result[0]["zh"], "这里是市营东动物园")

    def test_retry_failure_keeps_first_version(self) -> None:
        first = [{"jp": "ここは市営とくがわ東どうぶっ園", "zh": "这里是市营とくがわ东どうぶっ园",
                  "box": None}]
        with mock.patch.object(translation.mtu_bridge, "translate_image",
                               side_effect=[{"lines": first, "meta": {}},
                                            mtu_bridge.MTUUnavailable("transient")]) as bridge:
            result = translation.ask_vision(_encoded_jpeg(), "ja", "openai", provider="mtu")
        self.assertEqual(bridge.call_count, 2)
        self.assertEqual(result, first)  # 复译失败保留首版，不丢条、不编造

    def test_untranslated_line_does_not_trigger_retry(self) -> None:
        poor = [{"jp": "本を読む", "zh": "本を読む", "box": None}]
        result, bridge = self._invoke(poor)
        self.assertEqual(bridge.call_count, 1)
        self.assertEqual(result, poor)

    def test_retry_disabled_makes_single_call(self) -> None:
        first = [{"jp": "ここは市営とくがわ東どうぶっ園", "zh": "这里是市营とくがわ东どうぶっ园",
                  "box": None}]
        with mock.patch.object(translation, "_mtu_residue_retries", return_value=0):
            result, bridge = self._invoke(first)
        self.assertEqual(bridge.call_count, 1)
        self.assertEqual(result, first)

    def test_english_no_residue_single_call(self) -> None:
        good = [{"jp": "Read a book", "zh": "读书", "box": None}]
        result, bridge = self._invoke(good)
        self.assertEqual(bridge.call_count, 1)
        self.assertEqual(result, good)


# --------------------------------------------------------------------------- #
# 健康缓存：不可达不缓存 / 失效精确匹配 / 令牌入键
# --------------------------------------------------------------------------- #

class HealthCacheTests(unittest.TestCase):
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

    def test_invalidate_does_not_overmatch_prefix(self) -> None:
        with mock.patch.object(mtu_service, "mtu_bridge") as bridge:
            bridge.health.return_value = {"ok": True, "reachable": True, "status": 200,
                                         "auth_required": False, "message": "ok"}
            mtu_service.health("http://127.0.0.1:8000", token="t", timeout=2)
            mtu_service.health("http://127.0.0.1:8000-evil", token="t", timeout=2)
            mtu_service.invalidate_cache("http://127.0.0.1:8000")
            mtu_service.health("http://127.0.0.1:8000", token="t", timeout=2)
            mtu_service.health("http://127.0.0.1:8000-evil", token="t", timeout=2)
        # 主基址被失效重探；同前缀“8000-evil”仍命中缓存。
        calls = [c for c in bridge.health.call_args_list]
        self.assertEqual(len(calls), 3)

    def test_token_in_cache_key(self) -> None:
        with mock.patch.object(mtu_service, "mtu_bridge") as bridge:
            bridge.health.return_value = {"ok": True, "reachable": True, "status": 200,
                                         "auth_required": False, "message": "ok"}
            mtu_service.health("http://127.0.0.1:8000", token="token-a", timeout=2)
            mtu_service.health("http://127.0.0.1:8000", token="token-b", timeout=2)
        self.assertEqual(bridge.health.call_count, 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
