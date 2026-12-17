-- v33 down: 恢复不含 metric_version 的部署快照唯一键
ALTER TABLE quality_scorecards
    DROP CONSTRAINT IF EXISTS uq_quality_scorecard_deployment;

ALTER TABLE quality_scorecards
    ADD CONSTRAINT uq_quality_scorecard_deployment
    UNIQUE (
        tenant_id, scope_key, environment, profile,
        window_start, window_end, deployment_id, image_digest, service_config_version
    );

ALTER TABLE quality_scorecards
    DROP COLUMN IF EXISTS metric_version;
