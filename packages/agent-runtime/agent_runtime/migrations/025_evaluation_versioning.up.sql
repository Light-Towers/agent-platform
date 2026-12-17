-- v25: 评测 Run 版本化、baseline 标记、任务控制字段
-- 依赖 024；只增列与部分唯一索引，保证 024 存量可读。

ALTER TABLE evaluation_runs
    ADD COLUMN IF NOT EXISTS dataset_version TEXT NOT NULL DEFAULT 'golden.v1',
    ADD COLUMN IF NOT EXISTS evaluator_version TEXT NOT NULL DEFAULT '',
    ADD COLUMN IF NOT EXISTS agent_version TEXT NOT NULL DEFAULT '',
    ADD COLUMN IF NOT EXISTS image_digest TEXT NOT NULL DEFAULT '',
    ADD COLUMN IF NOT EXISTS profile TEXT NOT NULL DEFAULT 'router_quality_profile',
    ADD COLUMN IF NOT EXISTS is_baseline BOOLEAN NOT NULL DEFAULT false,
    ADD COLUMN IF NOT EXISTS cancel_requested BOOLEAN NOT NULL DEFAULT false,
    ADD COLUMN IF NOT EXISTS timeout_minutes INTEGER NOT NULL DEFAULT 30 CHECK (timeout_minutes > 0),
    ADD COLUMN IF NOT EXISTS completed_score_at TIMESTAMPTZ;

CREATE UNIQUE INDEX IF NOT EXISTS uq_evaluation_run_active_baseline
    ON evaluation_runs (dataset_sha256, evaluator_version, profile)
    WHERE is_baseline = true;
