"""024 迁移的静态形状守门（不连 PG；真 PG 兼容性留部署清单 E2E）。

守住 P0-1 的可逆性契约：up 只新增 024 对象，down 只回退这些对象并恢复 023
的单列外键，不能顺手删 023 的四张表。
"""

from pathlib import Path

import agent_runtime.migrations as migrations


def _sql(name: str) -> str:
    path = Path(migrations.__file__).parent / name
    return path.read_text(encoding="utf-8")


UP = _sql("024_evaluation_integrity.up.sql")
DOWN = _sql("024_evaluation_integrity.down.sql")


def test_up_adds_all_integrity_objects():
    for fragment in (
        "evidence_status TEXT NOT NULL DEFAULT 'PENDING'",
        "uq_evaluation_run_tenant_id UNIQUE (tenant_id, id)",
        "forensic_snapshot JSONB NOT NULL DEFAULT '{}'::jsonb",
        "CREATE TABLE IF NOT EXISTS evaluation_run_metrics",
        "sample_count >= 0",
        "uq_evaluation_run_metric_identity UNIQUE (run_id, name, metric_version)",
        "uq_evaluation_score_identity_v2 UNIQUE (run_id, case_id, name, metric_version)",
        "uq_evaluation_score_langfuse",
        "WHERE langfuse_score_id <> ''",
        "fk_evaluation_cases_run_tenant",
        "fk_evaluation_scores_run_tenant",
        "fk_evaluation_scores_case_tenant",
        "fk_evaluation_gate_run_tenant",
    ):
        assert fragment in UP, fragment


def test_up_is_idempotent_for_new_objects():
    assert "ADD COLUMN IF NOT EXISTS evidence_status" in UP
    assert "ADD COLUMN IF NOT EXISTS forensic_snapshot" in UP
    assert "CREATE TABLE IF NOT EXISTS evaluation_run_metrics" in UP
    assert "CREATE UNIQUE INDEX IF NOT EXISTS uq_evaluation_score_langfuse" in UP
    assert "DROP INDEX IF EXISTS uq_evaluation_score_identity" in UP


def test_down_reverts_only_024_objects_and_restores_023_foreign_keys():
    assert "DROP TABLE IF EXISTS evaluation_run_metrics" in DOWN
    assert "DROP COLUMN IF EXISTS evidence_status" in DOWN
    assert "DROP COLUMN IF EXISTS forensic_snapshot" in DOWN
    assert "DROP CONSTRAINT IF EXISTS uq_evaluation_run_tenant_id" in DOWN
    assert "DROP CONSTRAINT IF EXISTS uq_evaluation_score_identity_v2" in DOWN
    assert "DROP INDEX IF EXISTS uq_evaluation_score_langfuse" in DOWN
    for fk in (
        "evaluation_cases_run_id_fkey",
        "evaluation_scores_run_id_fkey",
        "evaluation_scores_case_id_fkey",
        "evaluation_gate_results_run_id_fkey",
    ):
        assert fk in DOWN, fk
    # down 不得删除 023 的四张表
    for table in (
        "evaluation_runs",
        "evaluation_cases",
        "evaluation_scores",
        "evaluation_gate_results",
    ):
        assert f"DROP TABLE IF EXISTS {table};" not in DOWN, table
