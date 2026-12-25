# -*- coding: utf-8 -*-
"""
mtu_bridge.py — manga-translator-ui (MTU) HTTP 兼容桥接模块（漫卷侧独立客户端）。

本模块作为可选的外部翻译后端（sidecar / Web API）客户端，仅按上游公开 HTTP
API 文档实现协议：

    POST {base}/translate/json
    body: {"image": "data:image/jpeg;base64,...", "config": {...}}
    header: X-Session-Token（仅在提供 token 时携带）
    response: TranslationResponse {regions, original_width, original_height, ...}

设计约束：
- 不拷贝上游 GPL 源码，只依据公开端点契约与配置字段名构造请求；
- 无副作用：不读写本地配置、不记录 token、不访问外网（除显式传入的 base）；
- 可单测：网络层可通过 session 参数注入，纯解析/构造逻辑不依赖网络。

接口一览：
- normalize_base(url) -> str
- health(base, token="", timeout=5) -> dict
- build_request(image_bytes, *, source_lang="ja", target_lang="CHS",
               translator="openai", config=None) -> dict
- regions_to_lines(payload) -> list[dict]
- translate_image(image_bytes, *, base=DEFAULT_BASE, token="",
                  source_lang="ja", target_lang="CHS",
                  translator="openai", config=None, timeout=300,
                  session=None) -> dict
"""

from __future__ import annotations

import base64
import io
import re
import time
from typing import Any, Optional, Union
from urllib.parse import urlparse

import requests

try:  # PIL 为运行时可选依赖；导入失败时 build_request 会给出明确异常
    from PIL import Image
except Exception:  # pragma: no cover - 环境兜底
    Image = None  # type: ignore


# --------------------------------------------------------------------------- #
# 常量
# --------------------------------------------------------------------------- #

#: 上游 Web 模式默认监听 0.0.0.0:8000；本机回环使用 127.0.0.1:8000。
DEFAULT_BASE = "http://127.0.0.1:8000"

#: health() 默认超时（秒）。
DEFAULT_TIMEOUT = 5

#: 建立 TCP 连接的超时（秒）；与读超时分开，避免 sidecar 端口未监听时长时间挂起。
CONNECT_TIMEOUT = 10.0

#: 最多输出的译文条数（与漫卷既有上限口径保持一致）。
MAX_LINES = 24

#: 坐标归一化基准：0..1000。
COORD_SCALE = 1000


# --------------------------------------------------------------------------- #
# 异常
# --------------------------------------------------------------------------- #

class MTUError(Exception):
    """桥接模块所有异常的基类。

    ``code`` 为稳定的错误码（供上层映射与遥测归类），``message`` 面向用户；
    异常文本与 code 均不含会话令牌。
    """

    def __init__(self, message: str = "", code: str = "error"):
        super().__init__(message)
        self.code = code


class MTUUnavailable(MTUError):
    """上游不可用：连接失败 / 超时 / 401 认证 / 403 权限 / 5xx 服务错误。"""


class MTUInvalid(MTUError):
    """上游响应或请求被判定为无效：404 / 422 / 非 JSON / 结构非法 / 无有效区域。"""


# --------------------------------------------------------------------------- #
# 内部工具
# --------------------------------------------------------------------------- #

def _deep_merge(base: dict[str, Any], override: Optional[dict[str, Any]]) -> dict[str, Any]:
    """递归合并两层字典；override 中的值覆盖 base，非字典值直接替换。"""
    out: dict[str, Any] = dict(base)
    if not override:
        return out
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = value
    return out


def _encode_jpeg_data_uri(image_bytes: bytes) -> str:
    """把图片字节编码为 ``data:image/jpeg;base64,...``；非 JPEG 经 PIL 转 JPEG。

    不修改传入的原始 ``image_bytes``。
    """
    if not isinstance(image_bytes, (bytes, bytearray, memoryview)):
        raise MTUInvalid("image_bytes 必须是图片字节")
    raw = bytes(image_bytes)

    # JPEG 魔数 FF D8 FF
    is_jpeg = raw[:3] == b"\xff\xd8\xff"
    if is_jpeg:
        encoded = raw
    else:
        if Image is None:
            raise MTUInvalid("非 JPEG 图片需要 PIL 进行转码，但当前环境缺少 Pillow")
        try:
            with Image.open(io.BytesIO(raw)) as im:
                rgb = im.convert("RGB")
                buf = io.BytesIO()
                rgb.save(buf, format="JPEG", quality=90)
                encoded = buf.getvalue()
        except Exception as exc:  # 解码失败 / 格式不识别
            raise MTUInvalid(f"图片数据无法解码: {type(exc).__name__}") from exc

    return "data:image/jpeg;base64," + base64.b64encode(encoded).decode("ascii")


def _default_config(
    translator: str,
    target_lang: str,
    source_lang: str,
    model: Optional[str] = None,
) -> dict[str, Any]:
    """上游 Config 结构的最小可用子集。

    上游 Config 为 Pydantic 模型，各子配置均有默认值，parse_config /
    Config.parse_raw 接受部分字段；这里只传真正影响翻译结果的必要字段，
    其余由上游服务端默认配置补齐。

    ``model`` 非空时写入 ``user_api_model``，覆盖上游 .env 的默认模型；
    仅在调用方已确认模型可用时传入，避免把不可用模型透传给上游。
    """
    translator_cfg: dict[str, Any] = {
        "translator": translator,
        "target_lang": target_lang,
        "source_lang": source_lang,
        # 关闭流式分块：本地 OpenAI 兼容端点（如 Ollama）对多行批量译文偶尔漏行，
        # 非流式一次性返回更稳定，也便于在多行数量不匹配时快速失败而不是无限重试。
        "enable_streaming": False,
    }
    if model:
        translator_cfg["user_api_model"] = model
    return {
        "translator": translator_cfg,
        # MTU 默认 attempts=-1 会无限重试；sidecar 模式限制为 2 次，失败尽早回报给漫卷。
        "cli": {"attempts": 2},
        "ocr": {"ocr": "48px"},
        "detector": {"detector": "default"},
        # 轻量 sidecar 默认：不下载 LaMa 大模型，使用 OpenCV 模糊消字；仍执行真实检测/OCR/翻译/排版。
        "inpainter": {"inpainter": "blur"},
        "render": {"renderer": "default"},
    }


#: CJK 兼容表意文字区 presentation-form 标点（FE10-FE14、FE19）归一到标准中文标点。
#: 7B 模型偶尔把逗号/句号/省略号输出成兼容字形，直接显示会露出怪符号；不改动汉字与原意。
_PRESENTATION_PUNCT = {
    "\uFE10": "，",  # ︐ presentation comma
    "\uFE11": "，",  # ︑ presentation comma
    "\uFE12": "。",  # ︒ full stop
    "\uFE13": "：",  # ︓ presentation colon
    "\uFE14": "；",  # ︔ presentation semicolon
    "\uFE19": "…",   # ︙ presentation ellipsis
}


def _normalize_punctuation(text: str) -> str:
    """把兼容 presentation-form 标点替换为标准中文标点；其余字符原样保留。"""
    return "".join(_PRESENTATION_PUNCT.get(ch, ch) for ch in text)


#: 高频繁→简直接对（无 OpenCC 等重依赖）。只收录一一对应、义项明确的常用字；
#: 按语境分化的多义字（後/髮/餘/著/隻/係/鬆 等）不收录，避免误改；拉丁字母、
#: 数字与未收录汉字原样保留。
_TRAD_TO_SIMP = {
    "說": "说", "來": "来", "時": "时", "這": "这", "個": "个", "們": "们",
    "對": "对", "與": "与", "開": "开", "過": "过", "東": "东", "園": "园",
    "藝": "艺", "動": "动", "點": "点", "體": "体", "會": "会", "裡": "里",
    "麵": "面", "麼": "么", "國": "国", "學": "学", "現": "现", "問": "问",
    "題": "题", "書": "书", "館": "馆", "發": "发", "覺": "觉", "遊": "游",
    "戲": "戏", "興": "兴", "記": "记", "憶": "忆", "終": "终", "於": "于",
    "貓": "猫", "營": "营", "費": "费", "別": "别", "實": "实", "間": "间",
    "沒": "没", "兒": "儿", "觀": "观", "話": "话", "認": "认", "識": "识",
    "還": "还", "進": "进", "連": "连", "運": "运", "區": "区", "歲": "岁",
    "經": "经", "關": "关", "門": "门", "陽": "阳", "階": "阶", "際": "际",
    "隨": "随", "難": "难", "電": "电", "頭": "头", "臉": "脸", "腦": "脑",
    "腳": "脚", "讀": "读", "寫": "写", "聽": "听", "見": "见", "賣": "卖",
    "買": "买", "貴": "贵", "資": "资", "飯": "饭", "餓": "饿",
    "無": "无", "為": "为", "從": "从", "営": "营",
}


def _normalize_simplified(text: str) -> str:
    """表内传统字归一到简体；拉丁字母、数字与未收录汉字原样保留。"""
    return "".join(_TRAD_TO_SIMP.get(ch, ch) for ch in text)


#: 连续假名 / 谚文片段（含长音符号 ー）。桥接层只做统计标注，不臆测音译、不删改译文。
_KANA_RUN = re.compile(r"[ぁ-ゖァ-ヺｦ-ﾝー]+")
_HANGEUL_RUN = re.compile(r"[가-힣ᄀ-ᇿㄱ-ㆎ]+")


def residue_summary(zh: str) -> dict[str, Any]:
    """统计单条译文中残留的假名/谚文字符数与连续片段。

    返回 ``{"kana": int, "hangul": int, "kana_runs": [...], "hangul_runs": [...]}``；
    ``kana/hangul`` 为字符总数，``*_runs`` 为连续片段。纯统计，不改写译文。
    桥接层不依据残留丢弃整行（丢弃口径由产品层 clean_lines 决定）。
    """
    text = str(zh or "")
    kana = _KANA_RUN.findall(text)
    hangul = _HANGEUL_RUN.findall(text)
    return {
        "kana": sum(len(run) for run in kana),
        "hangul": sum(len(run) for run in hangul),
        "kana_runs": kana,
        "hangul_runs": hangul,
    }


def _clean_translation_text(text: str) -> str:
    """清理上游译文里的换行标记与异常标点。

    MTU 使用 ``[BR]`` / ``<br>`` 控制气泡内断行；漫卷阅读器使用自动换行，
    直接显示会露出标记。中文等无空格语言直接拼接，拉丁字母/数字间补一个空格。
    """
    cleaned = re.sub(r"(?i)<br\s*/?>", "\n", str(text))
    cleaned = re.sub(r"\[BR\]", "\n", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"(?<=[A-Za-z0-9])\n(?=[A-Za-z0-9])", " ", cleaned)
    cleaned = _normalize_punctuation(cleaned.replace("\n", ""))
    cleaned = _normalize_simplified(cleaned)
    # 省略号归一后折叠连续重复的句号/省略号，避免模型把句末标点重复放大。
    cleaned = re.sub(r"。{2,}", "。", cleaned)
    cleaned = re.sub(r"…{2,}", "…", cleaned)
    return cleaned.strip()


def _extract_bbox(region: dict[str, Any]) -> Optional[tuple[float, float, float, float]]:
    """从区域字典中提取像素级 (minX, minY, maxX, maxY)。

    兼容字段：
    - minX/minY/maxX/maxY；
    - x/y/width/height；
    - lines（多边形顶点列表，取外接矩形）。
    提取失败返回 None。
    """
    def _num(value: Any) -> Optional[float]:
        try:
            if value is None:
                return None
            return float(value)
        except (TypeError, ValueError):
            return None

    # 1) 显式 minX/minY/maxX/maxY
    if all(k in region for k in ("minX", "minY", "maxX", "maxY")):
        x1, y1, x2, y2 = (_num(region[k]) for k in ("minX", "minY", "maxX", "maxY"))
        if None not in (x1, y1, x2, y2):
            return (x1, y1, x2, y2)  # type: ignore[return-value]

    # 2) x/y/width/height
    if all(k in region for k in ("x", "y", "width", "height")):
        x, y, w, h = (_num(region[k]) for k in ("x", "y", "width", "height"))
        if None not in (x, y, w, h):
            return (x, y, x + w, y + h)  # type: ignore[return-value]

    # 3) lines 多边形顶点
    lines = region.get("lines")
    if isinstance(lines, list) and lines:
        xs: list[float] = []
        ys: list[float] = []
        for poly in lines:
            if isinstance(poly, list):
                for pt in poly:
                    if isinstance(pt, (list, tuple)) and len(pt) >= 2:
                        px, py = _num(pt[0]), _num(pt[1])
                        if px is not None and py is not None:
                            xs.append(px)
                            ys.append(py)
        if xs:
            return (min(xs), min(ys), max(xs), max(ys))

    return None


def _normalize_box(
    bbox: Optional[tuple[float, float, float, float]],
    width: Any,
    height: Any,
) -> Optional[list[int]]:
    """像素坐标按原图尺寸归一化到 0..1000 整数并 clamp；非法时返回 None。"""
    if bbox is None:
        return None
    try:
        w = float(width)
        h = float(height)
    except (TypeError, ValueError):
        return None
    if w <= 0 or h <= 0:
        return None

    x1, y1, x2, y2 = bbox
    for v in (x1, y1, x2, y2):
        if v != v or v in (float("inf"), float("-inf")):  # NaN / inf
            return None

    def _scale(v: float, dim: float) -> int:
        return max(0, min(COORD_SCALE, round(v / dim * COORD_SCALE)))

    nx1, ny1, nx2, ny2 = _scale(x1, w), _scale(y1, h), _scale(x2, w), _scale(y2, h)
    if nx1 >= nx2 or ny1 >= ny2:
        return None
    return [nx1, ny1, nx2, ny2]


# --------------------------------------------------------------------------- #
# 公开 API
# --------------------------------------------------------------------------- #

def normalize_base(url: str) -> str:
    """规范化上游 http(s) 地址；非法地址抛 ValueError。

    - 去除首尾空白、尾部斜杠；
    - 仅允许 http / https；
    - 缺少 scheme 时按 http 补全（仍需提供主机）。
    """
    if not isinstance(url, str):
        raise ValueError("base 必须是 http(s) 地址字符串")
    candidate = url.strip()
    if not candidate:
        raise ValueError("base 地址为空")

    parsed = urlparse(candidate if "://" in candidate else "http://" + candidate)
    if parsed.scheme not in ("http", "https"):
        raise ValueError(f"不支持的协议: {parsed.scheme!r}（仅允许 http/https）")
    netloc = parsed.netloc.lower()
    if not netloc or " " in netloc or not re.search(r"[A-Za-z0-9\[\]]", netloc):
        raise ValueError("base 地址缺少主机名")

    return f"{parsed.scheme}://{netloc}"


def health(
    base: str = DEFAULT_BASE,
    token: str = "",
    timeout: Union[int, float] = DEFAULT_TIMEOUT,
) -> dict[str, Any]:
    """探测上游是否可达、是否需要认证。

    返回 dict::

        {
          "ok": bool,            # 可达且无需认证（或认证通过）
          "reachable": bool,     # 能否建立 HTTP 连接并收到响应
          "status": int | None,  # 响应状态码；连接失败为 None
          "auth_required": bool, # 是否返回 401/403
          "message": str,        # 简短说明；不包含 token
        }

    不抛出网络异常：连接失败时返回 ``ok=False, reachable=False``。
    """
    result: dict[str, Any] = {
        "ok": False,
        "reachable": False,
        "status": None,
        "auth_required": False,
        "message": "",
    }
    try:
        root = normalize_base(base) + "/"
    except ValueError as exc:
        result["message"] = f"地址非法: {exc}"
        return result

    headers: dict[str, str] = {}
    if token:
        headers["X-Session-Token"] = token

    session = requests.Session()
    session.trust_env = False
    try:
        try:
            resp = session.get(root, headers=headers,
                                timeout=(CONNECT_TIMEOUT, timeout))
        except requests.RequestException as exc:
            result["message"] = f"连接失败: {type(exc).__name__}"
            return result

        result["reachable"] = True
        result["status"] = resp.status_code
        result["auth_required"] = resp.status_code in (401, 403)
        result["authenticated"] = False
        result["needs_setup"] = False

        # 真实 MTU Web 服务：根路径静态页总是 200，需要读取 /auth/status 与
        # /auth/check 才能区分「未初始化 / 缺令牌 / 令牌有效 / 旧版无认证服务」。
        if 200 <= resp.status_code < 300:
            try:
                status_resp = session.get(root + "auth/status", timeout=timeout)
                status_json = status_resp.json() if status_resp.status_code == 200 else None
            except (requests.RequestException, ValueError):
                status_resp = None
                status_json = None
            if isinstance(status_json, dict) and "need_setup" in status_json:
                result["status"] = status_resp.status_code
                if status_json.get("need_setup"):
                    result["needs_setup"] = True
                    result["auth_required"] = True
                    result["ok"] = False
                    result["message"] = "MTU 首次使用：请先在 MTU 登录页创建管理员账户并登录"
                    return result
                try:
                    check_resp = session.get(root + "auth/check", headers=headers, timeout=timeout)
                    check_json = check_resp.json() if check_resp.status_code == 200 else {}
                except (requests.RequestException, ValueError):
                    check_json = {}
                valid = bool(isinstance(check_json, dict) and check_json.get("valid"))
                result["auth_required"] = not valid
                result["authenticated"] = valid
                result["ok"] = valid
                if valid:
                    result["message"] = "服务可达，会话令牌有效"
                elif token:
                    result["message"] = "服务可达，但会话令牌无效或已过期"
                else:
                    result["message"] = "服务可达，但需要有效会话令牌（X-Session-Token）"
                return result

        if result["auth_required"]:
            result["message"] = "服务可达，但需要有效会话令牌或权限"
        elif 200 <= resp.status_code < 300:
            result["ok"] = True
            result["message"] = "服务可达"
        else:
            result["message"] = f"服务返回状态码 {resp.status_code}"
        return result
    finally:
        session.close()


def build_request(
    image_bytes: bytes,
    *,
    source_lang: str = "ja",
    target_lang: str = "CHS",
    translator: str = "openai",
    model: Optional[str] = None,
    config: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """构造上游 ``POST /translate/json`` 的 JSON 请求体。

    - ``image`` 为 ``data:image/jpeg;base64,...``；非 JPEG 用 PIL 转 JPEG，
      不修改原始输入字节；
    - ``config`` 采用上游 Config 最小子集，调用方传入的 ``config`` 递归合并
      覆盖默认字段；``model`` 经默认配置写入 ``user_api_model``，可被传入 config 覆盖。
    """
    data_uri = _encode_jpeg_data_uri(image_bytes)
    merged_config = _deep_merge(
        _default_config(translator, target_lang, source_lang, model),
        config,
    )
    return {
        "image": data_uri,
        "config": merged_config,
    }


def regions_to_lines(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """把上游 TranslationResponse dict 转为漫卷 lines 列表。

    输出::

        [{"jp": str, "zh": str, "box": [x1, y1, x2, y2] | None}, ...]

    规则：
    - 原文 ``text`` -> jp；译文优先 ``translation``，其次 ``translation_raw``；
      译文为空则跳过；首尾空白清理；
    - 坐标按 original_width / original_height 归一化到 0..1000 并 clamp；
      无尺寸或非法坐标给 ``box=None``，且保证 x1<x2、y1<y2；
    - 阅读顺序：自上而下，同行/同栏从右到左（中心 y 分桶，桶内按中心 x 倒序），
      稳定排序；
    - 去重相同 text+box；最多 ``MAX_LINES`` 条；不编造译文。
    """
    if not isinstance(payload, dict):
        return []

    regions = payload.get("regions")
    if not isinstance(regions, list):
        return []

    width = payload.get("original_width")
    height = payload.get("original_height")

    items: list[dict[str, Any]] = []
    seen: set[tuple[str, tuple[Any, ...]]] = set()

    for region in regions:
        if not isinstance(region, dict):
            continue

        jp = str(region.get("text") or "").strip()
        zh = region.get("translation")
        if zh is None or (isinstance(zh, str) and not zh.strip()):
            zh = region.get("translation_raw")
        zh = _clean_translation_text(str(zh or ""))
        if not zh:
            continue  # 空译文跳过
        if not jp:
            jp = zh  # 上游个别区域原文缺失时保留译文，避免丢条；不编造译文

        bbox = _extract_bbox(region)
        box = _normalize_box(bbox, width, height)

        # 排序用中心点（优先归一化 box，其次原始像素中心）
        if box is not None:
            cy = (box[1] + box[3]) / 2.0
            cx = (box[0] + box[2]) / 2.0
        elif bbox is not None:
            cx = (bbox[0] + bbox[2]) / 2.0
            cy = (bbox[1] + bbox[3]) / 2.0
        else:
            cx, cy = 0.0, 0.0

        dedup_key = (jp, tuple(box if box is not None else ()))
        if dedup_key in seen:
            continue
        seen.add(dedup_key)

        items.append({"jp": jp, "zh": zh, "box": box, "_cx": cx, "_cy": cy,
                      "_residue": residue_summary(zh)})

    # 行高阈值：按原图高度的 8%，下限 30；无尺寸时用固定 40。
    try:
        h = float(height)
        row_thresh = max(30.0, h * 0.08) if h > 0 else 40.0
    except (TypeError, ValueError):
        row_thresh = 40.0

    items.sort(key=lambda it: (round(it["_cy"] / row_thresh), -it["_cx"]))

    lines: list[dict[str, Any]] = []
    for it in items[:MAX_LINES]:
        lines.append({"jp": it["jp"], "zh": it["zh"], "box": it["box"],
                      "_residue": it.get("_residue") or residue_summary(it["zh"])})
    return lines


def aggregate_residue(lines: list[dict[str, Any]]) -> dict[str, int]:
    """汇总多条译文的假名/谚文残留总数（供 meta 与质量报告对照）。"""
    kana = hangul = 0
    for line in lines or []:
        if not isinstance(line, dict):
            continue
        res = line.get("_residue")
        if isinstance(res, dict):
            kana += int(res.get("kana", 0))
            hangul += int(res.get("hangul", 0))
        else:
            res = residue_summary(str(line.get("zh") or ""))
            kana += res["kana"]
            hangul += res["hangul"]
    return {"kana": kana, "hangul": hangul}


def _upstream_error_detail(resp: Any) -> str:
    """从 5xx 响应体提取简短错误说明；非 JSON / 无错误字段时返回空串。

    不记录 token；只截取前 240 字符，避免长堆栈灌进译文错误提示。
    """
    try:
        payload = resp.json()
    except ValueError:
        text = (resp.text or "").strip()
        return text[:240]
    if isinstance(payload, dict):
        err = payload.get("error")
        if isinstance(err, dict):
            return str(err.get("message") or err.get("code") or "").strip()[:240]
        if isinstance(err, str):
            return err.strip()[:240]
        if isinstance(payload.get("message"), str):
            return payload["message"].strip()[:240]
    return ""


def translate_image(
    image_bytes: bytes,
    *,
    base: str = DEFAULT_BASE,
    token: str = "",
    source_lang: str = "ja",
    target_lang: str = "CHS",
    translator: str = "openai",
    model: Optional[str] = None,
    config: Optional[dict[str, Any]] = None,
    timeout: Union[int, float] = 300,
    session: Optional[requests.Session] = None,
) -> dict[str, Any]:
    """调用上游 ``POST /translate/json`` 翻译单张图片。

    返回::

        {
          "lines": [{"jp", "zh", "box"}, ...],
          "meta": {
            "upstream_base", "translator", "model", "target_lang", "source_lang",
            "width", "height", "raw_regions", "elapsed_ms",
          },
        }

    异常：
    - ``MTUUnavailable``：连接/超时/401/403/5xx；
    - ``MTUInvalid``：404/422/非 JSON/结构非法/无有效区域。
    不在异常或日志中记录 token。
    """
    root = normalize_base(base)  # 非法地址直接 ValueError（调用方可预期）
    url = root + "/translate/json"

    body = build_request(
        image_bytes,
        source_lang=source_lang,
        target_lang=target_lang,
        translator=translator,
        model=model,
        config=config,
    )

    own_session = session is None
    if own_session:
        session = requests.Session()
    assert session is not None
    session.trust_env = False  # 忽略环境代理，保证 sidecar 直连行为可预期

    headers: dict[str, str] = {"Content-Type": "application/json"}
    if token:
        headers["X-Session-Token"] = token

    started = time.perf_counter()
    # 连接超时与读超时分开；连接被拒绝/瞬时抖动时重试一次，其余请求异常直接透传为不可用。
    connect_timeout = min(CONNECT_TIMEOUT, float(timeout))
    read_timeout = float(timeout)
    resp = None
    try:
        for attempt in range(2):
            try:
                resp = session.post(url, json=body, headers=headers,
                                    timeout=(connect_timeout, read_timeout))
                break
            except (requests.ConnectionError, requests.Timeout) as exc:
                if attempt == 0:
                    continue
                raise MTUUnavailable(f"无法连接上游服务: {type(exc).__name__}",
                                     code="unavailable.connect") from exc
            except requests.RequestException as exc:
                raise MTUUnavailable(f"无法连接上游服务: {type(exc).__name__}",
                                     code="unavailable.connect") from exc
    finally:
        if own_session:
            session.close()

    status = resp.status_code

    if status in (401, 403):
        raise MTUUnavailable("认证失败或权限不足：请检查会话令牌与账号权限（HTTP 401/403）",
                            code="unavailable.auth")
    if status == 404:
        raise MTUInvalid("上游翻译端点不存在（HTTP 404）", code="invalid.endpoint")
    if status == 422:
        raise MTUInvalid("上游拒绝请求体（HTTP 422：请求格式或图片数据无效）",
                         code="invalid.request")
    if 500 <= status < 600:
        detail = _upstream_error_detail(resp)
        suffix = f"：{detail}" if detail else ""
        raise MTUUnavailable(f"上游服务内部错误（HTTP {status}）{suffix}",
                             code="unavailable.upstream")
    if not (200 <= status < 300):
        raise MTUInvalid(f"上游返回异常状态码（HTTP {status}）", code="invalid.status")

    try:
        payload = resp.json()
    except ValueError as exc:
        raise MTUInvalid("上游响应不是合法 JSON", code="invalid.json") from exc

    if not isinstance(payload, dict):
        raise MTUInvalid("上游响应结构非法：期望 JSON 对象", code="invalid.structure")

    regions = payload.get("regions")
    if not isinstance(regions, list) or not regions:
        raise MTUInvalid("上游返回无文本区域", code="invalid.regions")

    lines = regions_to_lines(payload)
    if not lines:
        raise MTUInvalid("上游返回的区域均无有效译文", code="invalid.empty")

    elapsed_ms = round((time.perf_counter() - started) * 1000, 1)

    meta: dict[str, Any] = {
        "upstream_base": root,
        "translator": translator,
        "model": model or "",
        "target_lang": target_lang,
        "source_lang": source_lang,
        "width": payload.get("original_width"),
        "height": payload.get("original_height"),
        "raw_regions": len(regions),
        "elapsed_ms": elapsed_ms,
        "residue": aggregate_residue(lines),
    }
    return {"lines": lines, "meta": meta}
