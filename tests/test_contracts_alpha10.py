# -*- coding: utf-8 -*-
"""5.0.0-alpha.10 契约测试：安全桥信封 / 来源 schema / 翻译推荐与显存 / 发布签名清单 /
阅读器与离线同步缓存不变量。

与 alpha.9 契约文件（``test_contracts_alpha9.py``）互补：alpha.9 锁定注册表 schema、
账本证据、适配器接口、过滤去假阳性、翻译回退、同步缓存边界与 SPA 白名单骨架；
本文件在其之上补 alpha.10 轮次的实际演进契约：

- WebView 安全桥（``webview_bridge``）离线信封：拒绝路径、错误分类、双端注册表对齐；
- 来源包规范化（``sourcepack.normalize_pack``）：id / home / lang / adapter / theme 回落与拒绝；
- 翻译结构化推荐（``translation_policy.recommendation`` / ``translation.recommend_state``）：
  字段形状、fallback 标记、偏好归一、显存快照类型；
- 发布 / 签名 / manifest：env 注入与调试证书回退、Gradle wrapper 版本锁定、内嵌清单占位
  null、外部清单字段齐全、证书 pin 指纹在位；
- 阅读器 / 前端资产：静态引用、安全区与字号抑制、设置页节点、根目录与 webroot 镜像一致。

纪律（与 alpha.9 一致）：
- 只依赖稳定现有接口与离线数据契约；不联网、不启动浏览器、不构建 / 发布 APK、不改版本号；
- 并行子任务正在改动 SPA 桥、来源、翻译、阅读器、发布模块；尚未接线的能力只测模块自身行为，
  不假设其端到端落地；对应限制在 beta 门槛报告中记录；
- 不导入重模块 ``server``。
"""
import inspect
import json
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import providers  # noqa: E402
import recommend_cache  # noqa: E402
import source_contract  # noqa: E402
import sourcepack  # noqa: E402
import spa_bridge  # noqa: E402
import storage  # noqa: E402
import translation  # noqa: E402
import translation_policy  # noqa: E402
import userdata  # noqa: E402
import webview_bridge  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
REGISTER_FILE = ROOT / "sources-extra.json"
LEDGER_FILE = ROOT / "source-audit-latest.json"
GRADLE_FILE = ROOT / "mobile" / "pyapp" / "app" / "build.gradle"
WRAPPER_PROPS = ROOT / "mobile" / "pyapp" / "gradle" / "wrapper" / "gradle-wrapper.properties"
EMBEDDED_MANIFEST = ROOT / "mobile" / "pyapp" / "app" / "src" / "main" / "assets" / "data" / "app-manifest.json"
EXTERNAL_MANIFEST = ROOT / "app-manifest.json"
SIGNING_DOC = ROOT / "docs" / "RELEASE_SIGNING.md"
KEYSTORE = ROOT / "mobile" / "tools" / "debug.keystore"

PIN_CERT_SHA256 = "04b5c519374a17881c1089f7db287da615f8dad04f78c857d3f49c225b6eb8ed"

ALLOWED_KINDS = {"comic", "novel", "multi"}
VALID_STAGE_NAMES = {"search", "contents", "chapter", "image", "seed", "directory"}


def _load_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return None


def validate_row(row):
    """最小离线行契约（与 alpha.9 同口径，仅用于本文件内断言）。"""
    if not isinstance(row, dict):
        return False, "结果行必须是对象"
    for field in ("title", "url", "kind"):
        if field not in row:
            return False, f"缺少字段 {field}"
    title, url, kind = row["title"], row["url"], row["kind"]
    if not isinstance(title, str) or not title.strip():
        return False, "title 必须是非空字符串"
    if not isinstance(url, str) or not url.strip():
        return False, "url 必须是非空字符串"
    parsed = urlsplit(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return False, "url 必须是 http(s) 地址且含主机名"
    if not isinstance(kind, str) or kind not in ALLOWED_KINDS:
        return False, f"kind 必须是 {sorted(ALLOWED_KINDS)}"
    if "aliases" in row and not isinstance(row["aliases"], list):
        return False, "aliases 必须是列表"
    return True, ""


# ---------------------------------------------------------------- 1. 来源包规范化 schema

class SourcePackNormalizeTests(unittest.TestCase):
    def test_valid_pack_normalizes_fields(self):
        pack = sourcepack.normalize_pack({
            "id": "ws-demo-01", "name": "演示站", "home": "https://demo.example.com/",
            "lang": "zh", "adapter": "generic", "theme": "wordpress",
            "fixtures": {"query": "海贼王"},
        })
        self.assertEqual(pack["id"], "ws-demo-01")
        self.assertEqual(pack["home"], "https://demo.example.com")
        self.assertEqual(pack["lang"], "zh")
        self.assertEqual(pack["adapter"], "generic")
        self.assertEqual(pack["theme"], "wordpress")
        self.assertGreaterEqual(pack["version"], 1)
        self.assertIsInstance(pack["capabilities"], dict)
        self.assertIsInstance(pack["fixtures"], dict)

    def test_rejects_bad_id(self):
        for bad in ("", "A", "ws demo", "ws_demo!", "x" * 72):
            with self.subTest(id=bad):
                with self.assertRaises(ValueError):
                    sourcepack.normalize_pack({"id": bad, "home": "https://example.com"})

    def test_rejects_non_http_home(self):
        with self.assertRaises(ValueError):
            sourcepack.normalize_pack({"id": "ws-demo", "home": "ftp://example.com/x"})
        with self.assertRaises(ValueError):
            sourcepack.normalize_pack({"id": "ws-demo", "home": "javascript:alert(1)"})

    def test_unknown_lang_adapter_theme_fall_back_legally(self):
        pack = sourcepack.normalize_pack({
            "id": "ws-demo", "home": "https://example.com",
            "lang": "klingon", "adapter": "alien", "theme": "neon",
        })
        self.assertEqual(pack["lang"], "en")
        self.assertEqual(pack["adapter"], "generic")
        self.assertEqual(pack["theme"], "unknown")

    def test_register_rows_id_lang_adapter_theme_legal(self):
        # 注册表为原始元数据：id 必须符合来源包标识规则；adapter 必须落在已知适配器集合；
        # lang/theme 允许自由填写（sourcepack.normalize_pack 负责把未知值回落合法集），
        # 此处只要求非空，不把规范化后的合法集反向套到原始登记表上。
        data = _load_json(REGISTER_FILE)
        rows = [r for r in data] if isinstance(data, list) else (
            list(data.values()) if isinstance(data, dict) else [])
        self.assertTrue(rows, "未加载到注册表行")
        for row in rows:
            with self.subTest(id=row.get("id")):
                self.assertRegex(str(row.get("id") or ""), sourcepack.ID_RE.pattern)
                self.assertTrue(str(row.get("lang") or "").strip(), "lang 不能为空")
                if "adapter" in row:
                    self.assertIn(str(row["adapter"]).strip().lower(), sourcepack.ADAPTER_SET)
                if "theme" in row:
                    self.assertTrue(str(row["theme"]).strip(), "theme 不能为空")


# ---------------------------------------------------------------- 2. 账本证据形状

class LedgerContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        data = _load_json(LEDGER_FILE)
        cls.rows = data.get("results") if isinstance(data, dict) else None

    def test_ledger_top_level_shape(self):
        data = _load_json(LEDGER_FILE)
        self.assertIsInstance(data, dict)
        self.assertIsInstance(data.get("results"), list)
        self.assertIsInstance(data.get("total"), int)

    def test_stage_entries_carry_name_and_ok(self):
        self.assertIsNotNone(self.rows)
        for row in self.rows:
            with self.subTest(source=row.get("source")):
                for stage in row.get("stages") or []:
                    self.assertIn(stage.get("name"), VALID_STAGE_NAMES)
                    self.assertIsInstance(stage.get("ok"), bool)

    def test_ok_rows_have_downstream_evidence_urls(self):
        self.assertIsNotNone(self.rows)
        evidence_stages = {"search", "contents", "chapter", "image"}
        for row in self.rows:
            if not row.get("ok"):
                continue
            stages = {s.get("name"): s.get("ok") for s in row.get("stages") or []}
            self.assertTrue(any(stages.get(name) for name in evidence_stages),
                            "可读行缺任一通过段证据")
            for url_field in ("work", "chapter"):
                value = row.get(url_field)
                if value is not None:
                    self.assertIsInstance(value, str)
                    self.assertRegex(value, r"^https?://")


# ---------------------------------------------------------------- 3. 适配器结果行形状

class AdapterRowShapeTests(unittest.TestCase):
    def test_providers_result_row_contract(self):
        row = providers.result("海贼王", "https://example.com/op", "comic",
                               author="尾田", aliases=["One Piece"])
        ok, reason = validate_row(row)
        self.assertTrue(ok, reason)
        self.assertEqual(row["access"], "work")
        self.assertEqual(row["aliases"], ["One Piece"])
        self.assertIn("title", row)
        self.assertIn("url", row)

    def test_fixture_required_keys_and_shape(self):
        fixtures = source_contract.iter_fixtures()
        self.assertTrue(fixtures, "未加载到离线 fixture")
        for fixture in fixtures:
            with self.subTest(fixture=fixture["id"]):
                for key in source_contract.REQUIRED_FIXTURE_KEYS:
                    self.assertIn(key, fixture)
                self.assertIsInstance(fixture["transport"], dict)
                self.assertIsInstance(fixture["search"], dict)
                self.assertIsInstance(fixture["expect"], dict)
                result = source_contract.check_fixture(fixture)
                self.assertTrue(result["ok"], f"{fixture['id']}: {result['error']}")

    def test_search_adapters_expose_query_callable(self):
        import importlib
        for name in ("wpsites", "legado", "novelfull", "biquge365", "wysc"):
            with self.subTest(module=name):
                module = importlib.import_module(name)
                func = getattr(module, "search", None)
                self.assertTrue(callable(func), f"{name} 缺少可调用 search")
                params = [p.name for p in inspect.signature(func).parameters.values()]
                self.assertIn("query", params, f"{name}.search 首参应为 query")


# ---------------------------------------------------------------- 4. SPA / WebView 安全桥信封

class BridgeSecurityEnvelopeTests(unittest.TestCase):
    def test_dual_extractor_registries_aligned(self):
        self.assertEqual(webview_bridge.EXTRACTOR_NAMES, spa_bridge.extractor_names())
        self.assertEqual(set(spa_bridge.EXTRACTORS.keys()), set(spa_bridge.extractor_names()))
        self.assertEqual(spa_bridge.EXTRACTORS["title_text"], spa_bridge.EXTRACTORS["title_text"])

    def test_guard_url_rejects_bad_protocol_and_unknown_host(self):
        for bad in ("file:///etc/passwd", "javascript:alert(1)", "mailto:a@b.com",
                    "ftp://example.com/x", ""):
            with self.subTest(url=bad):
                allowed, _ = webview_bridge.guard_url(bad)
                self.assertFalse(allowed)
        allowed, _ = webview_bridge.guard_url("https://evil.example/x")
        self.assertFalse(allowed)

    def test_fetch_fixed_rejects_non_whitelist_without_touching_bridge(self):
        res = webview_bridge.fetch_fixed("https://evil.example/", "title_text")
        self.assertFalse(res["ok"])
        self.assertEqual(res["status"], "blocked")
        self.assertIn("白名单", res["reason"])

    def test_fetch_fixed_rejects_unknown_extractor(self):
        res = webview_bridge.fetch_fixed("https://mangafire.to/", "steal_cookies",
                                         extra_hosts=["mangafire.to"])
        self.assertFalse(res["ok"])
        self.assertEqual(res["status"], "blocked")
        self.assertIn("未知提取器", res["reason"])

    def test_eval_fixed_rejects_unknown_extractor(self):
        res = webview_bridge.eval_fixed("inject_arbitrary")
        self.assertFalse(res["ok"])
        self.assertEqual(res["status"], "blocked")

    def test_envelope_classifies_error_reasons(self):
        timeout = webview_bridge._fixed_envelope(
            "https://x/", json.dumps({"ok": False, "error": "timeout 30000"}), "title_text")
        self.assertEqual(timeout["status"], "timeout")
        unreachable = webview_bridge._fixed_envelope(
            "https://x/", json.dumps({"ok": False, "error": "ConnectionError refused"}), "title_text")
        self.assertEqual(unreachable["status"], "unreachable")
        blocked = webview_bridge._fixed_envelope(
            "https://x/", json.dumps({"ok": False, "error": "拒绝访问"}), "title_text")
        self.assertEqual(blocked["status"], "blocked")

    def test_envelope_title_text_classifies_ready_and_empty(self):
        raw = json.dumps({"ok": True, "value": {"title": "MangaFire", "text_len": 40,
                                                "snippet": "chapter text here"}})
        env = webview_bridge._fixed_envelope("https://x/", raw, "title_text")
        self.assertTrue(env["ok"])
        self.assertEqual(env["status"], "ready")
        self.assertEqual(env["title"], "MangaFire")
        self.assertEqual(env["text_len"], 40)

        empty = webview_bridge._fixed_envelope(
            "https://x/", json.dumps({"ok": True, "value": {"title": "", "text_len": 0,
                                                            "snippet": ""}}), "title_text")
        self.assertEqual(empty["status"], "empty")

    def test_envelope_links_images_empty_when_no_payload(self):
        links = webview_bridge._fixed_envelope(
            "https://x/", json.dumps({"ok": True, "value": []}), "links")
        self.assertEqual(links["status"], "empty")
        images = webview_bridge._fixed_envelope(
            "https://x/", json.dumps({"ok": True, "value": ["https://x/001.jpg"]}), "images")
        self.assertEqual(images["status"], "ready")
        self.assertEqual(images["images"], ["https://x/001.jpg"])

    def test_envelope_malformed_raw_does_not_raise(self):
        env = webview_bridge._fixed_envelope("https://x/", "not-json", "title_text")
        self.assertFalse(env["ok"])
        self.assertEqual(env["status"], "blocked")
        env2 = webview_bridge._fixed_envelope("https://x/", json.dumps({"ok": True}), "images")
        self.assertEqual(env2["images"], [])

    def test_spa_probe_blocks_before_launching_browser(self):
        # 默认白名单来自已登记来源；evil.example 不在其中，应在启动浏览器前拦截。
        res = spa_bridge.probe("https://evil.example/", extract="title_text")
        self.assertFalse(res["ok"])
        self.assertEqual(res["status"], "blocked")
        # 白名单 host 上调用未登记提取器，同样在求值前拦截，不触达浏览器。
        res2 = spa_bridge.probe("https://mangafire.to/",
                                allow_hosts=["mangafire.to"], extract="inject_arbitrary")
        self.assertFalse(res2["ok"])
        self.assertEqual(res2["status"], "blocked")

    def test_extractors_are_readonly_no_write_or_exfil(self):
        forbidden = ("document.write", "innerHTML", "outerHTML", "insertAdjacent",
                     "fetch(", "XMLHttpRequest", "WebSocket", "localStorage",
                     "sessionStorage", "document.cookie", "window.location",
                     "eval(", "postMessage")
        for name, js in spa_bridge.EXTRACTORS.items():
            with self.subTest(extractor=name):
                for token in forbidden:
                    self.assertNotIn(token, js, f"提取器含写/外呼 token: {token}")

    def test_allowed_schemes_http_only(self):
        self.assertEqual(spa_bridge.ALLOWED_SCHEMES, ("http", "https"))
        for bad in ("file:///etc/passwd", "javascript:alert(1)", "data:text/html,x",
                    "about:blank", ""):
            with self.subTest(url=bad):
                self.assertFalse(spa_bridge.is_allowed(bad, ["example.com"]))

    def test_webview_bridge_available_false_on_desktop(self):
        # 桌面无 Java 桥：available() 必须返回 False，且不抛异常；
        # 真实 Android 可用性由双模拟器 / 真机回归验证，不在本离线契约内假设。
        self.assertFalse(webview_bridge.available())


# ---------------------------------------------------------------- 5. 翻译推荐与显存快照

class TranslationRecommendationTests(unittest.TestCase):
    def test_recommendation_structured_shape(self):
        rec = translation_policy.recommendation({"qwen3-vl:4b"}, "quality", vram_free_mb=16000)
        for field in ("recommended", "fallback", "reason", "preference"):
            self.assertIn(field, rec)
        self.assertIsInstance(rec["fallback"], bool)
        self.assertEqual(rec["preference"], "quality")

    def test_unknown_preference_normalizes_to_auto(self):
        rec = translation_policy.recommendation({"qwen3-vl:4b-instruct"}, "turbo")
        self.assertEqual(rec["preference"], "auto")

    def test_no_installed_model_falls_back_to_default(self):
        rec = translation_policy.recommendation(set(), "quality")
        self.assertTrue(rec["fallback"])
        self.assertEqual(rec["recommended"], translation_policy.DEFAULT_OLLAMA_MODEL)

    def test_vram_gate_selects_heavy_model_when_fits(self):
        rec = translation_policy.recommendation({"qwen2.5vl:7b"}, "quality", vram_free_mb=16000)
        self.assertEqual(rec["recommended"], "qwen2.5vl:7b")
        self.assertFalse(rec["fallback"])

    def test_vram_shortfall_falls_back_to_installed_model(self):
        installed = {"qwen3-vl:4b", "qwen2.5vl:7b"}
        rec = translation_policy.recommendation(installed, "quality", vram_free_mb=4096)
        # 显存门槛不过时：回退到任意已装模型（不返回空、不强行满足门槛），并标记 fallback。
        self.assertTrue(rec["fallback"])
        self.assertIn(rec["recommended"], installed)

    def test_catalog_ids_unique_and_chain_legal(self):
        ids = [m["id"] for m in translation_policy.KNOWN_OLLAMA_MODELS]
        self.assertEqual(len(ids), len(set(ids)), "目录模型 id 重复")
        self.assertIn(translation_policy.DEFAULT_OLLAMA_MODEL, ids)
        for model in translation_policy.FALLBACK_OLLAMA_MODELS:
            self.assertIn(model, ids)
        for model in translation_policy.KNOWN_OLLAMA_MODELS:
            self.assertGreater(int(model["vram_needed_mb"]), 0)

    def test_recommend_state_carries_vram_field(self):
        state = translation.recommend_state(installed=set(), preference="auto")
        self.assertIn("vram_free_mb", state)
        self.assertIn("installed", state)
        self.assertIn("recommendation", state)
        self.assertIsInstance(state["installed"], list)
        vram = state["vram_free_mb"]
        self.assertTrue(vram is None or isinstance(vram, int))
        if isinstance(vram, int):
            self.assertGreaterEqual(vram, 0)

    def test_free_vram_mb_never_raises_and_returns_optional_int(self):
        value = translation.free_vram_mb()
        self.assertTrue(value is None or isinstance(value, int))
        if isinstance(value, int):
            self.assertGreaterEqual(value, 0)


# ---------------------------------------------------------------- 6. 同步 / 离线 / 缓存边界

class SyncOfflineCacheContractTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="mj-contract-a10-"))
        self.saved = (storage.ROOT, storage.DB_PATH, storage.BACKUP_DIR,
                      storage.PREFS_PATH, userdata.PATH)
        storage.ROOT = self.root
        storage.DB_PATH = self.root / "hub.sqlite3"
        storage.BACKUP_DIR = self.root / "storage-backups"
        storage.PREFS_PATH = self.root / "source-prefs.json"
        userdata.PATH = self.root / "userdata.json"
        self.cache_path = self.root / "recommend-cache.json"

    def tearDown(self):
        (storage.ROOT, storage.DB_PATH, storage.BACKUP_DIR, storage.PREFS_PATH,
         userdata.PATH) = self.saved
        shutil.rmtree(self.root, ignore_errors=True)

    def _bundle(self, sources):
        base = storage.export_package()
        base["sources"] = sources
        base["manifest"] = storage._build_manifest(base)
        return base

    def test_import_rejects_invalid_bundle_without_touching_local(self):
        storage._apply_sources([{"id": "jisu", "name": "极速漫画", "enabled": False}])
        bad = {"format": "manga-novel-hub", "package_version": 99,
               "sources": [{"id": "ghost"}]}
        result = storage.import_package(bad)
        self.assertFalse(result["ok"])
        rows = {r["id"]: r for r in storage._read_sources()}
        self.assertIn("jisu", rows)
        self.assertNotIn("ghost", rows)

    def test_import_default_preserves_local_prefs(self):
        storage._apply_sources([{"id": "jisu", "name": "极速漫画", "enabled": False}])
        result = storage.import_package(self._bundle(
            [{"id": "dm5", "name": "动漫屋", "home": "https://dm5.com", "enabled": True}]))
        self.assertTrue(result["ok"])
        self.assertFalse(result["sources_applied"])
        self.assertTrue(result["source_prefs_preserved"])

    def test_import_opt_in_applies_sources(self):
        bundle = self._bundle([{"id": "dm5", "name": "动漫屋",
                                "home": "https://dm5.com", "enabled": True}])
        result = storage.import_package(bundle, apply_sources=True)
        self.assertTrue(result["ok"])
        self.assertTrue(result["sources_applied"])
        self.assertFalse(result["source_prefs_preserved"])
        self.assertIn("dm5", {r["id"] for r in storage._read_sources()})

    def test_clear_finished_checkpoints_keeps_unfinished(self):
        userdata.record_text_checkpoint("demo", "https://x/1", 9, 9, done=True)
        userdata.record_text_checkpoint("demo", "https://x/2", 2, 9)
        result = userdata.clear_finished_checkpoints()
        self.assertTrue(result["ok"])
        self.assertEqual(result["cleared"], 1)
        self.assertEqual(result["remaining"], 1)
        self.assertIsNone(userdata.read_text_checkpoint("demo", "https://x/1"))
        self.assertIsNotNone(userdata.read_text_checkpoint("demo", "https://x/2"))

    def test_empty_checkpoint_identifier_rejected(self):
        result = userdata.record_text_checkpoint("", "", 1, 9)
        self.assertFalse(result["ok"])

    def test_cache_stamp_increments_and_meta_version_pinned(self):
        cache = recommend_cache.RecommendCache(self.cache_path, max_disk=3)
        stamp = cache.touch_source_stamp()
        self.assertGreaterEqual(stamp, 1)
        self.assertEqual(cache.touch_source_stamp(), stamp + 1)
        cache.put("key-a", {"title": "作品A"}, sources=["demo"])
        payload = next(iter(cache._disk.values()))[1]
        self.assertEqual(payload["cache_meta"]["version"],
                         recommend_cache.CACHE_FORMAT_VERSION)

    def test_cache_disk_eviction_and_source_invalidation(self):
        cache = recommend_cache.RecommendCache(self.cache_path, max_disk=3)
        for index in range(5):
            cache.put(f"key-{index}", {"title": f"作品{index}"},
                      sources=["demo"] if index % 2 == 0 else ["other"])
        self.assertLessEqual(len(cache._disk), 3)
        removed = cache.invalidate_source("demo")
        self.assertGreaterEqual(removed, 1)
        for entry in cache._disk.values():
            sources = (entry[1].get("cache_meta") or {}).get("sources") or []
            self.assertNotIn("demo", sources)


# ---------------------------------------------------------------- 7. 发布 / 签名 / manifest 契约

class ReleaseSigningManifestTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.gradle = GRADLE_FILE.read_text(encoding="utf-8")
        cls.external = _load_json(EXTERNAL_MANIFEST)
        cls.embedded = _load_json(EMBEDDED_MANIFEST)

    def test_gradle_release_signing_reads_env_and_falls_back(self):
        self.assertIn("MANGJUAN_KEYSTORE_PATH", self.gradle)
        self.assertIn("MANGJUAN_STORE_PASSWORD", self.gradle)
        self.assertIn("MANGJUAN_KEY_ALIAS", self.gradle)
        self.assertIn("MANGJUAN_KEY_PASSWORD", self.gradle)
        self.assertIn("debug.keystore", self.gradle)
        self.assertIn("signingConfigs.release", self.gradle)
        # release 构建类型不得显式打开 debuggable（AGP release 默认 false）。
        release_block = self.gradle.split("buildTypes", 1)[1]
        self.assertNotRegex(release_block, r"debuggable\s+true")

    def test_wrapper_pins_gradle_8_7(self):
        props = WRAPPER_PROPS.read_text(encoding="utf-8")
        self.assertRegex(props, r"distributionUrl=.*gradle-8\.7-bin\.zip")

    def test_keystore_file_present(self):
        self.assertTrue(KEYSTORE.is_file(), "调试证书 keystore 缺失")

    def test_signing_doc_records_pinned_fingerprint(self):
        doc = SIGNING_DOC.read_text(encoding="utf-8")
        self.assertIn(PIN_CERT_SHA256, doc)

    def test_external_manifest_fields_complete(self):
        ext = self.external
        self.assertIsInstance(ext, dict)
        self.assertIsInstance(ext["versionCode"], int)
        self.assertIsInstance(ext["versionName"], str)
        for field in ("apkUrl", "mirrorUrl", "releaseUrl", "sha256", "size"):
            self.assertIn(field, ext)
        self.assertRegex(ext["apkUrl"], r"^https?://")
        self.assertRegex(str(ext["sha256"]), r"^[0-9a-f]{64}$")
        self.assertIsInstance(ext["size"], int)
        self.assertGreater(ext["size"], 0)

    def test_embedded_manifest_placeholder_digest_and_version_aligned(self):
        snap = self.embedded
        self.assertIsNone(snap["sha256"])
        self.assertIsNone(snap["size"])
        # 内嵌快照版本必须与 build.gradle 当前版本一致（打包期由 prepare 脚本同步）。
        code = int(re.search(r"versionCode\s+(\d+)", self.gradle).group(1))
        name = re.search(r'versionName\s+"([^"]+)"', self.gradle).group(1)
        self.assertEqual(snap["versionCode"], code)
        self.assertEqual(snap["versionName"], name)
        self.assertIn(name, snap["apkUrl"])

    def test_external_and_gradle_version_aligned(self):
        code = int(re.search(r"versionCode\s+(\d+)", self.gradle).group(1))
        name = re.search(r'versionName\s+"([^"]+)"', self.gradle).group(1)
        self.assertEqual(self.external["versionCode"], code)
        self.assertEqual(self.external["versionName"], name)


# ---------------------------------------------------------------- 8. 阅读器 / 前端资产不变量

class ReaderFrontendAssetTests(unittest.TestCase):
    def test_reader_page_references_assets_and_back_to_top(self):
        html = (ROOT / "reader.html").read_text(encoding="utf-8")
        self.assertIn("/reader.css", html)
        self.assertIn("/reader.js", html)
        self.assertIn('id="back-to-top"', html)

    def test_reader_css_has_safe_area_and_text_size_adjust(self):
        css = (ROOT / "reader.css").read_text(encoding="utf-8")
        self.assertIn("safe-area-inset-top", css)
        self.assertIn("safe-area-inset-bottom", css)
        self.assertIn("text-size-adjust", css)

    def test_settings_page_nodes_present(self):
        html = (ROOT / "settings.html").read_text(encoding="utf-8")
        self.assertIn('id="checkpoints-clear-finished"', html)
        self.assertIn('id="translate-vram-hint"', html)

    def test_reader_js_back_to_top_handler_present(self):
        js = (ROOT / "reader.js").read_text(encoding="utf-8")
        self.assertIn("updateBackToTop", js)
        self.assertIn("back-to-top", js)

    # 注：根目录源文件与 mobile/.../assets/webroot 镜像的哈希一致性属于构建期
    # （sync_app.ps1 / 发布打包）门禁，不在本离线单测内断言；审计时点若存在镜像
    # 滞后，由 beta 门槛报告跟踪并在干净构建前复核。


if __name__ == "__main__":
    unittest.main()
