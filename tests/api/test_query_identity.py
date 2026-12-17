"""Query 身份边界：请求体 user_id 不得参与私有记忆授权。"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from agent_runtime.workspace_registry import bind_user_context, reset_user_context
from agent_server.api.query_router import _server_identities


def test_query_source_never_uses_body_user_for_identity_sinks():
    root = Path(__file__).resolve().parents[2]
    source = (root / "applications/agent_server/api/query_router.py").read_text(encoding="utf-8")
    assert "user_id=req.user_id" not in source
    assert '"user_id": req.user_id' not in source
    assert "request_id, thread_id, req.user_id, priority" not in source


def test_server_identity_uses_asserted_user_not_body():
    req = SimpleNamespace(user_id="victim")
    token = bind_user_context("attacker")
    try:
        asserted, resource, memory = _server_identities(req, "tenant-a")
    finally:
        reset_user_context(token)
    assert asserted == "attacker"
    assert resource == "attacker"
    assert memory == "attacker"


def test_unasserted_identity_does_not_match_private_memory_owner():
    req = SimpleNamespace(user_id="victim")
    asserted, resource, memory = _server_identities(req, "tenant-a")
    assert asserted == ""
    assert resource == "tenant-a"  # 配额用稳定租户桶，不被请求体切换
    assert "victim" not in memory
    assert memory.startswith("unasserted:")
