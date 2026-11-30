# -*- coding: utf-8 -*-
"""lifespan 后台池自愈任务用例（2026-11-30 502 长期防复发）。"""

import asyncio

import pytest
from nl2sql_service.api.dependencies import _pool_heal_loop


async def test_pool_heal_loop_calls_heal_periodically(monkeypatch):
    calls = []

    async def fake_heal(pool, *, min_size, max_size):
        calls.append(pool)
        return {"action": "none"}

    monkeypatch.setattr("agent_runtime.pool_factory.heal_pool", fake_heal)
    # 用极短 interval，跑几个周期后取消
    task = asyncio.create_task(_pool_heal_loop({"meta": "p1", "dw": "p2"}, interval_s=0.01))
    await asyncio.sleep(0.08)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert len(calls) >= 4, f"应周期性调用 heal，实得 {len(calls)}"
    assert "p1" in calls and "p2" in calls


async def test_pool_heal_loop_cancel_exits_cleanly(monkeypatch):
    """取消必须干净退出（yield 后收尾逻辑依赖此）。"""
    async def fake_heal(pool, *, min_size, max_size):
        return {"action": "none"}

    monkeypatch.setattr("agent_runtime.pool_factory.heal_pool", fake_heal)
    task = asyncio.create_task(_pool_heal_loop({}, interval_s=0.01))
    await asyncio.sleep(0.03)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
