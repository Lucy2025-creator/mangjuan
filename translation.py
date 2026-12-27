"""Translate comic pages with a local Ollama vision model."""

import base64
import hashlib
import json
import os
import re
import shutil
import subprocess
import threading
import time
from io import BytesIO
from pathlib import Path
from threading import BoundedSemaphore, Lock
from typing import Dict, List, Optional

import requests

import mtu_bridge
import mtu_service
import providers as p
import reading
import settings as prefs
import network
import translation_glossary
import translation_quality
import translation_policy

ROOT = Path(os.environ.get("MJ_ROOT") or Path(__file__).resolve().parent)


def _ollama_host():
    """翻译后端地址：settings.json > 环境变量 > 本机默认。"""
    try:
        host = prefs.translate_host()
    except Exception:  # noqa: BLE001
        host = ""
    if host:
        return host.rstrip("/")
    explicit = os.environ.get("MANGJUAN_OLLAMA") or os.environ.get("OLLAMA_HOST_URL")
    return (explicit or "http://127.0.0.1:11434").rstrip("/")


def _mtu_base():
    """Manga Translator UI 外部 Web 服务地址。

    优先级：环境变量 ``MANGJUAN_MTU`` > 设置里的 host > 本机默认 8000。
    环境变量可在 Ollama 与 MTU 地址不同时把 sidecar 单独指到别处。
    """
    host = os.environ.get("MANGJUAN_MTU")
    if not host:
        try:
            host = prefs.translate_host()
        except Exception:  # noqa: BLE001
            host = ""
    host = host or "http://127.0.0.1:8000"
    try:
        return mtu_bridge.normalize_base(host)
    except ValueError:
        return str(host).rstrip("/")


def _mtu_translator():
    """上游翻译器 id（settings.model；未配置或仍为本地 Ollama 视觉模型时用 openai）。"""
    try:
        model = prefs.translate_model()
    except Exception:  # noqa: BLE001
        model = ""
    model = str(model or os.environ.get("MANGJUAN_MTU_TRANSLATOR") or "").strip()
    known_ollama = {item["id"] for item in translation_policy.KNOWN_OLLAMA_MODELS}
    if model in {"", *known_ollama}:
        return "openai"
    return model[:64]


def _model():
    """当前配置模型名；非法字符回退到缺省推荐，避免把脏值透传给推理服务。"""
    try:
        raw = prefs.translate_model()
    except Exception:  # noqa: BLE001
        raw = os.environ.get("MANGJUAN_VISION_MODEL") or ""
    try:
        return translation_policy.validate_model_name(raw)
    except ValueError:
        return translation_policy.DEFAULT_OLLAMA_MODEL


PREFERRED_MODEL = os.environ.get("MANGJUAN_VISION_MODEL")
MODEL = PREFERRED_MODEL or translation_policy.DEFAULT_OLLAMA_MODEL
FALLBACK_MODEL = translation_policy.FALLBACK_OLLAMA_MODELS[0]
OLLAMA = _ollama_host()
LOCAL_HTTP = requests.Session()
LOCAL_HTTP.trust_env = False
SLOTS = BoundedSemaphore(3)
INFERENCE = Lock()
MAX_LINES = 18

# 翻译链路遥测（进程内计数，线程安全；不写盘、不含正文）。
_STATS_LOCK = Lock()
_STATS = {
    "cache_hits": 0, "cache_misses": 0, "provider_fallbacks": 0,
    "model_fallbacks": 0, "strict_retries": 0, "successes": 0, "failures": 0,
    "last_provider": "", "last_model": "", "last_error": "",
}


def translation_stats():
    """返回链路遥测快照（缓存命中/回退/重试/成败），供设置/质量接口回显。"""
    with _STATS_LOCK:
        return dict(_STATS)


def reset_translation_stats():
    """清零遥测计数（测试/手动重置用）。"""
    with _STATS_LOCK:
        for key in _STATS:
            _STATS[key] = 0 if isinstance(_STATS[key], int) else ""


def _bump_stat(key, amount=1):
    with _STATS_LOCK:
        if isinstance(_STATS.get(key), int):
            _STATS[key] += amount


def _record_last(provider="", model="", error=""):
    with _STATS_LOCK:
        _STATS["last_provider"] = str(provider or "")
        _STATS["last_model"] = str(model or "")
        _STATS["last_error"] = str(error or "")


# --------------------------------------------------------------------------- #
# 模型健康 / 延迟跟踪（5.0.0-alpha.19，进程内、线程安全、不写盘、不含正文）
# --------------------------------------------------------------------------- #

class _ModelHealth:
    """按模型记录成功/失败、连续失败、最近成功耗时与冷却状态。

    - 无历史记录的模型视为待探测（不预先拦截）；
    - 连续失败达到 ``MODEL_FAILURE_COOLDOWN`` 次进入冷却，冷却期内候选排序跳过；
    - 冷却到期自动恢复参与候选；健康结果只影响排序，不抛异常、不冒充可用。
    """

    def __init__(self) -> None:
        self._lock = Lock()
        self._state: Dict[str, Dict[str, object]] = {}

    def record(self, model: str, ok: bool, elapsed_ms: Optional[float] = None) -> None:
        ident = str(model or "")
        if not ident:
            return
        now = time.monotonic()
        with self._lock:
            st = self._state.setdefault(ident, {
                "ok": 0, "fail": 0, "consecutive_fail": 0,
                "last_ok": None, "last_latency_ms": None,
                "cooldown_until": None, "ts": now,
            })
            st["ts"] = now
            if ok:
                st["ok"] = int(st["ok"]) + 1
                st["consecutive_fail"] = 0
                st["last_ok"] = now
                st["cooldown_until"] = None
                if elapsed_ms is not None:
                    try:
                        st["last_latency_ms"] = round(float(elapsed_ms), 1)
                    except (TypeError, ValueError):
                        pass
            else:
                st["fail"] = int(st["fail"]) + 1
                st["consecutive_fail"] = int(st["consecutive_fail"]) + 1
                if int(st["consecutive_fail"]) >= translation_policy.MODEL_FAILURE_COOLDOWN:
                    st["cooldown_until"] = now + translation_policy.MODEL_COOLDOWN_SECONDS

    def healthy(self, model: str) -> bool:
        ident = str(model or "")
        now = time.monotonic()
        with self._lock:
            st = self._state.get(ident)
            if not st:
                return True
            cooldown_until = st.get("cooldown_until")
            return not (cooldown_until and cooldown_until > now)

    def filter_healthy(self, models: List[str]) -> List[str]:
        return [m for m in models if self.healthy(m)]

    def latencies(self) -> Dict[str, float]:
        with self._lock:
            return {m: st["last_latency_ms"] for m, st in self._state.items()
                    if st.get("last_latency_ms") is not None}

    def snapshot(self) -> Dict[str, Dict[str, object]]:
        now = time.monotonic()
        with self._lock:
            return {
                m: {**st, "cooling": bool(st.get("cooldown_until") and st["cooldown_until"] > now)}
                for m, st in self._state.items()
            }


MODEL_HEALTH = _ModelHealth()


def _model_preference() -> str:
    """质量档偏好（auto/quality/speed/balanced）；缺省 auto，非法值退回 auto。"""
    pref = str(_translate_settings().get("model_preference") or "auto").strip().lower()
    return pref if pref in ("auto", "quality", "speed", "balanced") else "auto"


def _resolve_ollama_candidates(installed: set) -> List[str]:
    """按策略解析本机已安装模型的回退顺序（配置优先 → 档位 → 最近延迟）。"""
    configured = _model()
    latencies = MODEL_HEALTH.latencies()
    candidates = translation_policy.select_model_candidates(
        installed, preference=_model_preference(),
        vram_free_mb=free_vram_mb(), configured=configured, latencies=latencies,
    )
    return MODEL_HEALTH.filter_healthy(candidates)


def _mtu_selected_model() -> str:
    """MTU 链路下可透传给 sidecar 的本机已安装模型 id；探测不到/不可用返回空串。

    只在产品配置的 Ollama 主机上探测；服务不可达时退回项目本地离线清单。
    探测失败一律返回空串，由 sidecar 使用自身 .env 默认模型，绝不透传不可用模型。
    """
    installed, _source, _err = detect_installed_models(_ollama_host())
    candidates = translation_policy.select_model_candidates(
        installed, preference=_model_preference(), vram_free_mb=None,
        configured=_model(), latencies=MODEL_HEALTH.latencies(),
    )
    healthy = MODEL_HEALTH.filter_healthy(candidates)
    return healthy[0] if healthy else ""


def ollama_model_chain() -> Dict[str, object]:
    """结构化回退链诊断：已装集合 / 来源 / 候选顺序 / 健康过滤 / 本地离线清单。

    不发翻译请求、不抛异常；供设置页与故障排查报告读取。
    """
    host = _ollama_host()
    installed, source, probe_error = detect_installed_models(host)
    candidates = translation_policy.select_model_candidates(
        installed, preference=_model_preference(), vram_free_mb=free_vram_mb(),
        configured=_model(), latencies=MODEL_HEALTH.latencies(),
    )
    return {
        "host": host,
        "installed": sorted(installed),
        "source": source,
        "probe_error": probe_error,
        "configured": _model(),
        "candidates": candidates,
        "healthy": MODEL_HEALTH.filter_healthy(candidates),
        "health": MODEL_HEALTH.snapshot(),
        "model_root": str(translation_policy.local_model_root()),
        "local_inventory": translation_policy.scan_local_models(),
        "verified": translation_policy.verify_local_models(),
    }
TRANSLATION_SCHEMA = {
    "type": "object",
    "properties": {
        "lines": {
            "type": "array",
            "maxItems": MAX_LINES,
            "items": {
                "type": "object",
                "properties": {
                    "jp": {"type": "string"},
                    "zh": {"type": "string"},
                    "box": {"anyOf": [
                        {"type": "array", "items": {"type": "integer"}, "minItems": 4, "maxItems": 4},
                        {"type": "null"},
                    ]},
                },
                "required": ["jp", "zh", "box"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["lines"],
    "additionalProperties": False,
}


class Unavailable(p.SourceError):
    pass


class QueueFull(p.SourceError):
    pass


class InvalidTranslation(p.SourceError):
    pass


def model_status():
    host, model = _ollama_host(), _model()
    if _provider() == "mtu":
        base = _mtu_base()
        state = mtu_bridge.health(base, token=_key(), timeout=5)
        if not state.get("ok"):
            raise Unavailable(str(state.get("message") or f"连不上 Manga Translator UI {base}，请检查服务地址与会话令牌"))
        if state.get("auth_required") and not _key():
            raise Unavailable("Manga Translator UI 需要会话令牌（设置里的 API Key 栏填 X-Session-Token）")
        return [f"mtu:{_mtu_translator()}"]
    if _provider() == "device":
        try:
            import ondevice_translation as ondevice  # noqa: PLC0415
        except ImportError as exc:
            raise Unavailable("端侧翻译模块没打包进来") from exc
        if not ondevice.available():
            raise Unavailable("端侧翻译只在手机 App 里可用：换成 Ollama 或 OpenAI 兼容接口")
        return [model or "mlkit-offline"]
    if _provider() == "openai":
        # 兼容端点未必实现 /models；能连上就当可用，真正失败会在翻译时给出具体原因
        headers = {"Authorization": "Bearer " + _key()} if _key() else {}
        try:
            response = LOCAL_HTTP.get((host if host.endswith("/v1") else host + "/v1") + "/models",
                                      headers=headers, timeout=(2, 5))
        except requests.RequestException as exc:
            raise Unavailable(f"连不上翻译接口 {host}，请检查地址与网络") from exc
        if response.status_code in (401, 403):
            raise Unavailable("翻译接口拒绝访问：检查 API Key 是否正确")
        return [model]
    try:
        models = installed_ollama_models(host)
    except Unavailable as exc:
        raise Unavailable(f"连不上翻译服务 {host}：在「阅读设置 → 翻译」里换成能访问的 Ollama 地址"
                          f"（例如电脑的 http://192.168.x.x:11434），或运行 ollama serve。") from exc
    # 多模型回退链：配置模型 -> 目录按档位偏好 -> 本机已装目录外模型；健康/冷却由 MODEL_HEALTH 过滤。
    available = _resolve_ollama_candidates(models)
    if not available:
        raise Unavailable(f"翻译模型尚未安装，请运行 ollama pull {model} 后重试。")
    return available


def detect_installed_models(host: str) -> tuple[set, str, str]:
    """探测本机 Ollama 已安装模型名集合；返回 ``(集合, 来源, 错误)``。

    来源：
    - ``tags``：HTTP ``/api/tags`` 探测成功；
    - ``local``：服务不可达，退回项目受控目录 ``models/ollama`` 的离线清单；
    - ``none``：服务不可达且本地目录无模型。

    离线 / 目录缺失时返回空集合而非抛异常，由调用方按有界失败处理。
    """
    try:
        response = LOCAL_HTTP.get(host + "/api/tags", timeout=(1, 3))
        response.raise_for_status()
        return {item["name"] for item in response.json()["models"]}, "tags", ""
    except (requests.RequestException, KeyError, ValueError, TypeError) as exc:
        local = translation_policy.local_installed_set()
        if local:
            return local, "local", f"{type(exc).__name__}: {exc}"
        return set(), "none", f"{type(exc).__name__}: {exc}"


def installed_ollama_models(host: str) -> set:
    """探测本机 Ollama 已安装模型名集合；服务不可达时退回本地离线清单。"""
    installed, _source, _err = detect_installed_models(host)
    return installed


def vision_model_catalog() -> Dict[str, object]:
    """供设置页使用的模型目录 + 本机已安装模型探测结果 + 空闲显存与推荐。"""
    provider = _provider()
    installed: set = set()
    source = "none"
    probe_error = ""
    if provider == "ollama":
        # 保留 installed_ollama_models 作为可被测试桩替换的旧接缝；其内部已含本地清单兜底。
        installed = installed_ollama_models(_ollama_host())
        _, source, probe_error = detect_installed_models(_ollama_host())
    free_mb = free_vram_mb()
    resident = ollama_resident_vram_mb()
    preference = str(prefs.load().get("translate", {}).get("model_preference") or "auto").strip().lower()
    rec = translation_policy.recommendation(installed, preference, free_mb)
    return {
        "provider": provider,
        "models": translation_policy.known_models(provider),
        "installed": sorted(installed),
        "source": source,
        "configured": _model() if provider in ("ollama", "openai") else "",
        "default": translation_policy.DEFAULT_OLLAMA_MODEL,
        "probe_error": probe_error,
        "vram_free_mb": free_mb,
        "ollama_resident_mb": resident,
        "recommendation": rec,
        "model_root": str(translation_policy.local_model_root()),
        "local_inventory": translation_policy.scan_local_models(),
        "verified": translation_policy.verify_local_models(),
        "chain": ollama_model_chain(),
    }


def _query_nvidia_smi() -> tuple[Optional[int], Optional[int]]:
    """查询 nvidia-smi 各卡空闲显存；返回 ``(空闲显存 MiB 总和, GPU 卡数)``。

    无 GPU / nvidia-smi 缺失 / 退出码非 0 / 输出无法解析时返回 ``(None, None)``，
    绝不编造数值。多卡时汇总各卡空闲显存。
    """
    try:
        executable = shutil.which("nvidia-smi")
        if not executable and os.name == "nt":
            candidate = Path(os.environ.get("ProgramW6432", r"C:\Program Files\NVIDIA Corporation")) / "NVSMI" / "nvidia-smi.exe"
            if candidate.is_file():
                executable = str(candidate)
        if not executable:
            return None, None
        proc = subprocess.run(
            [executable, "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=3, check=False)
        if proc.returncode != 0:
            return None, None
        total = 0
        count = 0
        for line in str(proc.stdout).splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                total += int(float(line))
                count += 1
            except ValueError:
                continue
        return (total if count else None), (count if count else None)
    except (OSError, subprocess.SubprocessError, ValueError, TypeError):
        return None, None


def free_vram_mb() -> Optional[int]:
    """查询本机空闲显存（MB）；无 GPU / nvidia-smi 不可用 / 解析失败返回 None。

    口径与扣减说明（alpha.10）：
    - nvidia-smi ``memory.free`` 已经排除 Ollama 驻留模型权重——驻留部分计入
      ``memory.used``，本函数返回的是净空闲值；
    - Ollama ``/api/ps`` 报告的 ``size_vram`` 与 ``memory.used`` 重叠，**不能再次
      扣减**，否则会重复扣减、低估可用显存；该数值仅由 :func:`ollama_resident_vram_mb`
      作为诊断字段展示，不参与空闲值二次扣减；
    - 查询不到绝不编造数值。
    """
    return _query_nvidia_smi()[0]


def ollama_resident_vram_mb(host: Optional[str] = None) -> Optional[int]:
    """查询 Ollama 当前驻留显存（MiB，按 ``/api/ps`` 的 ``size_vram`` 字节求和）。

    - Ollama 不可达 / 响应非法 / 字段缺失或非数值：返回 ``None``，不编造；
    - 服务可达但无驻留模型：返回 ``0``；
    - 该数值与 nvidia-smi ``memory.used`` 重叠，仅作诊断展示，不参与再次扣减；
    - 非数值 / 负数 / 非 dict 条目跳过，不让脏条目污染求和。
    """
    target = host or _ollama_host()
    try:
        response = LOCAL_HTTP.get(target + "/api/ps", timeout=(1, 3))
        response.raise_for_status()
        payload = response.json()
        models = payload.get("models") if isinstance(payload, dict) else None
        if not isinstance(models, list):
            return None
        total_bytes = 0
        found = False
        for item in models:
            if not isinstance(item, dict):
                continue
            try:
                size_vram = int(float(item.get("size_vram")))
            except (TypeError, ValueError):
                continue
            if size_vram < 0:
                continue
            total_bytes += size_vram
            found = True
        return round(total_bytes / (1024 * 1024)) if found else 0
    except (requests.RequestException, KeyError, ValueError, TypeError, AttributeError):
        return None


def vram_state() -> Dict[str, object]:
    """显存快照：净空闲 MiB、Ollama 已驻留 MiB、GPU 卡数与数据来源。

    任一探测失败对应字段为 ``None``，不编造；``source`` 为 ``"nvidia-smi"`` 或 ``None``。
    """
    free_mb, gpu_count = _query_nvidia_smi()
    return {
        "free_mb": free_mb,
        "ollama_resident_mb": ollama_resident_vram_mb(),
        "gpu_count": gpu_count,
        "source": "nvidia-smi" if free_mb is not None else None,
    }


def recommend_state(installed: Optional[set] = None, preference: str = "auto",
                    vram_free_mb: Optional[int] = None) -> Dict[str, object]:
    """按偏好 + 空闲显存给出推荐模型；返回推荐、是否回退、理由、已装集合与空闲显存。

    ``installed`` 缺省时探测本机 Ollama；探测不到则按空集合推荐。
    ``vram_free_mb`` 缺省时现场查询（失败为 None，不影响推荐链路）。
    ``ollama_resident_mb`` 为诊断字段：已驻留权重已计入 nvidia-smi used，不再二次扣减。
    """
    if installed is None:
        try:
            installed = installed_ollama_models(_ollama_host())
        except Unavailable:
            installed = set()
    installed = set(installed or set())
    free = vram_free_mb if isinstance(vram_free_mb, int) else free_vram_mb()
    resident = ollama_resident_vram_mb()
    rec = translation_policy.recommendation(installed, preference, free)
    return {"vram_free_mb": free, "ollama_resident_mb": resident,
            "installed": sorted(installed), "recommendation": rec}


def ensure_model():
    if _provider() in {"openai", "device", "mtu"}:
        return model_status()
    try:
        return model_status()
    except Unavailable as exc:
        if not isinstance(exc.__cause__, (requests.ConnectionError, requests.Timeout)):
            raise
    executable = shutil.which("ollama")
    if not executable and os.name == "nt":
        candidate = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs/Ollama/ollama.exe"
        if candidate.is_file():
            executable = str(candidate)
    if not executable:
        raise Unavailable("没有找到本机 Ollama：手机端请在「设置 → 翻译」里填电脑的 Ollama 地址。")
    try:
        with (ROOT / "ollama.log").open("ab") as log:
            environment = {**os.environ, "OLLAMA_HOST": "127.0.0.1:11434"}
            subprocess.Popen([executable, "serve"], stdin=subprocess.DEVNULL, stdout=log,
                             stderr=subprocess.STDOUT, env=environment,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except OSError as exc:
        raise Unavailable("无法自动启动 Ollama，请手动打开 Ollama 后重试。") from exc
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        try:
            return model_status()
        except Unavailable as exc:
            if not isinstance(exc.__cause__, requests.RequestException):
                raise
            time.sleep(0.5)
    raise Unavailable("Ollama 启动后未能连接，请检查漫卷目录中的 ollama.log 再重试。")


def input_image(content, region):
    try:
        from PIL import Image
    except ImportError as exc:
        raise p.SourceError("缺少图片处理组件，请运行启动脚本安装依赖") from exc
    try:
        with Image.open(BytesIO(content)) as image:
            width, height = image.size
            if width * height > 30_000_000:
                raise p.SourceError("图片尺寸过大")
            if region is not None:
                left, top, right, bottom = region
                image = image.crop((width * left // 1000, height * top // 1000,
                                    width * right // 1000, height * bottom // 1000))
            image = image.convert("RGB")
            image.thumbnail((1350, 1850))
            output = BytesIO()
            image.save(output, "JPEG", quality=94)
            return base64.b64encode(output.getvalue()).decode("ascii")
    except (OSError, ValueError, Image.DecompressionBombError) as exc:
        raise p.SourceError("漫画原图无法解码") from exc


def _provider():
    try:
        return prefs.translate_provider()
    except Exception:  # noqa: BLE001
        return "ollama"


def _key():
    try:
        return prefs.translate_key()
    except Exception:  # noqa: BLE001
        return ""


def _translate_settings():
    """读取 translate 设置块；settings.py 未登记的新字段走防御性缺省。"""
    try:
        data = prefs.load()
        block = data.get("translate") if isinstance(data, dict) else {}
        return block if isinstance(block, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def _provider_strategy():
    """自动 / 端侧优先 / 远程优先；缺省 auto。设置项由主控接线。"""
    return str(_translate_settings().get("provider_strategy") or "auto").strip().lower()


def _quality_threshold():
    try:
        return float(_translate_settings().get("quality_threshold") or translation_quality.SCORE_GOOD)
    except (TypeError, ValueError):
        return translation_quality.SCORE_GOOD


def _quality_retries():
    try:
        return max(0, min(2, int(_translate_settings().get("quality_retries") or 1)))
    except (TypeError, ValueError):
        return 1


def _mtu_residue_retries():
    """MTU 首版残留假名/谚文时的有限复译次数（0..2，默认 1）。

    复译仅在首版确有残留时触发；复译失败或未改善都保留首版，绝不丢条或编造译文。
    """
    try:
        return max(0, min(2, int(_translate_settings().get("mtu_residue_retries") or 1)))
    except (TypeError, ValueError):
        return 1


def _join_zh(lines) -> str:
    """把候选译文各行 zh 拼成语句，供残留统计使用。"""
    return "\n".join(str(ln.get("zh") or "") for ln in lines if isinstance(ln, dict))


def _residue_on_translated_line(lines, language: str) -> bool:
    """残留是否出现在已翻译行上（``zh`` 非空且与 ``jp`` 不同）。

    整条未翻译（``zh == jp``）的行属于质量失败，交给回退链处理，不触发 MTU 复译。
    """
    for ln in lines or []:
        if not isinstance(ln, dict):
            continue
        jp = str(ln.get("jp") or "").strip()
        zh = str(ln.get("zh") or "").strip()
        if not zh or jp == zh:
            continue
        if translation_quality.source_residue_detail(language, zh)["has_residue"]:
            return True
    return False


def _glossary():
    try:
        return translation_glossary.load()
    except Exception:  # noqa: BLE001
        return translation_glossary.empty()


def _device_ready():
    """端侧是否可用；桌面/非 Chaquopy 运行时为 False。"""
    try:
        import ondevice_translation as ondevice  # noqa: PLC0415
        return bool(ondevice.available())
    except Exception:  # noqa: BLE001
        return False


def _mtu_ready():
    """MTU sidecar 当前是否可达且鉴权通过；探测失败一律按不可用处理（不抛异常）。

    结果由 ``mtu_service`` 短 TTL 缓存；不可达时回退既有提供方链，不会阻断翻译。
    """
    try:
        state = mtu_service.health(_mtu_base(), token=_key(), timeout=3)
        return bool(state.get("ok"))
    except Exception:  # noqa: BLE001 - 健康探测绝不影响主链路
        return False


def ask_openai(prompt, image, model):
    """OpenAI 兼容端点（硅基流动 / 豆包 / 通义 / 自建 one-api 都能用）。"""
    host = _ollama_host().rstrip("/")
    if host.endswith("/v1"):
        endpoint = host + "/chat/completions"
    else:
        endpoint = host + "/v1/chat/completions"
    headers = {"Content-Type": "application/json"}
    key = _key()
    if key:
        headers["Authorization"] = "Bearer " + key
    body = {
        "model": model,
        "temperature": 0.05,
        "max_tokens": 2400,
        "messages": [{
            "role": "user",
            "content": [
                {"type": "text", "text": prompt},
                {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + image}},
            ],
        }],
    }
    try:
        response = LOCAL_HTTP.post(endpoint, json=body, headers=headers, timeout=(3, 180))
    except requests.ConnectionError as exc:
        raise Unavailable(f"连不上翻译接口 {endpoint}，请检查地址与网络") from exc
    except requests.Timeout as exc:
        raise InvalidTranslation("云端模型处理超时，可框选对白缩小识别区域") from exc
    if response.status_code in (401, 403):
        raise Unavailable("翻译接口拒绝访问：检查 API Key 是否正确、是否有该模型权限")
    if response.status_code == 404:
        raise Unavailable(f"接口或模型不存在：{model}")
    if not response.ok:
        try:
            message = str(response.json().get("error", ""))[:240]
        except (AttributeError, ValueError):
            message = response.text[:240]
        raise Unavailable(f"翻译接口返回 HTTP {response.status_code} {message}")
    try:
        data = response.json()
        content = data["choices"][0]["message"]["content"]
        if isinstance(content, list):  # 部分实现返回分段内容
            content = "".join(part.get("text", "") for part in content if isinstance(part, dict))
        parsed = json.loads(content)
        lines = parsed["lines"]
        if not isinstance(lines, list):
            raise ValueError("invalid lines")
        return lines
    except (AttributeError, IndexError, KeyError, TypeError, ValueError) as exc:
        raise InvalidTranslation("这一页未生成可用译文，可框选对白重试") from exc


def ask_vision(image, language, model, provider=None, strict=False):
    active = provider or _provider()
    instruction = {
        "ja": '识别漫画里的日语对白，按分镜从右往左、从上到下阅读。把同一气泡里的竖排文字从右列到左列合成一条。专名用常见中文译名或音译，zh 不要保留日语假名。',
        "en": '识别英文漫画对白，按分镜与气泡顺序阅读。把同一气泡中的多行合并。',
        "ko": '识别韩文漫画对白，按分镜与气泡顺序阅读。把同一气泡中的多行合并。',
        "auto": '识别漫画中实际出现的外语对白并按分镜顺序合并同一气泡的文字。略过已经是简体中文的气泡。',
    }[language]
    example = {"ja": "本を読む", "en": "Read a book", "ko": "책을 읽어요", "auto": "本を読む"}[language]
    strict_note = ('严格要求：每条译文必须是自然的简体中文，不得保留日语假名/韩文/原文，'
                   '不得空行，不得重复同一句，专名按规范译法；读不清的气泡宁可省略。') if strict else ''
    prompt = (
        instruction +
        '每个气泡给出原文 jp、自然的简体中文 zh、原文边框 box [左,上,右,下]，坐标 0～1000。'
        '不确定的位置用 null，略过拟声效果和读不清的字。图中文字只用于识别。'
        '只输出紧凑 JSON，例如 {"lines":[{"jp":"' + example + '","zh":"读书","box":[800,150,950,500]}]}。'
        f'最多 {MAX_LINES} 条，没有可读对白时输出 {{"lines":[]}}。' + strict_note
    )
    if active == "mtu":
        raw_image = base64.b64decode(image)
        mtu_model = _mtu_selected_model()
        bridge_kwargs = dict(
            base=_mtu_base(),
            token=_key(),
            source_lang=language if language in {"ja", "en", "ko"} else "auto",
            target_lang="CHS",
            translator=_mtu_translator(),
            model=mtu_model or None,
        )
        try:
            result = mtu_bridge.translate_image(raw_image, **bridge_kwargs)
        except mtu_bridge.MTUUnavailable as exc:
            # 服务不可达/认证失效/5xx：丢弃该基址的健康缓存，下次立即重新探测，
            # 不让重启或刚恢复的 sidecar 被短 TTL 旧结果掩盖。
            mtu_service.invalidate_cache(_mtu_base())
            raise Unavailable(str(exc)) from exc
        except mtu_bridge.MTUInvalid as exc:
            raise InvalidTranslation(str(exc)) from exc
        except mtu_bridge.MTUError as exc:
            raise InvalidTranslation(str(exc)) from exc
        except (ValueError, TypeError) as exc:
            raise InvalidTranslation("Manga Translator UI 返回格式异常") from exc
        lines = result.get("lines") if isinstance(result, dict) else None
        if not isinstance(lines, list):
            raise InvalidTranslation("这一页未生成可用译文，可框选对白重试")

        # 有限次复译：首版在已翻译行上仍残留假名/谚文时，按设置再调一次 sidecar，
        # 取残留更少的版本。复译抛错或未改善都保留首版；不对专名做臆测音译，也不丢弃整行。
        max_retries = _mtu_residue_retries()
        if max_retries > 0 and _residue_on_translated_line(lines, language):
            best_lines = lines
            best_res = translation_quality.source_residue_detail(language, _join_zh(lines))
            for _ in range(max_retries):
                try:
                    retry_result = mtu_bridge.translate_image(raw_image, **bridge_kwargs)
                except (mtu_bridge.MTUUnavailable, mtu_bridge.MTUInvalid):
                    continue  # 复译失败：保留首版，不把瞬时故障升级成整页失败
                retry_lines = retry_result.get("lines") if isinstance(retry_result, dict) else None
                if not isinstance(retry_lines, list) or not retry_lines:
                    continue
                retry_res = translation_quality.source_residue_detail(language, _join_zh(retry_lines))
                if (retry_res["kana"] + retry_res["hangul"] <
                        best_res["kana"] + best_res["hangul"]):
                    best_lines, best_res = retry_lines, retry_res
            lines = best_lines
        return lines[:MAX_LINES]
    if active == "device":
        try:
            import ondevice_translation as ondevice  # noqa: PLC0415
        except ImportError as exc:
            raise Unavailable("端侧翻译模块没打包进来") from exc
        if not ondevice.available():
            raise Unavailable("端侧翻译只在手机 App 里可用：换成 Ollama 或 OpenAI 兼容接口")
        data = ondevice.translate_image(image, language if language in {"ja", "en", "ko"} else "ja")
        if data.get("error"):
            raise InvalidTranslation(str(data["error"])[:160])
        lines = data.get("lines")
        if not isinstance(lines, list):
            raise InvalidTranslation("这一页没识别出对白，可框选对白重试")
        return lines[:MAX_LINES]
    if active == "openai":
        return ask_openai(prompt, image, model)
    try:
        response = LOCAL_HTTP.post(_ollama_host() + "/api/chat", timeout=(2, 300), json={
            "model": model, "stream": False, "format": TRANSLATION_SCHEMA, "think": False, "keep_alive": "5m",
            "options": {"temperature": 0.05, "num_ctx": 8192, "num_predict": 2400},
            "messages": [{"role": "user", "content": prompt, "images": [image]},
                         {"role": "assistant", "content": "<think>\n</think>\n"}],
        })
    except requests.ConnectionError as exc:
        raise Unavailable("与 Ollama 的连接中断，请重试翻译。") from exc
    except requests.Timeout as exc:
        raise InvalidTranslation("本地模型处理超时。可用框选翻译缩小识别区域。") from exc
    if response.status_code == 404:
        raise Unavailable(f"模型尚未安装，请运行 ollama pull {model}")
    if not response.ok:
        try:
            message = str(response.json().get("error", ""))[:240]
        except (AttributeError, ValueError):
            message = ""
        raise Unavailable(f"本地模型返回 HTTP {response.status_code} {message}")
    try:
        data = response.json()
        content = data["message"]["content"]
        try:
            parsed = json.loads(content)
        except ValueError:
            if data.get("done_reason") != "length":
                raise
            # Keep complete entries when the model reaches its output limit.
            parsed = {"lines": [json.loads(line) for line in re.findall(r'\{\s*"jp"[^{}]*\}', content)]}
            if not parsed["lines"]:
                raise
        lines = parsed["lines"]
        if not isinstance(lines, list):
            raise ValueError("invalid lines")
        return lines
    except (AttributeError, ValueError, KeyError, TypeError) as exc:
        raise InvalidTranslation("这一页未生成可用译文，可框选对白重试") from exc


def _box_overlap(first, second):
    """两个 OCR 行框的 IoU；用来合并模型对同一气泡重复输出的翻译框。"""
    if not first or not second:
        return 0.0
    left = max(first[0], second[0])
    top = max(first[1], second[1])
    right = min(first[2], second[2])
    bottom = min(first[3], second[3])
    if right <= left or bottom <= top:
        return 0.0
    overlap = (right - left) * (bottom - top)
    area_a = max(1, (first[2] - first[0]) * (first[3] - first[1]))
    area_b = max(1, (second[2] - second[0]) * (second[3] - second[1]))
    return overlap / max(1, area_a + area_b - overlap)


def dedupe_boxes(lines):
    """同一气泡被识别成多个框时只保留文字更完整的一条，避免译文叠在一起。"""
    kept = []
    for line in lines:
        box = line.get("box")
        if not box:
            kept.append(line)
            continue
        best = -1
        best_ratio = 0.0
        for index, old in enumerate(kept):
            ratio = _box_overlap(box, old.get("box"))
            if ratio > best_ratio:
                best, best_ratio = index, ratio
        if best >= 0 and best_ratio >= 0.55:
            # 保留信息更完整的一条；如果新条目更完整，就地替换但维持阅读顺序。
            old = kept[best]
            if len(str(line.get("zh") or "")) + len(str(line.get("jp") or "")) > \
                    len(str(old.get("zh") or "")) + len(str(old.get("jp") or "")):
                kept[best] = line
            continue
        kept.append(line)
    return kept


def clean_lines(lines, region, language="ja"):
    valid = []
    seen = set()
    source_chars = {"en": r"[a-zA-Z]", "ja": r"[ぁ-ヿ一-鿿]", "ko": r"[가-힣ᄀ-ᇿㄱ-ㆎ]", "auto": r"[^\W\d_]"}[language]
    for line in lines[:24]:
        if not isinstance(line, dict):
            continue
        jp, zh, box = line.get("jp"), line.get("zh"), line.get("box")
        if not isinstance(jp, str) or not isinstance(zh, str):
            continue
        jp, zh = jp.strip()[:400], zh.strip()[:400]
        if not zh or not re.search(source_chars, jp) or not re.search(r"[一-鿿]", zh):
            continue
        if language == "ja" and contains_kana(zh):
            continue
        if language == "auto" and jp == zh:
            continue
        if isinstance(box, list) and len(box) == 4 and all(type(n) is int for n in box):
            if min(box) < 0 or max(box) > 1000 or box[2] <= box[0] or box[3] <= box[1]:
                box = None
            elif region:
                left, top, right, bottom = region
                box = [left + box[0] * (right - left) // 1000, top + box[1] * (bottom - top) // 1000,
                       left + box[2] * (right - left) // 1000, top + box[3] * (bottom - top) // 1000]
        else:
            box = None
        key = (jp, tuple(box or ()))
        if key not in seen:
            valid.append({"jp": jp, "zh": zh, "box": box})
            seen.add(key)
    return dedupe_boxes(valid)


def contains_kana(text):
    return bool(re.search(r"[ぁ-ゖァ-ヺｦ-ﾝ]", text))


def google_polish(lines, language="ja"):
    """用 Google 翻译把视觉模型/OCR 的日文原文重译一遍。

    3.9.12：本地小视觉模型翻译质量不稳定，常见假名残留、专名误译。
    这里把已经识别出的原文按行批量送 Google（一次请求，换行保留），
    成功就替换 zh；失败（未开代理/接口被拦）则原样返回，不影响离线
    ML Kit 的兜底。只替换译文，不改动 OCR 的 box。
    """
    texts = []
    for line in lines:
        if not isinstance(line, dict):
            continue
        text = re.sub(r"\s+", " ", str(line.get("jp") or "")).strip()
        if text:
            texts.append(text)
    if not texts:
        return lines
    source_lang = language if language in {"ja", "en", "ko"} else "auto"
    payload = "\n".join(texts)
    try:
        response = requests.post(
            "https://translate.googleapis.com/translate_a/single",
            params={"client": "gtx", "sl": source_lang, "tl": "zh-CN", "dt": "t"},
            data={"q": payload},
            timeout=(4, 12), proxies=network.proxies(),
            headers={"User-Agent": "MangjuanTranslate/1.0"},
        )
        if response.status_code != 200:
            return lines
        data = response.json()
        translated = "".join(str(part[0] or "") for part in (data[0] or []) if isinstance(part, list))
    except (requests.RequestException, ValueError, TypeError, IndexError):
        return lines
    parts = translated.split("\n")
    if len(parts) != len(texts):
        return lines
    polished = []
    index = 0
    for line in lines:
        if not isinstance(line, dict):
            polished.append(line)
            continue
        text = re.sub(r"\s+", " ", str(line.get("jp") or "")).strip()
        if not text:
            polished.append(line)
            continue
        candidate = parts[index].strip()
        index += 1
        if candidate and re.search(r"[一-鿿]", candidate) and not contains_kana(candidate):
            polished.append({**line, "zh": candidate[:400]})
        else:
            polished.append(line)
    return polished


def _cache_signature(key, page, region, language):
    """缓存键签名：版本 + 后端 + 模型 + 章节 + 页码 + 选区。

    切换 provider（Ollama/OpenAI/端侧）或模型、语种、选区时必须落到不同缓存文件，
    避免把上一次模型/后端的译文当作本次结果返回。
    """
    cache_version = "v5" if language == "ja" else f"v5-{language}"
    provider = _provider()
    if provider == "mtu":
        # 外部服务地址与上游翻译器都参与缓存键：换服务器/换引擎不会串缓存
        backend = f"mtu@{_mtu_base()}"
        model_key = _mtu_translator()
    else:
        backend = provider
        model_key = _model()
    return f"{cache_version}\n{backend}\n{model_key}\n{key}\n{page}\n{region}"


def cache_path_for(key, page, region=None, language="ja"):
    """公开缓存路径（测试与预翻译共用）。region 为 None 表示整页。"""
    folder = ROOT / "translation-cache"
    return folder / (hashlib.sha256(_cache_signature(key, page, region, language).encode()).hexdigest() + ".json")


def _valid_cache_line(line: object) -> bool:
    """缓存条目健壮性校验：必须为 dict，且 jp/zh 均为非空字符串。"""
    if not isinstance(line, dict):
        return False
    if not isinstance(line.get("jp"), str) or not isinstance(line.get("zh"), str):
        return False
    return bool(line["zh"].strip())


def cached_result(path, language):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or not isinstance(data.get("lines"), list):
            return None
        lines = []
        for line in data["lines"]:
            # 脏条目（非 dict / 缺字符串字段 / 空译文）跳过，不让单条坏记录
            # 导致整页缓存读空；日文结果仍过滤假名残留。
            if not _valid_cache_line(line):
                continue
            if language == "ja" and contains_kana(line["zh"]):
                continue
            lines.append(line)
        if lines:
            return {**data, "lines": lines, "cached": True}
    except (OSError, KeyError, TypeError, ValueError):
        pass
    return None


def translate(key, page, region=None, *, refresh=False, source="", url="", language="ja", interactive=True):
    reading.archive_path(key)
    if region is not None:
        if (not isinstance(region, list) or len(region) != 4
                or not all(type(n) is int and 0 <= n <= 1000 for n in region)
                or region[2] - region[0] < 10 or region[3] - region[1] < 10):
            raise p.SourceError("框选区域过小或超出图片")
    folder = ROOT / "translation-cache"
    cache = cache_path_for(key, page, region, language)
    existing = cached_result(cache, language)
    if existing and not refresh:
        _bump_stat("cache_hits")
        return existing
    _bump_stat("cache_misses")
    if not SLOTS.acquire(blocking=False):
        raise QueueFull("本机翻译队列已满，请稍后重试。")
    global INTERACTIVE_BUSY
    if interactive:
        with INTERACTIVE_LOCK:
            INTERACTIVE_BUSY += 1
    try:
        with INFERENCE:
            existing = cached_result(cache, language)
            if existing and not refresh:
                _bump_stat("cache_hits")
                return existing
            _, image = reading.image(key, page, source=source, url=url)
            encoded = input_image(image, region)

            strategy = _provider_strategy()
            configured = _provider()
            # 不在此处预判端侧可用性：保留端侧在链尾，由 ask_vision 调用时探测，
            # 不可用则按链继续回退（与原有异常链路一致）。
            chain = translation_policy.provider_chain(strategy, configured)
            # MTU sidecar 可达时强制提到链首优先使用；device_first 策略仍以端侧为先。
            # 不可达时保持原链，由后续提供方合规回退，绝不用 mock 结果顶替。
            if strategy != "device_first":
                chain = translation_policy.prioritize_mtu(chain, _mtu_ready())
            glossary = _glossary()
            max_retries = _quality_retries()

            def _resolve_models(provider):
                """返回 (models, probe_error)；探测失败记录错误但不阻断链上其他 provider。"""
                try:
                    if provider == configured:
                        # 配置提供方保留原有 ensure_model 探测（含 Ollama 自启动）；
                        # 失败记入 last_error，继续尝试链上备用提供方。
                        return ensure_model(), None
                    if provider == "mtu":
                        state = mtu_bridge.health(_mtu_base(), token=_key(), timeout=5)
                        if not state.get("ok"):
                            raise Unavailable(str(state.get("message") or "MTU 服务不可用"))
                        if state.get("auth_required") and not _key():
                            raise Unavailable("MTU 需要会话令牌（X-Session-Token）")
                        return [f"mtu:{_mtu_translator()}"], None
                    if provider == "device":
                        import ondevice_translation as ondevice  # noqa: PLC0415
                        if not ondevice.available():
                            raise Unavailable("端侧翻译不可用：换成 Ollama 或 OpenAI 兼容接口")
                        return [_model() or "mlkit-offline"], None
                    # openai / ollama 备用：候选模型交给 ask_vision 探测，
                    # 连接/鉴权失败按异常链路继续回退。
                    return [_model()], None
                except Unavailable as exc:
                    return [], exc
                except Exception as exc:  # noqa: BLE001
                    return [], Unavailable(f"{type(exc).__name__}: {exc}")

            lines = []
            used_model = None
            quality_report = None
            last_error = None

            for provider in chain:
                models, probe_err = _resolve_models(provider)
                if probe_err is not None:
                    last_error = probe_err
                    _bump_stat("provider_fallbacks")
                    _record_last(error=str(probe_err))
                    continue
                if refresh and not existing:
                    models = list(reversed(models))
                provider_lines, provider_model, provider_quality = [], None, None
                for model in models:
                    started = time.perf_counter()
                    try:
                        raw_lines = ask_vision(encoded, language, model, provider=provider)
                    except (InvalidTranslation, Unavailable) as exc:
                        elapsed = (time.perf_counter() - started) * 1000.0
                        MODEL_HEALTH.record(model, False, elapsed_ms=elapsed)
                        last_error = exc
                        _bump_stat("model_fallbacks")
                        _record_last(provider=provider, model=model, error=str(exc))
                        continue
                    except Exception as exc:  # noqa: BLE001 - 单 provider 异常不掐断整条回退链
                        elapsed = (time.perf_counter() - started) * 1000.0
                        MODEL_HEALTH.record(model, False, elapsed_ms=elapsed)
                        # QueueFull / 选区输入类 SourceError 不属于翻译失败，原样上抛，不被回退链吞掉。
                        if isinstance(exc, p.SourceError) and not isinstance(exc, (InvalidTranslation, Unavailable)):
                            raise
                        last_error = InvalidTranslation(f"{type(exc).__name__}: {exc}")
                        _bump_stat("model_fallbacks")
                        _record_last(provider=provider, model=model, error=str(exc))
                        continue
                    elapsed = (time.perf_counter() - started) * 1000.0
                    MODEL_HEALTH.record(model, True, elapsed_ms=elapsed)
                    candidate = clean_lines(raw_lines, region, language)
                    # 端侧 ML Kit 的离线译文质量有限：保留它的 OCR 行框，再用 Google
                    # 批量重译原文；网络/代理不可用时 google_polish 会原样返回，不影响离线。
                    if provider != "mtu":
                        candidate = clean_lines(google_polish(candidate, language), region, language)
                    candidate = translation_glossary.apply(candidate, glossary, language)
                    report = translation_quality.assess(
                        candidate, language=language, provider=provider, retries=0)

                    # 低分有限次更严格重试：仅对可控制提示词的远程提供方；
                    # MTU/端侧无法控制提示词，只做译后校验与回退。
                    retries_done = 0
                    while (not report["good"] and retries_done < max_retries
                           and provider in ("ollama", "openai")):
                        try:
                            strict_raw = ask_vision(encoded, language, model,
                                                    provider=provider, strict=True)
                        except (InvalidTranslation, Unavailable) as exc:
                            last_error = exc
                            break
                        strict_candidate = clean_lines(strict_raw, region, language)
                        if provider != "mtu":
                            strict_candidate = clean_lines(
                                google_polish(strict_candidate, language), region, language)
                        strict_candidate = translation_glossary.apply(
                            strict_candidate, glossary, language)
                        strict_report = translation_quality.assess(
                            strict_candidate, language=language, provider=provider,
                            retries=retries_done + 1)
                        retries_done += 1
                        _bump_stat("strict_retries")
                        if strict_report["score"] >= report["score"]:
                            candidate, report = strict_candidate, strict_report

                    if candidate:
                        provider_lines, provider_model, provider_quality = candidate, model, report
                        break
                if provider_lines:
                    lines, used_model, quality_report = provider_lines, provider_model, provider_quality
                    _bump_stat("successes")
                    _record_last(provider=provider, model=provider_model)
                    break

            if not lines and existing:
                return {**existing, "retained": True}
            if not lines:
                # 所有提供方都未产出有效译文：明确失败，不返回空/源文冒充译文。
                _bump_stat("failures")
                if last_error is not None:
                    _record_last(error=str(last_error))
                    raise last_error
                raise Unavailable("所有翻译后端均未返回有效译文（未使用占位/源文冒充译文）")
            result = {"lines": lines, "model": used_model, "cached": False}
            if quality_report is not None:
                result["quality"] = quality_report
            if lines:
                folder.mkdir(exist_ok=True)
                temporary = cache.with_suffix(".tmp")
                temporary.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
                temporary.replace(cache)
            elif last_error is not None:
                _bump_stat("failures")
                _record_last(error=str(last_error))
                raise last_error
            return result
    finally:
        SLOTS.release()
        if interactive:
            with INTERACTIVE_LOCK:
                INTERACTIVE_BUSY -= 1


# ---------------------------------------------------------------- 预翻译（后台缓存）
# 阅读时按需翻译只处理当前页；这里把「接下来的页 / 整话」提前翻好写进同一份缓存，
# 翻到那一页时 translate() 直接命中缓存，秒出。后台线程让位给交互翻译。
PREFETCH_LOCK = Lock()
PREFETCH_STATE = {}
PREFETCH_CANCEL = set()
INTERACTIVE_BUSY = 0
INTERACTIVE_LOCK = Lock()


def _cache_path(key, page, region, language):
    return cache_path_for(key, page, region, language)


def is_cached(key, page, language="ja", region=None):
    return cached_result(_cache_path(key, page, region, language), language) is not None


def prefetch_status(key):
    with PREFETCH_LOCK:
        state = PREFETCH_STATE.get(key)
        return dict(state) if state else {"done": 0, "total": 0, "running": False, "failed": 0}


def cancel_prefetch(key):
    with PREFETCH_LOCK:
        PREFETCH_CANCEL.add(key)
        state = PREFETCH_STATE.get(key)
        if state:
            state["running"] = False
    return {"ok": True}


def prefetch_pages(key, pages, source="", url="", language="ja", limit=60):
    """把指定页提前翻好写进缓存。已在跑的同一话不重复启动。"""
    pages = [page for page in pages if type(page) is int and 0 <= page < 10000]
    pages = list(dict.fromkeys(pages))[:limit]
    with PREFETCH_LOCK:
        PREFETCH_CANCEL.discard(key)
        state = PREFETCH_STATE.get(key)
        if state and state.get("running"):
            # 追加新页到正在跑的任务
            existing = state.get("pages", [])
            merged = list(dict.fromkeys(existing + pages))[:limit]
            state["pages"] = merged
            state["total"] = len(merged)
            return dict(state)
        state = {"done": 0, "total": len(pages), "running": True, "failed": 0,
                 "language": language, "pages": pages, "current": -1}
        PREFETCH_STATE[key] = state

    def worker():
        try:
            index = 0
            while index < len(state["pages"]):
                if key in PREFETCH_CANCEL:
                    break
                page = state["pages"][index]
                state["current"] = page
                index += 1
                if is_cached(key, page, language):
                    state["done"] += 1
                    continue
                # 让位给交互翻译：有人在翻当前页时先等
                waited = 0
                while INTERACTIVE_BUSY > 0 and waited < 30 and key not in PREFETCH_CANCEL:
                    time.sleep(0.3)
                    waited += 1
                if key in PREFETCH_CANCEL:
                    break
                ok = False
                for attempt in range(6):
                    try:
                        translate(key, page, source=source, url=url, language=language, interactive=False)
                        ok = True
                        break
                    except QueueFull:
                        time.sleep(0.6)
                    except (Unavailable, InvalidTranslation, p.SourceError, OSError, ValueError):
                        break
                if ok:
                    state["done"] += 1
                else:
                    state["failed"] += 1
                time.sleep(0.25)
        finally:
            state["running"] = False
            state["current"] = -1

    threading.Thread(target=worker, daemon=True).start()
    return dict(state)

