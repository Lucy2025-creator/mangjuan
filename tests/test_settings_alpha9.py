# -*- coding: utf-8 -*-
"""5.0.0-alpha.9 设置页静态接线：显存/推荐提示、读完断点清理入口，回归既有控件。

只做 HTML/JS 文本断言，不启动浏览器；既有 alpha.7/alpha.8 控件 id 必须全部保留。
"""
from __future__ import annotations

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HTML = (ROOT / "settings.html").read_text(encoding="utf-8")
JS = (ROOT / "settings.js").read_text(encoding="utf-8")


class SettingsAlpha9Tests(unittest.TestCase):
    def test_vram_hint_present(self):
        self.assertIn('id="translate-vram-hint"', HTML)
        self.assertIn("translate-vram-hint", JS)

    def test_checkpoint_clear_button_present(self):
        self.assertIn('id="checkpoints-clear-finished"', HTML)
        self.assertIn('id="checkpoints-clear-hint"', HTML)
        self.assertIn("checkpoints-clear-finished", JS)
        self.assertIn("/api/offline/checkpoints/clear-finished", JS)

    def test_recommendation_endpoint_used_by_frontend(self):
        self.assertIn("/api/translate/recommendation", JS)

    def test_legacy_controls_still_present(self):
        # alpha.7/alpha.8 既有控件回归：id 不得被改名或删除。
        required = [
            "translate-provider", "translate-host", "translate-model",
            "translate-model-preset", "translate-model-hint", "translate-key",
            "translate-language", "translate-strategy", "translate-quality",
            "translate-retries", "translate-glossary", "translate-state",
            "translate-model-label", "translate-key-field",
            "translate-model-pref", "translate-model-pref-field",
        ]
        for node_id in required:
            self.assertIn(f'id="{node_id}"', HTML, f"缺少控件 {node_id}")

    def test_model_pref_dropdown_compatible_values(self):
        # 偏好下拉三档保持 auto / quality / speed，不引入未安装模型的自动选择。
        self.assertIn('value="auto"', HTML)
        self.assertIn('value="quality"', HTML)
        self.assertIn('value="speed"', HTML)
        # 前端不把未安装模型写回模型选择框：推荐只走提示文本。
        self.assertIn("renderVramHint", JS)

    def test_no_auto_select_uninstalled_model(self):
        # 推荐提示函数里不直接改写 #translate-model 的值。
        self.assertNotIn("translate-model').value =", JS.split("function renderVramHint")[1].split("function refreshRecommendation")[0])


if __name__ == "__main__":
    unittest.main()
