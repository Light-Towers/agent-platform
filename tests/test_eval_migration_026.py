"""026 迁移静态守门：Gate 结果类型与租户级 baseline 唯一键。"""

from pathlib import Path

import agent_runtime.migrations as migrations


def _sql(name: str) -> str:
    return (Path(migrations.__file__).parent / name).read_text(encoding="utf-8")


UP = _sql("026_p1_governance_fixes.up.sql")
DOWN = _sql("026_p1_governance_fixes.down.sql")


def test_up_adds_gate_result_type_and_tenant_baseline_index():
    for fragment in (
        "ADD COLUMN IF NOT EXISTS result_type TEXT NOT NULL DEFAULT 'RUN_GATE'",
        "ck_evaluation_gate_result_type",
        "result_type IN ('RUN_GATE', 'COMPARE')",
        "DROP INDEX IF EXISTS uq_evaluation_run_active_baseline",
        "ON evaluation_runs (tenant_id, dataset_sha256, evaluator_version, profile)",
        "WHERE is_baseline = true",
        "idx_evaluation_gate_run_type",
    ):
        assert fragment in UP, fragment


def test_down_restores_025_shape_and_removes_result_type():
    assert "026 down blocked" in DOWN
    assert "HAVING count(*) > 1" in DOWN
    assert "DROP INDEX IF EXISTS idx_evaluation_gate_run_type" in DOWN
    assert "DROP COLUMN IF EXISTS result_type" in DOWN
    assert "DROP CONSTRAINT IF EXISTS ck_evaluation_gate_result_type" in DOWN
    assert "ON evaluation_runs (dataset_sha256, evaluator_version, profile)" in DOWN
