# -*- coding: utf-8 -*-
"""5.0.0-alpha.9 适配器 / 注册表 / 过滤 / 翻译 / 同步缓存 / SPA 安全契约测试。

本文件只依赖稳定接口与离线数据契约，不访问网络、不启动浏览器、不构建或发布。
并行子任务正在改动来源、Android 桥、后端与发布链；因此：

- 不断言正在变动的新路由 / 新 Java 方法名 / 新模块实现细节；
- 只校验已有模块对外暴露的函数、常量与数据形状；
- 新路由 / 新能力若尚未合入，对应能力在测试里按「模块存在即可用」处理，
  不假设其接线完成（与 alpha.8 遗留项保持一致）。

覆盖分组：
1. 来源注册表 schema：必填字段、http/https、id 唯一、无成人/非法域、
   适配器/主题类型合法、四段证据形状（离线）；
2. 适配器接口契约：静态签名、返回行形状、sourcepack Python 适配器约束、
   离线 fixture 契约回归；
3. 过滤与去假阳性：广告 / 导航 / 缩略图 / 追踪像素 / 动图 / 空壳样例判定；
4. 翻译模型推荐与回退：无显存、显存不足、未安装、旧调用兼容、模型名校验、
   提供方链过滤；
5. 同步 / 离线 / 缓存边界：默认保留本机来源偏好、显式 opt-in 写入、
   读完断点清理、缓存键归一、磁盘淘汰、按来源精准失效；
6. SPA / 白名单安全：协议与域名拒绝、子域匹配、固定提取器封闭、只读提取、
   页面状态归类、白名单基线只读。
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

import generic_reader  # noqa: E402
import providers  # noqa: E402
import recommend_cache  # noqa: E402
import source_contract  # noqa: E402
import sourcepack  # noqa: E402
import spa_bridge  # noqa: E402
import storage  # noqa: E402
import translation_policy  # noqa: E402
import userdata  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
REGISTER_FILE = ROOT / "sources-extra.json"
LEDGER_FILE = ROOT / "source-audit-latest.json"

# 与 server.py 的 ADULT_WORDS 同口径；server 模块不导入（避免加载索引/纠错池）。
ADULT_WORDS = re.compile(
    r"(porn|hentai|manhwa18|manga18|xxx|nsfw|smut|lewd|erotic|babes|nude|naked"
    r"|onlyfans|fansly|camgirl|escort|milf|adult"
    r"|po18|p18|18禁|🔞|御书屋|肉文|h小说|成人小说网|hxspp|crxs|litu100|rule34"
    r"|禁漫|里番|无码|幼女|萝莉|人妻|乱伦|调教|海棠|寂寞书屋|情人游戏|耽美小说"
    r"|danmeirouwen|jmshuwu|qingrenyouxi)", re.I)

ALLOWED_KINDS = {"comic", "novel", "multi"}
VALID_STAGE_NAMES = {"search", "contents", "chapter", "image", "seed", "directory"}


def _load_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return None


def validate_row(row):
    """校验单条搜索结果行契约（与 alpha.8 同口径的最小离线判定）。"""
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
    if ADULT_WORDS.search(title) or ADULT_WORDS.search(parsed.hostname or ""):
        return False, "命中成人/非法内容词表"
    return True, ""


# ---------------------------------------------------------------- 1. 注册表 schema

class RegisterSchemaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        data = _load_json(REGISTER_FILE)
        cls.rows = [r for r in data] if isinstance(data, list) else (
            list(data.values()) if isinstance(data, dict) else [])

    def test_register_rows_are_objects_with_required_fields(self):
        self.assertTrue(self.rows, "未加载到注册表行")
        for row in self.rows:
            with self.subTest(row=row):
                self.assertIsInstance(row, dict)
                for field in ("id", "name", "home", "lang"):
                    self.assertIn(field, row, f"缺字段 {field}")
                self.assertIsInstance(str(row["id"]), str)
                self.assertTrue(str(row["id"]).strip())

    def test_register_ids_unique(self):
        ids = [str(r.get("id") or "").strip() for r in self.rows]
        self.assertEqual(len(ids), len(set(ids)), "注册表 id 存在重复")

    def test_register_home_urls_are_http_https(self):
        for row in self.rows:
            with self.subTest(id=row.get("id")):
                home = str(row.get("home") or "")
                self.assertRegex(home, r"^https?://", "home 必须是 http(s) 地址")
                self.assertTrue(urlsplit(home).hostname, "home 缺少主机名")

    def test_register_host_matches_home_domain(self):
        def _bare(host: str) -> str:
            host = (host or "").lower()
            return host[4:] if host.startswith("www.") else host

        for row in self.rows:
            host = _bare(str(row.get("host") or "").strip())
            if not host:
                continue
            home_host = _bare(urlsplit(str(row.get("home") or "")).hostname or "")
            self.assertEqual(host, home_host, f"host 与 home 域名不一致: {row.get('id')}")

    def test_register_no_adult_or_illegal_tokens(self):
        for row in self.rows:
            blob = f"{row.get('name', '')} {row.get('host', '')} {row.get('home', '')}"
            self.assertIsNone(ADULT_WORDS.search(blob),
                              f"命中成人/非法词表: {row.get('id')}")

    def test_register_adapter_and_theme_shape_legal(self):
        for row in self.rows:
            with self.subTest(id=row.get("id")):
                theme = str(row.get("theme") or "").strip().lower()
                self.assertTrue(theme, "theme 不能为空")
                if "adapter" in row:
                    self.assertIn(str(row["adapter"]).strip().lower(),
                                  sourcepack.ADAPTER_SET, "adapter 类型非法")

    def test_register_evidence_shape_offline(self):
        """四段证据（离线）：evidence 必须是对象，URL 字段 http(s)，计数字段非负。"""
        for row in self.rows:
            evidence = row.get("evidence")
            if evidence is None:
                continue
            with self.subTest(id=row.get("id")):
                self.assertIsInstance(evidence, dict)
                for url_field in ("work", "chapter"):
                    value = evidence.get(url_field)
                    if value is not None:
                        self.assertIsInstance(value, str)
                        self.assertRegex(value, r"^https?://")
                image = evidence.get("image")
                if image is not None:
                    self.assertIsInstance(image, (str, int))
                    if isinstance(image, str):
                        self.assertRegex(image, r"^https?://")
                for num_field in ("chapters", "pages", "text_len", "han"):
                    value = evidence.get(num_field)
                    if value is not None:
                        self.assertIsInstance(value, int)
                        self.assertGreaterEqual(value, 0)
            if "verified" in row:
                self.assertIsInstance(row["verified"], bool)


# ---------------------------------------------------------------- 2. 账本证据形状

class LedgerEvidenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        data = _load_json(LEDGER_FILE)
        cls.rows = data.get("results") if isinstance(data, dict) else None

    def test_ledger_top_level_shape(self):
        data = _load_json(LEDGER_FILE)
        self.assertIsInstance(data, dict)
        self.assertIsInstance(data.get("results"), list)
        self.assertIsInstance(data.get("total"), int)

    def test_ledger_stage_names_legal(self):
        self.assertIsNotNone(self.rows)
        for row in self.rows:
            with self.subTest(source=row.get("source")):
                for stage in row.get("stages") or []:
                    self.assertIn(stage.get("name"), VALID_STAGE_NAMES)
                    self.assertIsInstance(stage.get("ok"), bool)

    def test_ledger_ok_rows_carry_downstream_evidence(self):
        self.assertIsNotNone(self.rows)
        evidence_stages = {"search", "contents", "chapter", "image"}
        for row in self.rows:
            if not row.get("ok"):
                continue
            stages = {s.get("name"): s.get("ok") for s in row.get("stages") or []}
            has_evidence = any(stages.get(name) for name in evidence_stages)
            self.assertTrue(has_evidence, "可读行缺任一通过段证据")
            for url_field in ("work", "chapter"):
                value = row.get(url_field)
                if value is not None:
                    self.assertIsInstance(value, str)
                    self.assertRegex(value, r"^https?://")


# ---------------------------------------------------------------- 3. 适配器接口契约

class AdapterInterfaceTests(unittest.TestCase):
    # 稳定存在、对外暴露 query 入口的通用适配器模块。
    QUERY_ADAPTERS = ("wpsites", "legado", "novelfull", "biquge365", "wysc")

    def test_search_adapters_expose_query_callable(self):
        import importlib
        for name in self.QUERY_ADAPTERS:
            with self.subTest(module=name):
                module = importlib.import_module(name)
                func = getattr(module, "search", None)
                self.assertTrue(callable(func), f"{name} 缺少可调用 search")
                params = [p.name for p in inspect.signature(func).parameters.values()]
                self.assertIn("query", params, f"{name}.search 首参应为 query")

    def test_provider_result_row_shape_is_valid(self):
        row = providers.result("海贼王", "https://example.com/op", "comic",
                               author="尾田", aliases=["One Piece"])
        ok, reason = validate_row(row)
        self.assertTrue(ok, reason)
        self.assertEqual(row["access"], "work")

    def test_sourcepack_python_adapter_requires_search(self):
        """Python 适配器契约：加载时必须提供 search(query)，否则拒绝。"""
        bad_pack = {"id": "py-adapter-x", "home": "https://example.com",
                    "adapter_file": "missing_search.py"}
        with self.assertRaises(ValueError):
            sourcepack.load_python_adapter(bad_pack)

    def test_fixture_required_keys_present(self):
        fixtures = source_contract.iter_fixtures()
        self.assertTrue(fixtures, "未加载到离线 fixture")
        for fixture in fixtures:
            with self.subTest(fixture=fixture["id"]):
                for key in source_contract.REQUIRED_FIXTURE_KEYS:
                    self.assertIn(key, fixture)

    def test_offline_fixtures_still_pass_contract(self):
        fixtures = source_contract.iter_fixtures()
        for fixture in fixtures:
            with self.subTest(fixture=fixture["id"]):
                result = source_contract.check_fixture(fixture)
                self.assertTrue(result["ok"], f"{fixture['id']}: {result['error']}")


# ---------------------------------------------------------------- 4. 过滤 / 去假阳性

class FilterFalsePositiveTests(unittest.TestCase):
    def test_valid_image_accepts_real_page_rejects_shell(self):
        self.assertTrue(generic_reader.valid_image("https://cdn.example.com/001.jpg"))
        self.assertTrue(generic_reader.valid_image("https://x.example.com/p/002.webp"))
        for bad in ("", None, "javascript:alert(1)", "data:image/png;base64,xxx",
                    "https://x.example.com/logo.png?v=1#frag",
                    "https://x.example.com/no-extension"):
            with self.subTest(url=bad):
                self.assertFalse(generic_reader.valid_image(bad))

    def test_tracking_and_thumbnail_images_dropped(self):
        # 统计/追踪像素域、1x1 占位、WordPress 缩略图 -212x300.jpg 都应剔除。
        tracking = [
            "https://histats.com/0.gif",
            "https://www.googletagmanager.com/collect",
            "https://x.example.com/1x1.gif",
            "https://x.example.com/spacer.png",
            "https://x.example.com/uploads/cover-212x300.jpg",
        ]
        for url in tracking:
            with self.subTest(url=url):
                self.assertTrue(generic_reader._is_tracking_image(url))
        self.assertFalse(generic_reader._is_tracking_image("https://cdn.example.com/001.jpg"))

    def test_bad_image_and_ad_path_dropped(self):
        dropped = [
            "https://x.example.com/logo.png",
            "https://x.example.com/thumbnail.jpg",
            "https://x.example.com/ads/banner.jpg",
            "https://doubleclick.net/adv/1.jpg",
            "https://x.example.com/qrcode.png",
        ]
        for url in dropped:
            with self.subTest(url=url):
                self.assertFalse(generic_reader._looks_like_page_image(url))
        self.assertTrue(generic_reader._looks_like_page_image("https://cdn.example.com/001.jpg"))

    def test_shell_and_ad_nav_rows_rejected(self):
        # 行级契约只兜底空壳 / 非法协议 / 成人非法词；广告位、导航链接由适配器
        # 链接抽取层（legado/wpsites/generic_reader）在目录解析时剔除。
        shell_rows = [
            {"title": "   ", "url": "https://example.com/x", "kind": "comic"},
            {"title": "Hentai 漫画", "url": "https://example.com/ad", "kind": "comic"},
            {"title": "作品", "url": "", "kind": "comic"},
            {"title": "作品", "url": "ftp://example.com/x", "kind": "comic"},
        ]
        for row in shell_rows:
            with self.subTest(row=row):
                self.assertFalse(validate_row(row)[0])
        ok, _ = validate_row({"title": "正常作品", "url": "https://example.com/p",
                              "kind": "novel"})
        self.assertTrue(ok)


# ---------------------------------------------------------------- 5. 翻译推荐 / 回退

class TranslationPolicyTests(unittest.TestCase):
    def test_empty_installed_returns_default(self):
        self.assertEqual(translation_policy.recommend_ollama_model(set()),
                         translation_policy.DEFAULT_OLLAMA_MODEL)

    def test_vram_none_keeps_legacy_behavior(self):
        # 不传显存：按目录顺序选已装模型，不做显存门槛过滤。
        picked = translation_policy.recommend_ollama_model(
            {"qwen3-vl:4b"}, "quality")
        self.assertEqual(picked, "qwen3-vl:4b")

    def test_low_vram_skips_heavy_model_and_falls_back(self):
        # 轻量模型已装、显存不足：门槛过滤后仍选轻量。
        picked = translation_policy.recommend_ollama_model(
            {"qwen3-vl:4b"}, "quality", vram_free_mb=4096)
        self.assertEqual(picked, "qwen3-vl:4b")
        # 只装重模型、显存不足：回退到任意已装模型（保证不返回空），
        # 不强行要求满足显存门槛。
        picked = translation_policy.recommend_ollama_model(
            {"qwen2.5vl:7b"}, "quality", vram_free_mb=4096)
        self.assertEqual(picked, "qwen2.5vl:7b")

    def test_heavy_model_fits_when_vram_enough(self):
        picked = translation_policy.recommend_ollama_model(
            {"qwen2.5vl:7b"}, "quality", vram_free_mb=16000)
        self.assertEqual(picked, "qwen2.5vl:7b")

    def test_model_name_validation(self):
        translation_policy.validate_model_name("qwen3-vl:4b-instruct")
        for bad in ("", "   ", "model name", "a" * 65, "model\x00x", "中文模型"):
            with self.subTest(name=bad):
                with self.assertRaises(ValueError):
                    translation_policy.validate_model_name(bad)

    def test_default_and_fallback_chain_legal(self):
        ids = {m["id"] for m in translation_policy.KNOWN_OLLAMA_MODELS}
        self.assertIn(translation_policy.DEFAULT_OLLAMA_MODEL, ids)
        for model in translation_policy.FALLBACK_OLLAMA_MODELS:
            self.assertIn(model, ids)
        for model in translation_policy.KNOWN_OLLAMA_MODELS:
            self.assertGreater(int(model["vram_needed_mb"]), 0)

    def test_provider_chain_device_first_and_ready_filter(self):
        chain = translation_policy.provider_chain("device_first", "ollama")
        self.assertEqual(chain[0], "device")
        ready = translation_policy.provider_chain(
            "auto", "ollama", remote_ready={"ollama": False, "openai": True, "mtu": False})
        self.assertIn("openai", ready)
        self.assertNotIn("ollama", ready)
        self.assertIn("ollama", translation_policy.provider_chain("auto", "device",
                                                                      device_ready=False))


# ---------------------------------------------------------------- 6. 同步 / 离线 / 缓存边界

class SyncOfflineCacheBase(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="mj-contract-a9-"))
        self.saved = (storage.ROOT, storage.DB_PATH, storage.BACKUP_DIR,
                      storage.PREFS_PATH, userdata.PATH, recommend_cache.__file__)
        storage.ROOT = self.root
        storage.DB_PATH = self.root / "hub.sqlite3"
        storage.BACKUP_DIR = self.root / "storage-backups"
        storage.PREFS_PATH = self.root / "source-prefs.json"
        userdata.PATH = self.root / "userdata.json"
        self.cache_path = self.root / "recommend-cache.json"

    def tearDown(self):
        (storage.ROOT, storage.DB_PATH, storage.BACKUP_DIR, storage.PREFS_PATH,
         userdata.PATH) = self.saved[:5]
        shutil.rmtree(self.root, ignore_errors=True)

    def _bundle(self, sources):
        base = storage.export_package()
        base["sources"] = sources
        base["manifest"] = storage._build_manifest(base)
        return base


class SyncOfflineCacheBoundaryTests(SyncOfflineCacheBase):
    def test_import_default_preserves_local_source_prefs(self):
        storage._apply_sources([{"id": "jisu", "name": "极速漫画", "enabled": False}])
        result = storage.import_package(self._bundle(
            [{"id": "dm5", "name": "动漫屋", "home": "https://dm5.com", "enabled": True}]))
        self.assertTrue(result["ok"])
        self.assertFalse(result["sources_applied"])
        self.assertTrue(result["source_prefs_preserved"])
        rows = {r["id"]: r for r in storage._read_sources()}
        self.assertIn("jisu", rows)

    def test_import_apply_sources_opt_in_writes(self):
        bundle = self._bundle([{"id": "dm5", "name": "动漫屋",
                                "home": "https://dm5.com", "enabled": True}])
        result = storage.import_package(bundle, apply_sources=True)
        self.assertTrue(result["ok"])
        self.assertTrue(result["sources_applied"])
        self.assertFalse(result["source_prefs_preserved"])
        rows = {r["id"]: r for r in storage._read_sources()}
        self.assertIn("dm5", rows)

    def test_clear_finished_checkpoints_keeps_unfinished(self):
        userdata.record_text_checkpoint("demo", "https://x/1", 9, 9)
        userdata.record_text_checkpoint("demo", "https://x/2", 2, 9)
        result = userdata.clear_finished_checkpoints()
        self.assertEqual(result["cleared"], 1)
        self.assertIsNone(userdata.read_text_checkpoint("demo", "https://x/1"))
        self.assertIsNotNone(userdata.read_text_checkpoint("demo", "https://x/2"))

    def test_empty_checkpoint_identifier_rejected(self):
        result = userdata.record_text_checkpoint("", "", 1, 9)
        self.assertFalse(result["ok"])

    def test_cache_normalize_key_collapses_whitespace(self):
        self.assertEqual(recommend_cache.normalize_key(" 神之塔 \n 塔"),
                         recommend_cache.normalize_key("神之塔塔"))
        self.assertEqual(recommend_cache.normalize_key(None), "")

    def test_cache_disk_eviction_and_source_invalidation(self):
        cache = recommend_cache.RecommendCache(self.cache_path, max_disk=3)
        for index in range(5):
            cache.put(f"key-{index}", {"title": f"作品{index}"},
                      sources=["demo"] if index % 2 == 0 else ["other"])
        self.assertLessEqual(len(cache._disk), 3)
        removed = cache.invalidate_source("demo")
        self.assertGreaterEqual(removed, 1)
        for key, entry in cache._disk.items():
            payload = entry[1]
            sources = (payload.get("cache_meta") or {}).get("sources") or []
            self.assertNotIn("demo", sources)


# ---------------------------------------------------------------- 7. SPA / 白名单安全

class SpaSecurityContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.allow = list(spa_bridge.load_allowlist())

    def test_is_allowed_rejects_bad_protocol(self):
        for bad in ("file:///etc/passwd", "javascript:alert(1)", "mailto:a@b.com",
                    "about:blank", ""):
            with self.subTest(url=bad):
                self.assertFalse(spa_bridge.is_allowed(bad, self.allow))

    def test_is_allowed_rejects_non_whitelist_host(self):
        self.assertFalse(spa_bridge.is_allowed("https://evil.example/x", self.allow))

    def test_subdomain_match_allowed(self):
        allow = ["example.com"]
        self.assertTrue(spa_bridge.is_allowed("https://m.example.com/a", allow))
        self.assertTrue(spa_bridge.host_allowed("cdn.example.com", ["example.com"]))

    def test_extractors_registry_is_closed(self):
        self.assertEqual(set(spa_bridge.EXTRACTORS),
                         {"title_text", "links", "images", "body_text"})
        for name, js in spa_bridge.EXTRACTORS.items():
            with self.subTest(extractor=name):
                self.assertIn("function", js)

    def test_unknown_extractor_blocked(self):
        res = spa_bridge.probe("https://evil.example/",
                                allow_hosts=["evil.example"],
                                extract="inject_arbitrary")
        self.assertFalse(res["ok"])
        self.assertEqual(res["status"], "blocked")

    def test_extractors_readonly_no_write_or_exfil(self):
        # 固定提取器只读 DOM：不得写页面、不得发请求、不得碰存储/定位。
        forbidden = ("document.write", "innerHTML", "outerHTML", "insertAdjacent",
                      "fetch(", "XMLHttpRequest", "WebSocket", "localStorage",
                      "sessionStorage", "document.cookie", "window.location",
                      "eval(", "postMessage")
        for name, js in spa_bridge.EXTRACTORS.items():
            with self.subTest(extractor=name):
                for token in forbidden:
                    self.assertNotIn(token, js, f"提取器含写/外呼 token: {token}")

    def test_classify_body_states(self):
        self.assertEqual(spa_bridge.classify_body("", ""), "empty")
        self.assertEqual(spa_bridge.classify_body("Just a moment", "checking your browser"),
                         "challenge")
        self.assertEqual(spa_bridge.classify_body("MangaFire", "chapter text here"), "ready")

    def test_load_allowlist_hosts_http_only(self):
        hosts = spa_bridge.load_allowlist()
        self.assertIsInstance(hosts, set)
        for host in hosts:
            self.assertNotIn("://", host)
            self.assertTrue(host)


if __name__ == "__main__":
    unittest.main()
