"""025 迁移的静态形状守门（不连 PG；真 PG up/down 留部署清单 E2E）。"""

from pathlib import Path

import agent_runtime.migrations as migrations


def _sql(name: str) -> str:
    return (Path(migrations.__file__).parent / name).read_text(encoding="utf-8")


UP = _sql("025_evaluation_versioning.up.sql")
DOWN = _sql("025_evaluation_versioning.down.sql")


def test_up_adds_all_versioning_objects():
    for fragment in (
        "dataset_version TEXT NOT NULL DEFAULT 'golden.v1'",
        "evaluator_version TEXT NOT NULL DEFAULT ''",
        "agent_version TEXT NOT NULL DEFAULT ''",
        "image_digest TEXT NOT NULL DEFAULT ''",
        "profile TEXT NOT NULL DEFAULT 'router_quality_profile'",
        "is_baseline BOOLEAN NOT NULL DEFAULT false",
        "cancel_requested BOOLEAN NOT NULL DEFAULT false",
        "timeout_minutes INTEGER NOT NULL DEFAULT 30 CHECK (timeout_minutes > 0)",
        "completed_score_at TIMESTAMPTZ",
        "uq_evaluation_run_active_baseline",
        "WHERE is_baseline = true",
    ):
        assert fragment in UP, fragment


def test_up_is_idempotent():
    assert "ADD COLUMN IF NOT EXISTS" in UP
    assert "CREATE UNIQUE INDEX IF NOT EXISTS uq_evaluation_run_active_baseline" in UP


def test_down_reverts_only_025_objects():
    assert "DROP INDEX IF EXISTS uq_evaluation_run_active_baseline" in DOWN
    for column in (
        "dataset_version", "evaluator_version", "agent_version", "image_digest",
        "profile", "is_baseline", "cancel_requested", "timeout_minutes", "completed_score_at",
    ):
        assert f"DROP COLUMN IF EXISTS {column}" in DOWN, column
    for table in (
        "evaluation_runs", "evaluation_cases", "evaluation_scores", "evaluation_gate_results",
    ):
        assert f"DROP TABLE IF EXISTS {table};" not in DOWN, table
