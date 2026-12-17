"""HA：真实 PostgreSQL 下评测 Worker 租约接管与旧 owner fence 拒绝。"""

from __future__ import annotations

import uuid

import pytest
from agent_server.api import evaluation_service as service


@pytest.mark.asyncio
async def test_evaluation_run_lease_takeover_fences_old_worker(pg_pool):
    """A 持租约 → 过期 → B 接管 → A 的 ownership 检查必须失败。"""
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


@pytest.mark.asyncio
async def test_old_worker_cannot_write_error_after_takeover(pg_pool):
    """A 失租、B 接管后，A 的普通异常收敛路径不得改 Run / 写 Gate。"""
    run_id = "ha-eval-err-" + uuid.uuid4().hex[:12]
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
        async with pg_pool.connection() as conn:
            await conn.execute(
                "UPDATE evaluation_runs SET lease_until=now() - interval '1 second' "
                "WHERE id=%s AND tenant_id=%s",
                (run_id, tenant),
            )
        assert await service.acquire_run_lease(
            run_id=run_id, tenant_id=tenant, worker_id="worker-B", lease_seconds=300
        ) is True

        recorded = await service.record_worker_error_result(
            run_id=run_id, tenant_id=tenant, worker_id="worker-A",
            result_detail={"reasons": ["stale worker error"]},
        )
        assert recorded is False

        run = await service.get_run(run_id=run_id, tenant_id=tenant)
        assert run is not None and run["run_status"] == "PREPARING"
        gate = await service.get_gate(run_id=run_id, tenant_id=tenant)
        assert gate is None
    finally:
        await service.release_run_lease(
            run_id=run_id, tenant_id=tenant, worker_id="worker-B"
        )
