# 漫卷 · Android 壳（APK）

手机端只是一个 WebView 壳，真正的界面和逻辑都在这台机器上的 `server.py`（8765 端口）。因此：

- **日常迭代不重新打包**：改 `index.html / app.js / style.css / reader.*` 后，手机上刷新页面即可；
  App 每 60 秒轮询 `/api/app-version`，发现资源变了就在顶部弹一条「网页已更新到 … · 点这里刷新」。
- **只有壳本身变了才重打包**：`MainActivity.java`、`AndroidManifest.xml`、图标这类原生部分。

## 目录

```
mobile/
  app/                      壳工程源码
    AndroidManifest.xml     package com.mangjuan.reader，minSdk 24 / target 34
    java/com/mangjuan/reader/MainActivity.java
    res/values/colors.xml
    res/drawable/ic_launcher.png
  build.ps1                 不用 Gradle 的构建脚本：aapt2 → javac → d8 → zip → zipalign → apksigner
  setup-sdk.ps1             （可选）用 cmdline-tools 装 SDK；当前机器走的是直接下 zip 的路线
  tools/jdk                 OpenJDK 17（便携）
  tools/android-sdk/
    build-tools/34.0.0      aapt2、d8、zipalign、apksigner
    platforms/android-34    android.jar
  tools/debug.keystore      调试签名，alias / storepass / keypass 均为 mangjuan
  mangjuan.apk              产物
```

## 构建

```powershell
pwsh -File D:\Codex\Work\manga-novel-search\mobile\build.ps1
```

脚本自带 `JAVA_HOME` 设置，不需要系统装 Java。产物：`mobile\mangjuan.apk`（约 1 MB）。

踩过的坑（已修）：

1. `aapt2 link` 必须带 `--auto-add-overlay`，否则 `color/brand` 报 "does not override an existing resource"。
2. javac 不能用 `-bootclasspath android.jar`（JDK 17 拒绝 target 17 配 bootclasspath），改为
   `-source 8 -target 8 -classpath android.jar`，lambda 交给 d8 去糖。
3. PowerShell 里 `$sources = Get-ChildItem ... | ForEach-Object {$_.FullName}` 得到的是字符串而不是数组，
   `+=` 会拼成一个路径串，javac 报「无效的标记 :」。必须用 `@(...)` 包一层。
4. `apksigner sign` 要显式给 `--ks-key-alias mangjuan`。

## 装到手机

1. 手机与电脑同一 Wi-Fi。
2. 放行端口（**管理员** PowerShell，只需一次）：

   ```powershell
   New-NetFirewallRule -DisplayName "Mangjuan 8765-8774" -Direction Inbound -Protocol TCP -LocalPort 8765-8774 -Action Allow -Profile Any
   ```

   普通权限会「拒绝访问」，这时在 Windows 防火墙弹窗里点「允许」，或手动到
   「高级安全 Windows Defender 防火墙 → 入站规则」放行 `python.exe`。
3. 手机浏览器打开 `http://<电脑局域网IP>:8765/app.apk` 下载安装（本机当前是 `http://10.51.174.253:8765/app.apk`）。
4. 首次启动默认连 `http://10.0.2.2:8765`（安卓模拟器访问宿主的地址）。
   真机要**长按顶部提示条**改成 `http://10.51.174.253:8765`。

## 手机视口自查

不装模拟器也能看真实手机排版：`http://127.0.0.1:8765/preview`
（三个 iframe 分别是 390×844 / 360×800 / 430×932，宽度就是 CSS 视口宽度）。

注意：Edge/Chrome 在 Windows 上 headless 截图时窗口最小宽度约 500px，
用 `--window-size=390,844` 截出来会被裁掉右侧，不要据此判断"移动端溢出"——
以 `/preview` 里的 iframe 为准。

## 白屏排查（v1.1 已修的两个真故障）

1. **旧包默认连 `http://10.0.2.2:8765`**（那是安卓模拟器访问宿主的地址），真机上必然 `ERR_CONNECTION_ABORTED`，
   而旧版顶部提示条默认隐藏、长按才出地址框，于是只剩白屏。v1.1 改为：
   - 构建时把**当前电脑局域网 IP**写进 `res/values/strings.xml` 的 `default_host`；
   - 顶部常驻一行「漫卷 · IP:端口」+「刷新」+「地址」按钮，白屏也能点；
   - `onReceivedError` 拦主框架错误，弹原生说明页（带当前地址、错误码、三步排查、点任意处改地址）。
2. **服务端只认 `Host: 127.0.0.1/localhost`**，手机用局域网 IP 访问会被 403（页面空白）。
   已改为同时接受 `10.x / 192.168.x / 172.16-31.x` 私有地址，仍拒绝外部域名（防 DNS rebinding，伪造 Host 仍是 403）。

## 校园网/公共 Wi-Fi 连不上时：走隧道

教学楼 Wi-Fi 常开 AP 隔离（终端之间互不可见），加上这台机器网络配置文件是 `Public`、没有管理员权限加防火墙规则，
局域网直连多半不通。兜底用 Cloudflare 快速隧道，手机走公网 HTTPS 访问，不需要管理员、不依赖同一 Wi-Fi：

```powershell
pwsh -File D:\Codex\Work\manga-novel-search\mobile\tunnel.ps1          # 打印 https://xxx.trycloudflare.com
pwsh -File D:\Codex\Work\manga-novel-search\mobile\tunnel.ps1 -Stop    # 用完关掉
```

拿到地址后在 App 里点「地址」填进去即可。注意：隧道地址是公网可访问的随机域名，
**用完记得 `-Stop`**；服务端对非私有 Host 默认 403，只有显式带 `MJ_ALLOW_TUNNEL=1` 时才放行 `*.trycloudflare.com`。

## 独立版（pyapp）：Python 后端跑在手机里

前面的 `mangjuan.apk` 是「WebView 壳 + 电脑上的 server.py」，本质是个瘦客户端，断网、换 Wi-Fi、防火墙一挡就没法用 —— 这不是目标形态。
`mobile/pyapp` 是把后端整体搬进 APK 的工程：用 Gradle + Chaquopy 打包 CPython，App 启动时在进程内起 `127.0.0.1:8765`，WebView 直接连本机，**不需要电脑、不需要局域网、不需要填任何地址**。

当前进度：

| 阶段 | 内容 | 状态 |
| --- | --- | --- |
| 1 | 工具链打通：Gradle 8.7 + AGP 8.5.2 + Chaquopy 15.0.1，APK 内含 `libpython3.8.so` 与 stdlib | 已构建，`mobile/mangjuan-engine.apk`（12.9 MB） |
| 2 | 把 `server.py / webbridge.py / wpsites.py / providers.py` 搬进 `app/src/main/python`，pip 装 requests / lxml / Pillow | 待做 |
| 3 | 前端页面改成读 assets，去掉对 `?v=` 服务端热更新的依赖（改成整包更新或内置资源版本） | 待做 |
| 4 | 230,621 条基线核验仍留在电脑端（那套是审计工具，不属于手机 App） | 不迁移 |

构建命令（不依赖电脑上的 Java/Gradle 安装，全走 `mobile/tools` 里的便携版）：

```powershell
$env:JAVA_HOME="D:\Codex\Work\manga-novel-search\mobile\tools\jdk"
cd D:\Codex\Work\manga-novel-search\mobile\pyapp
..\tools\gradle\gradle-8.7\bin\gradle.bat --no-daemon assembleDebug
```

踩过的坑：

1. Chaquopy 的 DSL 扩展名是 `chaquopy`（不是文档里常见的 `python`），且 `pip` 必须写在 `chaquopy { defaultConfig { ... } }` 里。
2. `buildscript` 的仓库要单独声明，`settings.gradle` 里的 `pluginManagement` 管不到 classpath 依赖。
3. `services.gradle.org`、`repo1.maven.org` 在这台机器上不通，Gradle 发行版走腾讯镜像，maven 走阿里云 `google/central`。

签名沿用 `tools/debug.keystore`（alias/storepass/keypass 都是 `mangjuan`），所以 engine 包可以直接覆盖安装 v1.1，不用卸载。

## 独立版 v2.1：真引擎 + 手机专用界面（当前主线）

`mobile/mangjuan-2.1.apk`（versionCode 4，13.0 MB）已经不是"只证明 Python 能跑"的验证包，而是能搜、能看目录、能读正文的完整形态。整条链路都在手机进程里：

```
WebView(127.0.0.1:8765)  ←HTTP→  engine.py (CPython 3.8, Chaquopy)
                                     ├── prov.py    标准库 HTTP 垫片（替代 requests）
                                     ├── sites.py   通用站点适配器（由 wpsites.py 改造）
                                     └── assets/web/index.html  手机端单页
```

**启动流程**（`MainActivity.java`）：把 `assets/web/**`、`sources-extra.json`、`sources-extra-readable.json`、`sources-extra-priority.json` 拷到 `filesDir`（用 `data/assets.stamp` 里的 `ASSET_STAMP` 判断要不要重拷）→ `Python.start()` → `engine.start(webDir, dataDir)` → `web.loadUrl(...)`。页面加载完成后隐藏顶部状态条；主框架加载失败时状态条变成可点的重试入口。

**接口**（全部同源，不需要 CORS）：

| 路径 | 作用 |
| --- | --- |
| `/health` | python 版本、源数量、uptime |
| `/api/sources` | 99 个可读源，含 `pri`（优先序）与 `stat`（历史成功率/均耗时） |
| `/api/search?q=&source=` | 单源搜索（前端按源并发，逐条上屏） |
| `/api/search?q=&sources=a,b,c` | 多源并发搜索（兼容旧调用，45s 内合并去重） |
| `/api/contents?url=&home=` | 目录；失败返回 `{error}` 而不是 500 |
| `/api/chapter?url=&home=` | 正文图地址列表 |
| `/api/image?u=&ref=` | 图片代理，带 Referer、12 MB 上限、`max-age=604800` |

**为了"真机上能用"做的几件事**：

1. 单源搜索有 22s 硬截止（`SEARCH_DEADLINE`），慢站不会拖住整次搜索；超时不计入成功率以外的统计，只记一次失败。
2. `source-stats.json` 记每个源的 ok/fail/平均耗时，默认勾选的 6 个源会随使用逐渐向"能连通且快"的源收敛；`pri` 来自 `sources-extra-priority.json`（人工验过能读的源）。
3. 注册表里有同名 id（`ws-mangahub` 对应 mangahub.io / mangahub.us 两个站），加载时自动补 `-2` 后缀，避免互相覆盖。
4. 搜索结果按题名做相关性过滤（英文按词边界，避免 `alone` 命中 `one`），同一部作品在多个源里出现时合并成一张卡，每个源一行"读 ›"。
5. 阅读页最多 3 张图同时下载，并且只加载进入视野前的图（IntersectionObserver），失败自动重试一次、再失败可点图重试；阅读时自动收起搜索框和来源条。
6. 对"正文靠 JS 渲染"的站点（如 roliascan）明确报「图靠脚本加载，手机端直接读不到」，而不是把封面当成第 1 页糊弄过去。

**已知边界**（不打算在手机端解决）：纯前端渲染站（globalcomix、mangafire 等）读不到；出版社购买页永远读不到；校园网/弱网下不少源握手就要 20s 以上，会表现为"超时"。这些不影响 App 本身的独立性。

**页面目录约定**：`assets/web/index.html` 是唯一入口（搜索 / 目录 / 阅读三种视图，hash 路由 `#work?…`、`#read?…`）；支持深链 `?q=书名`、`?open=作品页&home=站点`、`?read=章节页&home=站点&work=作品页`，方便在电脑上验证。

**验证方式**（不用真机）：`mobile/pyapp/dev_engine.py` 用同一套 python 在本机起引擎（数据目录 `mobile/pyapp/dev-data`，模拟手机 `filesDir`），再用 `mobile/tools/shot-cdp.ps1` 通过 Edge CDP 抓真实渲染截图（等 JS 拉完数据再拍，`--virtual-time-budget` 那种拍法只会拍到"加载中"）。

---

## v3.0：手机直接跑原版引擎（不再阉割）

v2.1 被判定为阉割版：只打包了 99 个通用站点、一套正则适配器，providers.py 的四十多个内置适配器与翻译都没有。v3.0 换掉整个思路：

**手机里跑的就是仓库根目录那套 server.py，一行业务逻辑没重写。**

- `app/src/main/python/` 放的是原版 `server.py / providers.py / reading.py / chinese_comics.py / webcomics.py / mghcomics.py / mangaworld.py / mangataro.py / globalcomix.py / dm5_reader.py / wpsites.py / webbridge.py / publisher_catalogs.py / translation.py`
- 前端也是原版 `index.html / app.js / style.css / reader.html / reader.js / reader.css / sources.html / sources.js`，不做"手机专用阉割页"
- 端点、事件流、阅读器、书架、翻译面板全部与电脑一致：`/api/search`（NDJSON）、`/api/contents`、`/api/chapter`、`/api/image`、`/api/sources`、`/api/translate`、`/api/library`、`/read`

### 三个 C 扩展依赖怎么办

| 依赖 | 处理 |
| --- | --- |
| requests | Chaquopy pip 直接装（阿里云镜像，纯 Python） |
| lxml | 自带纯 Python 兼容层 `lxml/`（建树 + 71 条 xpath 子集），已用真 lxml 逐表达式对照 |
| Pillow | 自带 `PIL/Image.py`：尺寸/格式靠文件头解析；裁剪、缩放、JPEG 编码交给 Android `BitmapFactory/Bitmap`（Chaquopy 桥） |

Chaquopy 目标版本改成 **3.12**，因此原版代码里的 `zip(strict=True)`、`removeprefix`、`match` 等新语法不用改一行；构建机 Python 同版本，`.pyc` 直接预编译。

### 数据类资产

`assets/data/` 打包 `aliases.json`、`sources-extra.json`、`manga-sources.json`、`catalog.gzdata`（7 MB）、`publisher-catalogs.gzdata`（3.7 MB）、`catalog-audit.summary.json`。aapt 会把 `.gz` 解压改名，所以后缀写成 `.gzdata`，启动时 `engine.start()` 还原成 `catalog.json.gz`。`catalog-audit.sqlite3`（97 MB）不打包。

### 已验证（桌面模拟 App 启动路径）

- `/api/sources` → **492 个来源**（内置适配器 + 327 个通用站点），与电脑 8766 端口的 key 集合一致
- `qq`、`tapas` 搜索返回条目；`tapas` 目录/正文解析 6258 字符，与真 lxml 输出**逐字节相同**
- `peppercarrot-cn`：目录 → 章节 manifest（5 页）→ `/api/image` 取回 37018 字节 JPEG，PIL 替身解析 1200×287
- 首页在 390×844 下渲染正常（`audit-loop/shots/app-390-home.png`）

### 已知边界

- 翻译链路与电脑一致：`translation.py` → Ollama 视觉模型（`qwen3-vl:4b`）。手机跑不动 4B 模型，地址可配：环境变量 `MANGJUAN_OLLAMA`，或数据目录 `ollama.json` 写 `{"host":"http://电脑IP:11434"}`；不配就是"连不上翻译服务"的可读提示。
- 需要 Playwright 浏览器桥的内读（dm5 / 极速 / 漫画人 / 漫蛙 / 嬉皮 / 漫画柜 / GlobalComix）在手机上会报"需要安装 Playwright"，与电脑未装 Playwright 时完全同一表现；搜索不受影响。
- 超过 18 MB 的巨型图页仍会走重采样分支（现在由系统 Bitmap 完成，不再报错）。

### 构建

```
cd mobile/pyapp
$env:JAVA_HOME="...\mobile\tools\jdk"
..\tools\gradle\gradle-8.7\bin\gradle.bat --no-daemon assembleDebug
```

产物 `app/build/outputs/apk/debug/app-debug.apk` → 发布为 `mobile/mangjuan-3.0.apk`（versionCode 5 / v3.0，同一张调试证书，可直接覆盖 v2.1）。

## v3.1：设置页、双翻译后端、自助接站

这一版把"个人化"和"扩源"两件事从手工改成内置。

### 个人设置（`settings.py` + `settings.html/css/js`）

`GET/POST /api/settings`，落在仓库根（App 里是私有目录）的 `settings.json`，写盘用临时文件 replace，掉电不会写坏。白名单校验：`host` 必须 `http(s)://`、`fit` 只收 page/width/actual、`theme` 只收三个值、`brightness` 40–160、`gap` 0–40。

三组：

- **翻译**：`provider`（ollama / openai）、`host`、`model`、`api_key`、`language`。点"测试连接"会真的打一次后端（Ollama 走 `/api/tags`，OpenAI 兼容走 `/v1/models`），失败给中文可读原因而不是堆栈。
- **阅读**：图页适配、背景、亮度、图页间距。这四个值同时写 localStorage（`fit` / `reader-theme` / `brightness` / `gap`），`reader.js` 读同一批键，所以改完回阅读页立刻生效。
- **搜索**：默认语种范围。存的是 `all | zh-ja-en | zh | ja | en`，`stream_search` 里按 `LANGUAGE_SCOPE` 过滤 active 来源（multi 语种源始终保留）。实测 492 → 176（设为 zh-ja-en 时）。

首页顶栏、阅读器 bar-actions、来源页 nav 都有"设置"入口。首页 `.quick-picks` 上方新增"最近搜索"行，键 `mangjuan:queries`，最多留 8 条。

### 翻译后端两种形态（`translation.py`）

原来的实现只能连本机 Ollama 的视觉模型，手机跑不动 4B。现在：

- `provider=ollama`：`POST {host}/api/chat`，JSON schema 约束输出，`keep_alive=5m`。
- `provider=openai`：`POST {host}/v1/chat/completions`，`image_url` 传 `data:image/jpeg;base64,...`，`Authorization: Bearer {api_key}`。硅基流动、豆包、通义、自建 one-api 都能用。

`model_status()` 也按 provider 分流；`ensure_model()` 在 openai 模式下不再尝试拉起本机 ollama 二进制。错误分档：401/403 → 检查 Key，404 → 模型名不对，超时 → 建议框选对白缩小识别区。

### 接入新节点

两条路，都在 `sources.html`。

1. **内置适配器**：新增 `weebcentral.py`（Weeb Central，英文）。搜索走 `/search/data?text=…&display_mode=Full Display`（htmx 片段），完整目录走 `/series/<ID>/full-chapter-list`（**必须带 `HX-Request: true`**，否则只回整页壳子），正文图走 `/chapters/<ID>/images?is_prev=False&reading_style=long_strip&current_page=N`，图在 `scans-hot.planeptune.us`。已注册进 `SOURCES` / `PAGED_CONTENTS`，`reading.py` 里补了 `CHAPTER_RULES`、`valid_image`、读取分支。
2. **自助探测**：来源页"接入新节点"，填域名 → `POST /api/sources/discover`。四关：首页 200 → 站内搜索有结果 → 作品页能收章节 → 首话能收正文图。过了就写进 `sources-extra.json`（id `ws-<host>`，点换横线）并**热注册进当前进程**，不用重启；不过则明确告诉你卡在第几关。

> 通用四关只对 WordPress / Madara 这类结构规整的站有效。Cloudflare 盾、纯前端渲染（Next.js 壳、htmx 依赖站）会卡在"首页打不开"或"搜不到作品"，这是预期行为，不是 bug。

### 清理

`sources-extra.json` 里混进过 13 个成人站（`babehub` / `manga18fx` / `yamangaonline` 之类），已按 `audit-loop/clean_adult.py` 全部剔除并留了 `sources-extra.before-adult-clean.json` 备份；探测脚本的 `ADULT` 正则也补上了 `babes|nude|onlyfans|camgirl|milf` 等词。来源总数 492 → 480（337 条候选清成 324，另加 Weeb Central 一条）。

### 已知边界

- Weeb Central 在国内网络下**经常握手超时或读超时**（本机实测首页都要 5–25 秒，`full-chapter-list` 2.2 MB 常失败）。适配器逻辑是通的（搜索 5 条、正文 57 页都取到过），但能不能用取决于你那边的网络。
- 需要 Playwright 的那批源（dm5 / 极速 / 漫画人 / 漫蛙 / 嬉皮 / 漫画柜 / GlobalComix）依旧要 WebView 桥，这一版没动。
- 自动挖域名那条路（`audit-loop/run_new_nodes.py`）这轮跑了 128 个候选：79 个域名死、40 个站内搜不到、5 个没目录、2 个没图、1 个成人站被拦，**只有 1 个站四关全过，而且是成人站**，已丢弃。这批候选质量很差，扩源不能靠它。

### 构建（v3.1）

```
powershell -NoProfile -ExecutionPolicy Bypass -File mobile\sync_app.ps1
# 然后把 MainActivity.java 的 ASSET_STAMP 加 1
cd mobile/pyapp
$env:JAVA_HOME="...\mobile\tools\jdk"
..\tools\gradle\gradle-8.7\bin\gradle.bat --no-daemon assembleDebug
```

产物发布为 `mobile/mangjuan-3.1.apk`（versionCode 6 / v3.1，同一张调试证书，可直接覆盖 3.0）。
