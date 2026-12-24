# -*- coding: utf-8 -*-
"""5.0.0-alpha.11 契约测试（离线 / 快速 / 可重复）。

覆盖本轮 alpha.11 已落盘的契约（未落地的功能不测假设，只锁现有行为并注明）：

- SPA 注册表白名单封闭：来源条目显式声明 home/hosts/章节与正文图主机；未知来源
  在触达桥之前被拒；章节/作品 slug 与章节→作品链接重建规则；
- 来源账本 / 清洗负例：失败行不携带下游正文图证据；账本总数自洽；健康快照状态
  分类（unknown / ok / degraded / down / quarantined / half_open）；
- 翻译 / MTU 回退：MTU 不可达 / 非法 / 上游错误到漫卷异常类型的映射；译文清理
  规则；MTU 基础地址与翻译器解析的防御性回退；
- 发布源码包安全规则：allowlist / denylist 收集、secret 扫描、清单形状；源码包
  脚本不删除任何文件；旧 APK 清理仅限既有构建目录；校验脚本只读；
- 签名配置 env 契约：build.gradle 与 signing_setup 环境变量名严格对齐；模板不写
  真实口令；拒绝覆盖 debug.keystore；
- manifest / 内嵌快照契约：字段齐备、摘要待复现构建留空、内外版本对齐。

不启动服务、不构建 APK、不写入用户运行态数据；临时夹具目录在结束后清理。
"""
from __future__ import annotations

import importlib.util
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import spa_sources  # noqa: E402
import source_health  # noqa: E402
import sourcepack  # noqa: E402
import translation  # noqa: E402
import mtu_bridge  # noqa: E402
import importlib.util as _ilu

_sign_spec = _ilu.spec_from_file_location(
    "signing_setup", ROOT / "scripts" / "signing_setup.py")
signing_setup = _ilu.module_from_spec(_sign_spec)
sys.modules["signing_setup"] = signing_setup
_sign_spec.loader.exec_module(signing_setup)


def _load_package_source():
    """按模块方式加载 scripts/package_source.py（脚本内 dataclass 依赖模块注册）。"""
    spec = importlib.util.spec_from_file_location(
        "package_source", ROOT / "scripts" / "package_source.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["package_source"] = mod
    spec.loader.exec_module(mod)
    return mod


package_source = _load_package_source()

LEDGER_PATH = ROOT / "source-audit-latest.json"
MANIFEST_PATH = ROOT / "app-manifest.json"
EMBEDDED_MANIFEST = ROOT / "mobile" / "pyapp" / "app" / "src" / "main" / "assets" / "data" / "app-manifest.json"
BUILD_GRADLE = ROOT / "mobile" / "pyapp" / "app" / "build.gradle"


# --------------------------------------------------------------------------- #
# 1. SPA 注册表封闭与章节 / 图片过滤契约
# --------------------------------------------------------------------------- #

class SpaRegistryAlpha11Contract(unittest.TestCase):
    def test_registry_entries_well_formed_and_closed(self):
        self.assertTrue(spa_sources.REGISTRY, "SPA 注册表为空")
        for sid, cfg in spa_sources.REGISTRY.items():
            with self.subTest(source=sid):
                self.assertTrue(cfg["home"].startswith("https://"))
                self.assertTrue(cfg["hosts"], f"{sid} 未声明 hosts")
                self.assertNotIn("*", "".join(cfg["hosts"]),
                                  f"{sid} hosts 出现通配符")
                self.assertIsNotNone(cfg["work_re"])
                self.assertIsNotNone(cfg["chapter_re"])
                self.assertTrue(cfg["cover_hosts"], f"{sid} 未声明封面主机")
                # 正文图主机必须落在白名单主机 / 封面主机集合内，不得引入外部 CDN
                allowed = set(cfg["hosts"]) | set(cfg["cover_hosts"])
                self.assertTrue(set(cfg["image_hosts"]) <= allowed,
                                f"{sid} 正文图主机超出白名单: "
                                f"{set(cfg['image_hosts']) - allowed}")
                # 漫画源必须声明正文图 CDN；轻小说源正文为文本，可留空 image_hosts
                if cfg.get("kind") != "novel":
                    self.assertTrue(cfg["image_hosts"],
                                    f"{sid} 漫画源未声明正文图主机")
                self.assertIn("{q}", cfg["search_url"],
                              f"{sid} 搜索 URL 缺少查询占位符")

    def test_unknown_source_rejected_before_bridge(self):
        self.assertTrue(spa_sources.supports("spa-1manga"))
        self.assertFalse(spa_sources.supports("evil-example"))
        with self.assertRaises(spa_sources.p.SourceError):
            spa_sources._cfg("evil-example")

    def test_chapter_slug_and_work_reconstruction(self):
        # (章节完整 URL, 章节 slug, 重建作品 URL)
        cases = {
            "spa-1manga": (
                "https://1manga.co/chapter/dandadan/chapter-1", "dandadan",
                "https://1manga.co/manga/dandadan"),
            "spa-mangafire": (
                "https://mangafire.to/title/some-title/chapter/1", "some-title",
                "https://mangafire.to/title/some-title"),
            "spa-asura": (
                "https://asurascans.com/comics/omniscient-first-person-s-viewpoint-"
                "6e0e08db/chapter/1",
                "omniscient-first-person-s-viewpoint-6e0e08db",
                "https://asurascans.com/comics/omniscient-first-person-s-viewpoint-"
                "6e0e08db"),
            "spa-orion": (
                "https://orion-scans.com/series/some-slug/chapter-12", "some-slug",
                "https://orion-scans.com/series/some-slug"),
            "spa-novelninja": (
                "https://novelninja.xyz/novel/some-slug/post-1/chapter-3",
                "some-slug", "https://novelninja.xyz/novel/some-slug"),
        }
        for sid, (chapter_url, slug, work_url) in cases.items():
            with self.subTest(source=sid):
                cfg = spa_sources.REGISTRY[sid]
                match = cfg["chapter_re"].match(urlsplit(chapter_url).path)
                self.assertIsNotNone(match, f"{sid} 章节正则未匹配")
                self.assertEqual(match.group(1), slug)
                self.assertEqual(
                    spa_sources._work_url_from_chapter(cfg, chapter_url), work_url)

    def test_cross_work_chapter_slug_mismatch(self):
        """目录过滤：章节 slug 与作品 slug 不一致时不属于当前作品。"""
        cfg = spa_sources.REGISTRY["spa-1manga"]
        work_url = "https://1manga.co/manga/dandadan"
        own = "https://1manga.co/chapter/dandadan/chapter-1"
        foreign = "https://1manga.co/chapter/other-work/chapter-9"
        self.assertEqual(spa_sources._work_slug(cfg, work_url), "dandadan")
        self.assertEqual(spa_sources._chapter_slug_no(cfg, own)[0], "dandadan")
        self.assertEqual(spa_sources._chapter_slug_no(cfg, foreign)[0],
                         "other-work")
        self.assertNotEqual(
            spa_sources._chapter_slug_no(cfg, foreign)[0],
            spa_sources._work_slug(cfg, work_url))


# --------------------------------------------------------------------------- #
# 2. 来源账本 / 清洗负例契约
# --------------------------------------------------------------------------- #

class LedgerCleaningNegativeContract(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with LEDGER_PATH.open(encoding="utf-8") as fh:
            cls.ledger = json.load(fh)

    def test_ledger_totals_self_consistent(self):
        results = self.ledger["results"]
        self.assertEqual(self.ledger["total"], len(results))
        self.assertEqual(self.ledger["passed"] + self.ledger["failed"],
                         len(results))
        self.assertEqual(self.ledger["done"], self.ledger["total"])

    def test_failed_rows_record_traceable_failure(self):
        for row in self.ledger["results"]:
            if row.get("ok"):
                continue
            with self.subTest(source=row.get("source")):
                stages = row.get("stages") or []
                stage_failed = any(
                    isinstance(s, dict) and not s.get("ok") for s in stages)
                # 失败原因必须可追溯：要么记录错误，要么至少一个阶段未通过；
                # 上游搜索/目录/章节阶段允许部分通过（last-known-pass 痕迹），
                # 不得把最终失败源计入可读。
                self.assertTrue(row.get("error") or stage_failed,
                                "失败行缺少错误信息与阶段记录")

    def test_health_snapshot_state_classification(self):
        now = int(source_health.time.time())
        rows = {
            "__t_unknown__": {},
            "__t_ok__": {"samples": 5, "ok": 5, "fail": 0, "fail_streak": 0},
            "__t_degraded__": {"samples": 5, "ok": 4, "fail": 1,
                               "fail_streak": 1},
            "__t_down__": {"samples": 5, "ok": 2, "fail": 3, "fail_streak": 3},
            "__t_quarantined__": {"samples": 5, "ok": 1, "fail": 4,
                                  "fail_streak": 4, "quarantined": True,
                                  "cooldown_until": now + 600},
            "__t_half_open__": {"samples": 5, "ok": 1, "fail": 4,
                                "fail_streak": 4, "quarantined": True,
                                "cooldown_until": now - 60},
        }
        expected = {
            "__t_unknown__": "unknown",
            "__t_ok__": "ok",
            "__t_degraded__": "degraded",
            "__t_down__": "down",
            "__t_quarantined__": "quarantined",
            "__t_half_open__": "half_open",
        }
        try:
            for key, row in rows.items():
                source_health.DATA[key] = row
            for key, state in expected.items():
                snap = source_health.snapshot(key)
                self.assertEqual(snap["state"], state, key)
        finally:
            for key in rows:
                source_health.DATA.pop(key, None)

    def test_stage_normalize_and_label(self):
        self.assertEqual(source_health.normalize_stage("contents"), "directory")
        self.assertEqual(source_health.normalize_stage("chapter"), "chapter")
        self.assertEqual(source_health.normalize_stage("nope"), "")
        self.assertEqual(source_health.stage_label("contents"), "目录")


# --------------------------------------------------------------------------- #
# 3. 翻译 / MTU 回退契约
# --------------------------------------------------------------------------- #

class TranslationMtuFallbackContract(unittest.TestCase):
    def setUp(self):
        self._orig_model = translation.prefs.translate_model
        self._orig_host = translation.prefs.translate_host

    def tearDown(self):
        translation.prefs.translate_model = self._orig_model
        translation.prefs.translate_host = self._orig_host

    def test_mtu_base_defensive_fallback(self):
        # 非法 scheme 不抛异常：归一化失败时回退为去尾斜杠的原始地址
        translation.prefs.translate_host = lambda: "ftp://bad/"
        self.assertEqual(translation._mtu_base(), "ftp://bad")
        translation.prefs.translate_host = lambda: "http://127.0.0.1:8000/"
        self.assertEqual(translation._mtu_base(),
                         "http://127.0.0.1:8000")

    def test_mtu_translator_resolution(self):
        translation.prefs.translate_model = lambda: ""
        self.assertEqual(translation._mtu_translator(), "openai")
        # 已知本地 Ollama 视觉模型 id 回退为 openai 上游
        translation.prefs.translate_model = lambda: "qwen3-vl:4b-instruct"
        self.assertEqual(translation._mtu_translator(), "openai")
        translation.prefs.translate_model = lambda: "x" * 100
        self.assertEqual(len(translation._mtu_translator()), 64)

    def test_mtu_exception_mapping_to_translation_errors(self):
        image = mtu_bridge.build_request(b"\xff\xd8\xff" + b"0" * 64)["image"]
        orig_translate = translation.mtu_bridge.translate_image
        self.addCleanup(setattr, translation.mtu_bridge, "translate_image", orig_translate)

        def _raise(exc):
            def _inner(*_a, **_kw):
                raise exc
            return _inner

        cases = [
            (mtu_bridge.MTUUnavailable("down"), translation.Unavailable),
            (mtu_bridge.MTUInvalid("bad"), translation.InvalidTranslation),
            (mtu_bridge.MTUError("upstream"), translation.InvalidTranslation),
        ]
        for mtu_exc, trans_exc in cases:
            with self.subTest(mtu=type(mtu_exc).__name__):
                translation.mtu_bridge.translate_image = _raise(mtu_exc)
                with self.assertRaises(trans_exc):
                    translation.ask_vision(image, "ja", "test-model",
                                           provider="mtu")

    def test_mtu_lines_capped(self):
        orig_translate = translation.mtu_bridge.translate_image
        self.addCleanup(setattr, translation.mtu_bridge, "translate_image", orig_translate)
        lines = [{"jp": f"文{i}", "zh": f"译{i}", "box": [i, 0, i + 1, 1]}
                 for i in range(30)]
        translation.mtu_bridge.translate_image = lambda *a, **k: {"lines": lines}
        image = mtu_bridge.build_request(b"\xff\xd8\xff" + b"0" * 64)["image"]
        result = translation.ask_vision(image, "ko", "test-model",
                                         provider="mtu")
        self.assertEqual(len(result), translation.MAX_LINES)

    def test_clean_translation_text_strips_break_markers(self):
        self.assertEqual(mtu_bridge._clean_translation_text("A[BR]B"), "A B")
        self.assertEqual(mtu_bridge._clean_translation_text("A<br>B"), "A B")
        self.assertEqual(
            mtu_bridge._clean_translation_text("中文[BR]日文"), "中文日文")
        self.assertEqual(mtu_bridge._clean_translation_text("  留白 "), "留白")


# --------------------------------------------------------------------------- #
# 4. 发布源码包 / 清理旧 APK 安全规则
# --------------------------------------------------------------------------- #

class ReleaseSourcePackageSafetyContract(unittest.TestCase):
    def test_parse_gradle_version(self):
        code, name = package_source.parse_gradle_version(
            'versionCode 50010\nversionName "5.0.0-alpha.10"')
        self.assertEqual(code, 50010)
        self.assertEqual(name, "5.0.0-alpha.10")
        self.assertEqual(package_source.parse_gradle_version(""), (None, None))

    def test_excluded_file_rules(self):
        for name in ("evil.apk", "x.idsig", "x.jsonl", "x.zip", "x.pem",
                     "x.jks", "x.keystore", "account.json", "userdata.json",
                     "settings.json", "local.properties"):
            with self.subTest(name=name):
                self.assertTrue(package_source._excluded_file(name),
                                f"{name} 应被 denylist 排除")
        self.assertFalse(package_source._excluded_file("server.py"))

    def test_excluded_dir_rules(self):
        for rel in ("audit-loop", "image-cache", "library", "offline",
                    "translation-cache", "merged-books", "mobile/tools",
                    "mobile/pyapp/app/build"):
            with self.subTest(rel=rel):
                self.assertTrue(package_source._excluded_dir(rel),
                                f"{rel} 应被目录排除规则命中")
        self.assertFalse(package_source._excluded_dir("scripts"))

    def test_secret_scan_rules(self):
        self.assertTrue(package_source.scan_secrets("ghp_" + "A" * 36))
        self.assertTrue(package_source.scan_secrets("github_pat_" + "a" * 24))
        self.assertTrue(package_source.scan_secrets(
            'api_key="AbC123_-+.XYZ9876543210"'))
        self.assertEqual(package_source.scan_secrets("plain prose 正文"), [])
        # AKIA 规则已登记；纯大写标识符由误报护栏跳过（见 _IDENTIFIER_VALUE）
        self.assertTrue(any("AKIA" in p.pattern for p in
                            package_source.SECRET_PATTERNS))

    def test_collect_files_fixture_rejects_state_and_secrets(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / "mobile" / "pyapp" / "app").mkdir(parents=True)
            (repo / "mobile" / "tools").mkdir(parents=True)
            (repo / "mobile" / "pyapp" / "app" / "build.gradle").write_text(
                'versionCode 50011\nversionName "5.0.0-alpha.11"',
                encoding="utf-8")
            (repo / "server.py").write_text("def main(): pass\n", encoding="utf-8")
            (repo / "manga-sources.json").write_text("[]", encoding="utf-8")
            (repo / "account.json").write_text('{"token": "x"}', encoding="utf-8")
            (repo / "evil.apk").write_bytes(b"APK")
            (repo / "local.properties").write_text("sdk.dir=/sdk",
                                                   encoding="utf-8")
            (repo / "secret.py").write_text(
                'TOKEN = "ghp_' + "A" * 36 + '"\n', encoding="utf-8")
            (repo / "mobile" / "tools" / "debug.keystore").write_bytes(
                b"KESTORE")

            result = package_source.collect_files(repo)
            rels = {e.rel for e in result.entries}
            excluded = {e["path"] for e in result.excluded}

            self.assertIn("server.py", rels)
            self.assertIn("manga-sources.json", rels)
            self.assertIn("mobile/tools/debug.keystore", rels)
            self.assertIn("account.json", excluded)
            self.assertIn("evil.apk", excluded)
            self.assertIn("local.properties", excluded)
            self.assertIn("secret.py", excluded)
            self.assertTrue(result.secret_flags, "secret 命中应被记录")

            manifest = package_source.build_manifest(result)
            self.assertEqual(manifest["file_count"], len(result.entries))
            self.assertEqual(manifest["total_bytes"], result.total_bytes())
            self.assertIn("excluded_summary", manifest)
            self.assertIn("secret_scan", manifest)
            for entry in manifest["files"]:
                self.assertEqual(len(entry["sha256"]), 64)

    def test_package_source_script_contains_no_deletion(self):
        """源码包脚本只读 / 只写 zip，不得删除仓库内任何文件。"""
        source = (ROOT / "scripts" / "package_source.py").read_text(
            encoding="utf-8")
        for token in ("Remove-Item", "unlink", "rmtree", "os.remove",
                       "Path.unlink"):
            self.assertNotIn(token, source, f"源码包脚本出现删除操作: {token}")

    def test_build_script_cleanup_scope_limited_to_build_dir(self):
        ps1 = (ROOT / "scripts" / "build_release_apk.ps1").read_text(
            encoding="utf-8")
        # 清理动作只能指向既有 Gradle 构建目录，不得枚举 / 删除 mobile/*.apk
        self.assertNotRegex(ps1, r"Get-ChildItem[^\n]*\.apk")
        self.assertNotRegex(ps1, r"Remove-Item[^\n]*\.apk")
        self.assertIn("app/build", ps1)

    def test_verify_artifacts_script_is_read_only(self):
        verify = (ROOT / "scripts" / "verify_release_artifacts.py").read_text(
            encoding="utf-8")
        for token in ("Remove-Item", "unlink", "rmtree", "os.remove"):
            self.assertNotIn(token, verify, f"校验脚本出现删除操作: {token}")


# --------------------------------------------------------------------------- #
# 5. 签名配置 env 契约
# --------------------------------------------------------------------------- #

class SigningEnvContract(unittest.TestCase):
    def test_gradle_and_setup_env_names_aligned(self):
        gradle = BUILD_GRADLE.read_text(encoding="utf-8")
        for env_name in ("MANGJUAN_KEYSTORE_PATH", "MANGJUAN_STORE_PASSWORD",
                         "MANGJUAN_KEY_ALIAS", "MANGJUAN_KEY_PASSWORD"):
            self.assertIn(env_name, gradle, f"build.gradle 缺少 {env_name}")
        self.assertEqual(signing_setup.ENV_KEYSTORE_PATH,
                         "MANGJUAN_KEYSTORE_PATH")
        self.assertEqual(signing_setup.ENV_STORE_PASSWORD,
                         "MANGJUAN_STORE_PASSWORD")
        self.assertEqual(signing_setup.ENV_KEY_ALIAS, "MANGJUAN_KEY_ALIAS")
        self.assertEqual(signing_setup.ENV_KEY_PASSWORD,
                         "MANGJUAN_KEY_PASSWORD")

    def test_env_template_carries_no_secret(self):
        lines = signing_setup.env_template_lines("/k/release.keystore",
                                                 "mangjuan")
        joined = "\n".join(lines)
        self.assertNotRegex(joined, r"gh[pousr]_")
        self.assertIn('MANGJUAN_STORE_PASSWORD=""', joined)
        self.assertIn('MANGJUAN_KEY_PASSWORD=""', joined)

    def test_resolve_passwords_precedence(self):
        store, key, generated = signing_setup.resolve_passwords(
            "explicit-store", "explicit-key", env={})
        self.assertEqual(store, "explicit-store")
        self.assertEqual(key, "explicit-key")
        self.assertFalse(generated)
        store, key, generated = signing_setup.resolve_passwords(
            None, None, env={"MANGJUAN_STORE_PASSWORD": "env-store",
                             "MANGJUAN_KEY_PASSWORD": "env-key"})
        self.assertEqual(store, "env-store")
        self.assertEqual(key, "env-key")
        self.assertFalse(generated)
        store, key, generated = signing_setup.resolve_passwords(
            None, None, env={})
        self.assertTrue(generated)
        self.assertEqual(store, key)

    def test_parse_fingerprints_normalized(self):
        out = signing_setup.parse_fingerprints(
            "SHA256: AA:BB:CC:DD  SHA1: 11:22:33")
        self.assertEqual(out["sha256"], "aabbccdd")
        self.assertEqual(out["sha1"], "112233")
        self.assertIsNone(out["md5"])

    def test_refuse_debug_keystore_overwrite(self):
        with self.assertRaises(SystemExit):
            signing_setup._ensure_not_debug(Path("debug.keystore"))
        # 独立文件名的正式 keystore 不触发拒绝
        self.assertIsNone(
            signing_setup._ensure_not_debug(Path("release/mangjuan-release.keystore")))


# --------------------------------------------------------------------------- #
# 6. manifest / 内嵌快照契约
# --------------------------------------------------------------------------- #

class ManifestSnapshotContract(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
        cls.embedded = json.loads(EMBEDDED_MANIFEST.read_text(encoding="utf-8"))
        cls.gradle = BUILD_GRADLE.read_text(encoding="utf-8")

    def test_manifest_fields_present(self):
        for key in ("versionCode", "versionName", "apkUrl", "mirrorUrl",
                    "releaseUrl", "sha256", "size", "changelog", "published"):
            self.assertIn(key, self.manifest, f"清单缺少字段 {key}")

    def test_embedded_placeholder_digest_and_size(self):
        # 内嵌快照自身摘要 / 大小刻意留空（循环依赖）；已发布 APK 摘要在外部清单
        self.assertIsNone(self.embedded["sha256"])
        self.assertIsNone(self.embedded["size"])
        self.assertRegex(str(self.manifest["sha256"]), r"^[0-9a-f]{64}$")
        self.assertIsInstance(self.manifest["size"], int)
        self.assertGreater(self.manifest["size"], 0)

    def test_external_embedded_gradle_version_aligned(self):
        self.assertEqual(self.manifest["versionName"],
                         self.embedded["versionName"])
        self.assertEqual(self.manifest["versionCode"],
                         self.embedded["versionCode"])
        m = re.search(r'versionName\s+"([^"]+)"', self.gradle)
        self.assertEqual(m.group(1), self.manifest["versionName"])
        code = re.search(r"versionCode\s+(\d+)", self.gradle)
        self.assertEqual(int(code.group(1)), self.manifest["versionCode"])
        self.assertIn(self.manifest["versionName"], self.embedded["apkUrl"])

    def test_manifest_contains_no_committed_secret(self):
        joined = json.dumps(self.manifest, ensure_ascii=False)
        self.assertNotRegex(joined, r"gh[pousr]_[A-Za-z0-9_]{36,}")
        self.assertNotRegex(joined, r"github_pat_[A-Za-z0-9_]{20,}")

    def test_embedded_snapshot_note_present(self):
        self.assertTrue(self.embedded.get("snapshotNote"),
                        "内嵌快照缺少说明备注")


if __name__ == "__main__":
    unittest.main(verbosity=2)
