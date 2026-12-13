"""分布式 coordinator fail-closed / heartbeat / fence 回归。"""

from __future__ import annotations

import asyncio

import pytest
from agent_runtime.coordinator import (
    CoordinationLeaseLost,
    CoordinationUnavailable,
    SessionCoordinator,
)


class _BrokenBackend:
    async def try_acquire(self, session_id, owner, ttl):
        raise RuntimeError("coordinator down")

    async def release(self, session_id, owner):
        return None

    async def renew(self, session_id, owner, ttl):
        return True

    async def fencing_token(self, session_id, owner):
        return owner


class _ExpiringBackend:
    def __init__(self):
        self.owner = None
        self.renew_ok = True

    async def try_acquire(self, session_id, owner, ttl):
        if self.owner is not None:
            return False
        self.owner = owner
        return True

    async def release(self, session_id, owner):
        if self.owner == owner:
            self.owner = None

    async def renew(self, session_id, owner, ttl):
        return self.renew_ok and self.owner == owner

    async def fencing_token(self, session_id, owner):
        return self.owner if self.owner == owner else None


@pytest.mark.asyncio
async def test_distributed_coordinator_exception_fails_closed():
    coord = SessionCoordinator(policy="reject", fail_closed=True, lease_backend=_BrokenBackend())
    with pytest.raises(CoordinationUnavailable):
        await coord.acquire("s", "r")


@pytest.mark.asyncio
async def test_single_node_exception_still_degrades():
    coord = SessionCoordinator(policy="reject", fail_closed=False, lease_backend=_BrokenBackend())
    decision = await coord.acquire("s", "r")
    assert decision.decision_type == "serialize"


@pytest.mark.asyncio
async def test_lease_heartbeat_failure_fences_old_owner():
    backend = _ExpiringBackend()
    coord = SessionCoordinator(
        policy="reject", fail_closed=True, lease_backend=backend,
        lease_ttl=1.0, lease_heartbeat_interval=0.01,
    )
    decision = await coord.acquire("s", "r1")
    assert decision.decision_type == "serialize"
    await coord.assert_fence("s", "r1")

    backend.renew_ok = False
    await asyncio.sleep(0.05)
    with pytest.raises(CoordinationLeaseLost):
        await coord.assert_fence("s", "r1")
    await coord.release("s", "r1")


@pytest.mark.asyncio
async def test_lease_takeover_fences_old_owner():
    backend = _ExpiringBackend()
    coord = SessionCoordinator(
        policy="reject", fail_closed=True, lease_backend=backend,
        lease_heartbeat_interval=None,
    )
    assert (await coord.acquire("s", "r1")).decision_type == "serialize"
    await coord.release("s", "r1")

    assert (await coord.acquire("s", "r2")).decision_type == "serialize"
    with pytest.raises(CoordinationLeaseLost):
        await coord.assert_fence("s", "r1")
    await coord.release("s", "r2")
