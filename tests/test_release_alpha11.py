# -*- coding: utf-8 -*-
"""5.0.0-alpha.11 发布工程化单测（离线；不推送 GitHub、不上传 Release、不碰历史 APK）。

覆盖：
  * 源码包 allowlist / denylist 与 secret 扫描；
  * LICENSE / README / BUILDING / SOURCE_MANIFEST 生成；
  * sync 脚本 dry-run 规划（新增 / 更新 / 删除 / 未变化）；
  * cleanup_old_apks 在临时目录的安全行为（只删旧 mangjuan-*.apk）；
  * signing_setup 环境核对 / env 模板 / 指纹 pin 纯函数与临时证书链路。
"""
import json
import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

import package_source as ps  # noqa: E402
import sync_source_to_github as sync  # noqa: E402
import cleanup_old_apks as cleanup  # noqa: E402
import signing_setup as signing  # noqa: E402


GRADLE_SAMPLE = """
android {
    defaultConfig {
        versionCode 50011
        versionName "5.0.0-alpha.11"
    }
}
"""


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _build_fixture(repo: Path) -> None:
    """构造一个迷你仓库树，覆盖源码 / 数据 / 个人状态 / 缓存 / secret / 构建产物。"""
    _write(repo / "server.py", "# backend\n")
    _write(repo / "app.js", "// frontend\n")
    _write(repo / "style.css", "/* style */\n")
    _write(repo / "README.md", "# Mangjuan\n")
    _write(repo / "requirements.txt", "requests>=2.32,<3\n")
    _write(repo / "app-manifest.json", '{"versionName": "5.0.0-alpha.11"}')
    _write(repo / "sources-extra.json", "[]")
    # 个人状态 / 运行态缓存（必须排除）
    _write(repo / "account.json", '{"token": "x", "sync_key": "y"}')
    _write(repo / "recommend-cache.json", '{"cached": true}')
    # 疑似 secret（内容扫描必须排除）
    _write(repo / "leak.py",
           'TOKEN = "ghp_abcdefghijklmnopqrstuvwxyz0123456789ABCD"\n')
    # 构建产物 / 日志 / 字节码（必须排除）
    _write(repo / "old.apk", "binary")
    _write(repo / "debug.log", "log")
    _write(repo / "__pycache__/x.pyc", "bytecode")

    _write(repo / "scripts/build_release_apk.ps1", "# ps1\n")
    _write(repo / "docs/RELEASE_SIGNING.md", "# signing\n")
    _write(repo / "tests/test_x.py", "def test_ok(): pass\n")
    _write(repo / "source-packs/custom.json", "{}")

    # Android Gradle 工程（含临时残留与构建产物，必须排除）
    _write(repo / "mobile/pyapp/settings.gradle", "rootProject.name='mangjuan'")
    _write(repo / "mobile/pyapp/build.gradle", "// root gradle")
    _write(repo / "mobile/pyapp/gradlew", "#!/bin/sh")
    _write(repo / "mobile/pyapp/gradlew.bat", "@echo off")
    _write(repo / "mobile/pyapp/app/build.gradle", GRADLE_SAMPLE)
    _write(repo / "mobile/pyapp/app/src/main/AndroidManifest.xml", "<manifest/>")
    _write(repo / "mobile/pyapp/app/src/main/python/server.py", "# py backend")
    _write(repo / "mobile/pyapp/app/zzzzzzz", "temp")  # pip 临时残留
    _write(repo / "mobile/pyapp/app/build/intermediates/x.so", "native lib")
    _write(repo / "mobile/python-wheels/requests.whl", "wheel")
    _write(repo / "mobile/tools/debug.keystore", "debug-keystore-bytes")


class SourcePackageSelectionTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self._tmp.name) / "repo"
        _build_fixture(self.repo)
        self.result = ps.collect_files(self.repo)
        self.rels = {e.rel for e in self.result.entries}

    def tearDown(self):
        self._tmp.cleanup()

    def test_keeps_source_and_data(self):
        for rel in ("server.py", "app.js", "style.css", "README.md",
                    "requirements.txt", "app-manifest.json", "sources-extra.json",
                    "scripts/build_release_apk.ps1", "docs/RELEASE_SIGNING.md",
                    "tests/test_x.py", "source-packs/custom.json",
                    "mobile/pyapp/app/src/main/python/server.py",
                    "mobile/python-wheels/requests.whl",
                    "mobile/tools/debug.keystore"):
            self.assertIn(rel, self.rels, f"应保留：{rel}")

    def test_excludes_personal_state_cache_secret_and_build_artifacts(self):
        excluded = {e["path"] for e in self.result.excluded}
        for rel in ("account.json", "recommend-cache.json", "leak.py",
                    "old.apk", "debug.log", "mobile/pyapp/app/zzzzzzz"):
            self.assertIn(rel, excluded, f"应排除：{rel}")
        self.assertNotIn("account.json", self.rels)
        self.assertNotIn("leak.py", self.rels)
        self.assertNotIn("__pycache__/x.pyc", self.rels)
        self.assertNotIn("mobile/pyapp/app/build/intermediates/x.so", self.rels)

    def test_secret_flag_recorded(self):
        self.assertTrue(self.result.secret_flags)
        self.assertEqual(self.result.secret_flags[0]["path"], "leak.py")

    def test_test_dir_fixture_literal_relaxed(self):
        # tests/ 路径下合成占位串不拦截；原始扫描口径仍能识别同类合成夹具
        ghp_fixture = 'TOKEN = "ghp_abcdefghijklmnopqrstuvwxyz0123456789ABCD"'
        self.assertEqual(ps.scan_file_secrets(ghp_fixture, "tests/test_x.py"), [])
        self.assertTrue(ps.scan_secrets(ghp_fixture))
        api_fixture = 'api_key="AbC123_-+.XYZ9876543210"'
        self.assertEqual(ps.scan_file_secrets(api_fixture, "tests/test_x.py"), [])
        self.assertTrue(ps.scan_secrets(api_fixture))
        # 非 tests/ 路径按原始口径拦截夹具串
        self.assertTrue(ps.scan_file_secrets(ghp_fixture, "leak.py"))

    def test_version_read_from_gradle(self):
        code, name = ps.parse_gradle_version(GRADLE_SAMPLE)
        self.assertEqual(code, 50011)
        self.assertEqual(name, "5.0.0-alpha.11")


class ManifestAndZipTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self._tmp.name) / "repo"
        _build_fixture(self.repo)
        self.result = ps.collect_files(self.repo)

    def tearDown(self):
        self._tmp.cleanup()

    def test_manifest_structure(self):
        manifest = ps.build_manifest(self.result)
        self.assertEqual(manifest["file_count"], len(self.result.entries))
        self.assertGreater(manifest["total_bytes"], 0)
        self.assertEqual(len(manifest["files"]), len(self.result.entries))
        for entry in manifest["files"]:
            self.assertIn("sha256", entry)
            self.assertIn("size", entry)
        self.assertIn("excluded_summary", manifest)
        self.assertIn("secret_scan", manifest)

    def test_zip_contains_docs_and_manifest(self):
        out = self.repo / "audit-loop" / "src.zip"
        ps.write_source_package(self.result, out, self.repo)
        with zipfile.ZipFile(out) as zf:
            names = zf.namelist()
        for suffix in ("LICENSE", "README.md", "BUILDING.md",
                       "SOURCE_MANIFEST.json"):
            self.assertTrue(any(n.endswith(suffix) for n in names), suffix)
        # 个人状态 / secret 不得进入包
        self.assertFalse(any("account.json" in n for n in names))
        self.assertFalse(any("leak.py" in n for n in names))
        manifest_name = [n for n in names if n.endswith("SOURCE_MANIFEST.json")][0]
        with zipfile.ZipFile(out) as zf:
            manifest = json.loads(zf.read(manifest_name))
        self.assertEqual(manifest["file_count"], len(self.result.entries))

    def test_readme_render_updates_version(self):
        rendered = ps.render_readme("# 旧 README\n", "5.0.0-alpha.11",
                                    "2026-12-22T00:00:00+08:00")
        self.assertIn("5.0.0-alpha.11", rendered)
        self.assertIn("源码包项目结构", rendered)


class SyncPlanTest(unittest.TestCase):
    def _entry(self, rel: str, size: int) -> ps.PackageEntry:
        return ps.PackageEntry(rel=rel, abs_path=Path(rel), arcname=rel,
                               size=size, sha256="x", group="test")

    def test_plan_classifies_add_update_delete_unchanged(self):
        local = [self._entry("a.txt", 10), self._entry("b.txt", 99),
                 self._entry("new.txt", 1)]
        remote = {
            "a.txt": {"type": "blob", "size": 10},
            "b.txt": {"type": "blob", "size": 20},
            "gone.txt": {"type": "blob", "size": 1},
        }
        plan = sync.build_plan(local, remote)
        self.assertEqual({e.rel for e in plan.to_add}, {"new.txt"})
        self.assertEqual({e.rel for e in plan.to_update}, {"b.txt"})
        self.assertEqual(plan.to_delete, ["gone.txt"])
        self.assertEqual(plan.unchanged, ["a.txt"])

    def test_plan_summary_counts(self):
        local = [self._entry("a.txt", 10)]
        plan = sync.build_plan(local, {"a.txt": {"type": "blob", "size": 10}})
        summary = plan.plan_summary()
        self.assertEqual(summary["to_add"], 0)
        self.assertEqual(summary["unchanged"], 1)


class CleanupApksTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.mobile = Path(self._tmp.name) / "mobile"
        self.mobile.mkdir()
        for name in ("mangjuan-5.0.0-alpha.8.apk",
                     "mangjuan-5.0.0-alpha.9.apk",
                     "mangjuan-5.0.0-alpha.10.apk",
                     "mangjuan.apk"):
            (self.mobile / name).write_bytes(b"apk")
        (self.mobile / "notes.txt").write_text("keep me")

    def tearDown(self):
        self._tmp.cleanup()

    def test_dry_run_plan_deletes_only_old_apks(self):
        plan = cleanup.plan_cleanup(self.mobile, keep_version="5.0.0-alpha.10")
        self.assertEqual({p.name for p in plan.keep},
                         {"mangjuan-5.0.0-alpha.10.apk"})
        self.assertEqual({p.name for p in plan.delete},
                         {"mangjuan-5.0.0-alpha.8.apk",
                          "mangjuan-5.0.0-alpha.9.apk"})

    def test_execute_removes_old_keeps_rest(self):
        plan = cleanup.plan_cleanup(self.mobile, keep_version="5.0.0-alpha.10")
        removed = cleanup.execute_cleanup(self.mobile, plan)
        self.assertEqual({p.name for p in removed},
                         {"mangjuan-5.0.0-alpha.8.apk",
                          "mangjuan-5.0.0-alpha.9.apk"})
        remaining = {p.name for p in self.mobile.iterdir()}
        self.assertIn("mangjuan-5.0.0-alpha.10.apk", remaining)
        self.assertIn("mangjuan.apk", remaining)
        self.assertIn("notes.txt", remaining)
        self.assertNotIn("mangjuan-5.0.0-alpha.8.apk", remaining)

    def test_parse_version(self):
        self.assertEqual(cleanup.parse_version("mangjuan-5.0.0-alpha.10.apk"),
                         "5.0.0-alpha.10")
        self.assertIsNone(cleanup.parse_version("mangjuan.apk"))


class SigningTest(unittest.TestCase):
    def test_check_signing_env_warns_without_config(self):
        checks = signing.check_signing_env({})
        statuses = {c["item"]: c["status"] for c in checks}
        self.assertEqual(statuses[signing.ENV_KEYSTORE_PATH], "WARN")

    def test_check_signing_env_fails_missing_password_when_keystore_set(self):
        checks = signing.check_signing_env(
            {signing.ENV_KEYSTORE_PATH: "/x/release.keystore"})
        failed = [c for c in checks if c["status"] == "FAIL"]
        self.assertTrue(failed)

    def test_env_template_has_no_secret(self):
        lines = signing.env_template_lines("x.keystore", "mangjuan")
        text = "\n".join(lines)
        self.assertIn('MANGJUAN_STORE_PASSWORD=""', text)
        self.assertIn('MANGJUAN_KEY_PASSWORD=""', text)

    def test_constants_match_gradle_env_names(self):
        gradle = (ROOT / "mobile" / "pyapp" / "app" / "build.gradle").read_text(
            encoding="utf-8")
        for var in (signing.ENV_KEYSTORE_PATH, signing.ENV_STORE_PASSWORD,
                    signing.ENV_KEY_ALIAS, signing.ENV_KEY_PASSWORD):
            self.assertIn(var, gradle)

    def test_temp_keystore_verify_pin(self):
        keytool = signing.locate_keytool(ROOT)
        if keytool is None:
            self.skipTest("未找到 JDK keytool.exe")
        with tempfile.TemporaryDirectory() as td:
            ks = Path(td) / "tmp-release.keystore"
            rc = signing.main([
                "generate", "--keystore", str(ks),
                "--alias", "mangjuan-test",
                "--store-password", "TempPass-alpha11",
                "--key-password", "TempPass-alpha11",
            ])
            self.assertEqual(rc, 0)
            result = signing.verify_keystore(ks, "TempPass-alpha11", keytool)
            self.assertEqual(len(result["fingerprints"]["sha256"]), 64)
            self.assertIsNone(result["pin_match"])
            ok = signing.verify_keystore(
                ks, "TempPass-alpha11", keytool,
                pin_sha256=result["fingerprints"]["sha256"])
            self.assertTrue(ok["pin_match"])

    def test_verify_subcommand_runs_without_env(self):
        rc = signing.main(["verify"])
        self.assertEqual(rc, 0)


if __name__ == "__main__":
    unittest.main()
