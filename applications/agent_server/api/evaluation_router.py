# -*- coding: utf-8 -*-
"""评测端点：创建 Run、列表、详情、样本、分数、门禁决策。

租户取服务端断言；能力码 evaluation.view 仅 admin 拥有。创建入口受
`evaluation_enabled` 开关控制；当前部署态为 True（用户明确要求打开），
不是"默认关"的回退值——恢复默认关是一行配置反转。数据集与策略路径固定为 git 内文件。
"""

from __future__ import annotations

import uuid

from agent_runtime.workspace_registry import server_tenant_id
from fastapi import APIRouter, Depends, HTTPException

from agent_server.api import evaluation_service as service
from agent_server.api.auth import require_feature, verify_api_key
from agent_server.config import get_settings
from agent_server.evaluation.execution import AgentExecutionAdapter
from agent_server.evaluation.langfuse_adapter import LangfuseProvider
from agent_server.evaluation.orchestrator import EvaluationOrchestrator, RunSpec
from agent_server.evaluation.scoring import load_golden
from agent_server.schemas import EvaluationCreateRequest

router = APIRouter(tags=["evaluation"])


def _tenant() -> str:
    return server_tenant_id(get_settings().default_tenant_id)


@router.get("/evaluations")
async def list_evaluations(
    limit: int = 50,
    offset: int = 0,
    status: str | None = None,
    keyword: str | None = None,
    _auth=Depends(verify_api_key),
    _feature=Depends(require_feature("evaluation.view")),
):
    rows = await service.list_runs(
        tenant_id=_tenant(), limit=limit, offset=offset, status=status, keyword=keyword
    )
    # rows.total 来自独立 COUNT(*)，不是当前页长度（P0-2/P0-6）
    return {"items": rows, "total": rows.total, "page": offset // max(limit, 1) + 1, "limit": limit}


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

    provider = LangfuseProvider(
        public_key=settings.langfuse_public_key,
        secret_key=settings.langfuse_secret_key,
        host=settings.langfuse_host,
    )
    orchestrator = EvaluationOrchestrator(
        provider=provider,
        execution_adapter=AgentExecutionAdapter(),
    )
    try:
        return await orchestrator.run(
            items=load_golden(),
            spec=RunSpec(
                run_id=req.run_id or uuid.uuid4().hex,
                tenant_id=_tenant(),
                git_commit=settings.git_rev or req.git_commit,
                # 兼容旧请求字段；Orchestrator 忽略客户端值，三层指纹一律服务端生成。
                config_fingerprint=req.config_fingerprint,
                dataset_path="eval/golden.jsonl",
                policy_path="eval/gate_policy.json",
            ),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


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
    _auth=Depends(verify_api_key),
    _feature=Depends(require_feature("evaluation.view")),
):
    rows = await service.get_cases(run_id=run_id, tenant_id=_tenant())
    settings = get_settings()
    provider = None
    if settings.langfuse_enabled:
        try:
            provider = LangfuseProvider(
                public_key=settings.langfuse_public_key,
                secret_key=settings.langfuse_secret_key,
                host=settings.langfuse_host,
            )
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
