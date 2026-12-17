"""P1 评测端点守门：路由注册、权限、异步状态与比较语义。"""

import asyncio
from types import SimpleNamespace

import pytest
from agent_server.api import evaluation_router as router_module
from agent_server.api import evaluation_service as service
from agent_server.api.evaluation_router import router
from agent_server.evaluation.policy import GatePolicy, RegressionRule
from agent_server.schemas import EvaluationCompareRequest, EvaluationCreateRequest
from fastapi import HTTPException


def _route_map():
    return {(route.path, tuple(sorted(route.methods or []))) for route in router.routes}


def test_p1_routes_are_registered():
    routes = _route_map()
    for path, method in (
        ("/evaluations", ("GET",)),
        ("/evaluations", ("POST",)),
        ("/evaluations/compare", ("POST",)),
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


def test_list_evaluations_does_not_mark_orphans(monkeypatch):
    def fail_mark_orphan(**kwargs):
        raise AssertionError("列表查询不得清理孤儿任务")

    async def fake_list_runs(**kwargs):
        return service.RunPage([], 0)

    monkeypatch.setattr(service, "mark_orphan_runs", fail_mark_orphan)
    monkeypatch.setattr(service, "list_runs", fake_list_runs)

    result = asyncio.run(
        router_module.list_evaluations(limit=50, offset=0, _auth=None, _feature=None)
    )
    assert result["total"] == 0


def test_create_rejects_missing_server_git_rev(monkeypatch):
    monkeypatch.setattr(
        router_module,
        "get_settings",
        lambda: SimpleNamespace(
            evaluation_enabled=True,
            langfuse_enabled=True,
            git_rev="",
            image_digest="",
            default_tenant_id="admin",
            evaluation_max_concurrency=1,
        ),
    )
    with pytest.raises(HTTPException) as exc:
        asyncio.run(
            router_module.create_evaluation(
                EvaluationCreateRequest(git_commit="client-fake"),
                _auth=None,
                _feature=None,
            )
        )
    assert exc.value.status_code == 503


def test_compare_requires_completed_runs_and_separates_result(monkeypatch):
    run_common = {
        "dataset_sha256": "sha",
        "evaluator_version": "v1",
        "profile": "router_quality_profile",
        "evidence_status": "COMPLETE",
        "policy_version": "1",
    }
    base = {**run_common, "id": "base", "run_status": "COMPLETED"}
    candidate = {**run_common, "id": "cand", "run_status": "INCOMPLETE"}

    async def fake_get_run(*, run_id, tenant_id):
        return base if run_id == "base" else candidate

    async def fake_get_cases(*, run_id, tenant_id):
        return [{"dataset_item_id": "1", "case_status": "success"}]

    async def fake_scores(*, run_id, tenant_id):
        return [{"case_id": "1", "name": "route_accuracy", "value": 1.0, "metric_version": "v1"}]

    saved = {}

    async def fake_save(**fields):
        saved.update(fields)
        return fields

    monkeypatch.setattr(service, "get_run", fake_get_run)
    monkeypatch.setattr(service, "get_cases", fake_get_cases)
    monkeypatch.setattr(service, "list_case_scores", fake_scores)
    monkeypatch.setattr(service, "save_gate_result", fake_save)
    monkeypatch.setattr(
        router_module,
        "load_policy",
        lambda path: (
            GatePolicy(
                name="gate",
                version="1",
                regression=RegressionRule(enabled=True, max_drop={"route_accuracy": 0.05}),
            ),
            "hash",
        ),
    )

    result = asyncio.run(
        router_module.compare_evaluations(
            EvaluationCompareRequest(baseline="base", candidate="cand"),
            _auth=None, _feature=None,
        )
    )
    assert result["decision"] == "INCONCLUSIVE"
    assert saved["result_type"] == service.COMPARE_GATE
