"""DeterministicPlanner：确定性决策 + 编排执行（Plan-F Phase 2）。

从 ``app/agent/graph.py`` 提炼：决策逻辑（护栏/压缩/L1/LLM 路由）进 ``plan()``，
能力编排（记忆召回/能力调用/反思重试/合成/记忆沉淀）进 ``execute()``。
与 graph 节点**同源**复用模块级函数（router/compact/intent_bridge/memory/longterm），
避免双份逻辑漂移；Phase 3 retire ``app/graph.py`` 后此为唯一确定性实现。
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from typing import Any

from agent_core.guardrails.input_guard import guard_input
from agent_runtime.planner.context_manager import render_snapshot_prompt
from agent_runtime.planner.execution_policy import MEMORY_WRITE, guard_effect
from agent_runtime.planner.protocol import (
    ExecutionContext,
    Plan,
    Planner,
    PlannerContext,
    PlannerRuntime,
    StreamEvent,
)

from agent_server.agent.intent_bridge import l1_route_hint_async
from agent_server.agent.router import decide_route
from agent_server.agent.state import AgentState
from agent_server.config import get_settings
from agent_server.context import build_context_assembler, conversation_cap
from agent_server.memory.longterm import extract_memory_facts, maybe_consolidate, recall, remember
from agent_server.subagents.degradation import has_real_evidence

logger = logging.getLogger(__name__)

_SYNTHESIZE_PROMPT = (
    "你是严谨的助手。只根据下面的证据回答问题；证据不足时明确说明，不要编造。\n"
    "回答用中文，简明扼要，必要时列出来源。"
)


def _extract_code(text: str) -> str:
    """从用户输入中提取代码：优先提取 ```python ... ``` 代码块，否则返回原文。"""
    import re

    patterns = [
        r"```python\s*\n(.*?)```",
        r"```\s*\n(.*?)```",
    ]
    for pattern in patterns:
        match = re.search(pattern, text, re.DOTALL)
        if match:
            return match.group(1).strip()
    return text.strip()


def _message_content(msg: Any) -> str:
    """从 LangChain 消息 / dict / 裸串提取文本（与 compact._msg_content 同构）。"""
    if hasattr(msg, "content"):
        return str(msg.content)
    if isinstance(msg, dict):
        return str(msg.get("content", ""))
    return str(msg)


# A1 层 B 根治（docs/plans/plan-a1-layerB-unbindable-2026-12-02.md）：纯不可绑定指代不送 LLM 路由。
_ANAPHORA = (
    "它", "他", "她", "他们", "它们", "那个", "这个", "这些", "那些", "那它",
    "上面", "刚才", "之前", "前者", "后者", "上述", "其", "那", "这",
)
_ACTION_HINT = (
    "统计", "查询", "多少", "列出", "执行", "代码", "解释", "介绍", "什么是", "怎么", "如何",
    "为什么", "知识库", "文档", "新闻", "最新", "今天", "本周", "上周", "翻译", "写", "画",
    "生成", "对比", "排序", "订单", "销量", "销售额", "库存", "数据",
)
_TIME = ("上个月", "本月", "这个月", "上月", "上周", "本周", "今天", "昨天", "明天", "去年", "今年")
_PARTICLE = ("呢", "吗", "吧", "啊", "的", "了", "还", "再", "？", "?", "。", ".", "！", "!", "，", ",")


def _is_unbindable_followup(q: str, ctx: object) -> bool:
    """极窄判定：纯不可绑定指代追问 → True（应 route=direct 求澄清，不臆测 sql）。

    全部满足才命中：① 非空且 ≤12；② 含指代/省略标记；③ 无任何动作/能力词/内容对象；
    ④ 改写未产出自洽问题（rewritten 空或==原文或 q==原文）；⑤ 去除指代+时间+语气/助词后无剩余内容。
    """
    s = (q or "").strip()
    if not s or len(s) > 12:
        return False
    if not any(a in s for a in _ANAPHORA):
        return False
    if any(v in s for v in _ACTION_HINT):
        return False
    question = getattr(ctx, "question", s) or s
    rewritten = getattr(ctx, "rewritten_query", None)
    if rewritten and rewritten != question and s == rewritten:
        return False  # 改写已产出自洽问题
    residual = s
    for tok in _ANAPHORA + _TIME + _PARTICLE:
        residual = residual.replace(tok, "")
    residual = residual.strip("".join(_PARTICLE))
    return len(residual) == 0

def _plan_from_ctx(ctx: PlannerContext, **kw: Any) -> "Plan":
    """所有 Plan 构造的单一出口（review P2-4）：统一透传意图/改写字段，消除逐处遗漏。"""
    base: dict[str, Any] = dict(
        question=ctx.question,
        workspace_id=ctx.workspace_id,
        knowledge_id=ctx.knowledge_id,
        user_id=ctx.user_id,
        tenant_id=ctx.tenant_id,
        last_snapshot=ctx.last_snapshot,
        intent=ctx.intent,
        rewritten_query=ctx.rewritten_query,
        files=list(getattr(ctx, "files", []) or []),
    )
    base.update(kw)
    return Plan(**base)


def apply_kb_scope(route: str, reason: str, knowledge_id: str) -> tuple[str, str]:
    """选了知识库（knowledge_id 非空）时，只把 direct 改判 rag（2026-11-19 ADR 00XX）。

    用户拍板：选库只压 direct，不压 sql/search/code_execution/mcp——那些是明确能力，
    即使选了库也不该去查向量（如"统计订单销售额"仍走 sql）。blocked 不进本函数
    （安全护栏在更早的 guard 分支返回）。
    """
    if knowledge_id and route == "direct":
        return "rag", f"{reason}；已选知识库，direct 改判 rag"
    return route, reason


class DeterministicPlanner(Planner):
    """确定性 Planner：复刻 graph.py ``route -> (search|rag|sql|direct|mcp) -> synthesize`` 决策与编排。"""

    kind = "deterministic"

    async def plan(self, ctx: PlannerContext) -> Plan:
        settings = get_settings()
        question = ctx.question

        # 输入护栏：PII 脱敏 + prompt injection 检测（opt-in，与 graph.route_node 同源）
        if settings.guard_enabled:
            guard = guard_input(question)
            if guard["blocked"]:
                return _plan_from_ctx(ctx, route="blocked", sub_query="", reason="被输入护栏拦截（injection）")
            question = guard["redacted_text"]

        # 附件事实必须先于向量/启发式路由：LLM 只看到 route_query 文本，
        # 旧实现会在带图提问里产出「当前未见图片附件」这种伪事实，而 _compose 实际用了图。
        # 这里直接按用户上传事实给出可审计理由，正文证据仍由后续 RAG / 直接合成给出。
        if ctx.images or getattr(ctx, "files", None):
            bits: list[str] = []
            if ctx.images:
                bits.append(f"本轮附带 {len(ctx.images)} 张图片")
            ctx_files = getattr(ctx, "files", None) or []
            if ctx_files:
                bits.append(f"本轮附带 {len(ctx_files)} 份文档")
            route, reason = apply_kb_scope(
                "direct", "；".join(bits) + "，作为模型输入参与作答", ctx.knowledge_id
            )
            return _plan_from_ctx(
                ctx, route=route, sub_query=question, reason=reason,
                mcp_server=ctx.mcp_server, mcp_tool=ctx.mcp_tool,
                mcp_params=ctx.mcp_params, images=ctx.images, files=ctx_files,
            )

        # 上下文压缩：多轮会话 token 超阈值时摘要旧消息（与 graph.route_node 同源，
        # 双链路收敛为统一 assembler 入口，行为兼容旧阈值语义）
        if settings.compaction_enabled and ctx.llm is not None:
            model_name = getattr(ctx.llm, "model_name", None) or getattr(ctx.llm, "model", None)
            assembler = build_context_assembler(
                settings, llm=ctx.llm, model=model_name,
            )
            compacted, _report = await assembler.assemble_conversation_only(
                messages=ctx.messages,
                user_message=question,
                conversation_cap=conversation_cap(settings),
            )
            if compacted is not None:
                route, reason = apply_kb_scope("direct", "上下文已压缩，重新路由", ctx.knowledge_id)
                return _plan_from_ctx(ctx, route=route, sub_query=question, reason=reason,
                                      messages=compacted, compacted=True)

        # L1 轻量 short-circuit：高置信 chitchat 直答（与 graph.route_node 同源，eval 基线不受影响）
        # WS-6：async 入口，嵌入计算不阻塞事件循环
        l1_hint = await l1_route_hint_async(question)
        if l1_hint is not None:
            # 选库只压 direct（sql/search 等明确能力保留）
            route, reason = apply_kb_scope(l1_hint, "L1 chitchat short-circuit", ctx.knowledge_id)
            return _plan_from_ctx(ctx, route=route, sub_query=question, reason=reason)

        # 层次2：改写后的 query 用于 LLM 路由与下游检索（sub_query），原始 question 保留供
        # _compose 与历史写回。L1 短路（上方）已用原文跑过，不受影响；eval 基线零改变。
        # review P0-1：改写文本再过一次 guard（防改写 LLM 引入注入），脱敏后送路由。
        route_query = ctx.rewritten_query or question
        if settings.guard_enabled and route_query != question:
            _rg = guard_input(route_query)
            if _rg["blocked"]:
                return _plan_from_ctx(ctx, route="blocked", sub_query="",
                                      reason="改写文本被输入护栏拦截")
            route_query = _rg["redacted_text"]

        # A1 层 B 根治：纯不可绑定指代追问（无可绑定祖先/无内容/改写未解）不送 LLM 路由，
        # route=direct（请求澄清），不让路由层臆测"承接上文统计"→sql。不动 eval 基线/heuristic/prompt/intent→route。
        if _is_unbindable_followup(route_query, ctx):
            return _plan_from_ctx(ctx, route="direct", sub_query=route_query,
                                  reason="不可绑定指代/缺对象的追问，缺上下文，请求澄清",
                                  mcp_server=ctx.mcp_server, mcp_tool=ctx.mcp_tool,
                                  mcp_params=ctx.mcp_params, images=ctx.images)

        # LLM 主路由：失败自动回退确定性启发式（decide_route 内部处理）
        decision = await decide_route(ctx.llm, route_query)
        # 选库只压 direct（sql/search/code/mcp 等明确能力保留）
        route, reason = apply_kb_scope(decision.capability, decision.reason, ctx.knowledge_id)
        return _plan_from_ctx(ctx, route=route, sub_query=decision.sub_query, reason=reason,
                              mcp_server=ctx.mcp_server, mcp_tool=ctx.mcp_tool,
                              mcp_params=ctx.mcp_params, images=ctx.images)

    async def execute(
        self,
        plan: Plan,
        runtime: PlannerRuntime,
        ctx: ExecutionContext | None = None,
    ) -> AsyncIterator[StreamEvent]:
        settings = get_settings()
        question = plan.question or plan.sub_query or ""
        workspace_id = plan.workspace_id
        images = list(plan.images)  # 会话传图：重规划时回填，避免丢失（plan-image-qa-fullstack）
        files_list = list(plan.files)  # 会话文档：重规划时回填，避免丢失

        yield StreamEvent(type="route", payload={"capability": plan.route, "reason": plan.reason})
        # 层次2：意图/改写作为 status 事件带出（复用既有 type，零前端门禁变更）
        # review P2-7：只发标签与长度/变更标志，不发改写全文（缩小隐私出站面）。
        if plan.intent or plan.rewritten_query:
            yield StreamEvent(type="status", payload={
                "phase": "intent",
                "intent": plan.intent,
                "rewrite_changed": bool(plan.rewritten_query and plan.rewritten_query != plan.question),
                "rewrite_len": len(plan.rewritten_query),
            })
        if plan.route == "blocked":
            yield StreamEvent(type="answer", payload={"text": "抱歉，您的输入包含不安全的内容，请重新描述。"})
            return

        # 记忆召回（决策后执行期；pool 为 None 时跳过——memory 依赖 DB 池）
        # 经 MemoryGate 门控：去重/冲突消解/预算内取 top（P2 接线，settings.memory_gate_top_k 控制条数）
        memory_notes: list[str] = []
        if settings.memory_enabled and runtime.pool is not None:
            if getattr(settings, "memory_gate_top_k", 5) > 0:
                from agent_runtime.context.memory_gate import MemoryGate, gate_recall

                gate = MemoryGate(top_k=settings.memory_gate_top_k)
                memory_notes = await gate_recall(
                    lambda question: recall(runtime.pool, workspace_id, question, tenant_id=plan.tenant_id),
                    question,
                    gate=gate,
                )
            else:
                memory_notes = await recall(runtime.pool, workspace_id, question, tenant_id=plan.tenant_id)
            if memory_notes:
                yield StreamEvent(type="memory", payload={"notes": memory_notes})

        # 能力调用 + 反思重试：证据为空且未到上限时回到 plan 重新决策（与 synthesize_node 同源）
        # 统一执行边界（P0 路径A）：能力调用经 execution() + delegate 受组合治理，
        # 与 graph 控制平面共享同一执行边界契约。记忆召回/合成/沉淀是 Planner 编排，
        # 非 Capability 组合，不走 delegate；反思重试在边界内顺序调用，步数累计（max_steps=20 充裕）。
        async with runtime.execution():
            iterations = plan.iterations
            original_snapshot = plan.last_snapshot
            while True:
                evidence = await self._run_capability(plan, runtime, workspace_id, question)
                yield StreamEvent(
                    type="evidence",
                    payload={"node": plan.route, "count": len(evidence), "preview": evidence[0][:200] if evidence else ""},
                )
                has_real = has_real_evidence(evidence)  # 判据单一来源，见 subagents/degradation.py
                if not has_real and plan.route != "direct" and iterations < settings.max_iterations:
                    iterations += 1
                    plan.iterations = iterations
                    previous_route = plan.route
                    plan = await self.plan(
                        PlannerContext(
                            question=question,
                            workspace_id=workspace_id,
                            user_id=plan.user_id,
                            tenant_id=plan.tenant_id,
                            messages=[],
                            llm=runtime.llm,
                            images=images,
                            files=files_list,
                            intent=plan.intent,              # P3-9: re-plan 继承意图/改写，观测连续
                            rewritten_query=plan.rewritten_query,
                            # P0-5：re-plan 不得丢副作用策略（评测态降级成生产态即 Fail Closed 失效）
                            execution_policy=(
                                ctx.execution_policy
                                if ctx is not None
                                else getattr(runtime, "execution_policy", None)
                            ),
                        )
                    )
                    # re-plan 新建的 Plan 不携带原快照，回填避免丢失（WS-2）
                    if not plan.last_snapshot:
                        plan.last_snapshot = original_snapshot
                    yield StreamEvent(
                        type="replan",
                        payload={
                            "iteration": iterations,
                            "from_route": previous_route,
                            "to_route": plan.route,
                            "reason": "evidence_insufficient",
                        },
                    )
                    continue
                break

            # 合成 + 记忆沉淀（与 synthesize_node 同源）
            # compaction 路径：plan() 把摘要写入 messages，这里消费它作为合成上下文
            context_messages = plan.messages
            # 多模态：带图请求用 VL 模型合成（plan-image-qa-fullstack）。
            vl_llm = None
            if images:
                from agent_server.agent.llm import build_vl_model

                vl_llm = build_vl_model()
            answer = await self._compose(
                question,
                evidence,
                memory_notes,
                runtime.llm,
                context_messages,
                snapshot=plan.last_snapshot,
                images=images,
                vl_llm=vl_llm,
                files=files_list,
                on_usage=runtime._on_llm_usage,
            )
            if settings.memory_enabled and runtime.pool is not None:
                # P0-5：记忆沉淀是写效果；评测态下即使误注入 pool 也必须 Fail Closed。
                guard_effect(MEMORY_WRITE)
                facts = None
                if settings.memory_extraction_enabled and runtime.llm is not None:
                    facts = await extract_memory_facts(runtime.llm, question, answer)
                await remember(runtime.pool, workspace_id, f"Q: {question}\nA: {answer}", facts=facts, tenant_id=plan.tenant_id)
                await maybe_consolidate(runtime.pool, workspace_id, tenant_id=plan.tenant_id)
            yield StreamEvent(type="status", payload={"phase": "usage", **self._status_payload(runtime)})
            yield StreamEvent(type="answer", payload={"text": answer})

    @staticmethod
    def _status_payload(runtime: PlannerRuntime) -> dict:
        """过程明细 payload：只搬平台自己已经记下的真实数值，不新造、不外发原文。

        刻意不含的三类字段（各有原因，勿"顺手补上"）：
        - ``args`` / ``result``：资料原文不得进对外推送（1.2 基线 4）。
        - ``error`` 文本：异常原文属内部细节，只报成/败布尔。
        - 费用：内核无模型定价表，``cost_used`` 恒为 0——报 0 会被读成"平台算错了钱"，
          而「没有的字段不显示」优先于「显示 0」；金额只看模型供应方账单页。
        - 模型 / 提示词版本：默认路径这两栏无数据承载（注入的是 FallbackChatModel，
          没有 ``model`` 属性；``StepForensic`` 亦无 ``prompt_version``），故只报技能与
          工具版本指纹。
        """
        ctx = runtime.context
        steps = []
        if ctx is not None:
            for s in ctx.steps:
                forensic = s.forensic or {}
                steps.append(
                    {
                        "index": s.index,
                        "name": s.name,
                        "latency_ms": round(s.latency * 1000, 1),
                        "tokens": s.tokens,
                        "failed": bool(s.error),
                        "capability_name": forensic.get("capability_name"),
                        "capability_version": forensic.get("capability_version"),
                        "tool_name": forensic.get("tool_name"),
                        "tool_version": forensic.get("tool_version"),
                    }
                )
        return {
            "tokens_used": ctx.tokens_used if ctx is not None else 0,
            "steps": steps,
        }

    async def _run_capability(
        self, plan: Plan, runtime: PlannerRuntime, workspace_id: str, question: str
    ) -> list[str]:
        """按 Plan.route 经 runtime.delegate（capability_guard 组合治理）执行能力，结果归一化为 evidence 列表。"""
        if plan.route == "direct":
            return []
        if plan.route == "code_execution":
            code = _extract_code(plan.sub_query or question)
            result = await runtime.delegate("code_execution", code=code)
            if isinstance(result, dict):
                stdout = result.get("stdout", "")
                stderr = result.get("stderr", "")
                backend = result.get("backend", "")
                evidence = [f"[沙箱执行 ({backend})]\nstdout:\n{stdout}"]
                if stderr:
                    evidence.append(f"stderr:\n{stderr}")
                return evidence
            return [str(result)]
        if plan.route == "mcp":
            if runtime.mcp_manager is None:
                return ["MCP 未启用"]
            state = AgentState(
                question=question,
                sub_query=plan.sub_query or question,
                user_id=plan.user_id,
                workspace_id=workspace_id,
                tenant_id=plan.tenant_id,
                mcp_server=plan.mcp_server,
                mcp_tool=plan.mcp_tool,
                mcp_params=plan.mcp_params,
            )
            result = await runtime.delegate("mcp", state=state, mcp_manager=runtime.mcp_manager)
        else:
            kwargs: dict[str, Any] = {"query": plan.sub_query or question}
            if plan.route == "rag":
                kwargs["workspace_id"] = workspace_id
                # 知识范围（plan-knowledge-base-model）：Plan 携带的 knowledge_id 透传到协议
                kwargs["knowledge_id"] = plan.knowledge_id
            elif plan.route == "sql":
                kwargs["llm"] = runtime.llm
            result = await runtime.delegate(plan.route, **kwargs)
        if isinstance(result, dict):
            return list(result.get("evidence") or [])
        return list(result or [])

    async def _compose(
        self,
        question: str,
        evidence: list[str],
        memory_notes: list[str],
        llm,
        context_messages: list[Any] | None = None,
        snapshot: dict[str, Any] | None = None,
        images: list[str] | None = None,
        vl_llm=None,
        files: list[dict[str, str]] | None = None,
        on_usage=None,
    ) -> str:
        """答案合成：无 LLM 走模板拼装，有 LLM 走证据约束提示（与 graph._compose 同源）。

        ``context_messages``：compaction 摘要消息（plan() 写入 notes["messages"]），
        作为「对话上下文」并入提示，使摘要真正参与合成（P1 修正：此前摘要被丢弃）。
        ``snapshot``：上一轮执行的结构化快照（WS-2），经 ``render_snapshot_prompt``
        渲染为「任务状态」块结构化注入，不进对话历史存储。
        """
        snapshot_text = render_snapshot_prompt(snapshot)
        if llm is None:
            parts = [f"（无 LLM 模式）针对问题「{question}」收集到的证据："]
            if evidence:
                parts.extend(f"- {e}" for e in evidence)
            else:
                parts.append("- 无")
            if memory_notes:
                parts.append("相关历史记忆：" + "；".join(memory_notes))
            if context_messages:
                parts.append("对话上下文：" + "；".join(_message_content(m) for m in context_messages))
            if snapshot_text:
                parts.append(snapshot_text)
            return "\n".join(parts)
        blocks = [f"## 证据\n{i}. {e}" for i, e in enumerate(evidence, start=1)] or ["## 证据\n（无）"]
        if memory_notes:
            blocks.append("## 历史记忆\n" + "\n".join(f"- {m}" for m in memory_notes))
        if context_messages:
            context_text = "\n".join(
                _message_content(m) for m in context_messages
            )
            blocks.append("## 对话上下文\n" + context_text)
        if snapshot_text:
            blocks.append("## 任务状态\n" + snapshot_text)
        if files:
            file_blocks = []
            for f in files:
                name = (f.get("name") or "文件").strip()
                text = (f.get("text") or "").strip()
                if text:
                    file_blocks.append(f"### {name}\n{text}")
            if file_blocks:
                blocks.append("## 附带文件内容\n" + "\n\n".join(file_blocks))
        blocks.append(f"## 问题\n{question}")
        blocks_text = "\n\n".join(blocks)
        # 会话传图（plan-image-qa-fullstack）：有图 + VL 客户端 ⇒ 用多模态 message；
        # 否则逐字保持原纯文本调用（零回归面）。
        if images and vl_llm is not None:
            user_content: list[dict[str, Any]] = [{"type": "text", "text": blocks_text}]
            for img in images:
                user_content.append({
                    "type": "image_url",
                    "image_url": {"url": img},  # img 已是 data URI（_resolve_images 转换）
                })
            raw = await vl_llm.ainvoke(
                [
                    {"role": "system", "content": _SYNTHESIZE_PROMPT},
                    {"role": "user", "content": user_content},
                ]
            )
            # VL client 是裸 ChatOpenAI（不走 FallbackChatModel.on_usage），
            # 必须在这里把响应 usage 显式记入当前 ExecutionContext，否则图片任务永远 0。
            if on_usage is not None:
                from agent_core.llm.fallback import FallbackChatModel

                tokens = FallbackChatModel._extract_usage(raw)
                if tokens > 0:
                    on_usage(tokens, 0.0)
        else:
            raw = await llm.ainvoke(
                [
                    {"role": "system", "content": _SYNTHESIZE_PROMPT},
                    {"role": "user", "content": blocks_text},
                ]
            )
        return raw.content if hasattr(raw, "content") else str(raw)
