# -*- coding: utf-8 -*-
"""5.0.0-alpha.10 显存推荐修正：nvidia-smi 净空闲、Ollama 驻留显存诊断、避免重复扣减。

口径（见 translation.py 文档字符串）：
- nvidia-smi ``memory.free`` 已排除 Ollama 驻留权重（驻留计入 memory.used）；
- ``/api/ps`` 的 ``size_vram`` 与 used 重叠，不能再次扣减，否则重复扣减；
- 无 GPU / 无 Ollama / 响应异常一律返回 None，不编造数值。

本文件离线、确定性：网络层全部用 mock 替换，不启动真实服务、不访问外网。
"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import requests

import translation
import translation_policy


def _ps_response(payload):
    resp = mock.Mock()
    resp.raise_for_status = mock.Mock()
    resp.json = mock.Mock(return_value=payload)
    return resp


class NvidiaSmiFreeTests(unittest.TestCase):
    def test_single_gpu_free_sum(self):
        fake = mock.Mock(return_value=mock.Mock(returncode=0, stdout="8192\n"))
        with mock.patch.object(translation.shutil, "which", return_value="nvidia-smi"), \
             mock.patch.object(translation.subprocess, "run", fake):
            self.assertEqual(translation.free_vram_mb(), 8192)
            state = translation.vram_state()
        self.assertEqual(state["gpu_count"], 1)
        self.assertEqual(state["free_mb"], 8192)
        self.assertEqual(state["source"], "nvidia-smi")

    def test_multi_gpu_free_sum(self):
        fake = mock.Mock(return_value=mock.Mock(returncode=0, stdout="8192\n4096\n"))
        with mock.patch.object(translation.shutil, "which", return_value="nvidia-smi"), \
             mock.patch.object(translation.subprocess, "run", fake):
            self.assertEqual(translation.free_vram_mb(), 12288)
            state = translation.vram_state()
        self.assertEqual(state["gpu_count"], 2)

    def test_free_none_when_smi_missing(self):
        missing = mock.Mock(side_effect=OSError("nvidia-smi not found"))
        with mock.patch.object(translation.shutil, "which", return_value=None), \
             mock.patch.object(translation.subprocess, "run", missing):
            self.assertIsNone(translation.free_vram_mb())
            state = translation.vram_state()
        self.assertIsNone(state["free_mb"])
        self.assertIsNone(state["gpu_count"])
        self.assertIsNone(state["source"])

    def test_free_none_on_nonzero_returncode(self):
        bad = mock.Mock(return_value=mock.Mock(returncode=1, stdout="", stderr="x"))
        with mock.patch.object(translation.shutil, "which", return_value="nvidia-smi"), \
             mock.patch.object(translation.subprocess, "run", bad):
            self.assertIsNone(translation.free_vram_mb())

    def test_free_none_on_garbage_output(self):
        garbage = mock.Mock(return_value=mock.Mock(returncode=0, stdout="n/a\nabc\n"))
        with mock.patch.object(translation.shutil, "which", return_value="nvidia-smi"), \
             mock.patch.object(translation.subprocess, "run", garbage):
            self.assertIsNone(translation.free_vram_mb())


class OllamaResidentTests(unittest.TestCase):
    def test_resident_sums_size_vram_bytes_to_mib(self):
        # 3 MiB + 2 MiB（字节），按 1 MiB = 1024*1024 换算求和。
        payload = {"models": [
            {"name": "a", "size_vram": 3 * 1024 * 1024},
            {"name": "b", "size_vram": 2 * 1024 * 1024},
        ]}
        with mock.patch.object(translation.LOCAL_HTTP, "get",
                               return_value=_ps_response(payload)):
            self.assertEqual(translation.ollama_resident_vram_mb(), 5)

    def test_resident_empty_models_is_zero(self):
        with mock.patch.object(translation.LOCAL_HTTP, "get",
                               return_value=_ps_response({"models": []})):
            self.assertEqual(translation.ollama_resident_vram_mb(), 0)

    def test_resident_unreachable_is_none(self):
        with mock.patch.object(translation.LOCAL_HTTP, "get",
                               side_effect=requests.ConnectionError("refused")):
            self.assertIsNone(translation.ollama_resident_vram_mb())

    def test_resident_garbage_payload_is_none(self):
        with mock.patch.object(translation.LOCAL_HTTP, "get",
                               return_value=_ps_response({"models": "oops"})):
            self.assertIsNone(translation.ollama_resident_vram_mb())

    def test_resident_invalid_size_vram_entries_skipped(self):
        payload = {"models": [
            {"name": "ok", "size_vram": 4 * 1024 * 1024},
            {"name": "bad-text", "size_vram": "large"},
            {"name": "bad-neg", "size_vram": -1},
            "not-a-dict",
            {"name": "missing"},
        ]}
        with mock.patch.object(translation.LOCAL_HTTP, "get",
                               return_value=_ps_response(payload)):
            self.assertEqual(translation.ollama_resident_vram_mb(), 4)

    def test_resident_json_decode_failure_is_none(self):
        resp = mock.Mock()
        resp.raise_for_status = mock.Mock()
        resp.json = mock.Mock(side_effect=ValueError("bad json"))
        with mock.patch.object(translation.LOCAL_HTTP, "get", return_value=resp):
            self.assertIsNone(translation.ollama_resident_vram_mb())


class NoDoubleSubtractionTests(unittest.TestCase):
    def test_free_not_reduced_by_resident(self):
        # 驻留 6144 MiB 已计入 nvidia-smi used；free 必须保持净空闲，不再二次扣减。
        fake_smi = mock.Mock(return_value=mock.Mock(returncode=0, stdout="14605\n"))
        ps = {"models": [{"name": "m", "size_vram": 6144 * 1024 * 1024}]}
        with mock.patch.object(translation.shutil, "which", return_value="nvidia-smi"), \
             mock.patch.object(translation.subprocess, "run", fake_smi), \
             mock.patch.object(translation.LOCAL_HTTP, "get",
                               return_value=_ps_response(ps)):
            state = translation.vram_state()
        self.assertEqual(state["free_mb"], 14605)
        self.assertEqual(state["ollama_resident_mb"], 6144)

    def test_recommend_state_echoes_free_and_resident(self):
        with mock.patch.object(translation, "free_vram_mb", return_value=16000), \
             mock.patch.object(translation, "ollama_resident_vram_mb", return_value=2048):
            state = translation.recommend_state(
                installed={"qwen3-vl:4b"}, preference="speed", vram_free_mb=16000)
        self.assertEqual(state["vram_free_mb"], 16000)
        self.assertEqual(state["ollama_resident_mb"], 2048)
        self.assertEqual(state["installed"], ["qwen3-vl:4b"])
        self.assertEqual(state["recommendation"]["recommended"], "qwen3-vl:4b")

    def test_carries_resident_in_vision_catalog(self):
        with mock.patch.object(translation, "installed_ollama_models",
                               return_value={"qwen3-vl:4b"}), \
             mock.patch.object(translation, "_provider", return_value="ollama"), \
             mock.patch.object(translation, "free_vram_mb", return_value=8192), \
             mock.patch.object(translation, "ollama_resident_vram_mb", return_value=0):
            catalog = translation.vision_model_catalog()
        self.assertEqual(catalog["vram_free_mb"], 8192)
        self.assertEqual(catalog["ollama_resident_mb"], 0)
        self.assertIn("recommended", catalog["recommendation"])


class RecommendationPolicyRegressionTests(unittest.TestCase):
    def test_unknown_preference_treated_as_auto(self):
        rec = translation_policy.recommendation(
            {"qwen3-vl:4b-instruct", "qwen3-vl:8b"}, "turbo")
        self.assertEqual(rec["preference"], "auto")
        self.assertEqual(rec["recommended"], "qwen3-vl:4b-instruct")

    def test_quality_prefers_eight_b_over_seven_b(self):
        rec = translation_policy.recommendation(
            {"qwen3-vl:8b", "qwen2.5vl:7b"}, "quality", vram_free_mb=9000)
        self.assertEqual(rec["recommended"], "qwen3-vl:8b")
        self.assertFalse(rec["fallback"])

    def test_low_vram_falls_back_to_light_installed(self):
        rec = translation_policy.recommendation(
            {"qwen2.5vl:7b"}, "quality", vram_free_mb=4096)
        self.assertEqual(rec["recommended"], "qwen2.5vl:7b")
        self.assertTrue(rec["fallback"])

    def test_empty_install_returns_default_with_fallback(self):
        rec = translation_policy.recommendation(set(), "auto")
        self.assertEqual(rec["recommended"], translation_policy.DEFAULT_OLLAMA_MODEL)
        self.assertTrue(rec["fallback"])

    def test_no_vram_reading_keeps_old_behavior(self):
        # vram_free_mb=None 时不做显存门槛，保持旧推荐顺序。
        rec = translation_policy.recommendation(
            {"qwen3-vl:8b", "qwen3-vl:4b-instruct"}, "quality", vram_free_mb=None)
        self.assertEqual(rec["recommended"], "qwen3-vl:8b")
        self.assertFalse(rec["fallback"])


if __name__ == "__main__":
    unittest.main()
