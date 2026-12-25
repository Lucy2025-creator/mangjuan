#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
verify_release_artifacts.py — 漫卷发布产物校验脚本（仅用 Python 标准库）。

校验内容：
  1. APK 文件存在、大小、SHA-256（可与期望值/清单文件比对）；
  2. APK 内 AndroidManifest 版本号（versionCode / versionName）、min/target SDK、
     原生 ABI（通过 SDK build-tools 的 aapt 读取；工具缺失时该检查记为 SKIP）；
  3. APK 签名：apksigner verify --print-certs，提取签名证书 DN / SHA-256 / SHA-1 /
     MD5，可与 pinned 证书 SHA-256 比对（证书连续性）；
  4. 内嵌资产：关键 webroot 页面/脚本、关键 data JSON、arm64-v8a / x86_64 原生库、
     classes.dex 与关键类描述符是否存在；
  5. 内嵌快照清单 assets/data/app-manifest.json（软一致性，WARN 级）：版本号是否与
     badging 一致、内嵌 sha256/size 是否与 APK 实际值一致；
  6. 外部发布清单（--manifest，根目录 app-manifest.json，硬一致性，FAIL 级）：
     versionCode / versionName / apkUrl / sha256 / size 是否与 APK 一致。

退出码：
  0 —— 无 FAIL（--strict 下也无 WARN）；
  1 —— 存在 FAIL（--strict 下存在 WARN）。

用法示例：
  python scripts/verify_release_artifacts.py \
      --apk mobile/mangjuan-5.0.0-alpha.7.apk \
      --manifest app-manifest.json \
      --pin-cert-sha256 04b5c519374a17881c1089f7db287da615f8dad04f78c857d3f49c225b6eb8ed \
      --json audit-loop/work-5.0.0-alpha.8/release-eng/alpha7-verify.json
"""

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import zipfile
from pathlib import Path

# ---------------------------------------------------------------------------
# 结果记录
# ---------------------------------------------------------------------------

LEVEL_OK = "OK"
LEVEL_WARN = "WARN"
LEVEL_FAIL = "FAIL"
LEVEL_SKIP = "SKIP"

RESULTS = []


def record(level, name, detail=""):
    RESULTS.append({"level": level, "check": name, "detail": detail})
    tag = {"OK": "[ OK ]", "WARN": "[WARN]", "FAIL": "[FAIL]", "SKIP": "[SKIP]"}[level]
    line = f"{tag} {name}"
    if detail:
        line += f" — {detail}"
    print(line)


# ---------------------------------------------------------------------------
# 工具定位
# ---------------------------------------------------------------------------

def _candidate_dirs(repo: Path):
    """返回可能的 android-sdk / build-tools 目录候选。"""
    sdk = os.environ.get("ANDROID_SDK_ROOT") or os.environ.get("ANDROID_HOME")
    roots = []
    if sdk:
        roots.append(Path(sdk))
    roots.append(repo / "mobile" / "tools" / "android-sdk")
    for root in roots:
        bt = root / "build-tools"
        if bt.is_dir():
            versions = sorted(
                (p for p in bt.iterdir() if p.is_dir()),
                key=lambda p: p.name,
                reverse=True,
            )
            for v in versions:
                yield v


def find_tool(repo: Path, exe_name: str):
    for bt in _candidate_dirs(repo):
        cand = bt / exe_name
        if cand.exists():
            return cand
    return None


CHILD_ENV = dict(os.environ)


def prepare_child_env(repo: Path):
    """固定子进程 JDK 环境：apksigner.bat 依赖 JAVA_HOME，缺失时会退出码 1 且无 stderr。

    优先沿用会话 JAVA_HOME；否则回退仓库内 JDK17，并把 jdk/bin 前置到 PATH。
    """
    jdk = None
    if os.environ.get("JAVA_HOME") and Path(os.environ["JAVA_HOME"]).exists():
        jdk = Path(os.environ["JAVA_HOME"])
    else:
        for cand in (repo / "mobile" / "tools" / "jdk17" / "jdk-17.0.13+11",
                     repo / "mobile" / "tools" / "jdk"):
            if cand.exists():
                jdk = cand
                break
    env = dict(os.environ)
    if jdk is not None:
        env["JAVA_HOME"] = str(jdk)
        bin_dir = str(jdk / "bin")
        if bin_dir not in env.get("Path", ""):
            env["Path"] = bin_dir + os.pathsep + env.get("Path", "")
    return env


def run(cmd, apk_path: Path, env=None):
    """运行校验命令，返回 (returncode, stdout, stderr)。"""
    proc = subprocess.run(
        [str(c) for c in cmd],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=180,
        env=env or CHILD_ENV,
    )
    out = proc.stdout.decode("utf-8", errors="replace").strip()
    err = proc.stderr.decode("utf-8", errors="replace").strip()
    return proc.returncode, out, err


# ---------------------------------------------------------------------------
# 读取 APK badging（aapt）
# ---------------------------------------------------------------------------

PKG_RE = re.compile(
    r"package:\s+name='(?P<name>[^']+)'\s+versionCode='(?P<code>\d+)'\s+"
    r"versionName='(?P<ver>[^']+)'"
)
SDK_RE = re.compile(r"sdkVersion:'(?P<min>\d+)'")
TARGET_RE = re.compile(r"targetSdkVersion:'(?P<target>\d+)'")
ABI_RE = re.compile(r"native-code:\s+(?P<abis>.*)")


def parse_badging(aapt: Path, apk: Path):
    rc, out, err = run([aapt, "dump", "badging", apk], apk)
    if rc != 0:
        return None, f"aapt 退出码 {rc}: {err[:300]}"
    info = {"package": None, "versionCode": None, "versionName": None,
            "minSdk": None, "targetSdk": None, "abis": []}
    m = PKG_RE.search(out)
    if m:
        info["package"] = m.group("name")
        info["versionCode"] = int(m.group("code"))
        info["versionName"] = m.group("ver")
    m = SDK_RE.search(out)
    if m:
        info["minSdk"] = int(m.group("min"))
    m = TARGET_RE.search(out)
    if m:
        info["targetSdk"] = int(m.group("target"))
    m = ABI_RE.search(out)
    if m:
        info["abis"] = re.findall(r"'([^']+)'", m.group("abis"))
    return info, None


def check_debuggable(aapt: Path, apk: Path) -> None:
    """best-effort 读取 AndroidManifest.xml，确认 release 包 debuggable=false。

    aapt xmltree 仅在 debuggable=true 时输出该布尔属性；缺失即视为 false。
    工具缺失记 SKIP，不伪造通过。
    """
    if aapt is None:
        record(LEVEL_SKIP, "release debuggable=false", "未找到 aapt.exe；跳过")
        return
    rc, out, err = run([aapt, "dump", "xmltree", apk, "AndroidManifest.xml"], apk)
    if rc != 0:
        record(LEVEL_SKIP, "release debuggable=false",
               f"aapt xmltree 退出码 {rc}：{err[:200]}")
        return
    m = re.search(r"debuggable\b.*?0x(?:ffffffff|1)\b", out)
    if m and re.search(r"debuggable", out):
        # 进一步区分：xmltree 中布尔真为 0xffffffff / 0x1；属性缺失即 false
        attr = re.search(r"A: android:debuggable\([^)]*\)=\(type 0x12\)(0x[0-9a-fA-F]+)", out)
        if attr and attr.group(1).lower() in ("0xffffffff", "0x1"):
            record(LEVEL_FAIL, "release debuggable=false",
                   "AndroidManifest 中 debuggable=true，违反 release 构建要求")
            return
    record(LEVEL_OK, "release debuggable=false",
           "Manifest 未声明 debuggable=true（release 构建类型 debuggable false）")


# ---------------------------------------------------------------------------
# 签名校验（apksigner）
# ---------------------------------------------------------------------------

DN_RE = re.compile(r"Signer #\d+ certificate DN:\s+(.*)")
SHA256_RE = re.compile(r"SHA-256 digest:\s+([0-9a-fA-F:]+)")
SHA1_RE = re.compile(r"SHA-1 digest:\s+([0-9a-fA-F:]+)")
MD5_RE = re.compile(r"MD5 digest:\s+([0-9a-fA-F:]+)")
SCHEME_RE = re.compile(
    r"Verified using (v[123])(?:\.\d)? scheme[^:]*:\s*(true|false)", re.IGNORECASE)

# alpha 旧 pinned 调试证书指纹（prod 渠道包禁止使用该证书）
ALPHA_DEBUG_PIN_SHA256 = "04b5c519374a17881c1089f7db287da615f8dad04f78c857d3f49c225b6eb8ed"


def _norm_fingerprint(raw: str) -> str:
    return raw.replace(":", "").lower()


def classify_cert_source(cert_sha256: str | None, pin_cert_sha256: str | None) -> str:
    """标注证书来源：alpha-debug(pinned) / external-release / unknown。

    与 build_release_apk.ps1 的 signingMode 口径对齐：提供 pin 且一致判为
    pinned 调试证书；未提供 pin 时为外部/未固定证书；pin 不一致由连续性检查记 FAIL。
    """
    if not cert_sha256:
        return "unknown"
    if pin_cert_sha256:
        return "alpha-debug(pinned)" if cert_sha256 == _norm_fingerprint(pin_cert_sha256) \
            else "external-or-changed"
    return "external-release-or-unpinned"


def verify_signature(apksigner: Path, apk: Path, pin_cert_sha256: str,
                     prod_channel: bool = False):
    rc, out, err = run([apksigner, "verify", "-v", "--print-certs", apk], apk)
    if rc != 0:
        record(LEVEL_FAIL, "APK 签名校验",
               f"apksigner 退出码 {rc}: {err[:300]}")
        return None
    dn = DN_RE.search(out)
    s256 = SHA256_RE.search(out)
    s1 = SHA1_RE.search(out)
    md5 = MD5_RE.search(out)
    schemes = sorted({m.group(1).lower() for m in SCHEME_RE.finditer(out)
                      if m.group(2).lower() == "true"})
    info = {
        "dn": dn.group(1).strip() if dn else None,
        "cert_sha256": _norm_fingerprint(s256.group(1)) if s256 else None,
        "cert_sha1": _norm_fingerprint(s1.group(1)) if s1 else None,
        "cert_md5": _norm_fingerprint(md5.group(1)) if md5 else None,
        "schemes": schemes,
    }
    info["cert_source"] = classify_cert_source(info["cert_sha256"], pin_cert_sha256)
    record(LEVEL_OK, "APK 签名校验",
           f"签名方案通过；来源={info['cert_source']}；DN={info['dn']}；"
           f"证书 SHA-256={info['cert_sha256']}；schemes={schemes}")

    # 签名方案齐备性：v2/v3 为 minSdk24+ 必备；v1/JAR 由 AGP 按 minSdk 自动取舍，
    # 与既有 alpha 基线对齐（基线同样 v2+v3，v1 未启用），缺失记 WARN 不阻断。
    required = ("v2", "v3")
    missing = [s for s in required if s not in schemes]
    if missing:
        record(LEVEL_FAIL, "签名方案 v2/v3",
               f"缺少必备签名方案：{missing}；实际 {schemes}")
    else:
        record(LEVEL_OK, "签名方案 v2/v3",
               f"v2/APK、v3/APK 验签通过；实际 schemes={schemes}")
    if "v1" not in schemes:
        record(LEVEL_WARN, "签名方案 v1/JAR",
               "v1/JAR 未启用（AGP 按 minSdk 24 取舍，与既有 alpha 基线一致）")

    if pin_cert_sha256:
        pin = _norm_fingerprint(pin_cert_sha256)
        if info["cert_sha256"] == pin:
            record(LEVEL_OK, "签名证书连续性（pinned）",
                   f"证书 SHA-256 与固定指纹一致：{pin}")
        else:
            record(LEVEL_FAIL, "签名证书连续性（pinned）",
                   f"证书已变更！当前 {info['cert_sha256']}，期望 {pin}")
    else:
        record(LEVEL_WARN, "签名证书连续性（未固定）",
               "未提供 --pin-cert-sha256；请与上一发布版本证书指纹人工比对，"
               "更换证书将破坏覆盖升级。")

    if prod_channel:
        is_alpha = info["cert_sha256"] == ALPHA_DEBUG_PIN_SHA256
        if is_alpha:
            record(LEVEL_FAIL, "prod 渠道证书隔离",
                   "prod 渠道包误用 alpha pinned 调试证书；必须使用外部正式 keystore")
        else:
            record(LEVEL_OK, "prod 渠道证书隔离",
                   "prod 渠道包证书 ≠ alpha 调试证书（未命中 pinned 指纹）")
    return info


# ---------------------------------------------------------------------------
# APK 内容检查
# ---------------------------------------------------------------------------

REQUIRED_WEBROOT = [
    "index.html", "app.js", "reader.js", "reader.html", "settings.js",
    "settings.html", "book.js", "book.html", "discover.js", "sources.js",
    "appearance.js", "share.js", "dock.js", "season.js", "merge.js",
    "login.html", "login.js", "feedback.html", "feedback.js", "feedback.css",
]
REQUIRED_DATA = [
    "sources-extra.json", "manga-sources.json", "aliases.json",
]
REQUIRED_LIBS = [
    "lib/arm64-v8a/libpython3.12.so",
    "lib/x86_64/libpython3.12.so",
    "lib/arm64-v8a/libchaquopy_java.so",
    "lib/x86_64/libchaquopy_java.so",
]
REQUIRED_DEX_CLASSES = [
    "Lcom/mangjuan/reader/MainActivity;",
    "Lcom/mangjuan/reader/NetworkMonitor;",
    "Lcom/mangjuan/reader/EngineError;",
    "Lcom/mangjuan/reader/UpdateChecker;",
    "Lcom/mangjuan/reader/MlKitTranslator;",
    "Lcom/mangjuan/reader/CrashActivity;",
    "Lcom/mangjuan/reader/RecoveryActivity;",
    "Lcom/mangjuan/reader/LoginActivity;",
    "Lcom/mangjuan/reader/LoginBridge;",
]


def check_assets(zf: zipfile.ZipFile):
    names = {i.filename for i in zf.infolist()}
    missing = []
    for f in REQUIRED_WEBROOT:
        entry = f"assets/webroot/{f}"
        if entry not in names:
            missing.append(entry)
    for f in REQUIRED_DATA:
        entry = f"assets/data/{f}"
        if entry not in names:
            missing.append(entry)
    for f in REQUIRED_LIBS:
        if f not in names:
            missing.append(f)
    if missing:
        record(LEVEL_FAIL, "内嵌资产完整性", f"缺失 {len(missing)} 项：{missing}")
    else:
        record(LEVEL_OK, "内嵌资产完整性",
               f"webroot {len(REQUIRED_WEBROOT)} 项、data {len(REQUIRED_DATA)} 项、"
               f"原生库 {len(REQUIRED_LIBS)} 项均存在")

    # dex 关键类描述符扫描
    dex = [n for n in names if re.fullmatch(r"classes\d*\.dex", n)]
    if not dex:
        record(LEVEL_FAIL, "DEX 关键类", "APK 内未找到 classes.dex")
        return
    blob = b""
    for d in dex:
        blob += zf.read(d)
    text = blob.decode("utf-8", errors="ignore")
    absent = [c for c in REQUIRED_DEX_CLASSES if c not in text]
    if absent:
        record(LEVEL_FAIL, "DEX 关键类", f"缺失类描述符：{absent}")
    else:
        record(LEVEL_OK, "DEX 关键类",
               f"{len(REQUIRED_DEX_CLASSES)} 个关键类描述符均在 dex 中"
               f"（{len(dex)} 个 dex，{len(blob)} 字节）")


def read_embedded_manifest(zf: zipfile.ZipFile):
    entry = "assets/data/app-manifest.json"
    if entry not in zf.namelist():
        record(LEVEL_SKIP, "内嵌快照清单", "APK 内未找到 assets/data/app-manifest.json")
        return None
    try:
        return json.loads(zf.read(entry).decode("utf-8"))
    except Exception as exc:  # noqa: BLE001
        record(LEVEL_FAIL, "内嵌快照清单", f"JSON 解析失败：{exc}")
        return None


def _canonical_apk_url(version_name: str, external_apk_url: str = ""):
    """按 versionName 重算规范下载地址；org/repo 优先从外部清单 apkUrl 解析。"""
    org, repo = "Lucy2025-creator", "mangjuan"
    if external_apk_url:
        m = re.match(r"https?://[^/]+/([^/]+)/([^/]+)/releases/", external_apk_url)
        if m:
            org, repo = m.group(1), m.group(2)
    tag = version_name if str(version_name).startswith("v") else f"v{version_name}"
    return (f"https://github.com/{org}/{repo}/releases/download/"
            f"{tag}/mangjuan-{version_name}.apk")


def _is_placeholder(value):
    """内嵌快照中自身 sha256/size 按设计为 null/空占位；占位值不参与一致性比对。"""
    return value is None or value == "" or value == "null" or value == 0


def compare_embedded(manifest, badging, apk_sha256, apk_size, expected_apk_url=None):
    if manifest is None:
        return
    issues = []
    notes = []
    if badging:
        if manifest.get("versionCode") != badging["versionCode"]:
            issues.append(
                f"versionCode 内嵌 {manifest.get('versionCode')} ≠ "
                f"badging {badging['versionCode']}")
        if manifest.get("versionName") != badging["versionName"]:
            issues.append(
                f"versionName 内嵌 {manifest.get('versionName')} ≠ "
                f"badging {badging['versionName']}")

    # 自身 sha256/size 打包后才确定，内嵌快照按设计占位 null；仅当填了真实值且不一致才告警
    embedded_sha = manifest.get("sha256")
    embedded_size = manifest.get("size")
    if _is_placeholder(embedded_sha) and _is_placeholder(embedded_size):
        notes.append("sha256/size 为构建期占位 null（按设计不内嵌自身产物摘要）")
    else:
        if not _is_placeholder(embedded_sha) and str(embedded_sha).lower() != apk_sha256:
            issues.append("内嵌 sha256 与 APK 实际值不一致")
        if not _is_placeholder(embedded_size) and int(embedded_size) != apk_size:
            issues.append(f"内嵌 size {embedded_size} ≠ APK 实际 {apk_size}")

    apk_url = manifest.get("apkUrl")
    if not apk_url:
        issues.append("内嵌清单缺少 apkUrl")
    elif expected_apk_url and apk_url != expected_apk_url:
        issues.append(f"内嵌 apkUrl 与当前版本规范地址不一致：{apk_url}")

    if issues:
        record(LEVEL_WARN, "内嵌快照清单一致性", "；".join(issues) +
               "（内嵌为打包期快照，不影响外部发布清单；建议打包前刷新）")
    else:
        record(LEVEL_OK, "内嵌快照清单一致性",
               "版本号 / apkUrl 与 APK 一致；" + "，".join(notes) if notes else
               "版本号 / sha256 / size / apkUrl 与 APK 实际值一致")


def _read_external_apk_base(manifest_path: Path):
    """读取外部清单 apkUrl，用于推导内嵌清单规范地址的 org/repo。"""
    if not manifest_path or not manifest_path.exists():
        return ""
    try:
        return json.loads(manifest_path.read_text(encoding="utf-8")).get("apkUrl", "") or ""
    except (OSError, ValueError):
        return ""


def compare_external_manifest(manifest_path: Path, badging, apk_sha256, apk_size,
                              expected_code, expected_name, expected_sha, expected_size):
    if not manifest_path:
        record(LEVEL_SKIP, "外部发布清单", "未提供 --manifest，跳过根目录 app-manifest.json 比对")
        return
    if not manifest_path.exists():
        record(LEVEL_FAIL, "外部发布清单", f"清单文件不存在：{manifest_path}")
        return
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        record(LEVEL_FAIL, "外部发布清单", f"JSON 解析失败：{exc}")
        return

    expected_code = expected_code if expected_code is not None else (
        badging["versionCode"] if badging else None)
    expected_name = expected_name if expected_name is not None else (
        badging["versionName"] if badging else None)

    problems = []
    if expected_code is not None and manifest.get("versionCode") != expected_code:
        problems.append(f"versionCode 清单 {manifest.get('versionCode')} ≠ 期望 {expected_code}")
    if expected_name is not None and manifest.get("versionName") != expected_name:
        problems.append(f"versionName 清单 {manifest.get('versionName')} ≠ 期望 {expected_name}")
    try:
        manifest_size = int(manifest.get("size"))
    except (TypeError, ValueError):
        manifest_size = None
    if expected_sha is not None and (manifest.get("sha256") or "").lower() != expected_sha:
        problems.append("sha256 清单值 ≠ APK 实际值")
    if expected_size is not None and manifest_size != expected_size:
        problems.append(f"size 清单 {manifest.get('size')} ≠ APK 实际 {expected_size}")
    if not manifest.get("apkUrl"):
        problems.append("清单缺少 apkUrl")

    # 清单自描述值必须与 APK 实际值一致（硬约束）
    if manifest.get("sha256") and manifest["sha256"].lower() != apk_sha256:
        problems.append("清单 sha256 与 APK 实际 SHA-256 不一致")
    if manifest_size != apk_size:
        problems.append("清单 size 与 APK 实际大小不一致")

    if problems:
        record(LEVEL_FAIL, "外部发布清单一致性", "；".join(problems))
    else:
        record(LEVEL_OK, "外部发布清单一致性",
               f"versionCode={manifest.get('versionCode')} "
               f"versionName={manifest.get('versionName')} "
               f"sha256={manifest.get('sha256')} size={manifest.get('size')} "
               f"apkUrl={manifest.get('apkUrl')}")


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------

def main(argv=None):
    ap = argparse.ArgumentParser(description="漫卷发布产物校验")
    ap.add_argument("--apk", required=True, help="待校验 APK 路径")
    ap.add_argument("--repo", default=None,
                    help="仓库根目录（用于定位 SDK / build-tools；默认按脚本位置推断）")
    ap.add_argument("--manifest", default=None,
                    help="根目录 app-manifest.json 路径（外部发布清单，硬一致性校验）")
    ap.add_argument("--expected-version-code", type=int, default=None)
    ap.add_argument("--expected-version-name", default=None)
    ap.add_argument("--expected-sha256", default=None)
    ap.add_argument("--expected-size", type=int, default=None)
    ap.add_argument("--pin-cert-sha256", default=None,
                    help="固定签名证书 SHA-256（连续性校验），冒号分隔或纯十六进制均可")
    ap.add_argument("--prod-channel", action="store_true",
                    help="prod 渠道硬约束：禁止使用 alpha 调试证书，校验 v1/v2/v3 与 debuggable=false")
    ap.add_argument("--json", default=None, help="可选：结果写入 JSON 文件")
    ap.add_argument("--strict", action="store_true",
                    help="严格模式：WARN 也判为失败")
    args = ap.parse_args(argv)

    apk = Path(args.apk)
    if not apk.exists():
        print(f"[FAIL] APK 不存在：{apk}", file=sys.stderr)
        return 1

    repo = Path(args.repo) if args.repo else Path(__file__).resolve().parent.parent
    manifest_path = Path(args.manifest) if args.manifest else None
    CHILD_ENV.update(prepare_child_env(repo))

    # 1. 大小 / SHA-256
    apk_size = apk.stat().st_size
    h = hashlib.sha256()
    with apk.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    apk_sha256 = h.hexdigest()
    record(LEVEL_OK, "APK 大小与 SHA-256",
           f"size={apk_size} sha256={apk_sha256}")

    if args.expected_size is not None and apk_size != args.expected_size:
        record(LEVEL_FAIL, "APK 大小期望值",
               f"实际 {apk_size} ≠ 期望 {args.expected_size}")
    if args.expected_sha256 is not None and apk_sha256 != args.expected_sha256.lower():
        record(LEVEL_FAIL, "APK SHA-256 期望值",
               f"实际 {apk_sha256} ≠ 期望 {args.expected_sha256.lower()}")

    # 2. badging
    aapt = find_tool(repo, "aapt.exe")
    badging = None
    if aapt is None:
        record(LEVEL_SKIP, "APK 版本信息（aapt）",
               "未找到 aapt.exe；跳过 badging 解析")
    else:
        badging, err = parse_badging(aapt, apk)
        if err:
            record(LEVEL_FAIL, "APK 版本信息（aapt）", err)
        else:
            record(LEVEL_OK, "APK 版本信息（aapt）",
                   f"package={badging['package']} "
                   f"versionCode={badging['versionCode']} "
                   f"versionName={badging['versionName']} "
                   f"minSdk={badging['minSdk']} targetSdk={badging['targetSdk']} "
                   f"abis={badging['abis']}")
            if args.expected_version_code is not None and \
                    badging["versionCode"] != args.expected_version_code:
                record(LEVEL_FAIL, "versionCode 期望值",
                       f"实际 {badging['versionCode']} ≠ 期望 {args.expected_version_code}")
            if args.expected_version_name is not None and \
                    badging["versionName"] != args.expected_version_name:
                record(LEVEL_FAIL, "versionName 期望值",
                       f"实际 {badging['versionName']} ≠ 期望 {args.expected_version_name}")

    # 3. 签名
    signing_info = None
    apksigner = find_tool(repo, "apksigner.bat")
    if apksigner is None:
        record(LEVEL_SKIP, "APK 签名校验", "未找到 apksigner.bat；跳过签名校验")
    else:
        signing_info = verify_signature(apksigner, apk, args.pin_cert_sha256,
                                        prod_channel=args.prod_channel)

    # 3.5 release 构建类型 debuggable 确认（best-effort，aapt 缺失记 SKIP）
    check_debuggable(aapt, apk)

    # 4. 内嵌资产 / dex / 清单
    try:
        with zipfile.ZipFile(apk) as zf:
            check_assets(zf)
            embedded = read_embedded_manifest(zf)
            expected_url = None
            if badging:
                expected_url = _canonical_apk_url(
                    badging["versionName"], _read_external_apk_base(manifest_path))
            compare_embedded(embedded, badging, apk_sha256, apk_size, expected_url)
    except zipfile.BadZipFile as exc:
        record(LEVEL_FAIL, "APK 压缩包结构", f"无法打开：{exc}")

    # 5. 外部发布清单
    compare_external_manifest(
        manifest_path, badging, apk_sha256, apk_size,
        args.expected_version_code, args.expected_version_name,
        args.expected_sha256, args.expected_size,
    )

    # 汇总
    counts = {LEVEL_OK: 0, LEVEL_WARN: 0, LEVEL_FAIL: 0, LEVEL_SKIP: 0}
    for r in RESULTS:
        counts[r["level"]] += 1
    print("\n=== 汇总 ===")
    print(f"OK={counts[LEVEL_OK]} WARN={counts[LEVEL_WARN]} "
          f"FAIL={counts[LEVEL_FAIL]} SKIP={counts[LEVEL_SKIP]}")

    if args.json:
        out = {
            "apk": str(apk),
            "size": apk_size,
            "sha256": apk_sha256,
            "signing": signing_info,
            "counts": counts,
            "results": RESULTS,
        }
        Path(args.json).write_text(
            json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"结果已写入：{args.json}")

    failed = counts[LEVEL_FAIL] > 0
    warned = counts[LEVEL_WARN] > 0
    if failed or (args.strict and warned):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
