"""依赖注入：lifespan 初始化 Postgres/pgvector 客户端 + DataAgentContext 单例。

连接池一律走 `agent_runtime.pool_factory.create_pool`（2026-10-18 上移的共享件，
方案 §5.12.2）：显式 min/max/timeout/statement_timeout，不再用 psycopg_pool 默认值
（`max_size=None` ⇒ 无限新建后端，天花板交给 PG `max_connections`）。
业务数仓池额外开启连接级只读。
池实例登记在 `app.state.pools`（name → pool），供 `GET /api/pools` 出可观测快照，
关闭时按同一份登记逐个 close。
"""

import asyncio
from contextlib import asynccontextmanager

from agent_core.logging import get_logger
from fastapi import FastAPI

from nl2sql_service.agent.context import DataAgentContext
from nl2sql_service.agent.graph import build_graph
from nl2sql_service.agent.llm import build_llm
from nl2sql_service.conf.settings import get_settings
from nl2sql_service.services.query_service import QueryService

logger = get_logger(__name__)


async def _pool_heal_loop(registry: dict, interval_s: float, stats: dict) -> None:
    """后台池自愈任务（2026-11-30 502 长期防复发）：定期探活两池，坏状态自动 check/resize。

    自愈逻辑本体收敛在 agent_runtime.pool_factory.heal_pool（P3 单一实现），
    本函数负责"定时驱动 + 错误计数快照 + 动作日志/指标"。异常已在 heal_pool 内兜底。
    quality-followups A2.2：传 errors_before 覆盖"连接失效但仍计数"，动作写 stats 供 /api/pools 读。
    """
    import time

    from agent_runtime.pool_factory import heal_pool, pool_stats

    errors_snapshot: dict[str, int] = {}
    while True:
        await asyncio.sleep(interval_s)
        for name, pool in registry.items():
            result = await heal_pool(
                pool,
                min_size=getattr(pool, "min_size", 1),
                max_size=getattr(pool, "max_size", 20),
                errors_before=errors_snapshot.get(name),
            )
            # 更新错误计数快照（下次比较用）
            try:
                errors_snapshot[name] = pool_stats(pool).get("requests_errors", 0)
            except Exception as exc:  # noqa: BLE001 - 快照更新失败不影响自愈主流程
                logger.debug("池自愈错误快照更新失败 name=%s: %s", name, exc)
            if result.get("action") != "none":
                logger.warning("池自愈动作 name=%s result=%s", name, result)
                stats[name] = {
                    "count": stats.get(name, {}).get("count", 0) + 1,
                    "last_action": result.get("action"),
                    "last_ts": time.time(),
                }


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    llm = build_llm()
    graph = build_graph()
    ctx = DataAgentContext()
    registry: dict = {}

    if settings.meta_db_enabled:
        from agent_runtime.pool_factory import create_pool

        from nl2sql_service.clients.embedding_client_manager import build_embedder
        from nl2sql_service.clients.pgvector_client_manager import PgvectorClientManager
        from nl2sql_service.repositories.pgvector.column_repository import ColumnRepository
        from nl2sql_service.repositories.pgvector.example_repository import ExampleRepository
        from nl2sql_service.repositories.pgvector.metric_repository import MetricRepository
        from nl2sql_service.repositories.pgvector.value_repository import ValueRepository
        from nl2sql_service.repositories.postgres.meta.meta_repository import MetaRepository

        meta_pool = create_pool(
            dsn=settings.meta_db_dsn,
            name="meta",
            min_size=settings.meta_db_pool_min_size,
            max_size=settings.meta_db_pool_max_size,
            timeout=settings.meta_db_pool_timeout,
            statement_timeout_ms=settings.meta_db_statement_timeout_ms,
            read_only=False,  # 元知识库有构建入口要写
        )
        await meta_pool.open()
        registry["meta"] = meta_pool
        pgvector_client = PgvectorClientManager(pool=meta_pool)
        embedder = build_embedder(
            settings.embedding_backend,
            api_key=settings.embedding_api_key,
            model=settings.embedding_model,
            base_url=settings.embedding_base_url,
        )
        ctx = DataAgentContext(
            embedding_client=embedder,
            column_repository=ColumnRepository(pgvector_client),
            metric_repository=MetricRepository(pgvector_client),
            value_repository=ValueRepository(pgvector_client),
            # 范例库（A 方案 Stage ②）：004 未应用时向量查询会炸——与 table_stats
            # 同构静默降级（缺表不是启动故障，只是没有 few-shot）。
            example_repository=ExampleRepository(pgvector_client),
            meta_repository=MetaRepository(pool=meta_pool, table_prefix=settings.table_prefix),
        )

    if settings.dw_db_enabled:
        from agent_runtime.pool_factory import create_pool

        from nl2sql_service.repositories.postgres.dw.dw_repository import DwRepository

        dw_pool = create_pool(
            dsn=settings.dw_db_dsn,
            name="dw",
            min_size=settings.dw_db_pool_min_size,
            max_size=settings.dw_db_pool_max_size,
            timeout=settings.dw_db_pool_timeout,
            statement_timeout_ms=settings.dw_db_statement_timeout_ms,
            # 连接级只读（可关）：这个池上跑的是 LLM 生成的 SQL。DwRepository 每次
            # 执行还有一道事务级 SET LOCAL（#119，退出即撤）——本开关置 false 时
            # 语句级仍生效，但只剩它 + 账号 GRANT SELECT 兜底，勿轻易关。
            read_only=settings.dw_db_connection_read_only,
        )
        await dw_pool.open()
        registry["dw"] = dw_pool
        dw_repository = DwRepository(pool=dw_pool)
        ctx.dw_repository = dw_repository
        # 取值只读探针（P0-9 单入口）：只在 dw 池就绪时装配
        from nl2sql_service.services.value_resolver import (
            LinkablePolicy,
            ValueResolver,
            ValueResolverConfig,
        )

        ctx.value_resolver = ValueResolver(
            dw_repository=dw_repository,
            config=ValueResolverConfig(
                enabled=settings.value_probe_enabled,
                probe_limit=settings.value_probe_limit,
                statement_timeout_ms=settings.value_probe_timeout_ms,
                concurrency=settings.value_probe_concurrency,
                cache_ttl_seconds=settings.value_probe_cache_ttl_seconds,
                snapshot_sql=settings.source_snapshot_sql,
                partition_column=settings.dw_partition_column,
                latest_partition_sql=settings.dw_latest_partition_sql,
                partition_required=settings.dw_partition_required,
            ),
            linkable=LinkablePolicy(allowlist=settings.linkable_columns),
        )

    app.state.pools = registry

    # 数据源注册表（P1-3/P1-4/P1-6）：优先从部署级 datasources 表逐行构建（F10 表驱动）；
    # 表空（首次部署、尚未 seed）或不可用 ⇒ 回落单源 settings（向后兼容）；dw 未启用则不建。
    if settings.dw_db_enabled:
        from nl2sql_service.services.datasource import (
            build_default_registry,
            build_registry_from_rows,
            detect_dialect,
        )

        table_rows: list[dict] = []
        if settings.meta_db_enabled:
            try:
                from nl2sql_service.repositories.postgres.meta.datasource_repository import (
                    DataSourceRepository,
                )

                ds_repo = DataSourceRepository(
                    pool=registry.get("meta"), table_prefix=settings.table_prefix
                )
                table_rows = await ds_repo.list_datasources()
            except Exception:  # noqa: BLE001 - 表未建/库不可用都不该阻断启动
                logger.info("datasources 表不可用，回落单源注册表", exc_info=True)

        if table_rows:
            ctx.datasources = build_registry_from_rows(table_rows)
        else:
            dialect = settings.datasource_dialect or detect_dialect(settings.dw_db_dsn)
            ctx.datasources = build_default_registry(
                datasource_id=settings.datasource_id,
                dialect=dialect,
                label=settings.datasource_label,
            )

    # 表统计（P0-3 副产物 → 生成期聚合引导）：002 未应用时静默跳过——
    # 缺表不是启动故障，只是没有聚合引导（不猜表大小）。
    if ctx.meta_repository is not None:
        try:
            ctx.table_stats = await ctx.meta_repository.list_table_stats()
        except Exception:  # noqa: BLE001 - 表未建/库不可用都不该阻断启动
            logger.info("table stats unavailable（002 未应用？），聚合引导关闭", exc_info=True)

    app.state.llm = llm
    app.state.graph = graph
    app.state.context = ctx
    app.state.query_service = QueryService(graph=graph, context=ctx, llm=llm)
    app.state.settings = settings

    # 负载隔离（P1-5/S-6）：全 0 配置 = 不建闸（LoadGuard 内部按 0 短路）。
    from nl2sql_service.services.load_guard import LoadGuard, LoadGuardConfig

    ctx.load_guard = LoadGuard(
        LoadGuardConfig(
            max_concurrency=settings.query_max_concurrency,
            rate_limit_per_min=settings.query_rate_limit_per_min,
            acquire_timeout=settings.query_acquire_timeout,
        )
    )
    # 池自愈后台任务（502 长期防复发）：默认开，可经 POOL_HEAL_ENABLED=false 关闭。
    heal_task = None
    app.state.pool_heal_stats = {}  # A2.2：自愈动作指标，供 /api/pools 读
    if getattr(settings, "pool_heal_enabled", True) and registry:
        interval = max(1.0, float(getattr(settings, "pool_heal_interval_s", 30.0)))
        heal_task = asyncio.create_task(_pool_heal_loop(registry, interval, app.state.pool_heal_stats))
        logger.info("池自愈任务已启动 interval=%.1fs pools=%s", interval, list(registry))

    logger.info(
        "nl2sql-service 就绪 host=%s port=%d llm=%s meta_db=%s dw_db=%s pools=%s",
        settings.host,
        settings.port,
        llm.enabled,
        settings.meta_db_enabled,
        settings.dw_db_enabled,
        {name: f"{p.min_size}-{p.max_size}" for name, p in registry.items()},
    )
    yield
    if heal_task is not None:
        heal_task.cancel()
        try:
            await heal_task
        except asyncio.CancelledError:
            pass
    for pool in registry.values():
        await pool.close()
