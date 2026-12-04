-- v23: 评测集成运行记录（run/case/score/gate_result）
--
-- 与 Langfuse 的分工：Langfuse 存 Experiment/Trace/Score；本组表只存平台侧
-- 归属与门禁判决（case↔trace↔score 映射），不复制 Trace 全文。
-- 遵循 018 旁置表惯例：不挂 organizations/users 外键；run_status 与 decision 分字段。

CREATE TABLE IF NOT EXISTS evaluation_runs (
    id                       TEXT PRIMARY KEY,
    tenant_id                TEXT NOT NULL DEFAULT '',
    git_commit               TEXT NOT NULL DEFAULT '',
    config_fingerprint       TEXT NOT NULL DEFAULT '',
    dataset_path             TEXT NOT NULL DEFAULT '',
    dataset_sha256           TEXT NOT NULL DEFAULT '',
    case_count               INTEGER NOT NULL DEFAULT 0,
    case_order_hash          TEXT NOT NULL DEFAULT '',
    schema_version           TEXT NOT NULL DEFAULT '',
    parser_version           TEXT NOT NULL DEFAULT '',
    config_version           TEXT NOT NULL DEFAULT '',
    evaluator_config_version TEXT NOT NULL DEFAULT '',
    policy_version           TEXT NOT NULL DEFAULT '',
    policy_hash              TEXT NOT NULL DEFAULT '',
    langfuse_experiment_id   TEXT NOT NULL DEFAULT '',
    langfuse_experiment_url  TEXT NOT NULL DEFAULT '',
    run_status               TEXT NOT NULL DEFAULT 'CREATED',
    metadata_snapshot        JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at               TIMESTAMPTZ NOT NULL DEFAULT now(),
    completed_at             TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS idx_evaluation_runs_scope
    ON evaluation_runs (tenant_id, created_at DESC);

CREATE TABLE IF NOT EXISTS evaluation_cases (
    id              TEXT PRIMARY KEY,
    tenant_id       TEXT NOT NULL DEFAULT '',
    run_id          TEXT NOT NULL REFERENCES evaluation_runs(id) ON DELETE CASCADE,
    dataset_item_id TEXT NOT NULL DEFAULT '',
    execution_id    TEXT NOT NULL DEFAULT '',
    trace_id        TEXT NOT NULL DEFAULT '',
    case_status     TEXT NOT NULL DEFAULT 'CREATED',
    error_code      TEXT NOT NULL DEFAULT '',
    latency_ms      DOUBLE PRECISION NOT NULL DEFAULT 0,
    attempt         INTEGER NOT NULL DEFAULT 1,
    output          JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_evaluation_cases_run ON evaluation_cases (run_id);
CREATE INDEX IF NOT EXISTS idx_evaluation_cases_trace ON evaluation_cases (trace_id);

CREATE TABLE IF NOT EXISTS evaluation_scores (
    id                       TEXT PRIMARY KEY,
    tenant_id                TEXT NOT NULL DEFAULT '',
    run_id                   TEXT NOT NULL REFERENCES evaluation_runs(id) ON DELETE CASCADE,
    case_id                  TEXT NOT NULL REFERENCES evaluation_cases(id) ON DELETE CASCADE,
    name                     TEXT NOT NULL,
    value                    DOUBLE PRECISION NOT NULL,
    metric_version           TEXT NOT NULL DEFAULT '',
    evaluator_config_version TEXT NOT NULL DEFAULT '',
    langfuse_score_id        TEXT NOT NULL DEFAULT '',
    score_id                 TEXT NOT NULL DEFAULT '',
    scored_at                TIMESTAMPTZ NOT NULL DEFAULT now(),
    persist_status           TEXT NOT NULL DEFAULT 'PENDING',
    metadata                 JSONB NOT NULL DEFAULT '{}'::jsonb
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_evaluation_score_identity
    ON evaluation_scores (run_id, case_id, name, score_id);

CREATE TABLE IF NOT EXISTS evaluation_gate_results (
    id            TEXT PRIMARY KEY,
    tenant_id     TEXT NOT NULL DEFAULT '',
    run_id        TEXT NOT NULL REFERENCES evaluation_runs(id) ON DELETE CASCADE,
    policy_version TEXT NOT NULL DEFAULT '',
    decision      TEXT NOT NULL,
    result_detail JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_evaluation_gate_run ON evaluation_gate_results (run_id);
