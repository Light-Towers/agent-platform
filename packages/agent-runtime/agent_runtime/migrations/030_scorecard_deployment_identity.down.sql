-- v30 down: 恢复环境/窗口级唯一键
ALTER TABLE quality_scorecards
    DROP CONSTRAINT IF EXISTS uq_quality_scorecard_deployment;

ALTER TABLE quality_scorecards
    ADD CONSTRAINT quality_scorecards_tenant_id_scope_key_environment_profile__key
    UNIQUE (tenant_id, scope_key, environment, profile, window_start, window_end);
