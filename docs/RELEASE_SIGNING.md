# 漫卷发布签名 / 构建链说明（RELEASE_SIGNING）

适用版本：5.0.0-alpha.10 构建链。本文档只覆盖**签名、构建编排、产物校验、可复现构建与
密钥管理**；不涉及来源、阅读器、翻译等业务功能。

> 红线：**不得更换现有 pinned 签名证书**。alpha.1–alpha.9 全部由同一张证书签名；换证书后
> 已安装旧版的设备无法覆盖升级（必须先卸载），见第 5 节。

---

## 1. 当前签名证书（pinned 基线）

| 项目 | 值 |
|---|---|
| 别名 | `mangjuan` |
| 证书 DN | `CN=Mangjuan, OU=Dev, O=Local, L=Local, ST=Local, C=CN` |
| 签名算法 | SHA256withRSA，RSA 2048 |
| 有效期 | 2026-12-10 20:41:20 CST → 2054-04-27 20:41:20 CST |
| 证书 SHA-256 | `04b5c519374a17881c1089f7db287da615f8dad04f78c857d3f49c225b6eb8ed` |
| 证书 SHA-1 | `a56acc78ce28147e4ca930e6922ad7a87bc6cb8c` |
| 证书 MD5 | `4b30ec029274076ea6cf73d20c172888` |
| 库文件 | `mobile/tools/debug.keystore`（2716 bytes） |

连续性核对：`scripts/verify_release_artifacts.py --pin-cert-sha256 <上面的 SHA-256>`，
构建脚本 `scripts/build_release_apk.ps1` 默认 pin 该指纹；校验不通过即判 FAIL。

## 2. Keystore 现状与风险

- **口令现状**：`storePassword / keyPassword` 均为 `mangjuan`，历史上明文写在
  `mobile/pyapp/app/build.gradle` 的 `signingConfigs.debug` 中。
- **文件 ACL**：`debug.keystore` 对本机 Authenticated Users 可 Modify、Users 可读执行，
  保护偏弱；任何能登录本机的用户都可读取/替换该证书。
- **定位**：这是一张**调试证书被长期复用为分发签名**。alpha / beta 周期可继续沿用以保证
  覆盖升级；稳定版（5.0.0）前必须按第 5 节完成正式签名规划。
- **VCS 泄露待核**：本地仓库无 `.git`，无法本地确认 keystore / 口令是否进入过公开提交；
  需在 GitHub 侧核对提交历史与 Release 资产。

### 2.1 签名配置（build.gradle，仅签名/构建配置）

`signingConfigs.release` 按以下优先级取值，环境变量名与
`scripts/signing_setup.py` **严格一致**：

1. **外部正式 keystore（环境变量注入，生产口令不进仓库）**：
   - `MANGJUAN_KEYSTORE_PATH`：keystore 文件路径；
   - `MANGJUAN_STORE_PASSWORD`：库口令；
   - `MANGJUAN_KEY_ALIAS`：别名（缺省 `mangjuan`）；
   - `MANGJUAN_KEY_PASSWORD`：密钥口令。
2. **回退既有调试证书**：未配置上述变量时，回退 `mobile/tools/debug.keystore`
   （即当前 pinned 基线证书），保证 alpha 周期签名连续、可覆盖升级。

`debug` 构建类型仍使用 `signingConfigs.debug`；`release` 构建类型使用
`signingConfigs.release`。**未设置环境变量时，release 产物与现状签名完全一致。**

### 2.2 alpha.18 签名模式判定与产物元数据（5.0.0-alpha.18）

构建链把签名结果显式分为两种模式，全程**不伪造、不生成正式 keystore**：

| 模式 | 判定条件 | 含义 |
|---|---|---|
| `external-release` | `MANGJUAN_KEYSTORE_PATH` 非空且文件在位，且库/密钥口令环境变量已注入 | 外部正式证书，env 注入，口令不进仓库 |
| `alpha-debug-fallback` | 未注入 `MANGJUAN_KEYSTORE_PATH`，或路径已配置但文件缺失 | 回退 pinned `debug.keystore`（非生产签名，alpha 周期可覆盖升级） |

- **早失败（不静默回退）**：`build_release_apk.ps1` 在构建前判定模式；若外部 keystore
  路径已配置但文件不存在，或口令环境变量缺失，直接抛错中止——不静默退回调试证书，
  也不把误配置当成正式签名出包。
- **产物元数据**：构建校验通过后，在产物 APK 旁写 `<apk>.signing.json`（不含口令/密钥）：
  `versionCode / versionName / signingMode / keystore / certSha256 / note`；
  `certSha256` 由 `verify_release_artifacts.py` 的校验结果回读。
- **签名方案**：`signingConfigs.release` 显式启用 v1/JAR、v2/APK、v3/APK 签名；
  `release` 构建类型显式 `debuggable false`。
- **证书来源分类**：`verify_release_artifacts.py` 输出 `signing.cert_source`：
  `alpha-debug(pinned)` / `external-release-or-unpinned` / `external-or-changed` / `unknown`；
  回退模式才 pin 当前调试证书指纹，外部正式证书不 pin 调试指纹（连续性以正式发布清单为准）。
- **签名方案实测**：release 构建 v2/APK、v3/APK 验签通过；v1/JAR 由 AGP 按 minSdk 24
  自动取舍未启用（与既有 alpha 基线一致），校验脚本把 v2/v3 列为必备、v1 缺失记 WARN。
- **当前状态（2026-12-25，alpha.19）**：正式 keystore 已在仓库外生成并完成离线备份与
  恢复演练（见 §5.7）；alpha 通道仍沿用 pinned 调试证书 `04b5c519…b6eb8ed`，覆盖升级
  连续性不变；prod 渠道包使用独立 `.prod` applicationId，不覆盖 alpha 旧包。

## 3. 构建与校验步骤

### 3.1 前置：版本号

versionCode / versionName 由主控在 `build.gradle` 维护（本链**不 bump 版本号**）。
versionCode 不得回退。

### 3.2 Gradle wrapper（alpha.10 落地）

`mobile/pyapp/` 下已落地标准 wrapper：

| 文件 | 说明 |
|---|---|
| `gradlew` / `gradlew.bat` | Unix / Windows 启动脚本 |
| `gradle/wrapper/gradle-wrapper.jar` | wrapper 引导包（43,453 bytes，Gradle 8.7 自带） |
| `gradle/wrapper/gradle-wrapper.properties` | 分发包地址与缓存位置 |

**离线优先配置**：`distributionUrl` 指向随仓库工具链打包的本地分发包
`mobile/tools/gradle/gradle-8.7-bin.zip`（SHA-256 `544c35d6…09b961d`，134,184,980 bytes），
wrapper 首次运行直接解包到 `GRADLE_USER_HOME/wrapper/dists`，不依赖不可达网络。
标准在线地址（全新机器缺本地 zip 时回退）：
`https://services.gradle.org/distributions/gradle-8.7-bin.zip`；也可改为可信镜像。

实测引导：`.\gradlew.bat --version` → Gradle 8.7 / JVM 17.0.13（Eclipse Adoptium
17.0.13+11）；`.\gradlew.bat --no-daemon --max-workers=1 assembleDebug` →
BUILD SUCCESSFUL，产物 `app/build/outputs/apk/debug/app-debug.apk`，未覆盖任何历史 APK。

### 3.3 一键构建（编排脚本）

```powershell
pwsh scripts/build_release_apk.ps1
# 可选：
#   -SkipVerify      跳过构建后产物校验
#   -SkipPrepare     跳过内嵌快照清单同步
#   -StrictVerify    校验 --strict（WARN 也判失败）
#   -NoClean         构建前不清理 app/build
```

脚本步骤：

1. 定位并校验 JDK17 / Android SDK34 / Gradle 8.7 / Python312；检查 `java.exe` 在位；
2. 从 `build.gradle` 读取 versionCode / versionName（**仅用于产物命名，不回写**）；
3. 清空全部 `PYTHON*` 环境污染变量，设置 `MANGJUAN_BUILD_PYTHON`；
4. **同步内嵌快照清单** `assets/data/app-manifest.json`（`prepare_embedded_manifest.py`）；
5. 调用 `gradle --no-daemon --max-workers=1 assembleRelease`；
6. 收集产物为 `mobile/mangjuan-<versionName>.apk`，打印大小与 SHA-256；
7. 默认调用 `verify_release_artifacts.py` 校验并 pin 证书指纹。

### 3.4 手动只读校验（不修改 APK / 清单）

```powershell
$py = "C:\Users\Admir\AppData\Local\Programs\Python\Python312\python.exe"
& $py scripts/verify_release_artifacts.py `
  --apk mobile\mangjuan-5.0.0-alpha.9.apk `
  --manifest app-manifest.json `
  --pin-cert-sha256 04b5c519374a17881c1089f7db287da615f8dad04f78c857d3f49c225b6eb8ed
```

校验项与级别：

| 检查项 | 级别 | 说明 |
|---|---|---|
| APK 大小 / SHA-256 | OK | 实算文件大小与摘要 |
| badging 版本 / SDK / ABI | OK / SKIP | aapt 解析；工具缺失记 SKIP，不伪造通过 |
| 签名验签 + 证书连续性 | OK / FAIL | apksigner 验签；pin 指纹不一致即 FAIL |
| 内嵌资产 / DEX 关键类 | OK / FAIL | 白名单资产与 7 个关键类描述符 |
| 内嵌快照清单 | OK / WARN | 版本号、apkUrl 与 badging 一致即 OK；sha256/size 按设计占位 null |
| 外部发布清单 | **FAIL（硬约束）** | versionCode/Name、apkUrl、sha256、size 必须与 APK 实际值一致 |

**strict / 非 strict**：默认非 strict，WARN 不阻断（退出码 0）；`--strict`（或
`-StrictVerify`）下存在 WARN 也退出 1。外部清单任何不一致在两种模式下都是 FAIL。

### 3.5 发布闭环（发布时人工执行，本链不做）

1. 构建并通过 verify（建议 `-StrictVerify`）；
2. 上传 Release 资产，记录 APK 大小 / SHA-256；
3. **回写外部清单** `app-manifest.json`：versionCode / versionName / apkUrl /
   sha256 / size / changelog / published；
4. 回读下载包重新计算哈希，与清单比对闭环；
5. 再次跑 verify（带 `--manifest app-manifest.json`）确认外部清单 OK。

## 4. 内嵌快照清单方案（避免循环依赖）

### 4.1 为什么不能把自身 sha256/size 写进 APK

最终 APK 的哈希与大小只有在**打包完成后**才能确定；而内嵌清单必须在打包前写进
`assets/`。若写自身摘要就是循环依赖。因此内嵌快照**只携带打包期可确定的信息**：

| 字段 | 内嵌快照取值 | 说明 |
|---|---|---|
| `versionCode` / `versionName` | 与 `build.gradle` / badging 一致 | 不一致由 prepare 脚本非零退出、verify 记 WARN |
| `apkUrl` / `mirrorUrl` / `releaseUrl` | 按当前 versionName 重算规范地址 | 防止旧快照指向上一版下载地址 |
| `changelog` / `published` | 仅当外部清单版本一致时拷贝 | 外部清单尚未回写本版时置空，不沿用旧版文案 |
| `sha256` / `size` | **`null`（占位）** | 代码侧按缺省值安全忽略；产物摘要以外部发布清单为准 |

### 4.2 代码侧安全性

- `UpdateChecker.java` 只取 `versionCode`（`optInt` 缺省 0）、`versionName`
  （`optString` 缺省 `""`）、`apkUrl`、`changelog`；内嵌 sha256/size 为 null 不触发解析、
  不崩溃、不会因快照版本等于自身而误判更新（比较基准是 `PackageInfo` 的实际版本码）。
- `server.py` 的 `app_update_manifest()` 在拉不到 GitHub main 清单时退回内嵌清单；
  仅消费版本号与下载地址，不校验内嵌摘要。
- 校验脚本对 `null/空/0` 的 sha256/size 视为设计占位，不报不一致；只有填了真实值且
  与 APK 实际不符才记 WARN。

### 4.3 构建前检查（CI 门禁可选）

```powershell
& $py scripts/prepare_embedded_manifest.py --check --strict
```

只校验现有内嵌快照是否已与当前版本同步，不落盘；不一致在 `--strict` 下退出 1。

## 5. 签名策略与正式密钥迁移（决策已记录，2026-12-24）

### 5.0 决策记录

**用户已明确拍板（2026-12-24）**：

1. **alpha / beta 周期沿用现有 pinned 调试证书**继续发版，不再无限等待正式密钥决策；
2. **稳定版（5.0.0）之前**完成正式密钥的生成、离线备份、口令注入与恢复演练，并按 5.2 的迁移路径切换；
3. beta  readiness 不再把“正式签名决策”列为阻断项；阻断项仅保留在真机验证、正式密钥实际落地等尚未完成的事项上。

> 红线不变：在工程侧未按 5.2 流程切换前，**不得自行更换现有 pinned 签名证书**；正式 keystore 与口令不进公开仓库。

### 5.1 证书沿用 / 切换路线

| 阶段 | 签名策略 | 说明 |
|---|---|---|
| alpha / beta | **沿用现 pinned 调试证书**（决策已定） | 保证 alpha.1–beta 用户可直接覆盖升级；继续承担调试证书强度受限、口令历史明文的风险。 |
| 稳定版（5.0.0）前 | 备好正式 keystore + 离线备份 + 恢复演练；发稳定版时按 5.2 路径切换，或评估继续沿用现证书。 | 工程侧不擅自切换；切换影响见 5.2。 |

### 5.2 切换证书对覆盖升级的影响与迁移方案

Android 覆盖安装要求新旧 APK 签名证书一致。一旦稳定版换证书：

- **无法覆盖升级**：已装 alpha/beta 的设备安装新签名包会被系统拒绝（INSTALL_FAILED_
  UPDATE_INCOMPATIBLE_SIGNATURE）；
- **可选迁移路径**（按优先级）：
  1. **沿用现证书发稳定版**：零迁移成本，代价是继续使用调试证书；
  2. **卸载后重装**：发布前公告，用户先备份/同步本地数据（书架、离线缓存、设置），
     卸载旧版再安装新包；
  3. **双包名过渡**：新证书包使用独立 `applicationId`（如 `com.mangjuan.reader.beta`），
     与旧包并存，引导用户迁数据后再下线旧包；双包名需维护两份更新通道；
  4. 不支持“旧包内静默换成新证书”——签名由安装器校验，应用自身无法改写。

### 5.2.1 证书切换公告 / 迁移 / 回滚清单

切换证书（含稳定版换新密钥）前必须完成下列动作，缺一项不得发版：

**公告与备份**
1. 提前一个版本在 Release 说明、App 内更新提示与 README 公告：新签名证书无法覆盖安装旧包；
2. 备份正式 keystore 与口令到两处离线加密介质，记录生成时间、DN、别名、有效期、指纹；
3. 做一次恢复演练：从备份恢复 keystore → `verify` 指纹核对通过 → 签一个测试包验签。

**迁移路径（按优先级）**
1. 沿用现证书发稳定版：零迁移成本；
2. 卸载后重装：公告引导用户先备份/同步书架、离线缓存、设置，卸载旧版再装新包；
3. 双包名过渡：新证书包使用独立 `applicationId`（如 `com.mangjuan.reader.beta`），
   与旧包并存，迁完数据再下线旧包；需维护两份更新通道。

**回滚方案**
- 发版后若新证书包大面积安装失败，立即暂停推送；已装旧证书设备不受影响，继续走旧通道；
- 回滚 = 用**旧证书 keystore** 出包（因此旧证书必须离线保留到旧通道彻底下线），
  按旧版更新通道推送；新证书包不得强制覆盖；
- 不支持“旧包内静默换成新证书”——签名由安装器校验，应用自身无法改写。

### 5.3 正式 keystore 生成（scripts/signing_setup.py）

脚本只做密钥生成 / 配置模板 / 指纹核对，**不读取、不覆盖、不重签既有 debug.keystore**：

```powershell
# 干跑：打印计划命令与解析结果，不落盘、不调用 keytool
python scripts/signing_setup.py generate --dry-run

# 生成正式 keystore（口令取环境变量；缺失则随机生成并写入同目录侧car .password.txt）
python scripts/signing_setup.py generate `
  --keystore mobile/tools/release/mangjuan-release.keystore `
  --alias mangjuan

# 输出 env 配置模板（不含真实口令）
python scripts/signing_setup.py env-template --template-out scripts/release.env.template

# 发布前核对指纹（与 pin 值比对）
python scripts/signing_setup.py fingerprint --keystore <keystore> --store-password <口令>
```

安全约束：

- 生产 keystore 与口令**不进公开仓库**；CI 经 secrets / 环境变量注入；
  侧car 口令文件（`.password.txt`）本地备份后应删除；
- 生成参数：PKCS12、RSA 2048、有效期 10950 天（30 年）、独立 DN
  （`CN=Mangjuan Production, OU=Release, O=Mangjuan, L=Local, ST=Local, C=CN`）；
- 脚本拒绝把正式 keystore 命名为 `debug.keystore`；已存在文件需显式 `--force`；
- alpha.10 仅在 `audit-loop/.../tmp-keystore` 用临时口令生成过一张测试证书做链路验证，
  **未用于签名任何发布 APK，pinned 基线证书未改动**。

### 5.4 密钥轮换 / 丢失应急

- **轮换（换新密钥）**：与 5.2 切换证书同理，旧版无法覆盖升级，必须走公告 / 卸载重装 /
  双包名方案；建议在 beta 后期就把正式密钥备好并完成备份演练，避免稳定版临时换钥。
- **丢失正式 keystore**：此后所有发布只能换密钥，同样触发覆盖升级断裂；因此发布前必备：
  1. 至少两处离线加密介质备份（keystore 文件 + 口令分开存放）；
  2. 记录生成时间、DN、别名、有效期、指纹；
  3. 做一次恢复演练：从备份恢复 keystore → 指纹核对通过 → 签一个测试包验签。
- **调试证书丢失**：不影响已装设备，但新签 alpha 包会与旧包签名不一致，需重新卸载安装；
  调试证书可重建，但重建后指纹变更，pin 校验需同步更新。

### 5.5 其余发布前核对项

- **签名方案范围**：明确 v1 / v2 / v3 启用情况；release 包关闭 `debuggable`；
  评估 minify / 混淆与 MLKit / Chaquopy 库的兼容性；
- **依赖与工具链锁定**：补 Gradle dependency lockfile；记录 JDK / Gradle / AGP /
  build-tools / Chaquopy 版本并在构建脚本中校验；
- **可复现构建**：见第 6 节，当前结论为**尚未达到 bit-for-bit 可复现**。

### 5.6 发布前核对（verify / check）

`scripts/signing_setup.py verify`（别名 `check`）核对签名环境变量、keystore 与
证书指纹 pin，发布前必跑：

```powershell
# 只核对环境变量配置（未注入外部 keystore 时 alpha 状态记 WARN）
python scripts/signing_setup.py verify

# 带指纹 pin 核对（生产发布：pin 为当前发布证书 SHA-256）
python scripts/signing_setup.py verify `
  --keystore mobile/tools/release/mangjuan-release.keystore `
  --pin-sha256 04b5c519374a17881c1089f7db287da615f8dad04f78c857d3f49c225b6eb8ed

# 严格模式：WARN 也判失败（退出 1）
python scripts/signing_setup.py verify --strict
```

核对项：

| 检查项 | 判定 | 说明 |
|---|---|---|
| `MANGJUAN_KEYSTORE_PATH` | WARN/FAIL | 未配置时回退调试证书（alpha 允许，生产 FAIL） |
| `MANGJUAN_STORE_PASSWORD` / `MANGJUAN_KEY_PASSWORD` | WARN/FAIL | 外部 keystore 已配置而口令缺失记 FAIL |
| `MANGJUAN_KEY_ALIAS` | WARN | 缺省别名 `mangjuan` |
| keystore 可读 / 指纹 | PASS/FAIL | keytool 读取失败、文件不存在记 FAIL |
| 指纹 pin | PASS/FAIL | `--pin-sha256` 提供时比对 SHA-256 一致性 |

> 本脚本不读取、不覆盖、不重签既有 `debug.keystore`；正式 keystore 与口令
> 不进公开仓库，CI 经 secrets / 环境变量注入。

### 5.7 alpha.19 正式密钥落地与 prod 渠道（2026-12-25）

#### 5.7.1 密钥生成（仓库外，不入仓库 / 源码包 / GitHub）

- 位置：`D:\DSH\mangjuan-secrets\mangjuan-production.keystore`（PKCS12，RSA 2048，
  有效期 10950 天 / 30 年）；口令侧car `mangjuan-production.password.txt` 同目录，
  ACL 仅授权当前本机用户。**keystore 与口令均不在仓库目录内，不随源码包发布。**
- 别名 `mangjuan`；DN `CN=Mangjuan Production, OU=Release, O=Mangjuan, L=Local, ST=Local, C=CN`；
  证书 SHA-256 见审计证据 `audit-loop/work-5.0.0-alpha.19/signing-feedback/evidence/
  production-keystore-metadata.json`（含 DN / 有效期 / 算法 / 指纹，不含口令）。
- 生成 / 备份 / 恢复演练命令：

```powershell
# 生成（口令随机写入侧car；--metadata-out 落非秘密元数据）
python scripts/signing_setup.py generate `
  --keystore D:\DSH\mangjuan-secrets\mangjuan-production.keystore `
  --alias mangjuan --metadata-out <evidence>/production-keystore-metadata.json

# 离线备份（keystore + 侧car 复制到 backup\，ACL 收紧）
python scripts/signing_setup.py backup `
  --keystore D:\DSH\mangjuan-secrets\mangjuan-production.keystore `
  --backup-dir D:\DSH\mangjuan-secrets\backup

# 恢复演练：备份 → 临时目录 → 读指纹 → 与 pin 比对（不写回原位置）
python scripts/signing_setup.py restore-drill --backup-dir D:\DSH\mangjuan-secrets\backup `
  --pin-sha256 <正式证书 SHA-256>
```

#### 5.7.2 备份 / 权限 / 恢复 / 轮换 / 丢失

- **备份**：keystore 与口令侧car 各复制一份到 `D:\DSH\mangjuan-secrets\backup\`；
  建议第二处离线介质（加密 U 盘 / 密码管理器）另行留存，keystore 与口令分开存放。
- **权限**：`icacls` 关闭继承、仅授予当前用户 `F`；备份副本同口径收紧。
- **恢复演练**：从备份复制到临时目录，keytool 读 DN / 指纹，与发布 pin 一致即通过；
  演练不落回原位置、不覆盖在用密钥。
- **轮换**：换新密钥等同切换证书，旧版无法覆盖升级，走 §5.2 公告 / 卸载重装 /
  双包名路径；旧 keystore 必须保留到旧通道彻底下线以便回滚。
- **丢失**：正式 keystore 丢失后只能换密钥，触发覆盖升级断裂；因此两处离线备份 +
  指纹记录 + 恢复演练是发版前置条件。

#### 5.7.3 prod 渠道构建（不覆盖 alpha 正式 APK）

- 环境变量 `MANGJUAN_PROD_CHANNEL` 非空时，`build.gradle` 给 `applicationId` 加
  `.prod` 后缀（`com.mangjuan.reader.prod`），与 alpha 旧包**不同包名、并存安装**；
  编排脚本产物名 `mangjuan-<versionName>.prod.apk`，不覆盖既有 alpha APK。
- 注入外部正式 keystore 仍走既有 env：`MANGJUAN_KEYSTORE_PATH /
  MANGJUAN_STORE_PASSWORD / MANGJUAN_KEY_ALIAS / MANGJUAN_KEY_PASSWORD`；
  脚本在 keystore 缺失 / 口令缺失时早失败，不静默回退调试证书。
- 构建：

```powershell
& scripts\build_release_apk.ps1 -ProdChannel -OutputApk <evidence>\mangjuan-prod.apk
```

- 校验：`verify_release_artifacts.py --prod-channel` 硬性拒绝 alpha 调试证书
  （指纹不得等于 pinned `04b5c519…b6eb8ed`），并确认 v2/v3 验签通过、release
  `debuggable=false`。

#### 5.7.4 alpha → prod 迁移策略（不可覆盖安装说明）

- **现状**：alpha.1–alpha.19 及后续 beta 继续用 pinned 调试证书，已装设备可直接
  覆盖升级；正式 keystore 仅用于独立 prod 渠道包，**不替换、不重签** alpha 通道。
- **换证书必然断裂覆盖升级**：Android 安装器校验签名证书，prod 证书与 alpha 调试
  证书不一致时，旧包升级 prod 包会被拒（`INSTALL_FAILED_UPDATE_INCOMPATIBLE_SIGNATURE`）；
  应用自身无法静默换证书。
- **迁移路径（按优先级）**：
  1. 稳定版若继续沿用现调试证书：零迁移成本（承担调试证书强度风险）；
  2. 卸载后重装：提前公告，用户先备份 / 同步书架、离线缓存、设置，再装 prod 包；
  3. 双包名过渡：prod 包用独立 `applicationIdSuffix .prod`，与旧包并存，
     引导迁数据后再下线旧包；需维护两份更新通道；
  4. 未来 beta / stable 统一使用本正式 keystore；旧调试证书保留至旧通道下线用于回滚。

### 5.8 alpha.20 第二处离线备份（USB 介质）与恢复演练（2026-12-27）

- **第二处位置**：`E:\MangjuanSecretsOfflineBackup\mangjuan-production-2026-12-27.mjseal`
  （E: 为 `ST4000NM 0035-1V4107 USB` 4TB 可移动 USB 磁盘，与第一处
  `D:\DSH\mangjuan-secrets\backup\` 位于不同物理磁盘）。完成复制后应安全弹出并离线保管。
- **容器格式 MJSEAL1**：认证加密（AES-256-CBC + HMAC-SHA256 encrypt-then-MAC；
  PBKDF2-HMAC-SHA256 200,000 次、16B salt；OpenSSL 3.5.9 实现）。容器内为 ZIP：
  keystore + 口令侧car + 非秘密 manifest。**口令不在容器/清单/日志中**；封口与恢复口令
  使用现有侧car中的 store password，无需另记新口令（持有人仍应在密码管理器单独保存）。
- **实测产物**（证据 `audit-loop/work-5.0.0-alpha.20/signing-feedback/evidence/`）：
  - `offsite-backup-manifest.json`：container size **3,708 B**，SHA-256
    `7398f41e1739d5966ff6855b5ab0af02571707a8c2310126300178485265fc5b`；
    明文 keystore 指纹未写入清单，仅记录 pin `49671f06…32d373`。
  - `offsite-restore-drill.json`：从 E: 加密容器解密到临时目录 → 校验 ZIP 成员哈希 →
    keytool 读证书指纹 **pin_match=true**、`ok=true`（不写回原位置）。
  - `primary-restore-drill.json`：第一处 D: 备份恢复演练再次 `pin_match=true`。
- **命令**：

```powershell
# 写入第二处加密备份（口令只从既有侧car读取，不打印）
python scripts/signing_offsite_backup.py seal `
  --keystore D:\DSH\mangjuan-secrets\mangjuan-production.keystore `
  --sidecar D:\DSH\mangjuan-secrets\mangjuan-production.password.txt `
  --out E:\MangjuanSecretsOfflineBackup\mangjuan-production-2026-12-27.mjseal `
  --manifest-out audit-loop\work-5.0.0-alpha.20\signing-feedback\evidence\offsite-backup-manifest.json `
  --pin-sha256 49671f067fa97a9e214470696221a49d7514a877e8a3b5a3564c37b1d332d373

# 从第二处介质恢复演练（错误口令/被篡改容器被 HMAC 拒绝；单测 tests/test_signing_alpha20.py）
python scripts/signing_offsite_backup.py restore-drill `
  --sealed E:\MangjuanSecretsOfflineBackup\mangjuan-production-2026-12-27.mjseal `
  --password-file D:\DSH\mangjuan-secrets\mangjuan-production.password.txt `
  --pin-sha256 49671f067fa97a9e214470696221a49d7514a877e8a3b5a3564c37b1d332d373 `
  --drill-out audit-loop\work-5.0.0-alpha.20\signing-feedback\evidence\offsite-restore-drill.json
```

- **残余说明**：E: 当前仍挂载在本机，物理“拔下离线保管”由持有人完成；如后续更换介质，
  重新运行 `seal` 并重做 `restore-drill` 即可。`tests/test_signing_alpha20.py` 覆盖
  封口/解封往返、错误口令、密文/头/截断/魔数篡改拒绝、低迭代与空口令拒绝、明文不含口令等。

## 6. 可复现构建审计（alpha.10 实测）

### 6.1 检查脚本

`scripts/verify_reproducible_build.py`：

- 离线比对两个已有 APK：`--apk-a A.apk --apk-b B.apk`；
- 干净构建两次后比对：`--build-twice --task assembleDebug`（调用 wrapper，两次之间
  清理 `app/build`）；
- 逐条目比对 ZIP 文件名集合、CRC32、压缩前后大小、压缩类型、条目时间戳；
- 结论分级：`BIT_IDENTICAL`（文件哈希一致）/ `CONTENT_IDENTICAL`（条目与 CRC 一致，
  仅外壳不同）/ `DIFFERENT`（缺条目或 CRC 不一致）；`--strict` 下仅 BIT_IDENTICAL 退出 0。

### 6.2 实测结论（本机，assembleDebug，三次干净构建）

| 比对 | 条目集合 | CRC 不一致条目 | 结论 |
|---|---|---|---|
| 构建 A vs B | 593 / 593 | 8：`assets/chaquopy/app.imy`、`build.json`、`requirements-arm64-v8a.imy`、`requirements-common.imy`、`assets/webroot/reader.css`、`reader.js`、`style.css`、`classes3.dex` | DIFFERENT |
| 构建 B vs C | 593 / 593 | 5：4 个 Chaquopy `.imy` / `build.json` + `classes3.dex`（web 资源已一致） | DIFFERENT |

- **ZIP 条目时间戳**：0 条差异（AGP 8.5.2 已把条目 mtime 归一化到固定值），不是因素；
- **A vs B 漂移主因**：审计窗口内工作树源码被并发修改（`reader.css/js`、`style.css`、
  `spa_bridge.py`、`server.py`、`spa_sources.py`、`webview_bridge.py` mtime 落在
  两次构建之间），对应资产、`.pyc` 束与 `classes3.dex` 随之变化；
- **B vs C 残留漂移**：Chaquopy 打包的 `.pyc` 束（`app.imy` / `requirements-*.imy`）
  及其摘要 `build.json`、`classes3.dex` 仍不一致； staged Python 源在两次构建之间
  仍有改动（C 比 B 多 `spa_sources.pyc`），`.pyc` 字节码还可能内嵌源码 mtime / 构建路径；
- **限制**：本环境工作树在审计期间被并发编辑，**未在源码冻结状态下完成两次干净构建比对**；
  不能据此声称 bit-for-bit 可复现。冻结工作树后用 `--build-twice` 复测即可得到干净结论。

### 6.3 已知不可复现因素清单

| 因素 | 当前状态 | 说明 |
|---|---|---|
| ZIP 条目时间戳 | 已确定（归一化） | AGP 固定 mtime；脚本逐条目兜底比对。 |
| 签名块 / JAR 签名 | 同密钥确定；换密钥改字节 | 签名块不计入“内容可复现”；换证书必然改变产物字节。 |
| 构建路径 / 绝对路径内嵌 | 未消除 | Chaquopy 打包、Python 代理、资源 / DEX 可能内嵌机器绝对路径；跨机器 / 跨目录构建会漂移。 |
| 依赖版本锁定 | 未锁定（本地 wheels 固定） | Maven 依赖未生成 lockfile；Python 侧走本地 `mobile/python-wheels`（`--no-index`）。 |
| 构建元数据时间戳 | 未观测到墙钟时间 | `app-metadata.properties` 仅记 AGP 版本号；未来若加入构建时间戳，CRC 必然变化。 |
| 工具链版本锁定 | 本机固定，未哈希锁定 | JDK 17.0.13+11 / Gradle 8.7 / AGP 8.5.2 / build-tools 34.0.0 / Chaquopy 17.2.0；换工具链版本可能改变字节。 |
| 内嵌快照清单 | 设计占位 | `sha256/size` 占位 null；`published` 仅在外部清单版本一致时拷贝。 |

## 7. 工具链基线（alpha.10 实测）

| 组件 | 版本 / 路径 |
|---|---|
| Gradle | 8.7 — `mobile/tools/gradle/gradle-8.7`；wrapper 分发包 `gradle-8.7-bin.zip` |
| AGP | 8.5.2 |
| Chaquopy | 17.2.0；内嵌 Python 3.12；本地 wheels `mobile/python-wheels` |
| JDK | Temurin 17.0.13+11 — `mobile/tools/jdk17/jdk-17.0.13+11` |
| SDK | `mobile/tools/android-sdk`；build-tools 34.0.0；platforms android-34 |
| SDK 级别 | compile 34 / min 24 / target 34；ABI arm64-v8a、x86_64 |

## 8. 相关文件

- `scripts/build_release_apk.ps1` — 构建编排（环境固化、prepare、构建、校验、pin 证书）
- `scripts/prepare_embedded_manifest.py` — 构建期内嵌快照同步（版本/URL，摘要占位 null）
- `scripts/verify_release_artifacts.py` — 产物校验（badging / 签名 / 资产 / 清单一致性）
- `scripts/verify_reproducible_build.py` — 可复现构建比对（条目 / CRC / 时间戳分级结论）
- `scripts/signing_setup.py` — 正式 keystore 生成 / env 模板 / 指纹核对 / `verify` 发布前核对
- `scripts/package_source.py` — 可复现源码包打包（规则 A）
- `scripts/sync_source_to_github.py` — 源码同步 GitHub（dry-run 默认，Git Data API）
- `scripts/cleanup_old_apks.py` — 旧版本 APK 清理（规则 B，dry-run 默认）
- `mobile/pyapp/app/build.gradle` — 签名配置（env 注入正式 keystore，回退调试证书）
- `mobile/pyapp/gradlew`、`gradlew.bat`、`gradle/wrapper/` — Gradle wrapper
- `tests/test_release_alpha10.py` — wrapper / 脚本参数 / 快照逻辑 / 签名 dry-run 单测
