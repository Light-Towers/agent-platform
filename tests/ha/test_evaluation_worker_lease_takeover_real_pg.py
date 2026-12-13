"""HA：真实 PostgreSQL 下评测 Worker 租约接管与旧 owner fence 拒绝。"""

from __future__ import annotations

import uuid

import pytest
from agent_server.api import evaluation_service as service


@pytest.mark.asyncio
async def test_evaluation_run_lease_takeover_fences_old_worker(pg_pool, pg_gate):
    """A 持租约 → 过期 → B 接管 → A 的 ownership 检查必须失败。"""
    pg_gate(
        fail_reason="CI 必须提供真实 PG 才能验证评测 Worker 租约接管",
        skip_reason="本地无 PG；HA workflow 覆盖",
    )
    run_id = "ha-eval-" + uuid.uuid4().hex[:12]
    tenant = "ha-eval-tenant"
    await service.create_run(
        id=run_id, tenant_id=tenant, git_commit="ha", config_fingerprint="ha",
        dataset_path="eval/golden.jsonl", policy_version="v1", policy_hash="ha",
        config_version="v1", evaluator_config_version="v1", run_status="PREPARING",
    )
    try:
        assert await service.acquire_run_lease(
            run_id=run_id, tenant_id=tenant, worker_id="worker-A", lease_seconds=1
        ) is True
        assert await service.assert_run_lease(
            run_id=run_id, tenant_id=tenant, worker_id="worker-A"
        ) is True

        async with pg_pool.connection() as conn:
            await conn.execute(
                "UPDATE evaluation_runs SET lease_until=now() - interval '1 second' "
                "WHERE id=%s AND tenant_id=%s",
                (run_id, tenant),
            )
        assert await service.assert_run_lease(
            run_id=run_id, tenant_id=tenant, worker_id="worker-A"
        ) is False

        assert await service.acquire_run_lease(
            run_id=run_id, tenant_id=tenant, worker_id="worker-B", lease_seconds=300
        ) is True
        assert await service.assert_run_lease(
            run_id=run_id, tenant_id=tenant, worker_id="worker-A"
        ) is False
        assert await service.assert_run_lease(
            run_id=run_id, tenant_id=tenant, worker_id="worker-B"
        ) is True
    finally:
        await service.release_run_lease(
            run_id=run_id, tenant_id=tenant, worker_id="worker-B"
        )
