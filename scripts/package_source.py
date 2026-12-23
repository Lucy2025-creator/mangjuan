#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
package_source.py — 漫卷（Mangjuan）可复现源码包生成工具（发布规则 A）。

职责
----
  * 按明确的 allowlist / denylist 收集仓库源码、构建脚本、测试、来源包与运行所需
    快照数据；排除运行态用户数据、缓存、实验证据、构建产物、大体积二进制工具链
    与任何疑似 secret；
  * 生成包内 ``LICENSE`` / ``README.md`` / ``BUILDING.md`` / ``SOURCE_MANIFEST.json``；
  * 输出 ``mangjuan-source-<version>.zip``，清单含文件数、总大小、生成时间、
    排除摘要与每个文件的 SHA-256。

边界
----
  * 本脚本不修改业务模块（spa / sources / translation / reader / server 等）；
  * 不读取、不打印、不写入任何 token / 口令 / cookie；
  * 不触碰历史 APK、不上传 Release、不推送 GitHub（由主控发布流程执行）；
  * 版本号默认从 ``mobile/pyapp/app/build.gradle`` 读取，可用 ``--version`` 覆盖；
    脚本本身不回写 build.gradle。

用法示例
--------
  # 干跑：只统计将打包的文件 / 大小 / 排除摘要，不写 zip
  python scripts/package_source.py --dry-run

  # 生成源码包到 audit-loop（默认输出路径）
  python scripts/package_source.py

  # 指定版本与输出路径
  python scripts/package_source.py --version 5.0.0-alpha.11 \
      --out audit-loop/mangjuan-source-5.0.0-alpha.11.zip
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import re
import sys
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

# ---------------------------------------------------------------------------
# 版本解析
# ---------------------------------------------------------------------------

_VERSION_RE = re.compile(r'versionName\s+"([^"]+)"')
_CODE_RE = re.compile(r"versionCode\s+(\d+)")


def parse_gradle_version(text: str) -> tuple[int | None, str | None]:
    """从 build.gradle 文本解析 versionCode / versionName。"""
    code_m = _CODE_RE.search(text)
    name_m = _VERSION_RE.search(text)
    code = int(code_m.group(1)) if code_m else None
    name = name_m.group(1) if name_m else None
    return code, name


def read_version(repo: Path) -> str:
    gradle = repo / "mobile" / "pyapp" / "app" / "build.gradle"
    _, name = parse_gradle_version(gradle.read_text(encoding="utf-8"))
    return name or "0.0.0"


# ---------------------------------------------------------------------------
# 收集规则（allowlist / denylist）
# ---------------------------------------------------------------------------

# 根目录允许进入源码包的源码扩展名
ROOT_SOURCE_SUFFIXES = {
    ".py", ".html", ".js", ".css", ".cmd", ".ps1", ".md", ".txt",
}

# 根目录随源码发布的快照数据（allowlist；其余根目录 JSON/gz 一律不打包）
ROOT_DATA_ALLOWLIST = {
    "aliases.json",
    "app-manifest.json",
    "audit-seeds.json",
    "catalog-audit.summary.json",
    "catalog.json.gz",
    "manga-sources.json",
    "mirror-hosts.json",
    "publisher-catalogs.json.gz",
    "source-audit-history.json",
    "source-audit-latest.json",
    "source-confidence.json",
    "source-contract-latest.json",
    "source-health.json",
    "source-quarantine-auto.json",
    "source-quarantine.json",
    "sources-directory.json",
    "sources-extra.json",
    "sources-extra-additions.json",
    "sources-extra-legado-additions.json",
    "sources-extra-novel-additions.json",
    "sources-extra-priority.json",
    "sources-extra-readable.json",
    "sources-extra-verified.json",
    "translation-glossary.json",
}

# 递归排除的目录名（路径任意一层命中即排除）
EXCLUDED_DIR_PARTS = {
    ".git", "__pycache__", ".pytest_cache", ".test-tmp", ".dsh-meow",
    ".gradle",
}

# 递归排除的目录前缀 / 完整相对路径（POSIX 风格，相对仓库根，小写）
EXCLUDED_DIR_PREFIXES = ("comic-audit-", "pip-")
EXCLUDED_REL_DIRS = {
    "mobile/tools",
    "mobile/app",
    "mobile/build",
    "mobile/alpha4-gradle",
    "mobile/pyapp/.gradle",
    "mobile/pyapp/app/build",
    "mobile/pyapp/dev-data",
    "mobile/pyapp/dev-data2",
}

# 整目录排除的运行态 / 缓存 / 实验证据目录（仓库根下的目录名）
EXCLUDED_DIR_BASENAMES = {
    "image-cache", "index-cache", "library", "models", "offline",
    "storage-backups", "sync-backups", "translation-cache", "merged-books",
    "audit-loop", "audit-shots",
}

# 显式排除的文件名（个人凭据 / 运行态状态 / 本机路径配置）
EXCLUDED_FILE_NAMES = {
    "account.json",            # 个人登录 / 同步凭据与本地状态
    "userdata.json",           # 用户运行态数据
    "settings.json",           # 本机设置
    "reader-notes.json",       # 阅读器本地笔记
    "recommend-cache.json",    # 推荐缓存
    "recommend-cache.json.meta.json",
    "source-prefs.json",       # 本机来源偏好状态
    "hot-updates.json",        # 运行态更新基线
    "updates.json",            # 运行态追更基线
    "source-audit-progress.json",
    "hub.sqlite3",
    "catalog-audit.sqlite3",
    "audit-results.json",
    "audit-sample.json",
    "local.properties",        # 本机 sdk.dir 绝对路径
    "_jtest.txt",
}

# 排除的文件后缀（构建产物 / 二进制 / 日志 / 快照备份）
EXCLUDED_FILE_SUFFIXES = (
    ".apk", ".idsig",
    ".sqlite3", ".sqlite3-shm", ".sqlite3-wal",
    ".log", ".jsonl", ".zip", ".bak",
    ".pem", ".p12", ".jks", ".password.txt",
)

# 排除的文件名模式（正则，小写匹配）
EXCLUDED_FILE_PATTERNS = (
    r"\.before-", r"\.bak-", r"\.json\.bak-",
    r"\.env$", r"\.keystore$",  # debug.keystore 由显式白名单单独保留
)

# 显式保留的调试 keystore（仅用于复现 alpha 签名；生产必须使用 env 注入的正式 keystore）
KEYSTORE_KEEP = Path("mobile/tools/debug.keystore")

# mobile/ 根目录随源码保留的辅助脚本 / 文档
MOBILE_ROOT_FILES = {
    "build-assets.py", "build.ps1", "probe-cors-sources.py",
    "publish_update.ps1", "setup-sdk.ps1", "sync_app.ps1", "tunnel.ps1",
    "README.md",
}

# 参与内容 secret 扫描的文本后缀
TEXT_SUFFIXES = {
    ".py", ".js", ".json", ".html", ".css", ".md", ".ps1", ".cmd",
    ".txt", ".properties", ".gradle", ".xml", ".yml", ".yaml", ".env",
}

# 高置信度 secret 正则（命中即排除并记录；不做宽泛猜测，避免误报源码标识）
SECRET_PATTERNS = (
    re.compile(r"gh[pousr]_[A-Za-z0-9_]{36,}"),
    re.compile(r"github_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"(?i)(api[_-]?key|secret|token|password|cookie|authorization)"
               r"\s*[:=]\s*[\"'][A-Za-z0-9/_+.-]{20,}[\"']"),
)

# 单文件超过该大小（字节）跳过内容扫描，避免大快照拖慢打包
CONTENT_SCAN_MAX = 2 * 1024 * 1024

TEXT_DECODING_ERRORS = "replace"


# ---------------------------------------------------------------------------
# 判定辅助
# ---------------------------------------------------------------------------

def _posix_rel(path: Path, repo: Path) -> str:
    return path.relative_to(repo).as_posix()


def _excluded_dir(rel_posix: str) -> bool:
    parts = rel_posix.split("/")
    if parts[0] in EXCLUDED_DIR_BASENAMES:
        return True
    for i, part in enumerate(parts):
        if part in EXCLUDED_DIR_PARTS:
            return True
        if any(part.startswith(prefix) for prefix in EXCLUDED_DIR_PREFIXES):
            return True
        ancestor = "/".join(parts[:i + 1])
        if ancestor in EXCLUDED_REL_DIRS:
            return True
    return False


def _excluded_app_junk(rel: str) -> bool:
    """mobile/pyapp/app/ 下只保留 src/ 子树与 build.gradle；其余为 pip 临时残留。"""
    prefix = "mobile/pyapp/app/"
    if rel == "mobile/pyapp/app/build.gradle":
        return False
    if rel.startswith(prefix + "src/"):
        return False
    return rel.startswith(prefix)


def _excluded_file(name: str) -> bool:
    if name in EXCLUDED_FILE_NAMES:
        return True
    lower = name.lower()
    if lower.endswith(EXCLUDED_FILE_SUFFIXES):
        return True
    return any(re.search(p, lower) for p in EXCLUDED_FILE_PATTERNS)


_IDENTIFIER_VALUE = re.compile(r"^[A-Z][A-Z0-9_]*$")

# 测试夹具常见的占位词；出现即视为非真实 secret（仅在 tests/ 路径下放宽）
_FIXTURE_MARKERS = (
    "example", "fake", "dummy", "sample", "placeholder", "fixture",
    "test", "示例",
)


def _raw_hits(text: str) -> list[tuple[str, str]]:
    """返回 (模式名, 匹配原文) 列表；不做夹具 / 标识符护栏。"""
    hits: list[tuple[str, str]] = []
    for rx in SECRET_PATTERNS:
        for m in rx.finditer(text):
            value = m.group(0).split("=", 1)[-1].strip().strip("\"'")
            if _IDENTIFIER_VALUE.match(value):
                continue
            hits.append((rx.pattern[:32], m.group(0)))
            break
    return hits


def _is_fixture_match(match_text: str) -> bool:
    """判断命中片段是否为测试用的合成占位串（序列字母 / 序列数字 / 占位词）。"""
    val = match_text.strip().strip("\"'").lower()
    val = re.sub(r"^[a-z0-9_-]+\s*[:=]\s*[\"']?", "", val).strip("\"'")
    if any(marker in val for marker in _FIXTURE_MARKERS):
        return True
    body = re.sub(r"^(ghp_|github_pat_|akia)", "", val)
    if not body:
        return False
    if len(set(body)) <= 1:
        return True
    for run in re.findall(r"[a-z]+", body):
        idx = [ord(c) - 97 for c in run]
        if any(abs(a - b) != 1 for a, b in zip(idx, idx[1:])):
            return False
    for run in re.findall(r"[0-9]+", body):
        idx = [ord(c) - 48 for c in run]
        if any(abs(a - b) != 1 for a, b in zip(idx, idx[1:])):
            return False
    return True


def scan_secrets(text: str) -> list[str]:
    """返回命中的 secret 模式名列表（空 = 干净）。

    环境变量名等大写标识符赋值不算 secret（如 ``ENV_X = "MANGJUAN_X"``）。
    本函数为原始扫描口径（供契约测试直接调用），不做测试夹具放宽。
    """
    return [pattern for pattern, _ in _raw_hits(text)]


def scan_file_secrets(text: str, rel: str) -> list[str]:
    """文件级扫描：tests/ 路径下对合成夹具占位串放宽，其余路径按原始口径。"""
    hits = _raw_hits(text)
    if rel.startswith("tests/"):
        hits = [(p, m) for p, m in hits if not _is_fixture_match(m)]
    return [pattern for pattern, _ in hits]


@dataclass
class PackageEntry:
    rel: str
    abs_path: Path
    arcname: str
    size: int
    sha256: str
    group: str


@dataclass
class PackageResult:
    version: str
    generated_at: str
    source_root: str
    entries: list[PackageEntry] = field(default_factory=list)
    excluded: list[dict] = field(default_factory=list)
    secret_flags: list[dict] = field(default_factory=list)
    note: str = ""

    def add_excluded(self, rel: str, reason: str) -> None:
        self.excluded.append({"path": rel, "reason": reason})

    def total_bytes(self) -> int:
        return sum(e.size for e in self.entries)


# ---------------------------------------------------------------------------
# 文件收集
# ---------------------------------------------------------------------------

def _hash_file(path: Path) -> tuple[str, int]:
    h = hashlib.sha256()
    size = 0
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(1 << 20)
            if not chunk:
                break
            h.update(chunk)
            size += len(chunk)
    return h.hexdigest(), size


def _iter_include_dir(repo: Path, rel_dir: str, result: PackageResult,
                      group: str) -> None:
    base = repo / rel_dir
    if not base.exists():
        return
    for path in base.rglob("*"):
        if path.is_dir():
            continue
        rel = _posix_rel(path, repo)
        if _excluded_dir(rel):
            continue
        if _excluded_app_junk(rel):
            result.add_excluded(rel, "app junk (pip temp leftover)")
            continue
        name = path.name
        if _excluded_file(name):
            result.add_excluded(rel, "denylist file")
            continue
        try:
            sha, size = _hash_file(path)
        except OSError as exc:
            result.add_excluded(rel, f"unreadable: {exc}")
            continue
        if path.suffix.lower() in TEXT_SUFFIXES and size <= CONTENT_SCAN_MAX:
            try:
                text = path.read_text(encoding="utf-8", errors=TEXT_DECODING_ERRORS)
                hits = scan_file_secrets(text, rel)
                if hits:
                    result.secret_flags.append({"path": rel, "patterns": hits})
                    result.add_excluded(rel, "secret pattern match")
                    continue
            except OSError as exc:
                result.add_excluded(rel, f"scan error: {exc}")
                continue
        result.entries.append(PackageEntry(
            rel=rel, abs_path=path, arcname=rel, size=size,
            sha256=sha, group=group))


def collect_files(repo: Path) -> PackageResult:
    """按规则收集待打包文件，返回 PackageResult（不落盘 zip）。"""
    version = read_version(repo)
    result = PackageResult(
        version=version,
        generated_at=datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
        source_root=str(repo),
    )

    # 1) 根目录源码文件
    for path in repo.iterdir():
        if path.is_dir():
            continue
        name = path.name
        rel = _posix_rel(path, repo)
        if _excluded_file(name):
            result.add_excluded(rel, "denylist file")
            continue
        if name in (".gitignore", "LICENSE") or path.suffix.lower() in ROOT_SOURCE_SUFFIXES:
            try:
                sha, size = _hash_file(path)
            except OSError as exc:
                result.add_excluded(rel, f"unreadable: {exc}")
                continue
            if path.suffix.lower() in TEXT_SUFFIXES and size <= CONTENT_SCAN_MAX:
                text = path.read_text(encoding="utf-8", errors=TEXT_DECODING_ERRORS)
                hits = scan_file_secrets(text, rel)
                if hits:
                    result.secret_flags.append({"path": rel, "patterns": hits})
                    result.add_excluded(rel, "secret pattern match")
                    continue
            result.entries.append(PackageEntry(
                rel=rel, abs_path=path, arcname=rel, size=size,
                sha256=sha, group="root"))
        elif name in ROOT_DATA_ALLOWLIST:
            try:
                sha, size = _hash_file(path)
            except OSError as exc:
                result.add_excluded(rel, f"unreadable: {exc}")
                continue
            result.entries.append(PackageEntry(
                rel=rel, abs_path=path, arcname=rel, size=size,
                sha256=sha, group="root-data"))
        else:
            result.add_excluded(rel, "not in root allowlist")

    # 2) 随源码发布的目录
    _iter_include_dir(repo, "scripts", result, "scripts")
    _iter_include_dir(repo, "docs", result, "docs")
    _iter_include_dir(repo, "tests", result, "tests")
    _iter_include_dir(repo, "source-packs", result, "source-packs")
    _iter_include_dir(repo, "mobile/python-wheels", result, "python-wheels")

    # 3) Android Gradle 工程（mobile/pyapp），排除构建产物 / 本机配置 / 临时目录
    _iter_include_dir(repo, "mobile/pyapp", result, "android-app")

    # 4) mobile/ 根目录辅助脚本
    mobile_root = repo / "mobile"
    if mobile_root.exists():
        for path in mobile_root.iterdir():
            if path.is_dir():
                continue
            if path.name in MOBILE_ROOT_FILES:
                rel = _posix_rel(path, repo)
                sha, size = _hash_file(path)
                result.entries.append(PackageEntry(
                    rel=rel, abs_path=path, arcname=rel, size=size,
                    sha256=sha, group="mobile-scripts"))

    # 5) 显式保留调试 keystore（alpha 复现签名用；生产禁用，见 BUILDING.md）
    ks = repo / KEYSTORE_KEEP
    if ks.exists():
        sha, size = _hash_file(ks)
        result.entries.append(PackageEntry(
            rel=_posix_rel(ks, repo), abs_path=ks,
            arcname=_posix_rel(ks, repo), size=size, sha256=sha,
            group="android-keystore"))

    return result


# ---------------------------------------------------------------------------
# 包内生成文档
# ---------------------------------------------------------------------------

MIT_LICENSE = """MIT License

Copyright (c) 2026 Mangjuan

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
"""

BUILDING_MD = r"""# 构建与复现说明（BUILDING）

本源码包对应漫卷版本 **{version}**，生成时间 {generated_at}。

## 1. 桌面端运行

前置：Python 3.10+（开发链使用 3.12）。

```powershell
python -m pip install -r requirements.txt
python server.py --open
```

浏览器访问 <http://127.0.0.1:8765/>。测试：

```powershell
python -m pytest tests/
```

## 2. Android 构建（mobile/pyapp）

### 2.1 工具链前置

| 组件 | 要求 |
|---|---|
| JDK | 17（Temurin 17.0.13+11 实测） |
| Android SDK | Platform 34 / build-tools 34.0.0 |
| Gradle | 8.7（仓库内已带 Gradle wrapper，无需本机另装） |
| Python | 3.12（Chaquopy 内嵌，本地 wheels 在 `mobile/python-wheels/`） |

`local.properties` 为本机绝对路径配置，**不随源码包发布**；构建前在
`mobile/pyapp/` 下按需创建，写入 `sdk.dir=<本机 SDK 路径>`。

### 2.2 构建命令

在 `mobile/pyapp/` 目录：

```powershell
# Debug 包（调试证书）
.\gradlew.bat --no-daemon --max-workers=1 assembleDebug

# Release 包（正式签名见 2.3）
.\gradlew.bat --no-daemon --max-workers=1 assembleRelease
```

纯 Python 依赖走本地 wheels（`--no-index --find-links mobile/python-wheels`），
不依赖远端 PyPI 索引。

### 2.3 正式签名（生产必须）

Release 签名优先读取环境变量（口令不进仓库、不进 APK）：

| 环境变量 | 说明 |
|---|---|
| `MANGJUAN_KEYSTORE_PATH` | 正式 keystore 文件路径 |
| `MANGJUAN_STORE_PASSWORD` | 库口令 |
| `MANGJUAN_KEY_ALIAS` | 密钥别名（缺省 `mangjuan`） |
| `MANGJUAN_KEY_PASSWORD` | 密钥口令 |

未配置上述变量时，构建链回退仓库内 `mobile/tools/debug.keystore`——
**该证书仅用于 alpha 周期复现与覆盖升级，禁止用于正式发布**。正式 keystore
与口令必须离线加密备份，CI 经 secrets / 环境变量注入，不进入公开仓库。

keystore 生成、指纹核对、证书切换公告 / 迁移 / 回滚步骤见
`docs/RELEASE_SIGNING.md`；`scripts/signing_setup.py verify` 用于发布前核对
环境变量、keystore 与指纹 pin。

## 3. 源码包复现

```powershell
# 干跑：统计文件数 / 大小 / 排除摘要，不写 zip
python scripts/package_source.py --dry-run

# 生成源码包
python scripts/package_source.py
```

`SOURCE_MANIFEST.json` 记录每个文件的路径、大小与 SHA-256、排除摘要和
secret 扫描结果。

## 4. 本地化 / 数据说明

- 根目录随包发布的 JSON/gz 为来源索引与来源健康度快照；运行态缓存、书架、
  离线下载、翻译缓存、模型文件与个人凭据不在源码包内。
- 内嵌 Web 资源快照在 `mobile/pyapp/app/src/main/assets/webroot/` 与
  `assets/data/`；Python 后端源码在 `mobile/pyapp/app/src/main/python/`。
- 本包不含 SDK / JDK / Gradle 分发包等大体积二进制工具链（`mobile/tools/`
  已排除）；新机器按 2.1 自行准备工具链。
"""

README_STRUCTURE_SECTION = """

## 源码包项目结构

```
mangjuan-source-<version>/
├── server.py / *.py            # 桌面后端与来源适配器
├── *.html / *.js / *.css       # 桌面 Web 前端
├── requirements.txt            # 桌面端 Python 依赖
├── app-manifest.json           # 远端更新清单（版本 / 下载地址 / 摘要）
├── sources-extra*.json         # 来源快照与附加源配置
├── aliases.json / manga-sources.json / catalog.json.gz  # 来源索引快照
├── docs/                       # 发布签名 / 构建链文档
├── scripts/                    # 打包 / 校验 / 签名 / 清理发布脚本
├── tests/                      # 单元与契约测试
├── source-packs/               # 来源包适配器与配置
├── mobile/
│   ├── pyapp/                  # Android Gradle 工程（Java + Chaquopy Python）
│   │   ├── app/src/main/java/  # 原生外壳 / 安全桥 / 更新检查
│   │   ├── app/src/main/python/  # 内嵌 Python 后端
│   │   └── app/src/main/assets/  # 内嵌 Web 资源与数据快照
│   ├── python-wheels/          # 离线纯 Python 依赖 wheels
│   └── tools/debug.keystore    # 仅 alpha 复现签名用调试证书（生产禁用）
├── BUILDING.md                 # 构建 / 复现 / 签名说明
├── LICENSE                     # MIT License
└── SOURCE_MANIFEST.json        # 文件清单、大小、SHA-256、排除摘要
```
"""


def render_readme(readme_text: str, version: str, generated_at: str) -> str:
    """生成包内 README：更新版本标题，追加项目结构小节，保留原有正文。"""
    head = f"## 当前版本：{version}（源码包 {generated_at[:10]}）"
    text, n = re.subn(r"## 当前版本：[^\n]*", head, readme_text, count=1)
    if n == 0:
        text = f"{head}\n\n" + text.lstrip()
    if "## 源码包项目结构" not in text and "源码包结构" not in text:
        text += README_STRUCTURE_SECTION
    return text


def render_building(version: str, generated_at: str) -> str:
    return BUILDING_MD.format(version=version, generated_at=generated_at)


def build_manifest(result: PackageResult) -> dict:
    excluded_reasons: dict[str, int] = {}
    for ex in result.excluded:
        excluded_reasons[ex["reason"]] = excluded_reasons.get(ex["reason"], 0) + 1
    return {
        "package": f"mangjuan-source-{result.version}",
        "version": result.version,
        "generated_at": result.generated_at,
        "source_root": result.source_root,
        "commit": "n/a (local directory is not a git repository)",
        "file_count": len(result.entries),
        "total_bytes": result.total_bytes(),
        "excluded_summary": {
            "excluded_file_count": len(result.excluded),
            "by_reason": excluded_reasons,
        },
        "secret_scan": {
            "scanned_text_files": True,
            "flagged": result.secret_flags,
        },
        "files": [
            {"path": e.rel, "size": e.size, "sha256": e.sha256,
             "group": e.group}
            for e in result.entries
        ],
    }


# ---------------------------------------------------------------------------
# 打包输出
# ---------------------------------------------------------------------------

def write_source_package(result: PackageResult, out_path: Path,
                         repo: Path) -> dict:
    """把收集结果写入源码包 zip；返回清单字典。"""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    prefix = f"mangjuan-source-{result.version}/"
    readme_text = (repo / "README.md").read_text(encoding="utf-8") \
        if (repo / "README.md").exists() else "# Mangjuan\n"
    manifest = build_manifest(result)

    with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for entry in result.entries:
            # README.md / LICENSE 由包内生成版本覆盖，避免重复条目
            if entry.arcname in ("README.md", "LICENSE"):
                continue
            zf.write(entry.abs_path, prefix + entry.arcname)
        zf.writestr(prefix + "LICENSE", MIT_LICENSE)
        zf.writestr(prefix + "README.md",
                    render_readme(readme_text, result.version, result.generated_at))
        zf.writestr(prefix + "BUILDING.md", render_building(
            result.version, result.generated_at))
        zf.writestr(prefix + "SOURCE_MANIFEST.json",
                    json.dumps(manifest, ensure_ascii=False, indent=2))
    return manifest


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="生成漫卷可复现源码包")
    ap.add_argument("--repo", default=str(REPO_ROOT))
    ap.add_argument("--version", default=None)
    ap.add_argument("--out", default=None,
                    help="输出 zip 路径（默认 audit-loop/mangjuan-source-<version>.zip）")
    ap.add_argument("--dry-run", action="store_true",
                    help="只统计文件 / 大小 / 排除摘要，不写 zip")
    ap.add_argument("--report", default=None,
                    help="额外把清单 JSON 写到指定路径")
    args = ap.parse_args(argv)

    repo = Path(args.repo).resolve()
    result = collect_files(repo)
    if args.version:
        result.version = args.version

    out = Path(args.out) if args.out else (
        repo / "audit-loop" / f"mangjuan-source-{result.version}.zip")
    if not out.is_absolute():
        out = (repo / out).resolve()

    manifest = build_manifest(result)
    print(f"版本：{result.version}")
    print(f"文件数：{len(result.entries)}")
    print(f"总大小：{result.total_bytes():,} 字节 "
          f"({result.total_bytes() / 1024 / 1024:.2f} MiB)")
    print(f"排除文件：{len(result.excluded)}")
    print(f"secret 命中：{len(result.secret_flags)}")
    for ex in result.excluded[:20]:
        print(f"  - 排除 {ex['path']}（{ex['reason']}）")
    if len(result.excluded) > 20:
        print(f"  … 其余 {len(result.excluded) - 20} 项见清单")

    if args.report:
        report_path = Path(args.report)
        if not report_path.is_absolute():
            report_path = (repo / report_path).resolve()
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2),
                               encoding="utf-8")
        print(f"清单已写入：{report_path}")

    if args.dry_run:
        print("[DRY-RUN] 未写源码包。")
        return 0

    write_source_package(result, out, repo)
    print(f"[ OK ] 源码包已生成：{out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
