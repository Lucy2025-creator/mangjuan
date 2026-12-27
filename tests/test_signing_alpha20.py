# -*- coding: utf-8 -*-
"""5.0.0-alpha.20 第二处离线备份（MJSEAL1 认证加密）单元测试。

不读取真实生产 keystore/口令；只测试封口/解封、篡改拒绝、错误口令拒绝、
明文不含口令、ZIP 成员清单与备份清单无口令字段。
真实恢复演练由 audit-loop/work-5.0.0-alpha.20/signing-feedback 驱动执行并留证据。
"""
import hashlib
import io
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import signing_offsite_backup as offsite  # noqa: E402

HAS_OPENSSL = bool(offsite.find_openssl())


@unittest.skipUnless(HAS_OPENSSL, "本机缺少 OpenSSL，跳过加密容器测试")
class SealBytesTests(unittest.TestCase):
    def test_roundtrip(self):
        secret = b"keystore-bytes-" + bytes(range(256))
        pw = "correct horse battery staple"
        blob = offsite.seal_bytes(secret, pw, iterations=100_000)
        self.assertTrue(blob.startswith(offsite.MAGIC))
        self.assertNotIn(secret, blob)
        self.assertEqual(offsite.unseal_bytes(blob, pw), secret)

    def test_wrong_password_rejected_by_hmac(self):
        blob = offsite.seal_bytes(b"payload", "pw-one", iterations=100_000)
        with self.assertRaises(ValueError):
            offsite.unseal_bytes(blob, "pw-two")

    def test_tampered_ciphertext_rejected(self):
        blob = bytearray(offsite.seal_bytes(b"payload", "pw", iterations=100_000))
        blob[offsite.HEADER_SIZE + 2] ^= 0x01
        with self.assertRaises(ValueError):
            offsite.unseal_bytes(bytes(blob), "pw")

    def test_tampered_header_rejected(self):
        blob = bytearray(offsite.seal_bytes(b"payload", "pw", iterations=100_000))
        blob[offsite.HEADER_SIZE - 1] ^= 0x01
        with self.assertRaises(ValueError):
            offsite.unseal_bytes(bytes(blob), "pw")

    def test_truncated_rejected(self):
        with self.assertRaises(ValueError):
            offsite.unseal_bytes(b"MJSEAL1\n", "pw")

    def test_bad_magic_rejected(self):
        blob = offsite.seal_bytes(b"payload", "pw", iterations=100_000)
        bad = b"BADMAGIC" + blob[8:]
        with self.assertRaises(ValueError):
            offsite.unseal_bytes(bad, "pw")

    def test_low_iterations_rejected(self):
        with self.assertRaises(ValueError):
            offsite.seal_bytes(b"x", "pw", iterations=1000)

    def test_empty_password_rejected(self):
        with self.assertRaises(ValueError):
            offsite.seal_bytes(b"x", "")

    def test_nondeterministic_salt_and_iv(self):
        a = offsite.seal_bytes(b"same", "pw", iterations=100_000)
        b = offsite.seal_bytes(b"same", "pw", iterations=100_000)
        self.assertNotEqual(a, b)
        self.assertEqual(offsite.unseal_bytes(a, "pw"), offsite.unseal_bytes(b, "pw"))


class ArchiveAndManifestTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="mj-offsite-test-"))
        self.ks = self.tmp / "test.keystore"
        self.ks.write_bytes(b"dummy-keystore-content")
        self.sidecar = self.tmp / "test.password.txt"
        self.secret_pw = "SUPER-SECRET-PASSWORD-123"
        self.sidecar.write_text(
            f"# comment\nMANGJUAN_STORE_PASSWORD={self.secret_pw}\n"
            "MANGJUAN_KEY_PASSWORD=another\n", encoding="utf-8")

    def test_build_plain_archive_members_and_hashes(self):
        archive, manifest = offsite.build_plain_archive(self.ks, self.sidecar)
        with zipfile.ZipFile(io.BytesIO(archive)) as zf:
            names = set(zf.namelist())
            self.assertIn("manifest.json", names)
            self.assertIn("keystore/test.keystore", names)
            self.assertIn("keystore/test.password.txt", names)
            inner = json.loads(zf.read("manifest.json").decode("utf-8"))
        self.assertEqual(inner["format"], "MJSEAL1")
        self.assertEqual(len(inner["members"]), 2)
        for member in inner["members"]:
            self.assertEqual(member["sha256"], hashlib.sha256(
                (self.tmp / Path(member["path"]).name).read_bytes()).hexdigest())
        # manifest 不包含口令明文
        self.assertNotIn(self.secret_pw, json.dumps(manifest, ensure_ascii=False))
        self.assertNotIn(self.secret_pw, json.dumps(inner, ensure_ascii=False))

    def test_read_password_file(self):
        self.assertEqual(offsite.read_password_file(self.sidecar), self.secret_pw)

    def test_read_password_file_plain_single_line(self):
        p = self.tmp / "plain.txt"
        p.write_text("only-password\n", encoding="utf-8")
        self.assertEqual(offsite.read_password_file(p), "only-password")

    def test_read_password_file_missing_raises(self):
        p = self.tmp / "empty.txt"
        p.write_text("# nothing\n", encoding="utf-8")
        with self.assertRaises(ValueError):
            offsite.read_password_file(p)

    @unittest.skipUnless(HAS_OPENSSL, "本机缺少 OpenSSL")
    def test_seal_backup_plaintext_not_in_container_or_manifest(self):
        out = self.tmp / "out.mjseal"
        manifest = offsite.seal_backup(
            self.ks, self.sidecar, out, self.secret_pw, iterations=100_000,
            pin_sha256="ab" * 32)
        blob = out.read_bytes()
        self.assertTrue(blob.startswith(offsite.MAGIC))
        self.assertNotIn(self.secret_pw.encode("utf-8"), blob)
        self.assertNotIn(b"dummy-keystore-content", blob)
        manifest_text = json.dumps(manifest, ensure_ascii=False)
        self.assertNotIn(self.secret_pw, manifest_text)
        self.assertNotIn("another", manifest_text)  # MANGJUAN_KEY_PASSWORD 也不泄露
        self.assertNotIn("store_pw", manifest_text)
        self.assertNotIn("password\":", manifest_text.lower())
        self.assertEqual(manifest["container"]["sha256"], hashlib.sha256(blob).hexdigest())
        self.assertEqual(manifest["keystore_sha256"], hashlib.sha256(
            b"dummy-keystore-content").hexdigest())
        self.assertEqual(manifest["pin_sha256"], "ab" * 32)
        # 能解密并还原 ZIP
        plain = offsite.unseal_bytes(blob, self.secret_pw)
        with zipfile.ZipFile(io.BytesIO(plain)) as zf:
            self.assertIn("keystore/test.keystore", zf.namelist())


class CleanupProdRetentionTests(unittest.TestCase):
    """发布清理不能误删与当前版本并存的 .prod.apk。"""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="mj-cleanup-a20-"))
        for name in ("mangjuan-5.0.0-alpha.19.apk",
                     "mangjuan-5.0.0-alpha.19.prod.apk",
                     "mangjuan-5.0.0-alpha.20.apk",
                     "mangjuan-5.0.0-alpha.20.prod.apk"):
            (self.tmp / name).write_bytes(b"apk")

    def test_parse_version_strips_prod_suffix(self):
        import cleanup_old_apks as cleanup
        self.assertEqual(cleanup.parse_version("mangjuan-5.0.0-alpha.20.prod.apk"),
                         "5.0.0-alpha.20")
        self.assertEqual(cleanup.parse_version("mangjuan-5.0.0-alpha.20.apk"),
                         "5.0.0-alpha.20")

    def test_keep_version_keeps_both_channels(self):
        import cleanup_old_apks as cleanup
        plan = cleanup.plan_cleanup(self.tmp, keep_version="5.0.0-alpha.20")
        self.assertEqual({p.name for p in plan.keep},
                         {"mangjuan-5.0.0-alpha.20.apk",
                          "mangjuan-5.0.0-alpha.20.prod.apk"})
        self.assertEqual({p.name for p in plan.delete},
                         {"mangjuan-5.0.0-alpha.19.apk",
                          "mangjuan-5.0.0-alpha.19.prod.apk"})

    def test_keep_file_also_keeps_prod_sibling(self):
        import cleanup_old_apks as cleanup
        plan = cleanup.plan_cleanup(self.tmp, keep_file="mangjuan-5.0.0-alpha.20.apk")
        self.assertEqual({p.name for p in plan.keep},
                         {"mangjuan-5.0.0-alpha.20.apk",
                          "mangjuan-5.0.0-alpha.20.prod.apk"})


if __name__ == "__main__":
    unittest.main(verbosity=2)