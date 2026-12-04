import asyncio
import contextvars
from types import SimpleNamespace

from agent_runtime.capabilities.function import as_function_capability
from agent_runtime.effect_contract import EffectContract
from agent_server.evaluation.execution import (
    AgentExecutionAdapter,
    EvaluationContext,
    read_only_registry,
)


async def _noop(**kwargs):
    return "ok"


class _Registry:
    def __init__(self, capabilities):
        self._capabilities = capabilities

    def list(self):
        return self._capabilities


class _Planner:
    def __init__(self):
        self.context = None

    async def plan(self, ctx):
        self.context = ctx
        return SimpleNamespace()

    async def execute(self, plan, runtime):
        yield SimpleNamespace(type="route", payload={"capability": "rag"})
        yield SimpleNamespace(type="answer", payload={"text": "ok"})


def test_read_only_registry_filters_undeclared_capabilities():
    good = as_function_capability(
        "search",
        "read-only search",
        _noop,
        permissions={"read"},
        effect_contract=EffectContract.read_only("search"),
    )
    bad = as_function_capability("mcp", "no declaration", _noop)
    allowed = read_only_registry(_Registry([good, bad]))
    assert [capability.name for capability in allowed.list()] == ["search"]


def test_execution_adapter_uses_real_planner_shape_with_isolated_runtime():
    good = as_function_capability(
        "search",
        "read-only search",
        _noop,
        permissions={"read"},
        effect_contract=EffectContract.read_only("search"),
    )
    planner = _Planner()
    runtime = SimpleNamespace(last_trajectory=SimpleNamespace(execution_id="trace-1", total_tokens=7))
    runtime_kwargs = {}

    def runtime_factory(**kwargs):
        runtime_kwargs.update(kwargs)
        return runtime

    adapter = AgentExecutionAdapter(
        planner_factory=lambda: planner,
        registry_factory=lambda: _Registry([good]),
        llm_factory=lambda: None,
        runtime_factory=runtime_factory,
    )
    result = asyncio.run(
        adapter.execute(
            question="q",
            context=EvaluationContext(run_id="run-1", case_id="case-1"),
        )
    )

    assert result.status == "success"
    assert result.output == {"answer": "ok"}
    assert result.route == "rag"
    assert result.execution_id == "trace-1"
    assert result.trace_id is None
    assert result.error_code is None
    assert result.metrics["input_tokens"] == 7.0
    assert runtime_kwargs["pool"] is None
    assert runtime_kwargs["post_execution_hooks"] == []
    assert [capability.name for capability in runtime_kwargs["registry"].list()] == ["search"]
    assert planner.context.tenant_id == "eval"


def test_execution_id_is_captured_from_runtime_context():
    good = as_function_capability(
        "search",
        "read-only search",
        _noop,
        effect_contract=EffectContract.read_only("search"),
    )
    ctx_var: contextvars.ContextVar = contextvars.ContextVar("eval_ctx", default=None)
    ctx_var.set(SimpleNamespace(execution_id="exec-ctx"))
    runtime = SimpleNamespace(last_trajectory=None, _ctx_var=ctx_var)
    adapter = AgentExecutionAdapter(
        planner_factory=_Planner,
        registry_factory=lambda: _Registry([good]),
        llm_factory=lambda: None,
        runtime_factory=lambda **kwargs: runtime,
    )
    result = asyncio.run(
        adapter.execute(question="q", context=EvaluationContext(run_id="run-2", case_id="case-2"))
    )
    assert result.execution_id == "exec-ctx"
    assert result.trace_id is None
