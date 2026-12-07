-- v29 down: 恢复 028 的独立唯一索引，删除部署归属表
DROP TABLE IF EXISTS evaluation_run_deployments;

ALTER TABLE release_gates
    DROP CONSTRAINT IF EXISTS uq_release_gate_idempotency;

CREATE UNIQUE INDEX IF NOT EXISTS uq_release_gate_idempotency
    ON release_gates (tenant_id, release_id, profile, candidate_fingerprint);
