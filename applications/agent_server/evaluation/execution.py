"""Agent Execution Adapter：用真实 Runtime 跑评估样本，且不污染生产。

两层隔离：

1. 构造层：只读 Capability 白名单 + `pool=None` + 空 `post_execution_hooks`（历史防线）；
2. 策略层（P0-5）：显式 `EvaluationExecutionPolicy` 贯通 PlannerContext /
   ExecutionContext / Capability 边界 / Memory / Cache / Session / Checkpoint 写入点，
   Policy 缺失或不可验证时 Fail Closed，不降级成生产模式。
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Callable

from agent_runtime.planner.execution_policy import (
    EvaluationExecutionPolicy,
    evaluation_async_scope,
    require_evaluation_policy,
)

from agent_server.evaluation.provider import EvaluationProvider


@dataclass(frozen=True)
class EvaluationContext:
    run_id: str
    case_id: str
    tenant_id: str = "eval"
    disable_memory_write: bool = True
    # P0-5：显式策略；缺省时由 Adapter 构造标准评测策略，不再只靠 pool=None/空 hooks。
    execution_policy: EvaluationExecutionPolicy | None = None

    @property
    def permissions(self) -> frozenset[str]:
        return frozenset({"read"})


@dataclass(frozen=True)
class ExecutionResult:
    status: str
    output: dict[str, Any] = field(default_factory=dict)
    route: str = ""
    execution_id: str | None = None
    trace_id: str | None = None  # 仅外部观测系统的真实 trace id；不拿 execution_id 冒充
    metrics: dict[str, float] = field(default_factory=dict)
    error_code: str | None = None
    forensic: dict[str, Any] = field(default_factory=dict)


def _default_planner() -> Any:
    from agent_server.planners import get_planner

    return get_planner()


def _default_registry() -> Any:
    from agent_server.capabilities import get_registry

    return get_registry()


def _default_llm() -> Any:
    from agent_server.agent.llm import build_chat_model

    return build_chat_model()


def _default_runtime(
    *,
    registry: Any,
    llm: Any,
    pool: Any = None,
    post_execution_hooks: list[Any] | None = None,
    execution_policy: EvaluationExecutionPolicy | None = None,
) -> Any:
    from agent_runtime.planner.protocol import PlannerRuntime

    return PlannerRuntime(
        registry=registry,
        llm=llm,
        pool=pool,
        post_execution_hooks=post_execution_hooks or [],
        execution_policy=execution_policy,
    )


def read_only_registry(registry: Any) -> Any:
    """只保留声明了只读 effect_contract 的 Capability（P16 本轮不接 permissions）。"""
    from agent_runtime.capabilities.registry import CapabilityRegistry

    allowed = CapabilityRegistry()
    for capability in registry.list():
        contract = capability.effect_contract
        if contract is None or not contract.is_read_only():
            continue
        allowed.register(capability)
    return allowed


class AgentExecutionAdapter:
    def __init__(
        self,
        *,
        planner_factory: Callable[[], Any] | None = None,
        registry_factory: Callable[[], Any] | None = None,
        llm_factory: Callable[[], Any] | None = None,
        runtime_factory: Callable[..., Any] | None = None,
        provider: EvaluationProvider | None = None,
    ) -> None:
        self._planner_factory = planner_factory or _default_planner
        self._registry_factory = registry_factory or _default_registry
        self._llm_factory = llm_factory or _default_llm
        self._runtime_factory = runtime_factory or _default_runtime
        self._provider = provider

    async def execute(
        self,
        *,
        question: str,
        context: EvaluationContext,
        workspace_id: str = "default",
        knowledge_id: str = "",
    ) -> ExecutionResult:
        from agent_runtime.planner.protocol import PlannerContext

        started = time.perf_counter()

        def _latency() -> float:
            return round((time.perf_counter() - started) * 1000, 3)

        # P0-5：Policy 缺失/不可验证/是生产策略 → Fail Closed，不进入生产执行路径。
        try:
            policy = require_evaluation_policy(
                context.execution_policy or EvaluationExecutionPolicy.for_evaluation()
            )
        except Exception as exc:  # noqa: BLE001 —— 转成结构化错误，交由 Orchestrator 记 ERROR
            return ExecutionResult(
                status="error",
                output={"error": f"EVALUATION_POLICY_ERROR: {exc}"[:300]},
                metrics={"latency_ms": _latency()},
                error_code="EVALUATION_POLICY_ERROR",
            )

        # required=True：即使 Policy 在中途丢失，写入守卫仍判定为评测态并拒绝写入。
        async with evaluation_async_scope(policy, required=True):
            try:
                planner = self._planner_factory()
                runtime = self._runtime_factory(
                    registry=read_only_registry(self._registry_factory()),
                    llm=self._llm_factory(),
                    pool=None,
                    post_execution_hooks=[],
                    execution_policy=policy,
                )
                plan = await planner.plan(
                    PlannerContext(
                        question=question,
                        workspace_id=workspace_id,
                        knowledge_id=knowledge_id,
                        tenant_id=context.tenant_id,
                        execution_policy=policy,
                    )
                )
                events: list[Any] = []
                execution_id: str | None = None
                async for event in planner.execute(plan, runtime):
                    if execution_id is None:
                        ctx_var = getattr(runtime, "_ctx_var", None)
                        ctx = ctx_var.get() if ctx_var is not None else None
                        execution_id = getattr(ctx, "execution_id", None)
                    events.append(event)
                answer = next(
                    (
                        event.payload.get("text")
                        for event in reversed(events)
                        if event.type == "answer" and isinstance(event.payload, dict)
                    ),
                    "",
                )
                route = next(
                    (
                        str(event.payload.get("capability"))
                        for event in events
                        if event.type == "route" and isinstance(event.payload, dict)
                    ),
                    "",
                )
                trajectory = getattr(runtime, "last_trajectory", None)
                return ExecutionResult(
                    status="success",
                    output={"answer": answer},
                    route=route,
                    execution_id=execution_id or getattr(trajectory, "execution_id", None),
                    trace_id=None,
                    forensic=getattr(trajectory, "forensic", None) or {},
                    metrics={
                        "latency_ms": _latency(),
                        "input_tokens": float(getattr(trajectory, "total_tokens", 0) or 0),
                    },
                )
            except Exception as exc:  # noqa: BLE001 —— 评估样本失败必须转成结构化结果，不向外抛
                return ExecutionResult(
                    status="error",
                    output={"error": f"{type(exc).__name__}: {exc}"[:300]},
                    metrics={"latency_ms": _latency()},
                    error_code="EXECUTION_ERROR",
                )
