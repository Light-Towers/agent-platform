"""FunctionExecutor：进程内确定性函数能力（app 侧 search/rag/sql/mcp）。

形态：`async fn(**kwargs) -> Any`，kwargs 由调用方按能力签名透传。
"""

from __future__ import annotations

from typing import Any, Awaitable, Callable

from agent_runtime.capabilities.registry import Capability, CapabilityKind, ExecutionBoundary
from agent_runtime.effect_contract import EffectContract


def as_function_capability(
    name: str,
    description: str,
    fn: Callable[..., Awaitable[Any]],
    *,
    timeout_ms: int | None = None,
    input_schema: dict | None = None,
    output_schema: dict | None = None,
    permissions: frozenset[str] | set[str] | None = None,
    effect_contract: EffectContract | None = None,
) -> Capability:
    """把进程内 async 函数包装为 function 型能力。

    input_schema / output_schema（可选 JSON Schema dict）：Capability 契约（Phase 1.5），
    供 Planner / Agent 经 ``to_tool_schema()`` 生成工具描述。
    permissions（可选）：权限声明，非空时调用方须持有全部权限方可发现 / 调用。
    """

    async def execute(**kwargs: Any) -> Any:
        return await fn(**kwargs)

    return Capability(
        name=name,
        description=description,
        kind=CapabilityKind.FUNCTION,
        executor=execute,
        execution_boundary=ExecutionBoundary.INPROCESS,
        timeout_ms=timeout_ms,
        input_schema=input_schema,
        output_schema=output_schema,
        permissions=frozenset(permissions) if permissions else frozenset(),
        effect_contract=effect_contract,
    )
