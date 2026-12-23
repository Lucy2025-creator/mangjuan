# -*- coding: utf-8 -*-
"""4.1.4：MangaDex API 请求必须带干净 API 标识，避免被 Anubis 验证页拦截。"""
import unittest
from unittest import mock

import providers


class DexApiHeadersTest(unittest.TestCase):
    def test_dex_json_uses_api_headers(self):
        captured = {}

        def fake_loader(loader, url, **kwargs):
            captured["url"] = url
            captured["kwargs"] = kwargs
            return {"ok": True}

        with mock.patch.object(providers, "retry_temporary", side_effect=fake_loader):
            result = providers.dex_json("/manga", params={"title": "One Piece", "limit": 2})

        self.assertEqual(result, {"ok": True})
        self.assertEqual(captured["url"], providers.DEX_API + "/manga")
        headers = captured["kwargs"]["extra_headers"]
        self.assertEqual(headers["Accept"], "application/json")
        self.assertIn("MangjuanReader", headers["User-Agent"])
        self.assertEqual(captured["kwargs"]["params"]["title"], "One Piece")

    def test_mangadex_search_calls_dex_json(self):
        payload = {"data": []}
        with mock.patch.object(providers, "dex_json", return_value=payload) as fake:
            rows = providers.mangadex("One Piece")
        self.assertEqual(rows, [])
        fake.assert_called_once()
        self.assertEqual(fake.call_args.args[0], "/manga")


if __name__ == "__main__":
    unittest.main()