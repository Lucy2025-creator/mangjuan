# -*- coding: utf-8 -*-
"""真实 MTU Web 服务契约补充测试（不启动真实服务，使用本地临时 HTTP mock）。

覆盖 5.0.0-alpha.2：
- 真实 MTU /auth/status + /auth/check 健康探测（未初始化、缺令牌、坏令牌、有效令牌）
- 旧版无认证服务回退兼容
- 默认请求体包含轻量消字 blur 与排字 renderer
- MTU 译文中的 [BR] / <br> 断行标记清理
"""
from __future__ import annotations

import io
import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from PIL import Image

import mtu_bridge


def _jpeg_bytes() -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (80, 120), (250, 250, 250)).save(out, "JPEG")
    return out.getvalue()


class _State:
    def __init__(self) -> None:
        self.need_setup = False
        self.valid_token = "good-token"
        self.legacy = False


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *args) -> None:
        pass

    def _json(self, code: int, payload: dict) -> None:
        data = json.dumps(payload).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:
        state: _State = self.server.state  # type: ignore[attr-defined]
        if state.legacy:
            if self.path == "/" :
                data = b"<html>legacy</html>"
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            else:
                self._json(404, {"detail": "not found"})
            return
        if self.path == "/":
            data = b"<html>mtu</html>"
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        if self.path == "/auth/status":
            self._json(200, {"need_setup": state.need_setup, "registration_enabled": False})
            return
        if self.path == "/auth/check":
            token = self.headers.get("X-Session-Token")
            valid = bool(token) and token == state.valid_token
            self._json(200, {"valid": valid, "message": "ok" if valid else "invalid"})
            return
        self._json(404, {"detail": "not found"})

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0") or 0)
        self.rfile.read(length)
        self._json(200, {"original_width": 100, "original_height": 100, "regions": []})


class RealMtuContractTests(unittest.TestCase):
    def setUp(self) -> None:
        self.state = _State()
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.httpd.state = self.state  # type: ignore[attr-defined]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.httpd.server_port}"

    def tearDown(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()

    def test_need_setup_is_not_ok(self) -> None:
        self.state.need_setup = True
        result = mtu_bridge.health(self.base, timeout=3)
        self.assertTrue(result["reachable"])
        self.assertFalse(result["ok"])
        self.assertTrue(result["needs_setup"])
        self.assertTrue(result["auth_required"])
        self.assertIn("创建管理员", result["message"])

    def test_missing_token_requires_auth(self) -> None:
        result = mtu_bridge.health(self.base, timeout=3)
        self.assertTrue(result["reachable"])
        self.assertFalse(result["ok"])
        self.assertTrue(result["auth_required"])
        self.assertFalse(result["authenticated"])

    def test_invalid_token_rejected(self) -> None:
        result = mtu_bridge.health(self.base, token="wrong", timeout=3)
        self.assertTrue(result["reachable"])
        self.assertFalse(result["ok"])
        self.assertTrue(result["auth_required"])
        self.assertIn("无效", result["message"])

    def test_valid_token_ok(self) -> None:
        result = mtu_bridge.health(self.base, token="good-token", timeout=3)
        self.assertTrue(result["ok"])
        self.assertFalse(result["auth_required"])
        self.assertTrue(result["authenticated"])

    def test_legacy_server_fallback_still_ok(self) -> None:
        self.state.legacy = True
        result = mtu_bridge.health(self.base, timeout=3)
        self.assertTrue(result["ok"])
        self.assertFalse(result["auth_required"])

    def test_default_config_includes_lightweight_inpainter_and_renderer(self) -> None:
        body = mtu_bridge.build_request(_jpeg_bytes(), translator="openai")
        cfg = body["config"]
        self.assertEqual(cfg["inpainter"]["inpainter"], "blur")
        self.assertEqual(cfg["render"]["renderer"], "default")
        self.assertFalse(cfg["translator"]["enable_streaming"])
        self.assertEqual(cfg["cli"]["attempts"], 2)
        override = mtu_bridge.build_request(_jpeg_bytes(), config={"render": {"renderer": "none"}})
        self.assertEqual(override["config"]["render"]["renderer"], "none")

    def test_br_markers_cleaned(self) -> None:
        payload = {
            "original_width": 1000,
            "original_height": 1000,
            "regions": [
                {"text": "a", "translation": "因为莫纳卡的衣[BR]服越来越多了",
                 "minX": 100, "minY": 100, "maxX": 500, "maxY": 300},
                {"text": "b", "translation": "hello<br/>world",
                 "minX": 100, "minY": 400, "maxX": 500, "maxY": 600},
            ],
        }
        lines = mtu_bridge.regions_to_lines(payload)
        self.assertEqual(lines[0]["zh"], "因为莫纳卡的衣服越来越多了")
        self.assertEqual(lines[1]["zh"], "hello world")


if __name__ == "__main__":
    unittest.main()