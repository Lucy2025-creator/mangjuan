"""alpha.14 MTU 强制优先集成的离线单测。

覆盖：
- 策略链 ``mtu_first`` 与"可达时把 MTU 提到链首、不可达保持原序"；
- ``mtu_service`` 安装探测 / 健康描述 / 启动命令构造（不访问外网）；
- 桥接接口兼容（请求体、区域行契约）；
- 翻译主链路：MTU 可达时强制优先走 MTU；MTU 健康检查失败时合规回退，不产生 mock 结果；
- 非 mock 标记：MTU 分支必须经 HTTP 桥接，不存在本地伪造翻译器。

所有用例使用临时目录 / 伪响应，不访问网络、不启动 sidecar。
"""
from __future__ import annotations

import io
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

import mtu_bridge
import mtu_service
import translation
import translation_policy


def _jpeg_bytes() -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (60, 80), (240, 240, 240)).save(out, "JPEG")
    return out.getvalue()


class PolicyChainTests(unittest.TestCase):
    def test_mtu_first_chain_puts_mtu_before_remotes_and_device(self):
        chain = translation_policy.provider_chain("mtu_first", "ollama")
        self.assertEqual(chain, ["mtu", "ollama", "openai", "device"])

    def test_mtu_first_strategy_is_registered(self):
        self.assertIn("mtu_first", translation_policy.STRATEGIES)

    def test_prioritize_mtu_ready_moves_mtu_to_front(self):
        chain = ["ollama", "mtu", "openai", "device"]
        self.assertEqual(
            translation_policy.prioritize_mtu(chain, True),
            ["mtu", "ollama", "openai", "device"],
        )

    def test_prioritize_mtu_unreachable_keeps_order(self):
        chain = ["ollama", "mtu", "device"]
        self.assertEqual(translation_policy.prioritize_mtu(chain, False), chain)

    def test_prioritize_mtu_without_mtu_unchanged(self):
        chain = ["ollama", "device"]
        self.assertEqual(translation_policy.prioritize_mtu(chain, True), chain)


class MtuServiceOfflineTests(unittest.TestCase):
    def test_detect_install_uses_env_when_package_present(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "manga_translator").mkdir()
            with mock.patch.dict(mtu_service.os.environ,
                                 {mtu_service.ENV_INSTALL: str(tmp)}):
                self.assertEqual(mtu_service.detect_install(), str(tmp))

    def test_detect_install_missing_returns_none(self):
        with mock.patch.dict(mtu_service.os.environ, {mtu_service.ENV_INSTALL: ""}):
            with mock.patch.object(mtu_service, "_CANDIDATE_INSTALLS", []):
                self.assertIsNone(mtu_service.detect_install())

    def test_describe_returns_expected_fields_without_network(self):
        with mock.patch.object(mtu_service, "runtime_description", return_value={
                "install": None, "python": None, "license_name": None,
                "models_mb": None, "venv_mb": None}):
            with mock.patch.object(mtu_service, "health",
                                   return_value={"ok": False, "reachable": False,
                                                 "message": "offline"}):
                with mock.patch.object(mtu_service, "is_listening", return_value=False):
                    desc = mtu_service.describe()
        for key in ("available_install", "base", "host", "port", "listening",
                    "health", "mtu_ready"):
            self.assertIn(key, desc)
        self.assertFalse(desc["mtu_ready"])
        self.assertFalse(desc["listening"])

    def test_launch_command_missing_install_returns_none(self):
        with mock.patch.object(mtu_service, "detect_install", return_value=None):
            self.assertIsNone(mtu_service.launch_command())

    def test_launch_command_uses_venv_python_and_web_args(self):
        with tempfile.TemporaryDirectory() as tmp:
            py = Path(tmp) / ".venv" / "Scripts" / "python.exe"
            py.parent.mkdir(parents=True)
            py.write_text("")
            with mock.patch.object(mtu_service, "detect_install", return_value=tmp):
                cmd = mtu_service.launch_command(tmp, host="127.0.0.1", port=8000)
        self.assertEqual(cmd[0], str(py))
        self.assertIn("web", cmd)
        self.assertIn("--port", cmd)
        self.assertIn("8000", cmd)


class BridgeContractTests(unittest.TestCase):
    def test_build_request_contract(self):
        req = mtu_bridge.build_request(_jpeg_bytes(), source_lang="ja",
                                       target_lang="CHS", translator="openai")
        self.assertEqual(req["config"]["translator"]["translator"], "openai")
        self.assertEqual(req["config"]["translator"]["source_lang"], "ja")
        self.assertEqual(req["config"]["translator"]["target_lang"], "CHS")
        self.assertIn("image", req)
        self.assertTrue(req["image"].startswith("data:image/"))

    def test_regions_to_lines_boxes_and_text(self):
        payload = {
            "original_width": 400,
            "original_height": 600,
            "regions": [
                {"minX": 10, "minY": 20, "maxX": 30, "maxY": 40,
                 "text": "こんにちは", "translation": "你好"},
                {"minX": None, "minY": None, "maxX": None, "maxY": None,
                 "text": "", "translation": ""},
            ],
        }
        lines = mtu_bridge.regions_to_lines(payload)
        self.assertEqual(len(lines), 1)
        self.assertEqual(lines[0]["box"], [25, 33, 75, 67])
        self.assertEqual(lines[0]["jp"], "こんにちは")
        self.assertEqual(lines[0]["zh"], "你好")

    def test_no_mock_translator_constant(self):
        # 桥接层不提供本地伪造翻译器；公开命名里不得出现 mock。
        public = [n for n in dir(mtu_bridge) if not n.startswith("_")]
        self.assertFalse(any("mock" in n.lower() for n in public))
        # 请求体中的翻译器必须落到上游真实 translator 字段。
        req = mtu_bridge.build_request(_jpeg_bytes(), translator="sakura")
        self.assertEqual(req["config"]["translator"]["translator"], "sakura")


class _TranslateBase(unittest.TestCase):
    def setUp(self):
        self.temp = Path(tempfile.mkdtemp(prefix="mj-mtu-a14-"))
        self.orig_root = translation.ROOT
        translation.ROOT = self.temp
        self.jpeg = _jpeg_bytes()

    def tearDown(self):
        translation.ROOT = self.orig_root
        shutil.rmtree(self.temp, ignore_errors=True)

    def _patch_chain(self, mtu_ready: bool, mtu_lines=None, other_lines=None):
        """返回记录提供方调用顺序的桩；MTU 抛错时走后续合规回退。"""
        calls: list[str] = []

        def fake_ask(encoded, language, model, provider=None, strict=False):
            calls.append(provider)
            if provider == "mtu":
                if mtu_lines is not None:
                    return mtu_lines
                raise translation.Unavailable("MTU 不可用")
            return other_lines if other_lines is not None else [
                {"jp": "本を読む", "zh": "读书", "box": [1, 2, 3, 4]}]

        patches = [
            mock.patch.object(translation, "_provider", return_value="ollama"),
            mock.patch.object(translation, "_provider_strategy", return_value="auto"),
            mock.patch.object(translation, "ensure_model", return_value=["ollama-default"]),
            mock.patch.object(translation.mtu_bridge, "health",
                              return_value={"ok": True, "auth_required": False}),
            mock.patch.object(translation.reading, "archive_path", return_value=None),
            mock.patch.object(translation.reading, "image",
                              return_value=("image/jpeg", self.jpeg)),
            mock.patch.object(translation, "clean_lines",
                              side_effect=lambda x, *a, **k: x),
            mock.patch.object(translation, "google_polish",
                              side_effect=lambda x, *a, **k: x),
            mock.patch.object(translation.translation_glossary, "apply",
                              side_effect=lambda x, *a, **k: x),
            mock.patch.object(translation.translation_quality, "assess",
                              return_value={"good": True, "score": 1.0, "issues": []}),
            mock.patch.object(translation, "ask_vision", side_effect=fake_ask),
            mock.patch.object(translation, "_mtu_ready", return_value=mtu_ready),
            mock.patch.object(translation, "_device_ready", return_value=False),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        return calls


class TranslatePriorityTests(_TranslateBase):
    def test_mtu_reachable_is_forced_first(self):
        calls = self._patch_chain(True, mtu_lines=[
            {"jp": "本を読む", "zh": "读书", "box": [1, 2, 3, 4]}])
        result = translation.translate("k" * 32, 0, language="ja")
        self.assertEqual(calls[0], "mtu")
        self.assertTrue(result["lines"])

    def test_mtu_unreachable_falls_back_without_mock(self):
        calls = self._patch_chain(False)  # MTU 不可达，链上不优先
        result = translation.translate("k" * 32, 0, language="ja")
        self.assertNotIn("mtu", calls)
        self.assertIn("ollama", calls)
        self.assertTrue(result["lines"])

    def test_mtu_reachable_but_backend_error_falls_back(self):
        calls = self._patch_chain(True, mtu_lines=None)  # mtu 抛 Unavailable
        result = translation.translate("k" * 32, 0, language="ja")
        self.assertEqual(calls[0], "mtu")
        self.assertIn("ollama", calls)
        self.assertTrue(result["lines"])

    def test_device_first_strategy_does_not_prioritize_mtu(self):
        # device_first 链首为 device；MTU 不被提前到端侧之前（纯策略断言）。
        chain = translation_policy.provider_chain("device_first", "ollama")
        self.assertEqual(chain[0], "device")
        self.assertLess(chain.index("device"), chain.index("mtu"))


if __name__ == "__main__":
    unittest.main()

