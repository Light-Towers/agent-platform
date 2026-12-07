-- v26: P1 收尾修复
-- 1) 区分 Run 自身 Gate 与手动 Compare 结果；
-- 2) active baseline 唯一键补 tenant_id；
-- 3) 为 gate 结果类型建立查询索引。

ALTER TABLE evaluation_gate_results
    ADD COLUMN IF NOT EXISTS result_type TEXT NOT NULL DEFAULT 'RUN_GATE';

ALTER TABLE evaluation_gate_results
    ADD CONSTRAINT ck_evaluation_gate_result_type
    CHECK (result_type IN ('RUN_GATE', 'COMPARE'));

DROP INDEX IF EXISTS uq_evaluation_run_active_baseline;

CREATE UNIQUE INDEX IF NOT EXISTS uq_evaluation_run_active_baseline
    ON evaluation_runs (tenant_id, dataset_sha256, evaluator_version, profile)
    WHERE is_baseline = true;

CREATE INDEX IF NOT EXISTS idx_evaluation_gate_run_type
    ON evaluation_gate_results (run_id, result_type, created_at DESC);
