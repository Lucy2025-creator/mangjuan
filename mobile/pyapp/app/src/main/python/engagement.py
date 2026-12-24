# -*- coding: utf-8 -*-
"""每日阅读打卡：按阅读页数/时长发放积分，连续打卡有额外奖励。"""
from __future__ import annotations

import time
from datetime import date, timedelta

import achievements
import userdata

TARGET_PAGES = 30
TARGET_SECONDS = 15 * 60

# 连续打卡下一档里程碑（天）；用于前端展示进度，不改变既有奖励规则。
STREAK_MILESTONES = (3, 7, 30, 100)


def _days_since(day_str):
    """距上次打卡的自然日数；非法日期返回 99。"""
    if not day_str:
        return 0
    try:
        return (date.today() - date.fromisoformat(day_str)).days
    except ValueError:
        return 99


def _next_streak_target(streak):
    for target in STREAK_MILESTONES:
        if streak < target:
            return target
    return STREAK_MILESTONES[-1]


def _safe_int(value, default=0):
    """容错整数解析：损坏/旧数据里的 None、空串、非法数值一律回退默认值，不抛错。"""
    try:
        n = int(value)
        return n if n >= 0 else default
    except (TypeError, ValueError):
        return default


def _rewards_dict(data):
    rewards = data.get("rewards")
    if not isinstance(rewards, dict):
        rewards = {"makeup": 0, "unlocked": []}
        data["rewards"] = rewards
    return rewards

# 积分奖励铺：补签卡是实际权益，主题/字体是永久解锁。
REWARD_ITEMS = {
    "makeup": {"name": "补签卡", "cost": 25, "kind": "consumable", "icon": "↩",
               "desc": "中断 1 天时，下次打卡自动续上连续天数。"},
    "accent-gold": {"name": "鎏金主题", "cost": 60, "kind": "permanent", "icon": "◐",
                    "desc": "永久解锁外观主题色「鎏金」。"},
    "font-hand": {"name": "手札字体", "cost": 60, "kind": "permanent", "icon": "✍",
                  "desc": "永久解锁内置字体「手札」。",},
}


def _today():
    return time.strftime("%Y-%m-%d")


def _yesterday():
    return time.strftime("%Y-%m-%d", time.localtime(time.time() - 86400))


def _state(data):
    eng = data.get("engagement") or {}
    daily = (data.get("stats") or {}).get("daily") or {}
    today = _today()
    stat = daily.get(today) or {}
    last = eng.get("last") or ""
    checked = last == today
    streak = _safe_int(eng.get("streak"))
    days_since_last = _days_since(last) if last and not checked else 0
    # 中断：上次不是今天也不是昨天，下次打卡会从 1 重新累计；展示仍保留旧值。
    broken = bool(last and not checked and last != _yesterday())
    next_target = _next_streak_target(streak)
    streak_progress = round(min(1.0, streak / next_target), 3) if next_target else 1.0
    rewards = _rewards_dict(data)
    makeup = _safe_int(rewards.get("makeup"))
    # 补签卡可续档：恰好中断 1 天（gap==2）且持有补签卡，checkin() 会自动续上。
    makeup_saveable = not checked and days_since_last == 2 and makeup > 0
    stats = data.get("stats") or {}
    return {
        "checked": checked,
        "streak": streak,
        "streak_broken": broken,
        "days_since_last": days_since_last,
        "next_streak_target": next_target,
        "streak_to_target": max(0, next_target - streak),
        "streak_progress": streak_progress,
        "makeup_saveable": makeup_saveable,
        "points": _safe_int(eng.get("points")),
        "total_checkins": _safe_int(eng.get("total_checkins")),
        "today": today,
        "pages": _safe_int(stat.get("pages")),
        "seconds": _safe_int(stat.get("seconds")),
        "total_pages": _safe_int(stats.get("pages")),
        "total_seconds": _safe_int(stats.get("seconds")),
        "total_reads": _safe_int(stats.get("reads")),
        "target_pages": TARGET_PAGES,
        "target_seconds": TARGET_SECONDS,
        "history": [
            {"day": day, "pages": _safe_int((daily.get(day) or {}).get("pages")),
             "seconds": _safe_int((daily.get(day) or {}).get("seconds"))}
            for day in sorted(daily.keys())[-7:]
        ],
        "checkins": {day: value for day, value in (eng.get("checkins") or {}).items()
                     if day >= time.strftime("%Y-%m-%d", time.localtime(time.time() - 6 * 86400))},
        "makeup": makeup,
        "unlocked_rewards": list(rewards.get("unlocked") or []),
    }


def reward_catalog():
    return [{"id": key, **value} for key, value in REWARD_ITEMS.items()]


def status():
    with userdata.LOCK:
        data = userdata._load()
        state = _state(data)
    state["achievements"] = achievements.summary()
    state["rewards"] = reward_catalog()
    return state


def redeem(item_id):
    """积分兑换：补签卡可重复购买，永久主题/字体只能解锁一次。"""
    item_id = str(item_id or "").strip()
    item = REWARD_ITEMS.get(item_id)
    if not item:
        return {"ok": False, "error": "unknown_reward"}
    with userdata.LOCK:
        data = userdata._load()
        rewards = _rewards_dict(data)
        eng = data.setdefault("engagement", {})
        if not isinstance(eng, dict):
            eng = {}
            data["engagement"] = eng
        points = _safe_int(eng.get("points"))
        unlocked = list(rewards.get("unlocked") or [])
        if item["kind"] == "permanent" and item_id in unlocked:
            return {"ok": False, "error": "already_unlocked"}
        if points < item["cost"]:
            return {"ok": False, "error": "not_enough_points",
                    "points": points, "cost": item["cost"]}
        eng["points"] = points - item["cost"]
        if item["kind"] == "consumable":
            rewards["makeup"] = _safe_int(rewards.get("makeup")) + 1
        else:
            unlocked.append(item_id)
        rewards["unlocked"] = unlocked
        userdata._save(data)
        state = _state(data)
    state["ok"] = True
    state["redeemed"] = item_id
    state["rewards"] = reward_catalog()
    return state


def checkin():
    today = _today()
    makeup_used = False
    with userdata.LOCK:
        data = userdata._load()
        eng = data.setdefault("engagement", {})
        if not isinstance(eng, dict):
            eng = {}
            data["engagement"] = eng
        if eng.get("last") == today:
            state = _state(data)
            state["already"] = True
        else:
            daily = (data.get("stats") or {}).get("daily") or {}
            stat = daily.get(today) or {}
            pages = _safe_int(stat.get("pages"))
            seconds = _safe_int(stat.get("seconds"))
            streak = _safe_int(eng.get("streak"))
            rewards = _rewards_dict(data)
            last = str(eng.get("last") or "")
            if last and last != today and last != _yesterday():
                try:
                    gap = (date.today() - date.fromisoformat(last)).days
                except ValueError:
                    gap = 99
                if gap == 2 and _safe_int(rewards.get("makeup")) > 0:
                    rewards["makeup"] = _safe_int(rewards.get("makeup")) - 1
                    eng["last"] = _yesterday()
                    makeup_used = True
            if eng.get("last") == _yesterday():
                streak += 1
            else:
                streak = 1
            reward = 3
            if pages >= TARGET_PAGES:
                reward += 5
            if seconds >= TARGET_SECONDS:
                reward += 5
            if streak >= 7:
                reward += 2
            if streak >= 30:
                reward += 3
            eng["streak"] = streak
            eng["last"] = today
            eng["points"] = _safe_int(eng.get("points")) + reward
            eng["total_checkins"] = _safe_int(eng.get("total_checkins")) + 1
            if not isinstance(eng.get("checkins"), dict):
                eng["checkins"] = {}
            eng["checkins"][today] = {
                "pages": pages, "seconds": seconds, "reward": reward,
                "streak": streak, "at": time.time(), "makeup": makeup_used,
            }
            userdata._save(data)
            state = _state(data)
            state["already"] = False
            state["reward"] = reward
    if makeup_used:
        achievements.record_event("makeup")
    state["makeup_used"] = makeup_used
    state["new"] = achievements.check()
    state["achievements"] = achievements.summary()
    state["rewards"] = reward_catalog()
    return state
