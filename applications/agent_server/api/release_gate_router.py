# -*- coding: utf-8 -*-
"""P2 Release Gate：发布准入、审批、Scorecard 与环境对比。

只消费 P0/P1 已有证据；不执行 deploy / rollout / rollback。
"""

from __future__ import annotations

from agent_runtime.workspace_registry import (
    asserted_person_id,
    asserted_user_id,
    server_tenant_id,
)
from fastapi import APIRouter, Depends, HTTPException, Query

from agent_server.api import evaluation_service as eval_service
from agent_server.api import release_gate_service as service
from agent_server.api.auth import require_feature, verify_api_key
from agent_server.config import get_settings
from agent_server.evaluation.policy import load_policy
from agent_server.schemas import (
    ReleaseApprovalRequest,
    ReleaseGateCreateRequest,
    ScorecardBuildRequest,
)

router = APIRouter(tags=["quality-governance"])


def _tenant() -> str:
    return server_tenant_id(get_settings().default_tenant_id)


def _require_enabled() -> None:
    if not get_settings().release_gate_enabled:
        raise HTTPException(status_code=404, detail="release gate is disabled")


def _actor() -> str:
    actor = asserted_person_id() or asserted_user_id()
    if not actor:
        raise HTTPException(status_code=401, detail="无法确认审批人身份")
    return str(actor)


@router.post("/quality/release-gates/evaluate")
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
    if req.profile not in service.ALLOWED_PROFILES:
        raise HTTPException(status_code=400, detail=f"unknown profile: {req.profile}")
    if str(candidate.get("profile") or "router_quality_profile") != req.profile:
        raise HTTPException(
            status_code=409,
            detail=f"candidate profile mismatch: run={candidate.get('profile')}, request={req.profile}",
        )

    _, policy_hash = load_policy("eval/gate_policy.json")
    metric_rows = await eval_service.list_run_metrics(run_id=req.candidate_run_id, tenant_id=tenant)
    score_rows = await eval_service.list_case_scores(run_id=req.candidate_run_id, tenant_id=tenant)
    fields = {
        "tenant_id": tenant,
        "release_id": req.release_id,
        "candidate_git_rev": candidate.get("git_commit", ""),
        "image_digest": candidate.get("image_digest", ""),
        "profile": req.profile,
        "dataset_sha256": candidate.get("dataset_sha256", ""),
        "evaluator_version": candidate.get("evaluator_version", ""),
        "candidate_run_id": req.candidate_run_id,
        "baseline_run_id": req.baseline_run_id,
        "compare_result_id": req.compare_result_id,
        "environment": req.environment,
        "deployment_id": req.deployment_id,
        "deployment_timestamp": req.deployment_timestamp,
        "service_config_version": req.service_config_version,
        "policy_hash": policy_hash,
        "metric_ids": [str(row.get("id") or "") for row in metric_rows if row.get("id")],
        "score_ids": [str(row.get("row_id") or "") for row in score_rows if row.get("row_id")],
    }
    try:
        return await service.evaluate_release_gate(fields=fields)
    except service.DataIntegrityError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.get("/quality/release-gates")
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


@router.get("/quality/release-gates/{gate_id}")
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


@router.get("/quality/release-gates/{gate_id}/replay")
async def replay_release_gate(
    gate_id: str,
    _auth=Depends(verify_api_key),
    _feature=Depends(require_feature("evaluation.view")),
):
    """只读复算 Gate 判决，不写回；用于 PASS 证据链复核。"""
    _require_enabled()
    try:
        return await service.replay_release_gate_decision(
            gate_id=gate_id, tenant_id=_tenant()
        )
    except service.DataIntegrityError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.get("/quality/release-gates/{gate_id}/evidence")
async def get_release_gate_evidence(
    gate_id: str,
    _auth=Depends(verify_api_key),
    _feature=Depends(require_feature("evaluation.view")),
):
    _require_enabled()
    gate = await service.get_release_gate(gate_id=gate_id, tenant_id=_tenant())
    if gate is None:
        raise HTTPException(status_code=404, detail="release gate not found")
    return {"items": await service.list_evidence(gate_id=gate_id, tenant_id=_tenant())}


@router.get("/quality/release-gates/{gate_id}/approvals")
async def get_release_gate_approvals(
    gate_id: str,
    _auth=Depends(verify_api_key),
    _feature=Depends(require_feature("evaluation.view")),
):
    _require_enabled()
    gate = await service.get_release_gate(gate_id=gate_id, tenant_id=_tenant())
    if gate is None:
        raise HTTPException(status_code=404, detail="release gate not found")
    return {"items": await service.list_approvals(gate_id=gate_id, tenant_id=_tenant())}


@router.post("/quality/release-gates/{gate_id}/approve")
async def approve_release_gate(
    gate_id: str,
    req: ReleaseApprovalRequest,
    _auth=Depends(verify_api_key),
    _feature=Depends(require_feature("release_gate.approve")),
):
    _require_enabled()
    try:
        return await service.record_approval(
            gate_id=gate_id, tenant_id=_tenant(), actor=_actor(),
            state="APPROVED", reason=req.reason,
        )
    except service.DataIntegrityError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/quality/release-gates/{gate_id}/accept-risk")
async def accept_release_risk(
    gate_id: str,
    req: ReleaseApprovalRequest,
    _auth=Depends(verify_api_key),
    _feature=Depends(require_feature("release_gate.accept_risk")),
):
    _require_enabled()
    try:
        return await service.record_approval(
            gate_id=gate_id, tenant_id=_tenant(), actor=_actor(),
            state="ACCEPTED_WITH_RISK", reason=req.reason,
        )
    except service.DataIntegrityError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/quality/scorecards")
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
        metric_version=req.metric_version,
    )
    return gate


@router.get("/quality/scorecards")
async def list_scorecards(
    scope_key: str | None = Query(default=None),
    _auth=Depends(verify_api_key),
    _feature=Depends(require_feature("evaluation.view")),
):
    _require_enabled()
    return {"items": await service.list_scorecards(tenant_id=_tenant(), scope_key=scope_key)}


@router.get("/quality/trends")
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


@router.get("/quality/environments/compare")
async def compare_environments(
    scope_key: str | None = Query(default=None),
    _auth=Depends(verify_api_key),
    _feature=Depends(require_feature("evaluation.view")),
):
    _require_enabled()
    cards = await service.list_scorecards(tenant_id=_tenant(), scope_key=scope_key)
    comparison = service.compare_environment_scorecards(cards)
    return {
        "comparable": comparison["comparable"],
        "reason": comparison["reason"],
        "groups": comparison["groups"],
        "items": comparison["items"],
    }
