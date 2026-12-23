# 漫卷分片验收报告

核验时间：2026-12-09 17:20（UTC+8）　基线：`comic-audit-baseline.zip`（128 分片 / 230,621 题名）
范围：按 `AGENT-AUDIT.md` 的领取、试跑、导出、汇总、判定流程执行；落地分片为 `shard-0001`。

## 结论

**流程和脚本可用，但固定基线在当前适配器与当前网络出口下不具备验收条件。**

- 脚本链路完整跑通：`run → export → summarize` 与 `make --title` 过滤分片均产出可校验结果，`summarize` 对分片指纹、题名集合、来源记录的校验全部通过，`baseline_sha256` 与分片头一致。
- 230,621 个题名里，159,747 个（69.3%）至少有一个可读目标，70,874 个（30.7%）只有目录记录，永远只能记 `catalog_only`。
- 可读目标里，85,746 个（37.2%）的目标全部落在四个失败来源（tapas / jisu / manwa / dingmanhua），当前读不出正文。**可内读的上限只有 74,001 个题名（32.1%）**。
- 单分片吞吐不可接受：shard-0001 在 40 分钟内只完成 7 / 1,742 个题名；失败页每页耗时 15–50 秒，一个多话作品就能占住一个 worker 数小时。按现状态跑完 128 片不现实，应先修适配器再放量。

## 一、环境与流程核对

| 步骤 | 文档命令 | 实际结果 | 判定 |
| --- | --- | --- | --- |
| 依赖安装 | `pip install -r requirements.txt` | 系统 Python 3.12.10 已满足：requests 2.34.2、Pillow 13.0.0、lxml 6.2.1、playwright 已装 | 通过（需指定解释器，见下） |
| 服务启动 | `python server.py --port 8765` | `/health` 返回 `{"ok":true,"reader":true,"version":2}`，端口 8765 已由 PID 50168 提供 | 通过 |
| 基线解压 | `Expand-Archive comic-audit-baseline.zip` | 128 个 `shard-*.jsonl`；`shard-0001` 头 `baseline_total=230621`、`titles=1742`、`baseline_sha256=340e0a67…cd883` | 通过 |
| 试跑 | `agent_audit.py run … --limit 2` | 输出 2 个题名、5 条来源证据 | 通过 |
| 正式跑 | `agent_audit.py run shard-0001.jsonl shard-0001.sqlite3` | 完成 7 题名后长时间停在两个多话作品上（见第四节） | 部分完成 |
| 导出 | `agent_audit.py export … shard-0001-result-partial.jsonl` | `exported_titles=7, assigned_titles=1742` | 通过 |
| 汇总校验 | `agent_audit.py summarize comic-audit-manifests shard-0001-result-partial.jsonl` | `returned_titles=7, with_body=1, all_listed_decoded=1, complete_candidates=1, baseline_sha256=340e0a67…, reports_missing=127` | 通过 |
| 过滤分片 | `agent_audit.py make comic-audit-pilot --shards 1 --title …`（10 个题名） | 生成 1 片 10 题名；跑完 5 个后导出，`summarize` 校验通过 | 通过 |

两个必须注意的环境事实：

1. **PATH 里的 `python` 是沙箱解释器 3.13，缺 `requests`**，直接照抄文档命令会 `ModuleNotFoundError`。应显式使用 `C:\Users\Admir\AppData\Local\Programs\Python\Python312\python.exe`（服务本体也是用它启动的）。
2. 本机同时有 8765、8767、8768、8769、8770 五个服务实例在监听，8765 为本次验收所用；若其他 agent 并行跑分片，应按文档"分摊并发"，否则同出口 IP 会互相加剧限流。

## 二、逐条验收标准核对

| 要求 | 程序可产出的证据 | 本次核对结论 |
| --- | --- | --- |
| 作品身份 | `title_key`、`source`、`url`、`directory_url`、`series_identity_matches`、`chapter_titles_match`、`listed_language` | **未完成**。作者、卷册、版本仍须人工进原站对照；程序只保证"来源与作品页可对上"，不保证"不是同名/改编/他译" |
| 目录范围 | `directory_pages`（每页条目数、`linked_pages`、`complete_directory` 等标志）、`chapter_count`、`body_chapters` | **部分**。`complete_directory` 只在 zaimanhua、dongmanla、dingmanhua、wmanhua、bh3 五个适配器里实现；其余来源即使读通，也拿不到"原站总话数"证据，原站开放/受限话数须人工记录 |
| 逐话逐页 | 每话 `pages` 为 `[一基页码, 宽, 高, SHA-256]`，失败为 `[页码, 错误]`；`small_pages`、`duplicate_pages` | **通过**。样例：《150公斤的女友》wmanhua 16 页全为 800×1149、16 个互不相同的摘要，`small_pages` 与 `duplicate_pages` 均空 |
| 正文与试读 | `state` 取值 `catalog_only` / `preview` / `chapter` / `all_listed_decoded` / `complete_candidate` / `saved_only` / `unread`，另记 `restricted_or_unavailable` | **通过**。判定逻辑与文档一致：至少一话全部图页通过才算正文可读 |
| 全部公开章节 | `all_listed_decoded` 需 `body_chapters == chapter_count`、目录页无错、无重复章节链接、无重复图 | **部分**。可达该级的来源受上一行目录证据限制，只能在已实现的来源上确认 |
| 确认整部 | `complete_candidate` 需 `complete_directory=true`、非公开档案、单一语言、身份匹配、前后话顺序一致 | **未完成**。本次 1 例候选（《150公斤的女友》wmanhua），完结证据与原站完整目录仍须人工对照，不能直接记整部通过 |
| 浏览器续读 | 无程序证据，仅 `navigation.state`（`ok` / `single-entry` / `mismatch` / `ambiguous`） | **未执行**。需真实浏览器冷加载、预加载、受控慢网中验证翻页、末页进下一话、返回原话、刷新恢复；本次未做，不能视为通过 |

## 三、来源级阻断（可复现）

基线字段为"含该来源且带可读目标的题名数"，抽样为固定种子（20261209）每源 5 条。**抽样只验证作品页与目录可达性，图页逐页解码的取证在第四节与试点分片里**，两者不能互相替代。

| 来源 | 基线题名 | 抽样 | 现象与复现 | 判定 |
| --- | --- | --- | --- | --- |
| tapas | 44,982 | 0/5 | `/api/chapter` 一律返回 `HTTP 422 此链接的格式不受内置阅读器支持`。复现：`source=tapas&url=https://tapas.io/series/10-Years-Later`。根因：`reading.py:47` 白名单只接受 `/episode/\d+`，目录库给的却是 `/series/…`，请求在解析前就被拒 | **适配器缺陷**。同站 `https://tapas.io/episode/600926` 实测 `200 / mode=image / count=1`，章节可读，缺的只是"系列 → 话目录"（Tapas 列表走 JSON 接口，非静态 HTML） |
| jisu | 41,851 | 5/5 目录通、0/5 解码 | 目录正常，解码报 `HTTP 422 原站对不同页码返回了重复图页，无法确认当前章节完整`；《25日之话》另报 `动漫屋页面未加载`。复现：任一 `https://www.1kkk.com/manhuaNNNNN/` 取首话后读图 | **需原站复核**。`dm5_reader.py:175` 用页码路径与图片摘要双重去重，1kkk 对越界页码返回同一张图即整话判废；按文档"相同摘要须查看原站"，须人工确认是原站缺陷还是校验过严 |
| manwa | 18,798 | 0/5 | `HTTP 302`。复现：`https://manwa.me/book/12286` → `302 Location: https://google.com?v=` | **源站封锁**。属出口 IP 被反爬/地域重定向，改适配器无效，需换出口或登录态 |
| dingmanhua | 11,839 | 目录 5/5，图页 0/8 | 目录与话数可读（`303號室的神大人` 29 话、首话 17 页），但每张图约 50 秒后 `422 ReadTimeout`；16 页整话 16 页全失败。复现：`source=dingmanhua&url=https://www.dingmanhua.com/chapter/4407-501546.html` 逐页 `/api/image` | **原图服务器不可达**，且与仓库自带 `manga_source_inventory.py:112` 的"测试样章的原图服务器超时"记录一致 |
| aisamanhua | 1,608 | 0/5 | 作品页 404（`https://www.kaimanhua.com/100012/` 返回 404 页面约 26 KB），另有读超时 | **源站结构变更/下架**，需重抓目录 |
| kaobei | 1,369 | 2/5 | `HTTP 403` ×3 | **源站鉴权收紧** |
| 出版目录类（globalcomix、kodansha-us、kadokawa-ace、dengeki-comics 系列、asuka 系列、harta、dragon-age、mf-* 等） | shard-0001 内 552 条候选 | 全部 `catalog_only` | 目录记录 `target` 为空，程序不发起阅读，只记 `catalog_only` | **符合设计**。按文档第 49 行须按出版卷、ISBN、全卷正文单独举证，不能计入漫画逐话验收 |

目录抽样全通的来源：dex、baozi、manhuaren、naver、kanman、dm5、mh160、hipmh、ganma、manben、zaimanhua、mangashe、saizensen、essay；dongmanla、wmanhua 为 4/5。这部分来源可以放量，但"目录通"不等于"正文可读"——试点分片里 baozi 的 `c102stellatoamusericaricaオリジナル` 仍然在章节层报 `来源没有提供公开章节目录`，dex 的 `adhocfamily` 报 `MangaDex 目前没有返回可内读的章节`，都属于作品级差异，需要逐题名记录。

## 四、shard-0001 实测

`shard-0001` 共 1,742 个题名，实际完成 7 个，导出为 `shard-0001-result-partial.jsonl`（`finished_titles=7`）：

| title_key | 来源 | 状态 | 正文/列出话数 | 原因 |
| --- | --- | --- | --- | --- |
| 10yearslater | tapas | unread | 0/0 | 此链接的格式不受内置阅读器支持 |
| 150公斤的女友 | dingmanhua | unread | 0/1 | 短篇：16 页全部 ReadTimeout |
| 150公斤的女友 | jisu | unread | 0/0 | 这部作品没有公开的章节目录 |
| 150公斤的女友 | wmanhua | complete_candidate | 1/1 | 16 页全通，单一短篇，`complete_directory=true` |
| 2026免费漫画日复仇者x战警 | jisu | unread | 0/1 | 原站对不同页码返回了重复图页 |
| 25日之话 | jisu | unread | 0/1 | 原站对不同页码返回了重复图页 |
| 2shadows | globalcomix | catalog_only | 0/0 | 仅有目录记录，无阅读目标 |
| 300perfectgameorig | tapas | unread | 0/0 | ReadTimeout |
| 33婚活早苗さん33純情派 | jisu | unread | 0/1 | 动漫屋页面未加载 |

为什么停在这里：第 7 个题名《303號室的神大人》的顶漫画条目有 29 话、每话 17 页，每页约 50 秒失败，4 线程约 3.5 分钟一话，仅这一个来源就要约 1.7 小时；相邻两个 jisu 题名还各自占住 worker 等浏览器超时。两个 worker 被完全占满，40 分钟只推进 7 个题名。

原始输出：`shard-0001-run.log`、`shard-0001.sqlite3`（可断点续跑）、`shard-0001-result-partial.jsonl`、`audit-probe.json`（来源抽样）、`pilot-0001-result.jsonl`（过滤分片验证）。

续跑命令（与原命令一致，已返回的题名会自动跳过；重试失败来源加 `--retry`）：

```powershell
& "C:\Users\Admir\AppData\Local\Programs\Python\Python312\python.exe" -X utf8 agent_audit.py run .\comic-audit-manifests\shard-0001.jsonl .\shard-0001.sqlite3
```

## 五、人工回传字段（按文档第 49 行）

| 字段 | tapas / 10yearslater | dingmanhua / 150公斤的女友 | jisu / 25日之话 | manwa / 胆小鬼 |
| --- | --- | --- | --- | --- |
| 分片号 | 0001 | 0001 | 0001 | 0001 |
| title_key | 10yearslater | 150公斤的女友 | 25日之话 | 胆小鬼 |
| 书名 | 10 Years Later | 150公斤的女友 | 25日之话 | 胆小鬼 |
| 来源键 | tapas | dingmanhua | jisu | manwa |
| 原站作品页 | https://tapas.io/series/10-Years-Later | https://www.dingmanhua.com/comic/4407.html | https://www.1kkk.com/manhua80351/ | https://manwa.me/book/12286 |
| 原站目录页 | https://tapas.io/series/10-Years-Later（话列表） | https://www.dingmanhua.com/comic/4407.html | https://www.1kkk.com/manhua80351/（`#chapterlistload`） | https://manwa.me/book/12286 |
| 漫卷链接 | `source=tapas` 同 URL | `source=dingmanhua` 同 URL | `source=jisu` 同 URL | `source=manwa` 同 URL |
| 版本 / 语言 | 英文版，en | 简体中文版，zh | 简体中文版，zh | 简体中文版，zh |
| 核验时间 | 2026-12-09 | 2026-12-09 | 2026-12-09 | 2026-12-09 |
| 原站开放/受限话数 | 未取到（系列页列表为脚本渲染） | 开放 1 话（短篇） | 1 话 | 未取到（302 拦截） |
| 漫卷列出/通过话数 | 0 / 0 | 1 / 0 | 1 / 0 | 0 / 0 |
| 问题话与页码 | — | 短篇 第 1–16 页 | 首话全部页 | — |
| 错误与复现 | `HTTP 422 此链接的格式不受内置阅读器支持`；`/api/chapter?source=tapas&url=https://tapas.io/series/10-Years-Later` | `HTTP 422 ReadTimeout`，每页约 50 秒；逐页 `/api/image?source=dingmanhua&id=<id>&page=<n>` | `HTTP 422 原站对不同页码返回了重复图页`；按目录取首话后读图 | `HTTP 302` → `https://google.com?v=` |

整部通过项：本次无。唯一候选《150公斤的女友》wmanhua 仍缺"原站完结证据 + 完整目录对照 + 话末续读结果"，按文档只能停在 `complete_candidate`。

## 六、建议的修复顺序

1. **P0 tapas**：`reading.py` 白名单放行 `/series/`，补系列目录（走 Tapas 的 episodes JSON 接口）。单项解锁 44,982 个题名，且章节读取已验证可用。
2. **P0 dingmanhua**：原图域名当前不可达。先确认是出口 IP 还是图片域名策略（直连 40–50 秒超时、返回 422），修不通则在分片统计里显式区分"源站不可达"，避免白烧 1.7 小时/题名。
3. **P0 manwa**：302 到 `google.com` 是出口被封，需代理或登录态；否则 18,798 个题名只能记不可用。
4. **P1 jisu**：把"重复图页"从整话判废改为记录 `duplicate_pages` 后继续，交人工对照原站，而不是直接 `unread`。单项影响 41,851 个题名。
5. **P1 目录证据**：给 dex、baozi、manhuaren、naver 等已能读通的来源补 `complete_directory`，否则这些来源永远到不了 `complete_candidate`。
6. **P2 吞吐**：对已确认失效的源做短路（连续 N 页失败即停），并把每页超时从 50 秒级降到 10–15 秒；否则单分片需要数十小时，128 片无法完成。