# -*- coding: utf-8 -*-
"""隐藏成就系统 · 3.9.6 重做版。

设计原则：
- 只向用户返回已经获得的成就，未获得的不出现在接口与勋章墙里；
- 不再只是“页数/次数”阈值，加入时间、组合、收藏、来源、分享、探索等趣味条件；
- 共 99 个可逐个解锁的成就 + 1 个集齐成就。
"""
from __future__ import annotations

import time

import userdata

DEFINITIONS = []
_SPECS = []


def _tier(index, total):
    if total <= 2:
        return "gold" if index else "silver"
    if index >= total - 1:
        return "rainbow"
    if index >= max(1, total * 0.6):
        return "gold"
    if index == 0:
        return "bronze"
    return "silver"


def _push(id, name, desc, icon, tier, test):
    _SPECS.append({"id": id, "name": name, "desc": desc, "icon": icon,
                   "tier": tier, "test": test})


def _stat(field):
    return lambda ctx: int(ctx["stats"].get(field, 0) or 0)


def _event(field):
    return lambda ctx: int(ctx["events"].get(field, 0) or 0)


def _engagement(field):
    return lambda ctx: int(ctx["engagement"].get(field, 0) or 0)


def _today(field):
    return lambda ctx: int((ctx["daily"].get(ctx["today"]) or {}).get(field, 0) or 0)


def _both(left, right):
    return lambda ctx: bool(left(ctx) and right(ctx))


def _series(prefix, field, thresholds, titles, descs, icon):
    """同一指标的多级成就。"""
    total = len(thresholds)
    for index, value in enumerate(thresholds):
        if field == "minutes":
            test = (lambda ctx, value=value:
                    int(ctx["stats"].get("seconds", 0) or 0) >= value * 60)
        elif field == "today_pages":
            test = (lambda ctx, value=value:
                    int((ctx["daily"].get(ctx["today"]) or {}).get("pages", 0) or 0) >= value)
        elif field in {"total_checkins", "streak", "points"}:
            test = (lambda ctx, value=value, field=field:
                    int(ctx["engagement"].get(field, 0) or 0) >= value)
        elif field in {"share", "import", "theme", "font", "autoplay", "focus", "eyecare",
                       "tag", "seasonal", "login", "merged", "local", "reader_open",
                       "night", "morning", "weekend", "genre_search", "wide_search"}:
            test = (lambda ctx, value=value, field=field:
                    int(ctx["events"].get(field, 0) or 0) >= value)
        else:
            test = (lambda ctx, value=value, field=field:
                    int(ctx["stats"].get(field, 0) or 0) >= value)
        _push(f"{prefix}-{value}", titles[index], descs[index], icon,
              _tier(index, total), test)


# ── 阅读里程碑（20）────────────────────────────────────────────
_series("pages", "pages", [1, 100, 1000, 5000, 10000],
        ["第一页", "百页过客", "千页旅人", "书海潜航", "万页星图"],
        ["翻开第一卷，故事开始转动。", "累计翻过 100 页正文。",
         "累计翻过 1 000 页，已经能看见书脊上的光。", "累计翻过 5 000 页，书架开始有重量。",
         "累计翻过 10 000 页，你把自己的星图读出来了。"], "◈")
_series("reads", "reads", [5, 50, 200],
        ["回访", "常客", "驻馆读者"],
        ["第 5 次打开正文，某一页在等你。", "累计 50 次进入正文。",
         "累计 200 次阅读，管理员该给你留一盏灯了。"], "✦")
_series("books", "progress_count", [3, 20, 100],
        ["书架开张", "小型图书馆", "私人藏书楼"],
        ["书架里留下了 3 部作品的进度。", "20 部作品同时停在不同的页码。",
         "100 部作品，足够办一场只属于自己的展。"], "▤")
_series("today", "today_pages", [30, 100],
        ["今日开卷", "单日百页"],
        ["今天读了 30 页，刚好够泡一杯茶。", "单日读完 100 页，今天的主角是你。"], "✧")
_series("minutes", "minutes", [60, 600, 6000],
        ["一小时书桌", "十小时书桌", "百日书桌"],
        ["累计阅读 60 分钟。", "累计阅读 10 小时。", "累计阅读 100 小时，书桌已经有了你的形状。"], "◷")
_series("fav", "favorite_count", [1, 10, 100],
        ["第一次心动", "收藏十连", "万有引力"],
        ["收藏了第一部作品。", "收藏夹里躺着 10 部作品。",
         "收藏夹超过 100 部，像一个私人星系。"], "♥")

# ── 搜索、标签与来源（15）────────────────────────────────────
_series("searches", "searches", [1, 10, 100, 1000],
        ["搜索学徒", "关键词熟手", "索引炼金术士", "索引恶魔"],
        ["发起第一次搜索。", "累计搜索 10 次。", "累计搜索 100 次，关键词开始自己排队。",
         "累计搜索 1 000 次，你已经在索引里迷路又找到路。"], "⌕")
_series("genre", "genre_search", [1, 10, 50],
        ["题材旅人", "题材策展人", "题材百科"],
        ["第一次用题材/标签搜索。", "用题材搜索 10 次。",
         "用题材搜索 50 次，脑子里长出了一张分类地图。"], "✺")
_series("tag", "tag", [5, 20, 50],
        ["标签学徒", "标签猎人", "标签博物馆"],
        ["通过标签找到 5 次作品。", "通过标签找到 20 次作品。",
         "通过标签找到 50 次作品，标签已经认识你了。"], "#")
_series("import", "import", [1, 5, 20],
        ["第一枚书源", "书源炼金", "来源收藏家"],
        ["亲手导入并验证 1 个 Legado 书源。", "导入并验证 5 个书源。",
         "导入并验证 20 个书源，来源页开始有你的指纹。"], "⇣")
_series("wide", "wide_search", [1, 10],
        ["全源扫描", "全源雷达"],
        ["开启一次“宽搜”，让所有来源一起应答。", "累计开启 10 次宽搜。"], "◎")

# ── 打卡与积分（10）──────────────────────────────────────────
_series("checkin", "total_checkins", [1, 7, 30, 100, 365],
        ["今日签到", "七日谈", "三十日书签", "百日书签", "一年一页"],
        ["完成第一次阅读打卡。", "累计打卡 7 天。", "累计打卡 30 天。",
         "累计打卡 100 天。", "累计打卡 365 天，四季都翻过一页。"], "✓")
_series("streak", "streak", [3, 7, 30, 100],
        ["三日不断", "七日火种", "月度火种", "百日不熄"],
        ["连续打卡 3 天。", "连续打卡 7 天。", "连续打卡 30 天。",
         "连续打卡 100 天，火种已经变成灯塔。"], "⟡")
_series("points", "points", [100],
        ["积分小富翁"], ["积分余额达到 100，可以去奖励铺换点真东西。"], "◇")

# ── 时间与场景（12）──────────────────────────────────────────
_series("night", "night", [1, 10, 30],
        ["夜行性读者", "深夜常驻", "凌晨图书馆"],
        ["在 0–5 点读过一次书。", "在 0–5 点读过 10 次。",
         "在 0–5 点读过 30 次，夜班管理员认识你了。"], "☾")
_series("morning", "morning", [1, 10],
        ["晨光读者", "清晨常客"],
        ["在 5–8 点读过一次书。", "在 5–8 点读过 10 次。"], "☀")
_series("weekend", "weekend", [1, 10],
        ["周末翻页", "周末常驻"],
        ["周末打开过阅读器。", "周末打开阅读器 10 次。"], "✺")
_push("combo-night-morning", "昼夜双修", "深夜与清晨各读过 5 次，作息表已经写成书。",
      "☯", "gold", _both(lambda ctx: _event("night")(ctx) >= 5,
                         lambda ctx: _event("morning")(ctx) >= 5))
_push("combo-night-pages", "深夜图书馆", "深夜读过 20 次，累计翻过 1 000 页。",
      "☾", "gold", _both(lambda ctx: _event("night")(ctx) >= 20,
                         lambda ctx: _stat("pages")(ctx) >= 1000))
_push("combo-morning-checkin", "晨读习惯", "清晨读过 10 次，并累计打卡 7 天。",
      "☀", "gold", _both(lambda ctx: _event("morning")(ctx) >= 10,
                         lambda ctx: _engagement("total_checkins")(ctx) >= 7))
_push("combo-weekend-binge", "周末通读", "周末读过 10 次，且单日读过 100 页。",
      "✺", "gold", _both(lambda ctx: _event("weekend")(ctx) >= 10,
                         lambda ctx: _today("pages")(ctx) >= 100))
_push("combo-night-focus", "深夜专注", "深夜读过 5 次，并使用专注模式 3 次。",
      "◎", "gold", _both(lambda ctx: _event("night")(ctx) >= 5,
                         lambda ctx: _event("focus")(ctx) >= 3))

# ── 外观与阅读器（10）────────────────────────────────────────
_series("theme", "theme", [1, 5],
        ["调色盘", "配色导演"],
        ["第一次切换主题色。", "切换过 5 次主题色。"], "◐")
_series("font", "font", [1, 3],
        ["字体学徒", "字体收集者"],
        ["第一次切换内置字体。", "切换过 3 种内置字体。"], "Aa")
_series("autoplay", "autoplay", [1, 20],
        ["自动航行", "自动航行·远洋"],
        ["第一次开启自动播放。", "自动播放翻过 20 次页。"], "▷")
_series("focus", "focus", [1, 20],
        ["深潜模式", "深潜成瘾"],
        ["第一次进入专注阅读。", "进入专注阅读 20 次。"], "◎")
_series("eyecare", "eyecare", [1, 20],
        ["夜航护眼", "护眼老手"],
        ["第一次调节护眼暖度。", "调节护眼暖度 20 次。"], "☼")

# ── 分享、社交与季度（5）────────────────────────────────────
_series("share", "share", [1, 10],
        ["第一张海报", "海报印刷机"],
        ["生成并分享第一张漫卷海报。", "生成并分享 10 张海报。"], "↗")
_series("seasonal", "seasonal", [1, 10],
        ["新番考古学家", "新番原作猎人"],
        ["从季度新番原作栏目点开第一部原作。", "点开 10 部新番原作。"], "❄")
_series("login", "login", [1],
        ["多端旅人"], ["绑定第一种同步/登录方式。"], "◉")

# ── 聚合、本地与阅读器（5）────────────────────────────────
_series("merged", "merged", [1, 10],
        ["第一次缝合", "缝合怪"],
        ["第一次使用跨源聚合。", "跨源聚合 10 部作品。"], "⇄")
_series("local", "local", [1, 10],
        ["本地档案员", "本地书库"],
        ["从本地文件读第一部作品。", "从本地文件读 10 部作品。"], "⌂")
_series("reader", "reader_open", [1],
        ["推门而入"], ["第一次打开阅读器。"], "▤")

# ── 趣味组合（17）──────────────────────────────────────────
_push("combo-night-100", "夜猫子的一百页", "深夜读过 3 次，并累计翻过 100 页。",
      "☾", "gold", _both(lambda ctx: _event("night")(ctx) >= 3,
                         lambda ctx: _stat("pages")(ctx) >= 100))
_push("combo-fav-search", "收藏与搜索", "收藏 5 部作品，并累计搜索 30 次。",
      "♥", "gold", _both(lambda ctx: _stat("favorite_count")(ctx) >= 5,
                         lambda ctx: _stat("searches")(ctx) >= 30))
_push("combo-tag-fav", "标签图书馆", "通过标签找书 10 次，并收藏 10 部作品。",
      "#", "gold", _both(lambda ctx: _event("tag")(ctx) >= 10,
                         lambda ctx: _stat("favorite_count")(ctx) >= 10))
_push("combo-poster-theme", "海报工匠", "分享 3 张海报，并换过 2 次主题色。",
      "↗", "gold", _both(lambda ctx: _event("share")(ctx) >= 3,
                         lambda ctx: _event("theme")(ctx) >= 2))
_push("combo-autoplay-pages", "自动播放长片", "自动播放 5 次，并累计翻过 200 页。",
      "▷", "gold", _both(lambda ctx: _event("autoplay")(ctx) >= 5,
                         lambda ctx: _stat("pages")(ctx) >= 200))
_push("combo-eyecare-night", "护眼夜读", "调节护眼 3 次，并在深夜读过 3 次。",
      "☼", "gold", _both(lambda ctx: _event("eyecare")(ctx) >= 3,
                         lambda ctx: _event("night")(ctx) >= 3))
_push("combo-login-fav", "多端收藏家", "绑定 2 种同步方式，并收藏 10 部作品。",
      "◉", "gold", _both(lambda ctx: _event("login")(ctx) >= 2,
                         lambda ctx: _stat("favorite_count")(ctx) >= 10))
_push("combo-merged-import", "聚合猎人", "聚合 3 部作品，并导入 1 个书源。",
      "⇄", "gold", _both(lambda ctx: _event("merged")(ctx) >= 3,
                         lambda ctx: _event("import")(ctx) >= 1))
_push("combo-local-reader", "本地派", "读过 1 本本地书，并打开阅读器 10 次。",
      "⌂", "gold", _both(lambda ctx: _event("local")(ctx) >= 1,
                         lambda ctx: _event("reader_open")(ctx) >= 10))
_push("combo-morning-checkin3", "晨间打卡人", "清晨读过 3 次，并累计打卡 3 天。",
      "☀", "gold", _both(lambda ctx: _event("morning")(ctx) >= 3,
                         lambda ctx: _engagement("total_checkins")(ctx) >= 3))
_push("combo-weekend-minutes", "周末书虫", "周末读过 3 次，并累计阅读 10 小时。",
      "✺", "gold", _both(lambda ctx: _event("weekend")(ctx) >= 3,
                         lambda ctx: int(ctx["stats"].get("seconds", 0) or 0) >= 600 * 60))
_push("combo-search-genre", "搜索广度", "累计搜索 50 次，并用题材搜索 10 次。",
      "⌕", "gold", _both(lambda ctx: _stat("searches")(ctx) >= 50,
                         lambda ctx: _event("genre_search")(ctx) >= 10))
_push("combo-import-wide", "来源试验员", "导入 3 个书源，并开启 3 次宽搜。",
      "⇣", "gold", _both(lambda ctx: _event("import")(ctx) >= 3,
                         lambda ctx: _event("wide_search")(ctx) >= 3))
_push("combo-today-200", "阅读马拉松", "单日阅读达到 200 页。",
      "✧", "gold", lambda ctx: _today("pages")(ctx) >= 200)
_push("combo-font-theme", "字体排版师", "切换 5 种字体，并换过 5 次主题色。",
      "Aa", "gold", _both(lambda ctx: _event("font")(ctx) >= 5,
                         lambda ctx: _event("theme")(ctx) >= 5))
_push("combo-share-fav", "海报收藏", "分享 5 张海报，并收藏 20 部作品。",
      "↗", "gold", _both(lambda ctx: _event("share")(ctx) >= 5,
                         lambda ctx: _stat("favorite_count")(ctx) >= 20))
_push("combo-1000-100", "千页与百次", "累计翻过 1 000 页，并打开正文 100 次。",
      "✦", "rainbow", _both(lambda ctx: _stat("pages")(ctx) >= 1000,
                            lambda ctx: _stat("reads")(ctx) >= 100))
_push("combo-pages-books", "折角与书脊", "累计翻过 300 页，并留下 10 部作品的阅读进度。",
      "▤", "gold", _both(lambda ctx: _stat("pages")(ctx) >= 300,
                         lambda ctx: _stat("progress_count")(ctx) >= 10))

# ── 元成就（5 + 集齐）──────────────────────────────────────
for _n in [10, 20, 30, 40, 50]:
    _push(f"meta-{_n}", f"{_n} 枚隐藏勋章", f"累计解锁 {_n} 个隐藏成就。",
          "✧", "gold" if _n < 50 else "rainbow",
          (lambda ctx, n=_n: len(ctx.get("unlocked") or {}) >= n))

assert len(_SPECS) == 99, len(_SPECS)
DEFINITIONS = list(_SPECS)
DEFINITIONS.append({
    "id": "all-100", "name": "漫卷全集",
    "desc": "集齐前 99 个隐藏成就后自动获得。",
    "icon": "✦", "tier": "rainbow",
    "test": lambda ctx: len(ctx.get("unlocked", {})) >= 99,
})


def _public(spec, at=None):
    row = {key: spec[key] for key in ("id", "name", "desc", "icon", "tier")}
    if at is not None:
        row["at"] = at
    return row


def _ctx(data):
    stats = dict(data.get("stats") or {})
    engagement = data.get("engagement") or {}
    stats["progress_count"] = len(data.get("progress") or {})
    stats["favorite_count"] = len(data.get("favorites") or [])
    achievements_state = data.get("achievements") or {}
    if not isinstance(achievements_state, dict):
        achievements_state = {}
    return {
        "stats": stats,
        "daily": stats.get("daily") or {},
        "today": time.strftime("%Y-%m-%d"),
        "engagement": engagement if isinstance(engagement, dict) else {},
        "events": achievements_state.get("events") or {},
        "unlocked": achievements_state.get("unlocked") or {},
    }


def check():
    """检查并解锁；只返回本次新获得的成就。"""
    now = time.time()
    new = []
    with userdata.LOCK:
        data = userdata._load()
        state = data.get("achievements")
        if not isinstance(state, dict):
            state = {}
            data["achievements"] = state
        repaired = False
        unlocked = state.get("unlocked")
        if not isinstance(unlocked, dict):
            unlocked = {}
            state["unlocked"] = unlocked
            repaired = True
        events = state.get("events")
        if not isinstance(events, dict):
            events = {}
            state["events"] = events
            repaired = True
        context = _ctx(data)
        for spec in DEFINITIONS:
            if spec["id"] in unlocked:
                continue
            try:
                passed = bool(spec["test"](context))
            except Exception:
                passed = False
            if passed:
                unlocked[spec["id"]] = {"at": now}
                new.append(_public(spec, now))
                context["unlocked"] = unlocked
        if new or repaired:
            userdata._save(data)
    return new


def unlocked():
    check()
    with userdata.LOCK:
        data = userdata._load()
    state = (data.get("achievements") or {}).get("unlocked")
    if not isinstance(state, dict):
        state = {}
    by_id = {spec["id"]: spec for spec in DEFINITIONS}
    rows = []
    for key, value in state.items():
        spec = by_id.get(key)
        if spec:
            rows.append(_public(spec, value.get("at")))
    rows.sort(key=lambda row: row.get("at") or 0, reverse=True)
    return rows


def record_event(event):
    event = str(event or "").strip()[:40]
    if not event:
        return []
    with userdata.LOCK:
        data = userdata._load()
        achievements_state = data.get("achievements")
        if not isinstance(achievements_state, dict):
            achievements_state = {}
            data["achievements"] = achievements_state
        events = achievements_state.get("events")
        if not isinstance(events, dict):
            events = {}
            achievements_state["events"] = events
        events[event] = int(events.get(event, 0) or 0) + 1
        hour = time.localtime().tm_hour
        if 0 <= hour < 5:
            events["night"] = int(events.get("night", 0) or 0) + 1
        elif 5 <= hour < 8:
            events["morning"] = int(events.get("morning", 0) or 0) + 1
        if time.localtime().tm_wday >= 5:
            events["weekend"] = int(events.get("weekend", 0) or 0) + 1
        userdata._save(data)
    return check()


def summary():
    rows = unlocked()
    return {"unlocked": rows, "total": len(DEFINITIONS), "count": len(rows)}
