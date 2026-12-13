"""P1：评测 Worker 失租后必须停止 Case 与证据写入。"""

from __future__ import annotations

import asyncio

import pytest
from agent_server.evaluation.gate import ROUTER_QUALITY_PROFILE
from agent_server.evaluation.orchestrator import (
    EvaluationOrchestrator,
    RunSpec,
    WorkerLeaseLost,
)
from agent_server.evaluation.policy import GatePolicy
from agent_server.evaluation.provider import ExperimentRef


class _Provider:
    async def run_experiment(self, *, data, task, evaluators, **kwargs):
        for entry in data:
            await task(item=entry)
        return ExperimentRef(experiment_id="exp-1", experiment_url="")

    async def find_scores_by_metadata(self, **_kwargs):
        return []


class _Execution:
    async def execute(self, *, question, context):
        from agent_server.evaluation.execution import ExecutionResult

        return ExecutionResult(
            status="success", output={"answer": "ok"}, route="rag",
            execution_id="e-" + context.case_id, metrics={"latency_ms": 1.0},
        )


class _Service:
    def __init__(self):
        self.writes: list[str] = []

    async def create_run(self, **_fields):
        self.writes.append("create_run")

    async def update_run_fingerprints(self, **_fields):
        return 1

    async def update_run_status(self, _run_id, _status, **_kwargs):
        self.writes.append("status")

    async def update_run_metadata(self, *_args, **_kwargs):
        self.writes.append("metadata")

    async def update_run_external_ids(self, *_args, **_kwargs):
        self.writes.append("external_ids")

    async def update_evidence_status(self, **_kwargs):
        self.writes.append("evidence")

    async def link_langfuse_ids(self, **_kwargs):
        self.writes.append("link")
        return 1

    async def create_case(self, **_fields):
        self.writes.append("case")
        return {"id": "internal"}

    async def record_score(self, **_fields):
        self.writes.append("score")

    async def create_run_metric(self, **_fields):
        self.writes.append("metric")
        return _fields

    async def save_gate_result(self, **_fields):
        self.writes.append("gate")

    async def is_cancel_requested(self, **_kwargs):
        return False

    async def get_baseline(self, **_kwargs):
        return None

    async def list_case_scores(self, **_kwargs):
        return []


def _spec():
    return RunSpec(
        run_id="run-1", tenant_id="t", git_commit="abc", config_fingerprint="x",
        dataset_path="eval/golden.jsonl", policy_path="eval/gate_policy.json",
        profile=ROUTER_QUALITY_PROFILE,
    )


def test_worker_lease_lost_stops_orchestrator_writes():
    service = _Service()
    calls = 0

    async def guard():
        nonlocal calls
        calls += 1
        if calls >= 2:
            raise WorkerLeaseLost("lease lost")

    orchestrator = EvaluationOrchestrator(
        provider=_Provider(), execution_adapter=_Execution(),
        policy_loader=lambda _: (GatePolicy(name="gate", version="1"), "hash"),
        service=service, ownership_guard=guard,
    )
    items = [{"id": "1", "question": "q", "expected_capability": "rag"}]
    with pytest.raises(WorkerLeaseLost):
        asyncio.run(orchestrator.run(items=items, spec=_spec()))
    assert "gate" not in service.writes
    assert "evidence" not in service.writes
    assert "score" not in service.writes
