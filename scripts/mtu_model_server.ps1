# -*- coding: utf-8 -*-
# mtu_model_server.ps1 — 以项目受控模型目录（models\ollama）启动本机 Ollama 服务。
#
# 用途：
#   - 把 Ollama 模型根目录固定到仓库内的 models\ollama，不再依赖 C:\Users\<user>\.ollama
#     的隐藏状态；离线缓存（blobs / manifests）全部落在项目可控目录。
#   - 支持离线启动：加 -Offline 时标记 OLLAMA_OFFLINE=1，serve 仅从本地目录加载，
#     不向注册表发起任何拉取；联网拉取模型时请不要加 -Offline。
#
# 环境变量：
#   MANGJUAN_OLLAMA_MODELS  覆盖模型根目录（缺省 <repo>\models\ollama）
#   OLLAMA_BIN              覆盖 ollama 可执行文件路径
#   HTTP_PROXY / HTTPS_PROXY 拉取模型所需代理（仅联网 pull 时设置）
#
# 示例：
#   .\scripts\mtu_model_server.ps1                # 联网可用，从项目目录加载
#   .\scripts\mtu_model_server.ps1 -Offline       # 离线，仅加载本地已缓存模型
#   .\scripts\mtu_model_server.ps1 -Port 11434
param(
    [switch]$Offline,
    [string]$HostName = "127.0.0.1",
    [int]$Port = 11434
)

$ErrorActionPreference = "Stop"

$RepoRoot = Split-Path -Parent $PSScriptRoot
$ModelRoot = if ($env:MANGJUAN_OLLAMA_MODELS) { $env:MANGJUAN_OLLAMA_MODELS } `
             else { Join-Path $RepoRoot "models\ollama" }

New-Item -ItemType Directory -Force -Path $ModelRoot | Out-Null
$env:OLLAMA_MODELS = $ModelRoot
$env:OLLAMA_HOST = "{0}:{1}" -f $HostName, $Port
if ($Offline) {
    $env:OLLAMA_OFFLINE = "1"
}

# 定位 ollama 可执行文件：显式环境变量 > 常见安装路径 > PATH。
$exe = $env:OLLAMA_BIN
if (-not $exe -or -not (Test-Path $exe)) {
    $candidates = @(
        (Join-Path $env:LOCALAPPDATA "Programs\Ollama\ollama.exe"),
        "C:\Users\Admir\AppData\Local\Programs\Ollama\ollama.exe",
        "C:\Program Files\Ollama\ollama.exe"
    )
    foreach ($c in $candidates) {
        if (Test-Path $c) { $exe = $c; break }
    }
}
if (-not $exe) {
    $cmd = Get-Command ollama.exe -ErrorAction SilentlyContinue
    if ($cmd) { $exe = $cmd.Source }
}
if (-not $exe) {
    Write-Error "未找到 ollama.exe：请设置 OLLAMA_BIN 或把 Ollama 加入 PATH。"
    exit 1
}

Write-Host "[mtu_model_server] OLLAMA_MODELS = $ModelRoot"
Write-Host "[mtu_model_server] OLLAMA_HOST   = $($env:OLLAMA_HOST)"
Write-Host "[mtu_model_server] Offline       = $([bool]$Offline)"
Write-Host "[mtu_model_server] ollama        = $exe"

& $exe serve
