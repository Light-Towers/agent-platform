"""评测心跳与后台任务的失租收尾。"""

from __future__ import annotations

import asyncio

import pytest
from agent_server.api import evaluation_router as router
from agent_server.evaluation.orchestrator import RunSpec, WorkerLeaseLost


@pytest.mark.asyncio
async def test_heartbeat_false_sets_lease_lost(monkeypatch):
    async def _renew(**_kwargs):
        return False

    monkeypatch.setattr(router.service, "renew_run_lease", _renew)
    monkeypatch.setattr(router, "_LEASE_HEARTBEAT_SECONDS", 0.01)
    lost = asyncio.Event()
    await asyncio.wait_for(
        router._renew_lease(
            run_id="r1", tenant="t", worker_id="w1", lease_lost=lost
        ),
        timeout=0.2,
    )
    assert lost.is_set()


@pytest.mark.asyncio
async def test_execute_run_exception_uses_worker_bound_error_writer(monkeypatch):
    calls: list[str] = []

    async def _acquire(**_kwargs):
        return True

    async def _assert_owner(**_kwargs):
        return True

    async def _release(**_kwargs):
        return None

    async def _record(**_kwargs):
        calls.append("worker_error")
        return False

    monkeypatch.setattr(router.service, "acquire_run_lease", _acquire)
    monkeypatch.setattr(router.service, "assert_run_lease", _assert_owner)
    monkeypatch.setattr(router.service, "release_run_lease", _release)
    monkeypatch.setattr(router.service, "record_worker_error_result", _record)
    monkeypatch.setattr(router, "_provider", lambda: object())
    monkeypatch.setattr(router, "load_golden", lambda: [])

    class _Orchestrator:
        def __init__(self, **_kwargs):
            pass

        async def run(self, **_kwargs):
            raise RuntimeError("普通异常")

    monkeypatch.setattr(router, "EvaluationOrchestrator", _Orchestrator)
    spec = RunSpec(
        run_id="r2", tenant_id="t", git_commit="abc", config_fingerprint="x",
        dataset_path="eval/golden.jsonl", policy_path="eval/gate_policy.json",
    )
    await router._execute_run(run_id="r2", tenant="t", spec=spec)
    assert calls == ["worker_error"]


@pytest.mark.asyncio
async def test_execute_run_does_not_write_error_after_lease_lost(monkeypatch):
    writes: list[str] = []

    async def _acquire(**_kwargs):
        return True

    async def _assert_owner(**_kwargs):
        return False

    async def _release(**_kwargs):
        return None

    async def _update_status(*_args, **_kwargs):
        writes.append("status")

    async def _save_gate(**_kwargs):
        writes.append("gate")

    monkeypatch.setattr(router.service, "acquire_run_lease", _acquire)
    monkeypatch.setattr(router.service, "assert_run_lease", _assert_owner)
    monkeypatch.setattr(router.service, "release_run_lease", _release)
    monkeypatch.setattr(router.service, "update_run_status", _update_status)
    monkeypatch.setattr(router.service, "save_gate_result", _save_gate)
    monkeypatch.setattr(router, "_provider", lambda: object())
    monkeypatch.setattr(router, "load_golden", lambda: [])

    class _Orchestrator:
        def __init__(self, **_kwargs):
            pass

        async def run(self, **_kwargs):
            raise WorkerLeaseLost("lost")

    monkeypatch.setattr(router, "EvaluationOrchestrator", _Orchestrator)
    spec = RunSpec(
        run_id="r1", tenant_id="t", git_commit="abc", config_fingerprint="x",
        dataset_path="eval/golden.jsonl", policy_path="eval/gate_policy.json",
    )
    await router._execute_run(run_id="r1", tenant="t", spec=spec)
    assert writes == []
