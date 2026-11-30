# -*- coding: utf-8 -*-
"""层次2 Query 改写（app 侧单一实现，plan-query-intent-rewrite-wiring）。

不跨包 import 联邦 rewrite_node（红线：application 间不直引）；不复制 KS 的商品名
抽取语义。本件只做"多轮指代消解 → standalone question"，产出内核 RewriteResult。

设计：
- LLM 由调用方注入（handler 用 planner_runtime.llm = build_chat_model()），这里不自建客户端。
- 无历史 / 无 LLM / 任何异常 → passthrough（不阻断主链路，与联邦 main_agent.py:474 同款降级）。
- prompt 内联（单一实现，零外部文件依赖；文案取自联邦 prompt/rewrite.yaml 的指代消解意图）。
"""

from __future__ import annotations

import logging
from typing import Any

from agent_core.intent import RewriteResult, passthrough

logger = logging.getLogger(__name__)

_REWRITE_SYSTEM = (
    "你是问题改写助手。把用户当前问题结合对话历史改写成独立完整的问题："
    "补全指代（它/那个/上面）和省略的主语，保留原意，不新增信息，不回答问题。"
    "只输出改写后的问题文本，不要解释。"
)


def _format_history(messages: list[Any], limit: int = 6) -> str:
    """把最近 N 条消息格式化为文本（兼容 BaseMessage/dict/裸串）。"""
    lines: list[str] = []
    for msg in (messages or [])[-limit:]:
        if isinstance(msg, dict):
            role = msg.get("role", "")
            text = msg.get("content", "")
        else:
            role = getattr(msg, "type", "") or ""
            text = getattr(msg, "content", "")
        if text:
            label = "用户" if role in ("user", "human") else "助手"
            lines.append(f"{label}: {text}")
    return "\n".join(lines)


async def rewrite_query_for_query(
    query: str,
    messages: list[Any],
    model: Any,
) -> RewriteResult:
    """把 query 结合历史改写成 standalone question；失败/无上下文 passthrough。"""
    context = _format_history(messages)
    if not context or model is None:
        return passthrough(query)
    try:
        from langchain_core.messages import HumanMessage, SystemMessage

        resp = await model.ainvoke([
            SystemMessage(content=_REWRITE_SYSTEM),
            HumanMessage(content=f"对话历史：\n{context}\n\n当前问题：{query}\n\n改写后的问题："),
        ])
        rewritten = (getattr(resp, "content", "") or "").strip()
        if not rewritten or rewritten == query:
            return passthrough(query)
        return RewriteResult(
            rewritten_query=rewritten,
            original_query=query,
            source="llm",
        )
    except Exception as exc:  # noqa: BLE001 - 改写是增强，失败不阻断
        logger.warning("Query 改写失败，回退原文：%s", exc, exc_info=True)
        return passthrough(query)


__all__ = ["rewrite_query_for_query"]
