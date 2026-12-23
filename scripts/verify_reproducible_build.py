#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
verify_reproducible_build.py — 漫卷 APK 可复现构建比对（仅用 Python 标准库）。

背景
----
alpha.10 发布工程化目标之一是把“两次构建产物是否一致”做成可执行检查，而不是
口头声称 bit-for-bit 可复现。本脚本不修改任何源码 / 版本号 / 历史 APK；它只：

  1. 读取两个 APK（或由 ``--build-twice`` 干净构建两次后产出）；
  2. 计算文件级 SHA-256 / 大小；
  3. 逐条目比对 ZIP 内文件名集合、CRC32、压缩前后大小、压缩类型、条目时间戳；
  4. 给出分级结论，并列出已知不可复现因素及其当前状态。

结论分级
--------
  * ``BIT_IDENTICAL``      两个 APK 的文件 SHA-256 完全一致（真正 bit-for-bit）；
  * ``CONTENT_IDENTICAL``  条目集合一致、每个条目 CRC32 / 大小一致，字节差异仅来自
                            ZIP 元数据 / 签名块等外壳（内容可复现，外壳不确定）；
  * ``DIFFERENT``           存在缺失条目或内容 CRC 不一致，需逐项排查。

注意
----
  * 本脚本不伪造结论：只要文件哈希不同，就不会判 BIT_IDENTICAL；
  * ``--strict`` 下只有 BIT_IDENTICAL 才退出 0，其余结论退出 1（供 CI 门禁）；
  * 签名密钥、构建路径、依赖锁等因素见 ``KNOWN_FACTORS``，结论随实测结果填写。

用法示例
--------
  # 比对两个已有 APK（离线，不触发构建）
  python scripts/verify_reproducible_build.py \
      --apk-a build-a/app-debug.apk --apk-b build-b/app-debug.apk \
      --json audit-loop/work-5.0.0-alpha.10/release-eng/reproducible.json

  # 干净构建两次后比对（调用 Gradle wrapper，默认 assembleDebug）
  python scripts/verify_reproducible_build.py --build-twice --task assembleDebug
"""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

# ---------------------------------------------------------------------------
# 已知不可复现因素审计（实测状态在报告中复核；本清单只列工程上可检查的项）
# ---------------------------------------------------------------------------

KNOWN_FACTORS = [
    {
        "factor": "ZIP 条目时间戳",
        "status": "deterministic (AGP 8.5.2 归一化)",
        "detail": "AGP 打包时把条目 mtime 归一化到固定值（实测 1981-01-01 00:00:02），"
                  "条目时间戳不再随构建时刻变化；脚本仍逐条目比对 date_time 作为兜底。",
    },
    {
        "factor": "APK 签名块（v2/v3）与 JAR 签名",
        "status": "same-key deterministic; key-change changes bytes",
        "detail": "同一签名密钥材料下，签名块通常稳定；一旦更换证书/密钥，签名块与"
                  "摘要必然改变字节。v1 JAR 签名的摘要列表理论上确定，但本机 release "
                  "链路以 v2/v3 为主。签名本身不计入“内容可复现”。",
    },
    {
        "factor": "构建路径 / 绝对路径内嵌",
        "status": "machine-specific (未消除)",
        "detail": "Chaquopy 打包、Python 代理生成、资源与 DEX 可能内嵌机器绝对路径"
                  "（如 D:\\DSH\\manga-novel-search）。跨机器 / 跨目录构建时内容会漂移；"
                  "同一台机器同一目录下两次构建不受此项影响。",
    },
    {
        "factor": "依赖版本锁定",
        "status": "not locked (本地 wheels 固定)",
        "detail": "Maven 依赖未生成 Gradle dependency lockfile；解析窗口内远端元数据"
                  "可能漂移。Python 侧依赖走本地 mobile/python-wheels（--no-index），"
                  "不依赖远端索引。",
    },
    {
        "factor": "构建元数据时间戳",
        "status": "no wall-clock timestamp observed",
        "detail": "实测 META-INF/.../app-metadata.properties 仅记录 AGP 版本号，"
                  "不含构建时刻；若未来加入构建时间戳，条目 CRC 必然变化。",
    },
    {
        "factor": "工具链版本锁定",
        "status": "pinned locally, not hashed in build",
        "detail": "本机固定 JDK 17.0.13+11 / Gradle 8.7 / AGP 8.5.2 / build-tools 34.0.0 / "
                  "Chaquopy 17.2.0；但构建脚本未对工具链产物做哈希锁定，换工具链版本"
                  "可能改变字节。",
    },
    {
        "factor": "内嵌快照清单字段",
        "status": "design placeholder",
        "detail": "内嵌 app-manifest.json 的 sha256/size 按设计占位 null；published "
                  "字段仅在外部清单版本一致时拷贝，发布时间回写后才可能进入产物。",
    },
]


# ---------------------------------------------------------------------------
# APK 解析
# ---------------------------------------------------------------------------

def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def inspect_apk(path: Path) -> dict:
    if not path.exists():
        raise FileNotFoundError(f"APK 不存在：{path}")
    entries = {}
    with zipfile.ZipFile(path) as zf:
        for info in zf.infolist():
            entries[info.filename] = {
                "crc32": info.CRC,
                "file_size": info.file_size,
                "compressed_size": info.compress_size,
                "compress_type": info.compress_type,
                "date_time": list(info.date_time),
            }
    return {
        "path": str(path),
        "size": path.stat().st_size,
        "sha256": sha256_file(path),
        "entry_count": len(entries),
        "entries": entries,
    }


def compare_apks(a: dict, b: dict) -> dict:
    names_a = set(a["entries"])
    names_b = set(b["entries"])
    common = sorted(names_a & names_b)
    extra_a = sorted(names_a - names_b)
    extra_b = sorted(names_b - names_a)

    crc_diffs, size_diffs, ts_diffs = [], [], []
    for name in common:
        ea, eb = a["entries"][name], b["entries"][name]
        if ea["crc32"] != eb["crc32"]:
            crc_diffs.append({"name": name, "crc_a": ea["crc32"], "crc_b": eb["crc32"]})
        if ea["file_size"] != eb["file_size"] or ea["compressed_size"] != eb["compressed_size"]:
            size_diffs.append({"name": name,
                               "size_a": ea["file_size"], "size_b": eb["file_size"],
                               "compressed_a": ea["compressed_size"],
                               "compressed_b": eb["compressed_size"]})
        if ea["date_time"] != eb["date_time"]:
            ts_diffs.append({"name": name,
                             "time_a": ea["date_time"], "time_b": eb["date_time"]})

    if a["sha256"] == b["sha256"] and not extra_a and not extra_b:
        verdict = "BIT_IDENTICAL"
    elif not extra_a and not extra_b and not crc_diffs and not size_diffs:
        verdict = "CONTENT_IDENTICAL"
    else:
        verdict = "DIFFERENT"

    return {
        "verdict": verdict,
        "apk_a": {"sha256": a["sha256"], "size": a["size"], "entry_count": a["entry_count"]},
        "apk_b": {"sha256": b["sha256"], "size": b["size"], "entry_count": b["entry_count"]},
        "common_entries": len(common),
        "extra_in_a": extra_a,
        "extra_in_b": extra_b,
        "crc_diffs": crc_diffs,
        "size_diffs": size_diffs,
        "timestamp_diffs": ts_diffs,
        "known_factors": KNOWN_FACTORS,
    }


# ---------------------------------------------------------------------------
# 可选：干净构建两次（编排，不做产物命名/发布）
# ---------------------------------------------------------------------------

def _tool_env(repo: Path) -> dict:
    jdk = repo / "mobile" / "tools" / "jdk17" / "jdk-17.0.13+11"
    sdk = repo / "mobile" / "tools" / "android-sdk"
    gradle_home = repo / "mobile" / "tools" / "gradle-home"
    env = dict(os.environ)
    if jdk.exists():
        env["JAVA_HOME"] = str(jdk)
        env["Path"] = str(jdk / "bin") + os.pathsep + env.get("Path", "")
    env["ANDROID_HOME"] = str(sdk)
    env["ANDROID_SDK_ROOT"] = str(sdk)
    env["GRADLE_USER_HOME"] = str(gradle_home)
    build_py = env.get("MANGJUAN_BUILD_PYTHON") or \
        r"C:\Users\Admir\AppData\Local\Programs\Python\Python312\python.exe"
    env["MANGJUAN_BUILD_PYTHON"] = build_py
    for key in list(env):
        if key.startswith("PYTHON"):
            env.pop(key, None)
    return env


def _run_wrapper(repo: Path, task: str, env: dict, log_path: Path) -> None:
    pyapp = repo / "mobile" / "pyapp"
    wrapper = pyapp / "gradlew.bat" if os.name == "nt" else pyapp / "gradlew"
    if not wrapper.exists():
        raise FileNotFoundError(f"Gradle wrapper 不存在：{wrapper}")
    build_dir = pyapp / "app" / "build"
    if build_dir.exists():
        shutil.rmtree(build_dir, ignore_errors=True)
    cmd = [str(wrapper), "--no-daemon", "--max-workers=1", task]
    with log_path.open("w", encoding="utf-8") as log:
        proc = subprocess.run(cmd, cwd=str(pyapp), env=env, stdout=log,
                              stderr=subprocess.STDOUT, timeout=1800)
    if proc.returncode != 0:
        raise RuntimeError(f"Gradle 任务 {task} 失败，退出码 {proc.returncode}；日志：{log_path}")


def _artifact_for(pyapp: Path, task: str) -> Path:
    flavor = "release" if "Release" in task else "debug"
    return pyapp / "app" / "build" / "outputs" / "apk" / flavor / f"app-{flavor}.apk"


def build_twice(repo: Path, task: str, work_dir: Path) -> tuple[Path, Path]:
    env = _tool_env(repo)
    pyapp = repo / "mobile" / "pyapp"
    work_dir.mkdir(parents=True, exist_ok=True)
    apk_a, apk_b = work_dir / "build-a" / "app.apk", work_dir / "build-b" / "app.apk"

    print(f"== 第一次干净构建：{task}")
    _run_wrapper(repo, task, env, work_dir / "build-a.log")
    shutil.copy2(_artifact_for(pyapp, task), apk_a)

    print(f"== 第二次干净构建：{task}")
    _run_wrapper(repo, task, env, work_dir / "build-b.log")
    shutil.copy2(_artifact_for(pyapp, task), apk_b)
    return apk_a, apk_b


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="APK 可复现构建比对")
    ap.add_argument("--apk-a", default=None, help="第一个 APK（离线比对）")
    ap.add_argument("--apk-b", default=None, help="第二个 APK（离线比对）")
    ap.add_argument("--build-twice", action="store_true",
                    help="干净构建两次后比对（调用 Gradle wrapper）")
    ap.add_argument("--task", default="assembleDebug",
                    help="--build-twice 使用的 Gradle 任务，默认 assembleDebug")
    ap.add_argument("--repo", default=None, help="仓库根目录")
    ap.add_argument("--json", default=None, help="结果写入 JSON 文件")
    ap.add_argument("--strict", action="store_true",
                    help="严格门禁：仅 BIT_IDENTICAL 退出 0")
    args = ap.parse_args(argv)

    repo = Path(args.repo) if args.repo else Path(__file__).resolve().parent.parent

    if args.build_twice:
        work_dir = repo / "audit-loop" / "work-5.0.0-alpha.10" / "release-eng" / "repro-build"
        apk_a, apk_b = build_twice(repo, args.task, work_dir)
    else:
        if not args.apk_a or not args.apk_b:
            ap.error("离线比对需要 --apk-a 与 --apk-b；或使用 --build-twice")
        apk_a, apk_b = Path(args.apk_a), Path(args.apk_b)

    print(f"== 解析 APK A：{apk_a}")
    info_a = inspect_apk(apk_a)
    print(f"== 解析 APK B：{apk_b}")
    info_b = inspect_apk(apk_b)

    result = compare_apks(info_a, info_b)

    print("\n=== 可复现比对结果 ===")
    print(f"结论：{result['verdict']}")
    print(f"A：size={result['apk_a']['size']} sha256={result['apk_a']['sha256']} "
          f"entries={result['apk_a']['entry_count']}")
    print(f"B：size={result['apk_b']['size']} sha256={result['apk_b']['sha256']} "
          f"entries={result['apk_b']['entry_count']}")
    print(f"共同条目：{result['common_entries']}；A 独有：{len(result['extra_in_a'])}；"
          f"B 独有：{len(result['extra_in_b'])}")
    print(f"CRC 不一致：{len(result['crc_diffs'])}；大小不一致：{len(result['size_diffs'])}；"
          f"时间戳不一致：{len(result['timestamp_diffs'])}")
    for d in result["crc_diffs"][:20]:
        print(f"  [CRC] {d['name']}: {d['crc_a']:#010x} ≠ {d['crc_b']:#010x}")

    if args.json:
        out_path = Path(args.json)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2),
                            encoding="utf-8")
        print(f"结果已写入：{out_path}")

    if result["verdict"] == "DIFFERENT":
        return 1
    if args.strict and result["verdict"] != "BIT_IDENTICAL":
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
