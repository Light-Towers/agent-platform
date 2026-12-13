"""SSE 流生命周期单一实现。

横切规则（AGENTS.md 架构决策原则）：
- task 生命周期：begin 后任何 Exception / CancelledError / GeneratorExit 都必须落终态；
- resource 生命周期：资源申请成功后，任何退出路径都必须执行统一收尾；
- 不在 API 层复制这两个外壳。

本模块只依赖标准库，业务侧通过回调注入 begin/finish/finalize/failure_frame。
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Awaitable, Callable

logger = logging.getLogger(__name__)

DEFAULT_FAILED_ERROR = "流异常终止（客户端中断或未到达终态）"


async def guarded_task_stream(
    body: AsyncIterator[bytes | str | dict],
    *,
    begin: Callable[[], Awaitable[None]],
    finish: Callable[..., Awaitable[object]],
    is_finished: Callable[[], bool],
    failure_frame: Callable[[], Awaitable[bytes | str | dict]] | None = None,
    cancel_status: str = "failed",
) -> AsyncIterator[bytes | str | dict]:
    """统一任务流外壳：begin 在保护范围内；任何退出都落终态。"""
    try:
        await begin()
        async for chunk in body:
            yield chunk
    except asyncio.CancelledError:
        if not is_finished():
            try:
                await finish(cancel_status, error=DEFAULT_FAILED_ERROR)
            except Exception:
                logger.warning("task cancelled terminal write failed", exc_info=True)
        raise
    except Exception:
        logger.exception("task stream failed")
        if not is_finished():
            try:
                await finish("failed", error=DEFAULT_FAILED_ERROR)
            except Exception:
                logger.warning("task failed terminal write failed", exc_info=True)
        if failure_frame is not None:
            try:
                yield await failure_frame()
            except Exception:
                logger.warning("task failure frame write failed", exc_info=True)
        return
    finally:
        if not is_finished():
            try:
                await finish("failed", error=DEFAULT_FAILED_ERROR)
            except Exception:
                logger.warning("task terminal write failed", exc_info=True)


async def resource_lifecycle_stream(
    body: AsyncIterator[bytes | str | dict],
    *,
    finalize: Callable[[], Awaitable[None]],
    on_cancel: Callable[[], None] | None = None,
) -> AsyncIterator[bytes | str | dict]:
    """统一资源收尾外壳：覆盖正常结束、异常、取消、GeneratorExit。"""
    try:
        async for chunk in body:
            yield chunk
    except asyncio.CancelledError:
        if on_cancel is not None:
            on_cancel()
        raise
    finally:
        try:
            await finalize()
        except Exception:
            logger.warning("resource lifecycle finalize failed", exc_info=True)
