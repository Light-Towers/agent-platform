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
    · **写失败不阻断业务流**：观测是增强不是正确性依赖，任何异常降级为 WARNING 日志
      （带 request_id 可排查），绝不静默吞掉；也绝不因写失败让问答流挂掉。
    · **内存模式 no-op**：pool 为 None（DATABASE_URL 未配置）时全部直接返回，
      测试套件与零依赖冒烟不依赖 PG。
"""

import json
import logging
from typing import Any

logger = logging.getLogger(__name__)

# preview 统一截断口径（question_preview / answer_preview / error）。
PREVIEW_LIMIT = 200

# 终态白名单：finish_task 只接受这三个值（running 由 begin_task 写，不接受外部指定）。
TERMINAL_STATUSES = frozenset({"completed", "failed", "rejected"})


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
            if row.fetchone() is None:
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
) -> None:
    """任务终态。status 必须在白名单内（写错即抛，防把状态机写花）。"""
    if pool is None:
        return
    if status not in TERMINAL_STATUSES:
        raise ValueError(f"finish_task: 非法终态 {status!r}（允许 {sorted(TERMINAL_STATUSES)}）")
    sql = (
        "UPDATE task_runs SET status = %s, answer_preview = %s, error = %s, "
        "finished_at = now(), updated_at = now() "
        "WHERE request_id = %s AND tenant_id = %s AND user_id = %s"
    )
    values = (status, _preview(answer_preview), _preview(error), request_id, tenant_id, user_id)
    try:
        async with pool.connection() as conn:
            await conn.execute(sql, values)
    except Exception:
        logger.warning(
            "task observability finish_task failed: request_id=%s status=%s",
            request_id, status, exc_info=True,
        )


def _iso(value: Any) -> Any:
    """TIMESTAMPTZ → ISO 字符串（JSON 可序列化）；已是 str/None 原样返回。"""
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return value


def _row_to_dict(row: Any) -> dict[str, Any]:
    d = dict(row)
    for key in ("started_at", "finished_at", "updated_at", "created_at"):
        if key in d:
            d[key] = _iso(d[key])
    return d


async def get_task(
    pool: Any, *, tenant_id: str, user_id: str, request_id: str,
) -> dict[str, Any] | None:
    """按归属取任务主记录；不存在/跨租户/跨用户 → None（端点层统一 404）。"""
    if pool is None:
        return None
    try:
        async with pool.connection() as conn:
            row = await conn.execute(
                "SELECT request_id, tenant_id, thread_id, session_id, user_id, status, "
                "question_preview, answer_preview, error, started_at, finished_at, updated_at "
                "FROM task_runs WHERE request_id = %s AND tenant_id = %s AND user_id = %s",
                (request_id, tenant_id, user_id),
            )
            fetched = row.fetchone()
            return _row_to_dict(fetched) if fetched is not None else None
    except Exception:
        logger.warning(
            "task observability get_task failed: request_id=%s", request_id, exc_info=True
        )
        return None


async def list_session_tasks(
    pool: Any, *, tenant_id: str, user_id: str, session_id: str, limit: int = 200,
) -> list[dict[str, Any]]:
    """某会话的任务列表（最新在前）。session_id 为空 → 空列表（无处可锚）。"""
    if pool is None or session_id == "":
        return []
    try:
        async with pool.connection() as conn:
            row = await conn.execute(
                "SELECT request_id, tenant_id, thread_id, session_id, user_id, status, "
                "question_preview, answer_preview, error, started_at, finished_at, updated_at "
                "FROM task_runs WHERE tenant_id = %s AND session_id = %s AND user_id = %s "
                "ORDER BY started_at DESC LIMIT %s",
                (tenant_id, session_id, user_id, limit),
            )
            return [_row_to_dict(r) for r in row.fetchall()]
    except Exception:
        logger.warning(
            "task observability list_session_tasks failed: session_id=%s", session_id,
            exc_info=True,
        )
        return []


async def get_task_events(
    pool: Any, *, tenant_id: str, request_id: str,
) -> list[dict[str, Any]]:
    """事件时间线（seq 升序）。调用方必须先经 get_task 校验归属。"""
    if pool is None:
        return []
    try:
        async with pool.connection() as conn:
            row = await conn.execute(
                "SELECT seq, event, payload, created_at FROM task_events "
                "WHERE request_id = %s AND tenant_id = %s ORDER BY seq",
                (request_id, tenant_id),
            )
            out = []
            for r in row.fetchall():
                d = _row_to_dict(r)
                # payload 落库时是 JSON 文本；psycopg 对 JSONB 列会自动反序列化为 dict，
                # 兜底一次解析（旧行/异常形状不致 500）。
                if isinstance(d.get("payload"), str):
                    try:
                        d["payload"] = json.loads(d["payload"])
                    except ValueError:
                        d["payload"] = {}
                out.append(d)
            return out
    except Exception:
        logger.warning(
            "task observability get_task_events failed: request_id=%s", request_id,
            exc_info=True,
        )
        return []


async def get_task_evidence(
    pool: Any, *, tenant_id: str, request_id: str,
) -> list[dict[str, Any]]:
    """依据列表（seq 升序）。调用方必须先经 get_task 校验归属。"""
    if pool is None:
        return []
    try:
        async with pool.connection() as conn:
            row = await conn.execute(
                "SELECT seq, node, count, preview, created_at FROM task_evidence "
                "WHERE request_id = %s AND tenant_id = %s ORDER BY seq",
                (request_id, tenant_id),
            )
            return [_row_to_dict(r) for r in row.fetchall()]
    except Exception:
        logger.warning(
            "task observability get_task_evidence failed: request_id=%s", request_id,
            exc_info=True,
        )
        return []
