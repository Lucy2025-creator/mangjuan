"""个人设置：翻译后端、阅读偏好、搜索口味，统一落在 settings.json。

设计原则：
- 只放"确实会被后端读到"的项，不放纯装饰开关；
- 读的时候永远做一次合并与校验，文件坏了/缺项也不影响启动；
- 写的时候只接受白名单字段和合法值，避免把任意 JSON 灌进运行时。
"""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from threading import Lock

import translation_policy

ROOT = Path(os.environ.get("MJ_ROOT") or Path(__file__).resolve().parent)
FILE = ROOT / "settings.json"
LOCK = Lock()

DEFAULTS = {
    "translate": {
        "provider": "ollama",
        "host": os.environ.get("MANGJUAN_OLLAMA") or "http://127.0.0.1:11434",
        "model": os.environ.get("MANGJUAN_VISION_MODEL") or translation_policy.DEFAULT_OLLAMA_MODEL,
        "api_key": "",
        "language": "auto",
        "provider_strategy": "auto",
        "quality_threshold": 70,
        "quality_retries": 1,
        "model_preference": "auto",
    },
    "reader": {"fit": "page", "brightness": 100, "theme": "dark", "gap": 6},
    "search": {"languages": "all", "wide": True, "preferred": []},
    "network": {"mode": "auto", "proxy": "", "auto": True},
    "update": {"url": "", "auto_check": True, "repo": "Lucy2025-creator/mangjuan"},
    "personal": {"tags": ["热血", "悬疑", "恋爱"], "languages": ["zh", "ja", "en"],
                 "accent": "mint", "custom_accent": "#6ef2c4", "font": "sans", "radius": "standard",
                 "font_scale": 1.0, "contrast": "normal", "reduce_motion": False,
                 "eye_care": False, "eye_warmth": 45,
                 "glass": 72, "density": "comfortable", "daily_goal": 20},
}
FITS = {"page", "width", "actual"}
THEMES = {"dark", "sepia", "light"}
LANGUAGES = {"auto", "ja", "en", "ko"}
SCOPES = {"all", "zh-ja-en", "zh", "ja", "en"}
PROVIDERS = {"ollama", "openai", "device", "mtu"}
MTU_DEFAULT_HOST = os.environ.get("MANGJUAN_MTU") or "http://127.0.0.1:8000"


def _on_android():
    try:
        import java  # noqa: F401,PLC0415  只有 Chaquopy 运行时才有
        return True
    except Exception:  # noqa: BLE001
        return False


# 手机上默认用端侧离线翻译；电脑上默认连本机 Ollama
DEFAULTS["translate"]["provider"] = "device" if _on_android() else "ollama"
HOST = re.compile(r"^https?://[^\s/]+(?::\d{1,5})?(?:/[^\s]*)?$", re.I)
PROXY = re.compile(r"^(?:https?|socks5h?)://(?:[^\s/@]+@)?[^\s/]+(?::\d{1,5})?$", re.I)
NETWORK_MODES = {"auto", "direct", "system", "http", "socks5"}
REPO = re.compile(r"^[A-Za-z0-9_.-]{1,39}/[A-Za-z0-9_.-]{1,100}$")

#: translate 块里属于密钥/令牌、绝不允许经 API 明文回吐的字段。
SECRET_TRANSLATE_FIELDS = ("api_key",)
#: 前端占位/掩码字符（掩码串、星号、圆点等），用来识别“没填新值”的提交。
_MASK_CHARS = set("•*·○◦●※✱xX　")
_MASK_PREFIX = "••••"
MAX_KEY_LEN = 200


def _is_mask_placeholder(value: str, current: str = "") -> bool:
    """判断提交值是否为空占位 / 掩码串（应保留原密钥，不得覆盖为空）。"""
    stripped = str(value or "").strip()
    if not stripped:
        return True
    if current and stripped == current:
        return True
    if stripped == _mask_secret(current):
        return True
    return all(ch in _MASK_CHARS for ch in stripped)


def _mask_secret(key: str) -> str:
    """对外掩码：只露末尾 4 位，其余用圆点替代；空密钥返回空串。"""
    raw = str(key or "").strip()
    if not raw:
        return ""
    if len(raw) <= 4:
        return _MASK_PREFIX
    return _MASK_PREFIX + raw[-4:]


def _public_translate(block: dict) -> dict:
    """translate 块对外视图：剔除密钥真值，改为 set 标志 + 可选掩码。"""
    public = dict(block)
    raw = str(public.get("api_key") or "")
    public.pop("api_key", None)
    public["api_key_set"] = bool(raw.strip())
    public["api_key_mask"] = _mask_secret(raw)
    return public


_PROXY_CRED_RE = re.compile(r"(?i)((?:https?|socks5h?|socks5)://)([^/@\s]+:[^/@\s]+@)")


def _redact_proxy(value: str) -> str:
    """代理 URL 账密脱敏：`http://user:pass@host:port` → `http://***@host:port`。"""
    raw = str(value or "").strip()
    if not raw:
        return ""
    return _PROXY_CRED_RE.sub(r"\1***@", raw)


def _public_network(block: dict) -> dict:
    """network 块对外视图：代理地址内嵌账密脱敏，其余字段原样保留。"""
    public = dict(block)
    public["proxy"] = _redact_proxy(block.get("proxy") or "")
    return public


def _apply_secret_fields(block: dict, current_block: dict) -> dict:
    """把提交块合并到现有 translate 块；密钥按“缺省/掩码/空占位保留，显式清除”处理。

    - 非密钥字段先按白名单并入当前块；
    - 块内未出现 `api_key`：保留当前密钥；
    - `api_key` 为字符串且非空、非掩码：写入新值（截断到长度上限）；
    - `api_key` 为空 / 掩码 / 与当前掩码相同：保留当前密钥；
    - `api_key` 为 JSON null，或 `clear_api_key: true`：显式清除（置空）。
    """
    merged = dict(current_block)
    for key, value in block.items():
        if key in ("api_key", "clear_api_key"):
            continue
        if key in merged:
            merged[key] = value
    if block.get("clear_api_key") is True:
        merged["api_key"] = ""
        return merged
    if "api_key" not in block:
        return merged
    raw = block.get("api_key")
    if raw is None:
        merged["api_key"] = ""
        return merged
    if not isinstance(raw, str):
        return merged
    if _is_mask_placeholder(raw, current_block.get("api_key", "")):
        return merged
    merged["api_key"] = raw.strip()[:MAX_KEY_LEN]
    return merged


def _is_mask_only(value: str) -> bool:
    """代理占位串：仅由掩码字符构成（星号/圆点等），按“未填新值”处理。"""
    stripped = str(value or "").strip()
    return bool(stripped) and all(ch in _MASK_CHARS for ch in stripped)


def _apply_network(block: dict, current_block: dict) -> dict:
    """network 块合并；代理地址若提交为空/掩码串/占位符则保留本机原值，不被清空。"""
    merged = dict(current_block)
    for key, value in block.items():
        if key == "proxy":
            continue
        if key in merged:
            merged[key] = value
    if "proxy" not in block:
        return merged
    raw = block.get("proxy")
    if raw is None:
        return merged
    if not isinstance(raw, str):
        return merged
    stripped = raw.strip()
    current = str(current_block.get("proxy") or "")
    if (not stripped or stripped == _redact_proxy(current) or "***@" in stripped
            or _is_mask_only(stripped)):
        return merged
    merged["proxy"] = stripped[:300]
    return merged


def _coerce(raw):
    """把任意读到的 JSON 压回合法结构。"""
    data = json.loads(json.dumps(DEFAULTS))
    if not isinstance(raw, dict):
        return data
    translate = raw.get("translate") if isinstance(raw.get("translate"), dict) else {}
    if translate.get("provider") in PROVIDERS:
        data["translate"]["provider"] = translate["provider"]
    host = str(translate.get("host") or "").strip()
    if host and HOST.match(host):
        data["translate"]["host"] = host.rstrip("/")
    elif data["translate"]["provider"] == "mtu":
        data["translate"]["host"] = MTU_DEFAULT_HOST
    try:
        data["translate"]["model"] = translation_policy.validate_model_name(translate.get("model") or "")
    except ValueError:
        # 非法模型名回退缺省推荐；旧配置里的合法模型名保持不变。
        data["translate"]["model"] = translation_policy.DEFAULT_OLLAMA_MODEL
    key = str(translate.get("api_key") or "").strip()[:200]
    data["translate"]["api_key"] = key
    if translate.get("language") in LANGUAGES:
        data["translate"]["language"] = translate["language"]
    strategy = str(translate.get("provider_strategy") or "auto").strip().lower()
    if strategy in {"auto", "device_first", "remote_first"}:
        data["translate"]["provider_strategy"] = strategy
    try:
        data["translate"]["quality_threshold"] = max(0, min(100, int(translate.get("quality_threshold", 70))))
    except (TypeError, ValueError):
        pass
    try:
        data["translate"]["quality_retries"] = max(0, min(2, int(translate.get("quality_retries", 1))))
    except (TypeError, ValueError):
        pass
    preference = str(translate.get("model_preference") or "auto").strip().lower()
    if preference in {"auto", "quality", "speed", "balanced"}:
        data["translate"]["model_preference"] = preference

    reader = raw.get("reader") if isinstance(raw.get("reader"), dict) else {}
    if reader.get("fit") in FITS:
        data["reader"]["fit"] = reader["fit"]
    if reader.get("theme") in THEMES:
        data["reader"]["theme"] = reader["theme"]
    try:
        brightness = int(reader.get("brightness", 100))
        data["reader"]["brightness"] = max(40, min(160, brightness))
    except (TypeError, ValueError):
        pass
    try:
        gap = int(reader.get("gap", 6))
        data["reader"]["gap"] = max(0, min(40, gap))
    except (TypeError, ValueError):
        pass

    search = raw.get("search") if isinstance(raw.get("search"), dict) else {}
    if search.get("languages") in SCOPES:
        data["search"]["languages"] = search["languages"]
    data["search"]["wide"] = bool(search.get("wide", True))
    preferred = search.get("preferred")
    if isinstance(preferred, list):
        clean = []
        for value in preferred:
            key = str(value or "").strip()
            if re.fullmatch(r"[A-Za-z0-9_-]{1,64}", key) and key not in clean:
                clean.append(key)
        data["search"]["preferred"] = clean[:80]

    net = raw.get("network") if isinstance(raw.get("network"), dict) else {}
    mode = str(net.get("mode") or "auto").strip().lower()
    if mode not in NETWORK_MODES:
        mode = "auto"
    # 旧配置只有 proxy/auto：有代理时视为自定义代理，否则保持自动。
    if "mode" not in net and str(net.get("proxy") or "").strip():
        mode = "http" if "socks" not in str(net.get("proxy")).lower() else "socks5"
    data["network"]["mode"] = mode
    proxy = str(net.get("proxy") or "").strip()[:300]
    if proxy and PROXY.match(proxy):
        data["network"]["proxy"] = proxy.rstrip("/")
    data["network"]["auto"] = bool(net.get("auto", mode == "auto"))

    update = raw.get("update") if isinstance(raw.get("update"), dict) else {}
    update_url = str(update.get("url") or "").strip()[:300]
    if update_url and HOST.match(update_url):
        data["update"]["url"] = update_url
    data["update"]["auto_check"] = bool(update.get("auto_check", True))
    repo = str(update.get("repo") or "").strip()[:120]
    if REPO.match(repo):
        data["update"]["repo"] = repo

    personal = raw.get("personal") if isinstance(raw.get("personal"), dict) else {}
    tags = personal.get("tags")
    if isinstance(tags, list):
        clean_tags = []
        for value in tags:
            tag = str(value or "").strip()[:20]
            if tag and tag not in clean_tags:
                clean_tags.append(tag)
        data["personal"]["tags"] = clean_tags[:12]
    languages = personal.get("languages")
    if isinstance(languages, list):
        clean_langs = []
        for value in languages:
            lang = str(value or "").strip().lower()[:8]
            if lang in {"zh", "hant", "ja", "ko", "en", "es", "fr", "de", "it", "id", "th", "pt", "ru", "vi", "ar", "tr"} and lang not in clean_langs:
                clean_langs.append(lang)
        data["personal"]["languages"] = clean_langs[:8]
    if personal.get("accent") in {"mint", "aurora", "rose", "amber", "violet", "ocean", "forest", "lavender", "sunset", "copper", "mono", "custom"}:
        data["personal"]["accent"] = personal["accent"]
    custom = str(personal.get("custom_accent") or "").strip().lower()
    if re.fullmatch(r"#[0-9a-f]{6}", custom):
        data["personal"]["custom_accent"] = custom
    if personal.get("font") in {"sans", "serif", "rounded", "kai", "mono"}:
        data["personal"]["font"] = personal["font"]
    if personal.get("radius") in {"small", "standard", "large"}:
        data["personal"]["radius"] = personal["radius"]
    try:
        font_scale = float(personal.get("font_scale", 1.0))
        data["personal"]["font_scale"] = min((1.0, 1.1, 1.2, 1.3), key=lambda value: abs(value - font_scale))
    except (TypeError, ValueError):
        pass
    data["personal"]["contrast"] = "high" if personal.get("contrast") == "high" else "normal"
    data["personal"]["reduce_motion"] = bool(personal.get("reduce_motion", False))
    data["personal"]["eye_care"] = bool(personal.get("eye_care", False))
    try:
        data["personal"]["eye_warmth"] = max(0, min(100, int(personal.get("eye_warmth", 45))))
    except (TypeError, ValueError):
        pass
    if personal.get("density") in {"comfortable", "compact", "roomy"}:
        data["personal"]["density"] = personal["density"]
    try:
        data["personal"]["glass"] = max(30, min(100, int(personal.get("glass", 72))))
    except (TypeError, ValueError):
        pass
    try:
        data["personal"]["daily_goal"] = max(5, min(240, int(personal.get("daily_goal", 20))))
    except (TypeError, ValueError):
        pass
    return data


def load():
    raw = {}
    try:
        raw = json.loads(FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raw = {}
    data = _coerce(raw)
    if not FILE.is_file():
        # 首次启动就把默认值落盘：原生更新检查读的是这个文件，
        # 不落盘会以为没配置仓库，自动更新永远不触发。
        try:
            FILE.parent.mkdir(parents=True, exist_ok=True)
            _write_json_atomic(FILE, data, indent=1)
        except OSError:
            pass
    return data


def _write_json_atomic(target: Path, data: dict, indent: int = 1) -> None:
    """原子落盘：写临时文件后 replace；Windows 上目标被短暂占用（杀软/并发读）
    可能返回 PermissionError(WinError 5/32)，做短暂有界重试，仍失败则抛出。"""
    temporary = target.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=indent), encoding="utf-8")
    last = None
    for attempt in range(6):
        try:
            temporary.replace(target)
            return
        except PermissionError as exc:  # noqa: PERF203 - 仅 Windows 瞬时占用
            last = exc
            time.sleep(0.02 * (attempt + 1))
    raise last  # type: ignore[misc]


def save(patch):
    """浅合并 + 校验 + 落盘；返回保存后的完整设置（含密钥真值，仅供后端内部使用）。"""
    if not isinstance(patch, dict):
        raise ValueError("设置必须是对象")
    with LOCK:
        current = load()
        for scope in ("translate", "reader", "search", "network", "update", "personal"):
            block = patch.get(scope)
            if isinstance(block, dict):
                if scope == "translate":
                    current[scope] = _apply_secret_fields(block, current[scope])
                elif scope == "network":
                    current[scope] = _apply_network(block, current[scope])
                else:
                    current[scope].update({key: value for key, value in block.items()
                                           if key in current[scope]})
        current = _coerce(current)
        current["updated"] = time.strftime("%Y-%m-%d %H:%M:%S")
        _write_json_atomic(FILE, current, indent=1)
    return current


def public_view():
    """对外 API 视图：非密钥项原样保留，translate 密钥脱敏、代理账密脱敏。"""
    data = load()
    public = dict(data)
    public["translate"] = _public_translate(data.get("translate") or {})
    public["network"] = _public_network(data.get("network") or {})
    return public


def translate_host():
    return load()["translate"]["host"]


def translate_model():
    return load()["translate"]["model"]


def translate_provider():
    return load()["translate"]["provider"]


def translate_key():
    return load()["translate"]["api_key"]


def export_safe():
    """同步到云端的设置：保留阅读/搜索/外观偏好，剔除密钥、代理和更新 token 类字段。"""
    data = load()
    return {
        "reader": data.get("reader") or {},
        "search": data.get("search") or {},
        "personal": data.get("personal") or {},
        "translate": {key: data.get("translate", {}).get(key, default)
                      for key, default in (("provider", "device"), ("language", "auto"),
                                            ("provider_strategy", "auto"), ("quality_threshold", 70),
                                            ("quality_retries", 1))},
    }


def _scrub_remote_translate(block: dict) -> dict:
    """云端/局域网同步包的 translate 块：剔除密钥令牌与显式清除标志。

    远端包只能同步偏好项，绝不允许写入新密钥、清空本机密钥或携带清除指令；
    掩码串/空占位也不会进入保存链路。
    """
    clean = dict(block)
    for secret in (*SECRET_TRANSLATE_FIELDS, "clear_api_key"):
        clean.pop(secret, None)
    return clean


def import_safe(bundle):
    """接收云端设置，只接受白名单块，避免远端覆盖本机密钥。"""
    if not isinstance(bundle, dict):
        return {"ok": False, "error": "设置包格式不正确"}
    patch = {key: bundle[key] for key in ("reader", "search", "personal", "translate")
             if isinstance(bundle.get(key), dict)}
    translate = patch.get("translate")
    if isinstance(translate, dict):
        translate = _scrub_remote_translate(translate)
        if translate:
            patch["translate"] = translate
        else:
            patch.pop("translate", None)
    # 远端包永不接受 network / update 块（可能携带代理凭据或更新源地址）。
    for blocked in ("network", "update"):
        patch.pop(blocked, None)
    if not patch:
        return {"ok": True, "changed": False}
    save(patch)
    return {"ok": True, "changed": True}


# 导入即落盘一次默认 settings.json：原生启动时的更新检查在 WebView 之后 1.8 秒触发，
# 不能等前端第一次 /api/settings 才创建文件。
try:
    load()
except Exception:
    pass

