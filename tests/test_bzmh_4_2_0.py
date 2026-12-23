# -*- coding: utf-8 -*-
"""4.2.0：包子漫画新版解码器与单数字图页过滤回归。"""
import base64
import json
import unittest

import chinese_comics
import providers


def encode_bzmh_payload(rows):
    """按线上编码规则反向构造一份 encoded，用于锁住解码器。"""
    raw = json.dumps(rows, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    b64 = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    mapped = "".join(chinese_comics.BZMH_IN_ALPHA[chinese_comics.BZMH_OUT_ALPHA.index(ch)]
                     for ch in b64)
    chunks = [mapped[pos:pos + 7] for pos in range(0, len(mapped), 7)]
    transformed = "".join(chunk[::-1] if index % 2 else chunk for index, chunk in enumerate(chunks))
    total = len(transformed)
    tail_size = total // 3
    first_size = (total - tail_size) // 2
    middle_size = total - tail_size - first_size
    first = transformed[tail_size:tail_size + first_size]
    middle = transformed[tail_size + first_size:tail_size + first_size + middle_size]
    tail = transformed[:tail_size]
    body = first + "kD" + middle + "W4s" + tail
    return "J7r" + body + "nQ"


class BzmhDecoderTest(unittest.TestCase):
    def test_decode_roundtrip(self):
        rows = [
            {"order": 1, "url": "/scomic/haizeiwangaisi-boichi/0/0-4hip/1.webp"},
            {"order": 2, "url": "/scomic/haizeiwangaisi-boichi/0/0-4hip/2.webp"},
            {"order": 10, "url": "/scomic/haizeiwangaisi-boichi/0/0-4hip/10.webp"},
        ]
        encoded = encode_bzmh_payload(rows)
        self.assertEqual(chinese_comics.bzmh_decode_images({"images": encoded, "line": "2"}), rows)

    def test_rejects_bad_prefix_and_checksum(self):
        encoded = encode_bzmh_payload([{"order": 1, "url": "/scomic/a/0/b/1.webp"}])
        with self.assertRaises(providers.SourceError):
            chinese_comics.bzmh_decode_images({"images": "X" + encoded[1:]})
        with self.assertRaises(providers.SourceError):
            chinese_comics.bzmh_decode_images({"images": encoded.replace("W4s", "BAD")})


class BzmhImageRuleTest(unittest.TestCase):
    def test_image_hosts_and_paths(self):
        self.assertTrue(chinese_comics.bzmh_image(
            "https://c-nd2-1.6wm.top/scomic/haizeiwangaisi-boichi/0/0-4hip/1.webp"))
        self.assertTrue(chinese_comics.bzmh_image(
            "https://c-nd3-1.6wm.top/scomic/a-b/12/x_y/45.png"))
        self.assertFalse(chinese_comics.bzmh_image(
            "https://c-nd2-1.6wm.top/scomic/a/0/b/1.webp?x=1"))
        self.assertFalse(chinese_comics.bzmh_image(
            "https://evil.example/scomic/a/0/b/1.webp"))
        self.assertFalse(chinese_comics.bzmh_image(
            "https://c-nd2-1.6wm.top/manga/cover.webp"))


class CleanPagesSingleDigitTest(unittest.TestCase):
    def test_single_digit_pages_kept_with_logo(self):
        pages = ["https://img.example.com/logo.png"] + [
            "https://img.example.com/p/%d.webp" % n for n in range(1, 13)
        ]
        cleaned = providers.clean_pages(pages)
        self.assertEqual(len(cleaned), 12)
        self.assertTrue(cleaned[0].endswith("/1.webp"))
        self.assertTrue(cleaned[-1].endswith("/12.webp"))

    def test_dimension_suffix_still_ignored(self):
        self.assertIsNone(providers._page_number("https://img.example.com/cover-320x426.webp"))
        self.assertEqual(providers._page_number("https://img.example.com/7.webp"), 7)


if __name__ == "__main__":
    unittest.main()