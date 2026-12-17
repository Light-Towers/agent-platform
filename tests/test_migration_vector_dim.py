"""迁移 runner 的向量维度必须优先采用显式部署配置。"""

from __future__ import annotations

import asyncio

from agent_runtime.migrations import runner


def test_vector_dim_prefers_explicit_env(monkeypatch):
    monkeypatch.setenv("VECTOR_DIM", "1024")
    assert asyncio.run(runner._get_vector_dim()) == 1024


def test_vector_dim_rejects_invalid_env(monkeypatch):
    monkeypatch.setenv("VECTOR_DIM", "not-a-number")
    try:
        asyncio.run(runner._get_vector_dim())
    except RuntimeError as exc:
        assert "VECTOR_DIM" in str(exc)
    else:
        raise AssertionError("非法 VECTOR_DIM 必须 fail-fast")
