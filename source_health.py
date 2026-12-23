# -*- coding: utf-8 -*-
"""来源运行时健康度 2.0：成功/失败、连续失败、阶段化失败原因与自动隔离。

静态置信度来自逐源实测；这里只叠加实际使用中的健康信号，没有样本时绝不改动分数。
数据落盘到 source-health.json。

2.0 新增：
- 阶段化记录：search / directory / chapter / image / ad（别名 contents→directory）。
- 连续同一阶段失败达到阈值后自动隔离；冷却到期进入半开（half-open），可被重新尝试，
  成功一次即彻底恢复，再次失败则重新计入隔离。
- 手动恢复：release(source) / reset(sources)。

旧 API（record / record_many / snapshot / is_down / adjust / reset）签名与返回值
保持兼容，stage 为可选关键字参数，不传时行为与旧版一致。
"""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

ROOT = Path(os.environ.get("MJ_ROOT") or Path(__file__).resolve().parent)
FILE = ROOT / "source-health.json"
LOCK = threading.Lock()

#: 健康度阶段（与四段契约 search/directory/chapter/image 对齐；ad 用于广告/横幅拦截）。
STAGES = ("search", "directory", "chapter", "image", "ad")
#: 历史阶段名/别名字典归一化。
STAGE_ALIASES = {
    "contents": "directory",
    "catalog": "directory",
    "work": "directory",
    "toc": "directory",
}
STAGE_LABELS = {
    "search": "搜索",
    "directory": "目录",
    "chapter": "章节",
    "image": "图片",
    "ad": "广告",
}
#: 连续同一阶段失败达到该次数即自动隔离。
QUARANTINE_STREAK = 2
#: 默认隔离冷却（秒）；到期后半开放行重试。
DEFAULT_COOLDOWN = 30 * 60
#: 旧版连续失败判死阈值（保留给 is_down / adjust）。
LEGACY_DOWN_THRESHOLD = 3


def normalize_stage(value):
    """把阶段名归一化为 STAGES 之一；无法识别时返回空串。"""
    stage = str(value or "").strip().lower()
    if not stage:
        return ""
    stage = STAGE_ALIASES.get(stage, stage)
    return stage if stage in STAGES else ""


def stage_label(stage):
    """阶段中文名；未知阶段返回原值。"""
    return STAGE_LABELS.get(normalize_stage(stage), str(stage or ""))


def _read():
    try:
        data = json.loads(FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError, TypeError):
        return {}


def _repair_legacy(data):
    """旧版本的 DoH 回退会把图片/重定向请求记成连续失败；升级后自动解冻这些源。"""
    changed = False
    for row in data.values():
        if not isinstance(row, dict):
            continue
        error = str(row.get("last_error") or "")
        if "DoH 通道不支持" in error or "DoH 通道不支持该请求" in error:
            row["fail_streak"] = 0
            row["last_error"] = ""
            row["updated"] = int(time.time())
            changed = True
        elif "本轮搜索超时未返回" in error:
            # 3.10：排队/超时以前也被记进连续失败并冷却 6 小时，结果一轮搜索就把
            # 半个来源池藏起来。现在这类超时不再触发冷却（soft timeout），旧账一次性清零。
            row["fail_streak"] = 0
            row["last_error"] = ""
            row["updated"] = int(time.time())
            changed = True
    return changed


DATA = _read()


def _save():
    try:
        temp = FILE.with_suffix(".tmp")
        temp.write_text(json.dumps(DATA, ensure_ascii=False, indent=2), encoding="utf-8")
        temp.replace(FILE)
    except OSError:
        pass


if _repair_legacy(DATA):
    _save()


def _default_row():
    return {
        "samples": 0, "ok": 0, "fail": 0, "fail_streak": 0,
        "last_ms": 0, "last_error": "", "updated": 0,
        "stage": "", "stage_fail_streak": 0, "stage_history": {},
        "quarantined": False, "quarantined_at": 0, "cooldown_until": 0, "released_at": 0,
    }


def _release(row, now):
    """成功或手动恢复时清掉隔离与连续失败痕迹。"""
    row["quarantined"] = False
    row["quarantined_at"] = 0
    row["cooldown_until"] = 0
    row["released_at"] = now
    row["fail_streak"] = 0
    row["stage_fail_streak"] = 0
    row["stage"] = ""
    row["stage_history"] = {}
    row["last_error"] = ""


def _update(row, ok, ms, error="", soft=False, stage=""):
    now = int(time.time())
    row["samples"] = int(row.get("samples") or 0) + 1
    row["last_ms"] = max(0, int(ms or 0))
    row["updated"] = now
    if ok:
        row["ok"] = int(row.get("ok") or 0) + 1
        _release(row, now)
        return
    row["fail"] = int(row.get("fail") or 0) + 1
    row["last_error"] = str(error or "无结果")[:140]
    if soft:
        # soft timeout：排队/本轮超时不计入连续失败，也不触发隔离（旧版行为保留）。
        return
    row["fail_streak"] = int(row.get("fail_streak") or 0) + 1
    stage = normalize_stage(stage) or normalize_stage(row.get("stage"))
    if stage:
        if row.get("stage") == stage:
            row["stage_fail_streak"] = int(row.get("stage_fail_streak") or 0) + 1
        else:
            row["stage_fail_streak"] = 1
        history = row.get("stage_history") or {}
        history[stage] = int(history.get(stage) or 0) + 1
        row["stage_history"] = history
        row["stage"] = stage
        if row["stage_fail_streak"] >= QUARANTINE_STREAK:
            row["quarantined"] = True
            row["quarantined_at"] = now
            row["cooldown_until"] = now + DEFAULT_COOLDOWN


def record_many(sources, ok, ms, error="", soft=False, stage=""):
    """批量写健康度，避免一轮搜索收尾时对每个超时源各写一次文件。"""
    sources = [source for source in sources if source]
    if not sources:
        return
    with LOCK:
        for source in sources:
            row = DATA.setdefault(source, _default_row())
            _update(row, ok, ms, error, soft=soft, stage=stage)
        _save()


def record(source, ok, ms, error="", soft=False, stage=""):
    if not source:
        return
    with LOCK:
        row = DATA.setdefault(source, _default_row())
        _update(row, ok, ms, error, soft=soft, stage=stage)
        _save()


def record_stage(source, stage, ok, ms, error="", soft=False):
    """阶段化记录的便捷入口：record(source, ok, ms, error, soft, stage=stage)。"""
    record(source, ok, ms, error=error, soft=soft, stage=stage)


def quarantine(source, stage="", reason="", cooldown=None):
    """把来源标记为自动隔离；冷却到期后半开放行。返回隔离记录行。"""
    if not source:
        return {}
    cooldown = DEFAULT_COOLDOWN if cooldown is None else max(0, int(cooldown))
    now = int(time.time())
    with LOCK:
        row = DATA.setdefault(source, _default_row())
        stage = normalize_stage(stage)
        if stage:
            row["stage"] = stage
        row["quarantined"] = True
        row["quarantined_at"] = now
        row["cooldown_until"] = now + cooldown
        row["last_error"] = str(reason or row.get("last_error") or "连续阶段失败")[:140]
        row["updated"] = now
        _save()
        return dict(row)


def release(source):
    """手动恢复：清除隔离状态与连续失败痕迹，下次搜索重新尝试。"""
    if not source:
        return False
    with LOCK:
        row = DATA.get(source)
        if not isinstance(row, dict):
            return False
        _release(row, int(time.time()))
        _save()
        return True


def reset(sources=None):
    """把指定来源（或全部）的连续失败与隔离清零；下次搜索会重新尝试。"""
    with LOCK:
        keys = list(DATA) if not sources else [source for source in sources if source in DATA]
        now = int(time.time())
        for source in keys:
            row = DATA.get(source)
            if not isinstance(row, dict):
                continue
            _release(row, now)
        _save()
        return len(keys)


def is_quarantined(source, cooldown=None):
    """是否仍在隔离冷却内；冷却到期返回 False（半开，可重试）。

    cooldown 显式传入时按传入秒数判断；否则取记录里的 cooldown_until。
    """
    row = DATA.get(source) or {}
    if not row.get("quarantined"):
        return False
    now = time.time()
    if cooldown is not None:
        return now < int(row.get("quarantined_at") or 0) + max(0, int(cooldown))
    return now < int(row.get("cooldown_until") or 0)


def snapshot(source):
    row = DATA.get(source) or {}
    samples = int(row.get("samples") or 0)
    rate = round(int(row.get("ok") or 0) / samples, 3) if samples else None
    streak = int(row.get("fail_streak") or 0)
    quarantined = bool(row.get("quarantined"))
    now = time.time()
    cooldown_until = int(row.get("cooldown_until") or 0)
    remaining = max(0, cooldown_until - int(now))
    if quarantined and remaining > 0:
        state = "quarantined"
    elif quarantined:
        state = "half_open"
    elif not samples:
        state = "unknown"
    elif streak >= LEGACY_DOWN_THRESHOLD:
        state = "down"
    elif streak:
        state = "degraded"
    else:
        state = "ok"
    return {"samples": samples, "success_rate": rate,
            "fail_streak": streak,
            "last_ms": int(row.get("last_ms") or 0),
            "last_error": str(row.get("last_error") or ""),
            "state": state,
            "stage": normalize_stage(row.get("stage")),
            "stage_fail_streak": int(row.get("stage_fail_streak") or 0),
            "quarantined": quarantined,
            "cooldown_until": cooldown_until,
            "cooldown_remaining": remaining}


def is_down(source, threshold=LEGACY_DOWN_THRESHOLD, cooldown=20 * 60):
    """连续失败达到阈值时暂停宽搜；冷却后半开重试，避免永久拉黑。

    2.0：处于自动隔离冷却内的来源同样视为 down；冷却到期后放行一次重试。
    """
    row = DATA.get(source) or {}
    if is_quarantined(source, cooldown=cooldown):
        return True
    if int(row.get("fail_streak") or 0) < threshold:
        return False
    updated = int(row.get("updated") or 0)
    return bool(updated and time.time() - updated < cooldown)


def adjust(source, base):
    """按运行时健康度修正静态分；样本不足时不动。"""
    row = DATA.get(source) or {}
    samples = int(row.get("samples") or 0)
    if samples < 2:
        return base
    rate = int(row.get("ok") or 0) / samples
    delta = 0
    if samples >= 5 and rate >= 0.80:
        delta += 3
    elif samples >= 3 and rate < 0.35:
        delta -= 12
    elif samples >= 3 and rate < 0.60:
        delta -= 6
    streak = int(row.get("fail_streak") or 0)
    if streak >= 5:
        delta -= 8
    elif streak >= 3:
        delta -= 5
    elif streak >= 2:
        delta -= 2
    # 2.0：同一阶段连续失败 ≥2 次，额外压分（目录/章节/图片阶段故障更影响阅读）。
    if int(row.get("stage_fail_streak") or 0) >= QUARANTINE_STREAK:
        delta -= 4
    if int(row.get("last_ms") or 0) >= 12_000:
        delta -= 2
    return max(52, min(97, base + delta))
