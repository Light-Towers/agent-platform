# -*- coding: utf-8 -*-
"""会话传图完整链路回归（fake pool）：save → get → 租户拒绝 → data URI → 多模态合成。

防回归：pool API 用错（acquire vs connection）、ref 租户绕过、VL content 形状退化——
这些在单测里 mock 掉整函数时抓不到，这里用薄 fake pool 走真调用链（plan-image-qa-fullstack）。
"""

from __future__ import annotations

import base64

import pytest
from agent_server import chat_images as store
from agent_server.api import query_router as qr
from agent_server.planners.deterministic import DeterministicPlanner

_TINY_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8AAAwAB/wFbC+8AAAAASUVORK5CYII="
)


class _Conn:
    """模拟 psycopg3：execute(sql, (params,)) → cursor.fetchone/rowcount；无 fetchrow/fetchval。"""

    def __init__(self, mem: dict):
        self.mem = mem

    # 刻意不提供 fetchrow/fetchval —— 若代码回退到 asyncpg 风格会当场 AttributeError。
    async def execute(self, sql, params=None):
        assert "%s" in sql and "$1" not in sql
        if sql.strip().startswith("INSERT"):
            assert isinstance(params, tuple) and len(params) == 6
            ref, tenant, session, content, ctype, size = params
            self.mem[ref] = (bytes(content), ctype)
            return _Cursor()
        if sql.strip().startswith("SELECT"):
            assert isinstance(params, tuple) and len(params) in {2, 3}
            ref, tenant = params[:2]
            if len(params) == 3:
                assert params[2]  # 会话绑定查询必须带 session_id
            return _Cursor(row=self.mem.get(ref))
        return _Cursor()


class _Cursor:
    def __init__(self, row=None, rowcount=0):
        self._row = row
        self.rowcount = rowcount

    async def fetchone(self):
        return self._row


class _CM:
    def __init__(self, mem):
        self.mem = mem

    async def __aenter__(self):
        return _Conn(self.mem)

    async def __aexit__(self, *args):
        return False


class _Pool:
    """只实现 psycopg3 AsyncConnectionPool 的 connection()（无 acquire）。"""

    def __init__(self, mem):
        self.mem = mem

    def connection(self):
        return _CM(self.mem)


class _StubLLM:
    def __init__(self):
        self.calls: list = []

    async def ainvoke(self, messages):
        self.calls.append(messages)
        return type("R", (), {"content": "ok"})()


async def test_image_qa_full_chain(monkeypatch):
    mem: dict = {}
    monkeypatch.setattr(store, "get_pool", lambda: _Pool(mem))

    ref = store.make_ref("default", "s1", "png")
    await store.save_image(ref, "default", "s1", _TINY_PNG, "image/png")
    assert ref in mem, "save 失败（pool API 可能退回 acquire）"

    got = await store.get_image(ref, "default")
    assert got is not None and got[0] == _TINY_PNG
    assert await store.get_image(ref, "evil") is None, "跨租户必须拒绝"

    validated: list[dict[str, str]] = []
    images = await qr._resolve_images({"images": [ref]}, "default", "s1", validated)
    assert len(images) == 1 and images[0].startswith("data:image/png;base64,")
    assert validated == [{"kind": "image", "ref": ref, "name": ref.rsplit("/", 1)[-1], "mime": "image/png"}]
    assert await qr._resolve_images({"images": [ref]}, "default", "s2") == []
    assert await qr._resolve_images({"images": [ref]}, "default") == []

    ctx = {"images": [ref]}
    assert qr._image_ref_signature(ctx, "default", "s1") != ""
    assert qr._image_ref_signature(ctx, "default", "s2") == ""

    vl, text = _StubLLM(), _StubLLM()
    await DeterministicPlanner()._compose("这张图是什么", [], [], text, images=images, vl_llm=vl)
    assert len(vl.calls) == 1 and len(text.calls) == 0
    assert any(block.get("type") == "image_url" for block in vl.calls[0][1]["content"])


def test_image_url_ssrf_policy():
    from agent_server.api import query_router as qr

    assert qr._is_allowed_image_data_uri("data:image/png;base64,AAAA")
    assert not qr._is_allowed_image_data_uri("data:image/svg+xml;base64,AAAA")
    assert not qr._is_allowed_image_data_uri("data:image/png,AAAA")
    assert qr._image_ref_signature(
        {"images": ["https://169.254.169.254/latest/meta-data"]}, "default", "s1"
    ) == ""


@pytest.mark.asyncio
async def test_external_image_url_rejected(monkeypatch):
    from agent_server.api import query_router as qr

    fetched = []

    async def _get_image(*args, **kwargs):
        fetched.append(args)
        return b"x", "image/png"

    monkeypatch.setattr(qr._chat_images, "get_image", _get_image)
    issues: list[str] = []
    assert await qr._resolve_images(
        {"images": ["http://127.0.0.1:8000/admin", "https://evil.example/a.png"]},
        "default", "s1", None, issues,
    ) == []
    assert fetched == []
    assert issues == [
        "external-image: EXTERNAL_URL_REJECTED",
        "external-image: EXTERNAL_URL_REJECTED",
    ]


async def test_document_resolution_returns_validated_only(monkeypatch):
    ref = "chat-files/default/s1/a.txt"
    other = "chat-files/default/s2/b.txt"

    async def _get_file(got_ref, tenant, session_id=None):
        if got_ref == ref:
            return b"hello", "text/plain", "a.txt"
        return None

    async def _parse(name, content, *, max_chars=30000, **_kwargs):
        assert name == "a.txt"  # 请求体的 evil.pdf 不得改变服务端可信文件名
        return content.decode("utf-8")

    monkeypatch.setattr(qr._chat_files, "get_file", _get_file)
    monkeypatch.setattr(qr, "parse_document_isolated", _parse)
    monkeypatch.setattr(qr, "get_settings", lambda: type("S", (), {"guard_enabled": False})())
    files, validated = await qr._resolve_files(
        {"files": [{"ref": ref, "name": "evil.pdf"}, other]}, "default", "s1"
    )
    assert files == [{"name": "a.txt", "text": "hello"}]
    assert validated == [{"kind": "file", "ref": ref, "name": "a.txt", "mime": "text/plain"}]
    assert qr._file_ref_signature({"files": [ref]}, "default", "s1") != ""
    assert qr._file_ref_signature({"files": [other]}, "default", "s1") == ""
