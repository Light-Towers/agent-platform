# -*- coding: utf-8 -*-
"""会话内图片上传端点（plan-image-qa-fullstack §刀3）。

与 /kb/uploads 不同：这里只存图到 PG（chat_images），**不触发知识库导入管线**，
不要求 knowledge_id。上传成功返回不透明 image_ref，后续 /query 用 context.images 携带。
"""

from __future__ import annotations

import re

from agent_core.guardrails.errors import AppError
from agent_core.logging import get_logger
from agent_runtime.db import get_pool
from agent_runtime.workspace_registry import asserted_user_id, server_tenant_id
from fastapi import APIRouter, Depends, File, Form, Response, UploadFile

from agent_server import chat_files as _file_store
from agent_server import chat_images as _store
from agent_server.api import sessions_service as _sessions
from agent_server.api.auth import require_feature, verify_api_key
from agent_server.api.import_router import validate_docx_bytes
from agent_server.config import get_settings
from agent_server.image_validation import validate_image_bytes_async

router = APIRouter()
logger = get_logger(__name__)

# 对话文档上传白名单：仅抽文本问答的轻量格式；图片走 /chat/upload-image。
_ALLOWED_FILE_EXTS = {".pdf", ".docx", ".txt", ".md", ".markdown"}
_ALLOWED_FILE_MIMES = {
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".txt": "text/plain",
    ".md": "text/markdown",
    ".markdown": "text/markdown",
}
_SESSION_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
_IMAGE_EXT_TO_MIME = {
    "png": "image/png",
    "jpg": "image/jpeg",
    "gif": "image/gif",
    "webp": "image/webp",
}


def _assert_session_id(session_id: str) -> None:
    """session_id 会进 ref 路径，必须拒绝路径分隔符 / 控制字符 / 超长值。"""
    if not _SESSION_ID_RE.fullmatch(session_id or ""):
        raise AppError(400, "SESSION_ID_INVALID", "session_id 格式不合法")


async def _assert_session_owner(session_id: str, tenant: str) -> None:
    """附件必须属于当前断言用户的会话；无 DB 的开发模式跳过（上传本身也会失败）。"""
    pool = get_pool()
    if pool is None:
        return
    row = await _sessions.get_session(
        pool, session_id, org_id=tenant, user_id=asserted_user_id() or ""
    )
    if row is None:
        raise AppError(404, "SESSION_NOT_FOUND", "会话不存在或无权访问")


def _session_from_ref(ref: str, tenant: str, kind: str) -> str:
    """从 opaque ref 解出 session_id；格式不符返回空串（调用方按无权处理）。"""
    prefix = f"chat-{kind}/{tenant}/"
    if not ref.startswith(prefix):
        return ""
    rest = ref[len(prefix):]
    session_id = rest.split("/", 1)[0] if "/" in rest else ""
    return session_id if _SESSION_ID_RE.fullmatch(session_id) else ""


def _safe_filename(name: str) -> str:
    """保留展示用 basename，去掉路径与控制字符，限制长度。"""
    base = (name or "").replace("\\", "/").rsplit("/", 1)[-1]
    base = "".join(ch for ch in base if ord(ch) >= 32).strip()
    if len(base) > 255:
        raise AppError(400, "FILE_NAME_TOO_LONG", "文件名过长")
    return base or "upload"


async def _read_bounded(file: UploadFile, limit: int, too_large_code: str, too_large_msg: str) -> bytes:
    """有界读取：不允许先无上限读进内存再判断大小。多读 1 字节用于判超限。"""
    content = await file.read(limit + 1)
    if len(content) > limit:
        raise AppError(413, too_large_code, too_large_msg)
    return content


def _image_ext_from_content(content: bytes) -> str | None:
    """按魔数识别图片，防 content-type 伪装。"""
    if content.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if content.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if content.startswith(b"GIF87a") or content.startswith(b"GIF89a"):
        return "gif"
    if len(content) >= 12 and content.startswith(b"RIFF") and content[8:12] == b"WEBP":
        return "webp"
    return None


def _file_ext_from_content(content: bytes, declared_ext: str) -> str | None:
    """按魔数/结构校验文档；text/markdown 只做文本边界校验。"""
    if declared_ext == ".pdf":
        return declared_ext if content.startswith(b"%PDF-") else None
    if declared_ext == ".docx":
        try:
            validate_docx_bytes(content)
        except ValueError:
            return None
        return declared_ext
    if declared_ext in {".txt", ".md", ".markdown"}:
        if b"\x00" in content:
            return None
        try:
            content.decode("utf-8")
        except UnicodeDecodeError:
            return None
        return declared_ext
    return None


@router.post("/chat/upload-image")
async def upload_chat_image(
    file: UploadFile = File(...),
    session_id: str = Form(""),  # multipart 字段；前端 FormData.append('session_id', ...)
    _auth=Depends(verify_api_key),
    _feature=Depends(require_feature("chat.run")),
):
    """上传单张图片，返回 image_ref。鉴权 401 先于 403（与 /query 同口径）。"""
    settings = get_settings()
    tenant = server_tenant_id(settings.default_tenant_id)
    _assert_session_id(session_id)
    await _assert_session_owner(session_id, tenant)
    declared_ext = _store.ext_for_content_type(file.content_type or "")
    if declared_ext is None:
        raise AppError(415, "IMAGE_TYPE_UNSUPPORTED", "仅支持 png/jpeg/webp/gif")
    content = await _read_bounded(
        file, settings.chat_image_max_bytes, "IMAGE_TOO_LARGE", "图片超过大小上限"
    )
    if not content:
        raise AppError(400, "IMAGE_EMPTY", "图片内容为空")
    actual_ext = _image_ext_from_content(content)
    if actual_ext is None or actual_ext != declared_ext:
        raise AppError(415, "IMAGE_CONTENT_MISMATCH", "图片内容与声明类型不一致")
    validated_image = await validate_image_bytes_async(
        content, actual_ext,
        max_pixels=getattr(settings, "image_max_pixels", 20_000_000),
        max_dimension=getattr(settings, "image_max_dimension", 8192),
        max_frames=getattr(settings, "image_max_frames", 200),
        concurrency=getattr(settings, "image_decode_concurrency", 2),
    )
    actual_ext = validated_image.ext
    canonical_type = _IMAGE_EXT_TO_MIME[actual_ext]

    ref = _store.make_ref(tenant, session_id, actual_ext)
    try:
        await _store.save_image(ref, tenant, session_id, content, canonical_type)
    except Exception:  # noqa: BLE001 — 存储故障统一降级为可读错误，异常全貌入日志
        logger.warning("chat image store failed: ref=%s", ref, exc_info=True)
        raise AppError(503, "IMAGE_STORE_FAILED", "图片存储失败")
    return {"image_ref": ref, "name": "", "mime": canonical_type, "kind": "image"}


@router.post("/chat/upload-file")
async def upload_chat_file(
    file: UploadFile = File(...),
    session_id: str = Form(""),
    _auth=Depends(verify_api_key),
    _feature=Depends(require_feature("chat.run")),
):
    """上传单份文档（pdf/docx/txt/md），返回 file_ref。仅抽文本问答，**不入知识库**。
    扩展名白名单 + 内容魔数/结构校验 + 有界读取；鉴权 401 先于 403。"""
    settings = get_settings()
    tenant = server_tenant_id(settings.default_tenant_id)
    _assert_session_id(session_id)
    await _assert_session_owner(session_id, tenant)
    name = _safe_filename(file.filename or "")
    ext = ("." + name.rsplit(".", 1)[-1].lower()) if "." in name else ""
    if ext not in _ALLOWED_FILE_EXTS:
        raise AppError(415, "FILE_TYPE_UNSUPPORTED", "仅支持 pdf / docx / txt / md 文档")
    content = await _read_bounded(
        file, settings.chat_file_max_bytes, "FILE_TOO_LARGE", "文件超过大小上限"
    )
    if not content:
        raise AppError(400, "FILE_EMPTY", "文件内容为空")
    actual_ext = _file_ext_from_content(content, ext)
    if actual_ext is None:
        raise AppError(415, "FILE_CONTENT_MISMATCH", "文件内容与声明类型不一致或已损坏")
    canonical_type = _ALLOWED_FILE_MIMES[actual_ext]

    ref = _file_store.make_ref(tenant, session_id, actual_ext.lstrip("."))
    try:
        await _file_store.save_file(
            ref, tenant, session_id, name, content, canonical_type,
        )
    except Exception:  # noqa: BLE001
        logger.warning("chat file store failed: ref=%s", ref, exc_info=True)
        raise AppError(503, "FILE_STORE_FAILED", "文件存储失败")
    return {"file_ref": ref, "name": name, "mime": canonical_type, "kind": "file"}


@router.get("/chat/image/{ref:path}")
async def get_chat_image(
    ref: str,
    _auth=Depends(verify_api_key),
    _feature=Depends(require_feature("chat.run")),
) -> Response:
    """取回会话内已上传图片字节：按 ref 解出 session 并校验当前用户所有权。"""
    settings = get_settings()
    tenant = server_tenant_id(settings.default_tenant_id)
    session_id = _session_from_ref(ref, tenant, "images")
    if session_id == "":
        raise AppError(404, "IMAGE_NOT_FOUND", "图片不存在或无权访问")
    await _assert_session_owner(session_id, tenant)
    got = await _store.get_image(ref, tenant, session_id=session_id)
    if got is None:
        raise AppError(404, "IMAGE_NOT_FOUND", "图片不存在或无权访问")
    content, content_type = got
    return Response(content=content, media_type=content_type or "image/png")
