"""PostgreSQL 持久化后端（§20.1/20.2 环境依赖落地）。

提供三个 ABC 的 PG 实现：
- PgCheckpointStore      → execution_checkpoints
- PgIdempotencyStore     → idempotency_keys
- PgExecutionOwnershipStore → execution_leases

设计遵循 §20 生产级约束：
- C1 所有状态变更原子 CAS（INSERT … ON CONFLICT / UPDATE … WHERE … RETURNING）
- C2 PG = 事实源，LISTEN/NOTIFY 仅作唤醒，periodic reconcile 兜底
- C3 admission 另文实现（PgAdmissionController），此处仅三大核心 Store
- C4 生产模式 fail fast，不在此处处理（由上层装配时校验）
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any

from agent_runtime.planner.durability import (
    Checkpoint,
    CheckpointStore,
    ExecutionOwnershipStore,
    FencedWriteError,
    IdempotencyStore,
    SideEffectStore,
)
from agent_runtime.planner.execution_policy import CHECKPOINT_WRITE, guard_effect

logger = logging.getLogger(__name__)


class _JsonEncoder(json.JSONEncoder):
    def default(self, o: Any) -> Any:
        try:
            return super().default(o)
        except TypeError:
            return str(o)


def _dumps(obj: Any) -> str:
    return json.dumps(obj, cls=_JsonEncoder, ensure_ascii=False)


def _loads(val: Any) -> Any:
    if isinstance(val, str):
        return json.loads(val)
    return val


class PgCheckpointStore(CheckpointStore):
    """PG checkpoint 存储：execution_checkpoints 表。

    字段：
    - execution_id PK
    - completed jsonb（已完成节点结果）
    - updated_at timestamptz
    - resumable bool（stale 回收后置 True，允许 resume 接管）
    """

    def __init__(
        self,
        pool: Any,
        *,
        table: str = "execution_checkpoints",
        migrator: Any = None,
        externalizer: Any = None,
    ) -> None:
        self._pool = pool
        self._table = table
        self._migrator = migrator
        # V3-6 Layer B：大 payload 外部化（opt-in，None = 关闭 ⇒ 行为与接线前逐字一致）
        self._externalizer = externalizer

    async def load(self, execution_id: str) -> Checkpoint | None:
        sql = (
            f"SELECT completed, updated_at, resumable, version, generation, "
            f"state_schema_version FROM {self._table} "
            "WHERE execution_id = %s"
        )
        async with self._pool.connection() as conn:
            cur = await conn.execute(sql, (execution_id,))
            row = await cur.fetchone()
        if row is None:
            return None
        completed, updated_at, resumable, _version, generation, state_schema_version = row
        # updated_at from PG is datetime; from fake pool may be float
        if isinstance(updated_at, (int, float)):
            updated_at_ts = updated_at
        else:
            updated_at_ts = updated_at.timestamp()
        completed_data = _loads(completed) if completed is not None else {}

        # V3-6 Layer B：外部化 payload 还原。必须在 schema 迁移**之前**——迁移函数按真实
        # payload 形状改写 completed，拿到 reference 会改错东西。
        if self._externalizer is not None:
            from agent_runtime.payload_externalization import is_reference

            completed_data = await self._externalizer.internalize_completed(completed_data)
            missing = [k for k, v in completed_data.items() if is_reference(v)]
            if missing:
                # blob 丢了不算"读成功"：internalize 对缺失 blob 原样返回 reference，
                # 不告警就会把降级静默成"数据本来长这样"。刻意不抛——checkpoint 仍可用于
                # 判断进度，抛错会让整条恢复路径失败，代价大于收益。
                logger.warning(
                    "checkpoint payload blob 缺失，返回 reference 而非原值 execution=%s nodes=%s",
                    execution_id,
                    missing,
                )

        # V3-6: 自动迁移旧 schema 版本
        schema_ver = state_schema_version or 1
        if self._migrator is not None and self._migrator.needs_migration(schema_ver):
            completed_data, _steps = self._migrator.migrate(completed_data, schema_ver)

        return Checkpoint(
            execution_id=execution_id,
            completed=completed_data,
            updated_at=updated_at_ts,
            resumable=bool(resumable),
            generation=generation,
            state_schema_version=schema_ver,
        )

    async def save(self, checkpoint: Checkpoint) -> None:
        guard_effect(CHECKPOINT_WRITE)
        # §HA（C3 stale-writer fencing）：version = 已完成节点数，单调递增。
        # ON CONFLICT 下仅当 EXCLUDED.version > 现有 version 才覆盖——旧 owner
        # （completed 较少）的写入被原子拒绝，防止 zombie writer 降级覆盖新 owner 的
        # checkpoint。拒绝时抛 FencedWriteError，上层协作式中止。
        version = len(checkpoint.completed)
        # V3-6 Layer B：大 payload 外部化（opt-in）。externalize_completed 保留 node_id 键
        # ⇒ 上面按"已完成节点数"算的 version 不受影响，C3 monotonic CAS 与 generation
        # fencing 的语义逐字不变（外部化只改 value 的存放位置，不改 completed 的形状）。
        persisted_completed = checkpoint.completed
        if self._externalizer is not None:
            persisted_completed = await self._externalizer.externalize_completed(
                checkpoint.completed
            )
        # V3-1: generation fencing——checkpoint 带 generation 时，仅当 generation 匹配
        # 当前 lease 的 generation 才允许写。旧 owner（takeover 后 generation 过期）
        # 的写被原子拒绝。不带 generation（None）时仅按 version fencing（向后兼容）。
        sql = (
            f"INSERT INTO {self._table} "
            "(execution_id, completed, updated_at, resumable, version, generation, "
            " state_schema_version) "
            "VALUES (%s, %s, now(), %s, %s, %s, %s) "
            "ON CONFLICT (execution_id) DO UPDATE "
            "SET completed = EXCLUDED.completed, updated_at = now(), "
            "    resumable = EXCLUDED.resumable, version = EXCLUDED.version, "
            "    generation = EXCLUDED.generation, "
            "    state_schema_version = EXCLUDED.state_schema_version "
            "WHERE ({table}.version < EXCLUDED.version "
            "       OR ({table}.resumable = FALSE AND EXCLUDED.resumable = TRUE)) "
            "  AND (EXCLUDED.generation IS NULL OR {table}.generation IS NULL "
            "       OR EXCLUDED.generation >= {table}.generation) "
            "RETURNING execution_id"
        ).format(table=self._table)
        async with self._pool.connection() as conn:
            cur = await conn.execute(
                sql,
                (
                    checkpoint.execution_id,
                    _dumps(persisted_completed),
                    checkpoint.resumable,
                    version,
                    checkpoint.generation,
                    checkpoint.state_schema_version,
                ),
            )
            if await cur.fetchone() is None:
                raise FencedWriteError(
                    f"checkpoint 写入被拒绝（stale writer / version 降级 / generation fencing）execution={checkpoint.execution_id}"
                )

    async def collect_externalized_keys(self) -> set[str]:
        """收集全表 checkpoint **仍引用**的外部化 blob key（#121 GC 安全性依据）。

        age-based sweep 单靠年龄会删掉仍在途的引用（含挂起超 ``gc_min_age_hours``
        的 awaitable resume：resume 后 ``internalize`` 静默返回 reference ⇒ 数据
        损坏）。删除前必须过这一关——本方法是 sweep 的 ``referenced_keys`` 来源。

        成本：全表 ``jsonb_each(completed)`` 扫描 ⇒ 调用方应"先有删除候选再查"
        （agent_server 的 GC 接线：``list_gc_candidates`` 非空才调本方法），
        稳态零开销。
        """
        sql = (
            f"SELECT DISTINCT entry.ref->>'key' AS key FROM {self._table}, "
            "jsonb_each(completed) AS entry(node_id, ref) "
            "WHERE jsonb_typeof(entry.ref) = 'object' "
            "AND entry.ref->>'__external__' = 'true'"
        )
        async with self._pool.connection() as conn:
            cur = await conn.execute(sql)
            rows = await cur.fetchall()
        return {str(r[0]) for r in rows if r[0]}


class PgIdempotencyStore(IdempotencyStore):
    """PG 幂等存储：idempotency_keys 表。

    字段：
    - key PK
    - result jsonb
    - created_at timestamptz
    """

    def __init__(self, pool: Any, *, table: str = "idempotency_keys") -> None:
        self._pool = pool
        self._table = table

    async def get(self, key: str) -> Any | None:
        sql = f"SELECT result FROM {self._table} WHERE key = %s"
        async with self._pool.connection() as conn:
            cur = await conn.execute(sql, (key,))
            row = await cur.fetchone()
        if row is None:
            return None
        return _loads(row[0])

    async def save(self, key: str, result: Any) -> None:
        sql = (
            f"INSERT INTO {self._table} (key, result) "
            "VALUES (%s, %s) "
            "ON CONFLICT (key) DO UPDATE SET result = EXCLUDED.result"
        )
        async with self._pool.connection() as conn:
            await conn.execute(sql, (key, _dumps(result)))


class PgExecutionOwnershipStore(ExecutionOwnershipStore):
    """PG 执行所有权/租约存储：execution_leases 表（C1 CAS 语义）。

    字段：
    - execution_id PK
    - owner TEXT（持有者标识，如 "pid:uuid"）
    - expires_at timestamptz（租约到期，TTL 自动过期防死锁）

    关键操作均为单条 SQL 原子 CAS：
    - acquire: INSERT … ON CONFLICT DO UPDATE WHERE (expires_at<now() OR owner=me) RETURNING
    - heartbeat: UPDATE … WHERE owner=me RETURNING
    - release: DELETE … WHERE owner=me
    - get_owner: SELECT owner WHERE expires_at>now()
    - list_stale: SELECT execution_id WHERE expires_at<=now()
    - reap_stale_notifying: UPDATE … SET owner=NULL, expires_at=NULL WHERE expires_at<now() RETURNING + NOTIFY
    """

    def __init__(
        self,
        pool: Any,
        *,
        table: str = "execution_leases",
        notify_channel: str = "execution_resumable",
    ) -> None:
        self._pool = pool
        self._table = table
        self._notify_channel = notify_channel

    async def acquire(self, execution_id: str, owner: str, ttl_s: float) -> bool:
        """CAS 抢占所有权：仅当无行/已过期/同 owner 时成功。

        返回 True 表示获得所有权；False 表示被他人持有且未过期。

        V3-1: takeover（不同 owner 抢过期 lease）时 generation = old + 1；
        同 owner 续租时 generation 不变。generation 通过 get_generation() 查询。
        """
        sql = (
            f"INSERT INTO {self._table} (execution_id, owner, expires_at, generation) "
            "VALUES (%s, %s, now() + (%s || ' seconds')::interval, 1) "
            "ON CONFLICT (execution_id) DO UPDATE "
            "SET owner = EXCLUDED.owner, expires_at = EXCLUDED.expires_at, "
            "    generation = {table}.generation + CASE WHEN {table}.owner = EXCLUDED.owner THEN 0 ELSE 1 END "
            "WHERE {table}.expires_at < now() OR {table}.owner = EXCLUDED.owner "
            "RETURNING execution_id"
        ).format(table=self._table)
        async with self._pool.connection() as conn:
            cur = await conn.execute(sql, (execution_id, owner, str(ttl_s)))
            row = await cur.fetchone()
        return row is not None

    async def heartbeat(self, execution_id: str, ttl_s: float, owner: str) -> bool:
        """续租：延长租约到期时间；当 owner 已被取代时返回 False（split-brain 的 A 侧感知）。

        §HA：原实现 ``WHERE execution_id=%s`` 无条件续租——新 owner 接管后旧 owner 仍能
        续租，导致「A 网络隔离 → B 接管 → A 仍续租成功」的假活跃。改为 ``WHERE owner=%s``
        校验：仅当租约仍由本 owner 持有时才顺延，否则返回 False 供心跳协程中止执行循环。

        返回 True=续租成功（仍持有）；False=租约已丢失（被接管/过期），调用方应停止执行。

        ``owner`` 为必填（HA 审计 H2/H4）：保留 ``owner=None`` 旁路会绕过 owner fencing，
        重新引入 split-brain 风险，因此该签名不再接受 ``None``。
        """
        sql = (
            f"UPDATE {self._table} "
            "SET expires_at = now() + (%s || ' seconds')::interval "
            "WHERE execution_id = %s AND owner = %s "
            "RETURNING execution_id"
        )
        async with self._pool.connection() as conn:
            cur = await conn.execute(sql, (str(ttl_s), execution_id, owner))
            return (await cur.fetchone()) is not None

    async def release(self, execution_id: str, owner: str) -> None:
        """释放所有权：仅当 owner 一致时删除。"""
        sql = f"DELETE FROM {self._table} WHERE execution_id = %s AND owner = %s"
        async with self._pool.connection() as conn:
            await conn.execute(sql, (execution_id, owner))

    async def get_owner(self, execution_id: str) -> str | None:
        """返回当前 owner（租约未过期）；无/过期返回 None。"""
        sql = (
            f"SELECT owner FROM {self._table} "
            "WHERE execution_id = %s AND expires_at > now()"
        )
        async with self._pool.connection() as conn:
            cur = await conn.execute(sql, (execution_id,))
            row = await cur.fetchone()
        return row[0] if row else None

    async def get_generation(self, execution_id: str) -> int | None:
        """V3-1: 返回当前 lease 的 ownership generation（租约未过期）；无/过期返回 None。"""
        sql = (
            f"SELECT generation FROM {self._table} "
            "WHERE execution_id = %s AND expires_at > now()"
        )
        async with self._pool.connection() as conn:
            cur = await conn.execute(sql, (execution_id,))
            row = await cur.fetchone()
        return row[0] if row else None

    async def list_stale(self, now: float) -> list[str]:
        """返回租约已过期的 execution_id 列表。"""
        sql = f"SELECT execution_id FROM {self._table} WHERE expires_at <= now()"
        async with self._pool.connection() as conn:
            cur = await conn.execute(sql)
            rows = await cur.fetchall()
        return [r[0] for r in rows]

    # ---- §20.1 跨进程 stale reaper + NOTIFY ----

    async def reap_stale_notifying(
        self,
        checkpoint_store: CheckpointStore | None = None,
        *,
        now: float | None = None,
        on_stale=None,
    ) -> list[str]:
        """原子回收 stale 执行并发 NOTIFY 唤醒其它副本（C1 + C2）。

        - 仅 UPDATE … WHERE expires_at<now() RETURNING 成功的行才算回收成功（防重复 resume）。
        - 回收后将对应 checkpoint 标记 resumable=True（供 resume 接管）。
        - 发送 NOTIFY execution_resumable 唤醒其它副本的 resume loop（C2 信号）。
        - 即使 NOTIFY 丢失，periodic reconcile 会再次调用此方法兜底。
        """
        now = now if now is not None else time.time()
        reclaimed: list[str] = []

        # §HA（C4）：owner/expires_at 均为 NOT NULL，不能 SET NULL（会违反约束）。
        # 改为 DELETE stale 行——回收所有权的最干净语义，同时使对应 checkpoint 可被
        # resume 接管（下方置 resumable=True）。
        sql_reap = (
            f"DELETE FROM {self._table} "
            "WHERE expires_at <= now() "
            "RETURNING execution_id"
        )
        async with self._pool.connection() as conn:
            cur = await conn.execute(sql_reap)
            rows = await cur.fetchall()
        reclaimed = [r[0] for r in rows]

        for eid in reclaimed:
            if checkpoint_store is not None:
                cp = await checkpoint_store.load(eid)
                if cp is not None:
                    cp.resumable = True
                    cp.updated_at = now
                    await checkpoint_store.save(cp)
            if on_stale is not None:
                await on_stale(eid)

        if reclaimed:
            # 发送唤醒信号（C2：仅信号，不保证送达，periodic reconcile 兜底）
            try:
                async with self._pool.connection() as conn:
                    await conn.execute(f"NOTIFY {self._notify_channel}")
            except Exception:
                logger.warning("NOTIFY %s 发送失败", self._notify_channel, exc_info=True)

        return reclaimed

    # ---- §20.1 跨进程 resume 监听器（可选，供副本主动监听） ----

    async def listen_resumable(self, handler, *, stop_event: asyncio.Event | None = None) -> None:
        """长连接监听 execution_resumable NOTIFY，收到时调用 handler()。

        用法：副本启动时创建任务运行此方法；handler 内部应重新扫描 PG 找可恢复 execution。
        stop_event 用于优雅关闭（如 lifespan shutdown）。
        """
        sql_listen = f"LISTEN {self._notify_channel}"
        async with self._pool.connection() as conn:
            await conn.execute(sql_listen)
            logger.info("开始监听 %s", self._notify_channel)
            while True:
                if stop_event is not None and stop_event.is_set():
                    break
                try:
                    # psycopg v3: conn.notifies() 是 async generator
                    async for notify in conn.notifies():
                        if notify.channel == self._notify_channel:
                            await handler()
                        if stop_event is not None and stop_event.is_set():
                            break
                except asyncio.CancelledError:
                    break
                except Exception:
                    logger.warning("LISTEN %s 异常，重连中", self._notify_channel, exc_info=True)
                    await asyncio.sleep(1)
                    try:
                        await conn.execute(sql_listen)
                    except Exception:
                        logger.warning(
                            "LISTEN %s 重连失败，5s 后重试",
                            self._notify_channel,
                            exc_info=True,
                        )
                        await asyncio.sleep(5)


# ---- 便捷：基于 PG Store 的 reap_stale 封装 ----

async def pg_reap_stale(
    ownership: PgExecutionOwnershipStore,
    checkpoint_store: CheckpointStore | None = None,
    *,
    now: float | None = None,
    on_stale=None,
) -> list[str]:
    """在 PG 所有权后端上执行 stale 回收（含 NOTIFY）。

    这是 `reap_stale_executions` 的 PG 增强版，供 lifespan/定时任务调用。
    """
    return await ownership.reap_stale_notifying(
        checkpoint_store=checkpoint_store,
        now=now,
        on_stale=on_stale,
    )


class PgSideEffectStore(SideEffectStore):
    """PG 副作用审计存储：side_effects 表（§HA H2：effectively-once 证据）。

    字段：
    - effect_key PK = ``execution_id:step_id:effect_type``（唯一约束保证幂等写）
    - execution_id / attempt_id / step_id / effect_type / owner / created_at

    ``record()`` 用 ``INSERT … ON CONFLICT (effect_key) DO NOTHING``：同一副作用
    重复 attempt 的重复写被原子丢弃（返回 False=已存在，即幂等去重生效），
    从而可在 resume 时判断哪些 step 的副作用已真正落地、避免重复执行。
    """

    def __init__(
        self,
        pool: Any,
        *,
        table: str = "side_effects",
        lease_table: str = "execution_leases",
    ) -> None:
        self._pool = pool
        self._table = table
        # generation fencing 的权威来源是 lease 表；表名可配是为了与
        # PgExecutionOwnershipStore(table=...) 保持一致——两边不同名会让 fence 静默失效。
        self._lease_table = lease_table

    async def record(
        self,
        execution_id: str,
        step_id: str,
        effect_type: str,
        owner: str,
        generation: int | None = None,
    ) -> bool:
        effect_key = f"{execution_id}:{step_id}:{effect_type}"
        # attempt_id 用 owner 派生（同一 lease 内的副作用视为同一 attempt 批次）
        #
        # V3 缺口 1：generation fencing。副作用回执是 insert-only（ON CONFLICT DO NOTHING），
        # 冲突时压根不写 ⇒ **行级 generation 比较无从下手**。真正的危害是 zombie writer
        # 抢在新 owner 之前插入 effect_key，使新 owner 的 has() 判为"已落地"从而**跳过真实
        # 副作用**。fence 的权威来源只能是 execution_leases 的当前 generation，故用跨表
        # INSERT … SELECT … WHERE NOT EXISTS 在**一条语句内**原子完成：先查再插会与 takeover 竞态。
        cols = "(effect_key, execution_id, attempt_id, step_id, effect_type, owner, generation) "
        values = (effect_key, execution_id, owner, step_id, effect_type, owner)
        if generation is None:
            sql = (
                f"INSERT INTO {self._table} "
                + cols
                + "VALUES (%s, %s, %s, %s, %s, %s, %s) "
                "ON CONFLICT (effect_key) DO NOTHING "
                "RETURNING effect_key"
            )
            params: tuple = (*values, None)
        else:
            sql = (
                f"INSERT INTO {self._table} "
                + cols
                + "SELECT %s, %s, %s, %s, %s, %s, %s "
                f"WHERE NOT EXISTS (SELECT 1 FROM {self._lease_table} "
                "WHERE execution_id = %s AND expires_at > now() AND generation > %s) "
                "ON CONFLICT (effect_key) DO NOTHING "
                "RETURNING effect_key"
            )
            params = (*values, generation, execution_id, generation)
        async with self._pool.connection() as conn:
            cur = await conn.execute(sql, params)
            row = await cur.fetchone()
        if row is not None:
            return True
        if generation is None:
            return False  # 无 fence 路径：写不进去只可能是幂等去重（既有契约）
        # 带 fence 时"没写进去"有两种成因，语义相反，必须分开：
        #   已存在 → 幂等去重，返回 False（既有契约）；
        #   不存在 → 被 fence 拒绝（zombie writer），必须抛错。静默返回 False 会让调用方
        #            把"我被拒绝了"读成"副作用早已落地"，正好是最危险的那个误读。
        if await self.has(execution_id, step_id, effect_type):
            return False
        raise FencedWriteError(
            f"side effect 回执写入被拒绝（stale generation fencing）"
            f"execution={execution_id} step={step_id} effect_type={effect_type} "
            f"incoming_generation={generation}"
        )

    async def has(self, execution_id: str, step_id: str, effect_type: str) -> bool:
        effect_key = f"{execution_id}:{step_id}:{effect_type}"
        sql = f"SELECT 1 FROM {self._table} WHERE effect_key = %s"
        async with self._pool.connection() as conn:
            cur = await conn.execute(sql, (effect_key,))
            return (await cur.fetchone()) is not None
