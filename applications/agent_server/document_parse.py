"""对话文档解析：受预算约束、独立进程执行。

- 解析在子进程完成，恶意 PDF/DOCX 的 CPU/内存不会直接压垮 ASGI 事件循环；
- 父进程用 asyncio.wait_for 做硬超时，超时 kill 子进程；
- 解析函数只输出纯文本，不访问 DB / 网络 / 凭据。
"""

from __future__ import annotations

import asyncio
import io
import multiprocessing
from concurrent.futures import ThreadPoolExecutor

from agent_core.logging import get_logger

from agent_server.api.import_router import validate_docx_bytes

logger = get_logger(__name__)

MAX_PDF_PAGES = 200
MAX_PARSE_CHARS = 30_000
DEFAULT_PARSE_TIMEOUT_SECONDS = 10.0
MAX_PARSE_CONCURRENCY = 2

_parse_slots = asyncio.Semaphore(MAX_PARSE_CONCURRENCY)
_process_wait_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="doc-parse-wait")
_mp_ctx = multiprocessing.get_context("spawn")


class DocumentParseError(ValueError):
    """文档解析失败 / 超时 / 超预算；code 是可上屏的固定原因码。"""

    def __init__(self, message: str, code: str = "PARSE_FAILED"):
        super().__init__(message)
        self.code = code


def _budgeted_extract(filename: str, raw: bytes, max_chars: int = MAX_PARSE_CHARS) -> str:
    """子进程内执行：按预算抽取；限制页数、不先拼全文再截断。"""
    suffix = "." + filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if suffix in {".md", ".markdown", ".txt"}:
        return raw.decode("utf-8", errors="replace")[:max_chars]
    if suffix == ".docx":
        validate_docx_bytes(raw)
        from docx import Document

        document = Document(io.BytesIO(raw))
        parts: list[str] = []
        used = 0
        for paragraph in document.paragraphs:
            text = (paragraph.text or "").strip()
            if not text:
                continue
            take = min(len(text), max_chars - used)
            if take <= 0:
                return "\n".join(parts)
            parts.append(text[:take])
            used += take
        for table in document.tables:
            for row in table.rows:
                cells = [cell.text.strip() for cell in row.cells if cell.text and cell.text.strip()]
                if not cells:
                    continue
                text = " | ".join(cells)
                take = min(len(text), max_chars - used)
                if take <= 0:
                    return "\n".join(parts)
                parts.append(text[:take])
                used += take
        return "\n".join(parts)
    if suffix == ".pdf":
        try:
            from pypdf import PdfReader
        except ImportError as exc:  # pragma: no cover - deployment dependency guard
            raise DocumentParseError("PDF 支持未安装", "PDF_DEPENDENCY_MISSING") from exc
        reader = PdfReader(io.BytesIO(raw))
        if reader.is_encrypted:
            raise DocumentParseError("加密 PDF 不支持对话附件", "PDF_ENCRYPTED")
        if len(reader.pages) > MAX_PDF_PAGES:
            raise DocumentParseError(
                f"PDF 页数超过 {MAX_PDF_PAGES} 页上限", "PDF_PAGES_EXCEEDED"
            )
        parts = []
        used = 0
        for page in reader.pages:
            text = (page.extract_text() or "").strip()
            if not text:
                continue
            take = min(len(text), max_chars - used)
            if take <= 0:
                break
            parts.append(text[:take])
            used += take
        return "\n\n".join(parts)
    raise DocumentParseError(f"不支持的文件类型: {suffix or '未知'}", "FILE_TYPE_UNSUPPORTED")


def _worker(conn, filename: str, raw: bytes, max_chars: int) -> None:
    try:
        conn.send((True, _budgeted_extract(filename, raw, max_chars), "", "OK"))
    except DocumentParseError as exc:
        conn.send((False, "", "", exc.code))
    except BaseException:  # noqa: BLE001 — 子进程错误必须回传父进程，原文不回显
        conn.send((False, "", "", "PARSE_FAILED"))
    finally:
        conn.close()


async def parse_document_isolated(
    filename: str,
    raw: bytes,
    *,
    timeout: float = DEFAULT_PARSE_TIMEOUT_SECONDS,
    max_chars: int = MAX_PARSE_CHARS,
) -> str:
    """在独立进程里解析文档；失败/超时抛 DocumentParseError。"""
    async with _parse_slots:
        recv_conn, send_conn = _mp_ctx.Pipe(duplex=False)
        process = _mp_ctx.Process(
            target=_worker, args=(send_conn, filename, raw, max_chars), daemon=True
        )
        process.start()
        send_conn.close()
        try:
            result = await asyncio.wait_for(
                asyncio.get_running_loop().run_in_executor(_process_wait_pool, recv_conn.recv),
                timeout=timeout,
            )
        except asyncio.TimeoutError as exc:
            raise DocumentParseError(f"文档解析超时（>{timeout:.0f}s）", "PARSE_TIMEOUT") from exc
        except EOFError as exc:
            raise DocumentParseError("文档解析进程异常退出", "PARSE_PROCESS_EXITED") from exc
        finally:
            loop = asyncio.get_running_loop()
            if process.is_alive():
                process.terminate()
            await loop.run_in_executor(_process_wait_pool, lambda: process.join(timeout=2))
            if process.is_alive():
                await loop.run_in_executor(_process_wait_pool, process.kill)
                await loop.run_in_executor(_process_wait_pool, process.join)
            process.close()
            recv_conn.close()
        ok, text, _error, code = result
        if not ok:
            raise DocumentParseError("文档解析失败", code or "PARSE_FAILED")
        return text
