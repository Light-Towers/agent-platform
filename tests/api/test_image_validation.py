"""图片真实解码、像素预算与 Data URI 严格校验。"""

from __future__ import annotations

import asyncio
import base64
import io

import pytest
from agent_core.guardrails.errors import AppError
from agent_server import image_validation
from agent_server.api import query_router
from PIL import Image


def _image_bytes(fmt: str, size=(2, 2), frames: int = 1) -> bytes:
    image = Image.new("RGB", size, color=(20, 40, 60))
    buf = io.BytesIO()
    if frames <= 1:
        image.save(buf, format=fmt)
        return buf.getvalue()
    images = [image.copy()]
    for i in range(1, frames):
        frame = image.copy()
        frame.putpixel((0, 0), (i, 0, 0))
        images.append(frame)
    images[0].save(buf, format=fmt, save_all=True, append_images=images[1:], loop=0)
    return buf.getvalue()


def test_real_formats_validate():
    for fmt, ext in (("PNG", "png"), ("JPEG", "jpg"), ("WEBP", "webp"), ("GIF", "gif")):
        got = image_validation.validate_image_bytes(_image_bytes(fmt), expected_ext=ext)
        assert got.ext == ext
        assert got.width == 2 and got.height == 2


def test_corrupt_image_rejected():
    raw = _image_bytes("PNG")[:-8]
    with pytest.raises(AppError) as exc:
        image_validation.validate_image_bytes(raw, expected_ext="png")
    assert exc.value.code == "IMAGE_DECODE_FAILED"


def test_pixel_budget_rejects_before_decode(monkeypatch):
    monkeypatch.setattr(image_validation, "MAX_IMAGE_PIXELS", 3)
    with pytest.raises(AppError) as exc:
        image_validation.validate_image_bytes(_image_bytes("PNG", size=(4, 4)), "png")
    assert exc.value.code == "IMAGE_PIXELS_EXCEEDED"


def test_gif_frame_budget(monkeypatch):
    monkeypatch.setattr(image_validation, "MAX_IMAGE_FRAMES", 2)
    with pytest.raises(AppError) as exc:
        image_validation.validate_image_bytes(_image_bytes("GIF", frames=3), "gif")
    assert exc.value.code == "IMAGE_FRAMES_EXCEEDED"


@pytest.mark.asyncio
async def test_async_image_decode_bounded(monkeypatch):
    from agent_server import image_validation

    active = 0
    peak = 0

    def _validate(_content, _ext=None, **_kwargs):
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        import time

        time.sleep(0.02)
        active -= 1
        return object()

    monkeypatch.setattr(image_validation, "validate_image_bytes", _validate)
    monkeypatch.setattr(image_validation, "_image_decode_slots", asyncio.Semaphore(2))
    await asyncio.gather(*(
        image_validation.validate_image_bytes_async(b"x", "png") for _ in range(6)
    ))
    assert peak <= 2


@pytest.mark.asyncio
async def test_async_data_uri_accepts_concurrency_budget():
    real = "data:image/png;base64," + base64.b64encode(_image_bytes("PNG")).decode()
    got = await image_validation.validate_image_data_uri_async(real, concurrency=2)
    assert got.ext == "png"


@pytest.mark.asyncio
async def test_async_data_uri_rejects_bad_base64_with_app_error():
    with pytest.raises(AppError) as exc:
        await image_validation.validate_image_data_uri_async(
            "data:image/png;base64,AAAA!", concurrency=2
        )
    assert exc.value.code == "IMAGE_DECODE_FAILED"


def test_data_uri_strict_base64_and_real_decode():
    real = "data:image/png;base64," + base64.b64encode(_image_bytes("PNG")).decode()
    assert query_router._is_allowed_image_data_uri(real)
    assert image_validation.validate_image_data_uri(real).ext == "png"

    bad = "data:image/png;base64,AAAA!"
    assert not query_router._is_allowed_image_data_uri(bad)
    with pytest.raises(AppError):
        image_validation.validate_image_data_uri(bad)

    fake = "data:image/png;base64," + base64.b64encode(b"\x89PNG\r\n\x1a\nnope").decode()
    with pytest.raises(AppError):
        image_validation.validate_image_data_uri(fake)
