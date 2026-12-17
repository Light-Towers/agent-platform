-- v25 down: 只删除 025 新增对象，不删除 023/024 数据与结构
DROP INDEX IF EXISTS uq_evaluation_run_active_baseline;

ALTER TABLE evaluation_runs
    DROP COLUMN IF EXISTS completed_score_at,
    DROP COLUMN IF EXISTS timeout_minutes,
    DROP COLUMN IF EXISTS cancel_requested,
    DROP COLUMN IF EXISTS is_baseline,
    DROP COLUMN IF EXISTS profile,
    DROP COLUMN IF EXISTS image_digest,
    DROP COLUMN IF EXISTS agent_version,
    DROP COLUMN IF EXISTS evaluator_version,
    DROP COLUMN IF EXISTS dataset_version;
