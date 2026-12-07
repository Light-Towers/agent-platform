-- v29: P2 Final Audit Fix
-- 1) 把 release gate 幂等键从独立索引改为表级 UNIQUE，便于迁移静态检查识别；
-- 2) 为 Run 与 Deployment 建立可信归属表，供 Scorecard 过滤。

DROP INDEX IF EXISTS uq_release_gate_idempotency;

ALTER TABLE release_gates
    ADD CONSTRAINT uq_release_gate_idempotency
    UNIQUE (tenant_id, release_id, profile, candidate_fingerprint);

CREATE TABLE IF NOT EXISTS evaluation_run_deployments (
    id                     TEXT PRIMARY KEY,
    tenant_id              TEXT NOT NULL DEFAULT '',
    run_id                 TEXT NOT NULL,
    deployment_id          TEXT NOT NULL DEFAULT '',
    environment            TEXT NOT NULL DEFAULT '',
    image_digest           TEXT NOT NULL DEFAULT '',
    service_config_version TEXT NOT NULL DEFAULT '',
    provenance             TEXT NOT NULL DEFAULT 'UNVERIFIED',
    created_at             TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, run_id),
    FOREIGN KEY (tenant_id, run_id) REFERENCES evaluation_runs(tenant_id, id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_eval_run_deployments_scope
    ON evaluation_run_deployments (tenant_id, environment, deployment_id, service_config_version);
