# 多厂商 / 真机兼容性清单（5.0.0-alpha.13）

- 更新日期：2026-12-25（alpha.18 轮次代码侧复核；基线 alpha.13 矩阵保留）
- 适用包名：`com.mangjuan.reader`；minSdk 24 / targetSdk 34 / compileSdk 34
- 本轮口径：**无真机连接**（`adb devices` 物理机列表为空），下列真机行为项均为**待真机验证**，不标记为已通过；代码侧已做的兼容性锁定如实列出，未实测项标注限制根因。

## 0. alpha.18 代码侧保守加固（2026-12-25）

> 口径：只做不改变现有业务行为的保守加固；未引入无条件文件访问、未放开站外导航、
> 未把混合内容策略改成面向站外的宽松放行。所有项仍待真机/OEM WebView 复核。

| 项 | 位置 | 加固内容 | 保守性说明 |
|---|---|---|---|
| 多窗口 | `MainActivity.java` | `setSupportMultipleWindows(false)` | 页面不自动开新窗；与既有 `setJavaScriptCanOpenWindowsAutomatically(false)` 一致 |
| 定位 | `MainActivity.java` | `setGeolocationEnabled(false)` | 应用不使用定位，避免 OEM WebView 触发定位授权弹窗 |
| 安全浏览 | `MainActivity.java` | `setSafeBrowsingEnabled(true)`（API 26+ 守卫） | 低版本无该开关，保持默认；不拦截本机引擎页面 |
| WebView 提供方探测 | `MainActivity.java` / `Diagnostics.java` | 记录 `WebView.getCurrentWebViewPackage()` 包名/版本到启动日志；诊断桥已暴露 `webview` 字段 | OEM 缺 WebView 时可与“引擎崩溃”区分，不把无 WebView 误判成引擎失败 |
| 调试通道 | `WebBridge.java` | `WebView.setWebContentsDebuggingEnabled(debuggable)`，仅可调试构建开启 | release 包关闭本地 DevTools/CDP 附加入口；调试/冒烟构建仍可 CDP 回归 |
| 文件/内容访问 | `MainActivity.java` / `WebBridge.java` | `setAllowFileAccess(false)`、`setAllowContentAccess(false)` 保持关闭 | 凭据隔离未放宽 |
| 第三方 Cookie | `MainActivity.java` | `setAcceptThirdPartyCookies(web, false)` 保持关闭 | 主界面上下文隔离 |
| 混合内容 | `MainActivity.java` | 保留 `MIXED_CONTENT_ALWAYS_ALLOW` | 主界面只加载本机 `127.0.0.1` 引擎，阅读器图片经本机引擎代理回源；未改成面向站外的策略。登录页 `LoginActivity` 加载用户手动指定的第三方站点，其混合内容/第三方 cookie 为该上下文既有设计 |

**仍未做（避免改坏现有功能，列为后续 Should）**：
- 网络安全配置 `networkSecurityConfig`：整体明文流量仍由 `usesCleartextTraffic="true"` 放开，
  后续可限定仅放行 `127.0.0.1/localhost`，其余强制 https（待真机样本确认回源链路后落地）。
- WebView 版本下限兜底：尚未在启动时检测系统 WebView 过旧并引导升级；当前仅记录提供方版本。
- 多窗口/分屏：未在 Manifest 声明 `resizeableActivity` 或多窗口回调，折叠屏/平板分屏待真机评估。
- 自动化入口：`audit-loop/work-5.0.0-alpha.12/beta/evidence/real_device_smoke.ps1`（枚举物理机 + 采集厂商指纹 + 调 `scripts/android_smoke.ps1` 冒烟）；模拟器回归见 M4/M9 相关证据。

## 1. 代码侧已锁定的兼容性现状（Manifest / MainActivity 审计）

| 项 | 现状 | 位置 | 说明 |
|---|---|---|---|
| 网络权限 | INTERNET / ACCESS_NETWORK_STATE | `AndroidManifest.xml` | 基础联网与状态探测齐备；未申请 ACCESS_WIFI_STATE。 |
| 安装未知来源 | REQUEST_INSTALL_PACKAGES | `AndroidManifest.xml` | Android 8+ 安装更新包需要该权限；系统仍可能弹出“允许安装未知来源”引导。 |
| 通知权限 | POST_NOTIFICATIONS + 运行时申请 | Manifest；`MainActivity.java:426,435` | Android 13+ 运行时申请，未授权不硬发通知（`UpdateChecker.notifyUpdate` 内有守卫）。 |
| 屏幕方向 / 尺寸重建 | `configChanges="orientation\|screenSize\|keyboardHidden"` | Manifest MainActivity | 旋转/键盘弹起不重建 Activity，减少 WebView 重载与断点丢失。 |
| 软键盘 | `windowSoftInputMode="adjustResize"` | Manifest MainActivity | 键盘弹出时重排，不压住输入。 |
| RTL | `supportsRtl="true"` | Manifest application | 镜像布局开关已声明。 |
| WebView JS / DOM | JavaScriptEnabled、DomStorage、DatabaseEnabled | `MainActivity.java:172-174` | 本地引擎页面所需。 |
| 缩放 | setSupportZoom(false)、setBuiltInZoomControls(false) | `MainActivity.java:177-178` | 阅读器禁用系统缩放，避免双指手势与面板拖高冲突。 |
| 文件 / 内容访问 | setAllowFileAccess(false)、setAllowContentAccess(false) | `MainActivity.java:186-187` | 凭据隔离；页面不能读本地文件。 |
| 第三方 Cookie | setAcceptThirdPartyCookies(web, false) | `MainActivity.java:185` | 关闭跨站 cookie。 |
| 外部导航拦截 | 仅放行 127.0.0.1/localhost，其余 shouldOverride 拦截 | `MainActivity.java:194-204` | 页面不跳到站外。 |
| 返回键 | onBackPressed → JS `MJReaderBack.handleBack()`，260ms 超时回退 legacyBack | `MainActivity.java:785` | 阅读器内返回优先关面板/回退章节，再退桌面。 |
| FileProvider | authorities `${applicationId}.fileprovider`，grantUriPermissions | Manifest；`res/xml/file_paths.xml` | 更新包安装经 FileProvider 授予临时读权限。 |
| 明文流量 | usesCleartextTraffic="true" | Manifest application | 本地 127.0.0.1 引擎需要；更新 apkUrl 原生层只接受 https。 |

## 2. 厂商矩阵（待真机验证）

> 状态口径：✅ 已代码锁定（不代表真机验证）；⏳ 待真机；— 当前版本不涉及。
> 真机复测方法：开启开发者模式 + USB 调试，`adb devices` 可见后跑 `real_device_smoke.ps1`；交互项按第 3 节人工清单走查并截图/logcat 留证。

| 厂商 / 系统 | WebView 触摸与面板拖高 | 双指/系统缩放 | 返回键 | 安装未知来源引导 | 后台保活 / 电池优化 | 文件选择 | 网络权限 |
|---|---|---|---|---|---|---|---|
| 华为 HarmonyOS（含 Next） | ⏳ 待真机 | ✅ 代码禁用 | ⏳ 待真机 | ⏳ 待真机 | ⏳ 待真机（鸿蒙后台管控较严，需人工加锁/允许后台） | — | ⏳ 待真机 |
| 荣耀 MagicOS | ⏳ 待真机 | ✅ 代码禁用 | ⏳ 待真机 | ⏳ 待真机 | ⏳ 待真机 | — | ⏳ 待真机 |
| 小米 MIUI / HyperOS | ⏳ 待真机 | ✅ 代码禁用 | ⏳ 待真机 | ⏳ 待真机 | ⏳ 待真机（自启动/后台弹窗需人工确认） | — | ⏳ 待真机 |
| OPPO ColorOS | ⏳ 待真机 | ✅ 代码禁用 | ⏳ 待真机 | ⏳ 待真机 | ⏳ 待真机 | — | ⏳ 待真机 |
| vivo OriginOS | ⏳ 待真机 | ✅ 代码禁用 | ⏳ 待真机 | ⏳ 待真机 | ⏳ 待真机 | — | ⏳ 待真机 |
| 三星 One UI / Android | ⏳ 待真机 | ✅ 代码禁用 | ⏳ 待真机 | ⏳ 待真机 | ⏳ 待真机 | — | ⏳ 待真机 |

备注：
- 应用当前**未实现文件选择器**（WebChromeClient 未覆写 `onShowFileChooser`），版本内也无本地文件导入入口；后续若加“本地导入”需补文件选择回调与权限。
- 鸿蒙 Next 若不能直接安装 APK，沿用既有卓易通/兼容通道验证；本轮不具备该环境，未实测。
- 后台保活/电池优化是厂商系统行为，应用侧只能引导用户加白名单；不申请后台保活相关权限（当前无前台服务/下载常驻）。

## 3. 真机人工走查清单（有真机后逐项打勾留证）

1. **安装**：全新安装成功；覆盖安装同签名旧版不报错；首次启动不白屏/不闪退。
2. **首启与引擎**：等待引擎就绪标记出现；首页/书架/聚合页可点；0 FATAL EXCEPTION（logcat 落盘）。
3. **阅读器触摸**：进入一部作品，章节页可点；正文页翻页/点击不丢手势；译文面板把手可拖动、**带译文长列表与空列表两种情况下高度都有可观测变化**（M9 验收点）。
4. **返回键**：阅读器内返回先关译文面板/回章节，再退上级；桌面返回不崩；进程存活。
5. **缩放**：双指捏合不触发 WebView 系统缩放（阅读器禁用）。
6. **未知来源安装**：设置页触发更新检测，系统安装器能拉起；取消安装后旧包仍在、版本不变（M8 往返，apkUrl 需 https）。
7. **通知权限**：更新提醒开关触发通知授权弹窗；拒绝授权不崩溃。
8. **后台/保活**：切后台再回前台，WebView 状态与断点保留；相机/清理工具杀掉后冷启可恢复上次阅读。
9. **网络**：Wi-Fi 与蜂窝切换后页面可恢复；离线状态下不崩，离线队列正常。
10. **厂商指纹留档**：品牌/型号/Android SDK/WebView 版本/ABI 写入 `real-device-smoke.json`。

## 3.5 运行态多规格剖面（alpha.13，模拟器内，非真机）

工具链现状：仅在位 android-34/36 default x86_64 系统镜像，无额外平板/折叠系统镜像，`adb devices` 无物理/云真机。用运行态 `wm size` / `wm density` 跑四组视口剖面，脚本 `audit-loop/work-5.0.0-alpha.13/beta/evidence/m5_profile_matrix.ps1`，结果 `evidence/m5-profiles/m5-profile-matrix.json`。

| 剖面 | 尺寸 / 密度 | 启动 | 渲染 | FATAL |
|---|---|---|---|---|
| phone | 720×1280 @320 | 成功 | 手机竖屏布局，底部 Dock | 0 |
| tablet | 1200×800 @240 | 成功 | 宽屏顶栏导航 + 全宽搜索条 | 0 |
| fold | 720×640 @320 | 成功 | 短屏布局，Dock 与内容有轻微重叠，不崩 | 0 |
| phablet | 1080×2400 @420 | 成功 | 高 dpi 竖屏布局 | 0 |

限制：以上为 AOSP 默认镜像运行态剖面，**不等同于**华为/荣耀/小米/OPPO/vivo/三星真机 WebView、OEM 皮肤、字体缩放、后台保活与电池管控表现；剖面结束已 `wm size/density reset` 恢复基线。

post-build（50013，API34 模拟器）补测：tablet 1200×800@240 剖面下阅读器可打开种子 CBZ，漫画图页、工具栏（页码/漫画翻译/自动译/书签/批注/离线/阅读设置等）正常渲染，0 FATAL；译文面板节点在 DOM 内（`#translations` flex，offH=120），折叠态把手 `#translation-grip` 为 `display:none`，宽屏下未重复展开拖高手势（拖高手势以手机竖屏 M9 双机实测为准）。宽屏两栏/窄栏切换的逐手势验证仍待真机样本。证据 `evidence/m5-profiles/tablet-reader.png`、`tablet-panel-drag.png`、`m5-tablet-reader.json`。

## 4. 本轮未做的加固（避免改坏现有功能，列为后续 Should）

> 多窗口/分屏、网络安全配置、WebView 版本兜底三项与 §0 末节一致；本节仅补充其余项。

- 应用未申请 `REQUEST_IGNORE_BATTERY_OPTIMIZATIONS`；保活引导由设置页人工说明，不做系统级绕过。
- 文件选择器：仍未实现 `onShowFileChooser`，版本内也无本地文件导入入口；后续加“本地导入”需补文件选择回调与权限。
