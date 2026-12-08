"""P3 Release Management 路由注册守门。"""

from pathlib import Path

import agent_server.api.routes as routes_module
from agent_server.api.release_router import router as release_router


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
