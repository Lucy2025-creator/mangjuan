# 把仓库里的原版前端 / 后端 / 数据同步进 Android 工程
# 用法：powershell -File mobile\sync_app.ps1
# 原则：App 里只放副本，唯一的"改造"是 MJ_ROOT，由原版文件自身支持，不在这里打补丁。
$ErrorActionPreference = "Stop"
$repo = Split-Path -Parent $PSScriptRoot          # 仓库根
$py   = Join-Path $PSScriptRoot "pyapp\app\src\main\python"
$web  = Join-Path $PSScriptRoot "pyapp\app\src\main\assets\webroot"
$data = Join-Path $PSScriptRoot "pyapp\app\src\main\assets\data"

$modules = @(
  "server.py", "settings.py", "providers.py", "reading.py", "generic_reader.py", "translation.py",
  "translation_glossary.py", "translation_quality.py", "translation_policy.py",
  "chinese_comics.py", "webcomics.py", "mghcomics.py", "mangaworld.py", "mangataro.py",
  "weebcentral.py", "flamecomics.py", "globalcomix.py", "dm5_reader.py", "wpsites.py", "webbridge.py",
  "webview_bridge.py", "spa_bridge.py", "spa_sources.py", "ondevice_translation.py", "userdata.py", "merge.py", "mkzhan.py",
  "mangafamily.py", "network.py", "publisher_catalogs.py",
  "mangapill.py", "novelfull.py", "mangaread.py", "toonily.py", "tlsdirect.py",
  "biquge365.py", "wysc.py", "discovery.py", "mergedbooks.py", "legado.py", "source_health.py",
  "account.py", "season.py", "achievements.py", "engagement.py", "comick.py", "sourcepack.py", "reader2.py", "qrcodegen.py", "storage.py", "content_graph.py", "recommend_cache.py", "mtu_bridge.py", "mtu_service.py", "site_login.py", "feedback.py", "search_recall.py", "irule.py"
)
$pages = @(
  "index.html", "app.js", "style.css", "discover.js",
  "reader.html", "reader.js", "reader.css",
  "sources.html", "sources.js",
  "settings.html", "settings.js", "settings.css",
  "merge.html", "merge.js",
  "book.html", "book.js",
  "mobile-preview.html", "dock.js", "dock.css", "appearance.js", "appearance.css",
  "season.html", "season.js", "season.css",
  "achievements.js", "engagement.js", "share.js",
  "login.html", "login.js", "feedback.html", "feedback.js", "feedback.css"
)

foreach ($name in $modules) {
  Copy-Item (Join-Path $repo $name) (Join-Path $py $name) -Force
}
foreach ($name in $pages) {
  Copy-Item (Join-Path $repo $name) (Join-Path $web $name) -Force
}
# aapt 会把 .gz 解压改名，所以打包用 .gzdata，engine.start() 启动时还原
Copy-Item (Join-Path $repo "catalog.json.gz") (Join-Path $data "catalog.gzdata") -Force
Copy-Item (Join-Path $repo "publisher-catalogs.json.gz") (Join-Path $data "publisher-catalogs.gzdata") -Force
# 注意：app-manifest.json（内嵌快照）由 scripts/prepare_embedded_manifest.py 在构建期生成，
# sha256/size 按设计占位 null。这里不要盲拷外部发布清单覆盖它，否则会破坏内嵌快照契约。
foreach ($name in @("aliases.json", "audit-seeds.json", "sources-extra.json", "sources-extra-readable.json", "sources-directory.json", "manga-sources.json", "catalog-audit.summary.json", "source-confidence.json", "source-health.json", "source-quarantine.json", "source-quarantine-auto.json")) {
  if (Test-Path (Join-Path $repo $name)) {
    Copy-Item (Join-Path $repo $name) (Join-Path $data $name) -Force
  }
}
if (Test-Path (Join-Path $repo "source-packs")) {
  $packTarget = Join-Path $data "source-packs"
  if (Test-Path $packTarget) { Remove-Item $packTarget -Recurse -Force }
  Copy-Item (Join-Path $repo "source-packs") $packTarget -Recurse -Force
}
# 批量实测结果按需同步；没有跑过批量时不要阻塞构建。
$auditLatest = Join-Path $repo "source-audit-latest.json"
if (Test-Path $auditLatest) {
  Copy-Item $auditLatest (Join-Path $data "source-audit-latest.json") -Force
}
$auditHistory = Join-Path $repo "source-audit-history.json"
if (Test-Path $auditHistory) {
  Copy-Item $auditHistory (Join-Path $data "source-audit-history.json") -Force
}

$count = (Get-ChildItem $data -File | Measure-Object).Count
$size = [math]::Round((Get-ChildItem $web, $data -Recurse -File | Measure-Object Length -Sum).Sum / 1MB, 1)
Write-Host ("已同步 {0} 个后端模块、{1} 个页面、{2} 份数据（{3} MB）" -f $modules.Count, $pages.Count, $count, $size)

# 同步后哈希核对：后端模块 / 前端页面属代码镜像，必须一致；不一致直接列出便于排查。
$mismatch = @()
foreach ($name in $modules) {
  $src = Join-Path $repo $name; $dst = Join-Path $py $name
  if ((Test-Path $src) -and (Test-Path $dst)) {
    if ((Get-FileHash $src -Algorithm SHA256).Hash -ne (Get-FileHash $dst -Algorithm SHA256).Hash) { $mismatch += "python/$name" }
  }
}
foreach ($name in $pages) {
  $src = Join-Path $repo $name; $dst = Join-Path $web $name
  if ((Test-Path $src) -and (Test-Path $dst)) {
    if ((Get-FileHash $src -Algorithm SHA256).Hash -ne (Get-FileHash $dst -Algorithm SHA256).Hash) { $mismatch += "webroot/$name" }
  }
}
if ($mismatch.Count -gt 0) {
  Write-Warning ("代码镜像哈希不一致：{0}" -f ($mismatch -join ", "))
} else {
  Write-Host "代码模块与页面镜像哈希一致。"
}



