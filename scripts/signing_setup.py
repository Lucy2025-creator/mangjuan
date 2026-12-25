#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
signing_setup.py — 漫卷正式发布签名 keystore 生成 / 配置模板 / 指纹核对工具。

边界（与 build.gradle、RELEASE_SIGNING.md 保持一致）
------------------------------------------------------
  * 不读取、不覆盖、不重签既有 ``debug.keystore``（当前 pinned 基线证书）；
  * 生产口令不写进仓库：默认从环境变量读取，缺失时生成强随机口令并写入 keystore
    同目录的侧car 文件（本地保存，不随仓库发布）；
  * 环境变量名与 ``mobile/pyapp/app/build.gradle`` 的 ``signingConfigs.release``
    严格一致：
      - ``MANGJUAN_KEYSTORE_PATH``
      - ``MANGJUAN_STORE_PASSWORD``
      - ``MANGJUAN_KEY_ALIAS``
      - ``MANGJUAN_KEY_PASSWORD``

子命令
------
  ``generate``     用 JDK 自带 keytool 生成 PKCS12 正式 keystore；``--dry-run``
                  只打印计划命令与解析结果，不落盘、不调用 keytool。
  ``env-template`` 输出环境变量配置模板（不含真实口令），可 ``--template-out`` 落盘。
  ``fingerprint``  读取指定 keystore 并打印 SHA-256 / SHA-1 / MD5（归一化小写十六进制）。

用法示例
--------
  # 干跑（不生成任何文件）
  python scripts/signing_setup.py generate --dry-run

  # 生成正式 keystore（口令取环境变量；缺失则随机生成并写入侧car 文件）
  python scripts/signing_setup.py generate \
      --keystore mobile/tools/release/mangjuan-release.keystore \
      --alias mangjuan

  # 输出 env 模板
  python scripts/signing_setup.py env-template --template-out scripts/release.env.template

  # 核对指纹（用于发布前 pin 对比）
  python scripts/signing_setup.py fingerprint --keystore mobile/tools/release/mangjuan-release.keystore
"""

import argparse
import os
import re
import secrets
import subprocess
import sys
from pathlib import Path

# 与 build.gradle signingConfigs.release 严格对齐
ENV_KEYSTORE_PATH = "MANGJUAN_KEYSTORE_PATH"
ENV_STORE_PASSWORD = "MANGJUAN_STORE_PASSWORD"
ENV_KEY_ALIAS = "MANGJUAN_KEY_ALIAS"
ENV_KEY_PASSWORD = "MANGJUAN_KEY_PASSWORD"

DEFAULT_DN = ("CN=Mangjuan Production, OU=Release, O=Mangjuan, "
              "L=Local, ST=Local, C=CN")
DEFAULT_VALIDITY_DAYS = 10950  # 30 年（≥25 年下限）
DEFAULT_KEY_ALG = "RSA"
DEFAULT_KEY_SIZE = 2048

DEBUG_KEYSTORE_NAME = "debug.keystore"

# prod 渠道环境变量：非空时构建独立 prod 渠道（applicationIdSuffix .prod，独立产物名），
# 与 alpha 旧包既不同包名也不被同证书覆盖升级；变量名与 build.gradle / PS1 脚本对齐。
ENV_PROD_CHANNEL = "MANGJUAN_PROD_CHANNEL"


# ---------------------------------------------------------------------------
# 纯函数（便于单测）
# ---------------------------------------------------------------------------

def resolve_passwords(store_pw: str | None, key_pw: str | None,
                      env: dict | None = None) -> tuple[str, str, bool]:
    """解析库口令 / 密钥口令。

    优先级：显式参数 > 环境变量 > 随机生成（store/key 同口令）。
    返回 ``(store_pw, key_pw, generated)``；``generated=True`` 表示口令为本脚本生成。
    """
    env = env or os.environ
    store = store_pw or env.get(ENV_STORE_PASSWORD)
    key = key_pw or env.get(ENV_KEY_PASSWORD)
    generated = False
    if not store:
        store = secrets.token_urlsafe(24)
        generated = True
    if not key:
        key = store
    return store, key, generated


def build_keytool_args(keystore: Path, store_pw: str, alias: str, key_pw: str,
                       dn: str, validity_days: int, key_alg: str, key_size: int,
                       keytool: Path) -> list[str]:
    """构造 keytool 生成命令（不含口令回显风险：口令经 -storepass/-keypass 传入）。"""
    return [
        str(keytool), "-genkeypair",
        "-v",
        "-keystore", str(keystore),
        "-storepass", store_pw,
        "-keypass", key_pw,
        "-alias", alias,
        "-dname", dn,
        "-validity", str(validity_days),
        "-keyalg", key_alg,
        "-keysize", str(key_size),
        "-storetype", "PKCS12",
    ]


def env_template_lines(keystore_path: str, alias: str) -> list[str]:
    """生成环境变量模板行（口令留空，不写真实值）。"""
    return [
        "# 漫卷正式发布签名环境变量（由 scripts/signing_setup.py env-template 生成）",
        "# 不要把填好口令的本文件提交到公开仓库；CI 经 secrets / 环境变量注入。",
        f"export {ENV_KEYSTORE_PATH}=\"{keystore_path}\"",
        f"export {ENV_STORE_PASSWORD}=\"\"",
        f"export {ENV_KEY_ALIAS}=\"{alias}\"",
        f"export {ENV_KEY_PASSWORD}=\"\"",
    ]


_FP_RE = {
    "sha256": re.compile(r"SHA256:\s*([0-9A-Fa-f:]+)"),
    "sha1": re.compile(r"SHA1:\s*([0-9A-Fa-f:]+)"),
    "md5": re.compile(r"MD5:\s*([0-9A-Fa-f:]+)"),
}


def parse_fingerprints(keytool_output: str) -> dict:
    """从 keytool -list -v 输出提取归一化指纹（小写十六进制，去冒号）。"""
    out = {}
    for key, rx in _FP_RE.items():
        m = rx.search(keytool_output)
        out[key] = m.group(1).replace(":", "").lower() if m else None
    return out


def locate_keytool(repo: Path) -> Path | None:
    """定位仓库内 JDK17 的 keytool；找不到返回 None。"""
    for cand in (repo / "mobile" / "tools" / "jdk17" / "jdk-17.0.13+11",
                 repo / "mobile" / "tools" / "jdk"):
        kt = cand / "bin" / "keytool.exe"
        if kt.exists():
            return kt
    return None


def harden_secret_file(path: Path) -> dict:
    """限制密钥/口令文件访问权限，返回权限元数据（不含口令）。

    - Windows：icacls 仅保留当前用户与 Administrators 完全控制，移除
      Authenticated Users / Users 的继承授权；
    - 其他平台：POSIX chmod 0o600。
    """
    meta: dict = {"path": str(path), "platform": sys.platform}
    try:
        if os.name == "nt":
            import getpass
            import subprocess as _sp
            icacls = r"C:\Windows\System32\icacls.exe"
            if not Path(icacls).exists():
                icacls = "icacls"
            user = getpass.getuser()
            # 先关闭继承、移除普通用户组授权，再显式授予当前用户
            _sp.run([icacls, str(path), "/inheritance:r"], check=False,
                    capture_output=True, timeout=30)
            _sp.run([icacls, str(path), "/grant", f"{user}:F"], check=False,
                    capture_output=True, timeout=30)
            acl = _sp.run([icacls, str(path)], check=False, capture_output=True,
                           text=True, timeout=30)
            meta["acl"] = (acl.stdout or "").strip().splitlines()
        else:
            os.chmod(path, 0o600)
            meta["mode"] = oct(path.stat().st_mode & 0o777)
    except OSError as exc:
        meta["acl_error"] = f"{type(exc).__name__}: {exc}"
    return meta


# keytool 区域化标签兜底：强制 JVM 英文输出，避免中文系统下 Owner/Valid from 正则失配
_JVM_EN = ["-J-Duser.language=en", "-J-Duser.country=US"]


def collect_cert_metadata(keystore: Path, store_pw: str | None,
                          keytool: Path, alias: str) -> dict:
    """读取 keystore 非秘密元数据：DN / 指纹 / 有效期 / 别名 / 算法。"""
    proc = subprocess.run(
        [str(keytool), "-list", "-v", *_JVM_EN, "-keystore", str(keystore),
         "-storepass", store_pw or "", "-alias", alias],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        encoding="utf-8", errors="replace", timeout=180)
    if proc.returncode != 0:
        raise SystemExit(f"keytool 读取失败：{proc.stderr.strip()[:300]}")
    text = proc.stdout
    fp = parse_fingerprints(text)
    dn_m = re.search(r"Owner:\s*(.*)", text)
    valid_from = re.search(r"Valid from:\s*(.*?)\s+until:", text)
    valid_to = re.search(r"until:\s*(.*)", text)
    algo = re.search(r"Signature algorithm name:\s*(.*)", text)
    size = re.search(r"(\d+)-bit RSA key", text)
    return {
        "alias": alias,
        "dn": dn_m.group(1).strip() if dn_m else None,
        "valid_from": valid_from.group(1).strip() if valid_from else None,
        "valid_to": valid_to.group(1).strip() if valid_to else None,
        "signature_algorithm": algo.group(1).strip() if algo else None,
        "rsa_key_bits": int(size.group(1)) if size else None,
        "fingerprints": fp,
    }


def backup_keystore(keystore: Path, backup_dir: Path, sidecar: Path | None,
                    harden: bool = True) -> dict:
    """把 keystore 与口令侧car 复制到离线备份目录，返回备份清单（不含口令）。"""
    backup_dir.mkdir(parents=True, exist_ok=True)
    copied: list[dict] = []
    dest = backup_dir / keystore.name
    dest.write_bytes(keystore.read_bytes())
    entry = {"file": dest.name, "size": dest.stat().st_size,
             "sha256": hashlib_sha256(dest)}
    if harden:
        entry["acl"] = harden_secret_file(dest)
    copied.append(entry)
    if sidecar and sidecar.is_file():
        sdest = backup_dir / sidecar.name
        sdest.write_bytes(sidecar.read_bytes())
        sentry = {"file": sdest.name, "size": sdest.stat().st_size,
                  "sha256": hashlib_sha256(sdest)}
        if harden:
            sentry["acl"] = harden_secret_file(sdest)
        copied.append(sentry)
    return {"backup_dir": str(backup_dir), "files": copied}


def hashlib_sha256(path: Path) -> str:
    import hashlib
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ---------------------------------------------------------------------------
# 子命令实现
# ---------------------------------------------------------------------------

def _ensure_not_debug(keystore: Path) -> None:
    if keystore.name.lower() == DEBUG_KEYSTORE_NAME:
        raise SystemExit(
            "拒绝覆盖既有调试证书 debug.keystore：正式 keystore 必须使用独立文件名。")


def cmd_generate(args: argparse.Namespace, repo: Path) -> int:
    keystore = Path(args.keystore)
    if not keystore.is_absolute():
        keystore = (repo / keystore).resolve()
    _ensure_not_debug(keystore)

    if keystore.exists() and not args.force:
        raise SystemExit(
            f"keystore 已存在：{keystore}（如需覆盖加 --force；本脚本不覆盖 debug.keystore）")

    store_pw, key_pw, generated = resolve_passwords(
        args.store_password, args.key_password)
    keytool = locate_keytool(repo)
    if keytool is None:
        raise SystemExit("未找到 JDK keytool.exe（mobile/tools/jdk17/.../bin）")

    alias = args.alias
    cmd = build_keytool_args(keystore, store_pw, alias, key_pw, args.dname,
                             args.validity_days, args.keyalg, args.keysize, keytool)

    print("== 正式 keystore 生成计划 ==")
    print(f"  路径：{keystore}")
    print(f"  别名：{alias}")
    print(f"  DN：{args.dname}")
    print(f"  有效期：{args.validity_days} 天；算法：{args.keyalg} {args.keysize}")
    print(f"  口令来源：{'脚本随机生成' if generated else '环境变量/显式参数'}")
    print("  keytool 命令：" + " ".join(
        c if not c.startswith(store_pw) and not c.startswith(key_pw) else "***"
        for c in cmd))

    if args.dry_run:
        print("[DRY-RUN] 未创建 keystore，未调用 keytool。")
        return 0

    keystore.parent.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          encoding="utf-8", errors="replace", timeout=180)
    if proc.returncode != 0:
        print(proc.stdout)
        print(proc.stderr, file=sys.stderr)
        raise SystemExit(f"keytool 生成失败，退出码 {proc.returncode}")

    sidecar: Path | None = None
    if generated:
        sidecar = keystore.with_suffix(".password.txt")
        sidecar.write_text(
            f"# 本机保存的正式 keystore 口令（不要提交公开仓库/源码包/GitHub）\n"
            f"{ENV_STORE_PASSWORD}={store_pw}\n"
            f"{ENV_KEY_PASSWORD}={key_pw}\n",
            encoding="utf-8")
        harden_secret_file(sidecar)
        print(f"[注意] 随机口令已写入侧car 文件：{sidecar}（离线备份后妥善保管，勿入库）")

    harden_secret_file(keystore)

    print(f"[ OK ] keystore 已生成：{keystore}")
    metadata = collect_cert_metadata(keystore, store_pw, keytool, alias)
    print("== 证书元数据（不含口令）：")
    print(f"  DN：{metadata['dn']}")
    print(f"  有效期：{metadata['valid_from']} -> {metadata['valid_to']}")
    for k, v in metadata["fingerprints"].items():
        print(f"  {k}: {v}")

    if args.metadata_out:
        import json
        meta_path = Path(args.metadata_out)
        if not meta_path.is_absolute():
            meta_path = (repo / meta_path).resolve()
        meta_payload = {
            **metadata,
            "keystore": str(keystore),
            "keystore_size": keystore.stat().st_size,
            "keystore_sha256": hashlib_sha256(keystore),
            "validity_days": args.validity_days,
            "keyalg": args.keyalg,
            "keysize": args.keysize,
            "secret_files": [
                {"file": keystore.name, "acl": "restricted-to-current-user"},
            ],
        }
        if sidecar:
            meta_payload["secret_files"].append(
                {"file": sidecar.name, "acl": "restricted-to-current-user"})
        meta_path.write_text(
            json.dumps(meta_payload, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"[ OK ] 非秘密元数据已写入：{meta_path}")
    return 0


def read_fingerprints(keystore: Path, store_pw: str | None, keytool: Path) -> dict:
    proc = subprocess.run(
        [str(keytool), "-list", "-v", *_JVM_EN, "-keystore", str(keystore),
         "-storepass", store_pw or os.environ.get(ENV_STORE_PASSWORD) or ""],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        encoding="utf-8", errors="replace", timeout=180)
    if proc.returncode != 0:
        raise SystemExit(f"keytool 读取失败：{proc.stderr.strip()[:300]}")
    return parse_fingerprints(proc.stdout)


def cmd_fingerprint(args: argparse.Namespace, repo: Path) -> int:
    keytool = locate_keytool(repo)
    if keytool is None:
        raise SystemExit("未找到 JDK keytool.exe")
    fp = read_fingerprints(Path(args.keystore), args.store_password, keytool)
    for k, v in fp.items():
        print(f"  {k}: {v}")
    return 0


# ---------------------------------------------------------------------------
# 发布前核对（verify / check）
# ---------------------------------------------------------------------------

def classify_signing_mode(env: dict | None = None) -> str:
    """判定构建将使用的签名模式（与 build.gradle release 分支口径一致）。

    返回 ``external-release``（外部正式 keystore，路径非空）或
    ``alpha-debug-fallback``（未注入，回退 pinned debug.keystore）。
    注意：这里只看环境变量是否配置，不判断文件是否存在；文件存在性由
    ``keystore_exists`` 与构建编排脚本前置校验。
    """
    env = env or os.environ
    ks = env.get(ENV_KEYSTORE_PATH)
    if ks and ks.strip():
        return "external-release"
    return "alpha-debug-fallback"


def keystore_exists(keystore: Path) -> bool:
    """keystore 文件是否在位（存在且为普通文件）。"""
    return keystore.is_file()


def check_signing_env(env: dict) -> list[dict]:
    """核对签名环境变量配置，返回逐项检查结果（不接触真实 keystore）。"""
    checks: list[dict] = []
    ks = env.get(ENV_KEYSTORE_PATH)
    if ks:
        checks.append({"item": ENV_KEYSTORE_PATH, "status": "PASS",
                       "detail": "已配置外部 keystore 路径"})
    else:
        checks.append({"item": ENV_KEYSTORE_PATH, "status": "WARN",
                       "detail": "未配置外部 keystore；构建链将回退调试证书 "
                                 "（alpha 周期允许，正式发布必须配置）"})
    for var, label in ((ENV_STORE_PASSWORD, "库口令"),
                       (ENV_KEY_PASSWORD, "密钥口令")):
        if env.get(var):
            checks.append({"item": var, "status": "PASS", "detail": f"{label}已注入"})
        else:
            checks.append({"item": var, "status": "FAIL" if ks else "WARN",
                           "detail": f"{label}未注入"})
    alias = env.get(ENV_KEY_ALIAS)
    checks.append({"item": ENV_KEY_ALIAS, "status": "PASS" if alias else "WARN",
                   "detail": f"别名：{alias or '缺省 mangjuan'}"})
    return checks


def verify_keystore(keystore: Path, store_pw: str | None, keytool: Path,
                     pin_sha256: str | None = None) -> dict:
    """读取 keystore 指纹并与 pin 指纹比对。

    返回 ``{fingerprints, pin_match}``；``pin_match`` 为 None 表示未提供 pin。
    """
    fp = read_fingerprints(keystore, store_pw, keytool)
    pin_match = None
    if pin_sha256:
        pin_match = fp["sha256"] == pin_sha256.lower()
    return {"fingerprints": fp, "pin_match": pin_match}


def cmd_verify(args: argparse.Namespace, repo: Path) -> int:
    env = os.environ
    mode = classify_signing_mode(env)
    print(f"== 签名模式: {mode}" + (
        "（外部正式 keystore，env 注入）" if mode == "external-release"
        else "（回退 pinned debug.keystore，非生产签名）"))
    checks = check_signing_env(env)
    keytool = locate_keytool(repo)

    ks_path = args.keystore or env.get(ENV_KEYSTORE_PATH)
    if ks_path:
        ks = Path(ks_path)
        if not ks.is_absolute():
            ks = (repo / ks).resolve()
        if not ks.exists():
            checks.append({"item": "keystore", "status": "FAIL",
                           "detail": f"文件不存在：{ks}"})
        elif keytool is None:
            checks.append({"item": "keystore", "status": "FAIL",
                           "detail": "未找到 JDK keytool.exe"})
        else:
            store_pw = args.store_password or env.get(ENV_STORE_PASSWORD)
            try:
                result = verify_keystore(ks, store_pw, keytool, args.pin_sha256)
                fp = result["fingerprints"]
                checks.append({"item": "keystore", "status": "PASS",
                               "detail": f"SHA-256 {fp['sha256']}"})
                if result["pin_match"] is not None:
                    checks.append({"item": "pin",
                                   "status": "PASS" if result["pin_match"] else "FAIL",
                                   "detail": "指纹与 pin 一致" if result["pin_match"]
                                             else "指纹与 pin 不一致"})
            except SystemExit as exc:
                checks.append({"item": "keystore", "status": "FAIL",
                               "detail": str(exc)})
    # 未配置外部 keystore 时，仅核对环境变量（回退调试证书属 alpha 状态）

    failed = [c for c in checks if c["status"] == "FAIL"]
    warned = [c for c in checks if c["status"] == "WARN"]
    for c in checks:
        print(f"  [{c['status']}] {c['item']}: {c['detail']}")
    if failed:
        print(f"核对失败：{len(failed)} 项 FAIL。")
        return 1
    if warned and args.strict:
        print(f"严格模式：{len(warned)} 项 WARN 判失败。")
        return 1
    print("核对通过。")
    return 0


def _resolve_keystore(args: argparse.Namespace, repo: Path) -> Path:
    ks = Path(args.keystore or os.environ.get(ENV_KEYSTORE_PATH) or "")
    if not str(ks):
        raise SystemExit("未提供 --keystore，且环境变量未配置外部 keystore 路径")
    if not ks.is_absolute():
        ks = (repo / ks).resolve()
    if not ks.is_file():
        raise SystemExit(f"keystore 文件不存在：{ks}")
    return ks


def cmd_backup(args: argparse.Namespace, repo: Path) -> int:
    import json
    keystore = _resolve_keystore(args, repo)
    sidecar = keystore.with_suffix(".password.txt")
    if not sidecar.is_file():
        sidecar = None
    backup_dir = Path(args.backup_dir)
    if not backup_dir.is_absolute():
        backup_dir = (repo / backup_dir).resolve()
    manifest = backup_keystore(keystore, backup_dir, sidecar)
    manifest["keystore"] = str(keystore)
    print(f"[ OK ] 离线备份完成：{backup_dir}")
    for f in manifest["files"]:
        print(f"  {f['file']}  size={f['size']}  sha256={f['sha256']}")
    if args.manifest_out:
        mp = Path(args.manifest_out)
        if not mp.is_absolute():
            mp = (repo / mp).resolve()
        mp.write_text(json.dumps(manifest, ensure_ascii=False, indent=2),
                      encoding="utf-8")
        print(f"[ OK ] 备份清单（不含口令）：{mp}")
    return 0


def cmd_restore_drill(args: argparse.Namespace, repo: Path) -> int:
    """从备份目录恢复到临时目录，读指纹并与 pin 比对；不落回原位置。"""
    import json
    import tempfile
    backup_dir = Path(args.backup_dir)
    if not backup_dir.is_absolute():
        backup_dir = (repo / backup_dir).resolve()
    if not backup_dir.is_dir():
        raise SystemExit(f"备份目录不存在：{backup_dir}")
    keytool = locate_keytool(repo)
    if keytool is None:
        raise SystemExit("未找到 JDK keytool.exe")

    ks_files = [p for p in backup_dir.iterdir() if p.suffix.lower() == ".keystore"]
    if not ks_files:
        raise SystemExit(f"备份目录未找到 keystore：{backup_dir}")
    src = ks_files[0]
    sidecar = src.with_suffix(".password.txt")
    store_pw = args.store_password
    if not store_pw and sidecar.is_file():
        for line in sidecar.read_text(encoding="utf-8").splitlines():
            if line.startswith(f"{ENV_STORE_PASSWORD}="):
                store_pw = line.split("=", 1)[1].strip()
                break

    drill: dict = {"backup_dir": str(backup_dir), "restored_from": src.name}
    with tempfile.TemporaryDirectory(prefix="mj-restore-drill-") as tmp:
        restored = Path(tmp) / src.name
        restored.write_bytes(src.read_bytes())
        meta = collect_cert_metadata(restored, store_pw, keytool, args.alias)
        drill["metadata"] = meta
        sha = meta["fingerprints"]["sha256"]
        drill["fingerprint_sha256"] = sha
        if args.pin_sha256:
            drill["pin_match"] = sha == args.pin_sha256.lower()
            if not drill["pin_match"]:
                drill["error"] = "恢复后指纹与 pin 不一致"
        drill["ok"] = not drill.get("error")
    print(f"== 恢复演练：从 {src.name} 恢复到临时目录并读取指纹")
    print(f"  DN：{meta['dn']}")
    print(f"  SHA-256：{sha}")
    if "pin_match" in drill:
        print(f"  pin 比对：{'一致' if drill['pin_match'] else '不一致'}")
    if args.drill_out:
        dp = Path(args.drill_out)
        if not dp.is_absolute():
            dp = (repo / dp).resolve()
        dp.write_text(json.dumps(drill, ensure_ascii=False, indent=2),
                      encoding="utf-8")
        print(f"[ OK ] 演练结果（不含口令）：{dp}")
    return 0 if drill["ok"] else 1


def cmd_env_template(args: argparse.Namespace, repo: Path) -> int:
    keystore = args.keystore or "mobile/tools/release/mangjuan-release.keystore"
    lines = env_template_lines(keystore, args.alias)
    rendered = "\n".join(lines) + "\n"
    if args.template_out:
        out = Path(args.template_out)
        if not out.is_absolute():
            out = (repo / out).resolve()
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(rendered, encoding="utf-8")
        print(f"[ OK ] 模板已写入：{out}")
    else:
        print(rendered, end="")
    return 0


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == "check":
        argv[0] = "verify"
    ap = argparse.ArgumentParser(description="正式发布签名 keystore 工具")
    sub = ap.add_subparsers(dest="command", required=True)

    g = sub.add_parser("generate", help="生成正式 keystore")
    g.add_argument("--keystore", default="mobile/tools/release/mangjuan-release.keystore")
    g.add_argument("--alias", default="mangjuan")
    g.add_argument("--store-password", default=None)
    g.add_argument("--key-password", default=None)
    g.add_argument("--dname", default=DEFAULT_DN)
    g.add_argument("--validity-days", type=int, default=DEFAULT_VALIDITY_DAYS)
    g.add_argument("--keyalg", default=DEFAULT_KEY_ALG)
    g.add_argument("--keysize", type=int, default=DEFAULT_KEY_SIZE)
    g.add_argument("--force", action="store_true")
    g.add_argument("--dry-run", action="store_true")
    g.add_argument("--metadata-out", default=None,
                   help="可选：把非秘密证书元数据（DN/指纹/有效期/算法）写入 JSON")
    g.set_defaults(handler=cmd_generate)

    b = sub.add_parser("backup", help="离线备份 keystore 与口令侧car（不含口令打印）")
    b.add_argument("--keystore", default=None)
    b.add_argument("--backup-dir", required=True)
    b.add_argument("--manifest-out", default=None)
    b.set_defaults(handler=cmd_backup)

    r = sub.add_parser("restore-drill", help="从备份恢复到临时目录并核对指纹")
    r.add_argument("--backup-dir", required=True)
    r.add_argument("--keystore", default=None)
    r.add_argument("--alias", default="mangjuan")
    r.add_argument("--store-password", default=None)
    r.add_argument("--pin-sha256", default=None)
    r.add_argument("--drill-out", default=None)
    r.set_defaults(handler=cmd_restore_drill)

    e = sub.add_parser("env-template", help="输出 env 配置模板（不含口令）")
    e.add_argument("--keystore", default=None)
    e.add_argument("--alias", default="mangjuan")
    e.add_argument("--template-out", default=None)
    e.set_defaults(handler=cmd_env_template)

    f = sub.add_parser("fingerprint", help="读取 keystore 指纹")
    f.add_argument("--keystore", required=True)
    f.add_argument("--store-password", default=None)
    f.set_defaults(handler=cmd_fingerprint)

    v = sub.add_parser("verify", help="核对签名环境变量 / keystore / 指纹 pin")
    v.add_argument("--keystore", default=None)
    v.add_argument("--store-password", default=None)
    v.add_argument("--pin-sha256", default=None,
                   help="发布 pin 的证书 SHA-256（小写十六进制）")
    v.add_argument("--strict", action="store_true",
                   help="WARN 也判失败")
    v.set_defaults(handler=cmd_verify)
    # `check` 为 verify 的别名（见 main 中的 argv 映射）

    args = ap.parse_args(argv)
    repo = Path(__file__).resolve().parent.parent
    return args.handler(args, repo)


if __name__ == "__main__":
    sys.exit(main())
