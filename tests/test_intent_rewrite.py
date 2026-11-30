# -*- coding: utf-8 -*-
"""层次2 app 侧改写单测（零网络）：成功改写 / 无上下文 / 异常降级。"""

import pytest
from agent_server.intent_rewrite import rewrite_query_for_query


class _FakeResponse:
    def __init__(self, content):
        self.content = content


class _FakeModel:
    def __init__(self, content="改写后的问题"):
        self.content = content

    async def ainvoke(self, _messages):
        return _FakeResponse(self.content)


@pytest.mark.asyncio
async def test_rewrite_success():
    hist = [{"role": "user", "content": "讲讲知识图谱"}, {"role": "assistant", "content": "好的"}]
    r = await rewrite_query_for_query("它是什么", hist, _FakeModel("知识图谱是什么"))
    assert r.rewritten_query == "知识图谱是什么"
    assert r.original_query == "它是什么"
    assert r.source == "llm"
    assert r.changed is True


@pytest.mark.asyncio
async def test_rewrite_no_history_passthrough():
    r = await rewrite_query_for_query("它是什么", [], _FakeModel())
    assert r.changed is False
    assert r.rewritten_query == "它是什么"


@pytest.mark.asyncio
async def test_rewrite_no_model_passthrough():
    r = await rewrite_query_for_query("它是什么", [{"role": "user", "content": "x"}], None)
    assert r.changed is False


@pytest.mark.asyncio
async def test_rewrite_empty_result_passthrough():
    r = await rewrite_query_for_query("它是什么", [{"role": "user", "content": "x"}], _FakeModel("  "))
    assert r.changed is False
