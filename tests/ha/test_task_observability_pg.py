"""任务级可观测性（migration 034）真 PG 验证。

覆盖验收标准 10 的两条实判：
  · 表结构与幂等索引在场（information_schema 直查，不靠 Service 代码兜底）；
  · 同一 (request_id, seq) 重复落库不产生重复行（ON CONFLICT DO NOTHING 真生效），
    跨租户 finish 不得覆盖他人任务（归属谓词真生效）。

门禁语义与 tests/ha 同族：本地无 PG 即 skip、CI（CI=true）无 PG 即 FAIL——
"PG 测试 skipped 但 green" 不得被读成幂等已验证。本机（Windows）psycopg
ProactorEventLoop 不可用属设计内 skip；Linux CI 自动覆盖。
"""

import pytest
from agent_server.api.task_observability import (
    begin_task,
    finish_task,
    get_task,
    get_task_events,
    persist_frame,
)

pytestmark = pytest.mark.requires_pg


def _dump(payload):
    import json

    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


@pytest.mark.asyncio
async def test_task_observability_tables_and_unique_indexes(pg_pool):
    """三表在场 + (request_id, seq) 幂等唯一索引在场。"""
    async with pg_pool.connection() as conn:
        row = await conn.execute(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema = 'public' AND table_name IN "
            "('task_runs', 'task_events', 'task_evidence') ORDER BY table_name"
        )
        tables = {r[0] for r in (await row.fetchall())}
    assert tables == {"task_evidence", "task_events", "task_runs"}, tables

    async with pg_pool.connection() as conn:
        row = await conn.execute(
            "SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint "
            "WHERE conrelid = 'task_events'::regclass AND contype = 'u'"
        )
        uniq_events = await row.fetchall()
        row = await conn.execute(
            "SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint "
            "WHERE conrelid = 'task_evidence'::regclass AND contype = 'u'"
        )
        uniq_evidence = await row.fetchall()
        row = await conn.execute(
            "SELECT indexdef FROM pg_indexes "
            "WHERE tablename = 'task_runs' AND indexdef LIKE '%UNIQUE%'"
        )
        uniq_runs = await row.fetchall()
    assert any("(request_id, seq)" in d for _n, d in uniq_events), uniq_events
    assert any("(request_id, seq)" in d for _n, d in uniq_evidence), uniq_evidence
    assert any("request_id" in d for (d,) in uniq_runs), uniq_runs


@pytest.mark.asyncio
async def test_repeated_frames_do_not_duplicate_rows(pg_pool):
    """同一 (request_id, seq) 重复写入（SSE 重放/重复回调形状）⇒ 仍只有一行。"""
    rid = "obs-pg-idem-00000001"
    try:
        await begin_task(
            pg_pool, request_id=rid, tenant_id="obs-tenant", thread_id="obs-thread",
            session_id="obs-session", user_id="obs-user", question="幂等验证",
        )
        frame = {"type": "status", "text": "第一帧"}
        for _ in range(3):  # 同一 seq 重复三次（模拟重放）
            await persist_frame(
                pg_pool, request_id=rid, tenant_id="obs-tenant", thread_id="obs-thread",
                seq=0, payload=frame,
            )
        async with pg_pool.connection() as conn:
            row = await conn.execute(
                "SELECT count(*) FROM task_events WHERE request_id = %s", (rid,)
            )
            count = (await row.fetchone())[0]
        assert count == 1, f"重复写入产生 {count} 行（幂等被破坏）"

        # 事件读回：payload 反序列化为 dict（与写入同形）
        events = await get_task_events(pg_pool, tenant_id="obs-tenant", request_id=rid)
        assert len(events) == 1 and events[0]["payload"] == frame
    finally:
        async with pg_pool.connection() as conn:
            await conn.execute("DELETE FROM task_events WHERE request_id = %s", (rid,))
            await conn.execute("DELETE FROM task_runs WHERE request_id = %s", (rid,))


@pytest.mark.asyncio
async def test_cross_tenant_finish_cannot_overwrite(pg_pool):
    """归属谓词：另一租户对同一 request_id 的 finish_task 不得改写状态。"""
    rid = "obs-pg-owner-0000001"
    try:
        await begin_task(
            pg_pool, request_id=rid, tenant_id="obs-tenant-a", thread_id="t",
            session_id="s", user_id="u-a", question="归属验证",
        )
        # 错误租户（伪造他人 request_id 归属）→ UPDATE 0 行，状态不被改写
        await finish_task(
            pg_pool, request_id=rid, tenant_id="obs-tenant-b", user_id="u-b",
            status="completed", answer_preview="越权内容",
        )
        got_a = await get_task(pg_pool, tenant_id="obs-tenant-a", user_id="u-a", request_id=rid)
        assert got_a is not None and got_a["status"] == "running"  # 未被覆盖
        got_b = await get_task(pg_pool, tenant_id="obs-tenant-b", user_id="u-b", request_id=rid)
        assert got_b is None  # 跨租户读不到（不泄露存在性）
    finally:
        async with pg_pool.connection() as conn:
            await conn.execute("DELETE FROM task_runs WHERE request_id = %s", (rid,))
