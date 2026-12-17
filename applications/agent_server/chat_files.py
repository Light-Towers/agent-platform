# -*- coding: utf-8 -*-
"""会话内文档上传的存储层（PG bytea），与 chat_images 同形但独立表 chat_files。

ref 不透明、带租户前缀；读取时服务端断言 tenant。对话链路只抽文本喂模型、
**不入知识库**；TTL 复用 CHAT_IMAGE_TTL_DAYS 思路（见 config）。"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from agent_runtime.db import get_pool

from agent_server.config import get_settings


def make_ref(tenant_id: str, session_id: str, ext: str) -> str:
    """不透明引用，首段是租户（读取时校验），不含 host/端口。"""
    return f"chat-files/{tenant_id}/{session_id}/{uuid.uuid4().hex}.{ext}"


async def save_file(
    ref: str, tenant_id: str, session_id: str, name: str,
    content: bytes, content_type: str,
) -> None:
    pool = get_pool()
    if pool is None:
        raise RuntimeError("chat_files: 数据库未配置")
    async with pool.connection() as conn:
        await conn.execute(
            "INSERT INTO chat_files (ref, tenant_id, session_id, name, content, content_type, byte_size) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s)",
            (ref, tenant_id, session_id, name, content, content_type, len(content)),
        )


async def get_file(
    ref: str, tenant_id: str, session_id: str | None = None
) -> tuple[bytes, str, str] | None:
    """按 ref 取文件；tenant（及给定 session）不匹配返回 None。"""
    if not ref.startswith(f"chat-files/{tenant_id}/"):
        return None
    pool = get_pool()
    if pool is None:
        return None
    sql = "SELECT content, content_type, name FROM chat_files WHERE ref=%s AND tenant_id=%s"
    params: tuple = (ref, tenant_id)
    if session_id is not None:
        sql += " AND session_id=%s"
        params = (ref, tenant_id, session_id)
    async with pool.connection() as conn:
        cur = await conn.execute(sql, params)
        row = await cur.fetchone()
    if row is None:
        return None
    return bytes(row[0]), row[1], row[2]


async def get_file_metadata(
    ref: str, tenant_id: str, session_id: str | None = None
) -> tuple[str, str] | None:
    """只取 content_type/name，不读 bytea：返回 (mime, name)。"""
    if not ref.startswith(f"chat-files/{tenant_id}/"):
        return None
    pool = get_pool()
    if pool is None:
        return None
    sql = "SELECT content_type, name FROM chat_files WHERE ref=%s AND tenant_id=%s"
    params: tuple = (ref, tenant_id)
    if session_id is not None:
        sql += " AND session_id=%s"
        params = (ref, tenant_id, session_id)
    async with pool.connection() as conn:
        cur = await conn.execute(sql, params)
        row = await cur.fetchone()
    if row is None:
        return None
    return str(row[0] or ""), str(row[1] or "")


async def _delete_expired_with_conn(conn) -> int:
    cutoff = datetime.now(UTC) - timedelta(days=get_settings().chat_file_ttl_days)
    cur = await conn.execute("DELETE FROM chat_files WHERE created_at < %s", (cutoff,))
    return cur.rowcount


async def delete_expired(connection=None) -> int:
    """清理超过 TTL 的文档附件；可复用外部连接，以便与 TTL 分布式锁同一事务。"""
    if connection is not None:
        return await _delete_expired_with_conn(connection)
    pool = get_pool()
    if pool is None:
        return 0
    async with pool.connection() as conn:
        return await _delete_expired_with_conn(conn)
