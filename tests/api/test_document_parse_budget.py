"""对话文档解析预算回归。"""

from __future__ import annotations

import asyncio
import inspect
import io
from pathlib import Path

import pytest
from agent_server.document_parse import (
    MAX_PARSE_CHARS,
    DocumentParseError,
    _budgeted_extract,
    parse_document_isolated,
)


def test_text_extract_budget():
    raw = b"x" * (MAX_PARSE_CHARS + 100)
    assert len(_budgeted_extract("a.txt", raw)) == MAX_PARSE_CHARS


def test_pdf_extract_rejects_too_many_pages(monkeypatch):
    from pypdf import PdfWriter

    monkeypatch.setattr("agent_server.document_parse.MAX_PDF_PAGES", 2)
    writer = PdfWriter()
    for _ in range(3):
        writer.add_blank_page(width=72, height=72)
    buffer = io.BytesIO()
    writer.write(buffer)
    with pytest.raises(DocumentParseError, match="页数超过"):
        _budgeted_extract("a.pdf", buffer.getvalue())


def test_pdf_extract_rejects_encrypted(monkeypatch):
    from pypdf import PdfWriter

    writer = PdfWriter()
    writer.add_blank_page(width=72, height=72)
    writer.encrypt("secret")
    buffer = io.BytesIO()
    writer.write(buffer)
    with pytest.raises(DocumentParseError, match="加密 PDF"):
        _budgeted_extract("a.pdf", buffer.getvalue())


@pytest.mark.asyncio
async def test_isolated_extract_returns_budgeted_text():
    raw = b"y" * (MAX_PARSE_CHARS + 50)
    text = await parse_document_isolated("a.txt", raw)
    assert len(text) == MAX_PARSE_CHARS


def test_docx_zip_bomb_rejected_with_fixed_code():
    import zipfile

    from agent_server.document_parse import DocumentParseError

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("word/document.xml", b"x" * 1024 * 1024)
    with pytest.raises(DocumentParseError) as exc:
        _budgeted_extract("a.docx", buffer.getvalue())
    assert exc.value.code == "DOCX_UNSAFE"


@pytest.mark.asyncio
async def test_parse_timeout_kills_and_reaps_child(monkeypatch):
    from agent_server import document_parse

    class _FakeProcess:
        returncode = None
        killed = False
        waited = False

        async def communicate(self, raw=b""):
            await asyncio.sleep(10)

        def kill(self):
            self.killed = True
            self.returncode = -9

        async def wait(self):
            self.waited = True
            return self.returncode or 0

    fake = _FakeProcess()

    async def _fake_exec(*args, **kwargs):
        return fake

    monkeypatch.setattr(document_parse.asyncio, "create_subprocess_exec", _fake_exec)
    with pytest.raises(DocumentParseError) as exc:
        await document_parse.parse_document_isolated("a.txt", b"x", timeout=0.01)
    assert exc.value.code == "PARSE_TIMEOUT"
    assert fake.killed and fake.waited


@pytest.mark.asyncio
async def test_parse_concurrency_capped(monkeypatch):
    from agent_server import document_parse

    active = 0
    peak = 0

    class _FakeProcess:
        returncode = 0

        async def communicate(self, raw=b""):
            nonlocal active, peak
            active += 1
            peak = max(peak, active)
            await asyncio.sleep(0.05)
            active -= 1
            return b'{"ok":true,"text":"x","code":"OK","limits":{"cpu":true,"memory":true,"file_size":true}}', b""

        def kill(self):
            pass

        async def wait(self):
            return 0

    async def _fake_exec(*args, **kwargs):
        return _FakeProcess()

    monkeypatch.setattr(document_parse.asyncio, "create_subprocess_exec", _fake_exec)
    monkeypatch.setattr(document_parse, "_parse_slots", asyncio.Semaphore(2))
    await asyncio.gather(*(document_parse.parse_document_isolated("a.txt", b"x") for _ in range(6)))
    assert peak <= 2


def test_child_program_sets_os_resource_limits():
    from agent_server.document_parse import _CHILD_PROGRAM

    limits_at = _CHILD_PROGRAM.index("resource.setrlimit")
    import_at = _CHILD_PROGRAM.index("from agent_server.document_parse import")
    assert limits_at < import_at, "资源限制必须先于解析模块导入生效"
    assert "RLIMIT_CPU" in _CHILD_PROGRAM
    assert "RLIMIT_AS" in _CHILD_PROGRAM
    assert "RLIMIT_FSIZE" in _CHILD_PROGRAM
    assert '"limits": limits' in _CHILD_PROGRAM
    assert "logger.warning" in Path(
        __file__
    ).resolve().parents[2].joinpath(
        "applications/agent_server/document_parse.py"
    ).read_text(encoding="utf-8")


@pytest.mark.asyncio
async def test_isolated_parser_cleans_child_on_cancellation(monkeypatch):
    from agent_server import document_parse

    class _FakeProcess:
        returncode = None
        killed = False
        waited = False

        async def communicate(self, raw=b""):
            await asyncio.sleep(10)

        def kill(self):
            self.killed = True
            self.returncode = -9

        async def wait(self):
            self.waited = True
            return self.returncode or 0

    fake = _FakeProcess()

    async def _fake_exec(*args, **kwargs):
        return fake

    monkeypatch.setattr(document_parse.asyncio, "create_subprocess_exec", _fake_exec)
    task = asyncio.create_task(document_parse.parse_document_isolated("a.txt", b"x", timeout=60))
    await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert fake.killed and fake.waited


def test_isolated_parser_does_not_depend_on_caller_main_guard():
    root = Path(__file__).resolve().parents[2]
    source = (
        root / "applications/agent_server/document_parse.py"
    ).read_text(encoding="utf-8")
    assert "create_subprocess_exec(" in source
    assert "import multiprocessing" not in source
    assert "_mp_ctx" not in source
    assert 'get_context("spawn")' not in source


def test_resource_limit_failure_is_fail_closed_on_posix(monkeypatch):
    import os

    from agent_server import document_parse

    if os.name != "posix":
        pytest.skip("POSIX only: RLIMIT 策略仅在生产 POSIX 环境强制")

    class _Process:
        returncode = 0

        async def communicate(self, raw=b""):
            return (
                b'{"ok":true,"text":"x","code":"OK","limits":{"cpu":true,"memory":false,"file_size":true}}',
                b"",
            )

        def kill(self):
            pass

        async def wait(self):
            return 0

    async def _fake_exec(*args, **kwargs):
        return _Process()

    monkeypatch.setattr(document_parse.asyncio, "create_subprocess_exec", _fake_exec)
    with pytest.raises(DocumentParseError) as exc:
        import asyncio

        asyncio.run(document_parse.parse_document_isolated("a.txt", b"x"))
    assert exc.value.code == "RESOURCE_LIMIT_FAILED"


@pytest.mark.asyncio
async def test_total_attachment_budget_not_exceeded(monkeypatch):
    from agent_server.api import query_router

    refs = [f"chat-files/t/s/{i}.txt" for i in range(4)]

    async def _get_file(ref, tenant, session_id=None):
        assert ref in refs
        return b"x", "text/plain", ref.rsplit("/", 1)[-1]

    async def _parse(name, content, *, max_chars=30000, **_kwargs):
        return "x" * 30000

    monkeypatch.setattr(query_router._chat_files, "get_file", _get_file)
    monkeypatch.setattr(query_router, "parse_document_isolated", _parse)
    monkeypatch.setattr(query_router, "get_settings", lambda: type("S", (), {"guard_enabled": False})())
    issues: list[str] = []
    files, validated = await query_router._resolve_files(
        {"files": refs}, "t", "s", issues
    )
    assert sum(len(f["text"]) for f in files) == query_router._FILE_TOTAL_MAX_CHARS
    assert len(files) == 2
    assert len(validated) == 2
    assert "TOTAL_BUDGET_EXCEEDED" in " ".join(issues)


@pytest.mark.asyncio
async def test_cross_session_file_ref_never_reaches_parser(monkeypatch):
    from agent_server.api import query_router

    calls: list[str] = []

    async def _get_file(ref, tenant, session_id=None):
        calls.append(ref)
        return b"secret", "text/plain", "secret.txt"

    async def _parse(name, content, *, max_chars=30000):
        raise AssertionError("跨会话附件不得进入解析器")

    monkeypatch.setattr(query_router._chat_files, "get_file", _get_file)
    monkeypatch.setattr(query_router, "parse_document_isolated", _parse)
    files, validated = await query_router._resolve_files(
        {"files": ["chat-files/t/other/s.txt"]}, "t", "s"
    )
    assert files == [] and validated == [] and calls == []


def test_chat_file_resolver_uses_isolated_parser():
    from agent_server.api import query_router

    source = inspect.getsource(query_router._resolve_files)
    assert "parse_document_isolated(" in source
    assert "extract_text(" not in source


def test_query_source_has_no_attachment_resolution_before_gates():
    root = Path(__file__).resolve().parents[2]
    source = (root / "applications/agent_server/api/query_router.py").read_text(encoding="utf-8")
    parse_at = source.index("if not cached:", source.index("所有准入/并发闸门通过后"))
    gates_at = source.index("cost_governance.check")
    coordinator_at = source.index("coordinator.acquire")
    scheduler_at = source.index("scheduler.try_start")
    assert parse_at > gates_at, "附件解析不得早于成本/并发准入闸门"
    assert parse_at > coordinator_at, "附件解析不得早于会话并发准入"
    assert parse_at > scheduler_at, "附件解析必须在 scheduler 槽位认领后，避免占槽等待解析"
