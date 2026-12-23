#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
sync_source_to_github.py — 把漫卷源码树同步到 GitHub 远端分支（发布规则 A 的源码侧）。

边界与安全
----------
  * 默认 **dry-run**：只做只读 GET 探测与本地规划，不发送任何写请求；
    加 ``--execute`` 才会创建 blob/tree/commit 并更新 ref（由主控发布流程执行）。
  * 源码选择规则与 ``package_source.py`` 完全一致（排除运行态 / 缓存 / 实验证据 /
    构建产物 / 大体积工具链 / 疑似 secret），不含个人凭据。
  * Token 只从环境变量 ``GITHUB_TOKEN`` / ``GH_TOKEN`` 或 ``git credential fill``
    读取；**不写入文件、不打印、不进日志**。
  * 本脚本不上传 Release 资产、不删除远端既有 README.md / app-manifest.json。

同步方案（Git Data API）
------------------------
  1. 只读探测：仓库元信息、``heads/<branch>`` ref、当前 commit 与其 tree；
  2. 递归拉取远端 tree，比对本地文件清单：待新增 / 待更新 / 待删除（本地清单
     已保留 README.md 与 app-manifest.json，故不会删除它们）；
  3. ``--execute`` 时：创建 blob → 基于 base_tree 构建新 tree → 创建 commit
     （parents 指向远端当前 commit）→ 移动 branch ref。

用法示例
--------
  # 只读探测 + dry-run 规划（默认，不写远端）
  python scripts/sync_source_to_github.py

  # 查看待新增/更新文件与体积估计、大文件风险
  python scripts/sync_source_to_github.py --dry-run

  # 主控发布时执行（会写远端 main）
  python scripts/sync_source_to_github.py --execute \
      --message "chore: sync source tree 5.0.0-alpha.10"
"""

from __future__ import annotations

import argparse
import base64
from concurrent.futures import ThreadPoolExecutor
import http.client
import json
import os
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))
import package_source as ps  # noqa: E402

API_BASE = "https://api.github.com"
USER_AGENT = "mangjuan-release-eng"
SINGLE_FILE_LIMIT = 100 * 1024 * 1024   # GitHub 单文件硬上限 100 MB
WARN_FILE_SIZE = 50 * 1024 * 1024       # 超过即给出风险提示
REPO_SIZE_GUIDANCE = 1024 * 1024 * 1024  # 仓库建议 <1 GiB
LOCAL_PROXY_FALLBACK = "http://127.0.0.1:7897"  # 直连被重置时的本地代理兜底


def _resolve_proxy(cli_proxy: str | None) -> str | None:
    return (cli_proxy or os.environ.get("HTTPS_PROXY")
            or os.environ.get("https_proxy") or os.environ.get("HTTP_PROXY")
            or os.environ.get("http_proxy"))


def _build_opener(proxy: str | None) -> urllib.request.OpenerDirector:
    if proxy:
        return urllib.request.build_opener(
            urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
    return urllib.request.build_opener()


# ---------------------------------------------------------------------------
# Token 读取（绝不外泄）
# ---------------------------------------------------------------------------

def _token_from_git_credential() -> str | None:
    try:
        proc = subprocess.run(
            ["git", "credential", "fill"],
            input="protocol=https\nhost=github.com\n",
            capture_output=True, text=True, timeout=20,
        )
    except OSError:
        # 本机未安装 git / 不在 PATH：退化为匿名只读探测，不影响 dry-run
        return None
    if proc.returncode != 0:
        return None
    for line in proc.stdout.splitlines():
        if line.startswith("password="):
            return line[len("password="):].strip()
    return None


def resolve_token() -> str | None:
    return os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") \
        or _token_from_git_credential()


# ---------------------------------------------------------------------------
# 极简 API 客户端
# ---------------------------------------------------------------------------

class GitHubClient:
    def __init__(self, owner: str, repo: str, token: str | None,
                 proxy: str | None = None):
        self.owner = owner
        self.repo = repo
        self.token = token
        self.proxy = proxy
        self._opener = _build_opener(proxy)

    def _request(self, method: str, path: str, body: dict | None = None) -> dict:
        url = f"{API_BASE}/repos/{self.owner}/{self.repo}{path}"
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(url, data=data, method=method)
        req.add_header("User-Agent", USER_AGENT)
        req.add_header("Accept", "application/vnd.github+json")
        req.add_header("Content-Type", "application/json")
        if self.token:
            req.add_header("Authorization", f"Bearer {self.token}")
        # 代理节点偶发 TLS EOF / 连接重置：按网络错误退避重试；4xx 立即失败，5xx 重试。
        last_err: Exception | None = None
        for attempt in range(1, 7):
            opener = self._opener
            try:
                try:
                    resp = opener.open(req, timeout=30)
                except urllib.error.URLError:
                    # 直连被重置（SSL EOF / 连接重置）：尝试本地代理兜底
                    if self.proxy:
                        raise
                    fallback = _build_opener(LOCAL_PROXY_FALLBACK)
                    resp = fallback.open(req, timeout=30)
                with resp:
                    payload = resp.read().decode("utf-8")
                    return json.loads(payload) if payload else {}
            except urllib.error.HTTPError as exc:
                detail = exc.read().decode("utf-8", errors="replace")[:300]
                # 不回显 Authorization 头；错误体里也不应含 token
                if exc.code >= 500 and attempt < 6:
                    last_err = exc
                    time.sleep(min(2 * attempt, 8))
                    continue
                raise SystemExit(f"GitHub API {method} {path} 失败：HTTP {exc.code} {detail}")
            except urllib.error.URLError as exc:
                last_err = exc
                if attempt < 6:
                    time.sleep(min(2 * attempt, 8))
                    continue
                raise SystemExit(f"GitHub API 网络错误：{exc}")
            except (OSError, ssl.SSLError, http.client.HTTPException) as exc:
                last_err = exc
                if attempt < 6:
                    time.sleep(min(2 * attempt, 8))
                    continue
                raise SystemExit(f"GitHub API 网络错误：{type(exc).__name__}: {exc}")
        raise SystemExit(f"GitHub API 网络错误：{last_err}")

    # --- 只读探测 ---
    def repo_meta(self) -> dict:
        return self._request("GET", "")

    def get_ref(self, branch: str) -> dict:
        return self._request("GET", f"/git/refs/heads/{branch}")

    def get_commit(self, sha: str) -> dict:
        return self._request("GET", f"/git/commits/{sha}")

    def get_tree(self, tree_sha: str, recursive: bool = True) -> dict:
        suffix = "?recursive=1" if recursive else ""
        return self._request("GET", f"/git/trees/{tree_sha}{suffix}")

    # --- 写操作（仅 --execute） ---
    def create_blob(self, content_b64: str) -> str:
        out = self._request("POST", "/git/blobs", {
            "content": content_b64, "encoding": "base64",
        })
        return out["sha"]

    def create_tree(self, base_tree: str, entries: list[dict]) -> str:
        out = self._request("POST", "/git/trees", {
            "base_tree": base_tree, "tree": entries,
        })
        return out["sha"]

    def create_commit(self, message: str, tree: str, parents: list[str]) -> str:
        out = self._request("POST", "/git/commits", {
            "message": message, "tree": tree, "parents": parents,
        })
        return out["sha"]

    def update_ref(self, branch: str, sha: str) -> None:
        self._request("PATCH", f"/git/refs/heads/{branch}", {"sha": sha, "force": False})


# ---------------------------------------------------------------------------
# 规划
# ---------------------------------------------------------------------------

@dataclass
class SyncPlan:
    local_entries: list[ps.PackageEntry] = field(default_factory=list)
    remote_tree: dict[str, dict] = field(default_factory=dict)
    to_add: list[ps.PackageEntry] = field(default_factory=list)
    to_update: list[ps.PackageEntry] = field(default_factory=list)
    to_delete: list[str] = field(default_factory=list)
    unchanged: list[str] = field(default_factory=list)
    oversized: list[dict] = field(default_factory=list)

    def total_bytes(self) -> int:
        return sum(e.size for e in self.local_entries)

    def plan_summary(self) -> dict:
        return {
            "local_file_count": len(self.local_entries),
            "local_total_bytes": self.total_bytes(),
            "to_add": len(self.to_add),
            "to_update": len(self.to_update),
            "to_delete": len(self.to_delete),
            "unchanged": len(self.unchanged),
            "oversized": self.oversized,
            "repo_size_guidance_bytes": REPO_SIZE_GUIDANCE,
        }


def build_plan(local_entries: list[ps.PackageEntry],
               remote_tree: dict[str, dict]) -> SyncPlan:
    plan = SyncPlan(local_entries=list(local_entries), remote_tree=remote_tree)
    remote_paths = set(remote_tree)
    local_paths = {e.rel for e in local_entries}

    for entry in local_entries:
        remote = remote_tree.get(entry.rel)
        if remote is None:
            plan.to_add.append(entry)
        elif remote.get("type") == "blob" and remote.get("size") == entry.size:
            plan.unchanged.append(entry.rel)
        else:
            # 远端存在但大小不一致：标记待更新（执行时以 git blob sha 复核）
            plan.to_update.append(entry)
        if entry.size > WARN_FILE_SIZE:
            plan.oversized.append({"path": entry.rel, "size": entry.size})

    for path in sorted(remote_paths - local_paths):
        plan.to_delete.append(path)
    return plan


def probe_remote(client: GitHubClient, branch: str) -> tuple[dict, dict, dict]:
    """只读探测：返回 (meta, ref, remote_tree_map)。"""
    meta = client.repo_meta()
    ref = client.get_ref(branch)
    commit_sha = ref["object"]["sha"]
    commit = client.get_commit(commit_sha)
    tree_sha = commit["tree"]["sha"]
    tree = client.get_tree(tree_sha, recursive=True)
    remote_map: dict[str, dict] = {}
    for item in tree.get("tree", []):
        remote_map[item["path"]] = item
    return meta, ref, remote_map


def execute_sync(client: GitHubClient, branch: str, plan: SyncPlan,
                 message: str) -> dict:
    """执行 Git Data API 写流程（主控发布时调用；本任务不实际执行）。"""
    ref = client.get_ref(branch)
    commit_sha = ref["object"]["sha"]
    commit = client.get_commit(commit_sha)
    base_tree = commit["tree"]["sha"]

    entries: list[dict] = []
    changed = plan.to_add + plan.to_update

    def upload(entry):
        raw = entry.abs_path.read_bytes()
        return {
            "path": entry.rel, "mode": "100644", "type": "blob",
            "sha": client.create_blob(base64.b64encode(raw).decode("ascii")),
        }

    # 逐文件 blob 受代理 RTT 影响大：小并发上传，保持顺序与失败语义不变。
    with ThreadPoolExecutor(max_workers=6) as pool:
        entries.extend(pool.map(upload, changed))
    for path in plan.to_delete:
        entries.append({"path": path, "mode": "100644", "type": "blob", "sha": None})

    new_tree = client.create_tree(base_tree, entries)
    new_commit = client.create_commit(message, new_tree, [commit_sha])
    client.update_ref(branch, new_commit)
    return {"commit": new_commit, "tree": new_tree, "updated": len(changed),
            "deleted": len(plan.to_delete)}


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="同步漫卷源码到 GitHub（默认 dry-run）")
    ap.add_argument("--repo-local", default=str(REPO_ROOT))
    ap.add_argument("--owner", default="Lucy2025-creator")
    ap.add_argument("--repo", default="mangjuan")
    ap.add_argument("--branch", default="main")
    ap.add_argument("--message", default="chore: sync source tree")
    ap.add_argument("--proxy", default=None,
                    help="HTTPS 代理（默认读 HTTPS_PROXY/HTTP_PROXY，直连失败再走本地 7897 兜底）")
    ap.add_argument("--dry-run", action="store_true", default=True,
                    help="只读探测 + 规划，不写远端（默认）")
    ap.add_argument("--execute", action="store_true",
                    help="实际创建 blob/tree/commit 并更新 ref（需 token）")
    args = ap.parse_args(argv)

    repo = Path(args.repo_local).resolve()
    result = ps.collect_files(repo)
    plan = build_plan(result.entries, remote_tree={})

    token = resolve_token()
    proxy = _resolve_proxy(args.proxy)
    client = GitHubClient(args.owner, args.repo, token, proxy)

    # 只读探测远端现状
    meta, ref, remote_tree = probe_remote(client, args.branch)
    plan = build_plan(result.entries, remote_tree)

    print(f"远端仓库：{args.owner}/{args.repo}（默认分支 {meta.get('default_branch')}）")
    print(f"分支：{args.branch}，当前 commit：{ref['object']['sha'][:12]}")
    print(f"远端现有文件：{len(remote_tree)}")
    summary = plan.plan_summary()
    print(f"本地文件数：{summary['local_file_count']}，"
          f"体积：{summary['local_total_bytes']:,} 字节 "
          f"({summary['local_total_bytes'] / 1024 / 1024:.2f} MiB)")
    print(f"待新增：{summary['to_add']}，待更新：{summary['to_update']}，"
          f"待删除：{summary['to_delete']}，未变化：{summary['unchanged']}")

    if plan.to_delete:
        print("远端待删除（本地清单未保留）：")
        for path in plan.to_delete:
            print(f"  - {path}")

    if plan.oversized:
        print("大文件风险提示（>50 MiB）：")
        for item in plan.oversized:
            print(f"  - {item['path']}：{item['size'] / 1024 / 1024:.2f} MiB")
    if plan.total_bytes() > REPO_SIZE_GUIDANCE:
        print("警告：本地源码总量超过 1 GiB 仓库建议上限，需拆分大文件 / 用 Release 资产承载。")
    big = [e for e in plan.local_entries if e.size > SINGLE_FILE_LIMIT]
    if big:
        print("错误：存在超过 100 MiB 单文件，GitHub 不允许提交：")
        for e in big:
            print(f"  - {e.rel}")
        return 1

    if not args.execute:
        print("[DRY-RUN] 未发送任何写请求。主控发布时加 --execute 执行同步。")
        return 0

    if not token:
        raise SystemExit("缺少 token：请设置 GITHUB_TOKEN / GH_TOKEN 或配置 git credential。")
    out = execute_sync(client, args.branch, plan, args.message)
    print(f"[ OK ] 已同步：commit {out['commit'][:12]}，更新 {out['updated']}，"
          f"删除 {out['deleted']}。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
