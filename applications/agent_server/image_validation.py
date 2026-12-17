"""会话图片的权威校验：真实解码 + 像素预算。

魔数只证明文件头，不证明图片能安全解码；本模块用 Pillow 打开、verify、再 load 首帧，
并在解码前检查宽高/总像素/帧数，避免压缩炸弹把成本推迟到 VL 服务。
"""

from __future__ import annotations

import asyncio
import base64
import io
import re
from dataclasses import dataclass

from agent_core.guardrails.errors import AppError
from PIL import Image, UnidentifiedImageError

MAX_IMAGE_PIXELS = 20_000_000
MAX_IMAGE_DIMENSION = 8192
MAX_IMAGE_FRAMES = 200
MAX_IMAGE_DATA_URI_CHARS = 8 * 1024 * 1024
MAX_IMAGE_DECODE_CONCURRENCY = 2
_image_decode_slots = asyncio.Semaphore(MAX_IMAGE_DECODE_CONCURRENCY)
_IMAGE_SLOTS: dict[int, asyncio.Semaphore] = {}

_IMAGE_DATA_URI_RE = re.compile(
    r"^data:image/(?:png|jpeg|webp|gif);base64,[A-Za-z0-9+/]*={0,2}$",
    re.IGNORECASE,
)
_EXT_TO_PIL_FORMAT = {
    "png": "PNG",
    "jpg": "JPEG",
    "jpeg": "JPEG",
    "gif": "GIF",
    "webp": "WEBP",
}
_PIL_FORMAT_TO_EXT = {
    "PNG": "png",
    "JPEG": "jpg",
    "GIF": "gif",
    "WEBP": "webp",
}
_EXT_TO_MIME = {
    "png": "image/png",
    "jpg": "image/jpeg",
    "gif": "image/gif",
    "webp": "image/webp",
}


@dataclass(frozen=True)
class ValidatedImage:
    ext: str
    mime: str
    width: int
    height: int
    frames: int


def is_image_data_uri_shape(value: str, max_chars: int = MAX_IMAGE_DATA_URI_CHARS) -> bool:
    """轻量形状校验：准入前缓存签名可用；不做解码。"""
    return len(value) <= max_chars and _IMAGE_DATA_URI_RE.fullmatch(value) is not None


def _decode_error(detail: str, code: str = "IMAGE_DECODE_FAILED") -> AppError:
    # P8：固定文案，不把 Pillow 异常原文回显给客户端。
    return AppError(415, code, detail)


def validate_image_bytes(
    content: bytes,
    expected_ext: str | None = None,
    *,
    max_pixels: int | None = None,
    max_dimension: int | None = None,
    max_frames: int | None = None,
) -> ValidatedImage:
    """校验图片完整性、类型、尺寸和帧数；失败抛 AppError（固定错误码）。"""
    max_pixels = MAX_IMAGE_PIXELS if max_pixels is None else max_pixels
    max_dimension = MAX_IMAGE_DIMENSION if max_dimension is None else max_dimension
    max_frames = MAX_IMAGE_FRAMES if max_frames is None else max_frames
    if not content:
        raise _decode_error("图片内容为空", "IMAGE_EMPTY")
    try:
        with Image.open(io.BytesIO(content)) as probe:
            fmt = (probe.format or "").upper()
            ext = _PIL_FORMAT_TO_EXT.get(fmt)
            if ext is None:
                raise _decode_error("图片类型不支持")
            if expected_ext:
                expected = expected_ext.lower().lstrip(".")
                if expected == "jpeg":
                    expected = "jpg"
                if ext != expected:
                    raise _decode_error("图片内容与声明类型不一致", "IMAGE_CONTENT_MISMATCH")
            width, height = probe.size
            frames = int(getattr(probe, "n_frames", 1) or 1)
            if width <= 0 or height <= 0:
                raise _decode_error("图片尺寸无效")
            if width > max_dimension or height > max_dimension:
                raise _decode_error("图片尺寸超过上限", "IMAGE_DIMENSION_EXCEEDED")
            if width * height > max_pixels:
                raise _decode_error("图片像素规模超过上限", "IMAGE_PIXELS_EXCEEDED")
            if frames > max_frames:
                raise _decode_error("图片帧数超过上限", "IMAGE_FRAMES_EXCEEDED")
            probe.verify()
    except AppError:
        raise
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError) as exc:
        raise _decode_error("图片解码失败或文件已损坏") from exc

    # verify() 会关闭内部状态；重新打开并实际加载首帧，确保不是只通过头部检查。
    try:
        with Image.open(io.BytesIO(content)) as image:
            image.seek(0)
            image.load()
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError) as exc:
        raise _decode_error("图片解码失败或文件已损坏") from exc

    return ValidatedImage(ext=ext, mime=_EXT_TO_MIME[ext], width=width, height=height, frames=frames)


def validate_image_data_uri(
    value: str,
    *,
    max_chars: int | None = None,
    max_pixels: int | None = None,
    max_dimension: int | None = None,
    max_frames: int | None = None,
) -> ValidatedImage:
    """严格校验 Data URI：先形状、再 Base64、最后真实图片内容。"""
    max_chars = MAX_IMAGE_DATA_URI_CHARS if max_chars is None else max_chars
    if not is_image_data_uri_shape(value, max_chars=max_chars):
        raise _decode_error("图片 Data URI 格式不合法")
    ext = value.split(",", 1)[0].split("/", 1)[1].split(";", 1)[0].lower()
    encoded = value.split(",", 1)[1]
    try:
        raw = base64.b64decode(encoded, validate=True)
    except (ValueError, base64.binascii.Error) as exc:
        raise _decode_error("图片 Base64 编码不合法") from exc
    return validate_image_bytes(
        raw, expected_ext=ext, max_pixels=max_pixels,
        max_dimension=max_dimension, max_frames=max_frames,
    )


def _slots_for(limit: int) -> asyncio.Semaphore:
    """按并发上限缓存 Semaphore；默认仍复用模块实例，兼容既有 monkeypatch。"""
    if limit == MAX_IMAGE_DECODE_CONCURRENCY:
        return _image_decode_slots
    slots = _IMAGE_SLOTS.setdefault(limit, asyncio.Semaphore(limit))
    return slots


async def validate_image_bytes_async(
    content: bytes,
    expected_ext: str | None = None,
    *,
    max_pixels: int | None = None,
    max_dimension: int | None = None,
    max_frames: int | None = None,
    concurrency: int = MAX_IMAGE_DECODE_CONCURRENCY,
) -> ValidatedImage:
    """线程池 + 并发上限执行图片解码，避免阻塞事件循环和并发内存峰值。"""
    async with _slots_for(concurrency):
        return await asyncio.to_thread(
            validate_image_bytes, content, expected_ext,
            max_pixels=max_pixels, max_dimension=max_dimension, max_frames=max_frames,
        )


async def validate_image_data_uri_async(value: str, **budgets) -> ValidatedImage:
    """Data URI 的异步校验入口（先做零成本形状判断，再进有界线程池）。

    `concurrency` 只属于异步包装层（Semaphore），不得透传给同步校验函数，
    否则会变成 TypeError 并击穿图片校验的 AppError 降级边界。
    """
    if not is_image_data_uri_shape(value, max_chars=budgets.get("max_chars") or MAX_IMAGE_DATA_URI_CHARS):
        raise _decode_error("图片 Data URI 格式不合法")
    sync_budgets = dict(budgets)
    concurrency = sync_budgets.pop("concurrency", MAX_IMAGE_DECODE_CONCURRENCY)
    async with _slots_for(concurrency):
        return await asyncio.to_thread(validate_image_data_uri, value, **sync_budgets)
