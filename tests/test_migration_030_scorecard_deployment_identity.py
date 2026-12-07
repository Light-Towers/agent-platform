"""030 迁移静态守门：Scorecard 快照唯一键包含部署身份。"""

from pathlib import Path

import agent_runtime.migrations as migrations


def _sql(name: str) -> str:
    return (Path(migrations.__file__).parent / name).read_text(encoding="utf-8")


UP = _sql("030_scorecard_deployment_identity.up.sql")
DOWN = _sql("030_scorecard_deployment_identity.down.sql")


def test_up_adds_deployment_aware_unique_key():
    for fragment in (
        "DROP CONSTRAINT IF EXISTS quality_scorecards_tenant_id_scope_key_environment_profile__key",
        "ADD CONSTRAINT uq_quality_scorecard_deployment",
        "tenant_id, scope_key, environment, profile,",
        "window_start, window_end, deployment_id, image_digest, service_config_version",
    ):
        assert fragment in UP, fragment


def test_down_restores_environment_window_key():
    assert "DROP CONSTRAINT IF EXISTS uq_quality_scorecard_deployment" in DOWN
    assert "UNIQUE (tenant_id, scope_key, environment, profile, window_start, window_end)" in DOWN
    for table in ("quality_scorecards", "release_gates", "evaluation_runs"):
        assert f"DROP TABLE IF EXISTS {table};" not in DOWN
