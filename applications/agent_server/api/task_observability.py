"""任务级可观测性持久化：task_runs / task_events / task_evidence（migration 034）。

职责两条，共用同一套归属键（tenant_id + thread_id + request_id）：

写侧（/query SSE 流出口逐帧调用）：
    · ``begin_task``    —— 任务主记录置 running（question_preview 截断 200 字）。
    · ``persist_frame`` —— SSE 帧原始 payload 落 task_events（seq 单调递增）；
      evidence 帧另落结构化 task_evidence（仅 count>0 且 preview 非空——与服务端
      SSE 帧语义、前端进表门三处同一条判据，count=0/无片段不入依据列表）。
    · ``finish_task``   —— 终态（completed / failed / rejected）+ 失败原因/答案预览。

读侧（/tasks* 回放端点）：
    全部以服务端断言的 tenant_id + user_id 过滤，查不到一律返回 None（端点层映射 404，
    不区分"不存在"与"不是你的"——不泄露存在性）。

三条纪律：
    · **幂等**：task_events / task_evidence 以 UNIQUE (request_id, seq) + ON CONFLICT
      DO NOTHING 保证重放/重复回调不产生重复行；task_runs 以 request_id 主键 upsert
      （单语句判据，禁止先 SELECT 再 INSERT——同 conversations.py 的归属保护形状）。
    · **写侧 best-effort、读侧 fail-closed**：写失败降级 WARNING 不阻断业务流（观测是
      增强不是正确性依赖），但绝不静默吞掉——日志带 request_id 可排查；**读侧不吞
      异常**：DB 故障必须冒泡、由端点层转 503——在观测面把"查询失败"降级成"没有
      数据"，用户会把故障误读成"该任务没有留存过程"（空态被伪造）。
    · **内存模式 no-op**：pool 为 None（DATABASE_URL 未配置）时全部直接返回，
      测试套件与零依赖冒烟不依赖 PG。
    · **答案正文不进观测表**：done 帧的 answer 全文剔除后才落库——它与 /history
      重复存储且让观测表无限膨胀（无 retention）；回放重建不需要它（回放视图只渲染
      过程面板，回答正文由消息流 /history 展示；task_runs.answer_preview 已截断留档）。
"""

import json
import logging
from typing import Any

logger = logging.getLogger(__name__)

# preview 统一截断口径（question_preview / answer_preview / error）。
PREVIEW_LIMIT = 200

# 终态白名单：rejected 仍是准入拒绝专用；cancelled 用于客户端断开/请求取消。
# running 由 begin_task 写，不接受外部指定。
TERMINAL_STATUSES = frozenset({"completed", "failed", "rejected", "cancelled"})


def _dump(value: Any) -> str:
    """payload → JSONB 文本（与 release_gate_service._dump 同一条序列化口径）。"""
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str
    )


def _preview(text: Any, limit: int = PREVIEW_LIMIT) -> str:
    """统一截断：非字符串/None → 空串，超长截断。"""
    if not isinstance(text, str):
        return ""
    return text[:limit]


async def begin_task(
    pool: Any,
    *,
    request_id: str,
    tenant_id: str,
    thread_id: str,
    session_id: str,
    user_id: str,
    question: str,
) -> None:
    """任务开始：UPSERT running 行。归属保护：冲突行必须是同租户同人，0 行记 WARNING。"""
    if pool is None:
        return
    sql = (
        "INSERT INTO task_runs "
        "(request_id, tenant_id, thread_id, session_id, user_id, status, question_preview) "
        "VALUES (%s, %s, %s, %s, %s, 'running', %s) "
        "ON CONFLICT (request_id) DO UPDATE SET "
        "  status = EXCLUDED.status, question_preview = EXCLUDED.question_preview, "
        "  updated_at = now() "
        "WHERE task_runs.tenant_id = EXCLUDED.tenant_id "
        "  AND task_runs.user_id = EXCLUDED.user_id "
        "RETURNING 1"
    )
    values = (request_id, tenant_id, thread_id, session_id, user_id, _preview(question))
    try:
        async with pool.connection() as conn:
            row = await conn.execute(sql, values)
            if await row.fetchone() is None:
                # 理论不可达：request_id 是本请求新生成的 uuid，冲突行必属同一请求。
                logger.warning(
                    "task_runs 归属保护未命中（request_id=%s tenant=%r user=%r）",
                    request_id, tenant_id, user_id,
                )
    except Exception:
        logger.warning(
            "task observability begin_task failed: request_id=%s", request_id, exc_info=True
        )


async def persist_frame(
    pool: Any,
    *,
    request_id: str,
    tenant_id: str,
    thread_id: str,
    seq: int,
    payload: dict,
) -> None:
    """一帧 = 一次落库。事件全量进 task_events；evidence 帧另进结构化 task_evidence。"""
    if pool is None:
        return
    event_name = str(payload.get("type") or "")
    if event_name == "":
        return
    if event_name == "done":
        # 答案正文剔除（纪律四）：观测表只留 thread_id/tokens_used 等过程事实。
        payload = {k: v for k, v in payload.items() if k != "answer"}
    try:
        async with pool.connection() as conn:
            await conn.execute(
                "INSERT INTO task_events (request_id, tenant_id, thread_id, seq, event, payload) "
                "VALUES (%s, %s, %s, %s, %s, %s) "
                "ON CONFLICT (request_id, seq) DO NOTHING",
                (request_id, tenant_id, thread_id, seq, event_name, _dump(payload)),
            )
            if event_name == "evidence":
                count = payload.get("count")
                preview = payload.get("preview")
                # 进表门三重判据与服务端 SSE 帧语义一致：count>0 且 preview 非空才入依据列表。
                if isinstance(count, int) and count > 0 and isinstance(preview, str) and preview != "":
                    await conn.execute(
                        "INSERT INTO task_evidence "
                        "(request_id, tenant_id, thread_id, seq, node, count, preview) "
                        "VALUES (%s, %s, %s, %s, %s, %s, %s) "
                        "ON CONFLICT (request_id, seq) DO NOTHING",
                        (
                            request_id, tenant_id, thread_id, seq,
                            str(payload.get("node") or ""), count, preview,
                        ),
                    )
    except Exception:
        logger.warning(
            "task observability persist_frame failed: request_id=%s seq=%d event=%s",
            request_id, seq, event_name, exc_info=True,
        )


async def finish_task(
    pool: Any,
    *,
    request_id: str,
    tenant_id: str,
    user_id: str,
    status: str,
    answer_preview: str = "",
    error: str = "",
) -> bool:
    """任务终态。返回 True 仅表示终态确实落库；失败返回 False（不伪装成功）。

    status 必须在白名单内（写错即抛，防把状态机写花）。
    """
    if status not in TERMINAL_STATUSES:
        raise ValueError(f"finish_task: 非法终态 {status!r}（允许 {sorted(TERMINAL_STATUSES)}）")
    if pool is None:
        # 内存模式没有 task_runs 记录可残留，写侧 no-op 视为完成，避免包装器反复重试。
        return True
    sql = (
        "UPDATE task_runs SET status = %s, answer_preview = %s, error = %s, "
        "finished_at = now(), updated_at = now() "
        "WHERE request_id = %s AND tenant_id = %s AND user_id = %s"
    )
    values = (status, _preview(answer_preview), _preview(error), request_id, tenant_id, user_id)
    try:
        async with pool.connection() as conn:
            cur = await conn.execute(sql, values)
            if cur.rowcount <= 0:
                logger.warning(
                    "task observability finish_task matched no row: request_id=%s status=%s",
                    request_id, status,
                )
                return False
            return True
    except Exception:
        logger.warning(
            "task observability finish_task failed: request_id=%s status=%s",
            request_id, status, exc_info=True,
        )
        return False


_TASK_RUN_KEYS = (
    "request_id", "tenant_id", "thread_id", "session_id", "user_id", "status",
    "question_preview", "answer_preview", "error", "started_at", "finished_at", "updated_at",
)
_TASK_EVENT_KEYS = ("seq", "event", "payload", "created_at")
_TASK_EVIDENCE_KEYS = ("seq", "node", "count", "preview", "created_at")


def _row_to_dict(keys: tuple[str, ...], row: Any) -> dict[str, Any]:
    """psycopg3 Row 是 tuple 子类，``dict(row)`` 会炸（ValueError，真环境实锤）；
    与 sessions_service._row_to_dict 同形：硬编码列名 + ``dict(zip(keys, row))``，
    keys 顺序与各读函数的 SELECT 列顺序严格一致。"""
    d = dict(zip(keys, row))
    for k in ("started_at", "finished_at", "updated_at", "created_at"):
        v = d.get(k)
        if v is not None and not isinstance(v, str) and hasattr(v, "isoformat"):
            d[k] = v.isoformat()
    return d


async def get_task(
    pool: Any, *, tenant_id: str, user_id: str, request_id: str,
) -> dict[str, Any] | None:
    """按归属取任务主记录；不存在/跨租户/跨用户 → None（端点层统一 404）。

    ⚠ 读侧不吞异常：DB 故障必须冒泡、由端点层转 503（纪律二），不得伪装成"任务不存在"。
    """
    if pool is None:
        return None
    async with pool.connection() as conn:
        row = await conn.execute(
            "SELECT request_id, tenant_id, thread_id, session_id, user_id, status, "
            "question_preview, answer_preview, error, started_at, finished_at, updated_at "
            "FROM task_runs WHERE request_id = %s AND tenant_id = %s AND user_id = %s",
            (request_id, tenant_id, user_id),
        )
        fetched = await row.fetchone()
        return _row_to_dict(_TASK_RUN_KEYS, fetched) if fetched is not None else None


async def list_session_tasks(
    pool: Any, *, tenant_id: str, user_id: str, session_id: str, limit: int = 200,
) -> list[dict[str, Any]]:
    """某会话的任务列表（最新在前）。session_id 为空 → 空列表（无处可锚）。读异常冒泡。"""
    if pool is None or session_id == "":
        return []
    async with pool.connection() as conn:
        row = await conn.execute(
            "SELECT request_id, tenant_id, thread_id, session_id, user_id, status, "
            "question_preview, answer_preview, error, started_at, finished_at, updated_at "
            "FROM task_runs WHERE tenant_id = %s AND session_id = %s AND user_id = %s "
            "ORDER BY started_at DESC LIMIT %s",
            (tenant_id, session_id, user_id, limit),
        )
        return [_row_to_dict(_TASK_RUN_KEYS, r) for r in await row.fetchall()]


async def get_task_events(
    pool: Any, *, tenant_id: str, request_id: str,
) -> list[dict[str, Any]]:
    """事件时间线（seq 升序）。调用方必须先经 get_task 校验归属。读异常冒泡。"""
    if pool is None:
        return []
    async with pool.connection() as conn:
        row = await conn.execute(
            "SELECT seq, event, payload, created_at FROM task_events "
            "WHERE request_id = %s AND tenant_id = %s ORDER BY seq",
            (request_id, tenant_id),
        )
        out = []
        for r in await row.fetchall():
            d = _row_to_dict(_TASK_EVENT_KEYS, r)
            # payload 落库时是 JSON 文本；psycopg 对 JSONB 列会自动反序列化为 dict，
            # 兜底一次解析（旧行/异常形状不致 500）。
            if isinstance(d.get("payload"), str):
                try:
                    d["payload"] = json.loads(d["payload"])
                except ValueError:
                    d["payload"] = {}
            out.append(d)
        return out


async def get_task_evidence(
    pool: Any, *, tenant_id: str, request_id: str,
) -> list[dict[str, Any]]:
    """依据列表（seq 升序）。调用方必须先经 get_task 校验归属。读异常冒泡。"""
    if pool is None:
        return []
    async with pool.connection() as conn:
        row = await conn.execute(
            "SELECT seq, node, count, preview, created_at FROM task_evidence "
            "WHERE request_id = %s AND tenant_id = %s ORDER BY seq",
            (request_id, tenant_id),
        )
        return [_row_to_dict(_TASK_EVIDENCE_KEYS, r) for r in await row.fetchall()]
