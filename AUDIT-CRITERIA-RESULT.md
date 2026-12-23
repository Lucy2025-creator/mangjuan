# 逐条验收结果（按 AGENT-AUDIT.md 验收标准）

- 刷新时间：2026-12-10 06:08:00
- 已扫题名：130,000 / 230,621（56.37%）
- 可直接阅读：9,963（占全基线 4.320%；占已扫 7.7%）
- 95% 目标：219,089 条

## 一、作品身份

判定：部分通过（样本级）。

已核对：《150公斤的女友》原站 wmanhua.com/comic/4335.html 作者井上小春、已完结、日本漫画、共 1 话「短篇」、更新 2026-03-29，漫卷 16 页逐页 800 宽解码；Tapas 三部（10-Years-Later / acoupleandakid / an-email-from-my-dead-lover）标题、作者、话数与原站一致；《一人之下》dingmanhua 367 原站 854 话。

缺口：这是一条人工条例，全量 230,621 条无法逐条比对作者与版本，只能给抽样结论。全量层面没有可自动化的身份核对接口。

## 二、目录范围

判定：部分通过。可读题名累计漫卷列出 199,502 话（平均每部 20.0 话）。

已对照：Tapas 目录接口 `https://tapas.io/series/{id}/episodes?page=N&sort=OLDEST` 分页完整（acoupleandakid 212 话）；原站 53 话样本中 17 话受限、36 话开放且全部在列；极速《…》18 页 0 缺页。

缺口：原站总话数 × 漫卷列出话数的逐部差值没有全量采集，本轮只对抽样作品做了双向对照。

## 三、逐话逐页

判定：部分通过（抽样全通过，全量未做）。

深检样本：Tapas 3 个题名 273 话全部 decoded（每话 8 页完整解码＋SHA-256）；极速普通章节 18 页 0 重复；短篇 7 页 6 重复、23 页 22 重复，经原站三页同 URL 证明重复来自原站（708×1000，`?cid=1307030&key=…`），不是适配器问题。

缺口：深检 4.7 分钟/题名，全量要十几年，所以全量只做「首话首图出图」判定；逐页证据留在抽样层。

## 四、正文与试读

判定：按当前口径 7.7% 可读（9,963/130,000），未通过 95%。

口径：目录可打开 → 取第 1 话 → `/api/image?page=0` 返回 200 且 >1KB 记为正文可读；小说按正文 ≥150 字。仅目录命中不算，仅试读不算。

| 来源 | 已扫 | 可读 | 可读率 | 平均话数 | 平均耗时 |
| --- | --- | --- | --- | --- | --- |
| tapas | 23616 | 4685 | 20% | 2.8 | 9.6s |
| globalcomix | 19017 | 0 | 0% | 0 | 0.3s |
| jisu | 15228 | 395 | 3% | 0.3 | 4.2s |
| dongmanla | 11114 | 1747 | 16% | 3.1 | 4.4s |
| manwa | 8574 | 1 | 0% | 0 | 0.2s |
| dex | 5332 | 982 | 18% | 0.2 | 2.5s |
| dingmanhua | 5079 | 0 | 0% | 0 | 3.2s |
| kodansha-us | 4577 | 0 | 0% | 0 | 0.1s |
| kadokawa-ace | 3744 | 0 | 0% | 0 | 0.1s |
| baozi | 3326 | 0 | 0% | 0 | 0.4s |
| naver | 2287 | 0 | 0% | 0 | 0.5s |
| nami | 1679 | 220 | 13% | 1.2 | 2.8s |
| dengeki-comics-next | 1641 | 0 | 0% | 0 | 0.1s |
| wmh1234 | 1498 | 187 | 12% | 8.3 | 4.3s |
| webtoon-tw | 1373 | 0 | 0% | 0 | 0.8s |
| dragon-age | 1372 | 0 | 0% | 0 | 0.1s |
| wmanhua | 1253 | 1253 | 100% | 44.7 | 16.4s |
| dengeki-comics | 950 | 0 | 0% | 0 | 0.2s |
| manhuaren | 948 | 112 | 12% | 10.3 | 8.5s |
| gshe | 884 | 0 | 0% | 0 | 0.8s |

模式分布：{'chapters': 9963}

## 五、全部公开章节

判定：未通过。

Tapas 样本 53 话里 17 话受限（`/api/image` 返回 422「这一话需要在原站付费解锁」），所以连「全部公开章节」都算不上——受限话无法内读是原站付费墙，不是漫卷缺陷，但按条例这一级不给通过。

## 六、确认整部

判定：未通过。

应用面板口径：整部漫画 133 / 230,621（0.0577%），出版小说整卷 0 / 32,031（0%）。

结构上限：固定基线里只有 159,747 条（69.3%）存在阅读目标，另外 70,874 条（30.7%）只有目录记录、没有任何可读入口。即使把 159,747 条全部打通，天花板是 69.3%，到不了 95%。

## 七、浏览器续读

判定：通过（抽样 9 项）。

冷加载 1.3s；目录 165 话 100 条/页；跳第 8 页正常；慢网 200kbps/600ms，10.6s 内旧页保留；章末点前已预取下一话；切话 1/18、后退 18/18、刷新 18/18；唯一一话末页「下一页」disabled 且无提示（文案缺口，非功能故障）。截图在 `audit-shots/`，数据在 `audit-browser.json`。

## 八、日语漫画翻译

判定：未通过（来源阻断，无可抽样本）。

日文原生来源当前全部 422：kadokawa-ace、dengeki-comics、dengeki-comics-next、harta、beam-comics、mf-alive、overlapcomics、dragon-age、kodansha-us 在扫描里可读数均为 0。没有可打开的日文对白页，就无法验首次识别、翻页同步、重试与快跳。

## 失败分布（按错误原文归并）

- 全部候选源熔断，本轮未尝试（第 2 轮重试） → 58241 条
- tapas: 目录 ConnectionError ('Connection aborted.', ConnectionResetE → 18675 条
- jisu: 目录 ConnectionError ('Connection aborted.', RemoteDisconnect → 12136 条
- dongmanla: 目录 ConnectionError ('Connection aborted.', ConnectionResetE → 8591 条
- wmanhua: 目录 ConnectionError ('Connection aborted.', ConnectionResetE → 4618 条
- dex: 目录 ConnectionError ('Connection aborted.', ConnectionResetE → 4123 条
- nami: 目录 ConnectionError ('Connection aborted.', RemoteDisconnect → 1391 条
- jisu: 话 RuntimeError HTTP 422 → 1321 条
- wmh1234: 目录 ConnectionError ('Connection aborted.', ConnectionResetE → 1294 条
- manhuaren: 目录 ConnectionError ('Connection aborted.', RemoteDisconnect → 961 条
- jisu: 话 ReadTimeout HTTPConnectionPool(host='127.0.0.1', por → 764 条
- kanman: 目录 ConnectionError ('Connection aborted.', ConnectionResetE → 699 条

## 说明

本文件由 `audit-loop/criteria_report.py` 每 10 分钟按当时库快照重写；扫满 230,621 条后写终版并在末尾标记完成。断言都来自 `audit-loop/sweep.sqlite3` 与 `audit-browser.json`、`AUDIT-REPORT-2026-12-09-round2.md` 的原始记录。
