"""P0-5：统一执行副作用策略的反向故障注入矩阵。

所有用例都显式构造前置条件，不依赖 conftest 隐式状态；Production 默认零开销放行
与评测态 Fail Closed 分列验证。
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from agent_runtime.planner.execution_policy import (
    CACHE_READ,
    CACHE_WRITE,
    CHECKPOINT_WRITE,
    MEMORY_WRITE,
    SESSION_WRITE,
    EvaluationExecutionPolicy,
    EvaluationPolicyError,
    evaluation_async_scope,
    evaluation_scope,
    guard_effect,
    is_evaluation_active,
)
from agent_runtime.planner.protocol import (
    ExecutionContext,
    PlannerContext,
    PlannerRuntime,
)
from agent_server.evaluation.execution import (
    AgentExecutionAdapter,
    EvaluationContext,
    read_only_registry,
)


def test_production_default_has_no_policy_and_guards_are_noop():
    assert is_evaluation_active() is False
    for effect in (MEMORY_WRITE, CACHE_READ, CACHE_WRITE, SESSION_WRITE, CHECKPOINT_WRITE):
        guard_effect(effect)  # 生产态不得抛
    assert ExecutionContext().execution_policy is None
    assert PlannerContext(question="q").execution_policy is None


def test_evaluation_policy_is_frozen_and_scrubable():
    policy = EvaluationExecutionPolicy.for_evaluation()
    assert policy.evaluation_mode is True
    assert policy.disable_memory_write is True
    assert policy.disable_cache_read is True
    assert policy.disable_cache_write is True
    assert policy.disable_session_write is True
    assert policy.cache_policy == "disabled"
    dumped = policy.to_dict()
    assert dumped["allowed_effects"] == ["observe", "read"]
    assert not any("key" in k or "secret" in k or "token" in k for k in dumped)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"evaluation_mode": True, "disable_memory_write": False},
        {"evaluation_mode": True, "disable_session_write": False},
        {"evaluation_mode": True, "disable_cache_write": False},
        {"evaluation_mode": True, "allowed_effects": frozenset({"write"})},
        {"evaluation_mode": True, "cache_policy": "unknown"},
        {"evaluation_mode": True, "cache_policy": "disabled", "disable_cache_read": False},
    ],
)
def test_invalid_evaluation_policy_fails_closed(kwargs):
    with pytest.raises(EvaluationPolicyError):
        EvaluationExecutionPolicy.from_flags(**kwargs)


@pytest.mark.parametrize(
    "effect",
    [MEMORY_WRITE, CACHE_READ, CACHE_WRITE, SESSION_WRITE, CHECKPOINT_WRITE],
)
def test_missing_policy_in_evaluation_context_rejects_every_write(effect):
    """评测上下文已标记但 Policy 丢失 → 所有写入边界 Fail Closed。"""
    with evaluation_scope(None, required=True):
        with pytest.raises(EvaluationPolicyError):
            guard_effect(effect)


def test_evaluation_policy_rejects_all_write_effects_but_allows_read():
    with evaluation_scope(EvaluationExecutionPolicy.for_evaluation(), required=True):
        for effect in (MEMORY_WRITE, CACHE_WRITE, SESSION_WRITE, CHECKPOINT_WRITE):
            with pytest.raises(EvaluationPolicyError):
                guard_effect(effect)
        guard_effect("read")
        guard_effect("observe")


def test_read_only_cache_profile_can_read_but_never_write():
    policy = EvaluationExecutionPolicy.from_flags(
        evaluation_mode=True, disable_cache_read=False, disable_cache_write=True
    )
    assert policy.cache_policy == "read_only"
    with evaluation_scope(policy, required=True):
        guard_effect(CACHE_READ)
        with pytest.raises(EvaluationPolicyError):
            guard_effect(CACHE_WRITE)


def test_memory_store_write_is_blocked_in_evaluation_context():
    from agent_runtime.episodic_memory import EpisodicMemory, InMemoryEpisodicStore
    from agent_runtime.procedural_memory import InMemoryProceduralStore, ProceduralMemory
    from agent_runtime.semantic_memory import SemanticMemory

    ep = EpisodicMemory(InMemoryEpisodicStore())
    proc = ProceduralMemory(InMemoryProceduralStore())
    sem = SemanticMemory(user_store=None)

    async def _run():
        async with evaluation_async_scope(
            EvaluationExecutionPolicy.for_evaluation(), required=True
        ):
            with pytest.raises(EvaluationPolicyError):
                await ep.remember(SimpleNamespace(tenant_id="eval", execution_id="x"))
            with pytest.raises(EvaluationPolicyError):
                await proc.save_capability_definition("c", "1", "read", "d")
            with pytest.raises(EvaluationPolicyError):
                await sem.remember_fact("u", "fact")

    asyncio.run(_run())


def test_checkpoint_store_write_is_blocked_in_evaluation_context():
    from agent_runtime.planner.durability import Checkpoint, InMemoryCheckpointStore

    store = InMemoryCheckpointStore()

    async def _run():
        async with evaluation_async_scope(
            EvaluationExecutionPolicy.for_evaluation(), required=True
        ):
            with pytest.raises(EvaluationPolicyError):
                await store.save(Checkpoint("exec-1", {}))

    asyncio.run(_run())
    assert store._store == {}


def test_capability_guard_rejects_undeclared_capability_in_evaluation():
    from agent_runtime.capabilities.function import as_function_capability
    from agent_runtime.effect_contract import EffectContract

    read_only = as_function_capability(
        "search", "read", lambda **_: "ok", effect_contract=EffectContract.read_only("search")
    )
    writable = as_function_capability("write_tool", "write", lambda **_: "ok")

    class _Registry:
        def get(self, name):
            return {"search": read_only, "write_tool": writable}[name]

    runtime = PlannerRuntime(registry=_Registry(), execution_policy=EvaluationExecutionPolicy.for_evaluation())

    async def _run():
        async with runtime.execution():
            async with runtime.capability_guard("search", {}):
                pass
            with pytest.raises(EvaluationPolicyError):
                async with runtime.capability_guard("write_tool", {}):
                    pass

    asyncio.run(_run())


def test_runtime_execution_policy_is_propagated_to_execution_context():
    runtime = PlannerRuntime(registry=None, execution_policy=EvaluationExecutionPolicy.for_evaluation())

    async def _run():
        async with runtime.execution():
            ctx = runtime.context
            assert ctx is not None
            assert ctx.execution_policy is not None
            assert ctx.execution_policy.evaluation_mode is True
            assert is_evaluation_active() is True
            with pytest.raises(EvaluationPolicyError):
                guard_effect(MEMORY_WRITE)
        assert is_evaluation_active() is False

    asyncio.run(_run())


def test_graph_planner_evaluation_mode_blocks_trajectory_and_memory_writes():
    """真实 GraphPlanner 边界：评测模式下轨迹落库与 Memory hook 都被拒绝。"""
    from agent_runtime.capabilities.function import as_function_capability
    from agent_runtime.capabilities.registry import CapabilityRegistry
    from agent_runtime.effect_contract import EffectContract
    from agent_runtime.planner.protocol import PlannerContext
    from agent_server.planners.graph import GraphPlanner

    writes: list[str] = []

    class _TrajectoryStore:
        async def save(self, record):
            writes.append("trajectory")

    class _MemorySink:
        async def __call__(self, record, runtime):
            writes.append("memory")

    async def _search(**kwargs):
        return "ok"

    registry = CapabilityRegistry()
    registry.register(
        as_function_capability(
            "search", "web search", _search,
            effect_contract=EffectContract.read_only("search"),
        )
    )
    policy = EvaluationExecutionPolicy.for_evaluation()
    planner = GraphPlanner(registry=registry)
    runtime = PlannerRuntime(
        registry=registry,
        execution_policy=policy,
        trajectory_store=_TrajectoryStore(),
        post_execution_hooks=[_MemorySink()],
    )
    ctx = PlannerContext(question="搜索 web", execution_policy=policy)

    async def _run():
        plan = await planner.plan(ctx)
        assert plan.graph is not None
        async for _ in planner.execute(plan, runtime, ctx):
            pass

    with pytest.raises(EvaluationPolicyError):
        asyncio.run(_run())
    assert writes == []


def test_adapter_builds_explicit_policy_and_passes_it_to_runtime_and_planner():
    captured: dict[str, object] = {}

    async def _store_ctx(ctx):
        captured["planner_policy"] = ctx.execution_policy
        return SimpleNamespace()

    planner = SimpleNamespace(plan=_store_ctx, execute=_noop_execute)

    def runtime_factory(**kwargs):
        captured["runtime_kwargs"] = kwargs
        return SimpleNamespace(last_trajectory=None)

    adapter = AgentExecutionAdapter(
        planner_factory=lambda: planner,
        registry_factory=lambda: SimpleNamespace(list=lambda: []),
        llm_factory=lambda: None,
        runtime_factory=runtime_factory,
    )
    result = asyncio.run(
        adapter.execute(question="q", context=EvaluationContext(run_id="r", case_id="c"))
    )
    assert result.status == "success", result.output
    assert captured["runtime_kwargs"]["execution_policy"].evaluation_mode is True
    assert captured["planner_policy"].evaluation_mode is True


async def _noop_execute(plan, runtime):
    yield SimpleNamespace(type="answer", payload={"text": "ok"})


def test_production_policy_cannot_bypass_evaluation_guard():
    """评测态注入生产策略（allows 全放行）必须 Fail Closed，而非绕过写隔离。"""
    production = EvaluationExecutionPolicy.production()
    with evaluation_scope(None, required=True):
        with pytest.raises(EvaluationPolicyError):
            guard_effect(MEMORY_WRITE, policy=production)
    with pytest.raises(EvaluationPolicyError):
        with evaluation_scope(production, required=True):
            pass


def test_adapter_rejects_injected_production_policy():
    adapter = AgentExecutionAdapter(
        planner_factory=lambda: (_ for _ in ()).throw(AssertionError("不得进入生产执行")),
        registry_factory=lambda: SimpleNamespace(list=lambda: []),
        llm_factory=lambda: None,
        runtime_factory=lambda **_: SimpleNamespace(),
    )
    result = asyncio.run(
        adapter.execute(
            question="q",
            context=EvaluationContext(
                run_id="r", case_id="c",
                execution_policy=EvaluationExecutionPolicy.production(),
            ),
        )
    )
    assert result.status == "error"
    assert result.error_code == "EVALUATION_POLICY_ERROR"


def test_adapter_fails_closed_on_invalid_policy():
    adapter = AgentExecutionAdapter(
        planner_factory=lambda: (_ for _ in ()).throw(AssertionError("不得进入生产执行")),
        registry_factory=lambda: SimpleNamespace(list=lambda: []),
        llm_factory=lambda: None,
        runtime_factory=lambda **_: SimpleNamespace(),
    )
    bad = EvaluationExecutionPolicy.for_evaluation()
    object.__setattr__(bad, "disable_memory_write", False)  # 绕过构造校验，模拟策略在传递中损坏
    result = asyncio.run(
        adapter.execute(
            question="q",
            context=EvaluationContext(run_id="r", case_id="c", execution_policy=bad),
        )
    )
    assert result.status == "error"
    assert result.error_code == "EVALUATION_POLICY_ERROR"


def test_read_only_registry_keeps_only_read_only_capabilities():
    from agent_runtime.capabilities.function import as_function_capability
    from agent_runtime.effect_contract import EffectContract

    good = as_function_capability(
        "search", "read", lambda **_: "ok", effect_contract=EffectContract.read_only("search")
    )
    bad = as_function_capability("mcp", "undeclared", lambda **_: "ok")
    registry = read_only_registry(SimpleNamespace(list=lambda: [good, bad]))
    assert [c.name for c in registry.list()] == ["search"]
