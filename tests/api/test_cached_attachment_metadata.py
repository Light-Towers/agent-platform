"""缓存命中附件元数据 best-effort 回归。"""

from __future__ import annotations

import pytest
from agent_server.api import query_router


@pytest.mark.asyncio
async def test_image_metadata_failure_degrades_to_empty(monkeypatch):
    async def _boom(*_args, **_kwargs):
        raise RuntimeError("db down")

    monkeypatch.setattr(query_router._chat_images, "get_image_metadata", _boom)
    got = await query_router._validated_attachment_metadata(
        {"images": ["chat-images/t/s/a.png"]}, "t", "s"
    )
    assert got == []


@pytest.mark.asyncio
async def test_file_metadata_failure_degrades_to_empty(monkeypatch):
    async def _boom(*_args, **_kwargs):
        raise RuntimeError("db down")

    monkeypatch.setattr(query_router._chat_files, "get_file_metadata", _boom)
    got = await query_router._validated_attachment_metadata(
        {"files": ["chat-files/t/s/a.pdf"]}, "t", "s"
    )
    assert got == []
