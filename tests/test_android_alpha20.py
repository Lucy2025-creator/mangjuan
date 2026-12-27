# -*- coding: utf-8 -*-
"""5.0.0-alpha.20 Android 更新包完整性校验契约（离线，不起服务 / 模拟器）。

背景（alpha.19 遗留门槛）：UpdateChecker 下载 APK 后直接拉起安装器，未校验
manifest 的 sha256 / size。alpha.20 在安装前校验：
  - 清单提供 sha256（hex，兼容 `sha256:` / `sha256=` 前缀）与 size；
  - 实际文件大小、SHA-256 与清单一致才拉起安装器；
  - 不一致 / 文件缺失 → 隔离坏包、提示“安装包校验失败，请重新下载”，不得安装；
  - 清单未提供 size/sha256（旧 GitHub Release 资产路径）→ no-metadata，不阻断；
  - 保留 https-only 守卫、既有更新卡 / 进度 / 回退文案。

范围（与主控任务边界对齐）：
  - 静态源码断言（pyapp 活动工程）；
  - Python 镜像校验逻辑单测：正确接受 / 错误 sha 拒绝 / 错误大小拒绝 / 缺失元数据放行 /
    坏文件缺失拒绝。Java 侧同构函数见 UpdateChecker.verifyApk / normalizeSha256 /
    sha256Hex；镜像仅用于在无 JDK/模拟器的主机上离线覆盖判定分支。
  - 不在本文件范围：server.py / 翻译后端 / 来源账本 / 版本号 / 打包发布脚本。
"""
import hashlib
import os
import re
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
JAVA = ROOT / "mobile" / "pyapp" / "app" / "src" / "main" / "java" / "com" / "mangjuan" / "reader" / "UpdateChecker.java"


def _read() -> str:
    return JAVA.read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# Python 镜像：与 UpdateChecker.java 同构的归一化 / 校验判定
# ---------------------------------------------------------------------------

def normalize_sha256(raw):
    """兼容 sha256: / sha256= 前缀、大小写与空白；非 64 位十六进制返回空串。"""
    if raw is None:
        return ""
    s = raw.strip().lower()
    key = s.find("sha256")
    if key >= 0:
        colon = s.find(":", key)
        eq = s.find("=", key)
        cut = -1
        if colon >= 0:
            cut = colon + 1
        elif eq >= 0:
            cut = eq + 1
        if cut >= 0:
            s = s[cut:].strip()
    hex_chars = [c for c in s if ("0" <= c <= "9") or ("a" <= c <= "f")]
    return "".join(hex_chars) if len(hex_chars) == 64 else ""


def sha256_hex(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def verify_apk(path, expected_sha256, expected_size):
    """返回 (status, detail)；status == 'ok' 才允许拉起安装器。"""
    if expected_size < 0 and not expected_sha256:
        return "no-metadata", "清单未提供 size/sha256，跳过完整性校验"
    if not path or not os.path.isfile(path):
        return "missing-file", "安装包文件不存在"
    actual_size = os.path.getsize(path)
    if expected_size >= 0 and actual_size != expected_size:
        return "size-mismatch", f"大小不一致：实际 {actual_size} / 清单 {expected_size}"
    if expected_sha256:
        try:
            actual = sha256_hex(path)
        except Exception as exc:  # noqa: BLE001
            return "sha-error", f"摘要校验失败：{exc}"
        if actual != expected_sha256:
            return "sha-mismatch", "SHA-256 不一致"
    return "ok", "校验通过"


class MirrorVerifyLogic(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "mangjuan-update.apk"
        self.path.write_bytes(b"PK\x03\x04" + b"\x00" * 2048)
        self.size = self.path.stat().st_size
        self.sha = sha256_hex(self.path)

    def tearDown(self):
        self.tmp.cleanup()

    def test_correct_size_and_sha_accepted(self):
        status, _ = verify_apk(str(self.path), self.sha, self.size)
        self.assertEqual(status, "ok")

    def test_wrong_sha_rejected(self):
        fake = "0" * 64
        status, detail = verify_apk(str(self.path), fake, self.size)
        self.assertEqual(status, "sha-mismatch")
        self.assertIn("SHA-256", detail)

    def test_wrong_size_rejected(self):
        status, detail = verify_apk(str(self.path), self.sha, self.size + 1)
        self.assertEqual(status, "size-mismatch")
        self.assertIn("大小不一致", detail)

    def test_missing_metadata_legacy_pass(self):
        status, _ = verify_apk(str(self.path), "", -1)
        self.assertEqual(status, "no-metadata")

    def test_missing_file_rejected(self):
        status, _ = verify_apk(str(Path(self.tmp.name) / "nope.apk"), self.sha, self.size)
        self.assertEqual(status, "missing-file")

    def test_normalize_strips_prefix_and_case(self):
        self.assertEqual(normalize_sha256("sha256:" + self.sha.upper()), self.sha)
        self.assertEqual(normalize_sha256("sha256=" + self.sha), self.sha)
        self.assertEqual(normalizeSha := normalize_sha256(self.sha), self.sha)
        self.assertEqual(normalize_sha256("not-a-hash"), "")
        self.assertEqual(normalize_sha256(None), "")


class UpdateCheckerContract(unittest.TestCase):
    def setUp(self):
        self.text = _read()

    def test_manifest_reads_sha256_and_size(self):
        self.assertIn('optString("sha256"', self.text)
        self.assertIn("optLong(\"size\"", self.text)

    def test_verify_gates_install_before_installer(self):
        # 校验在 install(...) 之前；verifyApk 失败走隔离与失败提示
        self.assertIn("verifyApk(target, lastSha256, lastSize)", self.text)
        self.assertIn("quarantineBad(target)", self.text)
        self.assertIn("安装包校验失败，请重新下载", self.text)
        install_idx = self.text.index("install(activity, target)")
        verify_idx = self.text.index("verifyApk(target, lastSha256, lastSize)")
        self.assertLess(verify_idx, install_idx)

    def test_sha256_digest_and_quarantine_present(self):
        self.assertIn("MessageDigest.getInstance(\"SHA-256\")", self.text)
        self.assertIn("normalizeSha256", self.text)
        self.assertIn("mangjuan-update.quarantine", self.text)

    def test_https_only_guard_retained(self):
        self.assertIn('startsWith("https://")', self.text)
        self.assertIn("FileProvider.getUriForFile", self.text)
        # 回环调试地址不得残留进正式源码
        self.assertNotIn("10.0.2.2", self.text)
        self.assertNotIn("ProgressDialog", self.text)

    def test_no_forbidden_marker(self):
        # 本工程门槛：不得在被禁文件写入 alpha20 审计标记；这里仅巡检 Java 自身无版本 bump
        self.assertNotIn("versionCode 50020", self.text)

    def test_result_class_exposes_ok(self):
        self.assertIn("static final class VerifyResult", self.text)
        self.assertIn("this.ok", self.text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
