"""Scheduler 容量原子性与终态收敛。"""

from __future__ import annotations

import asyncio

import pytest
from agent_runtime.execution_scheduler import (
    ExecutionPriority,
    ExecutionRequest,
    ExecutionScheduler,
    InMemorySchedulerStore,
    QueueFull,
    QueueStatus,
    SchedulerConfig,
    SchedulerStore,
)


def _req(i: int) -> ExecutionRequest:
    return ExecutionRequest(
        execution_id=f"r{i}", tenant_id="t", session_id=f"s{i}", user_id="u",
        priority=ExecutionPriority.NORMAL,
    )


@pytest.mark.asyncio
async def test_submit_capacity_is_atomic_under_concurrency():
    store = InMemorySchedulerStore()
    scheduler = ExecutionScheduler(store, SchedulerConfig(queue_capacity=2))
    results = await asyncio.gather(
        *(scheduler.submit(_req(i)) for i in range(10)), return_exceptions=True
    )
    assert sum(isinstance(r, QueueFull) for r in results) == 8
    assert await scheduler.queue_depth() == 2


@pytest.mark.asyncio
async def test_enqueue_bounded_contract_fails_closed_for_custom_store():
    class _UnsafeStore(InMemorySchedulerStore):
        enqueue_bounded = SchedulerStore.enqueue_bounded

    scheduler = ExecutionScheduler(_UnsafeStore())
    with pytest.raises(NotImplementedError, match="原子 enqueue_bounded"):
        await scheduler.submit(_req(9))


@pytest.mark.asyncio
async def test_finalize_running_when_local_flag_would_be_false():
    store = InMemorySchedulerStore()
    scheduler = ExecutionScheduler(store)
    await scheduler.submit(_req(1))
    started = await scheduler.try_start("r1")
    assert started is not None and started.status is QueueStatus.RUNNING

    finalized = await scheduler.finalize("r1", QueueStatus.FAILED)
    assert finalized is True
    got = await scheduler.get("r1")
    assert got is not None and got.status is QueueStatus.FAILED


@pytest.mark.asyncio
async def test_finalize_queued_cancels_and_terminal_is_idempotent():
    store = InMemorySchedulerStore()
    scheduler = ExecutionScheduler(store)
    await scheduler.submit(_req(2))
    assert await scheduler.finalize("r2", QueueStatus.FAILED) is True
    got = await scheduler.get("r2")
    assert got is not None and got.status is QueueStatus.CANCELLED
    assert await scheduler.finalize("r2", QueueStatus.COMPLETED) is False
