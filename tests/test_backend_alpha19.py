# -*- coding: utf-8 -*-
"""5.0.0-alpha.19 后端：/api/app-update 优先 raw 清单、API 回退与负缓存 TTL。"""
import base64
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import server  # noqa: E402


def _resp(payload: dict):
    r = mock.Mock()
    r.content = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    return r


class AppUpdateRawFirstTests(unittest.TestCase):
    def setUp(self):
        server.UPDATE_MANIFEST_CACHE.update(at=0.0, data={})
        # alpha.20：断言跟随当前根清单版本，避免每次发版硬编码旧版本导致 remote_stale。
        local = json.loads((ROOT / "app-manifest.json").read_text(encoding="utf-8"))
        self.cur_code = int(local["versionCode"])
        self.cur_name = local["versionName"]

    def test_raw_first_single_fetch_and_rebuild_https_url(self):
        remote = {"versionCode": self.cur_code, "versionName": self.cur_name,
                  "changelog": "raw first", "sha256": "a" * 64, "size": 123}
        calls = []

        def _fetch(url, **kw):
            calls.append(url)
            return _resp(remote)

        with mock.patch.object(server.p, "fetch", side_effect=_fetch):
            out = server.app_update_manifest()
        self.assertEqual(len(calls), 1)
        self.assertIn("raw.githubusercontent.com", calls[0])
        self.assertTrue(out["updateCheck"]["remote"])
        self.assertFalse(out["updateCheck"]["fallback"])
        self.assertEqual(out["updateCheck"]["reason"], "remote_ok")
        self.assertEqual(out["versionCode"], self.cur_code)
        self.assertIn(f"/v{self.cur_name}/mangjuan-{self.cur_name}.apk", out["apkUrl"])
        self.assertEqual(out["apkUrl"], out["mirrorUrl"])

    def test_raw_failure_falls_back_to_contents_api(self):
        remote = {"versionCode": self.cur_code, "versionName": self.cur_name, "changelog": "api"}
        inner = base64.b64encode(json.dumps(remote).encode()).decode()
        calls = []

        def _fetch(url, **kw):
            calls.append(url)
            if "raw.githubusercontent.com" in url:
                raise server.p.SourceError("ConnectionError")
            return _resp({"content": inner})

        with mock.patch.object(server.p, "fetch", side_effect=_fetch):
            out = server.app_update_manifest()
        self.assertEqual(len(calls), 2)
        self.assertIn("api.github.com", calls[1])
        self.assertTrue(out["updateCheck"]["remote"])
        self.assertEqual(out["versionCode"], self.cur_code)

    def test_transient_failure_negative_cache_is_short(self):
        calls = {"n": 0}

        def _raise(*a, **k):
            calls["n"] += 1
            raise server.p.SourceError("ConnectionError")

        with mock.patch.object(server.p, "fetch", side_effect=_raise):
            first = server.app_update_manifest()
            second = server.app_update_manifest()
            self.assertTrue(first["updateCheck"]["fallback"])
            self.assertEqual(first["updateCheck"]["reason"], "remote_unreachable")
            self.assertEqual(calls["n"], 2, "一次请求内 raw+api 各尝试一次")
            self.assertEqual(calls["n"], 2, "30s 负缓存内复用，不额外请求")
            self.assertEqual(first, second)
            server.UPDATE_MANIFEST_CACHE["at"] -= (server.UPDATE_MANIFEST_FALLBACK_TTL + 1)
            server.app_update_manifest()
            self.assertEqual(calls["n"], 4, "负缓存过期后应重试 raw+api")

    def test_stale_remote_keeps_300s_cache(self):
        calls = {"n": 0}

        def _stale(*a, **k):
            calls["n"] += 1
            return _resp({"versionCode": 1, "versionName": "0.0.1"})

        with mock.patch.object(server.p, "fetch", side_effect=_stale):
            first = server.app_update_manifest()
            second = server.app_update_manifest()
        self.assertEqual(first["updateCheck"]["reason"], "remote_stale")
        self.assertTrue(first["updateCheck"]["fallback"])
        self.assertEqual(calls["n"], 1)
        self.assertEqual(first, second)


if __name__ == "__main__":
    unittest.main()