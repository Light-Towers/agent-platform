"""对话上传边界回归：类型魔数、有界读取、会话 ID、文件名、TTL。"""

from __future__ import annotations

import io
import zipfile
from types import SimpleNamespace

import pytest
from agent_core.guardrails.errors import AppError
from agent_server import chat_files
from agent_server.api import chat_router, import_router
from PIL import Image


def _png_bytes() -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (2, 2), color=(1, 2, 3)).save(buffer, format="PNG")
    return buffer.getvalue()


_TINY_PNG = _png_bytes()


class _Upload:
    def __init__(self, *, filename: str, content_type: str, content: bytes):
        self.filename = filename
        self.content_type = content_type
        self.content = content
        self.read_sizes: list[int] = []

    async def read(self, size: int = -1) -> bytes:
        self.read_sizes.append(size)
        if size < 0:
            return self.content
        return self.content[:size]


@pytest.fixture
def upload_settings(monkeypatch):
    settings = SimpleNamespace(
        default_tenant_id="tenant-a",
        chat_image_max_bytes=64 * 1024,
        chat_file_max_bytes=2048,
        chat_file_ttl_days=7,
        chat_image_ttl_days=7,
    )
    monkeypatch.setattr(chat_router, "get_settings", lambda: settings)
    monkeypatch.setattr(chat_router, "server_tenant_id", lambda _default: "tenant-a")
    return settings


def _code_of(exc: AppError) -> str:
    return str(getattr(exc, "code", ""))


@pytest.mark.asyncio
async def test_image_upload_accepts_valid_png(monkeypatch, upload_settings):
    saved: dict = {}

    async def _save(ref, tenant, session, content, content_type):
        saved.update(ref=ref, tenant=tenant, session=session, content=content, content_type=content_type)

    monkeypatch.setattr(chat_router._store, "save_image", _save)
    png = _TINY_PNG
    result = await chat_router.upload_chat_image(
        file=_Upload(filename="a.png", content_type="image/png", content=png),
        session_id="sess-1",
        _auth=None,
        _feature=None,
    )
    assert result["image_ref"].startswith("chat-images/tenant-a/sess-1/")
    assert saved["content_type"] == "image/png"


@pytest.mark.asyncio
async def test_image_upload_rejects_declared_type_mismatch(monkeypatch, upload_settings):
    async def _save(*args, **kwargs):
        raise AssertionError("类型不匹配不得落库")

    monkeypatch.setattr(chat_router._store, "save_image", _save)
    png = _TINY_PNG
    with pytest.raises(AppError) as exc:
        await chat_router.upload_chat_image(
            file=_Upload(filename="a.jpg", content_type="image/jpeg", content=png),
            session_id="sess-1",
            _auth=None,
            _feature=None,
        )
    assert _code_of(exc.value) == "IMAGE_CONTENT_MISMATCH"


@pytest.mark.asyncio
async def test_image_upload_reads_bounded(upload_settings):
    upload = _Upload(
        filename="big.png",
        content_type="image/png",
        content=b"x" * (upload_settings.chat_image_max_bytes + 8),
    )
    with pytest.raises(AppError) as exc:
        await chat_router.upload_chat_image(
            file=upload, session_id="sess-1", _auth=None, _feature=None
        )
    assert _code_of(exc.value) == "IMAGE_TOO_LARGE"
    assert upload.read_sizes == [upload_settings.chat_image_max_bytes + 1]


@pytest.mark.asyncio
@pytest.mark.parametrize("session_id", ["", "bad/session", "x" * 129])
async def test_upload_rejects_invalid_session_id(session_id, upload_settings):
    with pytest.raises(AppError) as exc:
        await chat_router.upload_chat_image(
            file=_Upload(filename="a.png", content_type="image/png", content=_TINY_PNG),
            session_id=session_id,
            _auth=None,
            _feature=None,
        )
    assert _code_of(exc.value) == "SESSION_ID_INVALID"


@pytest.mark.asyncio
async def test_upload_rejects_session_not_owned_by_user(monkeypatch, upload_settings):
    class _Pool:
        pass

    async def _no_session(*args, **kwargs):
        return None

    monkeypatch.setattr(chat_router, "get_pool", lambda: _Pool())
    monkeypatch.setattr(chat_router._sessions, "get_session", _no_session)
    with pytest.raises(AppError) as exc:
        await chat_router.upload_chat_image(
            file=_Upload(filename="a.png", content_type="image/png", content=_TINY_PNG),
            session_id="sess-1",
            _auth=None,
            _feature=None,
        )
    assert _code_of(exc.value) == "SESSION_NOT_FOUND"


@pytest.mark.asyncio
async def test_document_upload_sanitizes_name_and_sets_canonical_mime(monkeypatch, upload_settings):
    saved: dict = {}

    async def _save(ref, tenant, session, name, content, content_type):
        saved.update(ref=ref, tenant=tenant, session=session, name=name, content_type=content_type)

    monkeypatch.setattr(chat_router._file_store, "save_file", _save)
    result = await chat_router.upload_chat_file(
        file=_Upload(filename="../../notes.TXT", content_type="text/plain", content=b"hello"),
        session_id="sess-1",
        _auth=None,
        _feature=None,
    )
    assert saved["name"] == "notes.TXT"
    assert saved["content_type"] == "text/plain"
    assert result["mime"] == "text/plain"


@pytest.mark.asyncio
async def test_document_upload_rejects_magic_mismatch(monkeypatch, upload_settings):
    async def _save(*args, **kwargs):
        raise AssertionError("类型不匹配不得落库")

    monkeypatch.setattr(chat_router._file_store, "save_file", _save)
    with pytest.raises(AppError) as exc:
        await chat_router.upload_chat_file(
            file=_Upload(filename="fake.pdf", content_type="application/pdf", content=b"not pdf"),
            session_id="sess-1",
            _auth=None,
            _feature=None,
        )
    assert _code_of(exc.value) == "FILE_CONTENT_MISMATCH"


@pytest.mark.asyncio
async def test_document_upload_rejects_binary_text(upload_settings):
    with pytest.raises(AppError) as exc:
        await chat_router.upload_chat_file(
            file=_Upload(filename="a.txt", content_type="text/plain", content=b"\x00\x01binary"),
            session_id="sess-1",
            _auth=None,
            _feature=None,
        )
    assert _code_of(exc.value) == "FILE_CONTENT_MISMATCH"


@pytest.mark.asyncio
async def test_document_upload_accepts_docx_zip_shape(monkeypatch, upload_settings):
    saved: dict = {}
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("word/document.xml", "<w:document/>")
    raw = buffer.getvalue()

    async def _save(ref, tenant, session, name, content, content_type):
        saved.update(name=name, content=content, content_type=content_type)

    monkeypatch.setattr(chat_router._file_store, "save_file", _save)
    result = await chat_router.upload_chat_file(
        file=_Upload(
            filename="a.docx",
            content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            content=raw,
        ),
        session_id="sess-1",
        _auth=None,
        _feature=None,
    )
    assert result["mime"].startswith("application/vnd.openxmlformats")
    assert saved["content"] == raw


def test_validate_docx_rejects_oversized_entry():
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("word/document.xml", "x" * (import_router._MAX_DOCX_ENTRY_BYTES + 1))
    with pytest.raises(ValueError, match="单文件解压"):
        import_router.validate_docx_bytes(buffer.getvalue())


def test_validate_docx_rejects_too_many_entries():
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for i in range(import_router._MAX_DOCX_ENTRIES + 1):
            archive.writestr(f"word/e{i}.xml", "x")
        archive.writestr("word/document.xml", "<w:document/>")
    with pytest.raises(ValueError, match="文件数量"):
        import_router.validate_docx_bytes(buffer.getvalue())


@pytest.mark.asyncio
async def test_jpeg_upload_uses_standard_mime(monkeypatch, upload_settings):
    saved: dict = {}

    async def _save(ref, tenant, session, content, content_type):
        saved.update(content_type=content_type)

    monkeypatch.setattr(chat_router._store, "save_image", _save)
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (2, 2), color=(1, 2, 3)).save(buf, format="JPEG")
    jpeg = buf.getvalue()
    result = await chat_router.upload_chat_image(
        file=_Upload(filename="a.jpg", content_type="image/jpeg", content=jpeg),
        session_id="sess-1",
        _auth=None,
        _feature=None,
    )
    assert saved["content_type"] == "image/jpeg"
    assert result["mime"] == "image/jpeg"


@pytest.mark.asyncio
async def test_document_upload_reads_bounded(upload_settings):
    upload = _Upload(
        filename="big.txt",
        content_type="text/plain",
        content=b"x" * (upload_settings.chat_file_max_bytes + 8),
    )
    with pytest.raises(AppError) as exc:
        await chat_router.upload_chat_file(
            file=upload, session_id="sess-1", _auth=None, _feature=None
        )
    assert _code_of(exc.value) == "FILE_TOO_LARGE"
    assert upload.read_sizes == [upload_settings.chat_file_max_bytes + 1]


@pytest.mark.asyncio
async def test_chat_files_ttl_delete_with_shared_connection(monkeypatch, upload_settings):
    class _Cursor:
        rowcount = 3

        async def fetchone(self):
            return None

    class _Conn:
        def __init__(self):
            self.sql = ""

        async def execute(self, sql, params=None):
            self.sql = sql
            return _Cursor()

    monkeypatch.setattr(chat_files, "get_settings", lambda: upload_settings)
    deleted = await chat_files.delete_expired(connection=_Conn())
    conn = _Conn()
    deleted = await chat_files.delete_expired(connection=conn)
    assert deleted == 3
    assert "DELETE FROM chat_files" in conn.sql


@pytest.mark.asyncio
async def test_chat_files_ttl_delete(monkeypatch, upload_settings):
    class _Cursor:
        rowcount = 3

        async def fetchone(self):
            return None

    class _Conn:
        def __init__(self):
            self.sql = ""

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def execute(self, sql, params=None):
            self.sql = sql
            return _Cursor()

    conn = _Conn()

    class _Pool:
        def connection(self):
            return conn

    monkeypatch.setattr(chat_files, "get_pool", lambda: _Pool())
    monkeypatch.setattr(chat_files, "get_settings", lambda: upload_settings)
    deleted = await chat_files.delete_expired()
    assert deleted == 3
    assert "DELETE FROM chat_files" in conn.sql
