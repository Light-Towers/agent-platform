"""P2 路由注册守门：Release Gate / Scorecard / 趋势端点必须挂载且受权限保护。"""

import asyncio
from pathlib import Path
from types import SimpleNamespace

import agent_server.api.routes as routes_module
import pytest
from agent_server.api import evaluation_service as eval_service
from agent_server.api import release_gate_router as router_module
from agent_server.api.release_gate_router import router as release_router
from agent_server.schemas import ReleaseApprovalRequest, ReleaseGateCreateRequest
from fastapi import HTTPException


def _paths(router):
    return {route.path for route in router.routes}


def test_release_gate_routes_registered():
    expected = {
        "/quality/release-gates/evaluate",
        "/quality/release-gates",
        "/quality/release-gates/{gate_id}",
        "/quality/release-gates/{gate_id}/evidence",
        "/quality/release-gates/{gate_id}/approvals",
        "/quality/release-gates/{gate_id}/approve",
        "/quality/scorecards",
        "/quality/trends",
        "/quality/environments/compare",
    }
    assert expected.issubset(_paths(release_router))


def test_accept_risk_route_removed_in_v1():
    assert "/quality/release-gates/{gate_id}/accept-risk" not in _paths(release_router)


def test_release_gate_router_is_included_in_root():
    source = Path(routes_module.__file__).read_text(encoding="utf-8")
    assert "release_gate_router" in source
    assert "include_router(release_gate_router)" in source


def test_write_routes_require_feature_dependency():
    for route in release_router.routes:
        if "POST" not in (route.methods or []):
            continue
        names = {
            getattr(dep.call, "__name__", "")
            for dep in route.dependant.dependencies
            if dep.call is not None
        }
        assert "verify_api_key" in names
        assert any(name.startswith("require_") for name in names)


def test_evaluate_rejects_profile_mismatch(monkeypatch):
    monkeypatch.setattr(
        router_module,
        "get_settings",
        lambda: SimpleNamespace(release_gate_enabled=True, default_tenant_id="default"),
    )

    async def fake_get_run(*, run_id, tenant_id):
        return {"id": run_id, "profile": "router_quality_profile"}

    monkeypatch.setattr(eval_service, "get_run", fake_get_run)
    request = ReleaseGateCreateRequest(
        release_id="release-1", candidate_run_id="run-1",
        profile="full_agent_profile",
    )

    with pytest.raises(HTTPException) as exc:
        asyncio.run(
            router_module.evaluate_release_gate(request, _auth=None, _feature=None)
        )
    assert exc.value.status_code == 409


def test_approval_rejects_missing_server_identity(monkeypatch):
    monkeypatch.setattr(
        router_module,
        "get_settings",
        lambda: SimpleNamespace(release_gate_enabled=True, default_tenant_id="default"),
    )
    monkeypatch.setattr(router_module, "asserted_person_id", lambda: None)
    monkeypatch.setattr(router_module, "asserted_user_id", lambda: None)

    with pytest.raises(HTTPException) as exc:
        asyncio.run(
            router_module.approve_release_gate(
                "gate-1", ReleaseApprovalRequest(reason="no identity"),
                _auth=None, _feature=None,
            )
        )
    assert exc.value.status_code == 401
