"""会话并发协调器：同 session 串行 / 异 session 并发。

**部署语义（架构审核 P0 明确）**：``SessionCoordinator`` 是 **process-local** 协调器——
``_active/_queues/_conditions/_cancelled`` 均为 asyncio 进程内状态，仅保证**单进程实例**
下的「同 session 串行、异 session 并发」。多 worker（uvicorn workers>1）或多副本
（K8s replicas>1）部署下该保证不成立：同 session 请求可能落在不同进程并行执行，
而 checkpoint 已分布到 PG——即「状态分布式、协调本地」的不一致。

多副本部署前须将 session execution ownership 上移：Postgres/Redis 分布式 lease，
或交由 admission / durable execution 系统持有。P4-1 已落地可插拔 ``LeaseBackend``
（默认 ``InMemoryLeaseBackend`` 进程内快路径；多副本注入 ``PgAdvisoryLeaseBackend``
走 ``session_leases`` 表 advisory lease + 双写本地镜像），``serialize`` 授权经后端单飞，
使「状态分布式、协调本地」的不一致收敛为「授权也分布」。
（跨进程 queue 唤醒仍需 durable execution，属已知局限，不在本期范围。）

借鉴 OpenCode V2 SessionRunCoordinator：
- joins same-Session resumes（同 session 互斥）
- 允许不同 Sessions 并发（异 session 不阻塞）

P4-3（coalesce 诚实改名）：原三策略 coalesce/queue/reject 中 coalesce 已退化为
queue（代码注释自认），名称 ≠ 语义属架构债。现将 coalesce 从策略枚举中移除，
仅保留 queue/reject 二策略；若后续需真 coalesce（取消旧请求），按独立专项实施。
"""

import asyncio
import logging
from collections import deque
from typing import Any, Literal, Protocol, runtime_checkable

from agent_runtime.schemas import CoordinationDecision

logger = logging.getLogger(__name__)


class CoordinationUnavailable(RuntimeError):
    """分布式协调器不可用；fail-closed 时禁止继续执行。"""


class CoordinationLeaseLost(RuntimeError):
    """Lease 已过期或被其他 owner 接管；旧 owner 必须停止副作用。"""


@runtime_checkable
class LeaseBackend(Protocol):
    """会话执行权（ownership）后端契约（P4-1）。

    ``try_acquire`` 单飞授予同 session 执行权（仅一个 owner 成功）；``release`` 释放。
    实现可进程内（默认快路径）或分布式（PG advisory lock / Redis），由宿主注入。
    """

    async def try_acquire(self, session_id: str, owner: str, ttl: float) -> bool: ...

    async def release(self, session_id: str, owner: str) -> None: ...

    async def renew(self, session_id: str, owner: str, ttl: float) -> bool:
        """续租；不支持的列程租约后端可返回 True（单进程语义）。"""
        return True

    async def fencing_token(self, session_id: str, owner: str) -> str | None:
        """返回当前有效 owner 作为 fence token；owner 已失效/被接管返回 None。"""
        return owner


class InMemoryLeaseBackend:
    """进程内 lease 后端（单进程默认快路径）：asyncio.Lock 保护 ``_active``。"""

    def __init__(self) -> None:
        self._active: dict[str, str] = {}
        self._lock = asyncio.Lock()

    async def try_acquire(self, session_id: str, owner: str, ttl: float) -> bool:
        async with self._lock:
            if self._active.get(session_id) is None:
                self._active[session_id] = owner
                return True
            return False

    async def release(self, session_id: str, owner: str) -> None:
        async with self._lock:
            if self._active.get(session_id) == owner:
                del self._active[session_id]

    async def renew(self, session_id: str, owner: str, ttl: float) -> bool:
        return True

    async def fencing_token(self, session_id: str, owner: str) -> str | None:
        return owner if self._active.get(session_id) == owner else None


class PgAdvisoryLeaseBackend:
    """PG advisory lease 后端（多副本分布式 serialize，P4-1）。

    用 ``session_leases`` 表 + ``INSERT ... ON CONFLICT DO UPDATE WHERE expires_at < now()``
    做单飞授权（TTL 自动过期，防 owner 崩溃后永久死锁）；并**双写**进程内镜像做本地快路径读。
    仅依赖注入的 asyncpg 风格连接池（``pool.acquire()`` 上下文 + ``fetchval`` / ``execute``，
    ``$1`` 占位符），不硬依赖具体驱动；真实多副本部署由宿主注入 pool。

    单进程部署下无实际暴露，默认仍用 ``InMemoryLeaseBackend``；本类供多副本启用，属演进方向。
    """

    def __init__(self, pool: Any, *, ttl: float = 300.0) -> None:
        self._pool = pool
        self._ttl = ttl
        self._local = InMemoryLeaseBackend()  # 双写镜像

    @staticmethod
    def _hkey(session_id: str) -> int:
        import hashlib

        return int.from_bytes(hashlib.sha256(session_id.encode("utf-8")).digest()[:8], "big") % (2**31)

    async def try_acquire(self, session_id: str, owner: str, ttl: float) -> bool:
        ok = False
        try:
            async with self._pool.acquire() as conn:
                acquired = await conn.fetchval(
                    "INSERT INTO session_leases(session_id, owner, expires_at) "
                    "VALUES ($1, $2, now() + ($3 || ' seconds')::interval) "
                    "ON CONFLICT (session_id) DO UPDATE "
                    "SET owner = $2, expires_at = now() + ($3 || ' seconds')::interval "
                    "WHERE session_leases.expires_at < now() "
                    "RETURNING owner",
                    session_id,
                    owner,
                    str(ttl),
                )
                ok = acquired == owner
        except Exception:
            logger.warning("PG lease 获取失败 session=%s，降级拒绝", session_id, exc_info=True)
            return False
        if ok:
            await self._local.try_acquire(session_id, owner, ttl)
        return ok

    async def release(self, session_id: str, owner: str) -> None:
        try:
            async with self._pool.acquire() as conn:
                await conn.execute(
                    "DELETE FROM session_leases WHERE session_id = $1 AND owner = $2",
                    session_id,
                    owner,
                )
        except Exception:
            logger.warning("PG lease 释放失败 session=%s", session_id, exc_info=True)
        await self._local.release(session_id, owner)

    async def renew(self, session_id: str, owner: str, ttl: float) -> bool:
        try:
            async with self._pool.acquire() as conn:
                result = await conn.execute(
                    "UPDATE session_leases SET expires_at = now() + ($3 || ' seconds')::interval "
                    "WHERE session_id = $1 AND owner = $2 AND expires_at > now()",
                    session_id, owner, str(ttl),
                )
                return (getattr(result, "rowcount", 0) or 0) > 0
        except Exception:
            logger.warning("PG lease 续租失败 session=%s", session_id, exc_info=True)
            return False

    async def fencing_token(self, session_id: str, owner: str) -> str | None:
        try:
            async with self._pool.acquire() as conn:
                current = await conn.fetchval(
                    "SELECT owner FROM session_leases WHERE session_id = $1 AND expires_at > now()",
                    session_id,
                )
                return current if current == owner else None
        except Exception:
            logger.warning("PG lease fence 失败 session=%s", session_id, exc_info=True)
            return None


class PsycopgSessionLeaseBackend:
    """psycopg3 连接池兼容的 session lease 后端（v36 ``session_leases`` 表）。

    与 ``PgAdvisoryLeaseBackend`` 的 asyncpg 风格 ``pool.acquire()/$1`` 不同，本类使用
    项目实际连接池 API ``pool.connection()/%s``；只负责分布式单飞授权，不负责跨进程
    queue 唤醒（该组合在应用启动期 fail-fast）。
    """

    def __init__(self, pool: Any, *, ttl: float = 300.0) -> None:
        self._pool = pool
        self._ttl = ttl
        self._local = InMemoryLeaseBackend()

    @staticmethod
    def _tenant() -> str:
        from agent_runtime.workspace_registry import server_tenant_id

        return server_tenant_id("default") or "default"

    async def try_acquire(self, session_id: str, owner: str, ttl: float) -> bool:
        tenant_id = self._tenant()
        try:
            async with self._pool.connection() as conn:
                cur = await conn.execute(
                    "INSERT INTO session_leases(tenant_id, session_id, owner, expires_at) "
                    "VALUES (%s, %s, %s, now() + (%s || ' seconds')::interval) "
                    "ON CONFLICT (tenant_id, session_id) DO UPDATE "
                    "SET owner = %s, expires_at = now() + (%s || ' seconds')::interval "
                    "WHERE session_leases.expires_at < now() "
                    "RETURNING owner",
                    (tenant_id, session_id, owner, str(ttl), owner, str(ttl)),
                )
                row = await cur.fetchone()
                ok = bool(row and row[0] == owner)
        except Exception:
            logger.warning("PG session lease 获取失败 session=%s，降级拒绝", session_id, exc_info=True)
            return False
        if ok:
            await self._local.try_acquire(session_id, owner, ttl)
        return ok

    async def release(self, session_id: str, owner: str) -> None:
        tenant_id = self._tenant()
        try:
            async with self._pool.connection() as conn:
                await conn.execute(
                    "DELETE FROM session_leases "
                    "WHERE tenant_id = %s AND session_id = %s AND owner = %s",
                    (tenant_id, session_id, owner),
                )
        except Exception:
            logger.warning("PG session lease 释放失败 session=%s", session_id, exc_info=True)
        await self._local.release(session_id, owner)

    async def renew(self, session_id: str, owner: str, ttl: float) -> bool:
        tenant_id = self._tenant()
        try:
            async with self._pool.connection() as conn:
                result = await conn.execute(
                    "UPDATE session_leases SET expires_at = now() + (%s || ' seconds')::interval "
                    "WHERE tenant_id = %s AND session_id = %s AND owner = %s AND expires_at > now()",
                    (str(ttl), tenant_id, session_id, owner),
                )
                return (getattr(result, "rowcount", 0) or 0) > 0
        except Exception:
            logger.warning("PG session lease 续租失败 session=%s", session_id, exc_info=True)
            return False

    async def fencing_token(self, session_id: str, owner: str) -> str | None:
        tenant_id = self._tenant()
        try:
            async with self._pool.connection() as conn:
                cur = await conn.execute(
                    "SELECT owner FROM session_leases "
                    "WHERE tenant_id = %s AND session_id = %s AND expires_at > now()",
                    (tenant_id, session_id),
                )
                row = await cur.fetchone()
                return row[0] if row and row[0] == owner else None
        except Exception:
            logger.warning("PG session lease fence 失败 session=%s", session_id, exc_info=True)
            return None


class SessionCoordinator:
    """Per-session 互斥 + queue/reject 二策略。

    queue 策略下，acquire 返回 decision_type="queue" 后调用方需 await wait_for_turn()
    等待获取执行权；release() 唤醒队列下一个请求。
    """

    def __init__(
        self,
        policy: Literal["queue", "reject"] = "queue",
        enabled: bool = True,
        lease_backend: LeaseBackend | None = None,
        lease_ttl: float = 300.0,
        *,
        fail_closed: bool = False,
        lease_heartbeat_interval: float | None = None,
    ) -> None:
        self._policy = policy
        self._enabled = enabled
        # P4-1：serialize 执行权后端。默认进程内快路径；多副本注入 PgAdvisoryLeaseBackend。
        self._lease: LeaseBackend = lease_backend or InMemoryLeaseBackend()
        self._lease_ttl = lease_ttl
        self._fail_closed = fail_closed
        # 心跳默认 TTL/3；单节点不启用（无跨进程 lease，避免无意义任务）。
        self._heartbeat_interval = (
            max(1.0, lease_ttl / 3.0) if fail_closed and lease_heartbeat_interval is None
            else lease_heartbeat_interval
        )
        self._heartbeats: dict[str, asyncio.Task] = {}
        self._lease_lost: set[str] = set()
        self._fencing_tokens: dict[str, str] = {}
        self._active: dict[str, str] = {}  # session_id -> request_id（当前执行中，本地视图）
        self._queues: dict[str, asyncio.Queue] = {}
        self._conditions: dict[str, asyncio.Condition] = {}
        self._cancelled: set[str] = set()  # 已取消（客户端断开 / 超时）的请求
        self._logger = logging.getLogger(__name__)

    async def acquire(
        self, session_id: str, request_id: str
    ) -> CoordinationDecision:
        """获取会话执行权。返回协调决策。

        queue 策略下会话忙碌时返回 decision_type="queue"，
        调用方发送排队事件后需 await wait_for_turn() 等待执行权。
        """
        if not self._enabled:
            return CoordinationDecision(
                decision_type="serialize", request_id=request_id
            )

        try:
            cond = self._conditions.setdefault(session_id, asyncio.Condition())
            async with cond:
                active = self._active.get(session_id)

                if active is None:
                    # 会话本地空闲：尝试获取执行权（进程内 / 分布式 lease 单飞授权）
                    granted = await self._lease.try_acquire(session_id, request_id, self._lease_ttl)
                    if granted:
                        self._active[session_id] = request_id
                        # 单节点不付 fence 查询成本；distributed 必须能读到可比对 token。
                        token = (
                            await self._lease.fencing_token(session_id, request_id)
                            if self._fail_closed else request_id
                        )
                        if self._fail_closed and token is None:
                            # 已拿到 lease 却读不到 fence token：不能把执行权视作有效。
                            await self._lease.release(session_id, request_id)
                            raise CoordinationUnavailable("租约已授予但 fence token 不可读")
                        self._fencing_tokens[request_id] = token
                        self._lease_lost.discard(request_id)
                        self._start_heartbeat(session_id, request_id)
                        self._logger.info(
                            "coordination serialize session=%s request=%s",
                            session_id,
                            request_id,
                        )
                        return CoordinationDecision(
                            decision_type="serialize", request_id=request_id
                        )
                    # 未获取到（另一进程/副本持有 lease）：视作忙碌，走 queue/reject 分支

                # 会话忙碌，按策略处理（仍在锁内，使入队与 release 串行化，
                # 避免「release 清空 active 时 B 尚未入队 → B 入队后无人唤醒」的丢失唤醒竞态）
                if self._policy == "reject":
                    self._logger.info(
                        "coordination reject session=%s request=%s",
                        session_id,
                        request_id,
                    )
                    return CoordinationDecision(
                        decision_type="reject", request_id=request_id
                    )

                else:  # queue
                    q = self._queues.setdefault(session_id, asyncio.Queue())
                    await q.put(request_id)
                    self._logger.info(
                        "coordination queue session=%s request=%s",
                        session_id,
                        request_id,
                    )
                    return CoordinationDecision(
                        decision_type="queue",
                        request_id=request_id,
                        wait_seconds=float(q.qsize()),
                    )

        except Exception as exc:
            if self._fail_closed:
                self._logger.error(
                    "COORDINATION_UNAVAILABLE session=%s request=%s fail-closed",
                    session_id, request_id, exc_info=True,
                )
                raise CoordinationUnavailable("分布式协调器不可用") from exc
            # 仅单节点保留可配置降级；绝不在 distributed 模式返回伪 serialize。
            self._logger.warning(
                "COORDINATION_DEGRADED session=%s request=%s",
                session_id, request_id, exc_info=True,
            )
            return CoordinationDecision(
                decision_type="serialize", request_id=request_id
            )

    def _start_heartbeat(self, session_id: str, request_id: str) -> None:
        if not self._fail_closed or not self._heartbeat_interval:
            return
        task = asyncio.create_task(self._heartbeat_loop(session_id, request_id))
        self._heartbeats[request_id] = task

    async def _heartbeat_loop(self, session_id: str, request_id: str) -> None:
        try:
            while True:
                await asyncio.sleep(self._heartbeat_interval)
                renewed = await self._lease.renew(session_id, request_id, self._lease_ttl)
                if not renewed:
                    self._lease_lost.add(request_id)
                    self._logger.error(
                        "COORDINATION_LEASE_LOST session=%s request=%s renew=false",
                        session_id, request_id,
                    )
                    return
        except asyncio.CancelledError:
            return
        except Exception:
            self._lease_lost.add(request_id)
            self._logger.error(
                "COORDINATION_LEASE_LOST session=%s request=%s renew-error",
                session_id, request_id, exc_info=True,
            )

    async def assert_fence(self, session_id: str, request_id: str) -> None:
        """关键副作用前确认仍持有 lease；失效则 fail-closed。"""
        if not self._enabled or not self._fail_closed:
            return
        if request_id in self._lease_lost:
            raise CoordinationLeaseLost("会话执行租约已失效")
        token = await self._lease.fencing_token(session_id, request_id)
        expected = self._fencing_tokens.get(request_id)
        if token is None or expected is None or token != expected:
            self._lease_lost.add(request_id)
            self._logger.error(
                "COORDINATION_LEASE_LOST session=%s request=%s fence-mismatch",
                session_id, request_id,
            )
            raise CoordinationLeaseLost("会话执行租约已被接管")

    def _stop_heartbeat(self, request_id: str) -> None:
        task = self._heartbeats.pop(request_id, None)
        if task is not None and not task.done():
            task.cancel()
        self._fencing_tokens.pop(request_id, None)
        self._lease_lost.discard(request_id)

    async def cancel(self, session_id: str, request_id: str) -> None:
        """取消一个请求（客户端断开 / 超时）。幂等。

        将 request_id 从会话队列中移除（若仍在排队、尚未 active），并加入
        _cancelled。否则排队中已死但未 active 的请求会被 release() 误 promote 成
        active，导致会话永久卡死（审计 #四：coordinator queue cancellation）。

        对已经 active 的请求调用 cancel 无效——active 请求走 release() 释放。
        """
        if not self._enabled:
            return
        self._stop_heartbeat(request_id)
        self._cancelled.add(request_id)
        q = self._queues.get(session_id)
        if q is not None and not q.empty():
            # asyncio.Queue 无 remove，重建过滤掉被取消的请求。
            # 必须保持 _queue 为 collections.deque：若替换成 list，
            # 后续 get_nowait()→_get()→popleft() 会抛 AttributeError
            # （list 无 popleft），异常被 release() 吞掉后会话清理中断。
            remaining = deque(r for r in q._queue if r != request_id)
            if len(remaining) != q.qsize():
                q._queue = remaining
                # 同步修正 unfinished 计数（被取消请求从未被消费），避免 join() 挂起
                q._unfinished_tasks = len(remaining)
        cond = self._conditions.setdefault(session_id, asyncio.Condition())
        async with cond:
            cond.notify_all()

    async def wait_for_turn(self, session_id: str, request_id: str) -> bool:
        """排队请求等待获取执行权。

        acquire() 返回 decision_type="queue" 后调用此方法，
        阻塞直到 release() 将本请求设为 active。
        返回 True 表示获得执行权；False 表示自身已被 cancel（被取消）。
        """
        if not self._enabled:
            return True
        cond = self._conditions.setdefault(session_id, asyncio.Condition())
        async with cond:
            while self._active.get(session_id) != request_id:
                if request_id in self._cancelled:
                    # 自身已被取消：不占用执行权，立即退出避免永久挂起
                    return False
                await cond.wait()
            self._cancelled.discard(request_id)
            return True

    async def release(self, session_id: str, request_id: str) -> None:
        """释放会话执行权，唤醒队列下一个。"""
        if not self._enabled:
            return

        try:
            cond = self._conditions.setdefault(session_id, asyncio.Condition())
            async with cond:
                if self._active.get(session_id) == request_id:
                    del self._active[session_id]
                # 唤醒队列下一个（跳过已取消的请求，避免 promote 死请求导致会话卡死）
                q = self._queues.get(session_id)
                _next = None
                while q is not None and not q.empty():
                    cand = q.get_nowait()
                    if cand not in self._cancelled:
                        _next = cand
                        break
                if _next is not None:
                    self._active[session_id] = _next
                    cond.notify_all()
                else:
                    # 本会话已无活动请求且无存活等待者：清理字典条目，避免只增不清
                    if self._active.get(session_id) == request_id:
                        self._active.pop(session_id, None)
                    # acquire 对每个 session 都无条件建了 _conditions[session_id]，
                    # 故清理不看 q 是否为 None：队列不存在或已空都需清，否则单请求
                    # session 的 _conditions 残留（无队列路径 q is None 原被跳过）。
                    if q is None or q.empty():
                        self._queues.pop(session_id, None)
                        self._conditions.pop(session_id, None)
        except Exception:
            self._logger.warning(
                "coordination release failed session=%s request=%s",
                session_id,
                request_id,
                exc_info=True,
            )
        finally:
            self._stop_heartbeat(request_id)
            # P4-1：释放分布式/本地 lease（未持有则 no-op）
            try:
                await self._lease.release(session_id, request_id)
            except Exception:
                self._logger.warning(
                    "lease release failed session=%s request=%s",
                    session_id,
                    request_id,
                    exc_info=True,
                )
