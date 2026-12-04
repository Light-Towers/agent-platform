-- v24 down：只回退本文件新增的表/列/约束，保留 023 四表及其数据。
--
-- 顺序与 up 相反：先解除复合外键并恢复 023 的单列外键，再删唯一键/列/表。

ALTER TABLE evaluation_gate_results
    DROP CONSTRAINT IF EXISTS fk_evaluation_gate_run_tenant;
ALTER TABLE evaluation_gate_results
    ADD CONSTRAINT evaluation_gate_results_run_id_fkey
        FOREIGN KEY (run_id) REFERENCES evaluation_runs (id) ON DELETE CASCADE;

ALTER TABLE evaluation_scores
    DROP CONSTRAINT IF EXISTS fk_evaluation_scores_case_tenant;
ALTER TABLE evaluation_scores
    DROP CONSTRAINT IF EXISTS fk_evaluation_scores_run_tenant;
ALTER TABLE evaluation_scores
    ADD CONSTRAINT evaluation_scores_case_id_fkey
        FOREIGN KEY (case_id) REFERENCES evaluation_cases (id) ON DELETE CASCADE;
ALTER TABLE evaluation_scores
    ADD CONSTRAINT evaluation_scores_run_id_fkey
        FOREIGN KEY (run_id) REFERENCES evaluation_runs (id) ON DELETE CASCADE;

DROP INDEX IF EXISTS uq_evaluation_score_langfuse;
ALTER TABLE evaluation_scores
    DROP CONSTRAINT IF EXISTS uq_evaluation_score_identity_v2;
CREATE UNIQUE INDEX IF NOT EXISTS uq_evaluation_score_identity
    ON evaluation_scores (run_id, case_id, name, score_id);

DROP TABLE IF EXISTS evaluation_run_metrics;

ALTER TABLE evaluation_cases
    DROP CONSTRAINT IF EXISTS fk_evaluation_cases_run_tenant;
ALTER TABLE evaluation_cases
    ADD CONSTRAINT evaluation_cases_run_id_fkey
        FOREIGN KEY (run_id) REFERENCES evaluation_runs (id) ON DELETE CASCADE;
ALTER TABLE evaluation_cases
    DROP CONSTRAINT IF EXISTS uq_evaluation_case_tenant_id;
ALTER TABLE evaluation_cases
    DROP COLUMN IF EXISTS forensic_snapshot;

ALTER TABLE evaluation_runs
    DROP CONSTRAINT IF EXISTS uq_evaluation_run_tenant_id;
ALTER TABLE evaluation_runs
    DROP COLUMN IF EXISTS evidence_status;
