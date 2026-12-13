"""文档导入路由。

隔离契约（ADR-0006 T9/T10）：tenant_id 取服务端上下文（请求链路 ContextVar，
未绑定时回退部署级 DEFAULT_TENANT_ID），**不收客户端表单值**；
workspace_id 保留为归属维，写入前经 resolve_workspace 按调用方租户首次注册（幂等）。
``knowledge_id`` 归属维（plan-knowledge-base-model）：多知识库登记，空 = 未归属。

文本解析（``extract_text``）是公共件：``/kb/uploads`` 的 pgvector 本地分支复用
同一份实现，不复制第二遍（解析口径漂移 = 两路上传行为分叉）。
"""

import io
import zipfile

from agent_runtime.db import get_pool
from agent_runtime.workspace_registry import resolve_workspace, server_tenant_id
from fastapi import APIRouter, Depends, HTTPException, UploadFile

from agent_server.api.auth import verify_api_key
from agent_server.config import get_settings
from agent_server.rag.chunker import split_markdown
from agent_server.rag.embed import embed_query  # noqa: F401 — re-export 保持兼容
from agent_server.rag.store import add_document
from agent_server.schemas import ImportResponse

router = APIRouter()

_TEXT_SUFFIXES = {".md", ".markdown", ".txt"}

# DOCX 是 ZIP：20MB 压缩文件仍可能解压成超大 XML。上传校验与文本抽取共用这些上限。
_MAX_DOCX_ENTRIES = 1000
_MAX_DOCX_UNCOMPRESSED_BYTES = 50 * 1024 * 1024
_MAX_DOCX_ENTRY_BYTES = 10 * 1024 * 1024
_MAX_DOCX_COMPRESSION_RATIO = 200


def validate_docx_bytes(raw: bytes) -> None:
    """校验 DOCX 的 zip 结构和解压规模；不合法抛 ValueError。"""
    if not raw.startswith(b"PK\x03\x04"):
        raise ValueError("DOCX 缺少 ZIP 文件头")
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            infos = archive.infolist()
            if len(infos) > _MAX_DOCX_ENTRIES:
                raise ValueError("DOCX 文件数量超过上限")
            names = {info.filename for info in infos}
            if "word/document.xml" not in names:
                raise ValueError("DOCX 缺少 word/document.xml")
            total = 0
            for info in infos:
                size = int(info.file_size or 0)
                compressed = int(info.compress_size or 0)
                if size > _MAX_DOCX_ENTRY_BYTES:
                    raise ValueError("DOCX 单文件解压大小超过上限")
                total += size
                if total > _MAX_DOCX_UNCOMPRESSED_BYTES:
                    raise ValueError("DOCX 解压总大小超过上限")
                if compressed > 0 and size > 1024 * 1024 and size / compressed > _MAX_DOCX_COMPRESSION_RATIO:
                    raise ValueError("DOCX 压缩比异常")
    except zipfile.BadZipFile as exc:
        raise ValueError("DOCX ZIP 结构损坏") from exc


def _extract_pdf(raw: bytes) -> str:
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise HTTPException(
            status_code=400, detail="PDF 支持需安装可选依赖: pip install agent-platform[pdf]"
        ) from exc
    import io

    reader = PdfReader(io.BytesIO(raw))
    return "\n\n".join((page.extract_text() or "") for page in reader.pages)


def _extract_docx(raw: bytes) -> str:
    """docx → 文本：段落 + 表格单元格。空文件/无文本返回空串。"""
    validate_docx_bytes(raw)
    from docx import Document

    document = Document(io.BytesIO(raw))
    parts = [p.text for p in document.paragraphs if p.text and p.text.strip()]
    for table in document.tables:
        for row in table.rows:
            cells = [c.text.strip() for c in row.cells if c.text and c.text.strip()]
            if cells:
                parts.append(" | ".join(cells))
    return "\n".join(parts)


def extract_text(filename: str, raw: bytes) -> str:
    """按后缀抽取文本：.md/.markdown/.txt 直接解码，.pdf 用 pypdf，.docx 用 python-docx。

    公共解析入口（/import 与 /kb/uploads 的 pgvector 本地分支共用）；
    不支持的后缀抛 ValueError，由调用方决定 HTTP 形状。
    """
    suffix = "." + filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if suffix in _TEXT_SUFFIXES:
        return raw.decode("utf-8", errors="replace")
    if suffix == ".pdf":
        return _extract_pdf(raw)
    if suffix == ".docx":
        return _extract_docx(raw)
    raise ValueError(f"不支持的文件类型: {suffix or '未知'}")


@router.post("/import", response_model=ImportResponse)
async def import_document(
    file: UploadFile,
    workspace_id: str = "default",
    knowledge_id: str = "",
    _auth=Depends(verify_api_key),  # 仅作鉴权闸门（函数体不取凭据值，lint P12）
):
    pool = get_pool()
    if pool is None:
        raise HTTPException(status_code=503, detail="知识库未启用（DATABASE_URL 未配置）")
    filename = file.filename or "upload"
    raw = await file.read()

    try:
        text = extract_text(filename, raw)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    chunks = split_markdown(text)
    if not chunks:
        raise HTTPException(status_code=400, detail="文档内容为空或无法切分")
    # 服务端租户边界（不收表单值）+ workspace 归属解析（ADR-0006 D4 方案 A，首次自动注册）
    tenant_id = server_tenant_id(get_settings().default_tenant_id)
    ws = workspace_id or "default"
    await resolve_workspace(pool, tenant_id, ws)
    doc_id = await add_document(
        pool, source=filename, chunks=chunks, workspace_id=ws,
        knowledge_id=(knowledge_id or "").strip(), tenant_id=tenant_id,
    )
    return ImportResponse(doc_id=doc_id, source=filename, chunks=len(chunks))
