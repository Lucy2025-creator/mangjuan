# 手机连不上电脑时的兜底：开一条 SSH 反向隧道（localhost.run），手机走公网 HTTPS 访问。
# 不需要管理员权限、不依赖同一 Wi-Fi，能绕过校园网 AP 隔离与 Windows 防火墙入站拦截。
# 用法：
#   pwsh -File mobile\tunnel.ps1        启动，打印 https://xxx.lhr.life 地址
#   pwsh -File mobile\tunnel.ps1 -Stop  关闭隧道，本地服务恢复只认局域网
param([switch]$Stop, [int]$Port = 8765)

$ErrorActionPreference = "Stop"
$root = "D:\Codex\Work\manga-novel-search"
$log = Join-Path $root "audit-loop\tunnel.log"
$pidFile = Join-Path $root "audit-loop\tunnel.pid"
$py = "C:\Users\Admir\AppData\Local\Programs\Python\Python312\python.exe"
$ssh = "C:\WINDOWS\System32\OpenSSH\ssh.exe"

function Stop-Tunnel {
  if (Test-Path $pidFile) {
    $old = Get-Content $pidFile | Select-Object -First 1
    if ($old) { Stop-Process -Id ([int]$old) -Force -ErrorAction SilentlyContinue }
    Remove-Item $pidFile -Force -ErrorAction SilentlyContinue
  }
}

function Start-LocalServer([string]$tunnelHost) {
  $conn = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
  if ($conn) { Stop-Process -Id $conn.OwningProcess -Force; Start-Sleep -Seconds 2 }
  if ($tunnelHost) { $env:MJ_PUBLIC_HOST = $tunnelHost; $env:MJ_ALLOW_TUNNEL = "1" }
  else { Remove-Item Env:MJ_PUBLIC_HOST -ErrorAction SilentlyContinue; Remove-Item Env:MJ_ALLOW_TUNNEL -ErrorAction SilentlyContinue }
  Start-Process -FilePath $py -ArgumentList "-X", "utf8", "-u", "server.py", "--port", "$Port" `
    -WorkingDirectory $root -WindowStyle Hidden `
    -RedirectStandardOutput "$root\audit-loop\s$Port.out" -RedirectStandardError "$root\audit-loop\s$Port.err"
  Start-Sleep -Seconds 3
}

if ($Stop) {
  Stop-Tunnel
  Start-LocalServer ""
  Write-Host "隧道已关闭，本地服务恢复为只接受 127.0.0.1 与私有网段。"
  exit 0
}

Stop-Tunnel
Start-LocalServer ""
if (Test-Path $log) { Remove-Item $log -Force }

Write-Host "建立 SSH 隧道（localhost.run）…"
$proc = Start-Process -FilePath $ssh `
  -ArgumentList "-o", "StrictHostKeyChecking=no", "-o", "ServerAliveInterval=20", "-o", "ExitOnForwardFailure=yes",
  "-R", "80:127.0.0.1:$Port", "nokey@localhost.run" `
  -PassThru -WindowStyle Hidden `
  -RedirectStandardOutput $log -RedirectStandardError "$log.err"
$proc.Id | Set-Content $pidFile

$url = $null
for ($i = 0; $i -lt 40 -and -not $url; $i++) {
  Start-Sleep -Milliseconds 1500
  foreach ($file in @($log, "$log.err")) {
    if (-not (Test-Path $file)) { continue }
    $hit = Select-String -Path $file -Pattern "(https://[a-z0-9-]+\.(?:lhr\.life|localhost\.run))" -AllMatches |
      ForEach-Object { $_.Matches } | Select-Object -Last 1
    if ($hit) { $url = $hit.Value; break }
  }
}
if (-not $url) { throw "没拿到隧道地址，看 audit-loop\tunnel.log 与 tunnel.log.err" }

$hostName = ([uri]$url).Host
Write-Host "隧道地址：$url"
Start-LocalServer $hostName

try {
  $r = Invoke-WebRequest "$url/health" -TimeoutSec 25 -UseBasicParsing
  Write-Host "自检 /health -> $($r.StatusCode) $($r.Content)"
} catch {
  Write-Host "自检失败（等 10 秒再刷新手机试试）：$($_.Exception.Message)"
}
Write-Host ""
Write-Host "手机 App 里点「地址」或长按顶栏，填：$url"
Write-Host "用完执行：pwsh -File mobile\tunnel.ps1 -Stop"
