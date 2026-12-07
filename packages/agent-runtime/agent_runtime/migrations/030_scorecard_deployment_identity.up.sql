-- v30: Scorecard 是部署快照；把部署身份纳入唯一键，避免不同部署互相覆盖。

ALTER TABLE quality_scorecards
    DROP CONSTRAINT IF EXISTS quality_scorecards_tenant_id_scope_key_environment_profile__key;

ALTER TABLE quality_scorecards
    ADD CONSTRAINT uq_quality_scorecard_deployment
    UNIQUE (
        tenant_id, scope_key, environment, profile,
        window_start, window_end, deployment_id, image_digest, service_config_version
    );
