"""查询路由（SSE 流式）：/query。"""

import asyncio
import base64
import hashlib
import logging
import uuid
from typing import Any

from agent_core.guardrails.errors import AppError, mask_exception_for_client, stream_error_frame
from agent_core.runtime.lease import AsyncLease
from agent_core.tracing import get_request_id, record_request_attributes, user_query_hash
from agent_runtime.cache import get_cache
from agent_runtime.coordinator import CoordinationLeaseLost, CoordinationUnavailable
from agent_runtime.db import get_pool
from agent_runtime.execution_scheduler import QueueFull
from agent_runtime.planner.execution_policy import SESSION_WRITE, guard_effect
from agent_runtime.planner.protocol import PlannerContext
from agent_runtime.schemas import ADMISSION_ADMITTED, ADMISSION_QUEUED, ADMISSION_REJECTED
from agent_runtime.stream_lifecycle import guarded_task_stream, resource_lifecycle_stream
from agent_runtime.workspace_registry import asserted_user_id, resolve_workspace, server_tenant_id
from fastapi import APIRouter, Depends, Header, Request
from fastapi.responses import StreamingResponse
from shared_schemas import sse_pack

from agent_server import chat_files as _chat_files
from agent_server import chat_images as _chat_images
from agent_server.api import sessions_service as _sessions
from agent_server.api import task_observability as _task_obs
from agent_server.api.auth import require_feature, resolve_thread_id, verify_api_key
from agent_server.config import get_settings
from agent_server.document_parse import DocumentParseError, parse_document_isolated
from agent_server.evidence_sink import bind_sink, reset_sink
from agent_server.image_validation import is_image_data_uri_shape, validate_image_data_uri_async
from agent_server.memory import thread_persist as _thread_persist
from agent_server.rag.embed import embed_query
from agent_server.rich_answer_adapter import to_rich_answer
from agent_server.schemas import Priority, QueryRequest

logger = logging.getLogger(__name__)
router = APIRouter()

async def compute_intent_rewrite(
    *,
    raw_query: str,
    settings,
    planner_runtime,
    request_usage: dict[str, int],
    checkpointer,
    thread_id: str,
    classify_intent_fn=None,
    rewrite_fn=None,
) -> tuple[str, str, list | None]:
    """意图/改写独立开关的可测试实现。

    模型代理与开关解耦：INTENT_ENABLED=false / REWRITE_ENABLED=true 时仍可改写。
    失败各自降级，不让一个开关的失败拖垮另一个。
    """
    intent_str = ""
    rewritten_query = ""
    early_messages: list | None = None
    early_model = (
        _UsageRecordingModel(planner_runtime.llm, request_usage)
        if planner_runtime is not None else None
    )
    if settings.intent_enabled and planner_runtime is not None:
        try:
            classify = classify_intent_fn
            if classify is None:
                from agent_core.intent import classify_intent as classify
            intent = await classify(raw_query, model=early_model)
            if intent.embedding_real:
                intent_str = intent.primary.value
        except Exception:
            logger.warning("意图识别失败，降级无意图", exc_info=True)
    if settings.rewrite_enabled and planner_runtime is not None:
        try:
            rewrite = rewrite_fn
            if rewrite is None:
                from agent_server.intent_rewrite import rewrite_query_for_query as rewrite
            early_messages = (
                await _thread_persist.read_thread_messages(checkpointer, thread_id)
                if checkpointer is not None else []
            )
            rewritten = await rewrite(raw_query, early_messages, early_model)
            rewritten_query = rewritten.rewritten_query
        except Exception:
            logger.warning("Query 改写失败，降级原文", exc_info=True)
    return intent_str, rewritten_query, early_messages


def _server_identities(req, tenant: str) -> tuple[str, str, str]:
    """返回 (asserted_user, resource_user, memory_user)。

    - asserted_user：服务端断言的人；空串表示本跳没有可断言的人；
    - resource_user：配额键，未断言时退到 tenant 的**稳定**桶；
    - memory_user：私有记忆授权键，未断言时用不可匹配哨兵 fail-closed。
    请求体 user_id 永不作为这三个值的来源。
    """
    asserted = asserted_user_id() or ""
    resource = asserted or tenant
    # 随机不可匹配哨兵：请求体无法影响；未断言身份时 private memory 必然 fail-closed。
    memory = asserted or f"unasserted:{uuid.uuid4().hex}"
    return asserted, resource, memory


@router.post("/query")
async def query(
    req: QueryRequest,
    request: Request,
    _auth=Depends(verify_api_key),  # 仅作鉴权闸门：B7b-4 后会话身份不再从凭据派生，故本函数不使用其返回值
    _feature=Depends(require_feature("chat.run")),  # 401 先于 403：_auth 必须在前
    x_priority: str | None = Header(default=None, alias="X-Priority"),
    traceparent: str | None = Header(default=None),
):
    settings = get_settings()
    thread_id = resolve_thread_id(req.session_id)
    # T2.1/G2：租户取服务端断言（ContextVar 优先，其次部署级 default），body
    # 自报值仅作比对——显式携带且与断言不符记 WARNING（10-10 选项 A 观测期软
    # 模式；403 硬拒属 T2.5 契约层，与本批正交）。下方全部取值点统一用 tenant。
    tenant = server_tenant_id(settings.default_tenant_id)
    if req.tenant_id and req.tenant_id != tenant:
        logger.warning(
            "body tenant_id 与服务端断言不一致，以断言为准（body=%r asserted=%r）",
            req.tenant_id,
            tenant,
        )
    pool = get_pool()
    user_id, resource_user_id, memory_user_id = _server_identities(req, tenant)
    if req.user_id and user_id and req.user_id != user_id:
        logger.warning("body user_id 与服务端断言不一致，以服务端断言为准")
    # 多会话：session_id 若是服务端签发且归属匹配的会话 → 切到会话专属 thread_id；
    # 否则（无 session_id / 旧 id / 归属不符）保持 L39 的断言主体 thread_id 逐字不变（D-l 红线）。
    session_thread = await _sessions.resolve_session_thread(
        pool, req.session_id, org_id=tenant, user_id=user_id,
    )
    # 附件只做轻量引用签名用于缓存键；真正的 DB 读取/文件解析延后到准入之后。
    # 只有归属校验通过的 session 才能使用 chat-images/chat-files ref（跨会话引用直接跳过）。
    attachment_session = req.session_id if session_thread is not None else ""
    images: list[str] = []
    files_list: list[dict[str, str]] = []
    validated_attachments: list[dict[str, str]] = []
    attachment_issues: list[str] = []
    img_sig = _image_ref_signature(req.context, tenant, attachment_session)
    fls_sig = _file_ref_signature(req.context, tenant, attachment_session)
    graph = request.app.state.graph
    planner = getattr(request.app.state, "planner", None)
    planner_runtime = getattr(request.app.state, "planner_runtime", None)
    checkpointer = getattr(request.app.state, "checkpointer", None)
    if session_thread is not None:
        thread_id = session_thread
        await _sessions.touch_session(
            pool, req.session_id, org_id=tenant, user_id=asserted_user_id() or "",
        )
    scheduler = getattr(request.app.state, "scheduler", None)
    status_store = getattr(request.app.state, "status_store", None)
    cost_governance = getattr(request.app.state, "cost_governance", None)

    # ADR-0006 T10/D4：使用 workspace_id 前解析其租户归属（首次引用自动注册，幂等）。
    # 读路径 best-effort：注册失败不阻断对话（数据召回仍由 (tenant_id, workspace_id)
    # 谓词兜底隔离，见 rag/store.py；sql 训练三件套的同类隔离已随 agent_server/sql
    # 退役移交 nl2sql-service，见 ADR-0011 §7）；租户取服务端断言（T2.1，见上方 tenant 取值）。
    if pool is not None:
        try:
            await resolve_workspace(pool, tenant, req.workspace_id)
        except Exception:
            logger.warning("workspace 归属解析失败（降级继续，读侧仍按租户谓词）", exc_info=True)

    # 层次2 意图/改写计算已移到准入/并发闸门之后（review P1-3：闸门先拦截，不付 LLM 成本），
    # 紧邻下方缓存读之前执行；guard 上提后未脱敏文本不再进入 LLM/embedding/缓存（review P0-1）。

    # priority 来源优先级：X-Priority header > req.priority body > 默认 normal
    priority: Priority = "normal"
    if x_priority in ("high", "normal", "low"):
        priority = x_priority
    elif req.priority in ("high", "normal", "low"):
        priority = req.priority

    request_id = str(uuid.uuid4())

    # 观测（S2）：请求级 server span 由 TracingMiddleware 创建（含入站 traceparent 父链），
    # 这里尽早补业务属性，使 429/409/cache_hit/断连等旁路路径同样落属性（R10）；
    # 未启用 tracing 时静默 no-op（opt-in 铁律零开销）。
    record_request_attributes(
        {
            "request_id": request_id,
            "thread_id": thread_id,
            "priority": priority,
            "question_hash": user_query_hash(req.query),  # 脱敏：仅长度+哈希，不含全文
            "question_length": len(req.query),
        }
    )

    # 统一生命周期租约（幂等）：从第一个可泄漏资源申请起注册清理回调。
    lease = AsyncLease()
    scheduler_enqueued = False
    scheduler_started = False

    # V3 Phase 4: Cost Governance check（先于 Scheduler 入队，拒绝时无队列记录）
    if cost_governance is not None:
        from agent_runtime.cost_governance import BudgetDimension, BudgetExceeded

        try:
            await cost_governance.check(tenant, BudgetDimension.REQUESTS, estimated_amount=1)
        except BudgetExceeded:
            raise AppError(429, "BUDGET_EXCEEDED", "请求额度已耗尽，请稍后重试")

    # Phase 2: durable admission 前置（同样先于 Scheduler 入队）
    decision = None
    admission_controller = getattr(request.app.state, "admission_controller", None)
    if admission_controller is not None and settings.admission_effective_enabled:
        decision = await admission_controller.enqueue(
            request_id, thread_id, resource_user_id, priority
        )
        lease.on_release(lambda: admission_controller.mark_completed(request_id))
        if decision.status == ADMISSION_REJECTED:
            await lease.release()
            rejected = decision.reason or "ADMISSION_REJECTED"
            if rejected == "RATE_LIMITED":
                raise AppError(429, "RATE_LIMITED", "请求过于频繁，请稍后重试")
            raise AppError(503, rejected, "服务暂不可用，请稍后重试")

    # V3 Phase 2: ExecutionScheduler 入队（opt-in）。QueueFull 是 backpressure，
    # 必须明确 503；Scheduler 存储故障也不能伪装成"没装调度器"继续放行。
    if scheduler is not None:
        from agent_runtime.execution_scheduler import ExecutionPriority, ExecutionRequest

        sched_priority = ExecutionPriority.NORMAL
        if priority == "high":
            sched_priority = ExecutionPriority.HIGH
        elif priority == "low":
            sched_priority = ExecutionPriority.LOW
        try:
            await scheduler.submit(ExecutionRequest(
                execution_id=request_id,
                tenant_id=tenant,
                session_id=thread_id,
                user_id=resource_user_id,
                priority=sched_priority,
            ))
            scheduler_enqueued = True
            # 入队成功即登记撤销；所有提前退出都通过 lease.release() 收敛。
            lease.on_release(lambda: scheduler.cancel(request_id))
        except QueueFull:
            await lease.release()
            raise AppError(
                503, "SCHEDULER_QUEUE_FULL", "调度队列已满，请稍后重试",
                headers={"Retry-After": "5"},
            )
        except Exception:
            await lease.release()
            logger.warning("scheduler submit failed", exc_info=True)
            raise AppError(
                503, "SCHEDULER_UNAVAILABLE", "调度服务暂不可用，请稍后重试",
                headers={"Retry-After": "5"},
            )

    # Phase 2: 会话并发协调前置
    coordinator = getattr(request.app.state, "coordinator", None)
    coord_decision = None
    if coordinator is not None and settings.coordination_enabled:
        lease.on_release(lambda: coordinator.release(thread_id, request_id))
        if hasattr(coordinator, "cancel"):
            lease.on_release(lambda: coordinator.cancel(thread_id, request_id))
        try:
            coord_decision = await coordinator.acquire(thread_id, request_id)
        except CoordinationUnavailable:
            await lease.release()
            raise AppError(
                503, "COORDINATION_UNAVAILABLE", "会话协调服务暂不可用，请稍后重试",
                headers={"Retry-After": "5"},
            )
        except Exception:
            # acquire 自身异常（如 PG lease 后端故障）也必须释放已登记的容量。
            await lease.release()
            raise
        if coord_decision.decision_type == "reject":
            await lease.release()
            raise AppError(409, "CONCURRENCY_REJECTED", "当前会话已有请求在执行，请稍后重试")

    # 层次2 意图/改写（review P0-1/P1-3/P2-5/P2-6）：
    # 位置在准入/并发/预算闸门之后 —— 被闸门拒绝时不付 LLM 成本。
    # guard 上提：未脱敏文本绝不进入 LLM/embedding/缓存（闭环 guard 旁路）。
    intent_str = ""
    rewritten_query = ""
    # A2.1：请求级 token 累加器（早段意图/改写 + 主执行）；done 帧汇总，不改 status 形状。
    request_usage: dict[str, int] = {"pre": 0, "main": 0}
    _early_messages = None  # P2-5：历史上提一次，复用给 PlannerContext
    _raw_query = req.query

    # ---- 任务级可观测性（migration 034）：/query 帧流统一出口 ----
    # 帧内容零改动：_emit 只在发出前旁路落库（seq 单调递增 + (request_id, seq) 唯一
    # 约束幂等）。**刻意持久化帧原始 payload 而非展示文本**：前端回放时把 payload
    # 重喂给同一套 applyFrame 归约器重建时间线/依据/答案——服务端与前端只有一套
    # 文案生成器，杜绝"实时拼一份、回放拼一份"的两处实现漂移。
    # 写入失败降级 WARNING 不阻断问答流（观测是增强不是正确性依赖；但绝不静默——
    # 日志带 request_id 可排查）。内存模式（pool=None）service 层直接 no-op。
    _task_seq = 0
    _task_finished = False
    stream_completed = False
    stream_cancelled = False
    stream_rejected = False

    async def _task_begin() -> None:
        """任务开始：落 running 行（question_preview 截 200 字）。"""
        await _task_obs.begin_task(
            pool, request_id=request_id, tenant_id=tenant, thread_id=thread_id,
            session_id=req.session_id or "", user_id=asserted_user_id() or "",
            question=_raw_query,
        )

    async def _task_finish(status: str, answer_preview: str = "", error: str = "") -> bool:
        """任务终态：只有 DB 真正写入成功才置内存标志，避免假终态掩盖 running 残留。"""
        nonlocal _task_finished
        ok = await _task_obs.finish_task(
            pool, request_id=request_id, tenant_id=tenant,
            user_id=asserted_user_id() or "", status=status,
            answer_preview=answer_preview, error=error,
        )
        if ok:
            _task_finished = True
        return ok

    async def _emit(payload: dict) -> dict:
        """一帧 = 一次旁路落库，原样返回 payload。所有 SSE yield 点必须经它。"""
        nonlocal _task_seq
        await _task_obs.persist_frame(
            pool, request_id=request_id, tenant_id=tenant, thread_id=thread_id,
            seq=_task_seq, payload=payload,
        )
        _task_seq += 1
        return payload

    async def _failure_frame() -> dict:
        """旁路流失败时的统一错误帧：固定码，不回显异常原文。"""
        return _sse(await _emit(stream_error_frame(
            "INTERNAL_ERROR", "任务流异常终止", get_request_id() or request_id
        )))

    def _task_stream(body):
        """SSE 任务生命周期装配：单一实现在 agent_runtime.stream_lifecycle。"""
        return guarded_task_stream(
            body,
            begin=_task_begin,
            finish=_task_finish,
            is_finished=lambda: _task_finished,
            failure_frame=_failure_frame,
            cancel_status="cancelled",
        )

    def _mark_cancelled() -> None:
        nonlocal stream_cancelled
        stream_cancelled = True

    async def _finalize_resources() -> None:
        """本请求的资源清场策略；循环/状态机由 runtime 外壳保证调用。"""
        if scheduler is not None:
            from agent_runtime.execution_scheduler import QueueStatus

            target = (
                QueueStatus.COMPLETED if stream_completed
                else QueueStatus.CANCELLED if (stream_cancelled or stream_rejected)
                else QueueStatus.FAILED
            )
            try:
                if scheduler_enqueued:
                    if hasattr(scheduler, "finalize"):
                        # 不依赖本地 scheduler_started：后端真实状态才是终态依据。
                        await scheduler.finalize(request_id, target)
                    elif scheduler_started:
                        await scheduler.complete(request_id, target)
                    else:
                        await scheduler.cancel(request_id)
            except Exception:
                logger.warning("scheduler terminal cleanup failed", exc_info=True)
        if status_store is not None:
            from agent_runtime.execution_status import ExecutionStatus, ExecutionStatusRecord

            target_status = (
                ExecutionStatus.SUCCEEDED if stream_completed
                else ExecutionStatus.CANCELLED if (stream_cancelled or stream_rejected)
                else ExecutionStatus.FAILED
            )
            try:
                await status_store.save(ExecutionStatusRecord(
                    execution_id=request_id, status=target_status
                ))
            except Exception:
                logger.warning("status save terminal failed", exc_info=True)
        await lease.release()

    def _resource_stream(body):
        """SSE 资源生命周期装配：单一实现在 agent_runtime.stream_lifecycle。"""
        return resource_lifecycle_stream(
            body, finalize=_finalize_resources, on_cancel=_mark_cancelled
        )

    if settings.guard_enabled:
        from agent_core.guardrails.input_guard import guard_input
        _guard = guard_input(_raw_query)
        _raw_query = _guard["redacted_text"]
        if _guard["blocked"]:
            # 注入拦截：不进任何 LLM/缓存；统一生命周期包装负责资源收敛。
            async def _blocked_stream():
                nonlocal stream_completed
                yield _sse(await _emit({"type": "answer", "text": "抱歉，您的输入包含不安全的内容，请重新描述。"}))
                await _task_finish("completed")
                stream_completed = True
                yield _sse(await _emit({"type": "done", "thread_id": thread_id, "tokens_used": request_usage["pre"] + request_usage["main"]}))

            return StreamingResponse(
                _resource_stream(_task_stream(_blocked_stream())),
                media_type="text/event-stream",
                headers={"X-Trace-Id": request_id},
            )

    # 意图/改写的实际计算延后到下方「L1 缓存未命中」之后（review P1-3：cache hit 零额外 LLM）。
    _cache_query = _raw_query  # 初值=脱敏原文；仅 L1 miss 且改写成功时才替换为改写文本

    async def _compute_intent_rewrite() -> None:
        """L1 miss 后才调用：算意图与改写（独立 try 降级，P2-6），结果写外层变量。"""
        nonlocal intent_str, rewritten_query, _cache_query, _early_messages
        # 观测标志（review P1-3）：区分"开关开了且真算了"与"装了没接上"；精确 token 计量受 ctx 边界
        # 限制（execution() 外无 ctx）登记为跟进，此处至少让请求级 span 有可核对的布尔。
        record_request_attributes({
            "intent_wiring_computed": bool(settings.intent_enabled or settings.rewrite_enabled),
        })
        intent_str, rewritten_query, _early_messages = await compute_intent_rewrite(
            raw_query=_raw_query,
            settings=settings,
            planner_runtime=planner_runtime,
            request_usage=request_usage,
            checkpointer=checkpointer,
            thread_id=thread_id,
        )
        _cache_query = rewritten_query or _raw_query

    # 语义缓存：命中直接返回。命中是正常路径，但 coordinator.acquire 已占用槽位、
    # admission 已可能 admitted —— 必须在返回前统一清理，否则同 session 后续请求
    # 会永久排队（P0: cache-hit leak）。缓存是优化不是正确性依赖：任何异常都按未命中继续。
    q_embedding: list[float] | None = None
    cache_backend = get_cache("agent_server")
    cached = ""
    if cache_backend.enabled:
        # 向量只是 L2 的前提，不是缓存的前提：L1 精确命中与负缓存都不需要向量，
        # 后端在 embedding=None 时会自行派生、失败则只跳过 L2（valkey_backend
        # `_resolve_embedding`）。所以这里**不许**让嵌入器异常连带跳过整块 get()——
        # 那会让嵌入器故障期间连 L1 都不查、写侧条件 `q_embedding is not None` 永假，
        # 缓存整片失效而 `/health` 依旧 ready（"装了但没接上"，ADR-0013 §2.3 同族）。
        # knowledge_id 纳入缓存键：选不同知识库问同一问题不能串缓存。
        kb_scope = {"kb": req.knowledge_id} if req.knowledge_id else None
        if img_sig:  # 有图：图片签名纳入缓存键，同文不同图不串味（plan-image-qa-fullstack）
            kb_scope = {**(kb_scope or {}), "imgs": img_sig}
        if fls_sig:  # 有文档：文件指纹纳入缓存键，同文不同文件不串味
            kb_scope = {**(kb_scope or {}), "fls": fls_sig}
        # 阶段 1：L1 精确探测（脱敏原文、无 embedding、无意图/改写 LLM）——命中零额外成本
        try:
            cache_hit = await cache_backend.get(
                tenant_id=tenant, intent="", rewritten_query=_raw_query,
                embedding=None, kb_versions=kb_scope,
            )
            if cache_hit is not None and cache_hit.layer != "null":
                cached = str(cache_hit.value.get("answer") or "")
        except Exception:
            logger.warning("L1 cache lookup failed; continue", exc_info=True)
        # 阶段 2：L1 未命中 → 先算意图/改写（仅开启时付费；cache hit 已在阶段1返回，零额外 LLM），
        # 再 embed + L2 语义探测（embedding 是既有能力，默认关时也照旧执行，零回归）。
        if not cached:
            await _compute_intent_rewrite()
            try:
                q_embedding = await embed_query(_cache_query)
            except Exception:
                logger.warning("query embedding failed; semantic cache degrades to L1-only", exc_info=True)
            try:
                cache_hit = await cache_backend.get(
                    tenant_id=tenant, intent=intent_str, rewritten_query=_cache_query,
                    embedding=q_embedding, kb_versions=kb_scope,
                )
                if cache_hit is not None and cache_hit.layer != "null":
                    cached = str(cache_hit.value.get("answer") or "")
            except Exception:
                logger.warning("L2 cache lookup failed; continue", exc_info=True)
    async def _assert_coordination_fence() -> None:
        """分布式执行权失效后不得继续写缓存/历史等副作用。"""
        if coordinator is None or not hasattr(coordinator, "assert_fence"):
            return
        try:
            await coordinator.assert_fence(thread_id, request_id)
        except CoordinationLeaseLost:
            raise AppError(503, "COORDINATION_LEASE_LOST", "会话执行租约已失效，请重试")

    async def _persist_completed_turn(
        answer: str,
        *,
        snapshot=None,
        attachments: list[dict[str, Any]] | None = None,
    ) -> None:
        """正常回答与缓存命中共用的历史落库出口；评测态仍 fail-closed。"""
        if not answer or checkpointer is None:
            return
        await _assert_coordination_fence()
        guard_effect(SESSION_WRITE)
        await _thread_persist.append_thread(
            checkpointer,
            thread_id,
            req.query,
            answer,
            snapshot=snapshot,
            attachments=[dict(a) for a in (attachments or [])],
        )

    if cached:
        # cache-hit 的成功标志只在流真正完成后设置，避免 begin 阶段取消被记为 SUCCEEDED。
        async def _cached_stream():
            nonlocal stream_completed
            yield _sse(await _emit({"type": "cache_hit", "text": cached}))
            # 缓存命中同样形成一轮对话历史；附件元数据是附属展示能力，任何故障降级为空。
            try:
                cached_attachments = await _validated_attachment_metadata(
                    req.context, tenant, attachment_session
                )
            except Exception:
                logger.warning("cached attachment metadata degraded", exc_info=True)
                cached_attachments = []
            await _persist_completed_turn(cached, attachments=cached_attachments)
            await _task_finish("completed", answer_preview=cached)
            stream_completed = True
            yield _sse(await _emit({"type": "done", "thread_id": thread_id, "tokens_used": request_usage["pre"] + request_usage["main"]}))

        # R10：cache_hit 旁路同样落 span 属性（请求级 span 由中间件创建，此处补业务语义）
        record_request_attributes({"cache_hit": True})
        return StreamingResponse(
            _resource_stream(_task_stream(_cached_stream())),
            media_type="text/event-stream",
            headers={"X-Trace-Id": request_id},
        )

    config = {"configurable": {"thread_id": thread_id}}

    async def _stream():
        # decision 定义在 query() 作用域，闭包内需写回它（否则闭包内存在
        # 赋值即被视为局部变量，导致 queued 分支未触发时读取未初始化局部变量
        # → UnboundLocalError F823）。
        nonlocal decision, images, files_list, validated_attachments
        nonlocal scheduler_started, stream_completed, stream_rejected
        # images / img_sig 在 query() 作用域已解析（闭包可读），供 PlannerContext 与缓存键共用。
        # Phase 2: admission 排队阻塞等待（路径一：queued 时真正等待补位唤醒）
        if (
            admission_controller is not None
            and settings.admission_effective_enabled
            and decision is not None
            and decision.status == ADMISSION_QUEUED
        ):
            yield _sse(await _emit({
                "type": "admission",
                "status": ADMISSION_QUEUED,
                "position": decision.queue_position,
            }))
            decision = await admission_controller.wait_for_admit(request_id)
        if decision is not None and decision.status == ADMISSION_REJECTED:
            yield _sse(await _emit({
                "type": "admission",
                "status": ADMISSION_REJECTED,
                "reason": decision.reason,
            }))
            # 任务终态：准入拒绝（没有执行就没有回答，error 字段存拒绝原因）。
            stream_rejected = True
            await _task_finish("rejected", error=str(decision.reason or "ADMISSION_REJECTED"))
            # 统一清理：_states[rid] 拗留 ADMISSION_REJECTED 且 DB 行仍是 ADMISSION_QUEUED →
            # count(ADMISSION_ADMITTED+ADMISSION_QUEUED) 永久含该记录，容量泄漏，直到进程重启
            # recover_on_startup 才清。mark_completed 会 pop 内存状态并把 DB 行
            # 标 completed，释放容量。走 lease.release() 统一出口，避免与外层重复清理。
            await lease.release()
            return
        if decision is not None and decision.status == ADMISSION_ADMITTED:
            yield _sse(await _emit({
                "type": "admission",
                "status": ADMISSION_ADMITTED,
                "position": decision.queue_position,
            }))
        # Phase 2: coordination queue 前置事件
        if coord_decision is not None and coord_decision.decision_type == "queue":
            yield _sse(await _emit({"type": "coordination", "decision": "queue"}))
            await coordinator.wait_for_turn(thread_id, request_id)

        # 所有准入/并发闸门都通过后，才认领 Scheduler 执行槽位；
        # 避免 admission 排队期间已经占着 RUNNING 槽位（审计 1.3/1.5）。
        if scheduler is not None and scheduler_enqueued:
            if await scheduler.try_start(request_id) is None:
                await _task_finish("failed", error="SCHEDULER_SLOTS_EXHAUSTED")
                yield _sse(await _emit(
                    stream_error_frame(
                        "SCHEDULER_SLOTS_EXHAUSTED", "服务繁忙，请稍后重试",
                        get_request_id() or request_id,
                    )
                ))
                yield _sse(await _emit({"type": "done", "thread_id": thread_id, "answer": ""}))
                return
            scheduler_started = True

        # 分布式执行权在执行开始前再确认一次；心跳失效后不得继续调用 LLM。
        await _assert_coordination_fence()

        # 所有准入/并发闸门通过后，缓存未命中才读取并解析附件；
        # 独立进程 + 页数/文本预算 + 硬超时，失败文件逐个跳过。
        if not cached:
            try:
                async with asyncio.timeout(settings.document_parse_total_timeout_seconds):
                    images = await _resolve_images(
                        req.context, tenant, attachment_session, validated_attachments, attachment_issues
                    ) if settings.image_qa_enabled else []
                    parsed_files, parsed_file_attachments = await _resolve_files(
                        req.context, tenant, attachment_session, attachment_issues
                    )
                    files_list = parsed_files
                    validated_attachments.extend(parsed_file_attachments)
            except TimeoutError:
                # 单轮总预算耗尽：已经完成的附件仍可用，未完成的明确记为跳过。
                attachment_issues.append("attachments: ATTACHMENT_TOTAL_TIMEOUT")
            attachment_requested = (
                len(req.context.get("images") or []) if isinstance(req.context, dict) else 0
            ) + (
                len(req.context.get("files") or []) if isinstance(req.context, dict) else 0
            )
            # accepted 指真正进入模型输入的附件；validated_attachments 只是可写历史的子集
            # （data URI 可参与回答但不写历史，不能算跳过）。
            accepted = len(images) + len(files_list)
            rejected = len(attachment_issues)
            skipped = max(0, attachment_requested - accepted - rejected)
            if attachment_requested:
                yield _sse(await _emit({
                    "type": "status",
                    "phase": "attachment",
                    "accepted": accepted,
                    "rejected": rejected,
                    "skipped": skipped,
                    "reasons": attachment_issues[:8],
                }))

        # 观测（S2）：手写 request span 已退役——请求级 span 由 TracingMiddleware
        # 创建/结束（含入站 traceparent 父链 R6），业务属性已在 handler 早段
        # 经 record_request_attributes 写入，覆盖全部旁路路径。

        # 富回答结构化证据池（plan-image-citation-e2e §2.2）：在父 task 绑定，
        # rag/exhibition capability 在子 task 内只 append 同一对象（跨 task 可见）；
        # finally 必复位，避免同 worker 后续请求读到上一轮的池。
        sink, sink_token = bind_sink()
        try:
            final_answer = ""
            round_snapshot: dict | None = None
            # 是否至少有一轮检索命中证据——用于「不缓存空证据答案」（2026-11-19）。
            # 否定答案（"证据为无/无法回答"）一旦入缓存，会在知识库更新后继续挡住真检索。
            had_evidence = False
            # 是否走了 RAG 路由——只有「RAG 但零证据」才是被污染风险的否定答案；
            # direct/闲聊无 evidence 属正常，应照常缓存（不被这条规则误伤）。
            is_rag_route = False
            _stream_failed = False
            if planner is None or planner_runtime is None:
                # 兜底：Planner 未装配（理论不发生，lifespan 保证），走 graph 静态 DAG。
                async for update in graph.astream(
                    {"messages": [("user", req.query)], "question": req.query,
                     "user_id": user_id, "workspace_id": req.workspace_id,
                     "knowledge_id": req.knowledge_id,
                     "tenant_id": tenant,
                     "iterations": 0},
                    config=config,
                    stream_mode="updates",
                ):
                    for node, payload in update.items():
                        event = _node_event(node, payload)
                        if event:
                            if event.type == "route" and event.payload.get("capability") == "rag":
                                is_rag_route = True
                            if event.type == "evidence" and int(event.payload.get("count") or 0) > 0:
                                had_evidence = True
                            yield _sse(await _emit(event))
                        if node == "synthesize" and payload.get("answer"):
                            final_answer = payload["answer"]
            else:
                # Phase 3: 统一出口——编排权移交 Planner（plan 决策 + execute 编排），
                # 事件流经 StreamEvent 直通 SSE（与 graph 路径事件同构）。
                # WS-2：从 thread 持久化读上一轮结构化快照，注入 PlannerContext；
                # 本轮 status 事件携带的 snapshot 随 append_thread 落 checkpoint。
                # Context Governance：在构建 PlannerContext 前，用 Governor
                # 召回 + 治理 Memory（Authorize → Validate → QualityScore），
                # 把治理后的记忆注入 PlannerContext.governed_memories。
                governor = getattr(request.app.state, "context_governor", None)
                governed_memories: list[str] = []
                last_snapshot = await _thread_persist.read_thread_snapshot(checkpointer, thread_id)
                if governor is not None:
                    try:
                        governed_memories, _gov_report = await governor.govern_memories(
                            query=req.query,
                            state=last_snapshot,
                            tenant_id=tenant,
                            user_id=memory_user_id,
                        )
                    except Exception:
                        logger.warning("context governance failed, degrading", exc_info=True)
                ctx = PlannerContext(
                    question=req.query,
                    workspace_id=req.workspace_id,
                    knowledge_id=req.knowledge_id,
                    user_id=user_id,
                    tenant_id=tenant,
                    # P2-5：早段改写已读过历史时复用（同一快照），只读一次；默认关时早段未读则在此读
                    messages=(_early_messages if _early_messages is not None
                              else (await _thread_persist.read_thread_messages(checkpointer, thread_id) if checkpointer else [])),
                    llm=planner_runtime.llm,
                    last_snapshot=last_snapshot,
                    governed_memories=governed_memories,
                    images=images,
                    files=files_list,
                    intent=intent_str,
                    rewritten_query=rewritten_query,
                )
                # 会话传图（plan-image-qa-fullstack）：带图请求强制走 deterministic
                #（graph 两路径不支持多模态合成），无图保持原 planner 选择（零回归）。
                active_planner = planner
                if images and settings.image_qa_force_deterministic:
                    from agent_server.planners.deterministic import DeterministicPlanner

                    active_planner = DeterministicPlanner()
                plan = await active_planner.plan(ctx)
                # P0-1（方案 B）：Scheduler 认领已在进入流式前由 try_start 完成（见 handler 末尾），
                # 认领即置 RUNNING；不再调 dispatch_next()（旧写法无参会错标队首他人任务）。
                # V3 Phase 2: ExecutionStatus → RUNNING
                if status_store is not None:
                    from agent_runtime.execution_status import ExecutionStatus, ExecutionStatusRecord

                    try:
                        await status_store.save(ExecutionStatusRecord(
                            execution_id=request_id,
                            status=ExecutionStatus.RUNNING,
                        ))
                    except Exception:
                        logger.warning("status save RUNNING failed", exc_info=True)
                async for event in active_planner.execute(plan, planner_runtime):
                    sse = _stream_event(event)
                    if event.type == "route" and event.payload.get("capability") == "rag":
                        is_rag_route = True
                    if event.type == "evidence" and int(event.payload.get("count") or 0) > 0:
                        had_evidence = True
                    if sse:
                        yield _sse(await _emit(sse))
                    if event.type == "answer":
                        final_answer = event.payload.get("text", "")
                    elif event.type == "status":
                        if event.payload.get("snapshot"):
                            round_snapshot = event.payload["snapshot"]
                        # A2.1：status 在 _compose 之后 yield，其 tokens_used 为主执行最终值
                        request_usage["main"] = int(event.payload.get("tokens_used") or 0)
                    elif event.type == "suspended" and status_store is not None:
                        # V3-3: 执行挂起 → ExecutionStatus。等人工审批必须写 WAITING_HUMAN：
                        # HumanTaskResolver.resolve_and_resume 的条件是
                        # `current.status is WAITING_HUMAN`，写成 WAITING_EXTERNAL 会让
                        # 审批通过后的 resume 永不命中（该分支此前正是因此而是死代码）。
                        from agent_runtime.execution_status import ExecutionStatusRecord

                        suspend_status = _suspend_status(event.payload.get("kind"))
                        try:
                            await status_store.save(ExecutionStatusRecord(
                                execution_id=request_id,
                                status=suspend_status,
                            ))
                        except Exception:
                            logger.warning("status save %s failed", suspend_status.value, exc_info=True)
            # 富回答（plan-image-citation-e2e §2.3）：从请求证据池构造 RichAnswer，
            # 转换只在 adapter 一处；有富信息才发一个 "rich" 事件（router 直发，
            # 与 cache_hit/done 同族，不进 StreamEventType，避免大 payload 走 SSE 契约）。
            rich = to_rich_answer(final_answer, sink)
            if rich is not None:
                yield _sse(await _emit({"type": "rich", "rich": rich.model_dump(mode="json")}))
            # 写侧同样不许把"嵌入器可用"当写入前提：q_embedding=None 时后端会自行派生，
            # 派生不成也只是退成"写 L1、不写 L2"。留在条件里会让嵌入器故障期间
            # 一个键都不写，恢复后缓存永远是冷的。
            # 不缓存空证据答案（2026-11-19）：否定答案（"证据为无/无法回答"）一旦入缓存，
            # 知识库后来补了文档也永远命中旧否定答案——正是用户"上传了却问不到"的成因之一。
            # 判据用结构信号 had_evidence（evidence 事件 count>0），不靠 LLM 文本措辞。
            kb_scope = {"kb": req.knowledge_id} if req.knowledge_id else None
            if img_sig:
                kb_scope = {**(kb_scope or {}), "imgs": img_sig}
            if fls_sig:
                kb_scope = {**(kb_scope or {}), "fls": fls_sig}
            should_cache = should_cache_answer(
                final_answer, cache_backend.enabled, is_rag_route, had_evidence,
            )
            if should_cache:
                await _assert_coordination_fence()
                try:
                    await cache_backend.set(
                        tenant_id=tenant,
                        intent=intent_str,
                        rewritten_query=_cache_query,
                        value={"answer": final_answer},
                        embedding=q_embedding,
                        kb_versions=kb_scope,
                    )
                except Exception:
                    logger.warning("semantic cache write failed; continue", exc_info=True)
            # Phase 3: 对话历史写回——Planner 协议中立（不持线程语义），由 app 层承担。
            # 与 graph 路径的 checkpoint 持久化行为等价，/history 与 revert 不回退。
            if final_answer and checkpointer is not None:
                # 统一出口内含 fence + SESSION_WRITE 治理硬闸（评测态继续 fail-closed）。
                await _persist_completed_turn(
                    final_answer, snapshot=round_snapshot,
                    attachments=validated_attachments,
                )
            # 首轮标题生成：首轮问答落库后按内容生成短标题（best-effort，不阻断 done）。
            # 仅对服务端签发且归属匹配的会话生效（session_thread 非空）；
            # 仅当会话 title_source='default' 时写，且写带 CAS，绝不覆盖用户手改。
            if final_answer and session_thread is not None:
                guard_effect(SESSION_WRITE)
                await _sessions.maybe_auto_title(
                    pool, req.session_id,
                    org_id=tenant, user_id=asserted_user_id() or "",
                    question=req.query, answer=final_answer,
                    llm=getattr(planner_runtime, "llm", None) if planner_runtime is not None else None,
                )
            # 任务终态：正常完成（答案预览截 200 字落 task_runs，供任务列表回显）。
            await _task_finish("completed", answer_preview=final_answer)
            stream_completed = True
            yield _sse(await _emit({"type": "done", "thread_id": thread_id, "answer": final_answer,
                           "tokens_used": request_usage["pre"] + request_usage["main"]}))
        except Exception as exc:
            logger.exception("query stream failed: thread_id=%s", thread_id)
            _stream_failed = True
            # 流已开、状态码已发，无法交由 install_error_handlers 兜底，
            # 故在帧层面脱敏：异常全貌已在上一行落服务端日志。
            _masked = mask_exception_for_client(exc)
            yield _sse(await _emit(
                stream_error_frame(
                    "INTERNAL_ERROR",
                    _masked,
                    get_request_id() or request_id,
                )
            ))
            # 任务终态：失败（error 字段存**脱敏后**文本——observability API 会把它
            # 回显给 admin，未脱敏异常原文只能进服务端日志）。
            await _task_finish("failed", error=_masked)
            yield _sse(await _emit({"type": "done", "thread_id": thread_id, "answer": "",
                           "tokens_used": request_usage["pre"] + request_usage["main"]}))
        finally:
            # 任务级兜底与证据池复位；资源/scheduler/status 的终态由外层
            # _lifecycle_stream 统一收敛，早退分支不会再绕过清理。
            if not _task_finished:
                await _task_finish("failed", error="流异常终止（客户端中断或未到达终态）")
            reset_sink(sink_token)

    # 成本记账属于请求级副作用，与 scheduler/status 终态无关，保留在流结束副作用层。
    async def _record_usage():
        if cost_governance is None:
            return
        from agent_runtime.cost_governance import BudgetDimension

        try:
            await cost_governance.record(tenant, BudgetDimension.REQUESTS, 1)
            tokens_used = request_usage["pre"] + request_usage["main"]
            if tokens_used > 0:
                await cost_governance.record(tenant, BudgetDimension.TOKENS, tokens_used)
        except Exception:
            logger.warning("cost governance record failed", exc_info=True)

    async def _stream_with_usage():
        try:
            async for chunk in _stream():
                yield chunk
        finally:
            await _record_usage()

    return StreamingResponse(
        _resource_stream(_task_stream(_stream_with_usage())),
        media_type="text/event-stream",
        headers={"X-Trace-Id": request_id},
    )


# 以下常量仅为未注入 Settings 的测试默认；生产值来自 config.py 的 *_budgets 配置。
_FILE_MAX_PER_FILE_CHARS = 30_000
_FILE_TOTAL_MAX_CHARS = 60_000
_FILE_MAX_FILES = 4


async def _resolve_files(
    context: dict,
    tenant: str,
    session_id: str = "",
    issues: list[str] | None = None,
) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    """从 QueryRequest.context.files 取文档 ref，返回 (可用文本, 已验证附件元数据)。

    - ref 前缀 `chat-files/`；opaque ref 必须属于 `tenant/session_id`；
    - `session_id` 为空时不接受任何会话附件（防跨会话引用）；
    - 解析在独立进程、硬超时、页数/文本预算内执行；
    - 解析失败的单个文件静默跳过，不阻塞整轮；
    - 历史附件只使用这里返回的 validated 列表，不再从原始请求自行拼装。
    """
    raw = context.get("files") if isinstance(context, dict) else None
    if not isinstance(raw, list):
        return [], []
    settings = get_settings()
    max_files = getattr(settings, "document_parse_max_files", _FILE_MAX_FILES)
    per_file = getattr(settings, "document_parse_max_chars_per_file", _FILE_MAX_PER_FILE_CHARS)
    total_limit = getattr(settings, "document_parse_total_chars", _FILE_TOTAL_MAX_CHARS)
    out: list[dict[str, str]] = []
    validated: list[dict[str, str]] = []
    total_chars = 0
    for item in raw[:max_files]:
        ref = ""
        name = ""
        if isinstance(item, str):
            ref = item
        elif isinstance(item, dict):
            ref = str(item.get("ref") or item.get("file_ref") or "")
            name = str(item.get("name") or "")
        if not ref.startswith("chat-files/") or session_id == "":
            continue
        if not ref.startswith(f"chat-files/{tenant}/{session_id}/"):
            continue
        try:
            got = await _chat_files.get_file(ref, tenant, session_id=session_id)
        except Exception:
            logger.warning("chat file fetch failed: ref=%s", ref, exc_info=True)
            continue
        if got is None:
            continue
        content, content_type, db_name = got
        # 请求体只提供 ref；解析器选择必须来自服务端存储的可信文件名。
        name = db_name or ref.rsplit("/", 1)[-1]
        try:
            text = await parse_document_isolated(
                name, content, max_chars=per_file,
                timeout=getattr(settings, "document_parse_timeout_seconds", 10.0),
                pdf_max_pages=getattr(settings, "document_pdf_max_pages", 200),
                cpu_limit_seconds=getattr(settings, "document_parse_cpu_limit_seconds", 5),
                memory_limit_mb=getattr(settings, "document_parse_memory_limit_mb", 768),
                file_size_limit_mb=getattr(settings, "document_parse_file_size_limit_mb", 1),
                concurrency=getattr(settings, "document_parse_concurrency", 2),
            )
        except DocumentParseError as exc:
            if issues is not None:
                issues.append(f"{name}: {exc.code}")
            logger.warning("chat file extract failed: ref=%s name=%s", ref, name, exc_info=True)
            continue
        except Exception:  # noqa: BLE001 — 非预期异常只给固定码，原文进日志
            if issues is not None:
                issues.append(f"{name}: PARSE_FAILED")
            logger.warning("chat file extract failed: ref=%s name=%s", ref, name, exc_info=True)
            continue
        text = (text or "").strip()
        if not text:
            if issues is not None:
                issues.append(f"{name}: EMPTY_TEXT")
            logger.warning("chat file extracted empty: ref=%s name=%s", ref, name)
            continue
        if settings.guard_enabled:
            from agent_core.guardrails.input_guard import guard_input
            _g = guard_input(text)
            text = _g["redacted_text"]
            if _g["blocked"]:
                text = "[已拦截：文件内容包含疑似注入指令]"
        remaining = total_limit - total_chars
        if remaining <= 0:
            if issues is not None:
                issues.append(f"{name}: TOTAL_BUDGET_EXCEEDED")
            break
        budgeted = text[:min(per_file, remaining)]
        out.append({"name": name, "text": budgeted})
        total_chars += len(budgeted)
        validated.append({"kind": "file", "ref": ref, "name": name, "mime": content_type})
    return out, validated


async def _validated_attachment_metadata(
    context: dict, tenant: str, session_id: str
) -> list[dict[str, str]]:
    """缓存命中路径专用：best-effort 取附件展示元数据。

    缓存答案不依赖附件历史展示：任一 DB 查询失败只记日志并降级为空列表，
    绝不把缓存命中流变成失败流。
    """
    if not session_id or not isinstance(context, dict):
        return []
    out: list[dict[str, str]] = []
    for item in (context.get("images") or [])[:4]:
        if not isinstance(item, str) or not item.startswith(f"chat-images/{tenant}/{session_id}/"):
            continue
        try:
            got = await _chat_images.get_image_metadata(item, tenant, session_id=session_id)
        except Exception:
            logger.warning("cached image metadata lookup failed", exc_info=True)
            return []
        if got is None:
            continue
        mime, name = got
        out.append({"kind": "image", "ref": item, "name": name or item.rsplit("/", 1)[-1], "mime": mime})
    for item in (context.get("files") or [])[:_FILE_MAX_FILES]:
        ref = item if isinstance(item, str) else (
            str(item.get("ref") or item.get("file_ref") or "") if isinstance(item, dict) else ""
        )
        if not ref.startswith(f"chat-files/{tenant}/{session_id}/"):
            continue
        try:
            got = await _chat_files.get_file_metadata(ref, tenant, session_id=session_id)
        except Exception:
            logger.warning("cached file metadata lookup failed", exc_info=True)
            return []
        if got is None:
            continue
        mime, name = got
        out.append({"kind": "file", "ref": ref, "name": name or ref.rsplit("/", 1)[-1], "mime": mime})
    return out


async def _resolve_images(
    context: dict,
    tenant: str,
    session_id: str = "",
    validated: list[dict[str, str]] | None = None,
    issues: list[str] | None = None,
) -> list[str]:
    """从 QueryRequest.context.images 取图片 ref，按租户+会话取字节转 data URI。

    - 最多 4 张，防 prompt 膨胀；
    - chat-images ref 必须属于 `tenant/session_id`；`session_id` 为空时不接受会话图片；
    - 只接受受控 data URI 与服务端签发 ref；外部 HTTP(S) URL 一律拒绝（SSRF 防线）；
    - 任一失败静默跳过该张（不拖垮问答），全部失败返回空 = 纯文本路径。
    """
    raw = context.get("images") if isinstance(context, dict) else None
    if not isinstance(raw, list):
        return []
    out: list[str] = []
    for item in raw[:4]:
        if not isinstance(item, str) or not item:
            continue
        if _is_allowed_image_data_uri(item):
            try:
                settings = get_settings()
                await validate_image_data_uri_async(
                    item,
                    max_chars=getattr(settings, "image_data_uri_max_chars", 8 * 1024 * 1024),
                    max_pixels=getattr(settings, "image_max_pixels", 20_000_000),
                    max_dimension=getattr(settings, "image_max_dimension", 8192),
                    max_frames=getattr(settings, "image_max_frames", 200),
                    concurrency=getattr(settings, "image_decode_concurrency", 2),
                )
            except AppError as exc:
                if issues is not None:
                    issues.append(f"inline-image: {exc.code}")
                logger.warning("inline image data URI rejected: code=%s", exc.code)
                continue
            out.append(item)
            continue
        if item.startswith("http://") or item.startswith("https://"):
            # 不把 URL 交给 VL 服务代抓：其网络位置和 DNS 视图不受本服务控制。
            # 需要外部图片时先上传到 /chat/upload-image，由服务端生成 chat-images ref。
            if issues is not None:
                issues.append("external-image: EXTERNAL_URL_REJECTED")
            logger.warning("external image URL rejected by SSRF policy")
            continue
        if session_id == "" or not item.startswith(f"chat-images/{tenant}/{session_id}/"):
            continue
        try:
            fetched = await _chat_images.get_image(item, tenant, session_id=session_id)
        except Exception:
            logger.warning("chat image resolve failed: ref=%s", item, exc_info=True)
            continue
        if fetched is None:
            continue
        content, content_type = fetched
        b64 = base64.b64encode(content).decode("ascii")
        out.append(f"data:{content_type};base64,{b64}")
        if validated is not None:
            validated.append({
                "kind": "image",
                "ref": item,
                "name": item.rsplit("/", 1)[-1],
                "mime": content_type,
            })
    return out


def _ref_signature(items: list[str]) -> str:
    """轻量引用签名：不读取 DB、不解压文件，只用于准入前缓存键。"""
    if not items:
        return ""
    joined = "|".join(sorted(items))
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()[:16]


def _is_allowed_image_data_uri(value: str, max_chars: int | None = None) -> bool:
    """准入前只做轻量形状判断；真正 Base64 与图片解码在 _resolve_images 内做。"""
    if max_chars is None:
        max_chars = getattr(get_settings(), "image_data_uri_max_chars", 8 * 1024 * 1024)
    return is_image_data_uri_shape(value, max_chars=max_chars)


def _image_ref_signature(context: dict, tenant: str, session_id: str) -> str:
    """图片 ref 轻量签名；只接受同一 tenant/session 的 chat-images ref 与受控 data URI。"""
    raw = context.get("images") if isinstance(context, dict) else None
    if not isinstance(raw, list):
        return ""
    items: list[str] = []
    for item in raw[:4]:
        if not isinstance(item, str) or not item:
            continue
        if _is_allowed_image_data_uri(item):
            items.append(hashlib.sha256(item.encode("utf-8")).hexdigest())
            continue
        if session_id and item.startswith(f"chat-images/{tenant}/{session_id}/"):
            items.append(item)
    return _ref_signature(items)


def _file_ref_signature(context: dict, tenant: str, session_id: str) -> str:
    """文档 ref 轻量签名；只接受同一 tenant/session 的 chat-files ref。"""
    raw = context.get("files") if isinstance(context, dict) else None
    if not isinstance(raw, list):
        return ""
    items: list[str] = []
    for item in raw[:_FILE_MAX_FILES]:
        ref = item if isinstance(item, str) else (
            str(item.get("ref") or item.get("file_ref") or "")
            if isinstance(item, dict) else ""
        )
        if session_id and ref.startswith(f"chat-files/{tenant}/{session_id}/"):
            items.append(ref)
    return _ref_signature(items)


def _file_signature(files: list[dict[str, str]]) -> str:
    """已解析附件指纹（name + 内容），纳入缓存键，避免同文不同文件串味。"""
    if not files:
        return ""
    joined = "|".join(sorted(f"{f.get('name', '')}:{f.get('text', '')}" for f in files))
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()[:16]


def _image_signature(images: list[str]) -> str:
    """图片集合签名，纳入缓存键（同文不同图不串味）。"""
    if not images:
        return ""
    joined = "|".join(sorted(images))
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()[:16]


def should_cache_answer(
    final_answer: str, cache_enabled: bool, is_rag_route: bool, had_evidence: bool,
) -> bool:
    """语义缓存准入（2026-11-19）：非空答案 + 缓存可用 + 非「RAG 但零证据」。

    「RAG 但零证据」的否定答案（"证据为无/无法回答"）一旦入缓存，知识库后来补了文档
    也永远命中旧否定答案——正是用户"上传了却问不到"的成因。direct/闲聊无 evidence
    属正常，照常缓存。判据用结构信号（route/evidence），不靠 LLM 文本措辞。
    """
    if not final_answer or not cache_enabled:
        return False
    return not (is_rag_route and not had_evidence)


def _record_response_usage(resp: object, sink: dict[str, int]) -> None:
    """A2.1：从 LLM 响应读取 usage，累加请求级早段 token；无 usage/异常静默为 0。

    计量是增强不是正确性依赖：任何解析失败都不影响主链路。口径：total_tokens 优先，
    否则 input_tokens + output_tokens（兼容 prompt_tokens/completion_tokens）。
    """
    try:
        um = getattr(resp, "usage_metadata", None)
        rm = getattr(resp, "response_metadata", None)
        if not um and isinstance(rm, dict):
            um = rm.get("usage") or rm.get("token_usage")
        if not um:
            return
        if isinstance(um, dict):
            total = int(um.get("total_tokens") or 0)
            if not total:
                total = int(um.get("input_tokens") or um.get("prompt_tokens") or 0)
                total += int(um.get("output_tokens") or um.get("completion_tokens") or 0)
        else:
            total = int(getattr(um, "total_tokens", 0) or 0)
            if not total:
                total = int(getattr(um, "input_tokens", 0) or 0)
                total += int(getattr(um, "output_tokens", 0) or 0)
        sink["pre"] += total
    except Exception:  # noqa: BLE001 - 计量失败不阻断请求
        logger.debug("A2.1 response usage parse failed", exc_info=True)


class _UsageRecordingModel:
    """请求级模型代理：只拦截 ainvoke/invoke 记录 usage，其余属性透传真模型。"""

    def __init__(self, model: object, sink: dict[str, int]) -> None:
        self._model = model
        self._sink = sink

    async def ainvoke(self, *args: object, **kwargs: object) -> object:
        resp = await self._model.ainvoke(*args, **kwargs)
        _record_response_usage(resp, self._sink)
        return resp

    def invoke(self, *args: object, **kwargs: object) -> object:
        resp = self._model.invoke(*args, **kwargs)
        _record_response_usage(resp, self._sink)
        return resp

    def __getattr__(self, name: str) -> object:
        return getattr(self._model, name)


async def _resolve_images(context: dict, tenant: str) -> list[str]:
    """从 QueryRequest.context.images 取图片 ref，按租户取字节转 data URI（plan-image-qa-fullstack）。

    - 最多 4 张，防 prompt 膨胀；
    - 每条 ref 由 chat_images.get_image 做租户校验（不匹配返回 None）；
    - 外部 http(s) URL 也接受（已是 data URI 或可访问 URL 直接透传，前端二次校验过）；
    - 任一失败静默跳过该张（不拖垮问答），全部失败返回空 = 纯文本路径。
    """
    raw = context.get("images") if isinstance(context, dict) else None
    if not isinstance(raw, list):
        return []
    out: list[str] = []
    for item in raw[:4]:
        if not isinstance(item, str) or not item:
            continue
        if item.startswith("data:image/"):
            out.append(item)
            continue
        if item.startswith("http://") or item.startswith("https://"):
            # 外部可访问 URL 直接透传（VL 服务可拉取时）；集群内 ref 走下面 PG 读取。
            if item.startswith("http://minio:") or item.startswith("http://minio/"):
                continue  # 集群内地址 VL 服务访问不到，拒
            out.append(item)
            continue
        try:
            fetched = await _chat_images.get_image(item, tenant)
        except Exception:
            logger.warning("chat image resolve failed: ref=%s", item, exc_info=True)
            continue
        if fetched is None:
            continue
        content, content_type = fetched
        b64 = base64.b64encode(content).decode("ascii")
        out.append(f"data:{content_type};base64,{b64}")
    return out


def _image_signature(images: list[str]) -> str:
    """图片集合签名，纳入缓存键（同文不同图不串味）。"""
    if not images:
        return ""
    joined = "|".join(sorted(images))
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()[:16]


def should_cache_answer(
    final_answer: str, cache_enabled: bool, is_rag_route: bool, had_evidence: bool,
) -> bool:
    """语义缓存准入（2026-11-19）：非空答案 + 缓存可用 + 非「RAG 但零证据」。

    「RAG 但零证据」的否定答案（"证据为无/无法回答"）一旦入缓存，知识库后来补了文档
    也永远命中旧否定答案——正是用户"上传了却问不到"的成因。direct/闲聊无 evidence
    属正常，照常缓存。判据用结构信号（route/evidence），不靠 LLM 文本措辞。
    """
    if not final_answer or not cache_enabled:
        return False
    return not (is_rag_route and not had_evidence)


def _record_response_usage(resp: object, sink: dict[str, int]) -> None:
    """A2.1：从 LLM 响应读取 usage，累加请求级早段 token；无 usage/异常静默为 0。

    计量是增强不是正确性依赖：任何解析失败都不影响主链路。口径：total_tokens 优先，
    否则 input_tokens + output_tokens（兼容 prompt_tokens/completion_tokens）。
    """
    try:
        um = getattr(resp, "usage_metadata", None)
        rm = getattr(resp, "response_metadata", None)
        if not um and isinstance(rm, dict):
            um = rm.get("usage") or rm.get("token_usage")
        if not um:
            return
        if isinstance(um, dict):
            total = int(um.get("total_tokens") or 0)
            if not total:
                total = int(um.get("input_tokens") or um.get("prompt_tokens") or 0)
                total += int(um.get("output_tokens") or um.get("completion_tokens") or 0)
        else:
            total = int(getattr(um, "total_tokens", 0) or 0)
            if not total:
                total = int(getattr(um, "input_tokens", 0) or 0)
                total += int(getattr(um, "output_tokens", 0) or 0)
        sink["pre"] += total
    except Exception:  # noqa: BLE001 - 计量失败不阻断请求
        logger.debug("A2.1 response usage parse failed", exc_info=True)


class _UsageRecordingModel:
    """请求级模型代理：只拦截 ainvoke/invoke 记录 usage，其余属性透传真模型。"""

    def __init__(self, model: object, sink: dict[str, int]) -> None:
        self._model = model
        self._sink = sink

    async def ainvoke(self, *args: object, **kwargs: object) -> object:
        resp = await self._model.ainvoke(*args, **kwargs)
        _record_response_usage(resp, self._sink)
        return resp

    def invoke(self, *args: object, **kwargs: object) -> object:
        resp = self._model.invoke(*args, **kwargs)
        _record_response_usage(resp, self._sink)
        return resp

    def __getattr__(self, name: str) -> object:
        return getattr(self._model, name)


def _sse(payload: dict) -> str:
    """打包 SSE 帧：将 payload.type 提升为 event name，与 knowledge-service 对齐。"""
    event_name = payload.get("type", "")
    return sse_pack(event_name, payload)


def _suspend_status(kind):
    """挂起事件 → ExecutionStatus：HUMAN 类走 WAITING_HUMAN，其余走 WAITING_EXTERNAL。

    判据是 execution_graph 从 ExecutionSuspended 带出的 awaitable kind（str）。
    HumanTaskResolver.resolve_and_resume 仅在 status is WAITING_HUMAN 时恢复执行，
    故人工审批挂起必须写 WAITING_HUMAN，否则审批通过后的 resume 分支永不命中。
    """
    from agent_runtime.awaitable_task import AwaitableKind
    from agent_runtime.execution_status import ExecutionStatus

    return (
        ExecutionStatus.WAITING_HUMAN
        if str(kind).lower() == AwaitableKind.HUMAN.value
        else ExecutionStatus.WAITING_EXTERNAL
    )


def _node_event(node: str, payload: dict) -> dict | None:
    if node == "route":
        return {
            "type": "route",
            "capability": payload.get("route"),
            "reason": payload.get("route_reason"),
        }
    if node in ("search", "rag", "sql", "mcp", "code_execution"):
        evidence = payload.get("evidence", [])
        return {"type": "evidence", "node": node, "count": len(evidence),
                "preview": evidence[0][:200] if evidence else ""}
    if node == "synthesize" and payload.get("answer"):
        return {"type": "answer", "text": payload["answer"]}
    return None


def _stream_event(event) -> dict | None:
    """StreamEvent（Planner 协议）→ SSE 事件（与 graph 路径事件同构，客户端无感）。

    委托 ``serialize_stream_event``（agent_runtime 共享映射），app 与联邦双轨出口同源，
    避免 schema 漂移（Plan-F WS 出口统一）。
    """
    from agent_runtime.planner.protocol import serialize_stream_event

    return serialize_stream_event(event)
