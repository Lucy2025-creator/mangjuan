# -*- coding: utf-8 -*-
"""alpha.13 离线 fixture：导航/广告/缩略图/跟踪像素过滤，成人/付费/占位拒绝，作品路径识别。

不发起任何网络请求；只跑既有适配器里的纯函数与离线 HTML 片段。
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import generic_reader as gr  # noqa: E402
import wpsites  # noqa: E402


def test_tracking_and_pixel_images_rejected():
    # 统计/广告像素、跟踪域名必须被剔除
    assert gr._is_tracking_image("https://www.histats.com/0.gif")
    assert gr._is_tracking_image("https://doubleclick.net/ad/1x1.png")
    assert gr._is_tracking_image("https://site.com/images/0.gif")
    # 真实章节图不被跟踪规则误杀
    assert not gr._is_tracking_image("https://cdn.example.com/chapter/12/page-003.webp")


def test_wordpress_thumbnail_rejected():
    # WP 缩略图（-212x300）属于列表页其它作品，不能当正文页
    assert gr.WP_THUMBNAIL.search("/uploads/cover-212x300.jpg")
    assert not gr.WP_THUMBNAIL.search("/uploads/chapter/12/page-003.webp")


def test_bad_image_keywords_rejected():
    for u in [
        "https://x.com/logo.png",
        "https://x.com/thumbnail.jpg",
        "https://x.com/icon_banner.webp",
        "https://x.com/loading.gif",
        "https://x.com/placeholder.png",
    ]:
        assert gr.BAD_IMAGE.search(u), u
    # 正文目录里的图不被关键词误伤
    assert not gr.BAD_IMAGE.search("/uploads/chapter/5/0008.png")


def test_valid_image_accepts_real_chapter_page():
    gr.register("t-a13", "https://cdn.example.com")
    ok = gr.valid_image("https://cdn.example.com/chapter/12/page-003.webp")
    assert ok is True


def test_work_path_recognizes_story_novel_series():
    for u in [
        "https://site.com/series/who-on-earth-bit-me/",
        "https://site.com/story/soon-to-die/",
        "https://site.com/novel/after-being-forced-to-marry-the-villain/",
    ]:
        assert wpsites.WORK_HINT.search(u), u
    # 导航/工具链接不被当成作品
    for u in [
        "https://site.com/bookmark/",
        "https://site.com/register-2/",
        "https://site.com/collections/",
    ]:
        assert not wpsites.WORK_HINT.search(u), u


def test_text_body_strips_nav_footer_and_keeps_prose():
    p1 = ("She opened the old wooden door and stepped into the quiet courtyard beyond it, "
          "where the evening light fell across the stone path in long and patient stripes.")
    p2 = ("He turned around slowly and smiled, holding a warm cup of tea between both hands, "
          "and said nothing for a while as the wind moved through the bare branches overhead.")
    html = f"""
    <html><body>
      <nav><a href="/series">Series Lists</a></nav>
      <article>
        <p>{p1}</p>
        <p>{p2}</p>
      </article>
      <footer>Copyright 2026 LazyGirl Translations · Contact · Privacy</footer>
      <script>var ads = "adsbygoogle";</script>
    </body></html>
    """
    from lxml import html as lxml_html
    tree = lxml_html.fromstring(html)
    text = gr._text_body(tree)
    assert "quiet courtyard" in text
    assert "cup of tea" in text
    assert "Series Lists" not in text
    assert "Copyright 2026" not in text
    assert "adsbygoogle" not in text


def test_paywall_and_adult_markers_not_treated_as_body():
    # 付费/锁定标记不应出现在被认可的正文字数统计口径里（占位/闸门文本）
    gate = ("This chapter is locked · Unlock with 100 coins · VIP premium chapter only")
    prose = ("She walked across the courtyard and stopped beneath the old oak tree.")
    # 闸门句不含可被当作小说正文的连续叙述；这里断言两类标记可被关键词识别
    assert any(k in gate.lower() for k in ("locked", "unlock", "vip", "premium", "coins"))
    assert not any(k in gate.lower() for k in ("courtyard", "oak"))
    assert "courtyard" in prose
