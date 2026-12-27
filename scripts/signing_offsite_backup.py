# -*- coding: utf-8 -*-
"""正式发布 keystore 的第二处离线备份（加密容器）与恢复演练。

设计目标
--------
- 第二份副本写入可移动 USB 介质上的独立目录（默认 E:\\MangjuanSecretsOfflineBackup），
  不依赖第一处 ``D:\\DSH\\mangjuan-secrets\\backup``。
- 备份为 **认证加密容器**（``.mjseal``）：PBKDF2-HMAC-SHA256 派生加密/MAC 密钥，
  AES-256-CBC（OpenSSL 实现）加密，HMAC-SHA256 校验完整密文；口令不写入容器或清单。
- 容器内是 ZIP（keystore + 口令侧car + 非秘密 manifest）；恢复演练解密到临时目录，
  校验 ZIP 成员哈希，再调用 keytool 读证书指纹并与 pin 比对，不写回原位置。
- 任何日志/清单都不打印口令；本工具只使用现有侧car中的 store password 作为封口口令，
  因此不需要再记一个新口令。恢复时需由持有人提供同一口令或侧car。

用法
----
    python scripts/signing_offsite_backup.py seal \
      --keystore D:\\DSH\\mangjuan-secrets\\mangjuan-production.keystore \
      --sidecar D:\\DSH\\mangjuan-secrets\\mangjuan-production.password.txt \
      --out E:\\MangjuanSecretsOfflineBackup\\mangjuan-production-2026-12-27.mjseal \
      --manifest-out <evidence>/offsite-backup-manifest.json \
      --pin-sha256 <cert sha256>

    python scripts/signing_offsite_backup.py restore-drill \
      --sealed E:\\MangjuanSecretsOfflineBackup\\mangjuan-production-2026-12-27.mjseal \
      --password-file D:\\DSH\\mangjuan-secrets\\mangjuan-production.password.txt \
      --pin-sha256 <cert sha256> \
      --drill-out <evidence>/offsite-restore-drill.json
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import io
import json
import os
import secrets
import shutil
import struct
import subprocess
import sys
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import signing_setup as ss  # noqa: E402

MAGIC = b"MJSEAL1\n"
HEADER_FMT = ">8sI16s16s"  # magic, iterations, salt, iv
HEADER_SIZE = struct.calcsize(HEADER_FMT)
TAG_SIZE = 32
DEFAULT_ITERATIONS = 200_000
ENV_STORE_PASSWORD = "MANGJUAN_STORE_PASSWORD"


def find_openssl() -> str | None:
    """定位 OpenSSL（Git for Windows 自带，或 PATH）。"""
    candidates = [
        Path(r"C:\Program Files\Git\usr\bin\openssl.exe"),
        Path(r"C:\Program Files\Git\mingw64\bin\openssl.exe"),
    ]
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    found = shutil.which("openssl")
    return found


def _openssl_version(openssl: str) -> str:
    try:
        out = subprocess.run([openssl, "version"], capture_output=True, text=True,
                             timeout=10, check=False)
        return (out.stdout or out.stderr or "").strip()
    except Exception:  # noqa: BLE001
        return ""


def _derive_keys(password: str, salt: bytes, iterations: int) -> tuple[bytes, bytes]:
    """PBKDF2-HMAC-SHA256 → 32B 加密密钥 + 32B MAC 密钥。"""
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations, dklen=64)
    return dk[:32], dk[32:]


def _run_encrypt(openssl: str, key: bytes, iv: bytes, data: bytes) -> bytes:
    cmd = [openssl, "enc", "-aes-256-cbc", "-K", key.hex(), "-iv", iv.hex(), "-nosalt"]
    proc = subprocess.run(cmd, input=data, capture_output=True, timeout=120)
    if proc.returncode != 0:
        raise RuntimeError(f"openssl 加密失败: {proc.stderr.decode('utf-8', 'replace')[:200]}")
    return proc.stdout


def _run_decrypt(openssl: str, key: bytes, iv: bytes, data: bytes) -> bytes:
    cmd = [openssl, "enc", "-d", "-aes-256-cbc", "-K", key.hex(), "-iv", iv.hex(), "-nosalt"]
    proc = subprocess.run(cmd, input=data, capture_output=True, timeout=120)
    if proc.returncode != 0:
        raise ValueError("解密失败（口令错误或密文损坏）")
    return proc.stdout


def seal_bytes(plaintext: bytes, password: str, *,
               iterations: int = DEFAULT_ITERATIONS,
               openssl: str | None = None) -> bytes:
    """把任意明文字节封装为 MJSEAL1 认证加密容器。"""
    if not password:
        raise ValueError("封口口令不能为空")
    openssl = openssl or find_openssl()
    if not openssl:
        raise RuntimeError("未找到 OpenSSL，无法加密备份")
    if iterations < 100_000:
        raise ValueError("PBKDF2 迭代次数过低")
    salt = secrets.token_bytes(16)
    iv = secrets.token_bytes(16)
    enc_key, mac_key = _derive_keys(password, salt, iterations)
    header = struct.pack(HEADER_FMT, MAGIC, iterations, salt, iv)
    cipher = _run_encrypt(openssl, enc_key, iv, plaintext)
    tag = hmac.new(mac_key, header + cipher, hashlib.sha256).digest()
    return header + cipher + tag


def unseal_bytes(blob: bytes, password: str, *, openssl: str | None = None) -> bytes:
    """校验 HMAC 后解密 MJSEAL1 容器；口令错误/密文被改统一抛 ValueError。"""
    if len(blob) < HEADER_SIZE + TAG_SIZE + 16:
        raise ValueError("备份容器过短或格式无效")
    magic, iterations, salt, iv = struct.unpack(HEADER_FMT, blob[:HEADER_SIZE])
    if magic != MAGIC:
        raise ValueError("不是 MJSEAL1 备份容器")
    if iterations < 100_000:
        raise ValueError("容器迭代次数异常")
    body = blob[HEADER_SIZE:-TAG_SIZE]
    tag = blob[-TAG_SIZE:]
    enc_key, mac_key = _derive_keys(password, salt, iterations)
    expected = hmac.new(mac_key, blob[:HEADER_SIZE] + body, hashlib.sha256).digest()
    if not hmac.compare_digest(tag, expected):
        raise ValueError("口令错误或备份已损坏（HMAC 校验失败）")
    openssl = openssl or find_openssl()
    if not openssl:
        raise RuntimeError("未找到 OpenSSL，无法解密备份")
    return _run_decrypt(openssl, enc_key, iv, body)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def build_plain_archive(keystore: Path, sidecar: Path | None) -> tuple[bytes, dict]:
    """构造待加密 ZIP（keystore + 口令侧car + 非秘密 manifest）。"""
    members: list[dict] = []
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        ks_bytes = keystore.read_bytes()
        zf.writestr(f"keystore/{keystore.name}", ks_bytes)
        members.append({"path": f"keystore/{keystore.name}", "size": len(ks_bytes),
                        "sha256": hashlib.sha256(ks_bytes).hexdigest()})
        if sidecar and sidecar.is_file():
            sc_bytes = sidecar.read_bytes()
            zf.writestr(f"keystore/{sidecar.name}", sc_bytes)
            members.append({"path": f"keystore/{sidecar.name}", "size": len(sc_bytes),
                            "sha256": hashlib.sha256(sc_bytes).hexdigest()})
        manifest = {
            "format": "MJSEAL1",
            "created_at": _now_iso(),
            "note": "keystore 与口令侧car 的加密备份；口令不在容器/清单中",
            "members": members,
        }
        zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
    return buf.getvalue(), manifest


def read_password_file(path: Path) -> str:
    """从口令侧car读取 store password（不打印）。"""
    text = path.read_text(encoding="utf-8")
    for line in text.splitlines():
        if line.startswith(f"{ENV_STORE_PASSWORD}="):
            pw = line.split("=", 1)[1].strip()
            if pw:
                return pw
    # 兼容：文件本身只有一行口令
    lines = [ln.strip() for ln in text.splitlines() if ln.strip() and not ln.strip().startswith("#")]
    if len(lines) == 1 and "=" not in lines[0]:
        return lines[0]
    raise ValueError(f"未在口令文件找到 {ENV_STORE_PASSWORD}=…")


def seal_backup(keystore: Path, sidecar: Path | None, out_path: Path, password: str, *,
                iterations: int = DEFAULT_ITERATIONS, pin_sha256: str | None = None,
                repo: Path = ROOT) -> dict:
    """加密写入第二处离线备份，返回非秘密清单（不含口令）。"""
    keystore = keystore.resolve()
    if not keystore.is_file():
        raise FileNotFoundError(f"keystore 不存在: {keystore}")
    if not password:
        raise ValueError("封口口令不能为空")
    out_path = out_path.resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    plain, inner_manifest = build_plain_archive(keystore, sidecar)
    sealed = seal_bytes(plain, password, iterations=iterations)
    tmp = out_path.with_name(out_path.name + f".{secrets.token_hex(4)}.tmp")
    tmp.write_bytes(sealed)
    tmp.replace(out_path)
    acl = None
    try:
        acl = ss.harden_secret_file(out_path)
    except Exception:  # noqa: BLE001
        acl = None  # 可移动介质可能不支持 icacls，容器本身已加密
    manifest: dict = {
        "format": "MJSEAL1",
        "created_at": _now_iso(),
        "container": {
            "path": str(out_path),
            "size": len(sealed),
            "sha256": hashlib.sha256(sealed).hexdigest(),
        },
        "encryption": {
            "cipher": "AES-256-CBC + HMAC-SHA256 (encrypt-then-MAC)",
            "kdf": f"PBKDF2-HMAC-SHA256 ({iterations} iterations, 16B salt)",
            "openssl": _openssl_version(find_openssl() or ""),
            "password_source": "store password（不随备份保存/打印；由持有人或既有口令侧car提供）",
        },
        "inner_members": inner_manifest["members"],
        "keystore_name": keystore.name,
        "keystore_sha256": ss.hashlib_sha256(keystore),
    }
    if sidecar and sidecar.is_file():
        manifest["sidecar_name"] = sidecar.name
        manifest["sidecar_sha256"] = ss.hashlib_sha256(sidecar)
    if pin_sha256:
        manifest["pin_sha256"] = pin_sha256.lower()
    if acl:
        manifest["acl"] = acl
    return manifest


def restore_drill(sealed_path: Path, password: str, *, pin_sha256: str | None = None,
                  repo: Path = ROOT, alias: str = "mangjuan") -> dict:
    """从加密容器恢复演练：解密到临时目录 → 校验 ZIP → keytool 指纹 pin 比对。"""
    sealed_path = sealed_path.resolve()
    blob = sealed_path.read_bytes()
    drill: dict = {
        "container": str(sealed_path),
        "container_size": len(blob),
        "container_sha256": hashlib.sha256(blob).hexdigest(),
        "checked_at": _now_iso(),
    }
    plain = unseal_bytes(blob, password)
    drill["unseal_ok"] = True
    drill["archive_sha256"] = hashlib.sha256(plain).hexdigest()
    keytool = ss.locate_keytool(repo)
    if keytool is None:
        raise RuntimeError("未找到 JDK keytool.exe")
    with tempfile.TemporaryDirectory(prefix="mj-offsite-drill-") as tmp:
        tmpdir = Path(tmp)
        with zipfile.ZipFile(io.BytesIO(plain), "r") as zf:
            names = zf.namelist()
            if "manifest.json" not in names:
                raise ValueError("备份内缺少 manifest.json")
            inner = json.loads(zf.read("manifest.json").decode("utf-8"))
            members = []
            for member in inner.get("members", []):
                data = zf.read(member["path"])
                ok = (len(data) == member["size"]
                      and hashlib.sha256(data).hexdigest() == member["sha256"])
                members.append({"path": member["path"], "size": len(data), "ok": ok})
                if not ok:
                    raise ValueError(f"备份成员校验失败: {member['path']}")
                target = tmpdir / Path(member["path"]).name
                target.write_bytes(data)
            drill["members"] = members
            drill["members_ok"] = all(m["ok"] for m in members)
            ks_files = [p for p in tmpdir.iterdir() if p.suffix.lower() == ".keystore"]
            if not ks_files:
                raise ValueError("备份内未找到 keystore")
            restored = ks_files[0]
            meta = ss.collect_cert_metadata(restored, password, keytool, alias)
            drill["metadata"] = meta
            sha = meta["fingerprints"]["sha256"]
            drill["fingerprint_sha256"] = sha
            if pin_sha256:
                drill["pin_match"] = sha == pin_sha256.lower()
                if not drill["pin_match"]:
                    drill["error"] = "恢复后指纹与 pin 不一致"
            drill["ok"] = not drill.get("error")
    return drill


def cmd_seal(args: argparse.Namespace, repo: Path) -> int:
    keystore = Path(args.keystore).resolve()
    sidecar = Path(args.sidecar).resolve() if args.sidecar else keystore.with_suffix(".password.txt")
    password = read_password_file(Path(args.password_file).resolve()) if args.password_file \
        else read_password_file(sidecar)
    out_path = Path(args.out)
    manifest = seal_backup(keystore, sidecar if sidecar.is_file() else None, out_path,
                           password, iterations=args.iterations, pin_sha256=args.pin_sha256,
                           repo=repo)
    print(f"[ OK ] 第二处加密备份已写入：{out_path}")
    print(f"  container size={manifest['container']['size']} "
          f"sha256={manifest['container']['sha256']}")
    print(f"  加密：{manifest['encryption']['cipher']} / {manifest['encryption']['kdf']}")
    if args.manifest_out:
        mp = Path(args.manifest_out)
        if not mp.is_absolute():
            mp = (repo / mp).resolve()
        mp.parent.mkdir(parents=True, exist_ok=True)
        mp.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"[ OK ] 非秘密备份清单：{mp}")
    return 0


def cmd_restore_drill(args: argparse.Namespace, repo: Path) -> int:
    sealed = Path(args.sealed).resolve()
    password = read_password_file(Path(args.password_file).resolve()) if args.password_file \
        else read_password_file(Path(args.sidecar).resolve())
    try:
        drill = restore_drill(sealed, password, pin_sha256=args.pin_sha256,
                              repo=repo, alias=args.alias)
    except Exception as exc:  # noqa: BLE001
        drill = {"container": str(sealed), "ok": False, "pin_match": False,
                 "error": str(exc), "checked_at": _now_iso()}
    print(f"== 第二处加密备份恢复演练：{sealed.name}")
    print(f"  ok={drill.get('ok')} pin_match={drill.get('pin_match')} "
          f"sha256={drill.get('fingerprint_sha256')}")
    if args.drill_out:
        dp = Path(args.drill_out)
        if not dp.is_absolute():
            dp = (repo / dp).resolve()
        dp.parent.mkdir(parents=True, exist_ok=True)
        dp.write_text(json.dumps(drill, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"[ OK ] 演练结果（不含口令）：{dp}")
    return 0 if drill.get("ok") else 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="正式 keystore 第二处离线备份（MJSEAL1 加密）")
    sub = ap.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("seal", help="把 keystore 与口令侧car 封成认证加密容器到第二处介质")
    s.add_argument("--keystore", required=True)
    s.add_argument("--sidecar", default=None)
    s.add_argument("--password-file", default=None, help="默认读取侧car中的 store password")
    s.add_argument("--out", required=True)
    s.add_argument("--manifest-out", default=None)
    s.add_argument("--pin-sha256", default=None)
    s.add_argument("--iterations", type=int, default=DEFAULT_ITERATIONS)
    s.set_defaults(handler=cmd_seal)

    r = sub.add_parser("restore-drill", help="从加密容器恢复到临时目录、校验成员并比对指纹")
    r.add_argument("--sealed", required=True)
    r.add_argument("--password-file", default=None)
    r.add_argument("--sidecar", default=None)
    r.add_argument("--pin-sha256", default=None)
    r.add_argument("--alias", default="mangjuan")
    r.add_argument("--drill-out", default=None)
    r.set_defaults(handler=cmd_restore_drill)

    args = ap.parse_args(argv)
    repo = ROOT
    return args.handler(args, repo)


if __name__ == "__main__":
    raise SystemExit(main())