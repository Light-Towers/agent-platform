"""029 迁移静态守门：表级唯一键与 Run 部署归属表。"""

from pathlib import Path

import agent_runtime.migrations as migrations


def _sql(name: str) -> str:
    return (Path(migrations.__file__).parent / name).read_text(encoding="utf-8")


UP = _sql("029_release_gate_final_audit.up.sql")
DOWN = _sql("029_release_gate_final_audit.down.sql")


def test_up_adds_constraint_and_deployment_table():
    for fragment in (
        "DROP INDEX IF EXISTS uq_release_gate_idempotency",
        "ADD CONSTRAINT uq_release_gate_idempotency",
        "UNIQUE (tenant_id, release_id, profile, candidate_fingerprint)",
        "CREATE TABLE IF NOT EXISTS evaluation_run_deployments",
        "FOREIGN KEY (tenant_id, run_id) REFERENCES evaluation_runs(tenant_id, id) ON DELETE CASCADE",
        "idx_eval_run_deployments_scope",
    ):
        assert fragment in UP, fragment


def test_down_reverts_only_029():
    assert "DROP TABLE IF EXISTS evaluation_run_deployments" in DOWN
    assert "DROP CONSTRAINT IF EXISTS uq_release_gate_idempotency" in DOWN
    assert "CREATE UNIQUE INDEX IF NOT EXISTS uq_release_gate_idempotency" in DOWN
    for table in ("release_gates", "evaluation_runs"):
        assert f"DROP TABLE IF EXISTS {table};" not in DOWN
