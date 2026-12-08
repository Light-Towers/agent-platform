"""P3 Release Management 路由注册守门。"""

import asyncio
from pathlib import Path
from types import SimpleNamespace

import agent_server.api.routes as routes_module
import pytest
from agent_server.api import release_router as router_module
from agent_server.api import release_service as service
from agent_server.api.release_router import router as release_router
from agent_server.schemas import ReleaseCreateRequest
from fastapi import HTTPException


def _paths(router):
    return {route.path for route in router.routes}


def test_release_routes_registered():
    expected = {
        "/releases",
        "/releases/{release_id}",
        "/releases/{release_id}/validate",
        "/releases/{release_id}/authorize",
        "/releases/{release_id}/deploy",
        "/releases/{release_id}/deployment-result",
        "/releases/{release_id}/rollback-intent",
        "/releases/{release_id}/rollback-result",
        "/releases/{release_id}/audit",
    }
    assert expected.issubset(_paths(release_router))


def test_release_router_included_in_root():
    source = Path(routes_module.__file__).read_text(encoding="utf-8")
    assert "release_router" in source
    assert "include_router(release_router)" in source


def test_release_write_routes_require_feature_guard():
    for route in release_router.routes:
        if "POST" not in (route.methods or []):
            continue
        names = {
            getattr(dep.call, "__name__", "")
            for dep in route.dependant.dependencies
            if dep.call is not None
        }
        assert "verify_api_key" in names
        assert any(name.startswith("require_release_") for name in names)


def test_create_release_maps_data_integrity_error_to_409(monkeypatch):
    monkeypatch.setattr(
        router_module,
        "get_settings",
        lambda: SimpleNamespace(release_management_enabled=True, default_tenant_id="default"),
    )
    monkeypatch.setattr(router_module, "_actor", lambda: "admin")

    async def fake_create(**kwargs):
        raise service.DataIntegrityError("artifact conflict")

    monkeypatch.setattr(service, "create_release", fake_create)

    with pytest.raises(HTTPException) as exc:
        asyncio.run(
            router_module.create_release(
                ReleaseCreateRequest(
                    release_id="release-1", environment="staging", gate_id="gate-1"
                ),
                _auth=None,
                _feature=None,
            )
        )
    assert exc.value.status_code == 409
