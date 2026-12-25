<#
.SYNOPSIS
    漫卷 Android 发布 APK 构建包装脚本（复用现有 Gradle/Chaquopy 流程）。

.DESCRIPTION
    本脚本只做构建编排，不修改 build.gradle 版本号、不改 app / 服务端代码、不发布。
    它负责：
      1. 固定 JDK 17 / Android SDK 34 / Gradle 8.7 / Gradle User Home 路径；
      2. 清除所有 PYTHON* 构建环境污染变量，显式设置 MANGJUAN_BUILD_PYTHON；
      3. 调用现有 Gradle 流程 assembleRelease；
      4. 把产物 app-release.apk 复制为 mobile/mangjuan-<versionName>.apk；
      5. 可选调用 scripts/verify_release_artifacts.py 校验版本 / 签名证书指纹 /
         内嵌资产 / dex 类 / 清单 URL·大小·SHA-256 一致性。

    签名：沿用 build.gradle 中既有 debug 证书（mobile/tools/debug.keystore，
    CN=Mangjuan）。本脚本不会更换证书、不会重新签名已发布的旧 APK；
    更换发布证书会破坏已安装版本的覆盖升级，必须在稳定版发布前单独评估。

.PARAMETER Repo
    仓库根目录，默认按脚本位置推断（scripts/ 的上一级）。

.PARAMETER PythonExe
    构建用 Python 解释器（Chaquopy buildPython），默认本机 Python312。

.PARAMETER OutputApk
    产物输出路径；默认 mobile/mangjuan-<versionName>.apk。

.PARAMETER SkipVerify
    跳过构建后的产物校验。

.PARAMETER NoClean
    构建前不删除 app/build 目录（默认清理，保证产物来自干净环境）。

.PARAMETER GradleTask
    Gradle 任务，默认 assembleRelease。

.PARAMETER SkipPrepare
    跳过打包前的内嵌快照清单同步（prepare_embedded_manifest.py）。

.PARAMETER StrictVerify
    产物校验使用 --strict：WARN 也判失败（默认非 strict，WARN 不阻断）。

.PARAMETER ProdChannel
    构建独立 prod 渠道：注入 MANGJUAN_PROD_CHANNEL，applicationId 加 .prod 后缀，
    产物名 .prod.apk；不覆盖 alpha 正式 APK，也不与 alpha 旧包同包名换证书冲突。

.EXAMPLE
    pwsh scripts/build_release_apk.ps1
    pwsh scripts/build_release_apk.ps1 -SkipVerify -NoClean
    pwsh scripts/build_release_apk.ps1 -StrictVerify
    pwsh scripts/build_release_apk.ps1 -ProdChannel -OutputApk <audit-evidence>\mangjuan-prod.apk
#>

param(
    [string]$Repo = "",
    [string]$PythonExe = "C:\Users\Admir\AppData\Local\Programs\Python\Python312\python.exe",
    [string]$OutputApk = "",
    [switch]$SkipVerify,
    [switch]$SkipPrepare,
    [switch]$StrictVerify,
    [switch]$NoClean,
    [switch]$ProdChannel,
    [string]$GradleTask = "assembleRelease",
    [string]$CertSha256 = "04b5c519374a17881c1089f7db287da615f8dad04f78c857d3f49c225b6eb8ed"
)

$ErrorActionPreference = "Stop"

if (-not $Repo) {
    $Repo = Split-Path -Parent $PSScriptRoot
}
$Repo = (Resolve-Path -LiteralPath $Repo).Path

$tools      = Join-Path $Repo "mobile\tools"
$jdkHome    = Join-Path $tools "jdk17\jdk-17.0.13+11"
$sdkHome    = Join-Path $tools "android-sdk"
$gradleHome = Join-Path $tools "gradle-home"
$gradleBat  = Join-Path $tools "gradle\gradle-8.7\bin\gradle.bat"
$pyappDir   = Join-Path $Repo "mobile\pyapp"
$apkSource  = Join-Path $pyappDir "app\build\outputs\apk\release\app-release.apk"
$verifyPy    = Join-Path $Repo "scripts\verify_release_artifacts.py"
$preparePy   = Join-Path $Repo "scripts\prepare_embedded_manifest.py"

# --- 0. 前置检查 -----------------------------------------------------------
foreach ($p in @($jdkHome, $sdkHome, $gradleBat, $pyappDir)) {
    if (-not (Test-Path -LiteralPath $p)) {
        throw "缺少构建依赖：$p"
    }
}
$javaExe = Join-Path $jdkHome "bin\java.exe"
if (-not (Test-Path -LiteralPath $javaExe)) {
    throw "JDK 缺少 java.exe：$javaExe"
}
if (-not (Test-Path -LiteralPath $PythonExe)) {
    throw "构建用 Python 不存在：$PythonExe"
}
if (-not (Test-Path -LiteralPath $verifyPy)) {
    throw "校验脚本不存在：$verifyPy"
}

# 从 build.gradle 读取版本号（仅用于产物命名，不修改版本号）
$gradleFile = Join-Path $pyappDir "app\build.gradle"
$gradleText = Get-Content -LiteralPath $gradleFile -Raw
$versionCode = $null
$versionName = $null
if ($gradleText -match "versionCode\s+(\d+)") { $versionCode = [int]$Matches[1] }
if ($gradleText -match 'versionName\s+"([^"]+)"') { $versionName = $Matches[1] }
if (-not $versionCode -or -not $versionName) {
    throw "无法从 build.gradle 解析 versionCode / versionName（脚本不负责改版本号）"
}
Write-Host "== 版本（来自 build.gradle）: versionCode=$versionCode versionName=$versionName"

if ($ProdChannel) {
    $env:MANGJUAN_PROD_CHANNEL = "prod"
    $apkExt = ".prod.apk"
} else {
    $apkExt = ".apk"
}
if (-not $OutputApk) {
    $OutputApk = Join-Path $Repo ("mobile\mangjuan-{0}{1}" -f $versionName, $apkExt)
}

# --- 0.5 签名模式前置判定（不伪造 keystore，不读取/回显口令） ------------------
# 口径与 build.gradle signingConfigs.release 一致：
#   MANGJUAN_KEYSTORE_PATH 非空且文件在位 -> external-release（env 注入正式证书）
#   否则 -> alpha-debug-fallback（回退 pinned debug.keystore，非生产签名）
$ksPath = $env:MANGJUAN_KEYSTORE_PATH
$signingMode = "alpha-debug-fallback"
$signingKeystore = "mobile/tools/debug.keystore"
if ($ksPath -and $ksPath.Trim()) {
    if (-not (Test-Path -LiteralPath $ksPath)) {
        throw "外部正式 keystore 已配置但文件不存在：$ksPath（请更正 MANGJUAN_KEYSTORE_PATH，" +
              "或清除该环境变量以回退 alpha debug 证书；不要伪造/提交正式 keystore）"
    }
    if (-not $env:MANGJUAN_STORE_PASSWORD -or -not $env:MANGJUAN_KEY_PASSWORD) {
        throw "外部正式 keystore 路径已注入，但 MANGJUAN_STORE_PASSWORD / MANGJUAN_KEY_PASSWORD 缺失；" +
              "请补齐环境变量，或清除 MANGJUAN_KEYSTORE_PATH 回退 alpha debug 证书"
    }
    $signingMode = "external-release"
    $signingKeystore = $ksPath
}
if ($signingMode -eq "external-release") {
    Write-Host "== 签名: 外部正式 keystore（env 注入，口令不进仓库）"
} else {
    Write-Host "== 签名: 回退 alpha debug 证书（pinned debug.keystore；非生产签名，alpha 周期可覆盖升级）"
}

# --- 1. 固定构建环境，清理 PYTHON* 污染 ------------------------------------
$env:JAVA_HOME          = $jdkHome
$env:ANDROID_HOME       = $sdkHome
$env:ANDROID_SDK_ROOT   = $sdkHome
$env:GRADLE_USER_HOME   = $gradleHome
$env:MANGJUAN_BUILD_PYTHON = $PythonExe

# 清除所有 PYTHON* 变量，避免本机 Python 环境污染 Chaquopy 打包环境
Get-ChildItem Env: | Where-Object { $_.Name -like "PYTHON*" } | ForEach-Object {
    Remove-Item "Env:$($_.Name)" -ErrorAction SilentlyContinue
}
$env:Path = "$jdkHome\bin;$sdkHome\platform-tools;" + $env:Path

# --- 1.5 内嵌快照清单同步（打包前） ----------------------------------------
# 把 assets/data/app-manifest.json 同步为当前构建版本；自身 sha256/size 按设计占位 null，
# 不写最终 APK 产物哈希（循环依赖）。生产签名 keystore 经环境变量注入，见 RELEASE_SIGNING.md。
if (-not $SkipPrepare) {
    if (-not (Test-Path -LiteralPath $preparePy)) {
        throw "内嵌快照同步脚本不存在：$preparePy"
    }
    Write-Host "== 同步内嵌快照清单: $PythonExe $preparePy --repo $Repo"
    & $PythonExe $preparePy --repo $Repo
    if ($LASTEXITCODE -ne 0) {
        throw "内嵌快照清单同步失败，退出码 $LASTEXITCODE"
    }
}

# --- 2. 干净构建 -----------------------------------------------------------
if (-not $NoClean) {
    $buildDir = Join-Path $pyappDir "app\build"
    if (Test-Path -LiteralPath $buildDir) {
        Remove-Item -LiteralPath $buildDir -Recurse -Force
    }
}

Set-Location $pyappDir
Write-Host "== Gradle 任务: $GradleTask (--no-daemon --max-workers=1)"
& $gradleBat --no-daemon --max-workers=1 $GradleTask
$code = $LASTEXITCODE
if ($code -ne 0) {
    throw "Gradle 构建失败，退出码 $code"
}

# --- 3. 收集产物 -----------------------------------------------------------
if (-not (Test-Path -LiteralPath $apkSource)) {
    throw "构建完成但未找到产物：$apkSource"
}
Copy-Item -LiteralPath $apkSource -Destination $OutputApk -Force
$apkItem = Get-Item -LiteralPath $OutputApk
$sha = (Get-FileHash -LiteralPath $OutputApk -Algorithm SHA256).Hash.ToLower()
Write-Host "== 产物: $($apkItem.FullName)"
Write-Host ("== 大小: {0:N0} bytes    SHA-256: {1}" -f $apkItem.Length, $sha)

# --- 4. 可选产物校验 -------------------------------------------------------
$certSha256 = ""
if (-not $SkipVerify) {
    if (-not (Test-Path -LiteralPath $verifyPy)) {
        throw "校验脚本不存在：$verifyPy"
    }
    $manifest = Join-Path $Repo "app-manifest.json"
    $verifyJson = [System.IO.Path]::ChangeExtension($OutputApk, ".verify.json")
    $verifyArgs = @(
        $verifyPy,
        "--apk", $OutputApk,
        "--repo", $Repo,
        "--json", $verifyJson
    )
    # 仅回退 alpha debug 时 pin 当前 pinned 调试证书；外部正式证书不 pin 调试指纹，
    # 其连续性以发布清单 / 正式证书指纹为准（见 RELEASE_SIGNING.md 第 5 节）。
    if ($signingMode -eq "alpha-debug-fallback" -and $CertSha256) {
        $verifyArgs += @("--pin-cert-sha256", $CertSha256)
    }
    if ($ProdChannel) {
        # prod 渠道硬约束：不得回退 / 误用 alpha 调试证书；校验脚本据此拒绝 pinned 调试证书。
        $verifyArgs += "--prod-channel"
    }
    if ($StrictVerify) {
        $verifyArgs += "--strict"
    }
    if (Test-Path -LiteralPath $manifest) {
        $verifyArgs += @("--manifest", $manifest)
    }
    Write-Host "== 运行产物校验: $PythonExe $($verifyArgs -join ' ')"
    & $PythonExe @verifyArgs
    if ($LASTEXITCODE -ne 0) {
        throw "产物校验未通过（退出码 $LASTEXITCODE）"
    }
    # 从校验 JSON 回读签名证书 SHA-256，写入产物旁的签名元数据（不含口令）。
    try {
        $verify = Get-Content -LiteralPath $verifyJson -Raw | ConvertFrom-Json
        foreach ($r in $verify.results) {
            if ($r.check -eq "APK 签名校验" -and $r.detail -match "SHA-256=([0-9a-f]{64})") {
                $certSha256 = $Matches[1]
            }
        }
    } catch {
        Write-Host "== 警告: 未能从校验结果回读证书指纹（$($_.Exception.Message)）"
    }
}

# --- 5. 产物签名元数据（signing.json，不含口令/密钥） ------------------------
$signingMeta = [ordered]@{
    versionCode    = $versionCode
    versionName    = $versionName
    signingMode    = $signingMode
    prodChannel    = [bool]$ProdChannel
    keystore       = $signingKeystore
    certSha256     = $certSha256
    note           = if ($ProdChannel) {
        "prod 渠道包（独立 applicationId 后缀 .prod）；外部正式 keystore 经环境变量注入，" +
        "与 alpha 旧包并存、不可被旧包覆盖升级；证书连续性以正式发布清单为准。"
    } elseif ($signingMode -eq "external-release") {
        "外部正式 keystore 经环境变量注入；证书连续性以正式发布清单为准。"
    } else {
        "未注入外部正式 keystore，本包回退 pinned debug.keystore（非生产签名）；" +
        "稳定版前须按 docs/RELEASE_SIGNING.md 第 5 节完成正式密钥迁移。"
    }
}
$signingJson = [System.IO.Path]::ChangeExtension($OutputApk, ".signing.json")
$signingMeta | ConvertTo-Json -Depth 3 | Set-Content -LiteralPath $signingJson -Encoding UTF8
Write-Host "== 签名元数据: $signingJson（mode=$signingMode）"

Write-Host "== 完成: $OutputApk"
