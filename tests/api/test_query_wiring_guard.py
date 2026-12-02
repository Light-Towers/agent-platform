# -*- coding: utf-8 -*-
"""review P0-1：开启意图/改写时，未脱敏文本不得进入 LLM/embedding/缓存。"""

from __future__ import annotations

import json

import pytest
from agent_server.main import app
from fastapi.testclient import TestClient


def _events(resp) -> list[dict]:
    return [json.loads(line.removeprefix("data: ")) for line in resp.text.splitlines()
            if line.startswith("data: ")]


@pytest.fixture
def wiring_on(monkeypatch):
    """开启 rewrite flag，记录改写函数收到的文本；guard 强制脱敏；缓存强制 miss。"""
    from agent_server.config import get_settings
    real = get_settings()

    class _EmptyCache:
        enabled = True
        async def get(self, **kwargs):
            return None  # 强制 miss → 触发意图/改写计算
        async def set(self, **kwargs):
            pass

    monkeypatch.setattr("agent_server.api.query_router.get_cache", lambda scope: _EmptyCache())

    class _S:
        def __getattr__(self, name):
            if name in ("rewrite_enabled", "intent_enabled", "guard_enabled"):
                return True
            return getattr(real, name)

    monkeypatch.setattr("agent_server.api.query_router.get_settings", lambda: _S())
    seen: list[str] = []

    async def _fake_rewrite(query, messages, model):
        seen.append(query)
        from agent_core.intent import passthrough
        return passthrough(query)

    monkeypatch.setattr("agent_server.intent_rewrite.rewrite_query_for_query", _fake_rewrite)
    # guard：把手机号替换为占位符（模拟真实 PII 脱敏）
    monkeypatch.setattr(
        "agent_core.guardrails.input_guard.guard_input",
        lambda text: {"safe": True, "redacted_text": text.replace("13800138000", "<PHONE>"),
                      "pii_types": ["phone"], "injection_detected": False,
                      "injection_pattern": None, "blocked": False},
    )
    return seen


def test_rewrite_receives_redacted_text(wiring_on):
    """PII 输入 + rewrite 开 → 改写函数收到脱敏文本，不含原始手机号。"""
    seen = wiring_on
    with TestClient(app) as client:
        resp = client.post("/query", json={"query": "查一下 13800138000 这个用户的订单"})
    assert resp.status_code == 200
    assert any("13800138000" not in t and "<PHONE>" in t for t in seen), \
        f"改写函数应收到脱敏文本，实得 {seen}"


def test_default_on_without_llm_degrades_to_original(monkeypatch):
    """flag 默认开 + 无 LLM/无历史 → 意图/改写降级 passthrough，/query 仍 200 零阻断。"""
    # 不 patch settings（用代码默认值 True）；patch cache miss + embed + 记录改写是否被调用
    class _EmptyCache:
        enabled = True
        async def get(self, **kwargs):
            return None
        async def set(self, **kwargs):
            pass
    monkeypatch.setattr("agent_server.api.query_router.get_cache", lambda scope: _EmptyCache())
    called: list[str] = []

    async def _fake_rewrite(query, messages, model):
        called.append(query)
        from agent_core.intent import passthrough
        return passthrough(query)

    monkeypatch.setattr("agent_server.intent_rewrite.rewrite_query_for_query", _fake_rewrite)

    with TestClient(app) as client:
        resp = client.post("/query", json={"query": "1+1等于几"})

    assert resp.status_code == 200, "默认开但无 LLM 不应阻断问答"
    assert any(e.get("type") == "done" for e in _events(resp)), "流必须正常收尾"


def test_cache_hit_skips_rewrite_llm(monkeypatch):
    """review P1-3：L1 缓存命中时不应调用改写 LLM（零额外成本）。"""
    from agent_server.config import get_settings
    real = get_settings()

    class _S:
        def __getattr__(self, name):
            if name in ("rewrite_enabled", "intent_enabled", "guard_enabled"):
                return True
            return getattr(real, name)

    monkeypatch.setattr("agent_server.api.query_router.get_settings", lambda: _S())

    class _HitCache:
        enabled = True
        async def get(self, **kwargs):
            # L1 探测（embedding=None）命中，L2 不应被调用
            if kwargs.get("embedding") is None:
                from types import SimpleNamespace
                return SimpleNamespace(layer="l1", value={"answer": "缓存答案"})
            return None
        async def set(self, **kwargs):
            pass

    monkeypatch.setattr("agent_server.api.query_router.get_cache", lambda scope: _HitCache())
    called: list[str] = []

    async def _fake_rewrite(query, messages, model):
        called.append(query)
        from agent_core.intent import passthrough
        return passthrough(query)

    monkeypatch.setattr("agent_server.intent_rewrite.rewrite_query_for_query", _fake_rewrite)

    with TestClient(app) as client:
        resp = client.post("/query", json={"query": "命中缓存的问题"})

    assert resp.status_code == 200
    assert called == [], f"cache hit 不应调用改写 LLM，实得 {called}"
