# -*- coding: utf-8 -*-
"""会话上传图片的存储层（PG bytea，plan-image-qa-fullstack §刀3）。

agent_server 三副本无共享本地盘 ⇒ 图片存共享 PG（chat_images 表，migration 022）。
ref 不透明（不含集群内 host），读取时服务端断言 tenant 与 ref 前缀一致（租户隔离）。
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from agent_runtime.db import get_pool

from agent_server.config import get_settings

_ALLOWED_TYPES = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp", "image/gif": "gif"}
# 历史上传曾把 jpg 直接拼成 image/jpg；读取时归一化为标准 MIME，避免旧附件仍返回非标类型。
_LEGACY_CONTENT_TYPES = {"image/jpg": "image/jpeg"}


def make_ref(tenant_id: str, session_id: str, ext: str) -> str:
    """不透明引用，首段是租户（读取时校验），不含 host/端口。"""
    return f"chat-images/{tenant_id}/{session_id}/{uuid.uuid4().hex}.{ext}"


def ext_for_content_type(content_type: str) -> str | None:
    return _ALLOWED_TYPES.get(content_type.split(";")[0].strip().lower())


async def save_image(ref: str, tenant_id: str, session_id: str, content: bytes, content_type: str) -> None:
    pool = get_pool()
    if pool is None:
        raise RuntimeError("chat_images: 数据库未配置")
    async with pool.connection() as conn:
        # psycopg3：%s 占位符 + 参数作为单个元组（不是 asyncpg 的 $1 散参数）
        await conn.execute(
            "INSERT INTO chat_images (ref, tenant_id, session_id, content, content_type, byte_size) "
            "VALUES (%s, %s, %s, %s, %s, %s)",
            (ref, tenant_id, session_id, content, content_type, len(content)),
        )


async def get_image(
    ref: str, tenant_id: str, session_id: str | None = None
) -> tuple[bytes, str] | None:
    """按 ref 取图；tenant（及给定 session）不匹配返回 None。"""
    if not ref.startswith(f"chat-images/{tenant_id}/"):
        return None
    pool = get_pool()
    if pool is None:
        return None
    sql = "SELECT content, content_type FROM chat_images WHERE ref=%s AND tenant_id=%s"
    params: tuple = (ref, tenant_id)
    if session_id is not None:
        sql += " AND session_id=%s"
        params = (ref, tenant_id, session_id)
    async with pool.connection() as conn:
        # psycopg3：execute 返回 cursor，再 fetchone（无 asyncpg 的 fetchrow）
        cur = await conn.execute(sql, params)
        row = await cur.fetchone()
    if row is None:
        return None
    content_type = str(row[1] or "")
    return bytes(row[0]), _LEGACY_CONTENT_TYPES.get(content_type.lower(), content_type)


async def get_image_metadata(
    ref: str, tenant_id: str, session_id: str | None = None
) -> tuple[str, str] | None:
    """只取 content_type/name，不读 bytea：返回 (mime, name)。"""
    if not ref.startswith(f"chat-images/{tenant_id}/"):
        return None
    pool = get_pool()
    if pool is None:
        return None
    sql = "SELECT content_type FROM chat_images WHERE ref=%s AND tenant_id=%s"
    params: tuple = (ref, tenant_id)
    if session_id is not None:
        sql += " AND session_id=%s"
        params = (ref, tenant_id, session_id)
    async with pool.connection() as conn:
        cur = await conn.execute(sql, params)
        row = await cur.fetchone()
    if row is None:
        return None
    mime = str(row[0] or "")
    return _LEGACY_CONTENT_TYPES.get(mime.lower(), mime), ""


async def _delete_expired_with_conn(conn) -> int:
    cutoff = datetime.now(UTC) - timedelta(days=get_settings().chat_image_ttl_days)
    cur = await conn.execute("DELETE FROM chat_images WHERE created_at < %s", (cutoff,))
    return cur.rowcount  # psycopg3：删除条数在 cursor.rowcount（无 asyncpg 的 fetchval）


async def delete_expired(connection=None) -> int:
    """清理超过 TTL 的图片；可复用外部连接，以便与 TTL 分布式锁同一事务。"""
    if connection is not None:
        return await _delete_expired_with_conn(connection)
    pool = get_pool()
    if pool is None:
        return 0
    async with pool.connection() as conn:
        return await _delete_expired_with_conn(conn)
