"""033 迁移静态守门：Scorecard 持久化身份包含 metric_version。"""

from pathlib import Path

import agent_runtime.migrations as migrations


def _sql(name: str) -> str:
    return (Path(migrations.__file__).parent / name).read_text(encoding="utf-8")


UP = _sql("033_scorecard_metric_version.up.sql")
DOWN = _sql("033_scorecard_metric_version.down.sql")


def test_up_adds_metric_version_to_identity():
    for fragment in (
        "ADD COLUMN IF NOT EXISTS metric_version TEXT NOT NULL DEFAULT 'v1'",
        "DROP CONSTRAINT IF EXISTS uq_quality_scorecard_deployment",
        "service_config_version, metric_version",
    ):
        assert fragment in UP, fragment


def test_down_restores_deployment_identity():
    assert "DROP COLUMN IF EXISTS metric_version" in DOWN
    assert "service_config_version\n    );" in DOWN
    assert "DROP TABLE IF EXISTS quality_scorecards" not in DOWN
