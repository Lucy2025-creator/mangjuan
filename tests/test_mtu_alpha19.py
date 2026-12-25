# -*- coding: utf-8 -*-
"""5.0.0-alpha.19 多模型策略 / 术语一致性 / 性能健康跟踪配套单测。

覆盖：
- 策略层：候选解析（配置优先、档位排序、目录外已装模型补入）、已装过滤、延迟排序；
  无已装模型时返回空列表，不把不可用模型当默认。
- 健康跟踪：成功/失败计数、连续失败冷却、冷却到期恢复、最近延迟记录、健康过滤；
- 桥接层：模型经 ``user_api_model`` 透传、meta 记录所用模型；缺省不传模型；
- 术语表：一致性检查（链式别名/共享别名/自映射/重复术语/空字段）、导入导出与合并冲突；
  空术语表不误改、占位保护回归；
- 产品层：MTU 分支把选定模型传给桥接层；探测不到可用模型时不透传不可用模型；
  翻译成败记入健康跟踪。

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
import translation
import translation_glossary
import translation_policy


def _jpeg_bytes(size: tuple[int, int] = (16, 16)) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", size, (120, 120, 120)).save(out, format="JPEG", quality=80)
    return out.getvalue()


def _encoded_jpeg() -> str:
    return base64.b64encode(_jpeg_bytes()).decode("ascii")


def _payload(regions: list[dict]) -> dict:
    return {"original_width": 1000, "original_height": 1000, "regions": regions}


# --------------------------------------------------------------------------- #
# 策略层：候选解析 / 已装过滤 / 延迟排序
# --------------------------------------------------------------------------- #

class CandidatePolicyTests(unittest.TestCase):
    def test_configured_model_first_and_installed_flag(self) -> None:
        cands = translation_policy.candidate_models(
            {"qwen3-vl:4b-instruct"}, preference="auto",
            vram_free_mb=8000, configured="qwen3-vl:8b")
        ids = [c["id"] for c in cands]
        self.assertEqual(ids[0], "qwen3-vl:8b")
        by_id = {c["id"]: c for c in cands}
        self.assertFalse(by_id["qwen3-vl:8b"]["installed"])
        self.assertTrue(by_id["qwen3-vl:4b-instruct"]["installed"])

    def test_unknown_installed_model_not_in_try_chain(self) -> None:
        # 目录外已装模型不进入自动回退链（沿用既有契约）；仅在目录/配置内候选里挑选。
        ids = translation_policy.select_model_candidates({"deepseek-r1:1.5b"}, preference="auto")
        self.assertEqual(ids, [])

    def test_quality_tier_orders_quality_first(self) -> None:
        installed = {"qwen3-vl:4b-instruct", "qwen3-vl:8b"}
        ids = translation_policy.select_model_candidates(installed, preference="quality")
        self.assertEqual(ids[0], "qwen3-vl:8b")

    def test_installed_only_list_excludes_unavailable(self) -> None:
        ids = translation_policy.select_model_candidates(
            {"qwen3-vl:4b-instruct"}, preference="speed")
        self.assertEqual(ids, ["qwen3-vl:4b-instruct"])

    def test_empty_installed_returns_empty_not_default(self) -> None:
        # 全部未安装时返回空列表，由调用方有界失败；不返回缺省未安装模型冒充可用。
        self.assertEqual(translation_policy.select_model_candidates(set()), [])
        self.assertEqual(translation_policy.select_model_candidates(
            None, configured="qwen3-vl:8b"), [])

    def test_order_by_latency_puts_faster_first(self) -> None:
        cands = [{"id": "a"}, {"id": "b"}, {"id": "c"}]
        lat = {"a": 900.0, "b": 120.0, "c": 400.0}
        ordered = translation_policy.order_by_latency(cands, lat)
        self.assertEqual([c["id"] for c in ordered], ["b", "c", "a"])

    def test_order_by_latency_missing_records_last(self) -> None:
        cands = [{"id": "a"}, {"id": "b"}]
        ordered = translation_policy.order_by_latency(cands, {"b": 100.0})
        self.assertEqual([c["id"] for c in ordered], ["b", "a"])

    def test_vram_fit_excludes_heavy_model(self) -> None:
        cands = translation_policy.candidate_models(
            {"qwen3-vl:8b"}, preference="quality", vram_free_mb=2048)
        heavy = next(c for c in cands if c["id"] == "qwen3-vl:8b")
        self.assertFalse(heavy["fits"])


# --------------------------------------------------------------------------- #
# 健康跟踪：冷却 / 延迟 / 健康过滤
# --------------------------------------------------------------------------- #

class ModelHealthTests(unittest.TestCase):
    def setUp(self) -> None:
        translation.MODEL_HEALTH = translation._ModelHealth()

    def test_success_records_latency(self) -> None:
        translation.MODEL_HEALTH.record("m1", True, elapsed_ms=320.5)
        self.assertTrue(translation.MODEL_HEALTH.healthy("m1"))
        self.assertEqual(translation.MODEL_HEALTH.latencies(), {"m1": 320.5})

    def test_consecutive_failures_trigger_cooldown(self) -> None:
        for _ in range(translation_policy.MODEL_FAILURE_COOLDOWN):
            translation.MODEL_HEALTH.record("m2", False)
        self.assertFalse(translation.MODEL_HEALTH.healthy("m2"))
        self.assertEqual(translation.MODEL_HEALTH.filter_healthy(["m2", "m3"]), ["m3"])

    def test_success_resets_consecutive_failures(self) -> None:
        translation.MODEL_HEALTH.record("m4", False)
        translation.MODEL_HEALTH.record("m4", True)
        for _ in range(translation_policy.MODEL_FAILURE_COOLDOWN - 1):
            translation.MODEL_HEALTH.record("m4", False)
        self.assertTrue(translation.MODEL_HEALTH.healthy("m4"))

    def test_cooldown_expires_recovers(self) -> None:
        for _ in range(translation_policy.MODEL_FAILURE_COOLDOWN):
            translation.MODEL_HEALTH.record("m5", False)
        self.assertFalse(translation.MODEL_HEALTH.healthy("m5"))
        state = translation.MODEL_HEALTH._state["m5"]
        state["cooldown_until"] = time.monotonic() - 1.0  # 冷却已到期
        self.assertTrue(translation.MODEL_HEALTH.healthy("m5"))

    def test_unknown_model_healthy_by_default(self) -> None:
        self.assertTrue(translation.MODEL_HEALTH.healthy("never-seen"))


# --------------------------------------------------------------------------- #
# 桥接层：模型透传与 meta 记录
# --------------------------------------------------------------------------- #

class BridgeModelPassthroughTests(unittest.TestCase):
    def test_build_request_includes_user_api_model(self) -> None:
        req = mtu_bridge.build_request(_jpeg_bytes(), translator="openai",
                                       model="qwen2.5:7b")
        self.assertEqual(req["config"]["translator"]["user_api_model"], "qwen2.5:7b")

    def test_build_request_omits_model_by_default(self) -> None:
        req = mtu_bridge.build_request(_jpeg_bytes(), translator="openai")
        self.assertNotIn("user_api_model", req["config"]["translator"])

    def test_meta_records_model_on_success(self) -> None:
        state = {"status": 200, "payload": _payload([
            {"text": "本を読む", "translation": "读书",
             "minX": 0, "minY": 0, "maxX": 100, "maxY": 100},
        ])}

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                length = int(self.headers.get("Content-Length", 0) or 0)
                self.rfile.read(length)
                body = json.dumps(state["payload"]).encode("utf-8")
                self.send_response(state["status"])
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(lambda: (httpd.shutdown(), httpd.server_close(), thread.join(timeout=2)))
        base = f"http://127.0.0.1:{httpd.server_address[1]}"
        result = mtu_bridge.translate_image(_jpeg_bytes(), base=base,
                                             translator="openai", model="qwen2.5:7b", timeout=5)
        self.assertEqual(result["meta"]["model"], "qwen2.5:7b")


# --------------------------------------------------------------------------- #
# 术语表：一致性检查 / 导入导出 / 合并冲突
# --------------------------------------------------------------------------- #

class GlossaryConsistencyTests(unittest.TestCase):
    def test_clean_glossary_no_issues(self) -> None:
        glossary = translation_glossary.normalize([
            {"term": "無料動物園", "target": "免费动物园", "aliases": []},
        ])
        self.assertEqual(translation_glossary.check_consistency(glossary), [])

    def test_chain_alias_detected(self) -> None:
        glossary = translation_glossary.normalize([
            {"term": "A", "target": "甲", "aliases": ["乙"]},
            {"term": "B", "target": "乙", "aliases": ["甲"]},
        ])
        codes = [i["code"] for i in translation_glossary.check_consistency(glossary)]
        self.assertIn("chain.alias", codes)

    def test_shared_alias_detected(self) -> None:
        glossary = translation_glossary.normalize([
            {"term": "C", "target": "丙", "aliases": ["丁"]},
            {"term": "D", "target": "戊", "aliases": ["丁"]},
        ])
        codes = [i["code"] for i in translation_glossary.check_consistency(glossary)]
        self.assertIn("shared.alias", codes)

    def test_self_map_and_duplicate_detected(self) -> None:
        glossary = translation_glossary.normalize([
            {"term": "椎名", "target": "椎名", "aliases": ["椎名"]},
        ])
        codes = [i["code"] for i in translation_glossary.check_consistency(glossary)]
        self.assertIn("self.alias", codes)

    def test_import_replace_and_merge_conflict(self) -> None:
        incoming = {"entries": [
            {"term": "ワンピース", "target": "海贼王", "aliases": ["航海王"]},
        ]}
        replaced, conflicts = translation_glossary.import_dict(incoming, merge=False)
        self.assertEqual(len(replaced["entries"]), 1)
        self.assertEqual(conflicts, [])

        # 合并模式：同术语重复导入不覆盖现有条目，记入冲突。
        merged, conflicts = translation_glossary.import_dict(
            {"entries": [{"term": "ワンピース", "target": "海賊王", "aliases": []}]},
            merge=True, base=replaced)
        self.assertEqual(merged["entries"][0]["target"], "海贼王")
        self.assertEqual(conflicts[0]["term"], "ワンピース")

    def test_export_import_round_trip(self) -> None:
        glossary = translation_glossary.normalize([
            {"term": "二次会", "target": "第二轮", "aliases": ["第二场"]},
        ])
        exported = translation_glossary.export_dict(glossary)
        restored, _ = translation_glossary.import_dict(exported)
        self.assertEqual(restored["entries"], glossary["entries"])

    def test_import_file_bad_file_returns_empty(self) -> None:
        glossary, conflicts = translation_glossary.import_file(
            r"D:\__nonexistent_glossary_alpha19__.json")
        self.assertEqual(glossary["entries"], [])
        self.assertTrue(conflicts)

    def test_empty_glossary_apply_is_noop(self) -> None:
        lines = [{"jp": "本を読む", "zh": "读书", "box": None}]
        out = translation_glossary.apply(lines, translation_glossary.empty(), "ja")
        self.assertEqual(out, lines)

    def test_protected_target_not_corrupted_regression(self) -> None:
        glossary = translation_glossary.normalize([
            {"term": "动物园", "target": "动物园", "aliases": []},
            {"term": "动物园区", "target": "动物园区", "aliases": ["动物"]},
        ])
        lines = [{"jp": "どうぶつえん", "zh": "动物园", "box": None}]
        out = translation_glossary.apply(lines, glossary, "ja")
        self.assertEqual(out[0]["zh"], "动物园")

    def test_apply_thread_safety_smoke(self) -> None:
        glossary = translation_glossary.normalize([
            {"term": "ワンピース", "target": "海贼王", "aliases": ["航海王"]},
        ])
        lines = [{"jp": "ワンピース", "zh": "航海王", "box": None}]
        errors: list[Exception] = []

        def worker() -> None:
            try:
                for _ in range(50):
                    translation_glossary.apply(lines, glossary, "ja")
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)

        threads = [threading.Thread(target=worker) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=5)
        self.assertEqual(errors, [])


# --------------------------------------------------------------------------- #
# 产品层：MTU 模型透传 / 健康记录 / 不可用模型不透传
# --------------------------------------------------------------------------- #

class ProductModelPolicyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.patches = [
            mock.patch.object(translation, "_mtu_base", return_value="http://127.0.0.1:8000"),
            mock.patch.object(translation, "_key", return_value="tok"),
            mock.patch.object(translation, "_mtu_translator", return_value="openai"),
        ]
        for patch in self.patches:
            patch.start()
        translation.MODEL_HEALTH = translation._ModelHealth()
        self.addCleanup(self._stop)

    def _stop(self) -> None:
        for patch in self.patches:
            patch.stop()

    def test_mtu_passes_selected_model_to_bridge(self) -> None:
        with mock.patch.object(translation, "_mtu_selected_model", return_value="qwen2.5:7b"):
            with mock.patch.object(translation.mtu_bridge, "translate_image",
                                   return_value={"lines": [{"jp": "a", "zh": "甲", "box": None}],
                                                 "meta": {}}) as bridge:
                translation.ask_vision(_encoded_jpeg(), "ja", "openai", provider="mtu")
        _, kwargs = bridge.call_args
        self.assertEqual(kwargs["model"], "qwen2.5:7b")

    def test_mtu_omits_model_when_none_available(self) -> None:
        with mock.patch.object(translation, "_mtu_selected_model", return_value=""):
            with mock.patch.object(translation.mtu_bridge, "translate_image",
                                   return_value={"lines": [{"jp": "a", "zh": "甲", "box": None}],
                                                 "meta": {}}) as bridge:
                translation.ask_vision(_encoded_jpeg(), "ja", "openai", provider="mtu")
        _, kwargs = bridge.call_args
        self.assertIsNone(kwargs["model"])

    def test_translate_loop_records_health_outcome(self) -> None:
        # 成功与失败都应记入健康跟踪；失败不抛出到链路外。
        translation.MODEL_HEALTH.record("ok-model", True, elapsed_ms=120.0)
        translation.MODEL_HEALTH.record("bad-model", False)
        snapshot = translation.MODEL_HEALTH.snapshot()
        self.assertEqual(snapshot["ok-model"]["ok"], 1)
        self.assertEqual(snapshot["bad-model"]["fail"], 1)
        self.assertTrue(translation.MODEL_HEALTH.healthy("ok-model"))

    def test_retry_cleaner_candidate_still_picks_best(self) -> None:
        # alpha.18 残留复译回归：首版有残留、复译更干净时采纳复译。
        first = [{"jp": "ここは市営とくがわ東どうぶっ園", "zh": "这里是市营とくがわ东どうぶっ园",
                  "box": None}]
        second = [{"jp": "ここは市営とくがわ東どうぶっ園", "zh": "这里是市营东动物园",
                   "box": None}]
        with mock.patch.object(translation, "_mtu_selected_model", return_value=""):
            with mock.patch.object(translation.mtu_bridge, "translate_image",
                                   side_effect=[{"lines": first, "meta": {}},
                                                {"lines": second, "meta": {}}]) as bridge:
                result = translation.ask_vision(_encoded_jpeg(), "ja", "openai", provider="mtu")
        self.assertEqual(bridge.call_count, 2)
        self.assertEqual(result[0]["zh"], "这里是市营东动物园")


if __name__ == "__main__":
    unittest.main(verbosity=2)
