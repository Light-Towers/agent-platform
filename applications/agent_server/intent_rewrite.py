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
import re
from typing import Any

from agent_core.intent import RewriteResult, passthrough

logger = logging.getLogger(__name__)

_REWRITE_SYSTEM = (
    "你是问题改写助手。把用户当前问题结合对话历史改写成独立完整的问题："
    "只补代词指代（它/那个/上面）所指的具体对象，保留原意，不回答问题。"
    "严格边界：不要把相对时间词（上个月/本周/去年）改成具体日期或时间窗，"
    "不要新增用户未提及的实体，不要改变问题的能力指向（统计/查询/解释/创作）。"
    "当前问题若无代词、无省略、语义已完整，原样输出，不要改写。"
    "只输出改写后的问题文本，不要解释。"
)


def _is_over_rewrite(original: str, rewritten: str) -> bool:
    """过度改写守卫（启发式，无 LLM）：长度膨胀超 2 倍或引入原文没有的能力关键词 ⇒ 判为过度，passthrough。

    修 quality-followups A1：单轮"那它上个月呢"被补时间词致路由偏移，这类过度改写宁可不改。
    """
    if len(rewritten) > len(original) * 2 + 4:
        return True
    ability_words = ("统计", "查询", "多少条", "列出", "执行", "代码")
    if any(w in rewritten and w not in original for w in ability_words):
        return True
    return False


def _no_unsupported_addition(original: str, rewritten: str, history_text: str) -> bool:
    """根治改写层偏移：rewritten 不得引入原文 + 历史之外的事实性新增。

    目前检测数字/数值（最常见的幻觉事实，且不需 NER）：rewritten 中出现的每个数字
    必须逐字出现在 original 或 history_text 中，否则判为不支持新增 => passthrough。
    纯增删词、重排、补指代对象（对象来自历史）不受影响。无数字则不触发。
    """
    allowed = (original or "") + "\n" + (history_text or "")
    for num in re.findall(r"\d+(?:\.\d+)?", rewritten or ""):
        if num not in allowed:
            return True
    return False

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
        if _is_over_rewrite(query, rewritten):
            logger.info("改写过度，回退原文：%r -> %r", query, rewritten)
            return passthrough(query)
        if _no_unsupported_addition(query, rewritten, context):
            logger.info("改写引入原文/历史之外的事实性新增，回退原文：%r -> %r", query, rewritten)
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
