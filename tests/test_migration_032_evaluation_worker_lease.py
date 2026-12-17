"""032 迁移静态守门：Evaluation Worker Lease 字段与索引。"""

from pathlib import Path

import agent_runtime.migrations as migrations


def _sql(name: str) -> str:
    return (Path(migrations.__file__).parent / name).read_text(encoding="utf-8")


UP = _sql("032_evaluation_worker_lease.up.sql")
DOWN = _sql("032_evaluation_worker_lease.down.sql")


def test_up_adds_lease_columns_and_index():
    for fragment in (
        "ADD COLUMN IF NOT EXISTS worker_id TEXT NOT NULL DEFAULT ''",
        "ADD COLUMN IF NOT EXISTS lease_until TIMESTAMPTZ",
        "ADD COLUMN IF NOT EXISTS heartbeat_at TIMESTAMPTZ",
        "CREATE INDEX IF NOT EXISTS idx_evaluation_runs_lease",
        "(tenant_id, worker_id, lease_until)",
    ):
        assert fragment in UP, fragment


def test_down_removes_only_lease_objects():
    assert "DROP INDEX IF EXISTS idx_evaluation_runs_lease" in DOWN
    assert "DROP COLUMN IF EXISTS worker_id" in DOWN
    assert "DROP COLUMN IF EXISTS lease_until" in DOWN
    assert "DROP COLUMN IF EXISTS heartbeat_at" in DOWN
    assert "DROP TABLE IF EXISTS evaluation_runs" not in DOWN
