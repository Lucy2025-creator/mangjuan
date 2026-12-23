# -*- coding: utf-8 -*-
"""5.0.0-alpha.5 离线契约测试：本轮复核出的假阳性/占位源不得被提升为通过。"""
import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
AUDIT = json.loads((ROOT / "source-audit-latest.json").read_text(encoding="utf-8"))
BY = {r["source"]: r for r in AUDIT["results"]}

# 本轮实测确认：导航/推荐壳、占位图片、成人擦边，均不纳入可读源。
REJECTED = [
    "ws-im-b0472bb510",  # ireader 作品页为推荐/导航壳，目录是其他书链接
    "ws-im-7028648472",  # ihuaben 封面/占位图片，无正文
    "ws-baozimh",        # 目录抽取失败，占位/缩略图
    "ws-im-53169d7e63",  # quanbenwo 成人/擦边
]


class RejectedNotPromotedTests(unittest.TestCase):
    def test_rejected_are_not_ok(self):
        for sid in REJECTED:
            with self.subTest(source=sid):
                row = BY[sid]
                self.assertFalse(row["ok"], f"{sid} 被误提升为通过")

    def test_rejected_have_reason(self):
        for sid in REJECTED:
            with self.subTest(source=sid):
                self.assertTrue(BY[sid].get("error"), f"{sid} 缺少失败原因")


if __name__ == "__main__":
    unittest.main()
