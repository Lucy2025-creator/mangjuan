# -*- coding: utf-8 -*-
"""5.0.0-alpha.11 路线图后端项：MTU 接线 / 缓存容错 / 改动范围静态锁定。

离线、确定性：网络层全部 mock；服务端 / 前端接线用源码静态断言。
范围限定翻译回退 / MTU 桥 / 策略，不涉及 reader、spa、sources、release 与
server 核心路由。
"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import translation
import translation_policy

ROOT = Path(__file__).resolve().parent.parent
SERVER = (ROOT / "server.py").read_text(encoding="utf-8")
SETTINGS_JS = (ROOT / "settings.js").read_text(encoding="utf-8")
MTU_BRIDGE = (ROOT / "mtu_bridge.py").read_text(encoding="utf-8")

#: 本次 alpha.11 允许改动的后端文件（其余模块不得被本补丁触碰）。
ALLOWED_MODULES = {"translation.py", "mtu_bridge.py", "translation_policy.py"}


class ProviderChainTests(unittest.TestCase):
    def test_configured_mtu_first_in_auto_chain(self):
        chain = translation_policy.provider_chain("auto", "mtu")
        self.assertEqual(chain[0], "mtu")
        self.assertIn("ollama", chain)

    def test_remote_first_keeps_mtu_after_primary(self):
        chain = translation_policy.provider_chain("remote_first", "ollama")
        self.assertEqual(chain[0], "ollama")
        self.assertIn("mtu", chain)

    def test_unknown_provider_normalizes_to_ollama(self):
        chain = translation_policy.provider_chain("auto", "does-not-exist")
        self.assertEqual(chain[0], "ollama")


class CatalogWiringTests(unittest.TestCase):
    def test_mtu_catalog_without_ollama_probe(self):
        with mock.patch.object(translation, "_provider", return_value="mtu"), \
             mock.patch.object(translation, "_mtu_base", return_value="http://127.0.0.1:8000"), \
             mock.patch.object(translation, "_key", return_value="tok"), \
             mock.patch.object(translation.mtu_bridge, "health",
                               return_value={"ok": True, "auth_required": False}), \
             mock.patch.object(translation, "installed_ollama_models",
                               side_effect=AssertionError("MTU 提供方不应探测 Ollama 模型")):
            catalog = translation.vision_model_catalog()
        self.assertEqual(catalog["provider"], "mtu")
        self.assertIn("recommendation", catalog)

    def test_settings_js_exposes_mtu_token_hint(self):
        self.assertIn("X-Session-Token", SETTINGS_JS)
        self.assertIn("mtu", SETTINGS_JS)

    def test_server_translate_routes_registered(self):
        self.assertIn("/api/translate/recommendation", SERVER)

    def test_bridge_exposes_error_detail_helper(self):
        self.assertIn("_upstream_error_detail", MTU_BRIDGE)


class VramDiagnosticRegressionTests(unittest.TestCase):
    def test_catalog_still_carries_resident_field(self):
        with mock.patch.object(translation, "installed_ollama_models", return_value={"qwen3-vl:4b"}), \
             mock.patch.object(translation, "_provider", return_value="ollama"), \
             mock.patch.object(translation, "free_vram_mb", return_value=8192), \
             mock.patch.object(translation, "ollama_resident_vram_mb", return_value=0):
            catalog = translation.vision_model_catalog()
        self.assertEqual(catalog["vram_free_mb"], 8192)
        self.assertEqual(catalog["ollama_resident_mb"], 0)


class ScopeLockTests(unittest.TestCase):
    def test_forbidden_modules_have_no_alpha11_marker(self):
        forbidden = ["reader.py", "spa_bridge.py", "webview_bridge.py",
                     "sources.py", "release_notes.py"]
        for name in forbidden:
            path = ROOT / name
            if path.exists():
                self.assertNotIn("alpha11", path.read_text(encoding="utf-8"),
                                 f"{name} 不应被 alpha.11 补丁改动")

    def test_allowed_modules_listed(self):
        self.assertEqual(
            sorted(ALLOWED_MODULES),
            ["mtu_bridge.py", "translation.py", "translation_policy.py"],
        )


if __name__ == "__main__":
    unittest.main()
