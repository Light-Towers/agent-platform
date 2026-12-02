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
async def test_over_rewrite_falls_back_to_original():
    """A1：改写引入原文没有的能力关键词（统计/查询）⇒ 过度改写，回退原文。"""
    hist = [{"role": "user", "content": "订单表"}]
    r = await rewrite_query_for_query("那它上个月呢", hist, _FakeModel("统计订单表上个月的数量"))
    assert r.changed is False
    assert r.rewritten_query == "那它上个月呢"


@pytest.mark.asyncio
async def test_bloated_rewrite_falls_back_to_original():
    """A1：改写长度超原文 2 倍 ⇒ 过度改写，回退原文。"""
    hist = [{"role": "user", "content": "你好"}]
    r = await rewrite_query_for_query("在吗", hist, _FakeModel("你好我想问一下关于那个项目的最新进展情况怎么样"))
    assert r.changed is False


def test_is_over_rewrite_helper():
    from agent_server.intent_rewrite import _is_over_rewrite
    assert _is_over_rewrite("那它呢", "统计那它上个月的记录") is True  # 引入"统计"
    assert _is_over_rewrite("它是什么", "知识图谱是什么") is False  # 正常指代消解
    assert _is_over_rewrite("你好", "你好" * 20) is True  # 长度膨胀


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


def test_no_unsupported_addition_helper():
    """根治：rewritten 不得引入原文+历史之外的事实性新增（数字）。"""
    from agent_server.intent_rewrite import _no_unsupported_addition
    # 新增数字、原文/历史都没有 -> 不支持
    assert _no_unsupported_addition("那它上个月呢", "那它上个月订单 9999 呢", "用户: 订单表") is True
    # 数字在原文里 -> 不触发
    assert _no_unsupported_addition("查 2024 年订单", "统计 2024 年订单数量", "用户: x") is False
    # 数字在历史里 -> 不触发
    assert _no_unsupported_addition("那它呢", "统计订单 2024", "用户: 订单表 2024") is False
    # 无数字 -> 不触发
    assert _no_unsupported_addition("它是什么", "知识图谱是什么", "用户: 讲讲知识图谱") is False


@pytest.mark.asyncio
async def test_rewrite_unsupported_new_number_falls_back():
    """改写引入原文/历史之外的数字 ⇒ passthrough（不向 route 注入不支持事实）。"""
    hist = [{"role": "user", "content": "讲讲订单表"}]
    r = await rewrite_query_for_query("那它上个月呢", hist, _FakeModel("统计订单表上个月 9999 条"))
    assert r.changed is False
    assert r.rewritten_query == "那它上个月呢"
