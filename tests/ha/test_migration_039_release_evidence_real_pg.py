"""039 Release Assurance 事实不可变迁移——真实 PostgreSQL 集成测试。

覆盖审查 P1-5 要求的六项：
1. 从 028/031 升级到 039（runner 全链）；
2. 删除 Gate 时，Evidence/Approval 不被级联删除；
3. 删除 Release 时，Audit/Deployment 不被级联删除；
4. 终态 Gate 禁止 UPDATE/DELETE；完成态 Run 的 Case 禁止 UPDATE/DELETE；
5. Down 后 FK 恢复 CASCADE；
6. 再次 Up 正常执行且幂等。

脚本含 $$...$$ 的 DO/函数体，必须整脚本一次 execute（不能用 split(';')）。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import pytest
import pytest_asyncio

pytestmark = pytest.mark.requires_pg

MIGRATIONS = Path(__file__).resolve().parents[2] / "packages/agent-runtime/agent_runtime/migrations"
PG_URL = os.environ.get(
    "AGENT_PLATFORM_PG_URL",
    "postgresql://agent:agent_platform_dev@localhost:5433/agent_platform",
)
SCRATCH_DB = "agent_platform_mig039_selftest"


def _scratch_url(url: str) -> str:
    parts = urlsplit(url.strip())
    return urlunsplit(parts._replace(path=f"/{SCRATCH_DB}"))


@pytest_asyncio.fixture()
async def scratch_pool(pg_gate):
    """一次性 scratch 库连接池（与 test_migrations_real_pg.py 同配置，独立库名）。"""
    import psycopg
    from agent_runtime.db import ensure_extensions
    from pgvector.psycopg import register_vector_async
    from psycopg_pool import AsyncConnectionPool

    if sys.platform == "win32":
        pg_gate(
            fail_reason="Windows CI 不支持 HA 测试（psycopg ProactorEventLoop）",
            skip_reason="Windows 本地跳过（psycopg ProactorEventLoop），由 Linux CI 覆盖",
        )
    created = False
    try:
        try:
            async with await psycopg.AsyncConnection.connect(PG_URL, autocommit=True) as conn:
                await conn.execute(f'DROP DATABASE IF EXISTS "{SCRATCH_DB}" WITH (FORCE)')
                await conn.execute(f'CREATE DATABASE "{SCRATCH_DB}"')
            created = True
        except Exception as exc:  # noqa: BLE001
            pg_gate(
                fail_reason=f"CI 必须提供 PostgreSQL，039 迁移测试建库失败 [{type(exc).__name__}]：{exc}",
                skip_reason=f"本地无可用 PostgreSQL（039 迁移测试）[{type(exc).__name__}]：{exc}",
            )
        url = _scratch_url(PG_URL)
        await ensure_extensions(url)
        pool = AsyncConnectionPool(
            conninfo=url, min_size=1, max_size=2,
            kwargs={"autocommit": True}, configure=register_vector_async, open=False,
        )
        await pool.open(wait=True)
        try:
            yield pool
        finally:
            await pool.close()
    finally:
        if created:
            async with await psycopg.AsyncConnection.connect(PG_URL, autocommit=True) as conn:
                await conn.execute(f'DROP DATABASE IF EXISTS "{SCRATCH_DB}" WITH (FORCE)')


async def _exec_script(pool, sql: str) -> None:
    async with pool.connection() as conn:
        await conn.execute(sql)


async def _scalar(pool, sql: str, params: tuple = ()):
    async with pool.connection() as conn:
        row = await (await conn.execute(sql, params)).fetchone()
    return row[0] if row else None


async def _insert_fixture_rows(pool) -> None:
    """插入最小可删除链路：Gate → Evidence/Approval；Release → Deployment/Audit。"""
    await _exec_script(pool, """
        INSERT INTO evaluation_runs (id, tenant_id, run_status)
            VALUES ('run-039', 't1', 'RUNNING')
            ON CONFLICT DO NOTHING;
        INSERT INTO evaluation_cases (id, tenant_id, run_id, dataset_item_id, case_status)
            VALUES ('case-039', 't1', 'run-039', 'item-1', 'ok')
            ON CONFLICT DO NOTHING;
        INSERT INTO release_gates (id, tenant_id, release_id, profile, decision)
            VALUES ('gate-039', 't1', 'rel-039', 'router_quality_profile', 'PASS')
            ON CONFLICT DO NOTHING;
        INSERT INTO release_gate_evidence
            (id, tenant_id, gate_id, evidence_type, evidence_table, evidence_id, evidence_hash)
            VALUES ('evi-039', 't1', 'gate-039', 'POLICY', 'policy', 'h', 'h')
            ON CONFLICT DO NOTHING;
        INSERT INTO quality_approvals
            (id, tenant_id, gate_id, actor, state, reason, evidence_hash)
            VALUES ('apr-039', 't1', 'gate-039', 'admin', 'APPROVED', 'ok', 'h')
            ON CONFLICT DO NOTHING;
        INSERT INTO release_artifacts (id, tenant_id, release_id, git_rev, image_digest, config_version, artifact_hash)
            VALUES ('art-039', 't1', 'rel-039', 'g', 'sha256:i', 'c', 'ah-039')
            ON CONFLICT DO NOTHING;
        INSERT INTO releases (id, tenant_id, release_id, environment, status, artifact_id, gate_id)
            VALUES ('rel-039', 't1', 'rel-039', 'staging', 'AUTHORIZED', 'art-039', 'gate-039')
            ON CONFLICT DO NOTHING;
        INSERT INTO release_deployments
            (id, tenant_id, release_id, deployment_id, kind, status, environment)
            VALUES ('dep-039', 't1', 'rel-039', 'd-039', 'DEPLOY', 'INTENTED', 'staging')
            ON CONFLICT DO NOTHING;
        INSERT INTO release_audit_events
            (id, tenant_id, release_id, environment, event_type, actor, payload_hash)
            VALUES ('aud-039', 't1', 'rel-039', 'staging', 'RELEASE_VALIDATED', 'admin', 'h')
            ON CONFLICT DO NOTHING;
    """)


async def test_v39_up_down_up_on_real_pg(scratch_pool, pg_gate):
    """039 up/down/up 在真实 PG 上的行为验证（Windows 本地 skip，CI 必须跑）。"""
    from agent_runtime.migrations import runner

    if sys.platform == "win32":
        pg_gate(
            fail_reason="Windows CI 不支持 HA 测试（psycopg ProactorEventLoop）",
            skip_reason="Windows 本地跳过（psycopg ProactorEventLoop），由 Linux CI 覆盖",
        )

    await runner.run_migrations(scratch_pool)  # 1) 全链升级到 039
    up_sql = (MIGRATIONS / "039_release_evidence_immutable.up.sql").read_text(encoding="utf-8")
    down_sql = (MIGRATIONS / "039_release_evidence_immutable.down.sql").read_text(encoding="utf-8")

    await _insert_fixture_rows(scratch_pool)

    # 2) 删除 Gate 被 RESTRICT 阻止，Evidence/Approval 保留
    with pytest.raises(Exception):
        await _exec_script(scratch_pool, "DELETE FROM release_gates WHERE id='gate-039'")
    assert await _scalar(scratch_pool, "SELECT count(*) FROM release_gate_evidence WHERE id='evi-039'") == 1
    assert await _scalar(scratch_pool, "SELECT count(*) FROM quality_approvals WHERE id='apr-039'") == 1

    # 3) 删除 Release 被 RESTRICT 阻止，Audit/Deployment 保留
    with pytest.raises(Exception):
        await _exec_script(scratch_pool, "DELETE FROM releases WHERE id='rel-039'")
    assert await _scalar(scratch_pool, "SELECT count(*) FROM release_audit_events WHERE id='aud-039'") == 1
    assert await _scalar(scratch_pool, "SELECT count(*) FROM release_deployments WHERE id='dep-039'") == 1

    # 4) 终态 Gate 禁止 UPDATE/DELETE；Run 完成后 Case 禁止 INSERT/UPDATE/DELETE
    with pytest.raises(Exception):
        await _exec_script(scratch_pool, "UPDATE release_gates SET decision='FAIL' WHERE id='gate-039'")
    with pytest.raises(Exception):
        await _exec_script(scratch_pool, "DELETE FROM release_gates WHERE id='gate-039'")

    # 新反例 1：COMPLETED Run → INSERT 新 Case 必须拒绝
    await _exec_script(scratch_pool, "UPDATE evaluation_runs SET run_status='COMPLETED' WHERE id='run-039'")
    with pytest.raises(Exception):
        await _exec_script(scratch_pool, """
            INSERT INTO evaluation_cases (id, tenant_id, run_id, dataset_item_id, case_status)
            VALUES ('case-039-injected', 't1', 'run-039', 'item-2', 'ok')
        """)
    # 新反例 2：COMPLETED Run → UPDATE metadata_snapshot（身份字段）必须拒绝
    with pytest.raises(Exception):
        await _exec_script(scratch_pool, """
            UPDATE evaluation_runs SET metadata_snapshot='{"expected_case_ids":["evil"]}'::jsonb
            WHERE id='run-039'
        """)
    # run_status/completed_at 等运行时字段仍可更新（不得误伤状态机）
    await _exec_script(
        scratch_pool,
        "UPDATE evaluation_runs SET completed_at=now() WHERE id='run-039'",
    )

    with pytest.raises(Exception):
        await _exec_script(scratch_pool, "UPDATE evaluation_cases SET case_status='error' WHERE id='case-039'")
    with pytest.raises(Exception):
        await _exec_script(scratch_pool, "DELETE FROM evaluation_cases WHERE id='case-039'")

    # 部署状态流转仍允许 UPDATE（P0-1 核心修复）
    await _exec_script(
        scratch_pool,
        "UPDATE release_deployments SET status='SUCCEEDED' WHERE id='dep-039'",
    )
    assert await _scalar(
        scratch_pool, "SELECT status FROM release_deployments WHERE id='dep-039'"
    ) == "SUCCEEDED"

    # 5) Down：FK 恢复 CASCADE，触发器移除
    await _exec_script(scratch_pool, down_sql)
    cascade = await _scalar(
        scratch_pool,
        "SELECT count(*) FROM pg_constraint WHERE contype='f' AND confdeltype='c' "
        "AND conrelid::regclass::text IN ('release_audit_events','release_deployments',"
        "'quality_approvals','release_gate_evidence')",
    )
    assert cascade >= 4
    assert await _scalar(
        scratch_pool, "SELECT count(*) FROM pg_trigger WHERE tgname='trg_release_gates_terminal_immutable'"
    ) == 0

    # 6) 再次 Up：正常执行且幂等
    await _exec_script(scratch_pool, up_sql)
    await _exec_script(scratch_pool, up_sql)
    assert await _scalar(
        scratch_pool, "SELECT count(*) FROM pg_trigger WHERE tgname='trg_release_gates_terminal_immutable'"
    ) == 1


async def test_v40_release_artifact_delete_guard_on_real_pg(scratch_pool, pg_gate):
    """040 真 PG 验证：Artifact 不得级联删 Release；Release 状态流转仍允许。"""
    from agent_runtime.migrations import runner

    if sys.platform == "win32":
        pg_gate(
            fail_reason="Windows CI 不支持 HA 测试（psycopg ProactorEventLoop）",
            skip_reason="Windows 本地跳过（psycopg ProactorEventLoop），由 Linux CI 覆盖",
        )

    await runner.run_migrations(scratch_pool)  # 全链到 040
    await _exec_script(scratch_pool, """
        INSERT INTO release_artifacts (id, tenant_id, release_id, git_rev, image_digest, config_version, artifact_hash)
            VALUES ('art-040', 't2', 'rel-040', 'g', 'sha256:i', 'c', 'ah-040')
            ON CONFLICT DO NOTHING;
        INSERT INTO releases (id, tenant_id, release_id, environment, status, artifact_id, gate_id)
            VALUES ('rel-040', 't2', 'rel-040', 'staging', 'DRAFT', 'art-040', 'gate-040')
            ON CONFLICT DO NOTHING;
    """)

    # Artifact 删除被 RESTRICT 拒绝，Release 仍在
    with pytest.raises(Exception):
        await _exec_script(scratch_pool, "DELETE FROM release_artifacts WHERE id='art-040'")
    assert await _scalar(scratch_pool, "SELECT count(*) FROM releases WHERE id='rel-040'") == 1

    # Release 直接 DELETE 被触发器拒绝；状态 UPDATE 仍允许
    with pytest.raises(Exception):
        await _exec_script(scratch_pool, "DELETE FROM releases WHERE id='rel-040'")
    await _exec_script(scratch_pool, "UPDATE releases SET status='READY' WHERE id='rel-040'")
    assert await _scalar(scratch_pool, "SELECT status FROM releases WHERE id='rel-040'") == "READY"

    # down/up 幂等
    up_sql = (MIGRATIONS / "040_release_fact_delete_guard.up.sql").read_text(encoding="utf-8")
    down_sql = (MIGRATIONS / "040_release_fact_delete_guard.down.sql").read_text(encoding="utf-8")
    await _exec_script(scratch_pool, down_sql)
    cascade = await _scalar(
        scratch_pool,
        "SELECT count(*) FROM pg_constraint WHERE contype='f' AND confdeltype='c' "
        "AND conrelid='public.releases'::regclass AND confrelid='public.release_artifacts'::regclass",
    )
    assert cascade == 1
    await _exec_script(scratch_pool, up_sql)
    await _exec_script(scratch_pool, up_sql)
    assert await _scalar(
        scratch_pool, "SELECT count(*) FROM pg_trigger WHERE tgname='trg_releases_no_delete'"
    ) == 1
