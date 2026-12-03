# -*- coding: utf-8 -*-
"""A2.1 SSE token 汇总：请求级 usage 代理单测。"""
from __future__ import annotations

import pytest
from agent_server.api.query_router import _record_response_usage, _UsageRecordingModel


class _Resp:
    def __init__(self, **kw):
        self.usage_metadata = kw.pop("usage_metadata", None)
        self.response_metadata = kw.pop("response_metadata", {})
        self.content = kw.pop("content", "x")


@pytest.mark.asyncio
async def test_recording_model_accumulates_pre_tokens():
    sink = {"pre": 0}
    model = _UsageRecordingModel(
        _FakeLLM([_Resp(usage_metadata={"input_tokens": 10, "output_tokens": 5, "total_tokens": 15})]),
        sink,
    )
    await model.ainvoke("q")
    assert sink["pre"] == 15


@pytest.mark.asyncio
async def test_recording_model_falls_back_to_response_metadata_and_sums():
    sink = {"pre": 0}
    model = _UsageRecordingModel(
        _FakeLLM([_Resp(response_metadata={"usage": {"prompt_tokens": 3, "completion_tokens": 4}})]),
        sink,
    )
    await model.ainvoke("q")
    assert sink["pre"] == 7


@pytest.mark.asyncio
async def test_recording_model_ignores_missing_or_broken_usage():
    sink = {"pre": 0}
    model = _UsageRecordingModel(_FakeLLM([_Resp(), _BadResp()]), sink)
    await model.ainvoke("q")
    await model.ainvoke("q")
    assert sink["pre"] == 0


class _FakeLLM:
    def __init__(self, responses):
        self._responses = list(responses)

    async def ainvoke(self, *_a, **_kw):
        return self._responses.pop(0)

    def invoke(self, *_a, **_kw):
        return self._responses.pop(0)


class _BadResp:
    @property
    def usage_metadata(self):
        raise RuntimeError("broken usage")

    @property
    def response_metadata(self):
        raise RuntimeError("broken metadata")


def test_record_response_usage_no_usage():
    sink = {"pre": 0}
    _record_response_usage(_Resp(), sink)
    assert sink["pre"] == 0
