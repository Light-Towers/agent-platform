"""健康检查路由。"""

import logging

from agent_core.guardrails.errors import mask_exception_for_client
from agent_core.tracing import get_tracing_status
from agent_runtime.db import ping
from agent_runtime.identity import resolve_startup_tenant_mode
from fastapi import APIRouter, Request
from shared_schemas import CacheStatsReport

from agent_server.config import get_settings
from agent_server.schemas import HealthResponse

router = APIRouter()

logger = logging.getLogger(__name__)


@router.get("/health", response_model=HealthResponse)
async def health(request: Request) -> HealthResponse:
    from shared_schemas import HealthStatus

    settings = get_settings()
    db_ok = await ping() if settings.db_enabled else False
    status = HealthStatus.HEALTHY if (db_ok or not settings.db_enabled) else HealthStatus.DEGRADED
    state = request.app.state
    # R11 同源做法：报运行态真值，不报配置意愿值。scheduler/control_plane/cost_governance
    # 只在对应开关下才被 lifespan 装配（main.py），以「装配与否」为准而非 settings 复述。
    planner_runtime = getattr(state, "planner_runtime", None)
    # 语义检索类型名由 lifespan 启动期预热后存进 state；此处只读已存值。
    # **不得在这里调 resolve_provider()/get_embedder()**：LocalEmbedder.__init__ 是同步
    # SentenceTransformer(model)，而集群 readiness/liveness 探针 timeoutSeconds 为 1、
    # liveness 连错 3 次即杀容器 —— 在探针路径加载模型等于自己再造一次
    # 「探针连错三次 → 被 SIGKILL」。预热失败时这里降级为 unknown，仍是一条真值。
    embedding_backend = getattr(state, "embedding_backend", None) or "unknown"
    # 语义缓存健康态：探针路径只做一次有界 ping（connect/command 超时 50/100ms），
    # 不解析 URL、不加载 embedder（与上面同一条红线）。get_cache 返回 lifespan 已装配
    # 的单例；若后端为 disabled，health() 直接返回 ready=true 的配置意图态。
    from agent_runtime.cache import get_cache

    cache_backend_obj = get_cache("agent_server")
    cache_health = await cache_backend_obj.health()
    return HealthResponse(
        status=status,
        version="0.1.0",
        git_rev=settings.git_rev,
        storage="postgres" if settings.db_enabled else "memory",
        llm=settings.llm_enabled,
        search=bool(settings.search_api_key),
        # 问数面：本服务已无业务库连接（ADR-0011 选项 A），原来那盏
        # `sql_backend=detect_dialect(settings.sql_dsn)` 拿**平台库**方言充当问数读数（假灯），
        # 2026-10-28 批次 5 退役。本位只回答“nl2sql capability 是否已注册”（与 search/llm 同类的意愿位，
        # 与它们一样**不回显 URL**：/health 是免鉴权探针路径）。问数运行态真值在 nl2sql-service 自己的 /ready。
        nl2sql=bool(settings.nl2sql_service_url),
        coordination=settings.coordination_enabled,
        admission=settings.admission_effective_enabled,
        revert=settings.revert_enabled,
        otel=settings.otel_effective_enabled,
        # R11：报 kernel 状态机真值（ACTIVE/DEGRADED/DISABLED/UNINITIALIZED），
        # 不读 settings 意愿值；DEGRADED 真因进启动日志（get_tracing_status.reason）。
        otel_status=get_tracing_status()["status"],
        mcp=settings.mcp_enabled,
        scheduler=getattr(state, "scheduler", None) is not None,
        control_plane=getattr(state, "control_plane", None) is not None,
        cost_governance=getattr(state, "cost_governance", None) is not None,
        forensic=getattr(planner_runtime, "trajectory_store", None) is not None,
        embedding_backend=embedding_backend,
        embedding_real=bool(getattr(state, "embedding_real", False)),
        planner=settings.planner,
        guard_enabled=settings.guard_enabled,
        # Langfuse：与 embedding_backend/embedding_real 同一套"启动期算一次、这里只读已存值"。
        # enabled=意愿（三键非空），ready=运行态（回调真挂上了）；两者的差值就是故障信号。
        langfuse_enabled=bool(getattr(state, "langfuse_enabled", False)),
        langfuse_ready=bool(getattr(state, "langfuse_ready", False)),
        # UI 链接只在观测真接上时发布："配了但没接上"时既不该给一个点不开的死链，
        # 也不该把配置里的 host 原文回显到 /health（LANGFUSE_HOST 属凭据面）。
        # 部署清单 §4.3 的 ready=true 现场下本字段照常可见。
        langfuse_ui_url=settings.langfuse_host if getattr(state, "langfuse_ready", False) else None,
        cache_backend=cache_health.backend,
        cache_ready=cache_health.ready,
        cache_degraded_reason=cache_health.degraded_reason,
        # 命中率出口（ADR-0013 Stage 4 判据的下半段）：此前 get_stats() 在本 app 零消费方，
        # 纯 miss 负载下命中率没有任何可读面。固定形状由契约模型补默认值，两个后端同形。
        cache_stats=CacheStatsReport.from_counts(cache_backend_obj.get_stats()),
        auth_enabled=bool(settings.api_key),
        # 与 lifespan 的 require_identity_startup_guard 同一个函数，不另建一套判定。
        identity_mode=resolve_startup_tenant_mode()[0],
    )


@router.get("/health/nl2sql", summary="问数数据面真值（代理 nl2sql-service）")
async def health_nl2sql() -> dict:
    """问数真值：从 nl2sql-service 的 /health + /ready 聚合（2026-11-20）。

    平台 /health 是免鉴权探针（timeoutSeconds=1），不能在里面同步拉外部服务
    （连错 3 次 → SIGKILL，见 health() 内注释）⇒ 独立端点供健康页主动读取。
    取代已退役的 sql_backend 假灯（ADR-0011）——它恒 null，不代表问数故障。
    失败降级为 ok=false + error，不静默 null。
    """
    import httpx

    settings = get_settings()
    base = (settings.nl2sql_service_url or "").rstrip("/")
    if not base:
        return {"ok": False, "error": "NL2SQL_SERVICE_URL 未配置", "sql_backend": None, "pools": {}}
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            h = (await client.get(f"{base}/health")).json()
            r = (await client.get(f"{base}/ready")).json()
        pools = r.get("pools") or {}
        ok = (
            h.get("status") == "healthy"
            and r.get("status") == "healthy"
            and bool(pools)
            and all(str(v) == "ok" for v in pools.values())
        )
        return {"ok": ok, "sql_backend": h.get("sql_backend"), "pools": pools}
    except Exception as exc:  # noqa: BLE001 — 探针路径降级，不吞主流程
        return {
            "ok": False,
            "error": mask_exception_for_client(exc, logger=logger, context="health_nl2sql", message="nl2sql health probe failed"),
            "sql_backend": None,
            "pools": {},
        }
