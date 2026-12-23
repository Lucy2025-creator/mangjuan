param(
  [string]$Sdk = "D:\Codex\Work\manga-novel-search\mobile\tools\android-sdk",
  [string]$Jdk = "D:\Codex\Work\manga-novel-search\mobile\tools\jdk",
  [string]$Out = "D:\Codex\Work\manga-novel-search\mobile\mangjuan.apk"
)
$ErrorActionPreference = "Stop"
$root = "D:\Codex\Work\manga-novel-search\mobile"
$app = Join-Path $root "app"
$work = Join-Path $root "build"
$bt = Get-ChildItem (Join-Path $Sdk "build-tools") -Directory | Sort-Object Name -Descending | Select-Object -First 1
$platform = Get-ChildItem (Join-Path $Sdk "platforms") -Directory | Sort-Object Name -Descending | Select-Object -First 1
$androidJar = Join-Path $platform.FullName "android.jar"
$javac = Join-Path $Jdk "bin\javac.exe"
$keytool = Join-Path $Jdk "bin\keytool.exe"
$env:JAVA_HOME = $Jdk
$env:PATH = "$Jdk\bin;$env:PATH"

Remove-Item $work -Recurse -Force -ErrorAction SilentlyContinue
New-Item -ItemType Directory -Force -Path "$work\classes", "$work\gen", "$work\dex" | Out-Null

Write-Host "== 写入默认服务地址"
$lanIp = (Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue |
  Where-Object { $_.IPAddress -notmatch '^(127\.|169\.254\.)' -and $_.IPAddress -notmatch '^10\.0\.2\.' } |
  Sort-Object -Property InterfaceMetric | Select-Object -First 1).IPAddress
if (-not $lanIp) { $lanIp = "10.0.2.2" }
$strings = Join-Path $app "res\values\strings.xml"
@"
<resources>
  <string name="default_host">http://${lanIp}:8765</string>
</resources>
"@ | Set-Content $strings -Encoding utf8 -NoNewline
Write-Host "默认地址 http://${lanIp}:8765"

Write-Host "== aapt2 compile"
& (Join-Path $bt.FullName "aapt2.exe") compile --dir "$app\res" -o "$work\res.zip"
if ($LASTEXITCODE) { throw "aapt2 compile 失败" }

Write-Host "== aapt2 link"
& (Join-Path $bt.FullName "aapt2.exe") link -o "$work\base.apk" -I $androidJar `
  --manifest "$app\AndroidManifest.xml" -R "$work\res.zip" --java "$work\gen" --auto-add-overlay `
  --min-sdk-version 24 --target-sdk-version 34
if ($LASTEXITCODE) { throw "aapt2 link 失败" }

Write-Host "== javac"
$sources = @(Get-ChildItem "$app\java" -Recurse -Filter *.java | ForEach-Object { $_.FullName })
$sources += @(Get-ChildItem "$work\gen" -Recurse -Filter *.java | ForEach-Object { $_.FullName })
if (-not $sources.Count) { throw "没有找到 Java 源文件" }
& $javac -encoding UTF-8 -source 8 -target 8 -nowarn -classpath $androidJar -d "$work\classes" @sources
if ($LASTEXITCODE) { throw "javac 失败" }

Write-Host "== d8"
$classes = @(Get-ChildItem "$work\classes" -Recurse -Filter *.class | ForEach-Object { $_.FullName })
if (-not $classes.Count) { throw "没有编译产物" }
& (Join-Path $bt.FullName "d8.bat") --lib $androidJar --min-api 24 --output "$work\dex" @classes
if ($LASTEXITCODE) { throw "d8 失败" }
if (-not (Test-Path "$work\dex\classes.dex")) { throw "classes.dex 未生成" }

Write-Host "== 打包"
Copy-Item "$work\base.apk" "$work\unsigned.apk" -Force
Add-Type -AssemblyName System.IO.Compression.FileSystem
$zip = [System.IO.Compression.ZipFile]::Open("$work\unsigned.apk", "Update")
[System.IO.Compression.ZipFileExtensions]::CreateEntryFromFile($zip, "$work\dex\classes.dex", "classes.dex") | Out-Null
$zip.Dispose()

Write-Host "== zipalign"
& (Join-Path $bt.FullName "zipalign.exe") -f 4 "$work\unsigned.apk" "$work\aligned.apk"
if ($LASTEXITCODE) { throw "zipalign 失败" }

$store = Join-Path $root "tools\debug.keystore"
if (-not (Test-Path $store)) {
  Write-Host "== 生成调试签名"
  & $keytool -genkeypair -keystore $store -alias mangjuan -storepass mangjuan -keypass mangjuan `
    -keyalg RSA -keysize 2048 -validity 10000 -dname "CN=Mangjuan, OU=Dev, O=Local, L=Local, ST=Local, C=CN"
}

Write-Host "== 签名"
& (Join-Path $bt.FullName "apksigner.bat") sign --ks $store --ks-key-alias mangjuan --ks-pass pass:mangjuan --key-pass pass:mangjuan `
  --out $Out "$work\aligned.apk"
if ($LASTEXITCODE) { throw "apksigner 失败" }
& (Join-Path $bt.FullName "apksigner.bat") verify --print-certs $Out
Write-Host "== 完成 $Out ($([int]((Get-Item $Out).Length/1KB)) KB)"
