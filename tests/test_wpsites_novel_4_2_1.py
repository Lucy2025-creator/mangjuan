# -*- coding: utf-8 -*-
"""4.2.1：中文小说站嵌套 div 与 base64 脚本正文提取回归。"""
import base64
import unittest

import wpsites


class NovelTextExtractionTest(unittest.TestCase):
    def test_nested_content_div_is_not_truncated(self):
        body = "克莱恩抬起头，看见雨水沿着窗沿落下，街灯在雾气里摇晃。" * 12
        html = (
            '<html><body><div class="content_read">导航</div>'
            f'<div id="content"><div id="content_tip">最新网址</div>'
            f'<p>{body}</p></div></body></html>'
        )
        text = wpsites.novel_text(html)
        self.assertGreaterEqual(len(text), 200)
        self.assertIn("克莱恩抬起头", text)
        self.assertNotIn("最新网址", text)

    def test_base64_script_blocks_are_decoded(self):
        paragraph = "<p>序列八的小丑捡到了一个序列九的偷盗者，故事从这里开始。</p>"
        encoded = base64.b64encode(paragraph.encode("utf-8")).decode("ascii")
        html = (
            '<html><body><div class="nav">首页 排行榜</div>'
            f"<script>document.writeln(qsbs.bb('{encoded}'));</script>" * 8
            + "</body></html>"
        )
        text = wpsites.novel_text(html)
        self.assertIn("序列八的小丑", text)
        self.assertGreaterEqual(len(text), 120)


if __name__ == "__main__":
    unittest.main()