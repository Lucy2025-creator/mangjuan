#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
cleanup_old_apks.py — 规则 B：发布完成后清理本地旧版本 APK（可审计）。

边界
----
  * 只扫描 ``mobile/`` 目录下匹配 ``mangjuan-<version>.apk`` 的产物；
  * 仅删除**版本不等于保留版本**的旧 APK；保留版本由 ``--keep-version`` 或
    ``--keep-file`` 指定；
  * 绝不删除非 APK 文件、绝不删除 mobile 目录之外的文件；
  * 默认 **dry-run**：只输出删除前后清单，不实际删除；加 ``--execute`` 才执行；
  * 不删除 ``.idsig`` 等签名侧车文件（仅在报告中列出）。

用法示例
--------
  # 干跑：列出将删除的旧 APK 与保留项（默认）
  python scripts/cleanup_old_apks.py --keep-version 5.0.0-alpha.10

  # 主控发布完成后执行清理
  python scripts/cleanup_old_apks.py --keep-version 5.0.0-alpha.10 --execute

  # 按保留文件名
  python scripts/cleanup_old_apks.py --keep-file mangjuan-5.0.0-alpha.10.apk --execute
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
# 同时匹配 alpha 通道 `mangjuan-<version>.apk` 与 prod 审计渠道
# `mangjuan-<version>.prod.apk`；版本号不含 `.prod` 渠道后缀，确保
# `--keep-version <当前版本>` 同时保留并存的两个渠道包，而非误删 prod 包。
APK_NAME_RE = re.compile(r"^mangjuan-(?P<version>.+?)(?:\.prod)?\.apk$", re.IGNORECASE)


def parse_version(filename: str) -> str | None:
    """从 ``mangjuan-<version>[.prod].apk`` 提取版本号（去掉 .prod 渠道后缀）。"""
    m = APK_NAME_RE.match(filename)
    return m.group("version") if m else None


def candidate_apks(mobile_dir: Path) -> list[Path]:
    """列出 mobile 目录下匹配命名规则的 APK（不递归、不碰非 APK）。"""
    if not mobile_dir.exists():
        return []
    out = []
    for path in mobile_dir.iterdir():
        if not path.is_file():
            continue
        if APK_NAME_RE.match(path.name):
            out.append(path)
    return sorted(out, key=lambda p: p.name)


@dataclass
class CleanupPlan:
    keep: list[Path] = field(default_factory=list)
    delete: list[Path] = field(default_factory=list)
    ignored: list[Path] = field(default_factory=list)
    sidecars: list[Path] = field(default_factory=list)

    def to_report(self) -> dict:
        return {
            "keep": [p.name for p in self.keep],
            "delete": [p.name for p in self.delete],
            "ignored": [p.name for p in self.ignored],
            "sidecars_left": [p.name for p in self.sidecars],
        }


def plan_cleanup(mobile_dir: Path, keep_version: str | None = None,
                 keep_file: str | None = None) -> CleanupPlan:
    """规划清理：不做任何删除。keep_version / keep_file 二选一。

    - ``keep_version`` 按版本号保留该版本所有渠道包（alpha 与 .prod）；
    - ``keep_file`` 精确保留该文件名，并保留同版本的 .prod 兄弟包（若存在），
      避免发布清理误删当前版本的 prod 调试/审计包。
    """
    plan = CleanupPlan()
    keep_name = keep_file.lower() if keep_file else None
    keep_name_version = parse_version(keep_file) if keep_file else None

    for apk in candidate_apks(mobile_dir):
        version = parse_version(apk.name)
        is_keep = (
            (keep_name is not None and apk.name.lower() == keep_name)
            or (keep_version is not None and version == keep_version)
            or (keep_name_version is not None and version == keep_name_version)
        )
        if is_keep:
            plan.keep.append(apk)
        else:
            plan.delete.append(apk)

    # 列出同目录侧车文件（.idsig 等），不删除
    if mobile_dir.exists():
        for path in mobile_dir.iterdir():
            if path.is_file() and path.suffix.lower() in (".idsig", ".sig"):
                plan.sidecars.append(path)
    return plan


def _safe_within(mobile_dir: Path, path: Path) -> bool:
    """确认 path 仍在 mobile_dir 内（防目录穿越）。"""
    try:
        path.resolve().relative_to(mobile_dir.resolve())
        return True
    except ValueError:
        return False


def execute_cleanup(mobile_dir: Path, plan: CleanupPlan) -> list[Path]:
    """执行删除；返回被删除的路径。仅在 --execute 下调用。"""
    removed: list[Path] = []
    for apk in plan.delete:
        if not _safe_within(mobile_dir, apk):
            continue
        if apk.suffix.lower() != ".apk":
            continue
        apk.unlink()
        removed.append(apk)
    return removed


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="清理本地旧版本 APK（规则 B，默认 dry-run）")
    ap.add_argument("--repo", default=str(REPO_ROOT))
    ap.add_argument("--mobile-dir", default=None, help="APK 所在目录（默认 <repo>/mobile）")
    ap.add_argument("--keep-version", default=None,
                    help="保留的版本号（与 APK 文件名中的版本一致）")
    ap.add_argument("--keep-file", default=None, help="保留的 APK 文件名")
    ap.add_argument("--only-mobile", action="store_true", default=True,
                    help="只扫描 mobile 目录（默认开启）")
    ap.add_argument("--dry-run", action="store_true", default=True,
                    help="只输出清单，不删除（默认）")
    ap.add_argument("--execute", action="store_true",
                    help="实际删除规划中的旧 APK")
    ap.add_argument("--report", default=None, help="把清理报告 JSON 写入指定路径")
    args = ap.parse_args(argv)

    repo = Path(args.repo).resolve()
    mobile_dir = Path(args.mobile_dir) if args.mobile_dir else repo / "mobile"
    if not mobile_dir.is_absolute():
        mobile_dir = (repo / mobile_dir).resolve()

    if not args.keep_version and not args.keep_file:
        raise SystemExit("必须指定 --keep-version 或 --keep-file。")

    plan = plan_cleanup(mobile_dir, args.keep_version, args.keep_file)
    before = sorted(p.name for p in mobile_dir.iterdir() if p.is_file()) \
        if mobile_dir.exists() else []

    print(f"扫描目录：{mobile_dir}")
    print(f"保留：{[p.name for p in plan.keep]}")
    print(f"待删除旧 APK：{[p.name for p in plan.delete]}")
    if plan.sidecars:
        print(f"侧车文件（保留不删）：{[p.name for p in plan.sidecars]}")

    removed: list[Path] = []
    if args.execute:
        removed = execute_cleanup(mobile_dir, plan)
        print(f"已删除 {len(removed)} 个旧 APK。")
    else:
        print("[DRY-RUN] 未删除任何文件。主控发布完成后加 --execute 执行。")

    after = sorted(p.name for p in mobile_dir.iterdir() if p.is_file()) \
        if mobile_dir.exists() else []
    report = {
        "mobile_dir": str(mobile_dir),
        "keep_version": args.keep_version,
        "keep_file": args.keep_file,
        "plan": plan.to_report(),
        "removed": [p.name for p in removed],
        "before_files": before,
        "after_files": after,
        "dry_run": not args.execute,
    }

    if args.report:
        report_path = Path(args.report)
        if not report_path.is_absolute():
            report_path = (repo / report_path).resolve()
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2),
                               encoding="utf-8")
        print(f"报告已写入：{report_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
