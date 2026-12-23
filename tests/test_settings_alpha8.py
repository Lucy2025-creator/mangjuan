# -*- coding: utf-8 -*-
"""alpha.8：同步/导入显式 apply_sources 开关的前端与路由接线静态测试。"""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HTML = (ROOT / "settings.html").read_text(encoding="utf-8")
JS = (ROOT / "settings.js").read_text(encoding="utf-8")
SERVER = (ROOT / "server.py").read_text(encoding="utf-8")


class ApplySourcesControlsTests(unittest.TestCase):
    def test_three_checkboxes_present_and_unchecked_by_default(self):
        for node_id in ("account-apply-sources", "lan-apply-sources", "storage-apply-sources"):
            m = re.search(r'<input[^>]*id="%s"[^>]*>' % re.escape(node_id), HTML)
            self.assertIsNotNone(m, f"缺少开关 {node_id}")
            tag = m.group(0)
            self.assertIn('type="checkbox"', tag)
            self.assertNotIn(" checked", tag, f"{node_id} 应默认关闭，避免意外覆盖本机来源偏好")

    def test_labels_state_default_preserves_local(self):
        for text in ("拉取时应用同步包里的来源偏好（默认保留本机）",
                     "从配对设备拉取时应用对端来源偏好（默认保留本机）",
                     "导入时应用数据包里的来源偏好（默认保留本机）"):
            self.assertIn(text, HTML)

    def test_js_reads_each_toggle(self):
        for key in ("account-apply-sources", "lan-apply-sources", "storage-apply-sources"):
            self.assertIn(f"$('{key}')?.checked", JS)
        self.assertGreaterEqual(JS.count("apply_sources"), 3)

    def test_server_storage_import_passes_apply_sources(self):
        block = SERVER[SERVER.index('if url.path == "/api/storage/import":'):]
        block = block[:block.index("if url.path ==", 10)]
        self.assertIn("apply_sources=bool(body.get(\"apply_sources\"))", block)
        self.assertIn("storage.import_package(", block)


if __name__ == "__main__":
    unittest.main()