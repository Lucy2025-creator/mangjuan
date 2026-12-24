# -*- coding: utf-8 -*-
"""5.0.0-alpha.3 翻译提供方选择策略：自动 / 端侧优先 / 远程优先。

提供方：``device``（ML Kit 离线，仅手机 App 可用）、``ollama``、``openai``、``mtu``。
本模块只决定「尝试顺序」，不发请求；真正可用性仍由 translation.py 的
``ensure_model / ask_vision`` 异常链路兜底，失败后按顺序回退。

策略取值（settings.translate.provider_strategy，缺省 ``auto``）：
- ``auto``：跟随用户配置；配置端侧则远程兜底，配置远程则端侧兜底；
- ``device_first``：端侧优先，不可用（如桌面）再走远程；
- ``remote_first``：远程优先，端侧仅作最后兜底；
- ``mtu_first``：MTU sidecar 优先，其余远程提供方紧随其后，端侧兜底。
"""
from __future__ import annotations

import re
from typing import Dict, List, Optional

STRATEGIES = ("auto", "device_first", "remote_first", "mtu_first")
REMOTE_PROVIDERS = ("ollama", "openai", "mtu")
REMOTE_PREFERENCE = ("ollama", "openai", "mtu")
ALL_PROVIDERS = ("device",) + REMOTE_PROVIDERS

# --------------------------------------------------------------------------- #
# 视觉模型目录（5.0.0-alpha.6）
#
# 仅记录「推荐可选」的模型与资源提示；用户在 OpenAI 兼容端点填的自定义模型名
# 不在此目录也允许透传（只要通过合法字符校验）。目录用于：
#   - 设置页下拉推荐与默认模型标注；
#   - 本地 Ollama 模型缺失时按顺序回退到已安装的已知视觉模型。
# --------------------------------------------------------------------------- #

#: 模型名合法字符：字母数字与常见分隔符，长度 1–64，拒绝空格/控制字符/路径穿越。
MODEL_ID_RE = re.compile(r"^[A-Za-z0-9._:/\-]{1,64}$")

#: 本地 Ollama 视觉模型（按推荐顺序）。
#
# ``tier`` 用于质量优先 / 速度优先的推荐排序：
#   - ``balanced``：覆盖与速度均衡，作为缺省推荐；
#   - ``speed``：速度优先，显存 / 算力紧张或追求最快出图；
#   - ``quality``：质量优先，密集对白 / 长段旁白识别更全、译文更完整，代价是更慢、冷启动更久。
# ``scenario`` 为面向用户的选型说明；``size_note`` 为体积 / 显存提示。
KNOWN_OLLAMA_MODELS: List[Dict[str, str]] = [
    {
        "id": "qwen3-vl:4b-instruct",
        "label": "Qwen3-VL 4B Instruct（默认推荐，覆盖与速度均衡）",
        "size_note": "约 3.3 GB，4–6 GB 显存可跑；实测平均 2.6 s/页，识别条数与长段译文更完整",
        "scenario": "均衡默认：对白覆盖、译文流畅度与速度折中",
        "tier": "balanced",
        "provider": "ollama",
        "vram_needed_mb": 6144,
    },
    {
        "id": "qwen3-vl:4b",
        "label": "Qwen3-VL 4B（速度优先，本地最轻量）",
        "size_note": "约 3.3 GB，4–6 GB 显存可跑；实测平均 1.6 s/页，最快但密集页易漏识别",
        "scenario": "速度优先：显存 / 算力紧张、追求最快出图时使用",
        "tier": "speed",
        "provider": "ollama",
        "vram_needed_mb": 6144,
    },
    {
        "id": "qwen3-vl:8b",
        "label": "Qwen3-VL 8B（质量优先，本地更强）",
        "size_note": "约 6.2 GB，建议 8 GB 以上显存；实测平均约 4.1 s/页、冷启动约 67 s，长段旁白更完整",
        "scenario": "质量优先：密集对白 / 长段旁白识别更全、译文更自然，单页更慢、冷启动更久",
        "tier": "quality",
        "provider": "ollama",
        "vram_needed_mb": 8192,
    },
    {
        "id": "qwen2.5vl:7b",
        "label": "Qwen2.5-VL 7B（上一代旗舰本地版，实测不优先推荐）",
        "size_note": "约 6.0 GB；实测单页最慢约 5.3 s、冷启动约 53 s、驻留显存偏高（约 12.6 GB），长旁白流畅但部分气泡丢框",
        "scenario": "质量优先备选：上一代本地旗舰；本机实测质量分接近 8B，但更慢、更占显存，不排在 8B 之前",
        "tier": "quality",
        "provider": "ollama",
        "vram_needed_mb": 14336,
    },
]

#: 各档位在推荐排序中的先后（质量优先 / 速度优先分别重排）。
_TIER_PRIORITY = {
    "quality": ("quality", "balanced", "speed"),
    "speed": ("speed", "balanced", "quality"),
    "balanced": ("balanced", "speed", "quality"),
}

#: OpenAI 兼容端点常见可选视觉模型（云端，需 API Key）。
KNOWN_OPENAI_MODELS: List[Dict[str, str]] = [
    {
        "id": "Qwen/Qwen2.5-VL-72B-Instruct",
        "label": "Qwen2.5-VL 72B Instruct（云端强模型）",
        "size_note": "云端推理，需 API Key",
        "provider": "openai",
    },
]

#: 本地 Ollama 回退候选顺序（配置模型缺失时依次尝试）。
FALLBACK_OLLAMA_MODELS = ("qwen3-vl:4b-instruct", "qwen3-vl:4b")

#: 缺省推荐模型（桌面本地 Ollama 默认）。
DEFAULT_OLLAMA_MODEL = "qwen3-vl:4b-instruct"


def validate_model_name(value: str) -> str:
    """校验模型名合法；非法抛 ValueError。返回去空白后的模型名。"""
    name = str(value or "").strip()
    if not MODEL_ID_RE.fullmatch(name):
        raise ValueError("模型名只能包含字母、数字和 . _ : / -，长度 1–64")
    return name


def known_models(provider: str = "ollama") -> List[Dict[str, str]]:
    """按提供方返回推荐模型目录（副本）。

    - ollama：本地视觉模型清单；
    - openai：云端兼容端点视觉模型；
    - mtu / device：上游翻译器由对方服务决定，前端保留自由输入，不渲染本地目录。
    """
    if provider == "openai":
        return [dict(item) for item in KNOWN_OPENAI_MODELS]
    if provider == "ollama":
        return [dict(item) for item in KNOWN_OLLAMA_MODELS]
    return []


def _ordered_models(preference: str) -> List[Dict[str, str]]:
    """按偏好档位返回目录顺序；未识别取值按 ``auto``。"""
    preference = str(preference or "auto").strip().lower()
    if preference in _TIER_PRIORITY:
        tier_order = _TIER_PRIORITY[preference]
        return [item for tier in tier_order for item in KNOWN_OLLAMA_MODELS
                if item.get("tier", "balanced") == tier]
    return list(KNOWN_OLLAMA_MODELS)


def recommendation(installed: Optional[set],
                   preference: str = "auto",
                   vram_free_mb: Optional[int] = None) -> Dict[str, object]:
    """结构化推荐：返回推荐模型、是否回退、理由与归一化后的偏好。

    与 :func:`recommend_ollama_model` 同一套排序 / 显存门槛规则；
    ``fallback=True`` 表示推荐是因显存不足、档位不匹配或没有已装模型而回退得到。
    """
    installed = installed or set()
    preference = str(preference or "auto").strip().lower()
    if preference not in _TIER_PRIORITY:
        preference = "auto"
    order = _ordered_models(preference)

    def present(item: Dict[str, object]) -> bool:
        return item["id"] in installed or item["id"] + ":latest" in installed

    def fits(item: Dict[str, object]) -> bool:
        if vram_free_mb is None:
            return True
        try:
            return int(vram_free_mb) >= int(item.get("vram_needed_mb", 0))
        except (TypeError, ValueError):
            return True

    for item in order:
        if present(item) and fits(item):
            return {"recommended": item["id"], "fallback": False,
                    "reason": "偏好与显存均满足", "preference": preference}
    for item in order:  # 质量档显存不足时回退到任意已装模型
        if present(item):
            return {"recommended": item["id"], "fallback": True,
                    "reason": "显存或档位不足，回退到已安装的轻量模型",
                    "preference": preference}
    return {"recommended": DEFAULT_OLLAMA_MODEL, "fallback": True,
            "reason": "未检测到已安装的本地模型，返回缺省推荐",
            "preference": preference}


def recommend_ollama_model(installed: Optional[set],
                           preference: str = "auto",
                           vram_free_mb: Optional[int] = None) -> str:
    """从已安装的本地模型里选第一个推荐模型；都没装则返回缺省推荐。

    ``preference``：
    - ``auto``（缺省）：按目录顺序（均衡 → 速度 → 质量）；
    - ``quality``：质量优先，先选 quality 档，再退回 balanced / speed；
    - ``speed``：速度优先，先选 speed 档，再退回 balanced / quality。
    未识别的取值按 ``auto`` 处理，保持旧调用兼容。

    ``vram_free_mb``：可选，当前空闲显存（MB）。传入后质量档模型在显存
    不足时跳过，先回退到更轻量的已装模型；若已装模型都不满足显存门槛，
    再退回到任意已装模型，保证不返回空。
    """
    return str(recommendation(installed, preference, vram_free_mb)["recommended"])


def _normalize_provider(value: str) -> str:
    provider = str(value or "").strip().lower()
    return provider if provider in ALL_PROVIDERS else "ollama"


def _normalize_strategy(value: str) -> str:
    strategy = str(value or "").strip().lower()
    return strategy if strategy in STRATEGIES else "auto"


def describe() -> Dict[str, object]:
    return {
        "strategies": list(STRATEGIES),
        "providers": list(ALL_PROVIDERS),
        "remote": list(REMOTE_PROVIDERS),
    }


def provider_chain(strategy: str, configured: str, *,
                   device_ready: Optional[bool] = None,
                   remote_ready: Optional[Dict[str, bool]] = None) -> List[str]:
    """按策略返回提供方尝试顺序（去重保序）。

    参数：
    - ``device_ready``：端侧是否可用；None 表示不预判，保留 ``device`` 由调用方兜底；
    - ``remote_ready``：各远程提供方是否可用的映射；None 表示不预判。
    """
    strategy = _normalize_strategy(strategy)
    configured = _normalize_provider(configured)
    primary = configured if configured in REMOTE_PROVIDERS else "ollama"
    others = [r for r in REMOTE_PREFERENCE if r != primary]
    remotes = [primary] + others

    if strategy == "device_first":
        chain = ["device"] + remotes
    elif strategy == "remote_first":
        chain = remotes + ["device"]
    elif strategy == "mtu_first":
        chain = ["mtu"] + [r for r in remotes if r != "mtu"] + ["device"]
    elif configured == "device":
        chain = ["device"] + remotes
    else:
        chain = remotes + ["device"]

    ready: List[str] = []
    for provider in chain:
        if provider == "device":
            if device_ready is False:
                continue
        elif remote_ready is not None and not remote_ready.get(provider, False):
            continue
        if provider not in ready:
            ready.append(provider)
    return ready or ["ollama"]


def prioritize_mtu(chain: List[str], mtu_ready: bool) -> List[str]:
    """把 ``mtu`` 提到链首；MTU 不可达时保持原顺序（由调用方做健康检查）。

    - ``mtu_ready`` 为 True 且链上含 ``mtu``：返回 ``["mtu", ...其余保序]``；
    - 否则原样返回副本，不改变既有回退顺序。

    纯函数，不访问网络，便于单测。
    """
    result = list(chain or [])
    if not mtu_ready or "mtu" not in result:
        return result
    result.remove("mtu")
    return ["mtu"] + result
