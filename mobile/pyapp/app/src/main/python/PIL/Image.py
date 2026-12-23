# -*- coding: utf-8 -*-
"""Pillow 的替身：手机上不做通用图像处理，只覆盖本项目的四点用法。

- server.py：读 Content-Type 之外还要判断图页真实格式、超大图重采样
- reading.py：判断页面尺寸、把超过 18 MB 的图缩到 4096
- translation.py：按框裁剪、缩小到 1350×1850、编码成 JPEG 交给视觉模型
- 本地导入（CBZ/EPUB）：只校验格式与尺寸

实现方式：
1. 尺寸/格式永远靠解析文件头（纯 Python，任何平台可用）。
2. 裁剪、缩放、编码在 Android 上借系统 BitmapFactory/Bitmap 完成（Chaquopy 桥），
   桌面上没有这套桥时退化为"原样透传"，需要重采样时明确报错，不糊弄。
"""
from __future__ import annotations

import builtins
import struct
from io import BytesIO

_OPEN = builtins.open

MIME = {"JPEG": "image/jpeg", "PNG": "image/png", "GIF": "image/gif", "WEBP": "image/webp"}


class DecompressionBombError(Exception):
    pass


class UnidentifiedImageError(OSError):
    pass


class Resampling:
    NEAREST = 0
    LANCZOS = 1
    BILINEAR = 2
    BICUBIC = 3


LANCZOS = Resampling.LANCZOS

_ANDROID = None


def _android():
    """是否跑在 Chaquopy 里（能调到 android.graphics）。"""
    global _ANDROID
    if _ANDROID is None:
        try:
            from java import jclass  # noqa: F401
            _ANDROID = True
        except Exception:  # noqa: BLE001
            _ANDROID = False
    return _ANDROID


def _jbyte_array(data):
    from java import jarray, jbyte
    return jarray(jbyte)([value - 256 if value > 127 else value for value in data])


def _jbytes(array):
    try:
        values = array.tolist()
    except AttributeError:
        values = list(array)
    return bytes(value & 0xFF for value in values)


def _jpeg_size(data):
    at = 2
    total = len(data)
    while at + 9 < total:
        if data[at] != 0xFF:
            at += 1
            continue
        marker = data[at + 1]
        if marker in (0xD8, 0xD9) or 0xD0 <= marker <= 0xD7:
            at += 2
            continue
        length = struct.unpack(">H", data[at + 2:at + 4])[0]
        if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
            height, width = struct.unpack(">HH", data[at + 5:at + 9])
            return width, height
        at += 2 + length
    return None


def _png_size(data):
    if data[12:16] != b"IHDR":
        return None
    width, height = struct.unpack(">II", data[16:24])
    return width, height


def _gif_size(data):
    width, height = struct.unpack("<HH", data[6:10])
    return width, height


def _webp_size(data):
    chunk = data[12:16]
    if chunk == b"VP8 ":
        width, height = struct.unpack("<HH", data[26:30])
        return width & 0x3FFF, height & 0x3FFF
    if chunk == b"VP8L":
        bits = struct.unpack("<I", data[21:25])[0]
        return (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1
    if chunk == b"VP8X":
        width = int.from_bytes(data[24:27], "little") + 1
        height = int.from_bytes(data[27:30], "little") + 1
        return width, height
    return None


def _detect(data):
    if data[:3] == b"\xff\xd8\xff":
        return "JPEG", _jpeg_size(data)
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "PNG", _png_size(data)
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "GIF", _gif_size(data)
    if data[8:12] == b"WEBP":
        return "WEBP", _webp_size(data)
    return None, None


class Image:
    format = None
    mode = "RGB"

    def __init__(self, data, fmt, size):
        self._data = data
        self.format = fmt
        self.width, self.height = size
        self._bm = None

    # ---- 上下文管理 ----
    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.close()
        return False

    def __repr__(self):
        return f"<ImageShim {self.format} {self.width}x{self.height}>"

    @property
    def size(self):
        return (self.width, self.height)

    def close(self):
        self._bm = None
        self._data = b""

    # ---- Bitmap 桥 ----
    def _bitmap(self):
        if self._bm is not None:
            return self._bm
        if not _android() or not self._data:
            return None
        from java import jclass
        factory = jclass("android.graphics.BitmapFactory")
        array = _jbyte_array(self._data)
        self._bm = factory.decodeByteArray(array, 0, len(array))
        return self._bm

    def _encode(self, fmt, quality):
        from java import jclass
        bitmap = self._bitmap()
        if bitmap is None:
            raise OSError("手机端没有可用的解码器")
        target = "JPEG" if fmt in (None, "JPEG") else str(fmt).upper()
        formats = jclass("android.graphics.Bitmap$CompressFormat")
        stream_class = jclass("java.io.ByteArrayOutputStream")
        stream = stream_class()
        codec = {"JPEG": formats.JPEG, "PNG": formats.PNG, "WEBP": formats.WEBP}.get(target)
        if codec is None:
            raise OSError(f"手机端不支持写出 {target}")
        bitmap.compress(codec, max(1, min(100, int(quality or 94))), stream)
        return _jbytes(stream.toByteArray())

    # ---- 兼容接口 ----
    def load(self):
        self._bitmap()
        return None

    def verify(self):
        if not self.width or not self.height:
            raise UnidentifiedImageError("图片尺寸无效")
        return None

    def convert(self, _mode="RGB"):
        return self

    def crop(self, box):
        left, top, right, bottom = (int(value) for value in box)
        left, top = max(0, left), max(0, top)
        right, bottom = min(self.width, right), min(self.height, bottom)
        if right <= left or bottom <= top:
            raise OSError("裁剪区域为空")
        bitmap = self._bitmap()
        if bitmap is None:
            raise OSError("手机端没有可用的解码器，无法裁剪")
        from java import jclass
        graph = jclass("android.graphics.Bitmap")
        cropped = graph.createBitmap(bitmap, left, top, right - left, bottom - top)
        clone = Image(b"", self.format, (right - left, bottom - top))
        clone._bm = cropped
        clone.mode = self.mode
        return clone

    def thumbnail(self, size, resample=None):
        limit_w, limit_h = size
        if self.width <= limit_w and self.height <= limit_h:
            return None
        ratio = min(limit_w / self.width, limit_h / self.height)
        new_w = max(1, int(self.width * ratio))
        new_h = max(1, int(self.height * ratio))
        bitmap = self._bitmap()
        if bitmap is None:
            raise OSError("手机端没有可用的解码器，无法缩放")
        from java import jclass
        graph = jclass("android.graphics.Bitmap")
        self._bm = graph.createScaledBitmap(bitmap, new_w, new_h, True)
        self.width, self.height = new_w, new_h
        return None

    def save(self, target, format=None, quality=94, **_kwargs):
        if self._bm is not None or (_android() and self._data):
            payload = self._encode(format or self.format, quality)
        elif format and str(format).upper() not in {self.format, "JPEG"}:
            raise OSError("手机端不做图片重编码")
        else:
            payload = self._data
        if hasattr(target, "write"):
            target.write(payload)
        else:
            with _OPEN(target, "wb") as stream:
                stream.write(payload)


def open(source, formats=None, **_kwargs):  # noqa: A001 - 对齐 Pillow 名字
    if hasattr(source, "read"):
        data = source.read()
    else:
        with _OPEN(source, "rb") as stream:
            data = stream.read()
    fmt, size = _detect(data or b"")
    if not fmt or not size:
        raise UnidentifiedImageError("无法识别图片格式")
    if formats and fmt not in formats:
        raise UnidentifiedImageError(f"不支持的图片格式：{fmt}")
    if size[0] * size[1] > 400_000_000:
        raise DecompressionBombError("图片尺寸异常")
    return Image(data, fmt, size)


def new(mode, size, color=None):
    raise OSError("手机端不支持新建画布")


def frombytes(*_args, **_kwargs):
    raise OSError("手机端不支持像素解码")
