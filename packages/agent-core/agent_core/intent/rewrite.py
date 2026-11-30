# -*- coding: utf-8 -*-
"""QueryRewrite 统一契约（层次 1：统一协议，不改算法）。

三个服务各自有改写实现，但输入输出不同构：
- 联邦 rewrite_query(query, context) → str
- KS step_3_extract_info(query, history) → {item_names, rewritten_query}
- nl2sql apply_inheritance(query, quadruple) → (effective_query, substitutions)

本模块只定义**统一结果形状** RewriteResult；各服务加薄适配器把既有输出映射进来。
算法零改动，故不合并三处实现（保 nl2sql trace / KS 商品名语义）。
不碰原始 query：rewritten_query 是派生值，original_query 恒保留，便于 trace 复盘
（同 nl2sql M3「不改写用户原始 query」纪律）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class RewriteResult:
    """统一改写结果（三处适配器共同形状）。

    Attributes:
        rewritten_query: 改写后的问题（给下游召回/生成用）。
        original_query: 原始问题（恒保留，trace 用）。
        substitutions: 继承/替换类型（如 nl2sql 的 referent / time）。
        source: 改写来源（llm / rule / passthrough）。
        extras: 业务扩展（如 KS 的 item_names）。
    """

    rewritten_query: str
    original_query: str
    substitutions: list[str] = field(default_factory=list)
    source: str = "passthrough"
    extras: dict[str, Any] = field(default_factory=dict)

    @property
    def changed(self) -> bool:
        """是否真的改写了（passthrough/原样返回为 False）。"""
        return self.rewritten_query != self.original_query

    def to_dict(self) -> dict[str, Any]:
        return {
            "rewritten_query": self.rewritten_query,
            "original_query": self.original_query,
            "substitutions": list(self.substitutions),
            "source": self.source,
            "extras": dict(self.extras),
            "changed": self.changed,
        }


def passthrough(query: str) -> RewriteResult:
    """无改写（无上下文/开关关闭）：原样返回，source=passthrough。"""
    return RewriteResult(rewritten_query=query, original_query=query)


__all__ = ["RewriteResult", "passthrough"]
