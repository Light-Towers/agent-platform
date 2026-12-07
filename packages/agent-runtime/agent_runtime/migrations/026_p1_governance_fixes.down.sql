-- v26 down: 只回退 026 新增对象，恢复 025 的 active baseline 唯一键形状
-- 冲突预检：026 up 允许不同租户拥有同口径 baseline；若已发生，禁止回退到全局唯一键。
DO $$
BEGIN
  IF EXISTS (
    SELECT 1
    FROM evaluation_runs
    WHERE is_baseline = true
    GROUP BY dataset_sha256, evaluator_version, profile
    HAVING count(*) > 1
  ) THEN
    RAISE EXCEPTION '026 down blocked: cross-tenant or duplicate active baseline conflicts with 025 unique index';
  END IF;
END $$;

DROP INDEX IF EXISTS idx_evaluation_gate_run_type;

DROP INDEX IF EXISTS uq_evaluation_run_active_baseline;

CREATE UNIQUE INDEX IF NOT EXISTS uq_evaluation_run_active_baseline
    ON evaluation_runs (dataset_sha256, evaluator_version, profile)
    WHERE is_baseline = true;

ALTER TABLE evaluation_gate_results
    DROP CONSTRAINT IF EXISTS ck_evaluation_gate_result_type;

ALTER TABLE evaluation_gate_results
    DROP COLUMN IF EXISTS result_type;
