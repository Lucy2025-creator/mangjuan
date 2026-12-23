# 一次性环境准备：解压便携 JDK 与 Android cmdline-tools，装 build-tools/platform。
# 用法：pwsh -File mobile\setup-sdk.ps1
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$tools = Join-Path $root 'tools'
$sdk = Join-Path $tools 'android-sdk'
$jdkDir = Join-Path $tools 'jdk'

function Test-Zip([string]$path) {
  if (-not (Test-Path $path)) { return $false }
  try {
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $zip = [System.IO.Compression.ZipFile]::OpenRead($path)
    $count = $zip.Entries.Count
    $zip.Dispose()
    return $count -gt 0
  } catch { return $false }
}

if (-not (Test-Path (Join-Path $jdkDir 'bin\javac.exe'))) {
  if (-not (Test-Zip (Join-Path $tools 'jdk.zip'))) { throw 'jdk.zip 不完整，先等下载完成' }
  Write-Host '解压 JDK…'
  New-Item -ItemType Directory -Force -Path $jdkDir | Out-Null
  Expand-Archive -Path (Join-Path $tools 'jdk.zip') -DestinationPath $jdkDir -Force
  $inner = Get-ChildItem $jdkDir -Directory | Where-Object { Test-Path (Join-Path $_.FullName 'bin\javac.exe') } | Select-Object -First 1
  if ($inner) {
    Get-ChildItem $inner.FullName | Move-Item -Destination $jdkDir -Force
    Remove-Item $inner.FullName -Recurse -Force
  }
}
if (-not (Test-Path (Join-Path $jdkDir 'bin\javac.exe'))) { throw 'JDK 解压后仍找不到 javac.exe' }
Write-Host "JDK ready: $jdkDir"

$cmdlineDir = Join-Path $sdk 'cmdline-tools\latest'
if (-not (Test-Path (Join-Path $cmdlineDir 'bin\sdkmanager.bat'))) {
  if (-not (Test-Zip (Join-Path $tools 'cmdline-tools.zip'))) { throw 'cmdline-tools.zip 不完整，先等下载完成' }
  Write-Host '解压 cmdline-tools…'
  $tmp = Join-Path $tools 'cmdline-tmp'
  if (Test-Path $tmp) { Remove-Item $tmp -Recurse -Force }
  Expand-Archive -Path (Join-Path $tools 'cmdline-tools.zip') -DestinationPath $tmp -Force
  $src = Join-Path $tmp 'cmdline-tools'
  New-Item -ItemType Directory -Force -Path (Split-Path $cmdlineDir) | Out-Null
  if (Test-Path $cmdlineDir) { Remove-Item $cmdlineDir -Recurse -Force }
  Move-Item $src $cmdlineDir
  Remove-Item $tmp -Recurse -Force
}
if (-not (Test-Path (Join-Path $cmdlineDir 'bin\sdkmanager.bat'))) { throw 'cmdline-tools 解压后仍找不到 sdkmanager.bat' }
Write-Host "sdkmanager ready: $cmdlineDir"

$env:JAVA_HOME = $jdkDir
$env:PATH = "$jdkDir\bin;$env:PATH"
$sdkmanager = Join-Path $cmdlineDir 'bin\sdkmanager.bat'
$env:ANDROID_SDK_ROOT = $sdk
$env:ANDROID_HOME = $sdk

Write-Host '接受许可协议…'
'y' * 30 | & $sdkmanager --sdk_root="$sdk" --licenses 2>&1 | Select-Object -Last 5

foreach ($pkg in @('platform-tools', 'platforms;android-34', 'build-tools;34.0.0')) {
  Write-Host "安装 $pkg …"
  & $sdkmanager --sdk_root="$sdk" $pkg 2>&1 | Select-Object -Last 3
}

foreach ($need in @("$sdk\build-tools\34.0.0\aapt2.exe", "$sdk\build-tools\34.0.0\lib\d8.jar", "$sdk\build-tools\34.0.0\apksigner.bat", "$sdk\platforms\android-34\android.jar")) {
  if (Test-Path $need) { Write-Host "OK $need" } else { Write-Host "MISSING $need" }
}
Write-Host '完成。下一步：pwsh -File mobile\build.ps1'
