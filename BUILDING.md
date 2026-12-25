# 构建与复现说明（BUILDING）

本源码包对应漫卷版本 **5.0.0-alpha.18**，生成时间 2026-12-25T11:11:28+08:00。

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
