"""P1 评测端点注册守门：新增端点必须存在且写入端点仍受 admin 能力码保护。"""

from agent_server.api.evaluation_router import router


def _route_map():
    return {(route.path, tuple(sorted(route.methods or []))) for route in router.routes}


def test_p1_routes_are_registered():
    routes = _route_map()
    for path, method in (
        ("/evaluations", ("GET",)),
        ("/evaluations", ("POST",)),
        ("/evaluations/compare", ("GET",)),
        ("/evaluations/{run_id}/baseline", ("POST",)),
        ("/evaluations/{run_id}/cancel", ("POST",)),
        ("/evaluations/{run_id}/cases", ("GET",)),
        ("/evaluations/{run_id}/scores", ("GET",)),
        ("/evaluations/{run_id}/gate", ("GET",)),
    ):
        assert (path, method) in routes, (path, method)


def test_write_routes_keep_admin_feature_dependency():
    for route in router.routes:
        if "POST" not in (route.methods or []):
            continue
        names = {
            getattr(dep.call, "__name__", "")
            for dep in route.dependant.dependencies
            if dep.call is not None
        }
        assert "verify_api_key" in names
        assert any(name.startswith("require_") for name in names)
