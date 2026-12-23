# -*- coding: utf-8 -*-
"""5.0.0-alpha.12 构建期镜像同步契约（离线）。

锁定：
- mobile/sync_app.ps1 盲拷数据清单不得再包含内嵌快照 app-manifest.json
  （内嵌快照由 scripts/prepare_embedded_manifest.py 构建期生成，sha256/size 占位 null）；
- 同步脚本在代码镜像不一致时会输出哈希核对告警（不静默漂移）。
"""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SYNC = ROOT / "mobile" / "sync_app.ps1"


class SyncManifestContractTest(unittest.TestCase):
    def test_sync_excludes_embedded_snapshot(self):
        text = SYNC.read_text(encoding="utf-8")
        # 盲拷数据数组（foreach $name in @(...)）不得把内嵌快照列入
        for line in text.splitlines():
            if "foreach ($name in @(" in line:
                self.assertNotIn("app-manifest.json", line,
                                 "盲拷清单仍可能覆盖内嵌快照")
        # 注释中说明内嵌快照归 prepare 脚本
        self.assertIn("prepare_embedded_manifest.py", text)

    def test_sync_has_hash_verification(self):
        text = SYNC.read_text(encoding="utf-8")
        self.assertIn("Get-FileHash", text)
        self.assertIn("哈希不一致", text)


if __name__ == "__main__":
    unittest.main()
