# 发布更新：生成清单，可选拷到托管目录，可选直接发到 GitHub Release。
#
# 用法（GitHub 自更新，一步到位）：
#   pwsh mobile/publish_update.ps1 -GitHub "你的用户名/仓库名" -Token "ghp_xxx" -Changelog "本次更新说明"
# 用法（自建托管）：
#   pwsh mobile/publish_update.ps1 -ApkUrl "https://你的域名/mangjuan.apk" -HostDir "D:\hosting"
#
# Token 只需一次（repo 权限），也可以先设 $env:GITHUB_TOKEN 再省略 -Token。
param(
    [string]$ApkUrl = "",
    [string]$Changelog = "",
    [string]$HostDir = "",
    [int]$VersionCode = 0,
    [string]$VersionName = "",
    [string]$ApkPath = "",
    [string]$GitHub = "",
    [string]$Token = ""
)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
if (-not $ApkPath) { $ApkPath = Join-Path $root "mobile\pyapp\app\build\outputs\apk\debug\app-debug.apk" }
if (-not (Test-Path -LiteralPath $ApkPath)) { throw "找不到 APK：$ApkPath（先 gradle assembleDebug）" }

$gradle = Get-Content -LiteralPath (Join-Path $root "mobile\pyapp\app\build.gradle") -Raw
if ($VersionCode -le 0) {
    if ($gradle -match 'versionCode\s+(\d+)') { $VersionCode = [int]$Matches[1] } else { throw "无法从 build.gradle 读 versionCode" }
}
if (-not $VersionName) {
    if ($gradle -match 'versionName\s+"([^"]+)"') { $VersionName = $Matches[1] } else { $VersionName = "$VersionCode" }
}

$sha = (Get-FileHash -LiteralPath $ApkPath -Algorithm SHA256).Hash.ToLower()
$size = (Get-Item -LiteralPath $ApkPath).Length
$tag = if ($VersionName.StartsWith("v")) { $VersionName } else { "v$VersionName" }
$apkName = "mangjuan-$VersionName.apk"

# ---------------------------------------------------------------- GitHub Release
if ($GitHub) {
    if (-not $Token) { $Token = $env:GITHUB_TOKEN }
    if (-not $Token) { throw "发 GitHub Release 需要 -Token（repo 权限）或环境变量 GITHUB_TOKEN" }
    $api = "https://api.github.com/repos/$GitHub"
    $headers = @{
        Authorization          = "Bearer $Token"
        Accept                 = "application/vnd.github+json"
        "X-GitHub-Api-Version" = "2022-11-28"
        "User-Agent"           = "mangjuan-publish"
    }
    $body = @{ tag_name = $tag; name = "漫卷 $VersionName"; body = $Changelog; draft = $false; prerelease = $false } | ConvertTo-Json
    try {
        $release = Invoke-RestMethod -Uri "$api/releases" -Method Post -Headers $headers -Body $body -ContentType "application/json"
        Write-Host "已创建 Release：$($release.html_url)"
    } catch {
        $release = Invoke-RestMethod -Uri "$api/releases/tags/$tag" -Headers $headers
        Write-Host "复用已有 Release：$($release.html_url)"
    }
    $uploadUrl = ($release.upload_url -replace '\{.*\}', '') + "?name=$apkName"
    $bytes = [IO.File]::ReadAllBytes($ApkPath)
    $upload = Invoke-RestMethod -Uri $uploadUrl -Method Post -Headers $headers `
        -ContentType "application/vnd.android.package-archive" -Body $bytes
    Write-Host "已上传资产：$($upload.browser_download_url)"
    $ApkUrl = $upload.browser_download_url
    Write-Host ""
    Write-Host "在 App「设置 → 应用更新」里把 GitHub 仓库填成：$GitHub"
}

# ---------------------------------------------------------------- 清单
$manifest = [ordered]@{
    versionCode = $VersionCode
    versionName = $VersionName
    apkUrl      = $ApkUrl
    sha256      = $sha
    size        = $size
    changelog   = $Changelog
    published   = (Get-Date).ToString("yyyy-MM-dd HH:mm:ss")
}
$json = $manifest | ConvertTo-Json -Depth 4
$manifestPath = Join-Path $root "app-manifest.json"
[IO.File]::WriteAllText($manifestPath, $json, (New-Object Text.UTF8Encoding($false)))
Write-Host "已生成清单：$manifestPath"

if ($HostDir) {
    if (-not (Test-Path -LiteralPath $HostDir)) { New-Item -ItemType Directory -Path $HostDir -Force | Out-Null }
    Copy-Item -LiteralPath $ApkPath -Destination (Join-Path $HostDir "mangjuan.apk") -Force
    [IO.File]::WriteAllText((Join-Path $HostDir "manifest.json"), $json, (New-Object Text.UTF8Encoding($false)))
    Write-Host "已拷贝 APK 与 manifest.json 到托管目录：$HostDir"
}
if (-not $GitHub -and -not $HostDir) {
    Write-Host "提示：加 -GitHub owner/repo -Token xxx 可直接发 Release；App 里填同一个 owner/repo 即可自动更新。"
}
