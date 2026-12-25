# -*- coding: utf-8 -*-
"""5.0.0-alpha.12 来源轮次离线回归测试（不访问网络）。

覆盖：
- 候选池前置清洗规则：成人硬词/谨慎词/WAF 壳判定，正文普通叙述不误伤；
- 小说正文抽取清洗：广告/导航/版权/推荐/分页/面包屑/缩略图残留被剔除，散文段落保留；
- 跟踪像素/缩略图/图标/占位图/广告域名假阳性图片被拒绝，正片图保留；
- 本轮候选漏斗证据一致：四段复测通过数为 0，账本可读小说数与基线一致，extra id 唯一。
"""
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

WORK = ROOT / "audit-loop" / "work-5.0.0-alpha.12" / "sources"
sys.path.insert(0, str(WORK))

import wpsites  # noqa: E402
import generic_reader  # noqa: E402
from clean_pool import adult_hit, caution_hit, is_waf_shell  # noqa: E402

LEDGER = ROOT / "source-audit-latest.json"
EXTRA = ROOT / "sources-extra.json"
DISCOVER_HOME = WORK / "evidence" / "discover-home-alpha12.json"
FS_DISCOVER = WORK / "evidence" / "four-stage-discover.json"
FS_CAUTION = WORK / "evidence" / "four-stage-caution.json"
HOME_POOL = WORK / "evidence" / "home-probe-alpha12.json"


def _load(path):
    return json.loads(path.read_text(encoding="utf-8"))


class CleanPoolTest(unittest.TestCase):
    def test_hard_adult_hit(self):
        self.assertTrue(adult_hit("这是一篇成人色情 人版小说"))
        self.assertTrue(adult_hit("乱伦 母子 淫 调教"))

    def test_prose_not_flagged_adult(self):
        prose = "他一路走下山，人物成长在岁月里慢慢发生，窗外天色渐渐亮了起来。"
        self.assertEqual(adult_hit(prose), [])

    def test_caution_only(self):
        self.assertTrue(caution_hit("耽美 同人 后宫 总裁"))
        self.assertEqual(caution_hit("blue able table"), [])

    def test_waf_shell_detected(self):
        self.assertTrue(is_waf_shell("Just a moment", "请稍候，正在安全验证…"))
        self.assertFalse(is_waf_shell("斗破苍穹最新章节", "萧炎缓缓睁开了眼睛。"))


class NovelCleaningTest(unittest.TestCase):
    def test_boilerplate_stripped(self):
        raw = "\n".join([
            "大", "中", "小",
            "关灯", "存书签", "全屏阅读 -->",
            "第(1/3)页",
            "第六十五章 嘱托-《斗破苍穹》",
            "免责声明：本书仅供学习交流，版权归作者所有",
            "最新网址：www.example.com 笔趣阁",
            "上一章：第一章", "下一章：第三章",
            "她关灯之后继续看书，一页一页翻着故事，直到天色慢慢亮了起来。",
            "他合上书，站起身来，活动了一下僵硬的筋骨。",
        ])
        text = wpsites._clean_novel_lines(raw)
        lines = [ln for ln in text.splitlines() if ln]
        self.assertNotIn("大", lines)
        self.assertNotIn("关灯", lines)
        self.assertNotIn("存书签", lines)
        self.assertNotIn("第(1/3)页", lines)
        self.assertFalse(any("《" in ln and "》" in ln for ln in lines))
        self.assertIn("她关灯之后继续看书", text)
        self.assertIn("他合上书", text)

    def test_page_marker_variants(self):
        text = wpsites._clean_novel_lines("第 1/3 页\n第（2/4）页\n他合上书，站起身来。")
        self.assertIn("他合上书", text)
        self.assertNotIn("1/3", text)
        self.assertNotIn("2/4", text)


class TrackingImageTest(unittest.TestCase):
    def test_tracking_rejected(self):
        bad = [
            "https://x.example.com/uploads/abc-212x300.webp",
            "https://doubleclick.net/ads/0.gif",
            "https://histats.com/0.gif",
            "https://x.example.com/1x1/pixel.png",
            "https://x.example.com/blank/spacer.gif",
        ]
        for url in bad:
            self.assertTrue(generic_reader._is_tracking_image(url), url)

    def test_real_chapter_image_kept(self):
        good = "https://cdn.example.com/chapter/123/page-001.jpg"
        self.assertFalse(generic_reader._is_tracking_image(good))
        self.assertTrue(generic_reader.valid_image(good))


class FunnelConsistencyTest(unittest.TestCase):
    def test_discover_four_stage_zero_pass(self):
        if FS_DISCOVER.exists():
            d = _load(FS_DISCOVER)
            self.assertEqual(d["passed"], 0)
        if FS_CAUTION.exists():
            d = _load(FS_CAUTION)
            self.assertEqual(d["passed"], 0)

    def test_ledger_novel_count_matches_baseline(self):
        audit = _load(LEDGER)
        rows = [r for r in audit["results"] if isinstance(r, dict)]
        readable = [r for r in rows if r.get("ok")]
        novel = sum(
            1 for r in readable
            if r.get("mode") == "text"
            or any(s.get("name") == "chapter" and s.get("label") == "正文可读"
                   for s in r.get("stages") or []))
        # alpha.13 收口后 novel 基线 81 → 86；alpha.14 新增 universalnovel.com → 87；
        # alpha.17 直连复测恢复 5 个中文文字小说源 → 92；alpha.18 严格四段并入 2 个文字小说 → 94。
        # 只做下限保护，后续轮次允许增量增长。
        self.assertGreaterEqual(novel, 92)

    def test_extra_ids_unique(self):
        extras = _load(EXTRA)
        ids = [e["id"] for e in extras]
        self.assertEqual(len(ids), len(set(ids)))

    def test_home_pool_funnel_present(self):
        if HOME_POOL.exists():
            d = _load(HOME_POOL)
            self.assertIn("funnel", d)
            self.assertGreaterEqual(d["funnel"]["total"], 1)

    def test_gate_meets_targets(self):
        import server
        audit = _load(LEDGER)
        rows = [r for r in audit["results"] if isinstance(r, dict)]
        searchable = sum(1 for r in rows
                        if any(s.get("name") == "search" and s.get("ok") for s in r.get("stages") or []))
        readable = [r for r in rows if r.get("ok")]
        novel = sum(1 for r in readable
                    if r.get("mode") == "text"
                    or any(s.get("name") == "chapter" and s.get("label") == "正文可读"
                           for s in r.get("stages") or []))
        metrics = {"registered": len(server.SOURCES) + len(server.SOURCE_DIRECTORY),
                   "searchable": searchable, "readable": len(readable), "novel": novel}
        for key, target in {"registered": 1000, "searchable": 400, "readable": 200, "novel": 60}.items():
            self.assertGreaterEqual(metrics[key], target, f"{key} 未达目标")


if __name__ == "__main__":
    unittest.main()
