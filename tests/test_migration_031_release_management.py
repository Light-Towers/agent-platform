"""031 迁移静态守门：Release Management 表、复合外键与不可变审计。"""

from pathlib import Path

import agent_runtime.migrations as migrations


def _sql(name: str) -> str:
    return (Path(migrations.__file__).parent / name).read_text(encoding="utf-8")


UP = _sql("031_release_management.up.sql")
DOWN = _sql("031_release_management.down.sql")


def test_up_creates_release_management_objects():
    for fragment in (
        "CREATE TABLE IF NOT EXISTS release_artifacts",
        "UNIQUE (tenant_id, release_id, artifact_hash)",
        "CREATE TABLE IF NOT EXISTS releases",
        "UNIQUE (tenant_id, release_id, environment)",
        "FOREIGN KEY (tenant_id, artifact_id) REFERENCES release_artifacts(tenant_id, id)",
        "CREATE TABLE IF NOT EXISTS release_deployments",
        "FOREIGN KEY (tenant_id, release_id, environment)",
        "UNIQUE (tenant_id, id, environment)",
        "REFERENCES releases(tenant_id, id, environment)",
        "CREATE TABLE IF NOT EXISTS release_audit_events",
        "environment  TEXT NOT NULL DEFAULT ''",
        "idx_release_audit_scope",
    ):
        assert fragment in UP, fragment
    assert UP.count("REFERENCES releases(tenant_id, id, environment)") == 2
    assert "REFERENCES releases(tenant_id, release_id, environment)" not in UP


def test_down_removes_only_release_objects():
    for table in ("release_artifacts", "releases", "release_deployments", "release_audit_events"):
        assert f"DROP TABLE IF EXISTS {table};" in DOWN
    for table in ("release_gates", "quality_scorecards", "evaluation_runs"):
        assert f"DROP TABLE IF EXISTS {table};" not in DOWN
