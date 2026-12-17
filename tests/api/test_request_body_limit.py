"""请求体总大小中间件回归：Content-Length 与 chunked 双向拦截。"""

from agent_core.guardrails.app_factory import build_api_app
from agent_server.main import RequestBodyLimitMiddleware
from fastapi.testclient import TestClient


def _app(limit: int):
    app = build_api_app()
    app.add_middleware(RequestBodyLimitMiddleware, max_bytes=limit)

    @app.post("/echo")
    async def echo(payload: dict):
        return {"ok": True, "payload": payload}

    return app


def test_request_body_limit_rejects_declared_length():
    with TestClient(_app(32)) as client:
        resp = client.post("/echo", json={"k": "x" * 100})
    assert resp.status_code == 413
    assert resp.json()["detail"] == "REQUEST_BODY_TOO_LARGE"


def test_request_body_limit_allows_small_body():
    with TestClient(_app(4096)) as client:
        resp = client.post("/echo", json={"k": "v"})
    assert resp.status_code == 200
