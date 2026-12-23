"""端侧翻译：把整页漫画交给手机上的 ML Kit（离线 OCR + 离线翻译）。

translation.py 的 provider 选 device 时走这里，接口和 ask_vision 保持一致：
输入 base64 JPEG + 语种，输出 lines 列表（jp/zh/box）。

桌面运行时会自动不可用，调用方会给出"端侧翻译只能在手机上用"的提示。

能力边界（5.0.0-alpha.3）：ML Kit 离线管线不支持调用方控制提示词，也不接收
在线术语表；术语表/质量校验在 translation.py 侧做译后应用与回退。
"""
import base64
import json
import os
import tempfile

TRANSLATOR_CLASS = "com.mangjuan.reader.MlKitTranslator"

#: 端侧能力声明，供策略层/主控接线判断；不探测网络。
CAPABILITIES = {
    "offline": True,
    "prompt_control": False,
    "glossary": "post_hoc",
    "source": "mlkit",
}


def _translator():
    from java import jclass  # noqa: PLC0415
    return jclass(TRANSLATOR_CLASS)


def available():
    try:
        return bool(_translator().isReady())
    except Exception:  # noqa: BLE001
        return False


def capabilities():
    """返回端侧能力声明（副本），不触发 Java 运行时探测。"""
    return dict(CAPABILITIES)


def download_models(languages="ja,en,ko"):
    """预下载离线语言包（首次翻译也会自动下，但先下体验更好）。"""
    try:
        return json.loads(str(_translator().downloadModels(languages)))
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


def translate_image(image_base64, language):
    """image_base64 -> {"lines": [{"jp","zh","box"}]}"""
    handle, path = tempfile.mkstemp(suffix=".jpg", prefix="mj-page-")
    try:
        with os.fdopen(handle, "wb") as file:
            file.write(base64.b64decode(image_base64))
        raw = str(_translator().translatePage(path, language or "ja"))
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError("bad payload")
        return data
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass
