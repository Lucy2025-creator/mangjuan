# -*- coding: utf-8 -*-
"""每日阅读打卡：按阅读页数/时长发放积分，连续打卡有额外奖励。"""
from __future__ import annotations

import time
from datetime import date, timedelta

import achievements
import userdata

TARGET_PAGES = 30
TARGET_SECONDS = 15 * 60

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
    streak = int(eng.get("streak", 0) or 0)
    if not checked and last and last != _yesterday() and last != today:
        # 展示时中断后的连续天数在下次打卡时重置，这里先显示旧值
        pass
    stats = data.get("stats") or {}
    return {
        "checked": checked,
        "streak": streak,
        "points": int(eng.get("points", 0) or 0),
        "total_checkins": int(eng.get("total_checkins", 0) or 0),
        "today": today,
        "pages": int(stat.get("pages", 0) or 0),
        "seconds": int(stat.get("seconds", 0) or 0),
        "total_pages": int(stats.get("pages", 0) or 0),
        "total_seconds": int(stats.get("seconds", 0) or 0),
        "total_reads": int(stats.get("reads", 0) or 0),
        "target_pages": TARGET_PAGES,
        "target_seconds": TARGET_SECONDS,
        "history": [
            {"day": day, "pages": int((daily.get(day) or {}).get("pages", 0) or 0),
             "seconds": int((daily.get(day) or {}).get("seconds", 0) or 0)}
            for day in sorted(daily.keys())[-7:]
        ],
        "checkins": {day: value for day, value in (eng.get("checkins") or {}).items()
                     if day >= time.strftime("%Y-%m-%d", time.localtime(time.time() - 6 * 86400))},
        "makeup": int((data.get("rewards") or {}).get("makeup", 0) or 0),
        "unlocked_rewards": list((data.get("rewards") or {}).get("unlocked") or []),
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
        rewards = data.setdefault("rewards", {"makeup": 0, "unlocked": []})
        eng = data["engagement"]
        points = int(eng.get("points", 0) or 0)
        unlocked = list(rewards.get("unlocked") or [])
        if item["kind"] == "permanent" and item_id in unlocked:
            return {"ok": False, "error": "already_unlocked"}
        if points < item["cost"]:
            return {"ok": False, "error": "not_enough_points",
                    "points": points, "cost": item["cost"]}
        eng["points"] = points - item["cost"]
        if item["kind"] == "consumable":
            rewards["makeup"] = int(rewards.get("makeup", 0) or 0) + 1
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
        eng = data["engagement"]
        if eng.get("last") == today:
            state = _state(data)
            state["already"] = True
        else:
            daily = (data.get("stats") or {}).get("daily") or {}
            stat = daily.get(today) or {}
            pages = int(stat.get("pages", 0) or 0)
            seconds = int(stat.get("seconds", 0) or 0)
            streak = int(eng.get("streak", 0) or 0)
            rewards = data.setdefault("rewards", {"makeup": 0, "unlocked": []})
            last = str(eng.get("last") or "")
            if last and last != today and last != _yesterday():
                try:
                    gap = (date.today() - date.fromisoformat(last)).days
                except ValueError:
                    gap = 99
                if gap == 2 and int(rewards.get("makeup", 0) or 0) > 0:
                    rewards["makeup"] = int(rewards.get("makeup", 0) or 0) - 1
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
            eng["points"] = int(eng.get("points", 0) or 0) + reward
            eng["total_checkins"] = int(eng.get("total_checkins", 0) or 0) + 1
            eng.setdefault("checkins", {})[today] = {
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
