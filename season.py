# -*- coding: utf-8 -*-
"""季度新番改编原作：用 AniList 当前季度动画的 relations 找原作（漫画/轻小说）。"""
from __future__ import annotations

import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests

import network

ANILIST = "https://graphql.anilist.co"
SEASONS = ("WINTER", "SPRING", "SUMMER", "FALL")
SEASON_LABELS = {"WINTER": "冬", "SPRING": "春", "SUMMER": "夏", "FALL": "秋"}
_CACHE = {}
_LOCK = threading.Lock()

QUERY = """
query ($season: MediaSeason, $year: Int) {
  Page(page: 1, perPage: 36) {
    media(season: $season, seasonYear: $year, type: ANIME, isAdult: false, sort: POPULARITY_DESC) {
      id
      title { romaji english native }
      coverImage { large }
      siteUrl
      format
      averageScore
      relations {
        edges {
          relationType
          node {
            id
            type
            format
            title { romaji english native }
            coverImage { large }
            siteUrl
            averageScore
          }
        }
      }
    }
  }
}
"""


def current_season(now=None):
    now = now or time.localtime()
    month = now.tm_mon
    if month <= 3:
        return "WINTER", now.tm_year
    if month <= 6:
        return "SPRING", now.tm_year
    if month <= 9:
        return "SUMMER", now.tm_year
    return "FALL", now.tm_year


def season_options(count=12):
    season, year = current_season()
    index = SEASONS.index(season)
    rows = []
    for _ in range(count):
        season = SEASONS[index]
        rows.append({"season": season, "year": year, "label": f"{year} {SEASON_LABELS[season]}季"})
        index -= 1
        if index < 0:
            index = 3
            year -= 1
    return rows


def _title(row):
    title = row.get("title") or {}
    return (title.get("native") or title.get("romaji") or title.get("english") or "").strip()


def _clean(text):
    return re.sub(r"\s+", " ", str(text or "")).strip()


def _post(payload, timeout=(5, 12)):
    proxies = network.proxies()
    response = requests.post(ANILIST, json=payload,
                             headers={"Accept": "application/json", "User-Agent": "Mangjuan/3.9.2"},
                             timeout=timeout, proxies=proxies, verify=False)
    if response.status_code != 200:
        raise RuntimeError(f"AniList HTTP {response.status_code}")
    return response.json()


def _originals(media):
    rows = []
    seen = set()
    for edge in ((media.get("relations") or {}).get("edges") or []):
        node = edge.get("node") or {}
        if edge.get("relationType") not in {"ADAPTATION", "SOURCE", "PARENT"}:
            continue
        if node.get("type") != "MANGA":
            continue
        if node.get("format") not in {"MANGA", "NOVEL", "ONE_SHOT", "LIGHT_NOVEL"}:
            continue
        key = node.get("id")
        if key in seen:
            continue
        seen.add(key)
        title = _title(node)
        if not title:
            continue
        rows.append({
            "id": key,
            "title": title,
            "format": node.get("format") or "MANGA",
            "cover": (node.get("coverImage") or {}).get("large") or "",
            "url": node.get("siteUrl") or "",
            "score": round(float(node.get("averageScore") or 0) / 10, 1) if node.get("averageScore") else None,
        })
    return rows


def _load(season, year):
    data = _post({"query": QUERY, "variables": {"season": season, "year": year}})
    media = ((data.get("data") or {}).get("Page") or {}).get("media") or []
    rows = []
    for item in media:
        originals = _originals(item)
        if not originals:
            continue
        rows.append({
            "id": item.get("id"),
            "title": _clean(_title(item)),
            "cover": (item.get("coverImage") or {}).get("large") or "",
            "url": item.get("siteUrl") or "",
            "format": item.get("format") or "",
            "score": round(float(item.get("averageScore") or 0) / 10, 1) if item.get("averageScore") else None,
            "originals": originals,
        })
    return rows


def season_payload(season=None, year=None, refresh=False):
    season = season if season in SEASONS else current_season()[0]
    try:
        year = int(year or current_season()[1])
    except (TypeError, ValueError):
        year = current_season()[1]
    key = f"{season}:{year}"
    with _LOCK:
        hit = _CACHE.get(key)
    if hit and not refresh and time.time() - hit[0] < 3 * 3600:
        return hit[1]
    try:
        items = _load(season, year)
    except Exception as exc:  # noqa: BLE001
        # AniList 限流（429）时 5 分钟内不再重打，否则每次进季度页都要多等十几秒。
        payload = {"season": season, "year": year, "label": f"{year} {SEASON_LABELS.get(season, season)}季",
                   "items": [], "options": season_options(),
                   "error": f"AniList 暂时不可用：{exc}"}
        with _LOCK:
            _CACHE[key] = (time.time() - 3 * 3600 + 300, payload)
        return payload
    payload = {"season": season, "year": year, "label": f"{year} {SEASON_LABELS.get(season, season)}季",
               "items": items, "options": season_options(), "updated": time.time()}
    if items:
        with _LOCK:
            _CACHE[key] = (time.time(), payload)
    return payload
