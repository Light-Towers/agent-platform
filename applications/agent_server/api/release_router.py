# -*- coding: utf-8 -*-
"""P3 Release Management API：授权、部署记录、人工回滚与审计。

只消费 P2 Gate / Approval；不直接执行部署，不调用模型。
"""

from __future__ import annotations

from agent_runtime.workspace_registry import (
    asserted_person_id,
    asserted_user_id,
    server_tenant_id,
)
from fastapi import APIRouter, Depends, HTTPException

from agent_server.api import release_service as service
from agent_server.api.auth import require_feature, verify_api_key
from agent_server.config import get_settings
from agent_server.schemas import (
    ReleaseActionRequest,
    ReleaseCreateRequest,
    ReleaseDeploymentResultRequest,
)

router = APIRouter(prefix="/releases", tags=["release-management"])


def _tenant() -> str:
    return server_tenant_id(get_settings().default_tenant_id)


def _require_enabled() -> None:
    if not get_settings().release_management_enabled:
        raise HTTPException(status_code=404, detail="release management is disabled")


def _actor() -> str:
    actor = asserted_person_id() or asserted_user_id()
    if not actor:
        raise HTTPException(status_code=401, detail="无法确认操作人身份")
    return str(actor)


@router.post("")
async def create_release(
    req: ReleaseCreateRequest,
    _auth=Depends(verify_api_key),
    _feature=Depends(require_feature("release.deploy")),
):
    _require_enabled()
    try:
        return await service.create_release(
            tenant_id=_tenant(), release_id=req.release_id, environment=req.environment,
            gate_id=req.gate_id, git_rev=req.git_rev, image_digest=req.image_digest,
            config_version=req.config_version, source=req.source, actor=_actor(),
        )
    except service.DataIntegrityError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.get("")
async def list_releases(
    limit: int = 50,
    offset: int = 0,
    environment: str | None = None,
    _auth=Depends(verify_api_key),
    _feature=Depends(require_feature("release.view")),
):
    _require_enabled()
    items, total = await service.list_releases(
        tenant_id=_tenant(), limit=limit, offset=offset, environment=environment
    )
    return {"items": items, "total": total, "page": offset // max(limit, 1) + 1, "limit": limit}


@router.get("/{release_id}")
async def get_release(
    release_id: str,
    _auth=Depends(verify_api_key),
    _feature=Depends(require_feature("release.view")),
):
    _require_enabled()
    release = await service.get_release(release_id=release_id, tenant_id=_tenant())
    if release is None:
        raise HTTPException(status_code=404, detail="release not found")
    return release


@router.post("/{release_id}/validate")
async def validate_release(
    release_id: str,
    _auth=Depends(verify_api_key),
    _feature=Depends(require_feature("release.deploy")),
):
    _require_enabled()
    try:
        return await service.validate_release(
            release_id=release_id, tenant_id=_tenant(), actor=_actor()
        )
    except service.DataIntegrityError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/{release_id}/authorize")
async def authorize_release(
    release_id: str,
    req: ReleaseActionRequest,
    _auth=Depends(verify_api_key),
    _feature=Depends(require_feature("release.deploy")),
):
    _require_enabled()
    try:
        return await service.authorize_release(
            release_id=release_id, tenant_id=_tenant(), actor=_actor(), reason=req.reason
        )
    except service.DataIntegrityError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/{release_id}/deploy")
async def start_deployment(
    release_id: str,
    _auth=Depends(verify_api_key),
    _feature=Depends(require_feature("release.deploy")),
):
    _require_enabled()
    try:
        return await service.start_deployment(
            release_id=release_id, tenant_id=_tenant(), actor=_actor()
        )
    except service.DataIntegrityError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/{release_id}/deployment-result")
async def record_deployment_result(
    release_id: str,
    req: ReleaseDeploymentResultRequest,
    _auth=Depends(verify_api_key),
    _feature=Depends(require_feature("release.deployment_callback")),
):
    _require_enabled()
    try:
        return await service.record_deployment_result(
            release_id=release_id, tenant_id=_tenant(), deployment_id=req.deployment_id,
            success=req.success, detail=req.detail, actor=_actor(),
        )
    except service.DataIntegrityError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/{release_id}/rollback-intent")
async def rollback_intent(
    release_id: str,
    _auth=Depends(verify_api_key),
    _feature=Depends(require_feature("release.rollback")),
):
    _require_enabled()
    try:
        return await service.rollback_intent(
            release_id=release_id, tenant_id=_tenant(), actor=_actor()
        )
    except service.DataIntegrityError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/{release_id}/rollback-result")
async def record_rollback_result(
    release_id: str,
    req: ReleaseDeploymentResultRequest,
    _auth=Depends(verify_api_key),
    _feature=Depends(require_feature("release.deployment_callback")),
):
    _require_enabled()
    try:
        return await service.record_rollback_result(
            release_id=release_id, tenant_id=_tenant(), deployment_id=req.deployment_id,
            success=req.success, detail=req.detail, actor=_actor(),
        )
    except service.DataIntegrityError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.get("/{release_id}/audit")
async def list_audit_events(
    release_id: str,
    _auth=Depends(verify_api_key),
    _feature=Depends(require_feature("release.view")),
):
    _require_enabled()
    release = await service.get_release(release_id=release_id, tenant_id=_tenant())
    if release is None:
        raise HTTPException(status_code=404, detail="release not found")
    return {"items": await service.list_audit_events(release_id=release_id, tenant_id=_tenant())}
