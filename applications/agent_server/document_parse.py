"""对话文档解析：受预算约束、独立进程执行。

- 解析在子进程完成，恶意 PDF/DOCX 的 CPU/内存不会直接压垮 ASGI 事件循环；
- 父进程用 asyncio.wait_for 做硬超时，超时 kill 子进程；
- 解析函数只输出纯文本，不访问 DB / 网络 / 凭据。
"""

from __future__ import annotations

import asyncio
import io
import json
import os
import sys

from agent_core.logging import get_logger

logger = get_logger(__name__)

MAX_PDF_PAGES = 200
MAX_PARSE_CHARS = 30_000
DEFAULT_PARSE_TIMEOUT_SECONDS = 10.0
MAX_PARSE_CONCURRENCY = 2

_parse_slots = asyncio.Semaphore(MAX_PARSE_CONCURRENCY)
_PARSE_SLOTS: dict[int, asyncio.Semaphore] = {}

# 子进程自举代码：只 import 解析模块、从 stdin 读字节、向 stdout 写 JSON。
# 不用 multiprocessing.spawn，避免依赖调用方主模块的 __main__ 保护。
_CHILD_PROGRAM = r"""
import json
import sys

_budgets = json.loads(sys.argv[3]) if len(sys.argv) > 3 else {}
# 必须先设 OS 限制，再导入任何解析/应用模块，让导入阶段也处在预算内。
limits = {}
try:
    import resource
    for _name, _rid, _budget in (
        ("cpu", resource.RLIMIT_CPU, int(_budgets.get("cpu_limit_seconds", 5))),
        ("memory", resource.RLIMIT_AS, int(_budgets.get("memory_limit_mb", 768)) * 1024 * 1024),
        ("file_size", resource.RLIMIT_FSIZE, int(_budgets.get("file_size_limit_mb", 1)) * 1024 * 1024),
    ):
        try:
            _cur_soft, _cur_hard = resource.getrlimit(_rid)
            _target = min(_budget, _cur_hard) if _cur_hard != resource.RLIM_INFINITY else _budget
            resource.setrlimit(_rid, (_target, _cur_hard))
            limits[_name] = True
        except Exception:
            limits[_name] = False
except Exception:
    limits = {"cpu": False, "memory": False, "file_size": False}

from agent_server.document_parse import DocumentParseError, _budgeted_extract

base = {"limits": limits}
filename = sys.argv[1]
max_chars = int(sys.argv[2])
raw = sys.stdin.buffer.read()
try:
    result = {**base, "ok": True, "text": _budgeted_extract(
        filename, raw, max_chars,
        pdf_max_pages=int(_budgets.get("pdf_max_pages", 200)),
    ), "code": "OK"}
except DocumentParseError as exc:
    result = {**base, "ok": False, "text": "", "code": exc.code}
except BaseException:
    result = {**base, "ok": False, "text": "", "code": "PARSE_FAILED"}
sys.stdout.write(json.dumps(result, ensure_ascii=False))
"""


class DocumentParseError(ValueError):
    """文档解析失败 / 超时 / 超预算；code 是可上屏的固定原因码。"""

    def __init__(self, message: str, code: str = "PARSE_FAILED"):
        super().__init__(message)
        self.code = code


def _budgeted_extract(
    filename: str,
    raw: bytes,
    max_chars: int = MAX_PARSE_CHARS,
    *,
    pdf_max_pages: int | None = None,
) -> str:
    """子进程内执行：按预算抽取；限制页数、不先拼全文再截断。"""
    pdf_max_pages = MAX_PDF_PAGES if pdf_max_pages is None else pdf_max_pages
    suffix = "." + filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if suffix in {".md", ".markdown", ".txt"}:
        return raw.decode("utf-8", errors="replace")[:max_chars]
    if suffix == ".docx":
        # DOCX 的 ZIP 结构、解压规模、python-docx 打开/遍历都归入固定码；
        # 异常原文只留服务端日志，不进 SSE。
        try:
            from agent_server.api.import_router import validate_docx_bytes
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
        except DocumentParseError:
            raise
        except Exception as exc:
            raise DocumentParseError("DOCX 结构或解压规模不合法", "DOCX_UNSAFE") from exc
    if suffix == ".pdf":
        try:
            from pypdf import PdfReader
        except ImportError as exc:  # pragma: no cover - deployment dependency guard
            raise DocumentParseError("PDF 支持未安装", "PDF_DEPENDENCY_MISSING") from exc
        reader = PdfReader(io.BytesIO(raw))
        if reader.is_encrypted:
            raise DocumentParseError("加密 PDF 不支持对话附件", "PDF_ENCRYPTED")
        if len(reader.pages) > pdf_max_pages:
            raise DocumentParseError(
                f"PDF 页数超过 {pdf_max_pages} 页上限", "PDF_PAGES_EXCEEDED"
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


async def parse_document_isolated(
    filename: str,
    raw: bytes,
    *,
    timeout: float = DEFAULT_PARSE_TIMEOUT_SECONDS,
    max_chars: int = MAX_PARSE_CHARS,
    pdf_max_pages: int = MAX_PDF_PAGES,
    cpu_limit_seconds: int = 5,
    memory_limit_mb: int = 768,
    file_size_limit_mb: int = 1,
    concurrency: int = MAX_PARSE_CONCURRENCY,
) -> str:
    """在独立 Python 子进程里解析文档；失败/超时抛 DocumentParseError。"""
    slots = _parse_slots if concurrency == MAX_PARSE_CONCURRENCY else _PARSE_SLOTS.setdefault(
        concurrency, asyncio.Semaphore(concurrency)
    )
    budgets = json.dumps({
        "pdf_max_pages": pdf_max_pages,
        "cpu_limit_seconds": cpu_limit_seconds,
        "memory_limit_mb": memory_limit_mb,
        "file_size_limit_mb": file_size_limit_mb,
    })
    async with slots:
        process = await asyncio.create_subprocess_exec(
            sys.executable, "-c", _CHILD_PROGRAM, filename, str(max_chars), budgets,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,  # 原始异常只留子进程，不回显
        )
        timeout_exc: asyncio.TimeoutError | None = None
        stdout = b""
        try:
            stdout, _ = await asyncio.wait_for(process.communicate(raw), timeout=timeout)
        except asyncio.TimeoutError as exc:
            timeout_exc = exc
        finally:
            # 覆盖超时、CancelledError、 communicate 异常三条路径：
            # 请求结束/客户端断开后不留仍运行的解析子进程。
            if process.returncode is None:
                process.kill()
            await process.wait()
        if timeout_exc is not None:
            raise DocumentParseError(
                f"文档解析超时（>{timeout:.0f}s）", "PARSE_TIMEOUT"
            ) from timeout_exc
        try:
            payload = json.loads(stdout.decode("utf-8", "replace"))
        except Exception as exc:
            raise DocumentParseError("文档解析进程异常退出", "PARSE_PROCESS_EXITED") from exc
        limits = payload.get("limits") or {}
        failed_limits = [name for name, ok in limits.items() if ok is not True]
        if failed_limits:
            logger.warning("document parse OS limits not applied: %s", failed_limits)
        # POSIX 生产环境：CPU / 内存限制是硬要求，设置失败就不解析。
        # 非 POSIX 本地开发机通常没有 resource.setrlimit，仅告警降级。
        critical_failed = [n for n in ("cpu", "memory") if limits.get(n) is not True]
        if os.name == "posix" and critical_failed:
            raise DocumentParseError(
                f"文档解析资源限制未生效: {critical_failed}", "RESOURCE_LIMIT_FAILED"
            )
        if not payload.get("ok"):
            raise DocumentParseError("文档解析失败", str(payload.get("code") or "PARSE_FAILED"))
        return str(payload.get("text") or "")
