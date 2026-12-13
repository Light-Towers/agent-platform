"""psycopg3 兼容 session lease 后端：单飞、释放与 coordinator 接入。"""

from __future__ import annotations

import time
from contextlib import asynccontextmanager

import pytest
from agent_runtime.coordinator import PsycopgSessionLeaseBackend, SessionCoordinator


class _Result:
    def __init__(self, row):
        self._row = row

    async def fetchone(self):
        return self._row


class _Conn:
    def __init__(self, store: dict):
        self.store = store

    async def execute(self, sql, params=None):
        if sql.lstrip().upper().startswith("INSERT"):
            _tenant_id, session_id, owner, ttl, _owner2, _ttl2 = params
            cur = self.store.get(session_id)
            if cur is None or cur[1] < time.time():
                self.store[session_id] = (owner, time.time() + float(ttl))
                return _Result((owner,))
            return _Result(None)
        if sql.lstrip().upper().startswith("DELETE"):
            _tenant_id, session_id, owner = params
            cur = self.store.get(session_id)
            if cur and cur[0] == owner:
                self.store.pop(session_id, None)
            return _Result(None)
        raise AssertionError(sql)


class _Pool:
    def __init__(self):
        self.store = {}

    @asynccontextmanager
    async def connection(self):
        yield _Conn(self.store)


@pytest.mark.asyncio
async def test_psycopg_lease_single_flight_and_release():
    backend = PsycopgSessionLeaseBackend(_Pool())
    assert await backend.try_acquire("s", "r1", 30) is True
    assert await backend.try_acquire("s", "r2", 30) is False
    await backend.release("s", "r1")
    assert await backend.try_acquire("s", "r2", 30) is True


@pytest.mark.asyncio
async def test_psycopg_lease_coordinator_reject_policy():
    coordinator = SessionCoordinator(
        policy="reject", lease_backend=PsycopgSessionLeaseBackend(_Pool())
    )
    assert (await coordinator.acquire("s", "r1")).decision_type == "serialize"
    assert (await coordinator.acquire("s", "r2")).decision_type == "reject"
    await coordinator.release("s", "r1")
    assert (await coordinator.acquire("s", "r3")).decision_type == "serialize"
