"""任务过程回放端点（任务级可观测性，migration 034）。

四个只读端点，全部挂在 **服务端硬闸** 之后：

    · GET /tasks?session_id=…                  —— 某会话的任务列表（最新在前）
    · GET /tasks/{task_id}/events              —— 事件时间线（seq 升序，帧原始 payload）
    · GET /tasks/{task_id}/evidence            —— 依据列表（seq 升序，node/count/preview）
    · GET /tasks/{task_id}/observability       —— 任务 + 事件 + 依据一次拿齐（前端回放用）

权限语义（"查看过程仅管理员可见"的**服务端**落地）：
    · ``verify_api_key``（401 先于 403）+ ``require_feature("observability.view")``（403）。
      该 feature 码只进 ``_ADMIN`` 集——前端 ``authRole === 'admin'`` 的显隐是 UX，
      这里才是安全边界（前端显隐不能代替服务端鉴权）。
    · 租户/用户绑定：全部查询带服务端断言的 ``tenant_id`` + ``user_id``（ContextVar，
      不允许客户端自报归属）；任务不属于本调用方一律 404（不区分"不存在"与"不是你的"，
      不泄露存在性）。

数据脱敏边界：payload 是服务端自己下发过的 SSE 帧原样（写入时即受"不记录密码/token/
完整 Secret"约束），本端点不做二次加工——回放与实时看到的是同一批字节。
"""

from typing import Any

from agent_core.guardrails.errors import AppError
from agent_runtime.db import get_pool
from agent_runtime.workspace_registry import asserted_user_id, server_tenant_id
from fastapi import APIRouter, Depends
from pydantic import BaseModel

from agent_server.api.auth import require_feature, verify_api_key
from agent_server.api.task_observability import (
    get_task,
    get_task_events,
    get_task_evidence,
    list_session_tasks,
)
from agent_server.config import get_settings

router = APIRouter()


class TaskRunInfo(BaseModel):
    request_id: str
    thread_id: str
    session_id: str
    status: str
    question_preview: str
    answer_preview: str
    error: str
    started_at: str | None = None
    finished_at: str | None = None


class TaskEventRecord(BaseModel):
    seq: int
    event: str
    payload: dict[str, Any]
    created_at: str | None = None


class TaskEvidenceRecord(BaseModel):
    seq: int
    node: str
    count: int
    preview: str
    created_at: str | None = None


class TaskListResponse(BaseModel):
    session_id: str
    count: int
    tasks: list[TaskRunInfo]


class TaskEventsResponse(BaseModel):
    task_id: str
    count: int
    events: list[TaskEventRecord]


class TaskEvidenceResponse(BaseModel):
    task_id: str
    count: int
    evidence: list[TaskEvidenceRecord]


class TaskObservabilityResponse(BaseModel):
    task: TaskRunInfo
    events: list[TaskEventRecord]
    evidence: list[TaskEvidenceRecord]


def _asserted_scope() -> tuple[str, str]:
    """服务端断言的 (tenant_id, user_id)。tenant 取值纪律与 query_router 同源。"""
    tenant = server_tenant_id(get_settings().default_tenant_id)
    return tenant, asserted_user_id() or ""


async def _read_or_503(fn, **kwargs: Any) -> Any:
    """读侧异常 → 503（fail-closed）：DB 故障不得被伪装成"没有数据"或"任务不存在"。

    与写侧 best-effort 相对：观测读面查询失败时给前端可区分的错误码
    （TASK_OBSERVABILITY_UNAVAILABLE），前端显示"加载失败，请重试"而不是空态。
    """
    try:
        return await fn(get_pool(), **kwargs)
    except AppError:
        raise
    except Exception as e:
        raise AppError(
            503, "TASK_OBSERVABILITY_UNAVAILABLE", "任务过程数据暂时不可读，请稍后重试",
        ) from e


async def _require_task(task_id: str, tenant: str, user: str) -> dict[str, Any]:
    """取任务主记录；不存在/跨租户/跨用户统一 404（不泄露存在性）；读故障 503。"""
    task = await _read_or_503(get_task, tenant_id=tenant, user_id=user, request_id=task_id)
    if task is None:
        raise AppError(404, "TASK_NOT_FOUND", "任务不存在")
    return task


@router.get("/tasks")
async def list_tasks(
    session_id: str = "",
    _auth: None = Depends(verify_api_key),
    _feature: None = Depends(require_feature("observability.view")),
) -> TaskListResponse:
    tenant, user = _asserted_scope()
    rows = await _read_or_503(
        list_session_tasks, tenant_id=tenant, user_id=user, session_id=session_id,
    )
    return TaskListResponse(
        session_id=session_id,
        count=len(rows),
        tasks=[TaskRunInfo(**{k: v for k, v in r.items() if k in TaskRunInfo.model_fields}) for r in rows],
    )


@router.get("/tasks/{task_id}/events")
async def get_task_events_view(
    task_id: str,
    _auth: None = Depends(verify_api_key),
    _feature: None = Depends(require_feature("observability.view")),
) -> TaskEventsResponse:
    tenant, user = _asserted_scope()
    await _require_task(task_id, tenant, user)
    rows = await _read_or_503(get_task_events, tenant_id=tenant, request_id=task_id)
    return TaskEventsResponse(
        task_id=task_id,
        count=len(rows),
        events=[TaskEventRecord(**{k: v for k, v in r.items() if k in TaskEventRecord.model_fields}) for r in rows],
    )


@router.get("/tasks/{task_id}/evidence")
async def get_task_evidence_view(
    task_id: str,
    _auth: None = Depends(verify_api_key),
    _feature: None = Depends(require_feature("observability.view")),
) -> TaskEvidenceResponse:
    tenant, user = _asserted_scope()
    await _require_task(task_id, tenant, user)
    rows = await _read_or_503(get_task_evidence, tenant_id=tenant, request_id=task_id)
    return TaskEvidenceResponse(
        task_id=task_id,
        count=len(rows),
        evidence=[TaskEvidenceRecord(**{k: v for k, v in r.items() if k in TaskEvidenceRecord.model_fields}) for r in rows],
    )


@router.get("/tasks/{task_id}/observability")
async def get_task_observability(
    task_id: str,
    _auth: None = Depends(verify_api_key),
    _feature: None = Depends(require_feature("observability.view")),
) -> TaskObservabilityResponse:
    """前端回放主入口：任务元数据 + 事件时间线 + 依据列表一次拿齐。"""
    tenant, user = _asserted_scope()
    task = await _require_task(task_id, tenant, user)
    events = await _read_or_503(get_task_events, tenant_id=tenant, request_id=task_id)
    evidence = await _read_or_503(get_task_evidence, tenant_id=tenant, request_id=task_id)
    return TaskObservabilityResponse(
        task=TaskRunInfo(**{k: v for k, v in task.items() if k in TaskRunInfo.model_fields}),
        events=[TaskEventRecord(**{k: v for k, v in r.items() if k in TaskEventRecord.model_fields}) for r in events],
        evidence=[TaskEvidenceRecord(**{k: v for k, v in r.items() if k in TaskEvidenceRecord.model_fields}) for r in evidence],
    )
