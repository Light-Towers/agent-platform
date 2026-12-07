"""028 迁移静态守门：Release Gate / Scorecard / Approval 表与幂等键。"""

from pathlib import Path

import agent_runtime.migrations as migrations


def _sql(name: str) -> str:
    return (Path(migrations.__file__).parent / name).read_text(encoding="utf-8")


UP = _sql("028_release_quality_governance.up.sql")
DOWN = _sql("028_release_quality_governance.down.sql")


def test_up_creates_release_governance_objects():
    for fragment in (
        "CREATE TABLE IF NOT EXISTS release_gates",
        "compare_result_id",
        "deployment_id",
        "deployment_timestamp",
        "service_config_version",
        "uq_release_gate_idempotency",
        "(tenant_id, release_id, profile, candidate_fingerprint)",
        "UNIQUE (tenant_id, id)",
        "FOREIGN KEY (tenant_id, gate_id) REFERENCES release_gates(tenant_id, id) ON DELETE CASCADE",
        "(tenant_id, scope_key, environment, profile, window_start, window_end)",
        "CREATE TABLE IF NOT EXISTS release_gate_evidence",
        "evidence_table",
        "evidence_id",
        "evidence_hash",
        "CREATE TABLE IF NOT EXISTS quality_scorecards",
        "source_run_ids",
        "CREATE TABLE IF NOT EXISTS quality_approvals",
        "ACCEPTED_WITH_RISK",
    ):
        assert fragment in UP, fragment


def test_down_only_drops_028_tables():
    for table in ("release_gates", "release_gate_evidence", "quality_scorecards", "quality_approvals"):
        assert f"DROP TABLE IF EXISTS {table};" in DOWN
    for table in ("evaluation_runs", "evaluation_gate_results", "episodic_memories"):
        assert f"DROP TABLE IF EXISTS {table};" not in DOWN
