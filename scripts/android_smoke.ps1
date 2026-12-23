<#
.SYNOPSIS
    漫卷 Android 模拟器/真机自动化冒烟脚本（5.0.0-alpha.11 起纳入回归）。

.DESCRIPTION
    封装一条可复现的设备冒烟链路：
      1. 安装（可选）临时 debug APK 并清数据首启；
      2. 等待本机引擎就绪（经 adb forward 探测 127.0.0.1:8765，Host 头还原为本机端口）；
      3. 版本号回读（dumpsys package）；
      4. 扫描 logcat：0 条 FATAL EXCEPTION / AndroidRuntime 致命崩溃；
      5. 点击底部 Dock「我的」，截图 + uiautomator dump 校验文本；
      6. 返回键测试：按一次返回键，记录前台 Activity / 进程是否存活，不崩溃；
      7. 结果落 JSON（含截图、日志、UI 转储路径与各步骤 pass/fail）。

    仅做只读 UI 探测与返回键行为记录；不打开来源站、不触发翻译/下载。
    支持参数指定设备序列号 / APK / 转发端口，便于接入真机。

.PARAMETER Device
    adb 设备序列号（adb devices 列出的 serial）；模拟器默认 emulator-5556。

.PARAMETER Apk
    待安装 APK 路径。留空且 -SkipInstall 未指定时，尝试使用 pyapp 内置 debug 产物
    mobile\pyapp\app\build\outputs\apk\debug\app-debug.apk。

.PARAMETER Package
    应用包名，默认 com.mangjuan.reader。

.PARAMETER ForwardPort
    主机侧 adb forward 端口（设备内固定 127.0.0.1:8765）；默认 18765。

.PARAMETER EngineTimeoutSec
    等待引擎就绪上限（秒），默认 60。

.PARAMETER OutputDir
    证据输出目录（截图 / logcat / UI XML / 结果 JSON）；默认
    audit-loop\work-5.0.0-alpha.11\android-reader\evidence\smoke-<时间戳>。

.PARAMETER OutputJson
    结果 JSON 路径；默认写入 OutputDir\smoke-result.json。

.PARAMETER Adb
    adb 可执行文件路径；默认 D:\DSH\android-verify-tools\sdk\platform-tools\adb.exe。

.PARAMETER SkipInstall
    跳过安装（设备上已装包，仅清数据首启冒烟）。

.PARAMETER TapMineX / TapMineY
    「我的」Dock 触点物理坐标（720×1280 基准：600,1195）。

.EXAMPLE
    pwsh scripts/android_smoke.ps1 -Device emulator-5556
    pwsh scripts/android_smoke.ps1 -Device emulator-5556 -Apk mobile\pyapp\app\build\outputs\apk\debug\app-debug.apk
    pwsh scripts/android_smoke.ps1 -Device ZX12345678 -SkipInstall -OutputDir evidence\smoke-real
#>

param(
    [string]$Device = "emulator-5556",
    [string]$Apk = "",
    [string]$Package = "com.mangjuan.reader",
    [int]$ForwardPort = 18765,
    [int]$EngineTimeoutSec = 60,
    [string]$OutputDir = "",
    [string]$OutputJson = "",
    [string]$Adb = "D:\DSH\android-verify-tools\sdk\platform-tools\adb.exe",
    [switch]$SkipInstall,
    [int]$TapMineX = 600,
    [int]$TapMineY = 1195
)

$ErrorActionPreference = "Continue"
$Repo = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$Curl = "C:\Windows\System32\curl.exe"

if (-not $OutputDir) {
    $stamp = Get-Date -Format "yyyyMMdd-HHmmss"
    $OutputDir = Join-Path $Repo "audit-loop\work-5.0.0-alpha.11\android-reader\evidence\smoke-$stamp"
}
New-Item -ItemType Directory -Force -Path $OutputDir | Out-Null
if (-not $OutputJson) { $OutputJson = Join-Path $OutputDir "smoke-result.json" }

$script:Steps = [ordered]@{}
function Add-Step($name, $pass, $detail) {
    $script:Steps[$name] = [ordered]@{ pass = [bool]$pass; detail = "$detail" }
}

# 注意：adb 开关参数必须以数组元素传入（@(...)），避免 PowerShell 把 -d/-v 等
# 当成函数形参吞掉；值参再跟位置形参。
function Adb {
    param([Parameter(ValueFromRemainingArguments = $true)][string[]]$AdbArgs)
    & $Adb -s $Device @AdbArgs
}

function Shot($name) {
    $remote = "/sdcard/$name.png"
    Adb @("shell", "screencap -p $remote") | Out-Null
    $local = Join-Path $OutputDir "$name.png"
    Adb @("pull", $remote, $local) | Out-Null
    Adb @("shell", "rm -f $remote") | Out-Null
    return $local
}

function Get-ResumedActivity() {
    $lines = Adb @("shell", "dumpsys activity activities") 2>&1 |
        Select-String "topResumedActivity|ResumedActivity:" | Select-Object -First 1
    return ($lines -join " ")
}

function Test-ProcessAlive() {
    $pidOut = Adb @("shell", "pidof $Package") 2>&1
    return -not [string]::IsNullOrWhiteSpace(("$pidOut").Trim())
}

# ---- 结果骨架 ----
$result = [ordered]@{
    device       = $Device
    package      = $Package
    apk          = $Apk
    forward_port = $ForwardPort
    started_at   = (Get-Date).ToString("s")
    screenshots  = @()
    logcat       = ""
    ui_dump      = ""
    steps        = $null
    pass         = $false
}

if (-not (Test-Path $Adb)) { throw "adb 不存在：$Adb" }
if (-not (Test-Path $Curl)) { $Curl = "curl.exe" }

# ---- 0. 设备连接 ----
$devices = & $Adb devices | Out-String
if (-not $devices.Contains($Device)) {
    Add-Step "device-connected" $false "未在 adb devices 中找到 $Device`n$devices"
    $result.steps = $script:Steps
    $result.pass = $false
    $result | ConvertTo-Json -Depth 6 | Set-Content $OutputJson -Encoding utf8NoBOM
    throw "设备 $Device 未连接"
}
$model = (Adb @("shell", "getprop ro.product.model") | Out-String).Trim()
Add-Step "device-connected" $true $model

# ---- 1. 安装 / 清数据首启 ----
if (-not $SkipInstall) {
    if (-not $Apk) {
        $candidate = Join-Path $Repo "mobile\pyapp\app\build\outputs\apk\debug\app-debug.apk"
        if (Test-Path $candidate) { $Apk = $candidate }
    }
    if ($Apk -and (Test-Path $Apk)) {
        Write-Host "[smoke] install $Apk"
        # 先卸载残留包，避免旧签名/数据导致覆盖安装失败；首启前再清一次数据。
        Adb @("uninstall", $Package) 2>&1 | Out-Null
        $install = Adb @("install", "-r", $Apk) 2>&1
        $result.apk = $Apk
        Add-Step "install" ($install -match "Success") ($install -join " ")
        Adb @("shell", "pm clear $Package") | Out-Null
    } else {
        Add-Step "install" $false "未提供可用 APK：$Apk"
    }
} else {
    Add-Step "install" $true "SkipInstall：沿用设备已装包"
}

# 清数据（首启）
Adb @("shell", "pm clear $Package") | Out-Null
Adb @("logcat", "-c") | Out-Null

Write-Host "[smoke] start $Package"
Adb @("shell", "am start -W -n $Package/.MainActivity") | Out-Null

# ---- 2. 等待引擎就绪 ----
Adb @("forward", "tcp:$ForwardPort", "tcp:8765") 2>&1 | Out-Null
$ready = $false
$readySource = ""
$deadline = (Get-Date).AddSeconds($EngineTimeoutSec)
while ((Get-Date) -lt $deadline) {
    Start-Sleep -Seconds 2
    try {
        # Host 头还原为设备内端口 8765，绕过本地 Host 白名单对转发端口的 403。
        $probe = & $Curl -sS --max-time 5 -H "Host: 127.0.0.1:8765" `
            "http://127.0.0.1:$ForwardPort/api/app-version" 2>&1
        if ("$probe".Length -gt 5) { $ready = $true; $readySource = "http:/api/app-version"; break }
    } catch { }
    $mark = Adb @("logcat", "-d") 2>&1 | Select-String "原版引擎已就绪" | Select-Object -Last 1
    if ($mark) { $ready = $true; $readySource = "logcat-marker"; break }
}
Add-Step "engine-ready" $ready "source=$readySource waited=${EngineTimeoutSec}s"

# ---- 3. 版本回读 ----
$pkgDump = Adb @("shell", "dumpsys package $Package") 2>&1
$verLine = ($pkgDump | Select-String "versionCode|versionName" | Select-Object -First 2) -join " | "
$result.version = "$verLine"
Add-Step "version-readback" (-not [string]::IsNullOrWhiteSpace($verLine)) $verLine

# ---- 4. 致命崩溃扫描 ----
Start-Sleep -Seconds 3
$logcatRaw = Adb @("logcat", "-d", "-v", "time") 2>&1
$logPath = Join-Path $OutputDir "smoke-logcat.txt"
$logcatRaw | Set-Content $logPath -Encoding utf8NoBOM
$result.logcat = $logPath
$fatal = @($logcatRaw | Select-String "FATAL EXCEPTION|AndroidRuntime.*FATAL|signal \(SIGSEGV|SIGABRT")
Add-Step "no-fatal" ($fatal.Count -eq 0) "fatal_count=$($fatal.Count)"
$result.fatal_count = $fatal.Count

# ---- 5. 点击「我的」----
Adb @("shell", "input tap $TapMineX $TapMineY") | Out-Null
Start-Sleep -Seconds 5
$mineShot = Shot "smoke-mine"
$result.screenshots += $mineShot
$uiXml = Join-Path $OutputDir "smoke-mine-ui.xml"
Adb @("shell", "uiautomator dump /sdcard/smoke-mine-ui.xml") | Out-Null
Adb @("pull", "/sdcard/smoke-mine-ui.xml", $uiXml) | Out-Null
Adb @("shell", "rm -f /sdcard/smoke-mine-ui.xml") | Out-Null
$result.ui_dump = $uiXml
$uiText = Get-Content $uiXml -Raw -ErrorAction SilentlyContinue
$mineCheck = ($uiText -match "我的|首页|书架|聚合|设置")
Add-Step "mine-screen-text" [bool]$mineCheck "UI dump 含 Dock 标签"

# ---- 6. 返回键测试 ----
$before = Get-ResumedActivity
Adb @("shell", "input keyevent 4") | Out-Null
Start-Sleep -Seconds 2
$after = Get-ResumedActivity
$alive = Test-ProcessAlive
Add-Step "back-key-alive" $alive "before=[$before] after=[$after] alive=$alive"
$backShot = Shot "smoke-after-back"
$result.screenshots += $backShot

# ---- 7. 汇总 ----
$result.steps = $script:Steps
$critical = @("device-connected", "engine-ready", "version-readback", "no-fatal", "mine-screen-text", "back-key-alive")
$result.pass = $true
foreach ($s in $critical) {
    if (-not $script:Steps[$s].pass) { $result.pass = $false }
}
$result.finished_at = (Get-Date).ToString("s")

$result | ConvertTo-Json -Depth 6 | Set-Content $OutputJson -Encoding utf8NoBOM
Write-Host "[smoke] result: $OutputJson"
Write-Host ($result | ConvertTo-Json -Depth 6)

# 退出码：关键步骤全过为 0，否则 1
if ($result.pass) { exit 0 } else { exit 1 }
