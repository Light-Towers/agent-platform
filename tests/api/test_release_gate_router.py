"""P2 路由注册守门：Release Gate / Scorecard / 趋势端点必须挂载且受权限保护。"""

from pathlib import Path

import agent_server.api.routes as routes_module
from agent_server.api.release_gate_router import router as release_router


def _paths(router):
    return {route.path for route in router.routes}


def test_release_gate_routes_registered():
    expected = {
        "/quality/release-gates/evaluate",
        "/quality/release-gates",
        "/quality/release-gates/{gate_id}",
        "/quality/release-gates/{gate_id}/approve",
        "/quality/release-gates/{gate_id}/accept-risk",
        "/quality/scorecards",
        "/quality/trends",
        "/quality/environments/compare",
    }
    assert expected.issubset(_paths(release_router))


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
