"""Evaluation Orchestrator：把黄金集 → 真实执行 → 评分 → 落库 → 门禁串成一次 Run。

不自建调度器：case 并发由 Langfuse SDK Runner 控制（max_concurrency=1）；
本模块只负责 Run 状态、快照固化与结果汇编。
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping

from agent_server.evaluation.execution import AgentExecutionAdapter, EvaluationContext
from agent_server.evaluation.gate import decide
from agent_server.evaluation.policy import GatePolicy, load_policy
from agent_server.evaluation.provider import EvaluationProvider

PolicyLoader = Callable[[str | Path], tuple[GatePolicy, str]]


@dataclass(frozen=True)
class RunSpec:
    run_id: str
    tenant_id: str
    git_commit: str
    config_fingerprint: str
    dataset_path: str
    policy_path: str


def snapshot(items: list[Mapping[str, Any]]) -> dict[str, Any]:
    """固化样本清单与内容摘要；评估期间不再重读工作区文件。"""
    canonical = json.dumps(list(items), ensure_ascii=False, sort_keys=True)
    ids = [str(item["id"]) for item in items]
    return {
        "dataset_sha256": hashlib.sha256(canonical.encode("utf-8")).hexdigest(),
        "case_count": len(items),
        "case_order_hash": hashlib.sha256("|".join(ids).encode("utf-8")).hexdigest()[:16],
        "schema_version": "golden.v1",
        "parser_version": "orchestrator.v1",
    }


class EvaluationOrchestrator:
    def __init__(
        self,
        *,
        provider: EvaluationProvider,
        execution_adapter: AgentExecutionAdapter,
        policy_loader: PolicyLoader = load_policy,
        service: Any | None = None,
    ) -> None:
        self._provider = provider
        self._execution = execution_adapter
        self._policy_loader = policy_loader
        self._service = service

    def _svc(self):
        if self._service is not None:
            return self._service
        from agent_server.api import evaluation_service

        return evaluation_service

    async def run(self, *, items: list[Mapping[str, Any]], spec: RunSpec) -> dict[str, Any]:
        if not items:
            raise ValueError("黄金集为空，拒绝创建评估 Run")
        snap = snapshot(items)
        policy, policy_hash = self._policy_loader(spec.policy_path)
        svc = self._svc()
        run_started_at = datetime.now(timezone.utc)

        await svc.create_run(
            id=spec.run_id,
            tenant_id=spec.tenant_id,
            git_commit=spec.git_commit,
            config_fingerprint=spec.config_fingerprint,
            dataset_path=spec.dataset_path,
            policy_version=policy.version,
            policy_hash=policy_hash,
            **snap,
        )

        cases: list[dict[str, Any]] = []

        async def task(*, item, **kwargs):
            case_id = _case_id(item)
            context = EvaluationContext(
                run_id=spec.run_id, case_id=case_id, tenant_id=spec.tenant_id
            )
            result = await self._execution.execute(
                question=_question(item), context=context
            )
            cases.append(
                {
                    "case_id": case_id,
                    "case_status": "success" if result.status == "success" else "error",
                    "error_code": result.error_code or "",
                    "execution_id": result.execution_id or "",
                    "trace_id": result.trace_id or "",
                    "latency_ms": result.metrics.get("latency_ms", 0.0),
                    "output": {
                        "answer": result.output.get("answer", ""),
                        "route": result.route,
                        "error": result.output.get("error", ""),
                    },
                    "forensic": result.forensic,
                }
            )
            return {
                "answer": result.output.get("answer", ""),
                "route": result.route,
                "error_code": result.error_code,
            }

        def evaluator(*, input, output, expected_output, metadata, **kwargs):
            matched = output.get("route") == expected_output
            return {
                "name": "route_accuracy",
                "value": 1.0 if matched else 0.0,
                "metadata": {"evaluation_run_id": spec.run_id, "evaluation_case_id": str(input.get("id", ""))},
            }

        data = [
            {
                "input": {"id": str(item["id"]), "question": item["question"]},
                "expected_output": item["expected_capability"],
                "metadata": {"case_id": str(item["id"])},
            }
            for item in items
        ]
        experiment = await self._provider.run_experiment(
            name=f"eval-{spec.run_id}",
            run_name=spec.run_id,
            data=data,
            task=task,
            evaluators=[evaluator],
            metadata={"evaluation_run_id": spec.run_id, "tenant_id": spec.tenant_id},
            max_concurrency=1,
        )
        await svc.update_run_external_ids(
            spec.run_id,
            experiment_id=experiment.experiment_id,
            experiment_url=experiment.experiment_url or "",
        )

        await svc.update_run_status(spec.run_id, "COMPLETED", completed_at=datetime.now(timezone.utc))
        forensic = next((case["forensic"] for case in reversed(cases) if case.get("forensic")), {})
        await svc.update_run_metadata(
            spec.run_id,
            {
                "git_commit": spec.git_commit,
                "config_fingerprint": spec.config_fingerprint,
                "forensic": forensic,
            },
        )
        case_ids: dict[str, str] = {}
        for case in cases:
            created = await svc.create_case(
                run_id=spec.run_id,
                tenant_id=spec.tenant_id,
                dataset_item_id=case["case_id"],
                execution_id=case["execution_id"],
                trace_id=case["trace_id"],
                case_status=case["case_status"],
                error_code=case["error_code"],
                latency_ms=case["latency_ms"],
                output=case["output"],
            )
            if created:
                case_ids[case["case_id"]] = str(created["id"])

        successful = [case for case in cases if case["case_status"] == "success"]
        accuracy = (
            sum(1 for case in successful if case["output"]["route"] == _expected(items, case["case_id"]))
            / len(successful)
            if successful else 0.0
        )
        scores = {"route_accuracy": accuracy}
        if cases:
            await svc.record_score(
                run_id=spec.run_id,
                case_id=case_ids.get(cases[0]["case_id"], cases[0]["case_id"]),
                tenant_id=spec.tenant_id,
                name="route_accuracy",
                value=accuracy,
                score_id=f"{spec.run_id}-route_accuracy",
                persist_status="PERSISTED",
                metadata={"evaluation_run_id": spec.run_id},
            )

        linked_scores = 0
        linked_traces = 0
        external_scores = await self._provider.find_scores_by_metadata(
            run_id=spec.run_id,
            name="route_accuracy",
            since=run_started_at,
            expected_count=len(cases),
            timeout_seconds=30.0,
        )
        for external_score in external_scores:
            external_case_id = str(external_score.metadata.get("evaluation_case_id", ""))
            internal_case_id = case_ids.get(external_case_id) or (
                case_ids.get(cases[0]["case_id"]) if cases else None
            )
            if internal_case_id is None:
                continue
            await svc.link_langfuse_ids(
                run_id=spec.run_id,
                case_id=internal_case_id,
                trace_id=external_score.trace_id or "",
                langfuse_score_id=external_score.id,
            )
            linked_scores += 1
            if external_score.trace_id:
                linked_traces += 1

        decision = decide(
            policy=policy,
            run_status="COMPLETED",
            cases=[{"case_status": case["case_status"]} for case in cases],
            scores=scores,
        )
        await svc.save_gate_result(
            run_id=spec.run_id,
            tenant_id=spec.tenant_id,
            policy_version=policy.version,
            decision=decision.decision,
            result_detail={"reasons": decision.reasons, "details": decision.details},
        )
        return {
            "evaluation_run_id": spec.run_id,
            "experiment_id": experiment.experiment_id,
            "dataset_sha256": snap["dataset_sha256"],
            "scores": scores,
            "linked_langfuse_scores": linked_scores,
            "linked_langfuse_traces": linked_traces,
            "decision": decision.decision,
        }


def _case_id(item: Mapping[str, Any]) -> str:
    """Langfuse SDK 把整条 dataset item 传给 task，id 在 input 内。"""
    payload = item.get("input") if isinstance(item, Mapping) else None
    if isinstance(payload, Mapping) and "id" in payload:
        return str(payload["id"])
    if isinstance(item, Mapping):
        for key in ("id", "case_id"):
            if key in item:
                return str(item[key])
        metadata = item.get("metadata")
        if isinstance(metadata, Mapping) and "case_id" in metadata:
            return str(metadata["case_id"])
    return "unknown"


def _question(item: Mapping[str, Any]) -> str:
    payload = item.get("input") if isinstance(item, Mapping) else None
    if isinstance(payload, Mapping) and "question" in payload:
        return str(payload["question"])
    if isinstance(item, Mapping) and "question" in item:
        return str(item["question"])
    return ""


def _expected(items: list[Mapping[str, Any]], case_id: str) -> str:
    for item in items:
        if str(item["id"]) == case_id:
            return str(item["expected_capability"])
    return ""
