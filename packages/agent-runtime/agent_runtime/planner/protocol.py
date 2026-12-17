"""Planner 协议（Plan-F Phase 2）：决策 plan() + 编排 execute()。

契约 P1：``plan(ctx) -> Plan``（决策）+ ``execute(plan, runtime) -> AsyncIterator[StreamEvent]``（执行）。

- 决策（plan）只回答「本次走哪条能力链路」，不持有执行语义；
- 执行（execute）按 Plan 编排能力调用，retry/超时/熔断等执行边界由 Runtime
  （``CapabilityRegistry.execute`` 的统一边界）承载；
- 事件（StreamEvent）与 SSE 出口事件同构（type + payload），Phase 3 切换出口时可直传。

组合治理（Phase 3）：PlannerRuntime 承载 ``max_capability_depth`` / ``max_steps`` 与
``capability_guard``（步数上限 / 循环检测 / 深度上限），约束「Agent 动态组合 Capability」的
agentic 路径——deterministic 静态 DAG 天然无环，无需也不使用该护栏（不过度设计）。

实现可放在任意侧（app=deterministic / 联邦=agentic），协议保持中立。
"""

from __future__ import annotations

import asyncio
import contextvars
import hashlib
import json
import time
import uuid
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from agent_runtime.effect_contract import EffectContract
from agent_runtime.forensic import StepForensic
from agent_runtime.planner.durability import (
    ExecutionNotOwned,
    ExecutionOwnershipStore,
    InMemoryExecutionOwnershipStore,
    reap_stale_executions,
)
from agent_runtime.planner.execution_policy import (
    EvaluationExecutionPolicy,
    bind_policy,
    guard_effect,
    unbind_policy,
)
from agent_runtime.trajectory.models import TrajectoryStep

StreamEventType = Literal["route", "evidence", "memory", "answer", "error", "status", "replan", "suspended"]


class ExecutionSuspended(Exception):
    """执行挂起信号：Capability 返回 ``__awaitable__`` 标记，执行暂停等待外部回调。

    非业务异常——是控制流信号，被 ``_run_graph_in_place`` 捕获后保存 checkpoint
    并产出 ``suspended`` 事件。同步 Capability 路径不触发。
    """

    def __init__(
        self,
        task_id: str,
        node_id: str | None = None,
        kind: Any = None,
    ) -> None:
        self.task_id = task_id
        self.node_id = node_id
        # 挂起在等谁：外部系统（EXTERNAL，默认 None）还是人工审批（HUMAN）。上层据此写
        # 不同的 ExecutionStatus（WAITING_EXTERNAL / WAITING_HUMAN）——写错状态会让
        # HumanTaskResolver.resolve_and_resume 的 `status is WAITING_HUMAN` 条件永不命中。
        self.kind = kind
        super().__init__(
            f"execution suspended: task_id={task_id} node_id={node_id} "
            f"kind={getattr(kind, 'value', kind)}"
        )

# 当前执行上下文绑定的 Runtime（在 ``execution()`` 边界内 set，边界外为 None）。
# 供嵌套 Capability 执行器（如 Workflow Capability 内部执行子 Capability）获取 Runtime 并经
# ``delegate`` 受组合治理，避免绕过护栏（架构契约：Capability→Capability 须经 Runtime）。
_runtime_var: contextvars.ContextVar["PlannerRuntime | None"] = contextvars.ContextVar(
    "planner_runtime", default=None
)


def get_current_runtime() -> "PlannerRuntime | None":
    """获取当前执行边界内的 PlannerRuntime（不在 execution() 边界内返回 None）。

    嵌套 Capability 执行器（Workflow / Agent Capability）经此拿到 Runtime，调用 ``delegate``
    执行子 Capability，复用同一执行上下文（预算 / 调用栈 / trace）受治理。
    """
    return _runtime_var.get()


class StreamEvent(BaseModel):
    """统一流式事件：type + payload。

    与现有 SSE 出口事件（``{"type": ..., ...}``）同构，Phase 3 直接展开 payload 即可直传。
    """

    type: StreamEventType
    payload: dict[str, Any] = Field(default_factory=dict)


class Plan(BaseModel):
    """一次决策结果：执行模式 + 能力选择 + 可选执行图。

    ``mode``（Plan-F 执行链打通）：标识本次执行的路径——

    - ``deterministic``：单 route 调用（现有 DeterministicPlanner，route 必填）；
    - ``graph``：多 Capability 组合计划，``graph`` 携带 ExecutionGraph，经 PolicyValidator +
      execute_graph 执行（GraphPlanner）；
    - ``agentic``：LLM 自主 function-calling（AgenticPlanner，不经 ExecutionGraph）。

    ``graph`` 类型为 ``Any`` 以避免 protocol ↔ execution_graph 循环导入，实际为
    ``ExecutionGraph | None``。``mode="graph"`` 时 ``graph`` 必须非空。

    字段归属（Plan.notes 解耦后）：
    - ``question`` / ``last_snapshot``：决策期输入（与 PlannerContext 对应字段同源）；
    - ``workspace_id`` / ``user_id`` / ``session_id`` / ``planner_name``：身份/轨迹元数据；
    - ``messages`` / ``compacted``：对话状态（与 ConversationContext 对应）；
    - ``constraints``：任务约束（与 TaskState.constraints 对应）；
    - ``iterations``：重规划计数；
    - ``kwargs``：单 route delegate 调用参数（execute_plan else 分支）。
    """

    mode: Literal["deterministic", "workflow", "graph", "agentic"] = "deterministic"
    route: str = ""
    sub_query: str = ""
    reason: str = ""
    question: str = ""
    workspace_id: str = "default"
    knowledge_id: str = ""  # 知识范围（rag capability 过滤键；空 = 全部知识库）
    user_id: str = "default"
    tenant_id: str = "default"
    session_id: str = ""
    planner_name: str = ""
    last_snapshot: dict[str, Any] | None = None
    messages: list[Any] = Field(default_factory=list)
    compacted: bool = False
    iterations: int = 0
    constraints: dict[str, Any] = Field(default_factory=dict)
    kwargs: dict[str, Any] = Field(default_factory=dict)
    mcp_server: str = ""
    mcp_tool: str = ""
    mcp_params: dict[str, Any] = Field(default_factory=dict)
    execution_mode: str = ""
    graph: Any = None
    # 会话上传图片（data URI 列表，plan-image-qa-fullstack-2026-11-23）；空 = 纯文本请求。
    # 带默认值，旧调用方零影响；deterministic 的 _compose 据此切换多模态合成。
    images: list[str] = Field(default_factory=list)
    # 会话上传文档：[{name, text}]，注入合成 prompt；空 = 无附件。
    files: list[dict[str, str]] = Field(default_factory=list)
    # 层次2：透传 handler 早段算出的意图/改写，供 execute 发 status 事件与响应回显。
    intent: str = ""
    rewritten_query: str = ""


class PlannerContext(BaseModel):
    """决策输入：问题 + 会话上下文。

    ``messages`` 为宽松列表（兼容 LangChain BaseMessage / dict / tuple 等形态），
    由具体 Planner 实现自行解析；``llm`` 为决策期 LLM（路由/压缩/抽取共用）。
    """

    model_config = ConfigDict(arbitrary_types_allowed=True)

    question: str
    workspace_id: str = "default"
    knowledge_id: str = ""  # 知识范围（rag capability 过滤键；空 = 全部知识库）
    user_id: str = "default"
    tenant_id: str = "default"
    messages: list[Any] = Field(default_factory=list)
    llm: Any = None
    # WS-2：上一轮执行的结构化快照（task/execution 层），由 app 层从 thread
    # 持久化读出并注入；Planner 在 prompt 组装时结构化消费（不进对话历史存储）。
    last_snapshot: dict[str, Any] | None = None

    # MCP 路由参数（route=mcp 时透传，可选；与 app/agent/state.py AgentState 对应字段一致）
    mcp_server: str = ""
    mcp_tool: str = ""
    mcp_params: dict[str, Any] = Field(default_factory=dict)

    # 上一轮执行的结构化快照（与 last_snapshot 同义，供 Planner 在 prompt 组装时消费）
    previous_execution: dict[str, Any] | None = None

    # Context Governance：经 ContextGovernor 治理后的 Memory 字符串列表
    #（Select → Recall → Authorize → Validate → QualityScore）。
    # 由 app 层在构建 PlannerContext 前调 governor.govern_memories() 填充；
    # Planner 在 prompt 组装时注入这些已治理的记忆（空列表 = 无可用记忆或 Governor 未接入）。
    governed_memories: list[str] = Field(default_factory=list)

    # 会话上传图片（data URI 列表，plan-image-qa-fullstack-2026-11-23）。
    images: list[str] = Field(default_factory=list)

    # 会话上传文档：[{name, text}]，后端已抽文本；注入 prompt 供当场问答（不入知识库）。
    files: list[dict[str, str]] = Field(default_factory=list)

    # 层次2（plan-query-intent-rewrite-wiring）：handler 早段算出的意图标签与改写后 query。
    # 带默认值，旧调用方零影响；intended 为空 = 未启用/降级，Planner 用 question 原文。
    intent: str = ""
    rewritten_query: str = ""

    # P0-5：统一副作用策略。默认 None = 生产行为完全不变；评测路径显式注入。
    # 重规划构造的新 PlannerContext 必须透传本字段，否则评测态会丢失。
    execution_policy: EvaluationExecutionPolicy | None = None


@dataclass(frozen=True)
class ExecutionIdentity:
    """执行身份/租户标识：替代 Plan.notes 中的 workspace_id / user_id。

    生命周期：随 ExecutionContext 创建，随 execution 结束销毁。
    用于：trace / audit / authorization / memory namespace / tenant isolation

    V3 §0.5 三层 ID 关系：
    - session_id：对话/业务会话上下文（跨多次 AgentRun）
    - agent_run_id：一次 Agent 目标执行（跨多次 Execution / retry）
    - execution_id：Runtime 可恢复、可调度的执行单元（全局唯一，不可复用）
    """
    execution_id: str
    workspace_id: str = "default"
    user_id: str = "default"
    tenant_id: str = "default"


class CapabilityCompositionError(RuntimeError):
    """Capability 组合治理违规：步数超限 / 循环调用 / 嵌套过深（agentic 组合路径）。"""


class PlanningFeedback(StrEnum):
    """Planner 重规划反馈原因：与 Capability 执行异常严格分离。

    语义边界（架构契约）：
    - Capability 执行异常（timeout / circuit / tool unavailable）→ Capability Runtime 处理（retry / fallback）；
    - PlanningFeedback（证据不足 / 路由不匹配）→ Planner 处理（re-plan）。
    不得将 PlanningFeedback 下沉为 CapabilityRuntime retry，反之亦然。
    """

    EVIDENCE_EMPTY = "evidence_empty"
    EVIDENCE_INSUFFICIENT = "evidence_insufficient"
    ROUTE_MISMATCH = "route_mismatch"
    NEED_MORE_INFORMATION = "need_more_information"
    TOOL_RESULT_SUGGESTS_REPLAN = "tool_result_suggests_replan"


@dataclass
class ExecutionContext:
    """单次 Planner execution 的执行上下文（预算 + 调用栈 + 元数据）。

    架构契约：绑定一次 execution（由 ``PlannerRuntime.execution`` 入口创建），所有嵌套
    Capability 共享。经 ``PlannerRuntime`` 的 ``contextvars`` 按 asyncio task 隔离——异 session
    并发互不干扰，同 task 链内共享同一预算。

    预算语义（与 ``PlannerRuntime.max_steps`` / ``max_capability_depth`` 对齐）：
    - ``step_count``：累计 Capability 调用数（只增不减，顺序 + 嵌套共享）；
    - ``call_stack``：当前嵌套调用栈（enter append / exit pop），``call_depth = len(call_stack)``。

    P2-1 计量聚合（tokens / cost）：
    - ``tokens_used`` / ``cost_used``：单次执行内累计 token 数与费用；
    - ``max_tokens`` / ``max_cost``：可选上限，超限抛 ``CapabilityCompositionError``；
    - 计量源在 ``agent-core`` llm client 层（P2-2），本类只做聚合器 + 闸门。
    """

    execution_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    identity: ExecutionIdentity | None = None
    step_count: int = 0
    call_stack: list[str] = field(default_factory=list)
    max_steps: int = 20
    max_depth: int = 4
    deadline: float | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    # P2-1：tokens / cost 聚合（计量点由 agent-core llm client 层提供）
    tokens_used: int = 0
    cost_used: float = 0.0
    max_tokens: int | None = None
    max_cost: float | None = None
    # P3-1：逐步明细（capability / args / result / latency / tokens / error），供 Trajectory 持久化
    steps: list[TrajectoryStep] = field(default_factory=list)
    # P5-1：语义循环指纹（capability + 归一化 args），重复指纹拒绝继续（需 enable_loop_fingerprint 开启）
    fingerprints: set[str] = field(default_factory=set)
    loop_fingerprint: bool = False
    # §HA：执行所有权丢失检测（split-brain 的 A 侧）。心跳协程发现租约被新 owner 接管后
    # 置 True，执行循环逐层检查后协作式中止，避免旧 owner 继续产生副作用。
    ownership_lost: bool = False
    # §HA：本次执行持有的 lease owner 标识（供心跳/ownership-loss 检测用）。
    lease_owner: str | None = None
    # V3-1：本次执行持有的 ownership generation（takeover 时单调递增）。
    # checkpoint save 带此值做 generation fencing——旧 owner 用过期 generation 写被拒。
    lease_generation: int | None = None
    # V3 §10：企业级平台执行上下文字段（全部向后兼容，默认值不破坏现有调用方）
    # 三层 ID：session > agent_run > execution（§0.5）
    agent_run_id: str | None = None
    session_id: str | None = None
    # 租户 / 认证 / 授权
    tenant_id: str | None = None
    principal: str | None = None
    authorization_context: dict[str, Any] = field(default_factory=dict)
    # 可观测性
    trace_id: str | None = None
    # 取消令牌（asyncio.Event 或外部信号）
    cancellation_token: Any = None
    # P0-5：随执行绑定的副作用策略（由 PlannerRuntime.execution 注入）。
    execution_policy: EvaluationExecutionPolicy | None = None

    @property
    def call_depth(self) -> int:
        """当前嵌套深度（调用栈长度）。"""
        return len(self.call_stack)

    def enter_capability(self, name: str, kwargs: dict[str, Any] | None = None) -> None:
        """进入 Capability：步数预算 → 循环检测 → 深度上限 → 语义指纹，超限抛 CapabilityCompositionError。

        P5-1 语义指纹：对 ``(name, 归一化 kwargs)`` 求指纹，重复指纹（同一 Capability 同入参再次
        调用，如 ``A → B → A'`` 同 args）拒绝继续——比 ``name in call_stack`` 仅查即时重入
        更宽，能拦「绕一圈回来重复调用」的语义循环，又不误伤「不同入参的同名 Capability」。
        """
        if self.step_count >= self.max_steps:
            raise CapabilityCompositionError(
                f"Capability 组合步数超上限（max_steps={self.max_steps}）"
            )
        if name in self.call_stack:
            raise CapabilityCompositionError(
                f"Capability 循环调用检测: {' -> '.join([*self.call_stack, name])}"
            )
        if len(self.call_stack) >= self.max_depth:
            raise CapabilityCompositionError(
                f"Capability 嵌套深度超上限（max_depth={self.max_depth}）"
            )
        fp = _fingerprint(name, kwargs or {})
        if self.loop_fingerprint and fp in self.fingerprints:
            raise CapabilityCompositionError(
                f"语义循环检测：重复调用 {name}（同入参已执行过），拒绝继续"
            )
        self.fingerprints.add(fp)
        self.step_count += 1
        self.call_stack.append(name)

    def exit_capability(self) -> None:
        """退出 Capability：仅弹出调用栈，步数预算不回退（累计计数）。"""
        if self.call_stack:
            self.call_stack.pop()

    def record_usage(self, tokens: int = 0, cost: float = 0.0) -> None:
        """记录本次执行的 token / 费用消耗（P2-1 聚合器）。

        累计到 ``tokens_used`` / ``cost_used``；若设置了 ``max_tokens`` / ``max_cost``
        上限且累计值超限，抛 ``CapabilityCompositionError``（与步数/深度/循环护栏同级）。

        调用方（Planner / agent-core llm client）在每次 LLM 调用后传入本次 usage，
        本方法只做聚合 + 闸门，不关心计量来源。
        """
        self.tokens_used += tokens
        self.cost_used += cost
        if self.max_tokens is not None and self.tokens_used > self.max_tokens:
            raise CapabilityCompositionError(
                f"tokens 用量超上限（used={self.tokens_used}, max={self.max_tokens}）"
            )
        if self.max_cost is not None and self.cost_used > self.max_cost:
            raise CapabilityCompositionError(
                f"费用超上限（used={self.cost_used:.4f}, max={self.max_cost:.4f}）"
            )

    def record_step(
        self,
        name: str,
        args: dict[str, Any],
        result: Any = None,
        error: str | None = None,
        latency: float = 0.0,
        tokens: int = 0,
        forensic: dict[str, Any] | None = None,
    ) -> None:
        """记录一次 Capability 调用明细（P3-1 Trajectory 来源）。

        ``index`` 取当前 ``steps`` 长度（同 execution 内从 0 递增），保证 replay 顺序。
        ``forensic`` 为 V3-9 per-step 版本指纹（StepForensic.to_dict()）。
        """
        self.steps.append(
            TrajectoryStep(
                name=name,
                args=args,
                result=result,
                error=error,
                latency=latency,
                tokens=tokens,
                index=len(self.steps),
                forensic=forensic,
            )
        )


class PlannerRuntime:
    """执行期依赖句柄：能力注册表必填；llm/mcp_manager/pool 按需注入。

    组合治理（Phase 3）：``max_capability_depth`` / ``max_steps`` 限定「Agent 动态组合 Capability」
    的资源边界；``capability_guard(name)`` 是组合型 Planner（agentic）编排 Capability 时须包裹的
    护栏——步数超限 / 循环调用（同名 Capability 重复入栈）/ 嵌套过深时抛 ``CapabilityCompositionError``。

    由调用方（app lifespan / eval）装配，注入一次、贯穿会话（单例可复用）。

    并发模型（架构审核 P0 落地）：执行期可变状态（步数/调用栈）经 ``contextvars`` 按
    **执行上下文**（asyncio task）隔离——异 session 并发互不干扰；同 session 串行
    （同一 task 链）共享同一护栏预算。单例注入 + 请求隔离，不再出现「一次执行的预算
    被并发请求耗尽」的跨请求污染。

    ``max_capability_depth`` / ``max_steps`` 为不可变配置（注入一次、贯穿会话）。
    """

    def __init__(
        self,
        registry,
        llm: Any = None,
        mcp_manager: Any = None,
        pool: Any = None,
        *,
        max_capability_depth: int = 4,
        max_steps: int = 20,
        max_duration_seconds: float | None = None,
        max_tokens: int | None = None,
        max_cost: float | None = None,
        trajectory_store: Any = None,
        checkpoint_store: Any = None,
        side_effect_store: Any = None,
        enable_loop_fingerprint: bool = False,
        ownership_store: Any = None,
        workspace_id: str = "default",
        user_id: str = "default",
        replica_id: str = "replica",
        post_execution_hooks: list[Any] | None = None,
        awaitable_task_store: Any = None,
        human_task_store: Any = None,
        execution_policy: EvaluationExecutionPolicy | None = None,
    ):
        self.registry = registry
        self.llm = llm
        self.mcp_manager = mcp_manager
        self.pool = pool
        self.max_capability_depth = max_capability_depth
        self.max_steps = max_steps
        self.max_duration_seconds = max_duration_seconds
        self.max_tokens = max_tokens
        self.max_cost = max_cost
        self.trajectory_store = trajectory_store
        self.checkpoint_store = checkpoint_store
        # P0-5：统一副作用策略（默认 None = 生产行为不变）
        self.execution_policy = execution_policy
        # §HA（H2）：副作用审计/幂等存储，运行时 delegate 成功后落库，配合 checkpoint
        # 使 B 接管 resume 时可判断哪些 step 已真正落地（effectively-once 证据）。
        self.side_effect_store = side_effect_store
        self.ownership_store: ExecutionOwnershipStore = (
            ownership_store
            if ownership_store is not None
            else InMemoryExecutionOwnershipStore()
        )
        self.enable_loop_fingerprint = enable_loop_fingerprint
        self._workspace_id = workspace_id
        self._user_id = user_id
        # §HA（C2）：副本标识（如 "agent-a"/"agent-b"），参与 owner identity，
        # 避免多容器下 os.getpid() 撞车（容器内主进程常为 PID 1）。
        self._replica_id = replica_id
        # P2-2 计量接线：把 llm 客户端的 usage 回调接到当前执行的 ExecutionContext。
        # 计量源（agent-core FallbackChatModel）→ 聚合器（ExecutionContext.record_usage）
        # 经 contextvars 按 asyncio task 隔离：LLM 调用发生时取当前执行上下文，跨执行不串。
        if llm is not None and hasattr(llm, "set_on_usage"):
            llm.set_on_usage(self._on_llm_usage)
        # 最近一次执行的 ContextManager snapshot（execute_plan 写入，供下一轮组装消费）
        self.last_snapshot: dict[str, Any] | None = None
        # 最近一次执行的 Trajectory 记录（execute_plan 写入，P3-1 持久化后回写）
        self.last_trajectory: Any = None
        # 执行完成后自动触发的 hooks（如 EpisodicSink / ProceduralSink），
        # 每个 hook 签名：async hook(trajectory: TrajectoryRecord, runtime: PlannerRuntime) -> None
        self.post_execution_hooks: list[Any] = post_execution_hooks or []
        # V3-3: AwaitableTask 持久化（delegate 检测 __awaitable__ 时创建 AwaitableTask）
        self.awaitable_task_store = awaitable_task_store
        # V3 补-1: 人工审批任务（__awaitable__ 且 kind="human" 时经它创建）
        self.human_task_store = human_task_store
        # 执行期上下文（per-request，经 ContextVar 隔离）：execution() 入口创建
        # ExecutionContext 并 set，同 task 链内共享，跨 task 互不干扰。
        self._ctx_var: contextvars.ContextVar[ExecutionContext | None] = contextvars.ContextVar(
            "planner_exec_ctx", default=None
        )

    @property
    def context(self) -> ExecutionContext | None:
        """当前执行上下文（``execution()`` 边界内有效，边界外为 None）。"""
        return self._ctx_var.get()

    def get_effect_contract(self, capability_name: str) -> "EffectContract | None":
        """V3-2：查询 Capability 声明的 EffectContract（未注册 / 未声明返回 None）。

        执行图节点失败时据此决定 retry / recover 动作（``decide_failure_action``）。
        """
        try:
            capability = self.registry.get(capability_name)
        except (KeyError, AttributeError):
            return None
        return getattr(capability, "effect_contract", None)

    def _on_llm_usage(self, tokens: int, cost: float) -> None:
        """P2-2 计量回调：LLM 客户端每次调用后上报 usage → 当前 ExecutionContext 聚合。

        LLM 调用发生在 ``execution()`` 边界内时，取当前上下文计入预算；边界外
        （如 deterministic 静态路径不经 runtime 护栏）回调静默丢弃，不污染跨执行预算。
        """
        ctx = self._ctx_var.get()
        if ctx is not None:
            ctx.record_usage(tokens, cost)

    @property
    def _steps(self) -> int:
        """当前执行上下文的步数计数（兼容既有测试/调试读取）。"""
        ctx = self._ctx_var.get()
        return ctx.step_count if ctx else 0

    @property
    def _call_stack(self) -> list[str]:
        """当前执行上下文的 Capability 调用栈（兼容既有测试/调试读取）。"""
        ctx = self._ctx_var.get()
        return ctx.call_stack if ctx else []

    @asynccontextmanager
    async def execution(
        self, *, validate_composition: bool = True, execution_id: str | None = None
    ) -> AsyncIterator[None]:
        """单次执行边界：创建 ExecutionContext 并绑定，退出时复位。

        语义（架构审核 P1 修正）：``max_steps`` 是「单次执行累计 Capability 调用数」——
        顺序调用（A 退出后再进 B）与嵌套调用同样消耗预算；``max_capability_depth`` 才
        约束同时嵌套深度。调用方（组合型 Planner 的 execute/arun 入口）须用本 scope
        包裹整次执行：预算不跨执行累计，同执行内顺序/嵌套 Capability 共享同一预算。

        生命周期职责（§7.1 / §11 / §HA）：
        - 进入时若 ``validate_composition`` 且 registry 非空，先跑 ``CompositionValidator``
          静态校验（存在性 / 环 / 权限闭包），组合非法则 fail-fast；
        - 进入时经 ``ownership_store`` acquire 执行所有权（租约），并起心跳续租协程；
          退出时 release，stale 执行可由 ``reap_stale`` 回收（跨进程唤醒见 §20）。
        - ``execution_id`` 可显式注入（resume/HA 接管他人执行时传被恢复执行的 id），
          不传则新建——保证 lease 与 checkpoint 绑定同一 execution_id（§HA 修复合并回归）。
        - §HA split-brain 防护：心跳续租带 owner 校验，租约被新 owner 接管时置
          ``ctx.ownership_lost=True``，执行循环逐层检查后协作式中止，避免旧 owner
          继续产生副作用。
        """
        deadline = (
            time.monotonic() + self.max_duration_seconds
            if self.max_duration_seconds is not None
            else None
        )
        eid = execution_id or uuid.uuid4().hex
        ctx = ExecutionContext(
            execution_id=eid,
            max_steps=self.max_steps, max_depth=self.max_capability_depth, deadline=deadline,
            max_tokens=self.max_tokens, max_cost=self.max_cost,
            loop_fingerprint=self.enable_loop_fingerprint,
            identity=ExecutionIdentity(
                execution_id=eid,
                workspace_id=self._workspace_id,
                user_id=self._user_id,
            ),
            execution_policy=self.execution_policy,
        )
        # 组合静态校验（plan 期 fail-fast）：非法组合不进入执行。
        # 仅真实 CapabilityRegistry 具备 assert_composition_valid；测试替身（_FakeRegistry 等）
        # 不强制实现组合校验，跳过（生产运行时始终为真实注册表）。
        if validate_composition and self.registry is not None:
            validator = getattr(self.registry, "assert_composition_valid", None)
            if validator is not None:
                validator()

        # 执行所有权 / 租约
        # §HA（C2）：owner 用 <replica_id>:<uuid>，跨副本唯一——多容器下
        # os.getpid() 可能同为 1（Docker 主进程），会使 heartbeat fencing 失效。
        owner = f"{self._replica_id}:{uuid.uuid4().hex}"
        lease_ttl = self.max_duration_seconds or 300.0
        acquired = await self.ownership_store.acquire(eid, owner, lease_ttl)
        if not acquired:
            # §HA（C1 fail-closed）：lease 被其他副本持有/未过期，立即拒绝执行，
            # 不得进入 _run_graph_in_place——否则破坏 single-active-owner。
            raise ExecutionNotOwned(
                f"未能获取 execution={eid} 的所有权（lease 被其他副本持有或未过期）"
            )
        ctx.lease_owner = owner
        # V3-1：记录本次 acquire 拿到的 generation，供 checkpoint save 做 generation fencing。
        ctx.lease_generation = await self.ownership_store.get_generation(eid)

        hb_task: "asyncio.Task | None" = None
        if lease_ttl is not None:
            async def _heartbeat() -> None:
                try:
                    while True:
                        await asyncio.sleep(lease_ttl / 2)
                        ok = await self.ownership_store.heartbeat(eid, lease_ttl, owner=owner)
                        if not ok:
                            # §HA：租约被新 owner 接管/已过期——标记丢失，执行循环将中止
                            ctx.ownership_lost = True
                            return
                except asyncio.CancelledError:
                    return

            hb_task = asyncio.create_task(_heartbeat())

        # P0-5：把评测策略绑定到当前 asyncio task，写入边界据此 Fail Closed。
        # 生产策略为 None 时 bind_policy 返回 None，零开销且行为不变。
        policy_tokens = bind_policy(self.execution_policy)
        token = self._ctx_var.set(ctx)
        rt_token = _runtime_var.set(self)
        try:
            yield
        finally:
            if hb_task is not None:
                hb_task.cancel()
                try:
                    await hb_task
                except (asyncio.CancelledError, Exception):
                    pass
            await self.ownership_store.release(eid, owner)
            self._ctx_var.reset(token)
            _runtime_var.reset(rt_token)
            unbind_policy(policy_tokens)

    async def reap_stale(self, *, on_stale=None) -> "list[str]":
        """回收 stale 执行（§11 stale execution recovery 生命周期入口）。

        检测租约超时且仍持有的执行，释放所有权并使其 checkpoint 可被 resume 接管。
        跨进程真正唤醒另一副本去 resume 属环境依赖（§20），本方法只完成可单测的
        进程内检测 + 所有权回收。
        """
        return await reap_stale_executions(
            self.ownership_store,
            self.checkpoint_store,
            on_stale=on_stale,
        )

    @asynccontextmanager
    async def capability_guard(self, name: str, kwargs: dict[str, Any] | None = None) -> AsyncIterator[None]:
        """Capability 组合护栏：步数上限 → 循环检测 → 深度上限 → 语义指纹，进入 Capability 前包裹。

        用法（组合型 Planner 编排 Capability 时）：
            async with runtime.execution():
                async with runtime.capability_guard(capability_name, kwargs):
                    result = await runtime.registry.execute(capability_name, **kwargs)

        或经 ``delegate()`` 一步到位（推荐）。护栏状态委托给 ``ExecutionContext``，
        经 contextvars 按 asyncio task 隔离：同 task 链内共享预算（单次执行内累计），
        跨执行（execution 边界）复位。
        """
        ctx = self._ctx_var.get()
        if ctx is None:
            raise CapabilityCompositionError("capability_guard 须在 execution() 边界内使用")
        # P0-5：Capability 执行边界的效果门禁。仅声明 read_only 的 Capability
        # 在评测态放行；无契约/可写契约视为写效果，Fail Closed。
        try:
            _contract = getattr(self.registry.get(name), "effect_contract", None)
        except (KeyError, AttributeError):
            _contract = None
        _effect = "read" if _contract is not None and _contract.is_read_only() else "write"
        guard_effect(_effect, policy=ctx.execution_policy)
        ctx.enter_capability(name, kwargs)
        try:
            yield
        finally:
            ctx.exit_capability()

    async def delegate(self, name: str, **kwargs: Any) -> Any:
        """Capability 委派 API：经 ``capability_guard`` 包裹 ``registry.execute``，计入组合预算。

        架构契约（Plan-F Capability Delegation）：Capability → Capability 组合须经此方法，而非直接调
        ``registry.execute``——确保嵌套调用受步数 / 深度 / 循环护栏治理。Workflow Capability
        内部调其他 Capability 时同样须走 ``delegate``，避免绕过护栏（架构审核 P2：此前
        ``general_qa`` 内部直接调 ``registry.execute`` 不计入预算，现已修正）。

        边界回退：不在 ``execution()`` 边界内时（如 deterministic 静态 DAG 路径——天然
        无环、不使用组合护栏）直接执行不护栏，向后兼容。
        """
        if self._ctx_var.get() is None:
            return await self.registry.execute(name, **kwargs)
        async with self.capability_guard(name, kwargs):
            ctx = self._ctx_var.get()
            t0 = time.monotonic()
            tokens_before = ctx.tokens_used if ctx else 0
            # V3-9: 构建 per-step 版本指纹
            _capability_version = None
            try:
                _capability = self.registry.get(name)
                _capability_version = getattr(_capability, "version", None)
            except (KeyError, AttributeError):
                pass
            _model = getattr(self.llm, "model", None) if self.llm else None
            step_forensic = StepForensic(
                capability_name=name,
                capability_version=_capability_version,
                tool_name=name,
                tool_version=_capability_version,
                model=_model,
            )
            _forensic_dict = step_forensic.to_dict()
            try:
                result = await self.registry.execute(name, **kwargs)
            except Exception as exc:
                if ctx is not None:
                    ctx.record_step(
                        name, kwargs, None, str(exc),
                        time.monotonic() - t0, ctx.tokens_used - tokens_before,
                        forensic=_forensic_dict,
                    )
                raise
            # V3-3: 检测异步 Capability 返回（__awaitable__ 标记）→ 创建 AwaitableTask + 挂起执行
            if (
                isinstance(result, dict)
                and result.get("__awaitable__")
                and ctx is not None
                and self.awaitable_task_store is not None
            ):
                from agent_runtime.awaitable_task import (
                    AwaitableKind,
                    AwaitableState,
                    AwaitableTask,
                )

                # V3 补-1：kind="human" 走 HumanTaskStore（审批语义 + resume_payload 形状），
                # 其余保持原 EXTERNAL 路径逐字不变。未注入 human_task_store 时**退回 EXTERNAL**
                # 并留 warning：挂起仍可用（callback 能收敛），只是没有审批面——那是装配缺口，
                # 不该升级成运行期失败。
                suspend_kind = AwaitableKind.EXTERNAL
                if str(result.get("kind", "")).lower() == "human":
                    if self.human_task_store is not None:
                        from agent_runtime.human_task import HumanTask

                        human = HumanTask(
                            execution_id=ctx.execution_id,
                            step_id=name,
                            prompt=str(result.get("prompt", "")),
                            options=list(result.get("options") or ["approve", "reject"]),
                            deadline=result.get("deadline"),
                            approver=result.get("approver"),
                            context={"capability_name": name, "request": result.get("context") or {}},
                        )
                        task = await self.human_task_store.create(
                            human, generation=ctx.lease_generation
                        )
                        suspend_kind = AwaitableKind.HUMAN
                    else:
                        import logging

                        logging.getLogger(__name__).warning(
                            "capability=%s 请求人工审批但未装配 human_task_store，退回 EXTERNAL 挂起",
                            name,
                        )
                if suspend_kind is AwaitableKind.EXTERNAL:
                    task = AwaitableTask(
                        execution_id=ctx.execution_id,
                        step_id=name,
                        kind=AwaitableKind.EXTERNAL,
                        provider=str(result.get("provider", "unknown")),
                        provider_task_id=str(result.get("task_id", "")),
                        state=AwaitableState.SUBMITTED,
                        metadata={"capability_name": name, "submitted_result": result},
                        # V3 缺口 1：盖上本次执行的 lease generation，使 takeover 后的
                        # zombie writer 写不进回执（见 PgAwaitableTaskStore.save 的 fence）。
                        generation=ctx.lease_generation,
                    )
                    await self.awaitable_task_store.save(task)
                if ctx is not None:
                    ctx.record_step(
                        name, kwargs, result, None,
                        time.monotonic() - t0, ctx.tokens_used - tokens_before,
                        forensic=_forensic_dict,
                    )
                raise ExecutionSuspended(
                    task_id=task.task_id, node_id=name, kind=suspend_kind
                )
            if ctx is not None:
                ctx.record_step(
                    name, kwargs, result, None,
                    time.monotonic() - t0, ctx.tokens_used - tokens_before,
                    forensic=_forensic_dict,
                )
            return result


class Planner(ABC):
    """Planner 协议：决策 + 编排执行。

    实现方约定：
    - ``kind`` 标识实现类型（deterministic / agentic / ...），用于注册与 PLANNER env 选择；
    - ``plan()`` 必须无副作用、可复现（LLM 路由失败须回退确定性启发式）；
    - ``execute()`` 是 async generator，至少产出 route 事件与 answer 事件。
    """

    kind: str = "abstract"

    @abstractmethod
    async def plan(self, ctx: PlannerContext) -> Plan:
        """决策：给定会话上下文，返回本次执行的 Plan。"""

    @abstractmethod
    async def execute(
        self,
        plan: Plan,
        runtime: PlannerRuntime,
        ctx: ExecutionContext | None = None,
    ) -> AsyncIterator[StreamEvent]:
        """编排执行：按 Plan 依次调用能力、合成答案，产出统一流式事件。

        ``ctx`` 为可选执行上下文（预算 + 调用栈 + 元数据），由调用方在 execution 入口
        创建并传入，所有嵌套 Capability 共享同一预算。未传入时由 Runtime 内部护栏
        （``capability_guard``）承载组合治理，向后兼容。
        """


def _fingerprint(name: str, kwargs: dict[str, Any]) -> str:
    """P5-1：``(capability, 归一化 args)`` 稳定指纹（sha256 十六进制）。

    归一化：键排序；对不可 JSON 序列化对象回退 ``repr``；长字符串截断避免超大/不稳定
    哈希（可变对象 / 大 payload 先做规范化，符合 roadmap P5-1 备注）。
    """

    def _default(obj: Any) -> str:
        return repr(obj)

    def _trunc(value: Any, limit: int = 512) -> Any:
        if isinstance(value, str) and len(value) > limit:
            return value[:limit] + "...(truncated)"
        return value

    try:
        normalized = json.dumps(
            {"name": name, "args": {k: _trunc(v) for k, v in kwargs.items()}},
            sort_keys=True,
            ensure_ascii=False,
            default=_default,
        )
    except Exception:
        normalized = repr((name, sorted(kwargs.items())))
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def serialize_stream_event(event: StreamEvent) -> dict | None:
    """StreamEvent（Planner 协议）→ 出口事件 dict（与现有 SSE 事件同构，客户端无感）。

    app（SSE）/ 联邦（WS）共用此单一映射，避免双轨出口 schema 漂移（Plan-F WS 出口统一）。
    返回 None 表示忽略该事件（协议未定义的 type）。
    """
    if event.type == "route":
        return {
            "type": "route",
            "capability": event.payload.get("capability"),
            "reason": event.payload.get("reason"),
        }
    if event.type == "evidence":
        return {
            "type": "evidence",
            "node": event.payload.get("node"),
            "count": event.payload.get("count", 0),
            "preview": event.payload.get("preview", ""),
        }
    if event.type == "memory":
        return {"type": "memory", "notes": event.payload.get("notes", [])}
    if event.type == "status":
        return {"type": "status", **event.payload}
    if event.type == "replan":
        return {
            "type": "replan",
            "iteration": event.payload.get("iteration", 0),
            "from_route": event.payload.get("from_route"),
            "to_route": event.payload.get("to_route"),
            "reason": event.payload.get("reason", "evidence_insufficient"),
        }
    if event.type == "answer":
        return {"type": "answer", "text": event.payload.get("text", "")}
    if event.type == "error":
        return {"type": "error", **event.payload}
    if event.type == "suspended":
        return {
            "type": "suspended",
            "task_id": event.payload.get("task_id"),
            "node_id": event.payload.get("node_id"),
            "execution_id": event.payload.get("execution_id"),
        }
    return None

