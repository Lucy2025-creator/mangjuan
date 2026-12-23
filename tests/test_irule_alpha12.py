# -*- coding: utf-8 -*-
"""5.0.0-alpha.12 iReader 规则适配器离线 fixture 测试（不访问网络）。

锁定：
- 搜索/目录/章节结果项统一 dict 协议（title/url/author/image；目录 title/url）；
- Xpath 与列表规则（substring-after / substring-before / @regex）解析；
- 正文抽取达标判定（text 模式，汉字阈值）。
"""
import json
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import providers as p  # noqa: E402
import irule  # noqa: E402

SEARCH_HTML = """
<html><body><div class="type_show">
<div><h4 class="bookname"><a href="/book/123.html">斗破苍穹</a></h4>
<div class="p10"><div class="bookimg"><a><img src="/uploads/1.jpg"></a></div>
<div class="bookinfo"><p>作者：天蚕土豆</p></div></div></div>
<div><h4 class="bookname"><a href="/book/456.html">斗罗大陆</a></h4>
<div class="p10"><div class="bookimg"><a><img src="/uploads/2.jpg"></a></div>
<div class="bookinfo"><p>作者：唐家三少</p></div></div></div>
</div></body></html>
"""
DIR_HTML = """
<html><body><div class="listmain"><dl>
<dd><a href="/chapter/1.html">第一章 陨落的天才</a></dd>
<dd><a href="/chapter/2.html">第二章 斗气大陆</a></dd>
</dl></div></body></html>
"""
CHAP_HTML = """
<html><body><div id="content">
<p>第一章 陨落的天才</p>
<p>这是足够长的正文段落，他缓缓睁开眼睛，窗外天色慢慢亮了起来，斗气大陆的风从窗外吹进
屋内，书页一页一页翻过，故事在文字里缓缓展开，直到天色渐渐发白，心中思绪翻涌，回忆起
幼年时在家族之中受过的冷眼与嘲讽，那些画面此刻又一一浮现在眼前，迟迟无法散去。</p>
<p>他合上书，站起身来，活动了一下僵硬的筋骨，心中暗暗下定决心，这一世定要站上武道巅峰，
让所有曾经轻视过他的人都刮目相看，无论前路有多少艰难险阻，他都不会再轻言放弃。</p>
</div></body></html>
"""

RULES = {
    "homeUrl": "http://example.com",
    "searchBook": {"parser": {
        "_list": "//div[@class='type_show']//div",
        "bookName": ".//h4[@class='bookname']/a/text()",
        "dirURL": ".//h4[@class='bookname']/a/@href",
        "author": ".//div[@class='author']",
        "coverUrl": "./div[@class='p10']/div[@class='bookimg']/a/img/@src",
    }},
    "sourceDetail": {"parser": {"_1": {
        "_list": "//div[@class='listmain']/dl//dd", "title": "./a/text()", "url": "./a/@href"}}},
    "chapterDetail": {"parser": {"content": "//div[@id='content']/p"}},
}


class _Resp:
    def __init__(self, body):
        self.content = body


def _fake_fetch(url, **kw):
    if "chapter/1" in url or "chapter/2" in url:
        return _Resp(CHAP_HTML.encode())
    if "listmain" in url or "/book/" in url:
        return _Resp(DIR_HTML.encode())
    return _Resp(SEARCH_HTML.encode())


class IruleParserTest(unittest.TestCase):
    def setUp(self):
        self._orig = p.fetch
        p.fetch = _fake_fetch

    def tearDown(self):
        p.fetch = self._orig

    def test_search_results_dict_protocol(self):
        tree = irule._tree(SEARCH_HTML, RULES["homeUrl"])
        res = irule._search_results(tree, RULES["searchBook"]["parser"], RULES["homeUrl"])
        self.assertEqual(len(res), 2)
        first = res[0]
        self.assertEqual(first["title"], "斗破苍穹")
        self.assertEqual(first["url"], "http://example.com/book/123.html")
        self.assertEqual(first["kind"], "novel")
        self.assertEqual(first["image"], "http://example.com/uploads/1.jpg")
        self.assertIn("author", first)

    def test_list_rule_substring_and_regex(self):
        node = irule._tree("<div><a href='/book/99.html'>X 字数：32 万</a></div>", "http://x.com")
        spec = ["./a/@href", "@regex:/book/(\\d+)\\.html"]
        self.assertEqual(irule._evaluate(node, spec), "99")
        spec2 = ["./a/text()", "substring-after(.,'字数：')"]
        self.assertEqual(irule._evaluate(node, spec2).strip(), "32 万")

    def test_directory_dict_protocol(self):
        chapters = irule.directory("http://example.com/book/123.html", home=RULES["homeUrl"], rules=RULES)
        self.assertEqual(len(chapters), 2)
        self.assertEqual(chapters[0]["title"], "第一章 陨落的天才")
        self.assertEqual(chapters[0]["url"], "http://example.com/chapter/1.html")

    def test_read_text_mode(self):
        r = irule.read("http://example.com/chapter/1.html", home=RULES["homeUrl"], rules=RULES)
        self.assertEqual(r["mode"], "text")
        self.assertGreaterEqual(len(r["text"]), 120)
        self.assertGreaterEqual(len(__import__("re").findall(r"[\u4e00-\u9fff]", r["text"])), 120)

    def test_reject_offsite_url(self):
        tree = irule._tree(
            "<div><a href='https://evil.com/book/1.html'>外站</a></div>", "http://example.com")
        res = irule._search_results(tree, {"_list": "//a", "bookName": "./text()", "dirURL": "./@href"},
                                    "http://example.com")
        self.assertEqual(res, [])


class IruleFunnelConsistencyTest(unittest.TestCase):
    def test_irule_four_stage_zero_pass(self):
        funnel = ROOT / "audit-loop" / "work-5.0.0-alpha.12" / "sources" / "evidence" / "funnel-alpha12.json"
        if funnel.exists():
            data = json.loads(funnel.read_text(encoding="utf-8"))
            ir = data["summary"]["irule_four_stage"]
            self.assertEqual(ir["passed"], 0)
            self.assertEqual(ir["pass_sources"], [])


if __name__ == "__main__":
    unittest.main()
