# -*- coding: utf-8 -*-
"""5.0.0-alpha.9 来源平台回归测试（离线 fixture，不访问网络）。

覆盖：
- mingzw 类镜像首部「章节标题_书名_站名」面包屑前缀行剥离；
- 数组拼包（new Array("b64", ...)）base64 正文解码；
- Legado 自定义 POST 搜索：表单/JSON body、GBK 编码、参数占位替换；
- 正文段落不以「第X章」标题误删（负例）。
"""
import json
import re
import unittest
from pathlib import Path

import legado
import wpsites

ROOT = Path(__file__).resolve().parent.parent
FIX9 = ROOT / "tests" / "fixtures" / "alpha9"

HAN = re.compile(r"[\u4e00-\u9fff]")


class _FakeResponse:
    def __init__(self, content: bytes, url: str):
        self.content = content
        self.url = url


class BreadcrumbStripTest(unittest.TestCase):
    def setUp(self):
        self.html = (FIX9 / "novel-chapter.html").read_text(encoding="utf-8")

    def test_leading_title_breadcrumb_removed(self):
        body = wpsites.novel_text(self.html)
        lines = body.splitlines()
        self.assertGreaterEqual(len(HAN.findall(body)), 120)
        # 面包屑整条（章节标题 _ 书名 _ 站名）不得残留。
        self.assertFalse(any("蚂蚁文学" in line for line in lines))
        self.assertFalse(any("大结局_" in line for line in lines))
        # 正文长段落保留。
        self.assertTrue(any("风沙掠过" in line for line in lines))

    def test_prose_first_chapter_line_not_stripped(self):
        # 正文首段以「第X章」开头但不含下划线、带句读，不能被当面包屑删掉。
        lines = ["第一章 风起，吹过林梢的时候，少年抬头望向远方。",
                 "他握紧拳头，脚步没有停顿，一直走到山脚下才停下歇息。"]
        self.assertEqual(wpsites._strip_title_breadcrumb(lines), lines)


class ArrayChunkDecodeTest(unittest.TestCase):
    def test_new_array_base64_body_decoded(self):
        html = (FIX9 / "novel-array.html").read_text(encoding="utf-8")
        body = wpsites.novel_text(html)
        self.assertGreaterEqual(len(HAN.findall(body)), 120)
        self.assertIn("风沙掠过", body)
        # 脚本 / 导航 / 版权话术不进正文。
        self.assertNotIn("window.atob", body)
        self.assertNotIn("免责声明", body)


class LegadoPostSearchTest(unittest.TestCase):
    def setUp(self):
        self.calls = []

        def recorder(url, **kwargs):
            self.calls.append({"url": url, **kwargs})
            return _FakeResponse(b"<html></html>", url)

        self._orig = legado.p.fetch
        legado.p.fetch = recorder

    def tearDown(self):
        legado.p.fetch = self._orig

    def test_post_form_body_substituted(self):
        search_url = ('https://m.ttshu12.com/home/search,{"body":"action=search&q={query}",'
                      '"charset":"UTF-8","method":"POST"}')
        legado.search("斗破苍穹", "https://m.ttshu12.com", search_url, "utf-8")
        self.assertEqual(len(self.calls), 1)
        call = self.calls[0]
        self.assertIn("data", call)
        data = call["data"]
        self.assertIn(b"action=search", data)
        # 查询词按 UTF-8 百分号编码进入表单。
        self.assertIn(b"%E6%96%97", data)
        self.assertEqual(call["extra_headers"].get("Content-Type"),
                         "application/x-www-form-urlencoded")

    def test_get_request_has_no_body(self):
        legado.search("斗破苍穹", "https://www.mingzw.net", "/mzwlist/{query}.html", "utf-8")
        call = self.calls[0]
        self.assertNotIn("data", call)

    def test_gbk_body_encoded_gb18030(self):
        search_url = ('http://www.ckxsw.com/search,{"body":"keyword={query}",'
                      '"charset":"gbk","method":"POST"}')
        legado.search("斗破苍穹", "http://www.ckxsw.com", search_url, "gbk")
        call = self.calls[0]
        data = call["data"]
        # GBK 下“斗”编码为 B6 B6，百分号编码为 %B6%B7；不应出现 UTF-8 的 E6 96 97。
        self.assertIn(b"%B6%B7", data)
        self.assertNotIn(b"%E6%96%97", data)


if __name__ == "__main__":
    unittest.main()
