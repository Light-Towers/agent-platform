-- v32 down: 删除 Worker Lease 字段与索引
DROP INDEX IF EXISTS idx_evaluation_runs_lease;
ALTER TABLE evaluation_runs
    DROP COLUMN IF EXISTS worker_id,
    DROP COLUMN IF EXISTS lease_until,
    DROP COLUMN IF EXISTS heartbeat_at;
