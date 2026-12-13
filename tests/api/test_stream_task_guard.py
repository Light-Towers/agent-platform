"""SSE 旁路生命周期回归：begin 后任何退出路径都必须落终态。"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from agent_server.api.query_router import _guarded_task_stream


def _state():
    return {"begun": 0, "finished": [], "failure_frames": 0}


def _callbacks(state):
    async def begin():
        state["begun"] += 1

    async def finish(status, answer_preview="", error=""):
        state["finished"].append((status, error))

    def is_finished():
        return bool(state["finished"])

    async def failure_frame():
        state["failure_frames"] += 1
        return "failure-frame"

    return begin, finish, is_finished, failure_frame


def test_all_query_streams_use_lifecycle_guard():
    root = Path(__file__).resolve().parents[2]
    source = (root / "applications/agent_server/api/query_router.py").read_text(encoding="utf-8")
    for marker in (
        "_lifecycle_stream(_guard_stream(_blocked_stream()))",
        "_lifecycle_stream(_guard_stream(_cached_stream()))",
        "_lifecycle_stream(_guard_stream(_stream_with_usage()))",
    ):
        assert marker in source, marker


@pytest.mark.asyncio
async def test_guarded_stream_completed_once():
    state = _state()
    begin, finish, is_finished, failure_frame = _callbacks(state)

    async def body():
        yield "a"
        await finish("completed", answer_preview="a")

    collected = [
        chunk async for chunk in _guarded_task_stream(
            body(), begin=begin, finish=finish,
            is_finished=is_finished, failure_frame=failure_frame,
        )
    ]
    assert collected == ["a"]
    assert state["begun"] == 1
    assert state["finished"] == [("completed", "")]
    assert state["failure_frames"] == 0


@pytest.mark.asyncio
async def test_guarded_stream_exception_finishes_failed():
    state = _state()
    begin, finish, is_finished, failure_frame = _callbacks(state)

    async def body():
        yield "a"
        raise RuntimeError("secret detail must not leak")

    collected = [
        chunk async for chunk in _guarded_task_stream(
            body(), begin=begin, finish=finish,
            is_finished=is_finished, failure_frame=failure_frame,
        )
    ]
    assert collected == ["a", "failure-frame"]
    assert state["finished"][0][0] == "failed"
    assert "secret detail" not in str(state["finished"])


@pytest.mark.asyncio
async def test_guarded_stream_cancel_during_begin_finishes_failed():
    state = _state()

    async def begin():
        state["begun"] += 1
        await asyncio.Event().wait()  # 模拟 begin 已提交 running 行但未返回

    async def finish(status, answer_preview="", error=""):
        state["finished"].append((status, error))

    def is_finished():
        return bool(state["finished"])

    stream = _guarded_task_stream(
        _empty_body(),
        begin=begin, finish=finish, is_finished=is_finished,
    )
    task = asyncio.create_task(_collect(stream))
    await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert state["begun"] == 1
    assert state["finished"][0][0] == "failed"


async def _empty_body():
    if False:
        yield ""


async def _collect(stream):
    return [chunk async for chunk in stream]


@pytest.mark.asyncio
async def test_guarded_stream_client_close_finishes_failed():
    state = _state()
    begin, finish, is_finished, failure_frame = _callbacks(state)

    async def body():
        yield "a"
        await asyncio.Event().wait()

    stream = _guarded_task_stream(
        body(), begin=begin, finish=finish,
        is_finished=is_finished, failure_frame=failure_frame,
    )
    assert await anext(stream) == "a"
    await stream.aclose()
    assert state["finished"][0][0] == "failed"
    assert state["failure_frames"] == 0
