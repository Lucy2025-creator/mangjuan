## 当前版本：5.0.0-alpha.20（源码包 2026-12-27）

# 漫卷 · Mangjuan

> 面向漫画与轻小说的一站式聚合阅读器：多源搜索、严格可读来源、沉浸阅读、AI 视觉翻译、离线缓存与桌面 / Android 双端同步。

漫卷把分散在各站的漫画、轻小说与文字小说统一到一个干净、快速、可验证的阅读入口。它支持按作品聚合搜索、逐话换源、图片与文字阅读、阅读进度与书架同步，并通过**严格四段验收（搜索 → 目录 → 章节 → 首图 / 正文）**保证来源真实可用，而不是只看“能搜到”。

## 核心能力

- **多源聚合搜索**：聚合漫画、轻小说与文字小说来源，支持别名 / 译名 / 多语言召回、纠错提示、搜索状态保留与分层结果展示。
- **严格来源平台**：来源包导入 / 导出、健康度与隔离机制、适配器契约测试；只接纳真实可读来源，自动过滤广告页、导航页、封面与缩略图等假阳性，不绕过付费墙、DRM、登录或验证码。
- **沉浸式阅读器**：左右点按翻页、跟手滑动、断点续读、邻居页预取、图片 / 文本阅读、纸色与护眼模式、亮度与暖度调节、HDR / SDR 观感增强、译文面板折叠与拖高。
- **AI 视觉翻译**：接入视觉语言模型与 `manga-translator-ui` 桥接，支持生肉漫画 OCR + 翻译、自动 / 按需翻译、翻译缓存、模型推荐与回退链、术语表与质量评分。
- **离线 / 同步 / 阅读数据**：SQLite 默认启用的内容中枢，支持备份与回滚、zip / JSON 导出导入、口令完整性校验、批量离线队列、续传与来源偏好同步。
- **桌面 + Android**：桌面端基于 Python 本地服务与 Web 前端；Android 端使用 Gradle + Chaquopy 打包完整本地引擎，内置更新提示、下载与安装链路。
- **反馈与可观测性**：软件内免登录反馈通道、本地 outbox 兜底、诊断日志与崩溃首因落盘。

## 下载与快速开始

当前版本：**5.0.0-alpha.20**（2026-12-27）

- **Android APK（alpha 通道，pinned 调试证书）**：[`mangjuan-5.0.0-alpha.20.apk`](https://github.com/Lucy2025-creator/mangjuan/releases/download/v5.0.0-alpha.20/mangjuan-5.0.0-alpha.20.apk)（versionCode 50020，arm64-v8a / x86_64，可覆盖升级旧 alpha）
- **Android APK（prod 渠道，正式 keystore 签名）**：[`mangjuan-5.0.0-alpha.20.prod.apk`](https://github.com/Lucy2025-creator/mangjuan/releases/download/v5.0.0-alpha.20/mangjuan-5.0.0-alpha.20.prod.apk)（包名 `com.mangjuan.reader.prod`，与 alpha 包并存；正式密钥仅在仓库外，升级迁移见 [`docs/RELEASE_SIGNING.md`](docs/RELEASE_SIGNING.md)）
- **完整源码包**：[`mangjuan-source-5.0.0-alpha.20.zip`](https://github.com/Lucy2025-creator/mangjuan/releases/download/v5.0.0-alpha.20/mangjuan-source-5.0.0-alpha.20.zip)（每个 Release 同步上传完整源码、LICENSE、BUILDING 与校验清单）
- **GitHub Release**：<https://github.com/Lucy2025-creator/mangjuan/releases/tag/v5.0.0-alpha.20>
- **远端更新清单**：<https://raw.githubusercontent.com/Lucy2025-creator/mangjuan/main/app-manifest.json>

本版重点：严格四段来源闸门 **registered 1116 / searchable 518 / readable 359 / novel 101 pass=true**（较 alpha.19 各 +5/+5/+5/+4，新增 4 个文字小说 + 1 个漫画，均真实四段通过；readable/novel 拉伸目标 380/110 未达，如实保留差距）；VL 视觉模型落地项目受控目录 `models/ollama/`（`qwen2.5:7b` + `qwen2.5vl:3b/7b`，逐层 SHA-256 校验，`scripts/mtu_model_server.ps1` 支持 `-Offline`），完成 6 样张真实多模型对比与 `/api/tags → 本地清单 → 空集合` 自动回退；正式 keystore 完成 `E:` 第二处 MJSEAL1 认证加密离线备份与恢复演练（证书 pin 一致）；反馈新增免 token GitHub 预填 Issue 人工备选与 auto→GitHub 回退，ntfy 通路真实 E2E 回读四字段匹配；阅读器/前端深链逐项点击 **22/24 PASS**（目录切章、小说正文、断点续读、译文面板、登录自助、搜索状态保留、推荐 tag 快切、打卡持久、更新卡均通过；仅图页按需出页 1/1 定性差异），并修复 ws-im 作品页定位与 `reader.js` provider 回退；固定 20 部验收 **20/20（15 漫画 + 5 文本小说，每部 8 话/章）**；Android `UpdateChecker` 下载后校验 manifest `sha256/size` 并隔离坏包。无物理真机、无用户真实站点账号、无 `GH_FEEDBACK_TOKEN`、`E:` 备份仍挂载待持有人拔下离线保管，仍按 alpha.20 不宣称 beta.1。

### 桌面端运行

需要 Python 3.10 或以上：

```powershell
python -m pip install -r requirements.txt
python server.py --open
```

打开 <http://127.0.0.1:8765/> 即可使用。

### Android 构建

Android 工程位于 `mobile/pyapp/`，使用 Gradle wrapper 构建，纯 Python 依赖走 `mobile/python-wheels/` 本地 wheels。详细构建、签名与发布说明见 [`BUILDING.md`](BUILDING.md) 与 [`docs/RELEASE_SIGNING.md`](docs/RELEASE_SIGNING.md)。

## 工程结构

```
server.py / *.py              # 桌面后端、来源适配器与 API
*.html / *.js / *.css         # 桌面 Web 前端与阅读器
source-packs/                 # 来源包与适配器配置
sources-extra*.json           # 扩展来源索引
aliases.json / catalog.json.gz # 别名与目录索引
tests/                        # 单元、契约与回归测试
mobile/pyapp/                 # Android Gradle 工程（Java + Chaquopy Python）
mobile/python-wheels/         # Android 离线 Python wheels
scripts/                      # 构建、校验、发布与清理脚本
docs/                         # 构建、签名与兼容性文档
audit-loop/                   # 验收报告、路线图与发布证据
```

## 质量与路线

- 当前基线：**1406 项测试通过（4 skipped）、4330 subtests**、固定 **20 部作品（17 漫画 + 3 文本小说）严格验收 20/20（每部 5 话/章抽样）**、来源闸门（注册 1099 / 可搜索 501 / 严格可读 342 / 小说 92）通过、MTU 日/英/韩真实链路 6 页 31/31、UI 与交互回归通过、API34 / API36 模拟器 smoke PASS（公网 M8 因宿主 GitHub TLS 不可达 PARTIAL，本地镜像闭环证据保留）。
- 详细路线、阶段门槛与 Beta / 5.0 稳定目标见 [`audit-loop/ROADMAP-5.0.md`](audit-loop/ROADMAP-5.0.md)。
- 当前仍为 alpha 版本：真机 OEM 兼容、真实站点登录后复测、正式签名切换与部分更新闭环仍在推进中，项目会持续按严格验收迭代。

## 许可证

本项目采用 [MIT License](LICENSE)。第三方开源组件与外部服务遵循各自许可证。

### 4.2.5 变更存档

- **Android 安装包**：`mobile/mangjuan-4.2.5.apk`（versionCode 40250，arm64，调试证书可覆盖安装）  
  GitHub Release：<https://github.com/Lucy2025-creator/mangjuan/releases/tag/v4.2.5>
- **当前数据**：注册 **1073**（适配器 688 + 目录 385）/ 可搜索 **442** / 严格四段可读 **360** / 轻小说可读 **130**。
- **验收状态**：固定 12 部验收 12/12、全量 50 项单元测试通过、移动端 UI 回归 pass=true、来源闸门四项全部通过；严格四段可读达到 5.0 开工基线（≥360）。
- **来源平台**：`sourcepack.py` + `source-packs/` 提供来源包导入/导出、版本号、启停、校验与可选 Python 适配器；`source_contract.py` 按搜索→目录→首话→首图/正文严格四段验收，并带 tier、contract、fixture 视图；分层调度已接入搜索。
- **本轮来源变更**：通用阅读器新增搜索表单发现（POST/GET）、403/404 手机 UA 重试、目录入口跟随、章节/分页识别与 base64 正文解码等修复；新增青豆小说、搜狗小说网、言情中文、17K小说网、四月天、八零中文、就去看网、笔趣阁55/36/13/70/123、笔下文学、女仆中文、燃文小说、无错、潇湘文学、QQ小说、经典小说网、同人小说等中文小说来源，并接入 mangarawjp、manganel、biquge7.xyz、fareeqx、lectovela 等来源及若干 Legado 恢复源；不纳入成人站、不绕过付费墙或 DRM。
- **移动端构建**：纯 Python 依赖固定走 `mobile/python-wheels/` 本地 wheel 缓存；同步脚本 `mobile/sync_app.ps1`，Gradle 构建目录 `mobile/pyapp`，发布脚本 `audit-loop/publish_release.py`。

4.2.5 变更说明见 [`audit-loop/release-4.2.5.md`](audit-loop/release-4.2.5.md)，5.0 规划与基线见 [`audit-loop/ROADMAP-5.0.md`](audit-loop/ROADMAP-5.0.md)。

## 手机版 3.7

Android 包：[`mobile/mangjuan-3.7.apk`](mobile/mangjuan-3.7.apk)（arm64，versionCode 370，调试证书可覆盖安装）。GitHub 发布页：<https://github.com/Lucy2025-creator/mangjuan/releases/tag/v3.7>，App 内更新已默认检查这个仓库。

这一版把「网页套壳」往真正的软件推进了一大步，同时补齐了发现、聚合和提醒：

- **来源**：登记来源增至 **490 个**（176 个内置 + 314 个候选，开启「候选源」后一起搜）。新增 **笔趣阁365**、**无忧书城** 两家中文本，搜索、全量目录、正文内读均已接通；两家都做了直连优先和代理回退。上一轮 TLS 绕过仍保留：漫画柜、刺猬猫、MangaPill 图床可直连。
- **候选源默认开启**：`search.wide` 默认 `true`，搜索会带上候选源；设置页仍可关闭。
- **自动更新真正落地**：App 启动后 6 小时节流检查 GitHub Releases，发现新版发系统通知；设置页可手动检查、下载并安装。3.7 APK 已通过 GitHub API 上传到 `Lucy2025-creator/mangjuan` 的 `v3.7` Release，资产名 `mangjuan-3.7.apk`（66,735,707 B）。App 内「发布到仓库」仍支持用 Token 自动建仓库、建 Release、替换旧 APK。
- **现代化 UI**：新配色、aurora 背景、glass 顶栏、渐变标题、搜索框光晕、卡片抬升、标签 chips、推荐卡、追更徽标；控件有按压/展开/下拉动画，并支持 `prefers-reduced-motion` 降级。
- **页数球可拖动**：阅读器右下角页码球可拖到任意位置，按视口比例记忆，窗口变化后自动夹回可视区；拖动结束 350ms 内拦截误触目录。
- **跨源聚合**：聚合页可自由勾选来源、排除章节、逐话换源；保存成独立「聚合书」，封面默认取第一个来源，标题保持原作品名，写入书架，详情页可筛选章节、继续阅读、移除或重新聚合。
- **推荐 + tag**：首页按 16 个中文 tag 拉 Bangumi 热门书籍，失败回退 AniList；每张卡可直接全源搜索。
- **联想与错别字纠正**：百度/360 联想 + 本地标题池 `difflib` 纠错，下拉支持键盘上下/Enter/Esc，纠错项置顶。
- **追更与热门提醒**：收藏/续读作品与 `updates.json` 基线比对，首页显示「N 部有更新」；同时抓 DM5 首页更新板块展示热门更新，点卡片直达最新话。
- **原生外壳**：原生启动页、原生底部导航（首页/书架/聚合/设置）、状态栏与导航栏染色、通知权限、WebView UA 标识；正文仍是 WebView，后续可继续把首页/书架列表原生化。

桌面端已用 8795 服务 + Playwright 验收：首页推荐 10 张、标签 16 个、联想 10 条、聚合页选源/换源/保存、聚合书详情、追更/热门渲染均通过；两家新来源的搜索、337/2088 话目录、首章正文均实测可读。真机安装尚需在手机上覆盖安装 APK 后复验。

## 手机版 3.4

Android 包 `mobile/mangjuan-3.4.apk`（arm64，调试证书可覆盖安装）。versionCode 340。这一版把翻译做成「不用管它」的状态。

### 翻页自动翻译（3.4）

以前自动翻译藏在一个前置条件里：**翻译面板必须一直开着**，收起面板就自动关掉自动译——等于假的。现在拆成独立开关：

- 阅读器工具栏新增常驻按钮 **「自动译」**，开了就高亮，关了就是普通按钮。状态跟着走，换章、退出重进都记得。
- **面板不用开**。翻页后在后台翻译当前页，译文以页内文字的形式直接叠在漫画页上（截图见 `audit-loop/shots/auto-translate-2.png`）。
- **双页排版一次翻两页**，不会出现右页空着。
- **提前预译**：每翻过约 6 页，把当前位置往后 18 页丢给后台预翻译队列。翻到时命中磁盘缓存，基本是秒出。预译会让位给当前页的交互翻译，不会抢。
- **失败静默重试一次**（网络抖动时不至于翻过去一片空白）。
- 按钮在翻译时半透明，翻完恢复。

实测（Playwright + Edge，390×844，接一个假翻译端点跑真链路）：第 1 页开启自动译 → 页内出现 3 条译文且面板保持收起 → 逐页翻到第 6 页，每页都自动出现译文 → 关掉开关再翻页，第 7 页无译文。全程 0 个 JS 报错。

> 翻译后端没变：手机端仍是 ML Kit 离线 OCR + NMT，桌面仍是 Ollama / OpenAI 兼容接口。自动译只是触发方式的改变，不换模型。

## 手机版 3.3

Android 包 `mobile/mangjuan-3.3.apk`（Chaquopy，arm64，调试证书可覆盖安装）。versionCode 330。

### 网络出口（3.3 新增）

大量境外站从国内直连会超时，但本机常驻的代理能通。漫卷把「怎么出网」做成一个显式设置：

- **自动识别**：默认扫 `127.0.0.1` 上的 7897 / 7890 / 7891 / 10809 / 10808 / 1080 / 2080 / 8080 / 8889，命中即用。
- **手动指定**：设置页可填任意 `http://host:port`，保存后立即生效。
- **整链路生效**：`providers.fetch` 统一注入代理，正文、目录、图页、翻译请求都走同一个出口；代理本身挂掉时自动退回直连。
- **站点体检**：设置页「站点体检」逐个测当前出口下每个来源主页的连通性与延迟。本机实测 **80 / 90 个来源可通**。
- **手机**：填电脑的局域网地址（代理软件开 allow-lan），例如 `http://192.168.1.10:7897`。

### 新来源（3.3 新增）

| 来源 | 语种 | 能力 |
| --- | --- | --- |
| **MangaFox**（fanfox.net） | en | 搜索、章节目录、内读。图页地址藏在 packer 混淆里，已内置解包器还原 `newImgs` |
| **MangaTown**（mangatown.com） | en | 搜索、章节目录、内读（图页为明文 `<img class="image">`） |
| **MangaHere**（mangahere.cc） | en | 同上同族站点（该域名当前偶发超时） |
| **漫客栈**（mkzhan.com） | zh | 搜索、章节目录、内读，走公开 JSON 接口 |

实测：《One by One》在 MangaFox / MangaTown 各 17 页逐页取图成功（41 KB / 页 JPEG）。

### GitHub Releases 自更新（3.3）

设置页「应用更新」支持两种方式，**GitHub 优先**：

- **GitHub 仓库**：填 `用户名/仓库名`。App 直接查 `api.github.com/repos/{repo}/releases/latest`，用 tag 当版本号（`v3.3` → 330），下载该 release 里最大的 `.apk` 资产并调系统安装器。公开仓库不需要 token。
- **自建清单**：填 `manifest.json` 地址，格式 `{"versionCode":330,"versionName":"3.3","apkUrl":"…","sha256":"…","changelog":"…"}`。

一步发版：

```powershell
pwsh mobile/publish_update.ps1 -GitHub "你的用户名/仓库名" -Token "ghp_xxx" -Changelog "更新说明"
```

脚本会创建 tag、建 release、上传 APK 资产，并生成本地 `app-manifest.json`。之后每次 `versionName` 加一、重跑这条命令即可，手机打开 App 会自动提示更新。

> 版本号约定：`versionCode = major*100 + minor*10 + patch`，所以 `3.3 → 330`、`3.4 → 340`。改 `build.gradle` 时按这个规则走，GitHub tag 解析才能对得上。

## 手机版 3.2

Android 包 `mobile/mangjuan-3.2.apk`（Chaquopy，arm64，调试证书可覆盖安装）。本轮新增：

- **新来源·漫客栈（mkzhan.com）**：中文原创漫画站，搜索走服务端渲染搜索页，目录与正文走公开 JSON 接口（`comic.mkzcdn.com/chapter/v1/`、`chapter/content/`），无需登录。实测《仙武帝尊》目录 914 话、首话 35 页逐页可下载。已纳入默认搜索与跨源聚合。
- **遗留源接桥**：漫蛙、GlobalComix 与此前的 dm5/极速/漫画人/漫画柜/嬉皮一样，通过 App 内 WebView 桥在手机上内读（桌面仍走 Playwright）。
- **缓存与加速**：图页落盘缓存（`image-cache/`，上限 2 GB，LRU 裁剪），服务完当前页后后台预取后两页；已打开的章节离线可读。
- **翻译**：仍只翻当前页；译文按页落盘缓存（`translation-cache/`），新增「整话预翻译」后台排队，交互翻译优先让位。手机端默认 ML Kit 离线 OCR+NMT。
- **个人主页**：续读节点、收藏、搜索历史、阅读统计（`userdata.json`），首页「我的」面板渲染。
- **返回保态**：搜索结果存 sessionStorage，半小时内返回不重搜。
- **侧边导航**：连续翻页时悬浮按钮显示当前页/总页，点击开目录与书签；翻页自动记录阅读节点。
- **跨源聚合**：`/merge?title=…` 按话数对齐不同来源的目录，每话选优先源并列出备选，拼出更完整的可读目录（有翻译时可无视语言差异）。
- **候选源扇出**：搜索页「扩大搜索」开关把已验证可读的候选源纳入扇出。
- **App 自更新**：启动时按设置的更新清单地址检测新版，提示下载并经系统安装器安装，不必每次手动找包。

### 自更新配置

清单格式 `{"versionCode":7,"versionName":"3.2","apkUrl":"https://…/mangjuan.apk","sha256":"…","changelog":"…"}`。

```powershell
# 生成 app-manifest.json，并把 APK 与 manifest.json 拷到托管目录
pwsh mobile/publish_update.ps1 -ApkUrl "https://你的域名/mangjuan.apk" -Changelog "更新说明" -HostDir "D:\hosting"
```

把 App「设置 → 应用更新 → 更新清单地址」填成托管后的 `manifest.json` 地址即可。局域网内也可直接用桌面服务：清单地址填 `http://<桌面IP>:8795/api/app-update`，APK 由 `/app.apk` 提供（`publish_update.ps1 -ApkUrl "http://<桌面IP>:8795/app.apk"`）。未配地址时不打扰。

## 阅读器

- 漫画可用单页、双页和连续滚动，切换从右到左或从左到右。支持适合整页、适合宽度、原始尺寸、100%–300% 缩放、亮度、快捷键、触屏翻页、全屏、书签和页码跳转。
- 到达一话的最后一页时，翻页按钮会切换为「下一话」。章节目录可从工具栏或章末打开，并标出当前话。MangaDex 已保存的章节也可以联网查目录，续读使用同一语言。若相邻话缺失，按钮显示可跳转的话数。
- 单页、双页和手动跳页都会保留当前图页，等目标图页解码后再切换。阅读时预取相邻页，临近话末预取下一话开头。换话在同一页面完成，浏览器前进、后退可恢复对应章节和进度。
- 目录可按话数、标题或语种筛选，显示符合条件的章节数。筛选后只剩一个结果时可按回车打开。支持分页的来源按当前目录页筛选。底栏可拖动进度或输入页码，提供图片尺寸的条漫会提前为图页留出空间，恢复进度和跳页时可直接定位。阅读设置有深色、暖色、浅色背景，首页可直接续读最近一话。
- 小说可调字号和纸张。书架显示最近阅读、自动恢复进度，可按书名或最近阅读排序。支持导入 CBZ、ZIP 图包、EPUB 和 TXT。EPUB 保存正文、目录、正文文件顺序和文件自带的版本标识。阅读器显示作者、出版社和通过校验的 ISBN。已经导入的 EPUB 可用原文件重新导入来补齐版本信息，同一文件沿用原书架条目和阅读进度。
- 菠萝包轻小说支持卷名和章名同显的公开章节目录。阅读已保存的章节时，也可以联网打开原站目录。
- Kakuyomu 搜索结果可打开公开目录，小说顶部和章末均有相邻章节入口。《Marry You》的公开目录共 1 篇。《すべてを失って身売りした少女にすべてを与えてみた結果》的公开目录共 32 篇，已在浏览器核对续读和返回。
- 上百话的完整目录每次显示 100 条，话数和标题仍搜索整个目录。长目录可直接跳到指定目录页，阅读中打开目录时定位到当前话。
- 已开放且能内读的漫画和小说可按章节保存。漫画导出 CBZ，小说导出 TXT。
- 首页搜索也匹配已保存和导入的书架内容。已保存的章节可离线打开。
- 首页搜索框也能粘贴来源的作品或章节网址。支持的作品链接打开章节目录，支持的章节链接直接打开正文。
- 《废柴风纪委员和迷你裙JK》也以《一根筋的风纪委员与裙长不当的JK》收录。再漫画列出 109 个章节入口，第 1 话 23 页和动漫屋第 1 话 22 页均已保存并逐页解码。Comic DAYS 的日文版在原站查看。MangaDex 的英文第 78 话已保存。[搜索此作品](http://127.0.0.1:8765/?q=%E5%BA%9F%E6%9F%B4%E9%A3%8E%E7%BA%AA%E5%A7%94%E5%91%98%E5%92%8C%E8%BF%B7%E4%BD%A0%E8%A3%99JK) · [再漫画章节目录](http://127.0.0.1:8765/reader?source=zaimanhua&url=https%3A%2F%2Fmanhua.zaimanhua.com%2Fdetails%2F47889) · [离线阅读第 1 话](http://127.0.0.1:8765/reader?local=fffa498745f3a63235ebc823d68fa1eb)
- 《游戏人生 第二章 东部联合篇》英文第 1 话已保存并逐页解码，共 46 页。原版漫画有 Niconico 日文原站入口。轻小说的角川目录含从 2012 年第 1 卷开始的卷册与 BookWalker 官方试读，试读在 BookWalker 打开。[聚合搜索](http://127.0.0.1:8765/?q=%E6%B8%B8%E6%88%8F%E4%BA%BA%E7%94%9F) · [离线阅读](http://127.0.0.1:8765/reader?local=1cd298e1e953bf4934aaa22391f0b57e)
- 星海社《小智是女孩啦》第 1 话已保存并通过日译中页内显示测试。星海社漫画目录中保留了部分已有出版版、但原站已撤下正文的章节链接。[离线阅读](http://127.0.0.1:8765/reader?local=4c093b8a373c7f4fb3ba1fe11efe5758)
- 连载卡会逐步显示章节验证结果。「只看已验证」保留已保存或通过本次检查的入口。每次检索最多自动检查 8 个候选，打开最多两个目录章节，解码一个页面或检查小说正文。搜索结束后分别显示通过检查的正文和试读。咚漫、WEBTOON 和 NAVER WEBTOON 的章节目录支持分页。

## 漫画页内翻译

首次发起翻译时，漫卷检查本机 Ollama 和模型。服务未启动时会尝试自动启动。默认模型是 `qwen3-vl:4b`。模型缺失、识别超时、译文格式无效，或指定语言的识别结果为空时，漫卷会尝试已安装的 `qwen3-vl:4b-instruct`。也可通过环境变量 `MANGJUAN_VISION_MODEL` 指定已安装的 Ollama 视觉模型。

```powershell
ollama pull qwen3-vl:4b
```

打开漫画页后点击工具栏的翻译按钮。有坐标的译文默认显示在漫画页上，面板显示原文对照。可选日译中、英译中、韩译中或自动识别，也可框选对白和开启翻页自动翻译。语言未知的章节和本地图包默认自动识别。连续翻页会排队翻译当前页，失败或未识别到文字时可重试。已有译文在重试失败时保留。识别、翻译与缓存均在本机，耗时受模型启动、排队和图片尺寸影响。密集竖排、小字和角色姓名仍可能有误识别、漏译或定位偏差。

## 来源和历史目录

本次核验的服务登记了 490 个来源键（176 个内置 + 314 个候选），默认搜索使用内置来源，开启「候选源」后使用全部 490 个。搜索、目录和正文的可用性受原站开放范围、登录、地区和临时超时影响。集英社 Jump+、Comic DAYS 和部分 GigaViewer 站点的章节由原站查看器显示。 [来源接口](http://127.0.0.1:8765/api/sources)

漫画来源清单汇总 Keiyoushi、Kotatsu、Hyperion Mihon、Bilalmesk Mihon、Aidoku Community、三个 Paperback 扩展索引、出版及连载平台，以及用户点名的网站。清单按主机名合并 `www.` 变体后共有 2,845 个域名，75 个已接入漫画搜索，其中 42 个域名具备内读适配。同一平台的其他子域名和镜像可能有单独记录。可按站名、域名、语种、接入状态筛选，点名网站的发现和核验情况见清单顶部。[打开清单](http://127.0.0.1:8765/sources) · [清单数据](manga-sources.json)

- 漫画柜收录的《废柴风纪委员和迷你裙JK》抽查目录 108 项，第 1 话和第 2 话分别 23 页、21 页，全部逐页解码。[在漫卷打开目录](http://127.0.0.1:8765/reader?source=manhuagui&url=https%3A%2F%2Fwww.manhuagui.com%2Fcomic%2F31511%2F)
- 包子漫画的《妖神记》抽查目录 1,004 项，第 1 话和第 2 话分别 14 页、13 页，全部逐页解码。[在漫卷打开目录](http://127.0.0.1:8765/reader?source=baozi&url=https%3A%2F%2Fwww.webmota.com%2Fcomic%2Fyaoshenji-taxuedongman)
- 包子漫画按总目录页码均匀抽取 180 / 2,319 页，收录 6,478 条。《死靈法師！我即是天災》第 1、2 话各有 6 个原站子页，合并后分别为 257、274 张切片，已逐张解码。台账抽测的 25 个题名中 22 个通过章节核验。[在漫卷打开目录](http://127.0.0.1:8765/reader?source=baozi&url=https%3A%2F%2Fwww.webmota.com%2Fcomic%2Fsilingfashiwojishitianzai-mantudezhuyuanzhuheiniaoshe_rjogsq)
- GANMA! 从首页、七天连载表和完结列表索引 565 部作品，包含滚动加载后的条目。台账抽测 25 条正文通过。《忠犬令嬢やめたら狼侯爵の溺愛スイッチ入りました！》网页免费目录 5 话、137 页全部解码，浏览器通过话末续读测试。[在漫卷打开目录](http://127.0.0.1:8765/reader?source=ganma&url=https%3A%2F%2Fganma.jp%2Fweb%2Fmagazine%2Fchuken)
- NamiComi 的公开目录收录 3,302 部，其中 3,155 部漫画具有图页适配。本轮逐页核验 20 部候选，14 部已完结漫画共 19 话、663 页通过整部核验。《LORE | REKINDLED》目录 85 话，前三话累计 222 张切片全部解码。[在漫卷打开目录](http://127.0.0.1:8765/reader?source=nami&url=https%3A%2F%2Fnamicomi.com%2Fen%2Ftitle%2Fygbpch2q%2Flore-rekindled)
- NamiComi 新增 8 部整部核验通过的完结漫画，共 15 话、105 页，包含 8 话的《Introverted?》。[查看目录](http://127.0.0.1:8765/reader?source=nami&url=https%3A%2F%2Fnamicomi.com%2Fen%2Ftitle%2FGpsPZCep%2Fintroverted)
- Lackadaisy 官网档案的 174 个入口全部逐页解码，并核对了相邻章节顺序。官网编号从 1 至 175，目录跳过编号 32。台账将其计为公开档案核验。[在漫卷打开目录](http://127.0.0.1:8765/reader?source=lackadaisy&url=https%3A%2F%2Flackadaisy.com%2Farchive.php)
- The Order of the Stick 和 Questionable Content 官网分别列出 1,353 和 5,976 篇公开档案。每站抽取最早两篇、中段一篇和最新两篇，均通过图页解码和相邻篇目链接核验。[The Order of the Stick 目录](http://127.0.0.1:8765/reader?source=oots&url=https%3A%2F%2Fwww.giantitp.com%2Fcomics%2Foots.html) · [Questionable Content 目录](http://127.0.0.1:8765/reader?source=questionablecontent&url=https%3A%2F%2Fwww.questionablecontent.net%2Farchive.php)
- xkcd 官网档案列出 3,333 篇，编号 404 未列出。Sandra and Woo 官网档案从 2008 年起列出 1,335 篇，编号 142、1024 和 1183–1185 未列出。两站均在 Edge 验证从第 1 篇进入第 2 篇并定位目录选中项。[xkcd 目录](http://127.0.0.1:8765/reader?source=xkcd&url=https%3A%2F%2Fxkcd.com%2Farchive%2F) · [Sandra and Woo 目录](http://127.0.0.1:8765/reader?source=sandraandwoo&url=https%3A%2F%2Fwww.sandraandwoo.com%2Farchive%2F)
- Awkward Zombie 官网档案列出 1,009 篇，篇号从 1 到 1,077。Edge 实测从聚合搜索进入档案，筛到第 1 篇并在篇末进入第 2 篇，两篇图页均已解码。[在漫卷打开目录](http://127.0.0.1:8765/reader?source=awkwardzombie&url=https%3A%2F%2Fwww.awkwardzombie.com%2Fawkward-zombie%2Farchive)
- Dinosaur Comics 官网档案从 2003 年起列出 4,534 篇。第 1、2 和 4,551 篇图页已解码，Edge 已验证从搜索到目录、筛选篇号、篇末预加载和续读。[在漫卷打开目录](http://127.0.0.1:8765/reader?source=qwantz&url=https%3A%2F%2Fwww.qwantz.com%2Farchive.php)
- カドコミ的搜索和部分角川刊物条目可打开官方章节目录。目录区分公开话、停止公开话和试读，公开页使用官方播放器。[《ケロロ軍曹》目录](http://127.0.0.1:8765/reader?source=kado&url=https%3A%2F%2Fcomic-walker.com%2Fdetail%2FKC_004726_S)
- Tapas 接入系列目录、分页和话末续读。《10 Years Later》公开 8 话、17 页均已解码，Edge 通过冷加载、预加载、慢网翻页及恢复进度。《The Beginning After the End》16 页目录有 58 话公开及 244 话需原站解锁。Tapas 网文样本《Katherine and Ezra》也可在内置阅读器打开文字章节。[漫画样本](http://127.0.0.1:8765/reader?source=tapas&url=https%3A%2F%2Ftapas.io%2Fseries%2F10-Years-Later) · [分页目录](http://127.0.0.1:8765/reader?source=tapas&url=https%3A%2F%2Ftapas.io%2Fseries%2Ftbate-comic)
- Wuxiaworld 的《我欲封天》可按卷查看公开章节和受限条目数，换卷加载时保留当前目录。第一卷列出 50 个公开章节和 45 个受限条目。已在 Edge 验证第 1 章续读至第 2 章，以及第二卷的受限提示。[作品分卷目录](http://127.0.0.1:8765/reader?source=wuxia&url=https%3A%2F%2Fwww.wuxiaworld.com%2Fnovel%2Fi-shall-seal-the-heavens)
- David Revoy 的《小辣椒与萝卜头》简中、日文和英文各 39 话，三个版本公开目录都从第 1 话核验到第 39 话，每版 363 页。核验范围截至官网当前发布的章节。[日文目录](http://127.0.0.1:8765/reader?source=peppercarrot-ja&url=https%3A%2F%2Fwww.peppercarrot.com%2Fja%2Fwebcomics%2Fpeppercarrot.html)
- 漫画狗的《废柴风纪委员和迷你裙JK》样本目录 107 项，前两话 22 页、20 页均逐页解码，并在浏览器从第一话末页进入第二话。[在漫卷打开目录](http://127.0.0.1:8765/reader?source=dogemanga&url=https%3A%2F%2Fdogemanga.com%2Fm%2FzwkY4bmQ)
- 漫画社的《一人之下》样本目录 800 项，前两话各 18 页均逐页解码，并在浏览器验证从第 1 话末页进入第 2 话。[在漫卷打开目录](http://127.0.0.1:8765/reader?source=mangashe&url=https%3A%2F%2Fwww.311s.com%2Fcomic_13871.html)
- 漫画社已接入公开分类目录分页和作品页。分类目录共 4,608 页，等距抽取 93 页收录 2,258 条。支持 `manhua.5um.net` 和 `manga.5um.net` 两种图源，22 条通过此前的章节抽检。《这也能叫重点中学？》从目录打开序章，浏览器确认可跳到第 39 页并进入下一话。[在漫卷打开目录](http://127.0.0.1:8765/reader?source=mangashe&url=https%3A%2F%2Fwww.311s.com%2Fcomic_48752.html)
- Comic Earth Star 和 Comic Gardo 分别新增 271 和 179 条日文目录记录，涵盖连载、完结与单篇或选集。抽查的原站章节请求返回 HTTP 403，搜索结果提供原站作品入口。 [Comic Earth Star](https://comic-earthstar.com/) · [Comic Gardo](https://comic-gardo.com/)
- 书架默认显示最近五条阅读记录，可展开到全部近期记录。逐页保存的进度会显示在章节卡片上，已有本机副本从书架进本地阅读器。 [打开书架](http://127.0.0.1:8765/reader)
- 阅读器的页码面板已移到主工具栏，打开后保留当前页并自动聚焦，可从长章节直接跳页。慢网回归确认目标图页解码完成前保留当前图页，章末预取后进入下一话，浏览器返回和刷新恢复进度。翻译按钮在目标页仍在加载时会排队，目标图页就绪后才发起识别，避免把译文写到上一页。
- 泰拉记事社、塔卫二记事社和崩坏3官方漫画分别新增 22、6 和 23 条目录记录，51 条均通过章节核验。崩坏3的《新春旅行》《双子：起源》《雾都假日》《绀海篇》共 24 话、432 页通过整部核验。[查看核验台账](http://127.0.0.1:8765/api/coverage)
- 原神国际官网的 12 个语言版本已接入同语言目录和续读。日文版公开目录从序章至第 16 话共 17 话、558 页，全部逐页解码。浏览器实测序章末页进入第 1 话，序章第 7 页显示 18 条日译中。繁中版第 14 话的 22 页全部解码，超过常规大小上限的图页缩放至最长边 4,096 像素并转为 WebP。[日文版目录](http://127.0.0.1:8765/reader?source=genshin-ja&url=https%3A%2F%2Fgenshin.hoyoverse.com%2Fja%2Fmanga) · [繁中版目录](http://127.0.0.1:8765/reader?source=genshin-zh-tw&url=https%3A%2F%2Fgenshin.hoyoverse.com%2Fzh-tw%2Fmanga)
- 漫画160公开总目录 50 页收录 551 条记录，支持新旧图源。已检查 133 条，其中 126 条通过章节核验，7 条暂未通过。《杜鹃的婚约》列出 226 个可内读章节入口，前两话共 100 页通过逐页解码，并在浏览器验证了话末续读。原站标记为试看的章节可在原站查看。[在漫卷打开目录](http://127.0.0.1:8765/reader?source=mh160&url=https%3A%2F%2Fwww.mh160mh.com%2Fkanmanhua%2Fdujuandehunyue%2F)
- G 社漫画的公开总目录 100 页收录 1,668 条记录，可从搜索结果打开作品页。章节目录接口返回 HTTP 403。[搜索《武炼巅峰》](http://127.0.0.1:8765/?q=%E6%AD%A6%E7%82%BC%E5%B7%85%E5%B3%B0) · [G 社漫画总目录](https://m.g-mh.org/manga)

可运行 `python manga_source_inventory.py` 刷新漫画来源清单。可选的 `--probe zh ja` 检查允许直接访问的中文、日文候选首页。抽查记录分辨首页响应、章节解码和整部核验，站点清单的域名总数包含尚未验证正文的候选。

| 新增来源 | 索引记录 | 正文与目录 |
| --- | ---: | --- |
| [漫画1234](https://m.wmh1234.com/) | 3,351 | 覆盖总目录首尾在内的 160 / 2,317 个抽样分页，另有实时搜索。《废柴风纪委员和迷你裙JK》可见 102 个目录入口，第 1、2 话分别有 23、21 页，均已逐页解码。 |
| [嬉皮漫画](https://m.hipmh.com/) | 1,369 | 索引读取公开列表 28 / 28 页。《我独自升级》目录 210 项，可分页和续读。序章已保存并逐页解码，共 120 张条漫切片。 |
| [动漫啦](https://www.dongman.la/) | 22,754 | 公开章节内读。包括《藤崎龙短篇集》在内的 30 部完结作品已逐话逐页核验。 |
| [W漫画](https://www.wmanhua.com/) | 11,874 | 《废柴风纪委员和迷你裙JK》第 1 话 23 页已逐页核验。 |
| [漫蛙漫画](https://manwa.me/) | 19,004 | 《废柴风纪委员和迷你裙JK》第 1 话 23 页已逐页核验。此站品牌显示为「漫蛙漫画」。 |
| [极速漫画](https://www.1kkk.com/) | 42,183 | 《废柴风纪委员和迷你裙JK》第 1 话 22 页已逐页核验。第 103.1 话的原站对不同页码返回重复图页，内读会显示原因。 |
| [爱飒漫画](https://www.kaimanhua.com/) · [漫本](https://www.manben.com/) | 1,608 · 586 | 公开目录和章节内读，已抽测完整章节。 |
| [顶漫画](https://www.dingmanhua.com/) | 11,898 | 作品目录可打开，测试样章的原图服务器超时。 |

### 指定的 13 个地址

| 地址 | 实测结果 |
| --- | --- |
| [再漫画](https://manhua.zaimanhua.com/) | 公开漫画章节内读、保存和导出 CBZ。 [离线样章](http://127.0.0.1:8765/reader?local=fffa498745f3a63235ebc823d68fa1eb) |
| [动漫屋 DM5](https://www.dm5.com/manhua-list/) | 通过公开网页加载漫画图页，依赖 Edge 和 Playwright。 [离线样章](http://127.0.0.1:8765/reader?local=09763116afe3c4b8f675a46d3f3333b9) |
| [漫画人](https://www.manhuaren.com/search/) | 通过公开网页加载漫画图页，依赖 Edge 和 Playwright。 [离线样章](http://127.0.0.1:8765/reader?local=f1b97a407cc8e565d68c72e7294e4cb9) |
| [看漫画](https://www.kanman.com/sort/) | 公开漫画章节内读、保存和导出 CBZ。 [离线样章](http://127.0.0.1:8765/reader?local=5913a506f9a61c5baec33e5b86469b83) |
| [拷贝漫画](https://www.kaobei.org/tag/26/) | 公开漫画章节内读、保存和导出 CBZ。 [离线样章](http://127.0.0.1:8765/reader?local=1224ab8a09ad02255346169d90fc79ac) |
| [菠萝包](https://book.sfacg.com/) | 轻小说公开正文内读、保存和导出 TXT。漫画搜索有结果，所测作品详情返回原站错误页。 [《失业魔王》离线样章](http://127.0.0.1:8765/reader?local=e798b84252d3b5adc70c44a810f51a2e) |
| [极速漫画](https://jisumanhuaa.com.cn/) · [漫蛙](https://manwawanga.com.cn/) · [香香漫画](https://m.xxiangmh.com.cn/) · [漫画台](https://manhuatai.net.cn/) · [新新漫画](https://www.xin-xmh.com.cn/) · [xxcomic.cn](https://www.xxcomic.cn/) · [G 站](https://www.gzhanmanh.com.cn/) | 返回宣传、下载或跳转页。网页测试未获得章节。 |

| 来源或目录 | 收录范围 | 记录数 |
| --- | --- | ---: |
| [Dash X／Super Dash](https://dash.shueisha.co.jp/library/index/) | 2000-07 起的公开卷册 | 1,644 |
| [Gagaga 文库](https://gagagabunko.jp/lineup/) | 2007-05 起，有旧版档案 | 1,294 |
| [讲谈社轻小说文库](https://lanove.kodansha.co.jp/books/) | 2011-12 起的公开年度目录 | 1,122 |
| [TO Books](https://www.tobooks.jp/contents) | 轻小说、漫画和文库目录，最早带日期条目 2011-09 | 2,817 |
| [Overlap 文库](https://over-lap.co.jp/bunko/) | 2013 年起 | 1,038 |
| [Overlap Novels](https://over-lap.co.jp/novels/) | 2015 年起 | 440 |
| [Overlap Novels f](https://over-lap.co.jp/novelsF/) | 2020 年起 | 190 |
| [Overlap 漫画](https://over-lap.co.jp/Form/Product/ProductList.aspx?cat=COM) | 官网可见漫画卷册，带日期记录自 2016 年起 | 1,277 |
| [GC Novels](https://gcnovels.jp/book) · [GCN 文库](https://gcnovels.jp/book?tag=paperback) | 2014-05 和 2021-10 起的官方卷册 | 619 |
| [Earth Star Novel](https://earthstar-novel.com/book/) | 2014-12 起的官方卷册 | 583 |
| [SQEX Novel](https://magazine.jp.square-enix.com/sqexnovel/) | 2021-01 起的官方卷册及公开试读 | 267 |
| [NAVER WEBTOON](https://comic.naver.com/webtoon?tab=finish) | 官方连载与完结目录，含历史作品 | 4,012 |
| [エブリスタ](https://estar.jp/publications) | 2007-12 起的书籍化资料，部分可内读网文原作 | 1,756 |
| [DRE Novels](https://drecom-media.jp/drenovels/product) · [DRE Comics](https://drecom-media.jp/drecomics/product) | 2022-10、2023-10 起 | 224 |
| [Young Ace UP](https://web-ace.jp/youngaceup/lineup/) · [少年 Ace Plus](https://web-ace.jp/shonenaceplus/lineup/) · [Comic Newtype](https://web-ace.jp/comicnewtype/lineup/) | 可见的连载、完结、单篇与试读目录，档案没有可靠发行日期 | 549 |
| [カドコミ · アライブ＋连载目录](https://comic-walker.com/label/alive-plus/contents) | 官网作品索引，公开话和试读可从官方章节目录打开 | 408 |
| [カドコミ · アライブ＋卷册发行目录](https://comic-walker.com/label/alive-plus/release) | 全部 41 页，发行日期跨度 2012-05-02 至 2026-11-28，链接至 BookWalker 或 KADOKAWA Store | 1,220 |
| [Kirapo](https://kirapo.jp/titles) | 按刊物、连载状态和题材公开的作品索引，档案没有可靠发行日期 | 512 |
| [角川 Comic Essay 剧场](https://www.comic-essay.com/comics/) | 全部 31 页公开目录，支持新旧格式的公开章节 | 738 |
| [一迅社文库 Iris](https://www.ichijinsha.co.jp/iris/title/) · [Iris NEO](https://www.ichijinsha.co.jp/iris/title/2026/irisneo) | 官网公开年度目录自 2015 年起，Iris 的 2008–2014 年卷册在现有目录中缺失 | 561 |
| [lightnovel.jp](https://lightnovel.jp/n/) | 有 Kakuyomu 原作入口的书籍化页面 | 21 |
| [MF 文库 J](https://www.kadokawa.co.jp/product/search/?label=55) | 2002-07 起 | 2,529 |
| [电击文库](https://www.kadokawa.co.jp/product/search/?label=330) | 1993 年起持续有记录，另有一条标为 1989-01 | 4,446 |
| [Fantasia 文库](https://www.kadokawa.co.jp/product/search/?label=344) | 1988-11 起 | 3,833 |
| [角川 Sneaker 文库](https://www.kadokawa.co.jp/product/search/?label=154) | 1980 年代有历史记录，另有一条标为 1970-04 | 3,285 |
| [角川 Comics Ace](https://www.kadokawa.co.jp/product/search/?label=106) | 官网卷册目录，最早日期为 1995-02 | 6,781 |
| [新潮文库 nex](https://www.shinchosha.co.jp/nex/) | 全部 17 页公开卷册目录，最早日期为 2014-08。支持原站公开的试读 | 332 |
| [星海社 最前線／ツイ4](https://sai-zen-sen.jp/comics/twi4/) | 主页和站点地图列出的漫画，支持公开章节 | 242 |
| [J-Novel Club](https://j-novel.club/series) | 372 部小说、137 部漫画。小说支持公开文字试读 | 509 |
| [Wuxiaworld](https://www.wuxiaworld.com/novels) | 官网索引列出的中韩小说英文版，支持匿名开放章节 | 255 |
| [GlobalComix](https://globalcomix.com/) | 官方作品索引和公开章节内读，受限卷册标为原站解锁 | 36,664 |
| [MangaTaro](https://mangataro.org/) | 实时搜索与滚动加载的章节目录。已登记《妖神记》《海贼王》两个实测样本 | 2 |
| [WEBTOON](https://www.webtoons.com/) | 新增繁中、西语、法语、德语、印尼语和泰语索引 | 9,790 |
| [拷贝漫画](https://www.kaobei.org/tag/26/) | 全部漫画 29 页和轻小说改编 15 页合并去重 | 1,371 |
| [看漫画](https://www.kanman.com/sort/all.html) | 公开分类总目录 35 页，含部分已撤下正文的条目 | 1,606 |
| [再漫画](https://manhua.zaimanhua.com/sitemap.xml) | 站点地图列出的作品详情，另支持实时检索 | 500 |
| [动漫屋 DM5](https://www.dm5.com/sitemap.xml) | 站点地图的 5 份子目录，另支持实时检索 | 1,000 |
| [漫画人](https://www.manhuaren.com/manhua-list/) | 公开总目录前 120 页，另支持实时检索 | 2,520 |
| [菠萝包轻小说](https://book.sfacg.com/List/default.aspx?PageIndex=1) | 排行榜、分类首页与总目录分段采样，最深到第 10,000 页 | 1,378 |

索引含分卷、多语版本、预告和未标日期的条目。日期依据目录原值，个别早期记录可能是归类或日期误差。[完整来源](http://127.0.0.1:8765/api/sources) · [当前书目总数](http://127.0.0.1:8765/api/coverage)

角川目录的两条早期日期与国立国会图书馆书目有差异。《ハスタール》在角川标为 1989-01，在国会图书馆标为 2001-01。《MAZE☆爆熱時空 7》两处分别标为 1970-04 和 1997-04。Fantasia 早期样本《人外魔境コブの秘密》的 1988-11 在两处一致。 [《ハスタール》](https://ndlsearch.ndl.go.jp/books/R100000002-I000002948109) · [《MAZE☆爆熱時空 7》](https://ndlsearch.ndl.go.jp/books/R100000002-I000002575435) · [《人外魔境コブの秘密》](https://ndlsearch.ndl.go.jp/books/R100000002-I000001954634)

刷新出版和连载目录可运行 `python publisher_catalogs.py all`。可用 `python index_sources.py kaobei kanman zaimanhua dm5 manhuaren sf --manhuaren-pages 120` 刷新指定来源的索引，用 `python index_sources.py terra talos bh3 mh160 gshe` 刷新这些漫画目录。更新后重启服务。

## 复测

独立验收使用 [分片操作与验收标准](AGENT-AUDIT.md)。`comic-audit-baseline.zip` 含全量固定漫画基线的 128 个分片。`agent_audit.py` 逐话逐页生成可回传证据，同一分片可断点续跑。实时覆盖在[来源页](http://127.0.0.1:8765/sources)查看。

`catalog-audit.sqlite3` 记录精确检索、阅读状态与核验结果，以来源和目录链接为主键。主台账核验漫画时解码选定章节的全部图页。条漫按图像宽度检查，文字正文检查实际提取到的内容。`verified_body_titles` 按规范化题名累计至少一话逐页通过的漫画或至少一章正文通过的小说。试读和未完成逐页验证的历史抽查各自统计，只有抽查证据的题名见 `sampled_only_titles`。`verified_all_public_titles` 记录全部公开章节已通过的题名。整部覆盖率要求整部漫画或出版整卷通过。相同作品的不同卷或译名仍可能分别统计。 [全目录核验](catalog-audit.summary.json)

当前统计由核验台账发布，正文通过数包含通过至少一章的作品。长期任务按已登记书目冻结规范化题名基线，保留不同译名和各卷卷名。固定基线包含 230,621 个漫画题名和 32,031 个出版轻小说题名。整部漫画和出版轻小说整卷的实时通过数见接口的 `fixed_title_coverage`。[当前核验统计](http://127.0.0.1:8765/api/coverage)

`publisher_release_years` 按出版目录列出首个和末个已登记年份、逐年记录数、期间缺年的清单、未标年份的记录数及目录地址。日期沿用来源标注。公开档案的逐话进度见 `series_in_progress`，Wuxiaworld 的卷级检查和公开正文章数见 `public_archives`。

| 指定来源 | 抽查可开始内读 |
| --- | ---: |
| 再漫画 | 169 / 172 |
| 看漫画 | 119 / 120 |
| 拷贝漫画 | 159 / 160 |
| 动漫屋 DM5 | 2 / 2 |
| 漫画人 | 4 / 4 |
| 菠萝包轻小说 | 125 / 144 |

```powershell
python audit_coverage.py --all-catalogs --inventory-only
python audit_coverage.py --all-catalogs --collection sqexnovel naver --limit 150 --retry-unread
python audit_coverage.py --all-catalogs --collection sf --recheck
```

省略 `--collection` 会登记全部已索引目录。省略 `--limit` 会一直验证到已接通队列处理完。通过结果可从台账恢复。该核验使用各目录已接通的入口，跨站寻找同一版本的试验见下方历史样本。出版卷全文、网文原作、章节和试读分别计数。

SQEX Novel 的 267 个目录卷册均已通过试读核验。其中《すべてを失って身売りした少女にすべてを与えてみた結果》第一卷的试读共 76 页，已逐页解码。《神之塔》韩文第一话的 31 页已保存、逐页解码，并在浏览器确认第 6 页的韩译中会显示在漫画页上。[小说试读](http://127.0.0.1:8765/reader?source=sqexnovel&url=https%3A%2F%2Fmagazine.jp.square-enix.com%2Fsqexnovel%2Ftameshiyomi%2Fsubetewoushinatte_01%2F) · [离线漫画](http://127.0.0.1:8765/reader?local=5cd949be87609950e067654ff541729c)

```powershell
python audit_coverage.py --output audit-results.current.json
python audit_coverage.py --sample audit-expanded-sample.json --output audit-expanded-results.current.json
python audit_coverage.py --kadokawa --per-period 2 --sample audit-kadokawa-sample.json --output audit-kadokawa-results.json
```

主样本 106 项包含跨年代抽取的目录记录和指定回归标题。扩展样本从后加入的目录分层抽取。成功需要题名或同一目录链接匹配，漫画须实际解码首、中、尾页，小说正文须达到 150 个字符。独立记录网文原作。该指标衡量能否开始阅读。整套出版卷、所有译本和全行业覆盖仍需独立验证。95% 的内读目标尚未达到。

| 样本 | 查到 | 可开始内读 | 漫画内读 | 小说内读 |
| --- | ---: | ---: | ---: | ---: |
| 主样本 | 106 / 106 | 20 / 106（18.9%） | 13 / 25 | 7 / 81 |
| 扩展样本 | 137 / 137 | 5 / 137（3.6%） | 0 / 30 | 5 / 107 |
| 四套角川文库与指定作品 | 71 / 71 | 3 / 71（4.2%） | 1 / 2 | 2 / 69 |
| Comic Essay 剧场目录等距抽样 | 60 / 60 | 58 / 60（96.7%，三页解码口径） | 58 / 60 | — |

逐项证据见 [主样本结果](audit-results.current.json)、[扩展样本结果](audit-expanded-results.current.json) 和 [四套角川文库结果](audit-kadokawa-results.json)。主样本里有 2 项公开试读。扩展样本的 5 项和四套角川文库样本的 2 项小说均为网文原作。主样本里的《废柴风纪委员和迷你裙JK》在书架接入搜索后单独复测。

Comic Essay 剩余两部各有两张图的公开章节，四张均实际解码。以上抽样只核验能开始阅读，完整章节和卷册的覆盖仍需逐项核验。[Comic Essay 逐项结果](audit-essay-results.json)




## 源码包项目结构

```
mangjuan-source-<version>/
├── server.py / *.py            # 桌面后端与来源适配器
├── *.html / *.js / *.css       # 桌面 Web 前端
├── requirements.txt            # 桌面端 Python 依赖
├── app-manifest.json           # 远端更新清单（版本 / 下载地址 / 摘要）
├── sources-extra*.json         # 来源快照与附加源配置
├── aliases.json / manga-sources.json / catalog.json.gz  # 来源索引快照
├── docs/                       # 发布签名 / 构建链文档
├── scripts/                    # 打包 / 校验 / 签名 / 清理发布脚本
├── tests/                      # 单元与契约测试
├── source-packs/               # 来源包适配器与配置
├── mobile/
│   ├── pyapp/                  # Android Gradle 工程（Java + Chaquopy Python）
│   │   ├── app/src/main/java/  # 原生外壳 / 安全桥 / 更新检查
│   │   ├── app/src/main/python/  # 内嵌 Python 后端
│   │   └── app/src/main/assets/  # 内嵌 Web 资源与数据快照
│   ├── python-wheels/          # 离线纯 Python 依赖 wheels
│   └── tools/debug.keystore    # 仅 alpha 复现签名用调试证书（生产禁用）
├── BUILDING.md                 # 构建 / 复现 / 签名说明
├── LICENSE                     # MIT License
└── SOURCE_MANIFEST.json        # 文件清单、大小、SHA-256、排除摘要
```
