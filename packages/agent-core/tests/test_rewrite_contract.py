# -*- coding: utf-8 -*-
"""QueryRewrite 统一契约测试（层次 1，2026-11-30）。"""

from agent_core.intent import RewriteResult, passthrough


def test_rewrite_result_changed():
    r = RewriteResult(rewritten_query="完整问题", original_query="这个呢")
    assert r.changed is True
    assert r.source == "passthrough"
    assert r.substitutions == []
    assert r.extras == {}


def test_rewrite_result_unchanged():
    r = RewriteResult(rewritten_query="原样", original_query="原样")
    assert r.changed is False


def test_rewrite_result_to_dict():
    r = RewriteResult(
        rewritten_query="上文实体：X 的销售额",
        original_query="那它呢",
        substitutions=["referent", "time"],
        source="rule",
        extras={"item_names": ["X"]},
    )
    d = r.to_dict()
    assert d["changed"] is True
    assert d["substitutions"] == ["referent", "time"]
    assert d["extras"] == {"item_names": ["X"]}
    assert d["original_query"] == "那它呢"


def test_passthrough():
    r = passthrough("用户原话")
    assert r.rewritten_query == r.original_query == "用户原话"
    assert r.changed is False
