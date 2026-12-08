-- v32: Evaluation Worker Lease，避免多副本启动时误杀其他 Pod 正在执行的 Run。

ALTER TABLE evaluation_runs
    ADD COLUMN IF NOT EXISTS worker_id TEXT NOT NULL DEFAULT '',
    ADD COLUMN IF NOT EXISTS lease_until TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS heartbeat_at TIMESTAMPTZ;

CREATE INDEX IF NOT EXISTS idx_evaluation_runs_lease
    ON evaluation_runs (tenant_id, worker_id, lease_until);
