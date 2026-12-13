# -*- coding: utf-8 -*-
"""评测端点：创建 Run、列表、详情、样本、分数、门禁决策、baseline 与比较。

租户取服务端断言；能力码 evaluation.view 仅 admin 拥有。创建入口受
`evaluation_enabled` 开关控制；当前部署态为 True（用户明确要求打开），
不是"默认关"的回退值。数据集与策略路径固定为 git 内文件。
P1：POST 真异步返回 202 + run_id；后台 asyncio.Task 持有引用并按 case 边界检查取消/超时。
"""

from __future__ import annotations

import asyncio
import logging
import os
import uuid

from agent_core.guardrails.errors import mask_exception_for_client
from agent_runtime.workspace_registry import server_tenant_id
from fastapi import APIRouter, Depends, HTTPException

from agent_server.api import evaluation_service as service
from agent_server.api.auth import require_feature, verify_api_key
from agent_server.config import get_settings
from agent_server.evaluation.execution import AgentExecutionAdapter
from agent_server.evaluation.gate import INCONCLUSIVE, paired_regression
from agent_server.evaluation.langfuse_adapter import LangfuseProvider
from agent_server.evaluation.orchestrator import (
    EVALUATOR_VERSION,
    METRIC_VERSION,
    UNSUPPORTED_EVALUATION_CAPABILITIES,
    EvaluationOrchestrator,
    RunSpec,
    WorkerLeaseLost,
    snapshot,
)
from agent_server.evaluation.policy import load_policy
from agent_server.evaluation.scoring import load_golden
from agent_server.schemas import EvaluationCompareRequest, EvaluationCreateRequest

router = APIRouter(tags=["evaluation"])
logger = logging.getLogger(__name__)

_ALLOWED_PROFILES = frozenset({"router_quality_profile", "full_agent_profile"})
_TASKS: dict[str, asyncio.Task] = {}
_SEMAPHORE: asyncio.Semaphore | None = None
_LEASE_HEARTBEAT_SECONDS = 60


def _tenant() -> str:
    return server_tenant_id(get_settings().default_tenant_id)


def _semaphore() -> asyncio.Semaphore:
    global _SEMAPHORE
    if _SEMAPHORE is None:
        _SEMAPHORE = asyncio.Semaphore(max(1, get_settings().evaluation_max_concurrency))
    return _SEMAPHORE


def _provider() -> LangfuseProvider:
    settings = get_settings()
    return LangfuseProvider(
        public_key=settings.langfuse_public_key,
        secret_key=settings.langfuse_secret_key,
        host=settings.langfuse_host,
    )


async def _renew_lease(
    *, run_id: str, tenant: str, worker_id: str, lease_lost: asyncio.Event
) -> None:
    while True:
        await asyncio.sleep(_LEASE_HEARTBEAT_SECONDS)
        try:
            renewed = await service.renew_run_lease(
                run_id=run_id, tenant_id=tenant, worker_id=worker_id
            )
        except Exception:  # noqa: BLE001 —— 心跳异常等同失租，禁止旧 owner 继续写
            lease_lost.set()
            logger.error("evaluation lease lost run=%s worker=%s renew-error", run_id, worker_id, exc_info=True)
            return
        if not renewed:
            lease_lost.set()
            logger.error("evaluation lease lost run=%s worker=%s renew=false", run_id, worker_id)
            return


async def _execute_run(*, run_id: str, tenant: str, spec: RunSpec) -> None:
    worker_id = f"{os.getenv('HOSTNAME', 'worker')}:{uuid.uuid4().hex[:8]}"
    if not await service.acquire_run_lease(
        run_id=run_id, tenant_id=tenant, worker_id=worker_id
    ):
        _TASKS.pop(run_id, None)
        return
    lease_lost = asyncio.Event()

    async def _assert_owner() -> None:
        if lease_lost.is_set() or not await service.assert_run_lease(
            run_id=run_id, tenant_id=tenant, worker_id=worker_id
        ):
            lease_lost.set()
            raise WorkerLeaseLost("评测 Worker 已失去执行权")

    heartbeat = asyncio.create_task(
        _renew_lease(
            run_id=run_id, tenant=tenant, worker_id=worker_id, lease_lost=lease_lost
        )
    )
    try:
        async with _semaphore():
            orchestrator = EvaluationOrchestrator(
                provider=_provider(), execution_adapter=AgentExecutionAdapter(),
                ownership_guard=_assert_owner,
            )
            await orchestrator.run(items=load_golden(), spec=spec, create_record=False)
    except WorkerLeaseLost:
        # 旧 owner 失去执行权后不得写 ERROR / Gate；新 owner 或 reclaim 负责终态。
        logger.warning("evaluation worker stopped after lease loss run=%s worker=%s", run_id, worker_id)
    except Exception as exc:  # noqa: BLE001 —— 后台任务必须落结构化 ERROR，不留悬挂 Run
        # 错误收敛也受 lease 约束；失权 worker 不得改 Run 状态或写 Gate。
        recorded = await service.record_worker_error_result(
            run_id=run_id,
            tenant_id=tenant,
            worker_id=worker_id,
            result_detail={
                "reasons": [
                    mask_exception_for_client(
                        exc, context="evaluation background task", message="评测后台任务执行失败"
                    )
                ]
            },
        )
        if not recorded:
            logger.warning(
                "evaluation error result ignored after lease loss run=%s worker=%s",
                run_id, worker_id,
            )
    finally:
        heartbeat.cancel()
        try:
            await heartbeat
        except asyncio.CancelledError:
            pass
        await service.release_run_lease(
            run_id=run_id, tenant_id=tenant, worker_id=worker_id
        )
        _TASKS.pop(run_id, None)


@router.get("/evaluations")
async def list_evaluations(
    limit: int = 50,
    offset: int = 0,
    status: str | None = None,
    keyword: str | None = None,
    _auth=Depends(verify_api_key),
    _feature=Depends(require_feature("evaluation.view")),
):
    tenant = _tenant()
    rows = await service.list_runs(
        tenant_id=tenant, limit=limit, offset=offset, status=status, keyword=keyword
    )
    return {"items": rows, "total": rows.total, "page": offset // max(limit, 1) + 1, "limit": limit}


@router.post("/evaluations/compare")
async def compare_evaluations(
    req: EvaluationCompareRequest,
    _auth=Depends(verify_api_key),
    _feature=Depends(require_feature("evaluation.view")),
):
    tenant = _tenant()
    baseline = req.baseline
    candidate = req.candidate
    base = await service.get_run(run_id=baseline, tenant_id=tenant)
    cand = await service.get_run(run_id=candidate, tenant_id=tenant)
    if base is None or cand is None:
        raise HTTPException(status_code=404, detail="baseline or candidate run not found")

    policy, _ = load_policy("eval/gate_policy.json")
    max_drop = policy.regression.max_drop.get("route_accuracy") if policy.regression.enabled else None

    golden_items = load_golden()
    expected_sha256 = str(snapshot(golden_items)["dataset_sha256"])
    expected_case_ids = {str(item["id"]) for item in golden_items}
    expected_scored_ids = {
        str(item["id"])
        for item in golden_items
        if str(item.get("expected_capability", "")) not in UNSUPPORTED_EVALUATION_CAPABILITIES
    }
    expected_metric_keys = {("route_accuracy", METRIC_VERSION)}

    base_cases = await service.get_cases(run_id=baseline, tenant_id=tenant)
    cand_cases = await service.get_cases(run_id=candidate, tenant_id=tenant)
    base_case_ids = {str(row.get("dataset_item_id") or "") for row in base_cases}
    cand_case_ids = {str(row.get("dataset_item_id") or "") for row in cand_cases}
    base_rows = await service.list_case_scores(run_id=baseline, tenant_id=tenant)
    cand_rows = await service.list_case_scores(run_id=candidate, tenant_id=tenant)

    def score_identity(row):
        return (str(row["case_id"]), str(row["name"]), str(row["metric_version"]))

    base_identities = [score_identity(row) for row in base_rows]
    cand_identities = [score_identity(row) for row in cand_rows]
    base_values = {
        str(row["case_id"]): float(row["value"])
        for row in base_rows if row["name"] == "route_accuracy"
    }
    cand_values = {
        str(row["case_id"]): float(row["value"])
        for row in cand_rows if row["name"] == "route_accuracy"
    }
    base_metric_versions = {(row["name"], row["metric_version"]) for row in base_rows}
    cand_metric_versions = {(row["name"], row["metric_version"]) for row in cand_rows}
    linked_scores_ok = all(
        row.get("langfuse_score_id") and row.get("persist_status") != "PENDING"
        for row in base_rows + cand_rows
    )

    comparable = (
        base.get("dataset_sha256") == expected_sha256
        and cand.get("dataset_sha256") == expected_sha256
        and base.get("evaluator_version") == cand.get("evaluator_version")
        and base.get("profile") == cand.get("profile")
        and base.get("run_status") == "COMPLETED"
        and cand.get("run_status") == "COMPLETED"
        and base.get("evidence_status") == "COMPLETE"
        and cand.get("evidence_status") == "COMPLETE"
        and base_case_ids == cand_case_ids == expected_case_ids
        and set(base_values) == set(cand_values) == expected_scored_ids
        and base_metric_versions == cand_metric_versions == expected_metric_keys
        and len(base_identities) == len(set(base_identities))
        and len(cand_identities) == len(set(cand_identities))
        and linked_scores_ok
        and not any(row.get("case_status") == "error" for row in base_cases + cand_cases)
    )
    if not comparable:
        decision = INCONCLUSIVE
        details = {"reason": "预期样本/必需 Score/指标版本/关联状态或 Run 状态不满足可比性"}
    elif max_drop is None:
        decision = INCONCLUSIVE
        details = {"reason": "回归判定未启用或缺少 route_accuracy max_drop"}
    else:
        case_ids = sorted(base_values.keys())
        decision_obj = paired_regression(
            candidate=[cand_values[case_id] for case_id in case_ids],
            baseline=[base_values[case_id] for case_id in case_ids],
            max_drop=max_drop,
        )
        decision = decision_obj.decision
        details = {**decision_obj.details, "reason": decision_obj.reasons, "max_drop": max_drop}

    compare_result = await service.save_gate_result(
        run_id=candidate,
        tenant_id=tenant,
        policy_version=str(cand.get("policy_version") or ""),
        decision=decision,
        result_type=service.COMPARE_GATE,
        result_detail={
            "comparison": True,
            "baseline_run_id": baseline,
            "candidate_run_id": candidate,
            "comparable": comparable,
            "details": details,
        },
    )
    return {
        "compare_result_id": str(compare_result.get("id") or ""),
        "baseline_run_id": baseline,
        "candidate_run_id": candidate,
        "comparable": comparable,
        "decision": decision,
        "details": details,
    }


@router.post("/evaluations", status_code=202)
async def create_evaluation(
    req: EvaluationCreateRequest,
    _auth=Depends(verify_api_key),
    _feature=Depends(require_feature("evaluation.view")),
):
    settings = get_settings()
    if not settings.evaluation_enabled:
        raise HTTPException(status_code=404, detail="evaluation integration is disabled")
    if not settings.langfuse_enabled:
        raise HTTPException(status_code=503, detail="Langfuse is not configured")
    if not settings.git_rev:
        raise HTTPException(status_code=503, detail="server GIT_REV is unavailable")
    if req.profile not in _ALLOWED_PROFILES:
        raise HTTPException(status_code=400, detail=f"unknown profile: {req.profile}")

    tenant = _tenant()
    run_id = req.run_id or uuid.uuid4().hex
    if run_id in _TASKS:
        raise HTTPException(status_code=409, detail="evaluation run already active")

    items = load_golden()
    snap = snapshot(items)
    spec = RunSpec(
        run_id=run_id,
        tenant_id=tenant,
        git_commit=settings.git_rev,
        config_fingerprint=req.config_fingerprint,
        dataset_path="eval/golden.jsonl",
        policy_path="eval/gate_policy.json",
        profile=req.profile,
        dataset_version=req.dataset_version,
        evaluator_version=EVALUATOR_VERSION,
        agent_version=settings.git_rev,
        image_digest=settings.image_digest,
        timeout_minutes=req.timeout_minutes,
    )
    await service.create_run(
        id=run_id,
        tenant_id=tenant,
        git_commit=spec.git_commit,
        dataset_path=spec.dataset_path,
        profile=spec.profile,
        dataset_version=spec.dataset_version,
        evaluator_version=spec.evaluator_version,
        agent_version=spec.agent_version,
        image_digest=spec.image_digest,
        timeout_minutes=spec.timeout_minutes,
        run_status="CREATED",
        **snap,
    )
    task = asyncio.create_task(_execute_run(run_id=run_id, tenant=tenant, spec=spec))
    _TASKS[run_id] = task
    task.add_done_callback(lambda finished: _TASKS.pop(run_id, None))
    return {"run_id": run_id, "status": "ACCEPTED"}


@router.get("/evaluations/{run_id}")
async def get_evaluation(
    run_id: str,
    _auth=Depends(verify_api_key),
    _feature=Depends(require_feature("evaluation.view")),
):
    row = await service.get_run(run_id=run_id, tenant_id=_tenant())
    if row is None:
        raise HTTPException(status_code=404, detail="evaluation run not found")
    return row


@router.get("/evaluations/{run_id}/cases")
async def get_cases(
    run_id: str,
    case_status: str | None = None,
    _auth=Depends(verify_api_key),
    _feature=Depends(require_feature("evaluation.view")),
):
    rows = await service.get_cases(run_id=run_id, tenant_id=_tenant())
    if case_status:
        rows = [row for row in rows if row.get("case_status") == case_status]
    settings = get_settings()
    provider = None
    if settings.langfuse_enabled:
        try:
            provider = _provider()
        except Exception:  # noqa: BLE001 —— Trace 链接缺失不得让评估详情整体失败
            provider = None
    items = [
        {
            **row,
            "trace_url": provider.get_trace_url(trace_id=row["trace_id"])
            if provider is not None and row.get("trace_id") else None,
        }
        for row in rows
    ]
    return {"items": items}


@router.get("/evaluations/{run_id}/scores")
async def get_scores(
    run_id: str,
    _auth=Depends(verify_api_key),
    _feature=Depends(require_feature("evaluation.view")),
):
    return {"items": await service.get_scores(run_id=run_id, tenant_id=_tenant())}


@router.get("/evaluations/{run_id}/gate")
async def get_gate(
    run_id: str,
    _auth=Depends(verify_api_key),
    _feature=Depends(require_feature("evaluation.view")),
):
    row = await service.get_gate(run_id=run_id, tenant_id=_tenant())
    if row is None:
        raise HTTPException(status_code=404, detail="gate decision not found")
    return row


@router.post("/evaluations/{run_id}/baseline")
async def set_baseline(
    run_id: str,
    _auth=Depends(verify_api_key),
    _feature=Depends(require_feature("evaluation.view")),
):
    tenant = _tenant()
    row = await service.get_run(run_id=run_id, tenant_id=tenant)
    if row is None:
        raise HTTPException(status_code=404, detail="evaluation run not found")
    try:
        await service.set_baseline(
            run_id=run_id,
            tenant_id=tenant,
            dataset_sha256=str(row["dataset_sha256"]),
            evaluator_version=str(row.get("evaluator_version") or ""),
            profile=str(row.get("profile") or "router_quality_profile"),
        )
    except service.DataIntegrityError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"run_id": run_id, "is_baseline": True}


@router.post("/evaluations/{run_id}/cancel")
async def cancel_evaluation(
    run_id: str,
    _auth=Depends(verify_api_key),
    _feature=Depends(require_feature("evaluation.view")),
):
    tenant = _tenant()
    updated = await service.request_cancel(run_id=run_id, tenant_id=tenant)
    if updated == 0:
        raise HTTPException(status_code=409, detail="run not found or already terminal")
    return {"run_id": run_id, "cancel_requested": True}
