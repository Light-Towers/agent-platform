-- v24: 评测结果完整性（evidence_status / forensic_snapshot / Run Metric / 复合外键）
--
-- 本迁移只增对象/列/约束，不删除 023 的业务数据；down 只回退本文件新增对象。
-- 复合外键要求父表具备 (tenant_id, id) 唯一键；run_id 仍是全局主键。
--
-- langfuse_score_id 的 UNIQUE 采用「排除空串」的部分唯一索引：空串代表尚未回查到
-- 外部 Score 的待关联 Case Score，同一次 Run 的 6 条 Case Score 同时为空串是正常态；
-- 非空的外部 Score ID 在 run 内唯一（P0-0 冻结决策），重复/错绑由服务层按数据完整性报错。

-- evaluation_runs：证据完整性状态 + 复合外键所需的 (tenant_id, id) 唯一键
ALTER TABLE evaluation_runs
    ADD COLUMN IF NOT EXISTS evidence_status TEXT NOT NULL DEFAULT 'PENDING';

ALTER TABLE evaluation_runs
    ADD CONSTRAINT uq_evaluation_run_tenant_id UNIQUE (tenant_id, id);

-- evaluation_cases：逐 Case 版本指纹 + 复合外键
ALTER TABLE evaluation_cases
    ADD COLUMN IF NOT EXISTS forensic_snapshot JSONB NOT NULL DEFAULT '{}'::jsonb;

ALTER TABLE evaluation_cases
    ADD CONSTRAINT uq_evaluation_case_tenant_id UNIQUE (tenant_id, id);

ALTER TABLE evaluation_cases
    DROP CONSTRAINT IF EXISTS evaluation_cases_run_id_fkey;
ALTER TABLE evaluation_cases
    ADD CONSTRAINT fk_evaluation_cases_run_tenant
        FOREIGN KEY (tenant_id, run_id) REFERENCES evaluation_runs (tenant_id, id) ON DELETE CASCADE;

-- evaluation_run_metrics：Run 级汇总指标，与逐 Case Score 分表（无 case_id）
CREATE TABLE IF NOT EXISTS evaluation_run_metrics (
    id                       TEXT PRIMARY KEY,
    tenant_id                TEXT NOT NULL DEFAULT '',
    run_id                   TEXT NOT NULL,
    name                     TEXT NOT NULL CHECK (name <> ''),
    aggregate_value          DOUBLE PRECISION NOT NULL,
    sample_count             INTEGER NOT NULL DEFAULT 0 CHECK (sample_count >= 0),
    metric_version           TEXT NOT NULL DEFAULT '' CHECK (metric_version <> ''),
    evaluator_config_version TEXT NOT NULL DEFAULT '',
    statistics               JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at               TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_evaluation_run_metric_identity UNIQUE (run_id, name, metric_version),
    CONSTRAINT fk_evaluation_run_metrics_run_tenant
        FOREIGN KEY (tenant_id, run_id) REFERENCES evaluation_runs (tenant_id, id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_evaluation_run_metrics_run ON evaluation_run_metrics (run_id);

-- evaluation_scores：唯一键改用 metric_version（score_id 不再参与身份）；
-- 023 的旧唯一索引先删除，避免 upsert 冲突目标漂移。
DROP INDEX IF EXISTS uq_evaluation_score_identity;

ALTER TABLE evaluation_scores
    ADD CONSTRAINT uq_evaluation_score_identity_v2 UNIQUE (run_id, case_id, name, metric_version);

CREATE UNIQUE INDEX IF NOT EXISTS uq_evaluation_score_langfuse
    ON evaluation_scores (run_id, langfuse_score_id)
    WHERE langfuse_score_id <> '';

ALTER TABLE evaluation_scores
    DROP CONSTRAINT IF EXISTS evaluation_scores_run_id_fkey;
ALTER TABLE evaluation_scores
    DROP CONSTRAINT IF EXISTS evaluation_scores_case_id_fkey;
ALTER TABLE evaluation_scores
    ADD CONSTRAINT fk_evaluation_scores_run_tenant
        FOREIGN KEY (tenant_id, run_id) REFERENCES evaluation_runs (tenant_id, id) ON DELETE CASCADE;
ALTER TABLE evaluation_scores
    ADD CONSTRAINT fk_evaluation_scores_case_tenant
        FOREIGN KEY (tenant_id, case_id) REFERENCES evaluation_cases (tenant_id, id) ON DELETE CASCADE;

-- evaluation_gate_results：复合外键（门禁判决同样受租户边界约束）
ALTER TABLE evaluation_gate_results
    DROP CONSTRAINT IF EXISTS evaluation_gate_results_run_id_fkey;
ALTER TABLE evaluation_gate_results
    ADD CONSTRAINT fk_evaluation_gate_run_tenant
        FOREIGN KEY (tenant_id, run_id) REFERENCES evaluation_runs (tenant_id, id) ON DELETE CASCADE;
