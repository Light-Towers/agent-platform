# -*- coding: utf-8 -*-
"""nl2sql 改写适配器映射测试（层次 1，2026-11-30）。"""

from nl2sql_service.services.query_rewriter import (
    apply_inheritance,
    apply_inheritance_as_result,
)


def test_adapter_passthrough_when_no_quadruple():
    effective, subs = apply_inheritance("销售额是多少", None)
    result = apply_inheritance_as_result("销售额是多少", None)
    assert (effective, subs) == (result.rewritten_query, result.substitutions)
    assert result.original_query == "销售额是多少"
    assert result.source == "passthrough"
    assert result.changed is False


def test_adapter_maps_referent_and_time():
    quad = {"entities": ["A 产品"], "time_window": "2025年3月"}
    effective, subs = apply_inheritance("那些和上个月呢", quad)
    result = apply_inheritance_as_result("那些和上个月呢", quad)
    assert result.rewritten_query == effective
    assert result.substitutions == subs
    assert set(subs) == {"referent", "time"}
    assert result.source == "rule"
    assert result.changed is True
    assert result.original_query == "那些和上个月呢"  # 不动原文纪律
