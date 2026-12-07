# -*- coding: utf-8 -*-
"""P2 Release Gate：发布准入、审批、Scorecard 与环境对比。

只消费 P0/P1 已有证据；不执行 deploy / rollout / rollback。
"""

from __future__ import annotations

from typing import Any

from agent_runtime.workspace_registry import server_tenant_id
from fastapi import APIRouter, Depends, HTTPException, Query

from agent_server.api import evaluation_service as eval_service
from agent_server.api import release_gate_service as service
from agent_server.api.auth import require_feature, verify_api_key
from agent_server.config import get_settings
from agent_server.schemas import (
    ReleaseApprovalRequest,
    ReleaseGateCreateRequest,
    ScorecardBuildRequest,
)

router = APIRouter(prefix="/quality", tags=["quality-governance"])


def _tenant() -> str:
    return server_tenant_id(get_settings().default_tenant_id)


def _require_enabled() -> None:
    if not get_settings().release_gate_enabled:
        raise HTTPException(status_code=404, detail="release gate is disabled")


@router.post("/release-gates/evaluate")
async def evaluate_release_gate(
    req: ReleaseGateCreateRequest,
    _auth=Depends(verify_api_key),
    _feature=Depends(require_feature("evaluation.view")),
):
    _require_enabled()
    tenant = _tenant()
    candidate = await eval_service.get_run(run_id=req.candidate_run_id, tenant_id=tenant)
    if candidate is None:
        raise HTTPException(status_code=404, detail="candidate run not found")

    gate = await service.create_release_gate(
        tenant_id=tenant,
        release_id=req.release_id,
        candidate_git_rev=candidate.get("git_commit", ""),
        image_digest=candidate.get("image_digest", ""),
        profile=req.profile,
        dataset_sha256=candidate.get("dataset_sha256", ""),
        evaluator_version=candidate.get("evaluator_version", ""),
        candidate_run_id=req.candidate_run_id,
        baseline_run_id=req.baseline_run_id,
        compare_result_id=req.compare_result_id,
        environment=req.environment,
        deployment_id=req.deployment_id,
        deployment_timestamp=req.deployment_timestamp,
        service_config_version=req.service_config_version,
    )
    try:
        await service.add_evidence(
            gate_id=gate["id"], tenant_id=tenant, evidence_type="RUN",
            evidence_table="evaluation_runs", evidence_id=req.candidate_run_id,
            evidence_payload=candidate,
        )
        run_gate_id = await service.get_gate_result_id(
            run_id=req.candidate_run_id, tenant_id=tenant, result_type="RUN_GATE"
        )
        await service.add_evidence(
            gate_id=gate["id"], tenant_id=tenant, evidence_type="RUN_GATE",
            evidence_table="evaluation_gate_results", evidence_id=run_gate_id,
        )
        if req.compare_result_id:
            await service.add_evidence(
                gate_id=gate["id"], tenant_id=tenant, evidence_type="COMPARE",
                evidence_table="evaluation_gate_results", evidence_id=req.compare_result_id,
                evidence_payload={"id": req.compare_result_id},
            )
        decided = await service.decide_release_gate(gate_id=gate["id"], tenant_id=tenant)
    except service.DataIntegrityError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return decided


@router.get("/release-gates")
async def list_release_gates(
    limit: int = 50,
    offset: int = 0,
    environment: str | None = None,
    _auth=Depends(verify_api_key),
    _feature=Depends(require_feature("evaluation.view")),
):
    _require_enabled()
    items, total = await service.list_release_gates(
        tenant_id=_tenant(), limit=limit, offset=offset, environment=environment
    )
    return {"items": items, "total": total, "page": offset // max(limit, 1) + 1, "limit": limit}


@router.get("/release-gates/{gate_id}")
async def get_release_gate(
    gate_id: str,
    _auth=Depends(verify_api_key),
    _feature=Depends(require_feature("evaluation.view")),
):
    _require_enabled()
    gate = await service.get_release_gate(gate_id=gate_id, tenant_id=_tenant())
    if gate is None:
        raise HTTPException(status_code=404, detail="release gate not found")
    return gate


@router.post("/release-gates/{gate_id}/approve")
async def approve_release_gate(
    gate_id: str,
    req: ReleaseApprovalRequest,
    _auth=Depends(verify_api_key),
    _feature=Depends(require_feature("evaluation.view")),
):
    _require_enabled()
    try:
        return await service.record_approval(
            gate_id=gate_id, tenant_id=_tenant(), actor=req.actor,
            state="APPROVED", reason=req.reason,
        )
    except service.DataIntegrityError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/release-gates/{gate_id}/accept-risk")
async def accept_release_risk(
    gate_id: str,
    req: ReleaseApprovalRequest,
    _auth=Depends(verify_api_key),
    _feature=Depends(require_feature("evaluation.view")),
):
    _require_enabled()
    try:
        return await service.record_approval(
            gate_id=gate_id, tenant_id=_tenant(), actor=req.actor,
            state="ACCEPTED_WITH_RISK", reason=req.reason,
        )
    except service.DataIntegrityError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/scorecards")
async def build_scorecard(
    req: ScorecardBuildRequest,
    _auth=Depends(verify_api_key),
    _feature=Depends(require_feature("evaluation.view")),
):
    _require_enabled()
    gate = await service.build_scorecard(
        tenant_id=_tenant(), scope_key=req.scope_key, environment=req.environment,
        profile=req.profile, window_start=req.window_start, window_end=req.window_end,
        deployment_id=req.deployment_id, image_digest=req.image_digest,
        service_config_version=req.service_config_version,
    )
    return gate


@router.get("/scorecards")
async def list_scorecards(
    scope_key: str | None = Query(default=None),
    _auth=Depends(verify_api_key),
    _feature=Depends(require_feature("evaluation.view")),
):
    _require_enabled()
    return {"items": await service.list_scorecards(tenant_id=_tenant(), scope_key=scope_key)}


@router.get("/trends")
async def quality_trends(
    scope_key: str | None = Query(default=None),
    _auth=Depends(verify_api_key),
    _feature=Depends(require_feature("evaluation.view")),
):
    _require_enabled()
    cards = await service.list_scorecards(tenant_id=_tenant(), scope_key=scope_key)
    return {
        "items": [
            {
                "window_start": card["window_start"],
                "environment": card["environment"],
                "profile": card["profile"],
                "snapshot": card["snapshot"],
            }
            for card in cards
        ]
    }


@router.get("/environments/compare")
async def compare_environments(
    scope_key: str | None = Query(default=None),
    _auth=Depends(verify_api_key),
    _feature=Depends(require_feature("evaluation.view")),
):
    _require_enabled()
    cards = await service.list_scorecards(tenant_id=_tenant(), scope_key=scope_key)
    grouped: dict[str, list[dict[str, Any]]] = {}
    for card in cards:
        grouped.setdefault(card["environment"], []).append(card)
    return {"items": grouped}
