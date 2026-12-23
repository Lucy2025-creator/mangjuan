# -*- coding: utf-8 -*-
"""mtu_bridge.py 单测：本地 127.0.0.1 临时端口 mock 上游，不访问外网。

覆盖：
- normalize_base 合法/非法地址；
- build_request：JPEG 直通、非 JPEG 转 JPEG、原图 bytes 不被修改、config 合并；
- translate_image：路径 /translate/json、body data URI、translator/target_lang、
  X-Session-Token 透传；
- regions_to_lines：归一化、越界 clamp、阅读顺序排序、去重、空译文跳过、
  translation_raw 兜底、box=None；
- 异常映射：401/403 -> MTUUnavailable，404/422/5xx/坏 JSON/无 regions；
- health：可达 / 不可达 / 需认证。
"""

import base64
import io
import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from PIL import Image

import mtu_bridge
from mtu_bridge import (
    MTUError,
    MTUInvalid,
    MTUUnavailable,
    build_request,
    health,
    normalize_base,
    regions_to_lines,
    translate_image,
)


# --------------------------------------------------------------------------- #
# 工具
# --------------------------------------------------------------------------- #

def _image_bytes(fmt: str, size: tuple[int, int] = (16, 16),
                 color: tuple[int, int, int] = (120, 120, 120)) -> bytes:
    im = Image.new("RGB", size, color)
    buf = io.BytesIO()
    im.save(buf, format=fmt, quality=80)
    return buf.getvalue()


def _jpeg_bytes() -> bytes:
    return _image_bytes("JPEG")


def _png_bytes() -> bytes:
    return _image_bytes("PNG")


class _MockState:
    """mock 上游可变状态（按用例覆盖）。"""

    def __init__(self) -> None:
        self.status = 200
        self.payload: dict = {}
        self.raw_response: bytes | None = None
        self.requests: list[dict] = []


class _MockHandler(BaseHTTPRequestHandler):
    def log_message(self, *args) -> None:  # 静默访问日志
        pass

    def _read_body(self) -> bytes:
        length = int(self.headers.get("Content-Length", 0) or 0)
        return self.rfile.read(length) if length else b""

    def _respond(self, state: _MockState) -> None:
        if state.raw_response is not None:
            data = state.raw_response
            ctype = "text/plain; charset=utf-8"
        else:
            data = json.dumps(state.payload, ensure_ascii=False).encode("utf-8")
            ctype = "application/json"
        self.send_response(state.status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:
        state: _MockState = self.server.state  # type: ignore[attr-defined]
        state.requests.append({
            "method": "GET",
            "path": self.path,
            "headers": dict(self.headers),
            "body": b"",
        })
        self._respond(state)

    def do_POST(self) -> None:
        state: _MockState = self.server.state  # type: ignore[attr-defined]
        body = self._read_body()
        state.requests.append({
            "method": "POST",
            "path": self.path,
            "headers": dict(self.headers),
            "body": body,
        })
        self._respond(state)


class MTUBridgeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.state = _MockState()
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), _MockHandler)
        self.httpd.state = self.state  # type: ignore[attr-defined]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        self.addCleanup(self._cleanup)

    def _cleanup(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=2)

    # ------------------------------------------------------------------ #
    # normalize_base
    # ------------------------------------------------------------------ #

    def test_normalize_base_valid(self) -> None:
        self.assertEqual(
            normalize_base("http://127.0.0.1:8000/"),
            "http://127.0.0.1:8000",
        )
        self.assertEqual(
            normalize_base("HTTPS://Example.COM/"),
            "https://example.com",
        )
        self.assertEqual(
            normalize_base("127.0.0.1:9000"),
            "http://127.0.0.1:9000",
        )

    def test_normalize_base_invalid(self) -> None:
        for bad in ("", "   ", "ftp://example.com", "://nohost", "not a url"):
            with self.assertRaises(ValueError):
                normalize_base(bad)

    # ------------------------------------------------------------------ #
    # build_request
    # ------------------------------------------------------------------ #

    def test_build_request_jpeg_passthrough_and_original_untouched(self) -> None:
        orig = _jpeg_bytes()
        snapshot = bytes(orig)

        body = build_request(orig, source_lang="ja", target_lang="CHS",
                             translator="openai")

        self.assertTrue(body["image"].startswith("data:image/jpeg;base64,"))
        encoded = body["image"].split(",", 1)[1]
        decoded = base64.b64decode(encoded)
        self.assertEqual(decoded, snapshot)  # JPEG 直通，字节一致
        self.assertEqual(bytes(orig), snapshot)  # 原输入未被修改

        cfg = body["config"]
        self.assertEqual(cfg["translator"]["translator"], "openai")
        self.assertEqual(cfg["translator"]["target_lang"], "CHS")
        self.assertEqual(cfg["translator"]["source_lang"], "ja")

    def test_build_request_non_jpeg_converted_to_jpeg(self) -> None:
        png = _png_bytes()
        self.assertTrue(png[:8] == b"\x89PNG\r\n\x1a\n")  # PNG 魔数

        body = build_request(png)
        encoded = body["image"].split(",", 1)[1]
        decoded = base64.b64decode(encoded)

        self.assertEqual(decoded[:3], b"\xff\xd8\xff")  # 输出 JPEG
        with Image.open(io.BytesIO(decoded)) as im:
            self.assertEqual(im.format, "JPEG")
        self.assertTrue(png[:8] == b"\x89PNG\r\n\x1a\n")  # 原图仍是 PNG

    def test_build_request_config_override_merge(self) -> None:
        body = build_request(
            _jpeg_bytes(),
            translator="gemini",
            config={"translator": {"target_lang": "ENG"},
                    "ocr": {"ocr": "mocr"}},
        )
        cfg = body["config"]
        self.assertEqual(cfg["translator"]["translator"], "gemini")
        self.assertEqual(cfg["translator"]["target_lang"], "ENG")  # 覆盖
        self.assertEqual(cfg["ocr"]["ocr"], "mocr")               # 覆盖
        self.assertEqual(cfg["detector"]["detector"], "default")  # 默认保留

    # ------------------------------------------------------------------ #
    # translate_image：成功链路 / 头部 / body
    # ------------------------------------------------------------------ #

    def _success_payload(self) -> dict:
        return {
            "original_width": 1000,
            "original_height": 1000,
            "regions": [
                # 同行右侧（阅读顺序：右 -> 左）
                {"text": "右の泡", "translation": "右侧气泡",
                 "minX": 800, "minY": 100, "maxX": 900, "maxY": 200},
                {"text": "左の泡", "translation": "左侧气泡",
                 "minX": 100, "minY": 100, "maxX": 200, "maxY": 200},
                # 空译文 -> 跳过
                {"text": "空", "translation": "", "translation_raw": ""},
                # 重复 text+box -> 去重
                {"text": "重複", "translation": "重复译文",
                 "minX": 300, "minY": 400, "maxX": 400, "maxY": 500},
                {"text": "重複", "translation": "重复译文",
                 "minX": 300, "minY": 400, "maxX": 400, "maxY": 500},
            ],
        }

    def test_translate_success_request_and_response(self) -> None:
        self.state.payload = self._success_payload()
        token = "secret-token-123"

        result = translate_image(
            _jpeg_bytes(),
            base=self.base,
            token=token,
            source_lang="ja",
            target_lang="CHS",
            translator="openai",
            timeout=10,
        )

        # 请求路径 / 头部 / body
        self.assertEqual(len(self.state.requests), 1)
        req = self.state.requests[0]
        self.assertEqual(req["method"], "POST")
        self.assertEqual(req["path"], "/translate/json")
        self.assertEqual(req["headers"].get("X-Session-Token"), token)
        self.assertEqual(req["headers"].get("Content-Type"), "application/json")

        sent = json.loads(req["body"].decode("utf-8"))
        self.assertTrue(sent["image"].startswith("data:image/jpeg;base64,"))
        self.assertEqual(sent["config"]["translator"]["translator"], "openai")
        self.assertEqual(sent["config"]["translator"]["target_lang"], "CHS")

        # 结果：排序（右先于左）、跳过空译文、去重
        lines = result["lines"]
        self.assertEqual(len(lines), 3)
        self.assertEqual(lines[0]["jp"], "右の泡")
        self.assertEqual(lines[0]["zh"], "右侧气泡")
        self.assertEqual(lines[0]["box"], [800, 100, 900, 200])
        self.assertEqual(lines[1]["jp"], "左の泡")
        self.assertEqual(lines[1]["zh"], "左侧气泡")
        self.assertEqual(lines[1]["box"], [100, 100, 200, 200])
        self.assertEqual(lines[2]["jp"], "重複")

        meta = result["meta"]
        self.assertEqual(meta["upstream_base"], normalize_base(self.base))
        self.assertEqual(meta["translator"], "openai")
        self.assertEqual(meta["target_lang"], "CHS")
        self.assertEqual(meta["source_lang"], "ja")
        self.assertEqual(meta["width"], 1000)
        self.assertEqual(meta["height"], 1000)
        self.assertEqual(meta["raw_regions"], 5)
        self.assertIsInstance(meta["elapsed_ms"], float)

    def test_translate_no_token_header_when_empty(self) -> None:
        self.state.payload = self._success_payload()
        translate_image(_jpeg_bytes(), base=self.base, token="", timeout=10)
        req = self.state.requests[0]
        self.assertNotIn("X-Session-Token", req["headers"])

    # ------------------------------------------------------------------ #
    # regions_to_lines：坐标 / 兜底 / 排序 / 上限
    # ------------------------------------------------------------------ #

    def test_coords_normalize_and_clamp(self) -> None:
        payload = {
            "original_width": 1000,
            "original_height": 1000,
            "regions": [
                # 越界 -> clamp 到 0..1000
                {"text": "外", "translation": "越界",
                 "minX": -50, "minY": -10, "maxX": 1200, "maxY": 1100},
                # 宽高字段
                {"text": "尺", "translation": "宽高",
                 "x": 200, "y": 300, "width": 100, "height": 80},
            ],
        }
        lines = regions_to_lines(payload)
        by_jp = {ln["jp"]: ln for ln in lines}
        self.assertEqual(by_jp["外"]["box"], [0, 0, 1000, 1000])
        self.assertEqual(by_jp["尺"]["box"], [200, 300, 300, 380])

    def test_box_none_when_no_size_or_invalid(self) -> None:
        # 无尺寸 -> box=None
        payload = {"regions": [
            {"text": "無寸", "translation": "无尺寸",
             "minX": 10, "minY": 20, "maxX": 110, "maxY": 120},
        ]}
        lines = regions_to_lines(payload)
        self.assertEqual(lines[0]["box"], None)

        # 非法坐标（x1==x2）-> box=None
        payload2 = {
            "original_width": 1000, "original_height": 1000,
            "regions": [
                {"text": "潰", "translation": "退化框",
                 "minX": 500, "minY": 100, "maxX": 500, "maxY": 200},
            ],
        }
        lines2 = regions_to_lines(payload2)
        self.assertEqual(lines2[0]["box"], None)

    def test_translation_raw_fallback(self) -> None:
        payload = {
            "original_width": 1000, "original_height": 1000,
            "regions": [
                {"text": "原文", "translation": None, "translation_raw": "备用译文"},
            ],
        }
        lines = regions_to_lines(payload)
        self.assertEqual(lines[0]["zh"], "备用译文")

    def test_reading_order_top_down_then_right_left(self) -> None:
        payload = {
            "original_width": 1000, "original_height": 1000,
            "regions": [
                # 下排左侧
                {"text": "左下", "translation": "下左",
                 "minX": 100, "minY": 700, "maxX": 200, "maxY": 800},
                # 上排右侧
                {"text": "上右", "translation": "上右",
                 "minX": 800, "minY": 100, "maxX": 900, "maxY": 200},
                # 上排左侧
                {"text": "上左", "translation": "上左",
                 "minX": 100, "minY": 100, "maxX": 200, "maxY": 200},
            ],
        }
        lines = regions_to_lines(payload)
        self.assertEqual([ln["jp"] for ln in lines], ["上右", "上左", "左下"])

    def test_lines_capped_at_24(self) -> None:
        regions = []
        for i in range(30):
            regions.append({"text": f"文{i}", "translation": f"译{i}",
                            "minX": i * 30, "minY": 100,
                            "maxX": i * 30 + 20, "maxY": 200})
        payload = {"original_width": 1000, "original_height": 1000,
                   "regions": regions}
        lines = regions_to_lines(payload)
        self.assertEqual(len(lines), mtu_bridge.MAX_LINES)

    # ------------------------------------------------------------------ #
    # 异常映射
    # ------------------------------------------------------------------ #

    def test_401_and_403_unavailable(self) -> None:
        for status in (401, 403):
            self.state.status = status
            self.state.payload = {"detail": "denied"}
            with self.assertRaises(MTUUnavailable) as ctx:
                translate_image(_jpeg_bytes(), base=self.base, token="x", timeout=10)
            self.assertNotIn("x", str(ctx.exception))  # 不泄露 token
            self.assertIsInstance(ctx.exception, MTUError)

    def test_404_and_422_invalid(self) -> None:
        self.state.status = 404
        with self.assertRaises(MTUInvalid):
            translate_image(_jpeg_bytes(), base=self.base, timeout=10)

        self.state.status = 422
        self.state.payload = {"detail": "Invalid image data"}
        with self.assertRaises(MTUInvalid):
            translate_image(_jpeg_bytes(), base=self.base, timeout=10)

    def test_5xx_unavailable(self) -> None:
        self.state.status = 500
        self.state.payload = {"detail": "boom"}
        with self.assertRaises(MTUUnavailable):
            translate_image(_jpeg_bytes(), base=self.base, timeout=10)

    def test_bad_json_invalid(self) -> None:
        self.state.status = 200
        self.state.raw_response = b"this is not json"
        with self.assertRaises(MTUInvalid):
            translate_image(_jpeg_bytes(), base=self.base, timeout=10)

    def test_no_regions_invalid(self) -> None:
        self.state.payload = {"regions": []}
        with self.assertRaises(MTUInvalid):
            translate_image(_jpeg_bytes(), base=self.base, timeout=10)

    def test_connection_failure_unavailable(self) -> None:
        # 指向一个未监听端口
        dead = "http://127.0.0.1:1"
        with self.assertRaises(MTUUnavailable):
            translate_image(_jpeg_bytes(), base=dead, timeout=2)

    # ------------------------------------------------------------------ #
    # health
    # ------------------------------------------------------------------ #

    def test_health_reachable(self) -> None:
        self.state.status = 200
        result = health(self.base, timeout=5)
        self.assertTrue(result["reachable"])
        self.assertTrue(result["ok"])
        self.assertFalse(result["auth_required"])
        self.assertEqual(result["status"], 200)

    def test_health_auth_required(self) -> None:
        self.state.status = 401
        result = health(self.base, token="t", timeout=5)
        self.assertTrue(result["reachable"])
        self.assertFalse(result["ok"])
        self.assertTrue(result["auth_required"])
        self.assertEqual(result["status"], 401)

    def test_health_unreachable(self) -> None:
        result = health("http://127.0.0.1:1", timeout=2)
        self.assertFalse(result["reachable"])
        self.assertFalse(result["ok"])
        self.assertFalse(result["auth_required"])
        self.assertIsNone(result["status"])

    def test_health_invalid_address(self) -> None:
        result = health("ftp://bad", timeout=2)
        self.assertFalse(result["reachable"])
        self.assertFalse(result["ok"])
        self.assertIn("非法", result["message"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
