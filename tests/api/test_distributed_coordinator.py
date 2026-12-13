"""分布式 SessionCoordinator 装配策略。"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from agent_runtime.coordinator import PsycopgSessionLeaseBackend, SessionCoordinator
from agent_server.main import _build_session_coordinator


def _settings(runtime_mode="local", policy="queue", enabled=True):
    return SimpleNamespace(
        coordination_enabled=enabled,
        runtime_mode=runtime_mode,
        coordination_policy=policy,
    )


def test_local_queue_uses_inmemory_coordinator():
    coordinator = _build_session_coordinator(object(), _settings())
    assert isinstance(coordinator, SessionCoordinator)
    assert not isinstance(coordinator._lease, PsycopgSessionLeaseBackend)


def test_distributed_reject_uses_psycopg_lease():
    class _Pool:
        pass

    coordinator = _build_session_coordinator(
        _Pool(), _settings(runtime_mode="distributed", policy="reject")
    )
    assert isinstance(coordinator._lease, PsycopgSessionLeaseBackend)


def test_distributed_queue_fails_fast():
    with pytest.raises(RuntimeError, match="coordination_policy=queue"):
        _build_session_coordinator(
            object(), _settings(runtime_mode="distributed", policy="queue")
        )
