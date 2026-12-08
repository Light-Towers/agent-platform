-- v33: Scorecard 是某一 metric_version 下的部署快照。

ALTER TABLE quality_scorecards
    ADD COLUMN IF NOT EXISTS metric_version TEXT NOT NULL DEFAULT 'v1';

ALTER TABLE quality_scorecards
    DROP CONSTRAINT IF EXISTS uq_quality_scorecard_deployment;

ALTER TABLE quality_scorecards
    ADD CONSTRAINT uq_quality_scorecard_deployment
    UNIQUE (
        tenant_id, scope_key, environment, profile,
        window_start, window_end, deployment_id, image_digest,
        service_config_version, metric_version
    );
