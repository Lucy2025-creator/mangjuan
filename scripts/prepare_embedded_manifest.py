#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
prepare_embedded_manifest.py — 构建期内嵌快照同步（assets/data/app-manifest.json）。

背景
----
打包进 APK 的 ``assets/data/app-manifest.json`` 是离线回退清单（server.py 的
``app_update_manifest()`` 在拉不到 GitHub main 清单时退回它；UpdateChecker 只消费
versionCode / versionName / apkUrl / changelog）。

它在打包**之前**生成，因此不可能包含最终 APK 自身的 sha256 / size —— 这是循环依赖：
产物哈希与大小要等打包完成才确定，而清单必须在打包前就写进产物。

本脚本把内嵌快照同步为“当前构建版本”：

  * ``versionCode`` / ``versionName``：从 ``build.gradle`` 读取（与 APK badging 必须一致）；
  * ``apkUrl`` / ``mirrorUrl`` / ``releaseUrl``：按当前 versionName 重算规范地址；
  * ``changelog`` / ``published``：仅当外部发布清单版本与当前版本一致时拷贝，否则置空；
  * ``sha256`` / ``size``：固定写 ``null``（占位），代码侧按缺省值安全忽略；真正的
    产物摘要只存在于外部发布清单（根目录 ``app-manifest.json`` / GitHub Release 资产）。

边界
----
  * 不修改版本号：脚本只读取 ``build.gradle``，不回写；
  * 不读取、不写入 APK 自身哈希；
  * 内嵌 versionCode / versionName 与 ``build.gradle`` 不一致时以非零退出；
  * ``--check`` 只校验现有内嵌快照是否已与当前版本同步，不写文件（供 CI / 构建前门禁）。

用法
----
  # 同步内嵌快照（构建脚本在 assembleRelease 前调用）
  python scripts/prepare_embedded_manifest.py --repo D:\\DSH\\manga-novel-search

  # 只校验不落盘（CI 门禁；--strict 下不一致即退出 1）
  python scripts/prepare_embedded_manifest.py --check --strict

  # 干跑：打印将要写入的快照，不写文件
  python scripts/prepare_embedded_manifest.py --dry-run
"""

import argparse
import json
import os
import re
import sys
from datetime import date
from pathlib import Path

DEFAULT_ORG = "Lucy2025-creator"
DEFAULT_REPO = "mangjuan"

GRADLE_CODE_RE = re.compile(r"versionCode\s+(\d+)")
GRADLE_NAME_RE = re.compile(r'versionName\s+"([^"]+)"')


# ---------------------------------------------------------------------------
# 纯函数（便于单测）
# ---------------------------------------------------------------------------

def parse_gradle_version(gradle_text: str):
    """从 build.gradle 文本解析 (versionCode:int, versionName:str)；缺失抛 ValueError。"""
    mc = GRADLE_CODE_RE.search(gradle_text)
    mn = GRADLE_NAME_RE.search(gradle_text)
    if not mc or not mn:
        raise ValueError("无法从 build.gradle 解析 versionCode / versionName（脚本不改版本号）")
    return int(mc.group(1)), mn.group(1).strip()


def _split_external_base(external_apk_url: str):
    """从外部清单 apkUrl 解析 (org, repo)；解析失败返回默认值。"""
    if not external_apk_url:
        return DEFAULT_ORG, DEFAULT_REPO
    m = re.match(r"https?://[^/]+/([^/]+)/([^/]+)/releases/", external_apk_url)
    if m:
        return m.group(1), m.group(2)
    return DEFAULT_ORG, DEFAULT_REPO


def canonical_urls(version_name: str, org: str = DEFAULT_ORG, repo: str = DEFAULT_REPO):
    """按 versionName 重算规范下载 / 镜像 / release 页面地址。"""
    tag = version_name if version_name.startswith("v") else f"v{version_name}"
    apk = (f"https://github.com/{org}/{repo}/releases/download/"
           f"{tag}/mangjuan-{version_name}.apk")
    return {
        "apkUrl": apk,
        "mirrorUrl": apk,
        "releaseUrl": f"https://github.com/{org}/{repo}/releases/tag/{tag}",
    }


def build_snapshot(version_code: int, version_name: str, external: dict,
                    previous: dict | None = None):
    """构造内嵌快照。

    :param external: 根目录外部发布清单（可能比当前版本旧，仅在版本一致时取文案）。
    :param previous: 现有内嵌快照（仅用于在外部清单版本不一致时保留可读备注，不保留旧版本号）。
    """
    org, repo = _split_external_base((external or {}).get("apkUrl", ""))
    urls = canonical_urls(version_name, org, repo)

    external_match = (
        isinstance(external, dict)
        and int(external.get("versionCode") or -1) == version_code
        and str(external.get("versionName") or "") == version_name
    )

    if external_match:
        changelog = str(external.get("changelog") or "")
        published = external.get("published")
    else:
        # 外部清单尚未更新到本版（发布流程中常见：先构建、后发布回写清单）。
        # 不沿用旧版 changelog，避免离线回退时把上一版更新说明成本版内容。
        changelog = ""
        published = None

    snapshot = {
        "versionCode": version_code,
        "versionName": version_name,
        "apkUrl": urls["apkUrl"],
        "mirrorUrl": urls["mirrorUrl"],
        "releaseUrl": urls["releaseUrl"],
        "changelog": changelog,
        "published": published,
        # 按设计占位：本 APK 自身的 sha256/size 在打包后才确定，不能写进自身产物。
        # 代码侧（UpdateChecker / server.py）对缺省值安全；产物摘要以外部发布清单为准。
        "sha256": None,
        "size": None,
        "snapshotNote": (
            "build-time snapshot: own sha256/size are intentionally null "
            "(cyclic dependency); the published APK digest lives in the external "
            "release manifest."
        ),
    }
    return snapshot


def diff_snapshot(expected: dict, existing: dict):
    """返回现有内嵌快照与期望快照的字段级差异（忽略 snapshotNote）。"""
    problems = []
    for key in ("versionCode", "versionName", "apkUrl", "mirrorUrl", "releaseUrl",
                "changelog", "published", "sha256", "size"):
        ev = expected.get(key)
        av = existing.get(key) if isinstance(existing, dict) else None
        if ev != av:
            problems.append(f"{key}: 现有 {av!r} ≠ 期望 {ev!r}")
    return problems


# ---------------------------------------------------------------------------
# 文件读写
# ---------------------------------------------------------------------------

def _read_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def resolve_paths(repo: Path, gradle: str | None, external_manifest: str | None,
                  embedded_out: str | None):
    gradle_path = Path(gradle) if gradle else repo / "mobile" / "pyapp" / "app" / "build.gradle"
    ext_path = Path(external_manifest) if external_manifest else repo / "app-manifest.json"
    emb_path = Path(embedded_out) if embedded_out else (
        repo / "mobile" / "pyapp" / "app" / "src" / "main" / "assets" / "data"
        / "app-manifest.json")
    return gradle_path, ext_path, emb_path


def sync(repo: Path, gradle: str | None, external_manifest: str | None,
         embedded_out: str | None, check: bool, strict: bool, dry_run: bool):
    gradle_path, ext_path, emb_path = resolve_paths(repo, gradle, external_manifest, embedded_out)

    if not gradle_path.exists():
        print(f"[FAIL] 找不到 build.gradle：{gradle_path}", file=sys.stderr)
        return 1
    gradle_text = gradle_path.read_text(encoding="utf-8")
    version_code, version_name = parse_gradle_version(gradle_text)

    external = _read_json(ext_path) or {}
    previous = _read_json(emb_path)
    snapshot = build_snapshot(version_code, version_name, external, previous)

    if check:
        problems = diff_snapshot(snapshot, previous or {})
        if problems:
            level = "FAIL" if strict else "WARN"
            print(f"[{level}] 内嵌快照未与当前版本同步（versionCode={version_code} "
                  f"versionName={version_name}）：")
            for p in problems:
                print(f"  - {p}")
            return 1 if strict else 0
        print(f"[ OK ] 内嵌快照已同步：versionCode={version_code} "
              f"versionName={version_name}，sha256/size 占位 null")
        return 0

    rendered = json.dumps(snapshot, ensure_ascii=False, indent=2) + "\n"
    if dry_run:
        print("== 干跑：不写文件。将要写入的内嵌快照：")
        print(rendered)
        return 0

    emb_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = emb_path.with_suffix(".json.tmp")
    tmp.write_text(rendered, encoding="utf-8")
    os.replace(tmp, emb_path)
    print(f"[ OK ] 内嵌快照已写入：{emb_path}")
    print(f"       versionCode={version_code} versionName={version_name} "
          f"apkUrl={snapshot['apkUrl']}")
    print("       sha256/size 按设计占位 null（自身产物摘要以外部发布清单为准）")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="构建期内嵌快照清单同步")
    ap.add_argument("--repo", default=None, help="仓库根目录（默认按脚本位置推断）")
    ap.add_argument("--gradle", default=None, help="build.gradle 路径（可选覆盖）")
    ap.add_argument("--external-manifest", default=None, help="外部发布清单路径（可选覆盖）")
    ap.add_argument("--embedded-out", default=None, help="内嵌清单输出路径（可选覆盖）")
    ap.add_argument("--check", action="store_true",
                    help="只校验现有内嵌快照是否已同步，不落盘")
    ap.add_argument("--strict", action="store_true",
                    help="配合 --check：不一致即退出 1")
    ap.add_argument("--dry-run", action="store_true",
                    help="干跑：打印快照，不写文件")
    args = ap.parse_args(argv)

    repo = Path(args.repo) if args.repo else Path(__file__).resolve().parent.parent
    return sync(repo, args.gradle, args.external_manifest, args.embedded_out,
                args.check, args.strict, args.dry_run)


if __name__ == "__main__":
    sys.exit(main())
