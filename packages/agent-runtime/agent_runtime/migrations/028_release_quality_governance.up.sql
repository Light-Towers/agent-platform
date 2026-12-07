-- v28: Release Gate / Quality Scorecard / Approval 审计表
-- 依赖 026/027；只新增对象，不复制原始证据。

CREATE TABLE IF NOT EXISTS release_gates (
    id                      TEXT PRIMARY KEY,
    tenant_id               TEXT NOT NULL DEFAULT '',
    release_id              TEXT NOT NULL,
    candidate_git_rev       TEXT NOT NULL DEFAULT '',
    image_digest            TEXT NOT NULL DEFAULT '',
    profile                 TEXT NOT NULL DEFAULT 'router_quality_profile',
    dataset_sha256          TEXT NOT NULL DEFAULT '',
    evaluator_version       TEXT NOT NULL DEFAULT '',
    candidate_run_id        TEXT NOT NULL DEFAULT '',
    baseline_run_id         TEXT NOT NULL DEFAULT '',
    compare_result_id       TEXT NOT NULL DEFAULT '',
    environment             TEXT NOT NULL DEFAULT 'staging',
    deployment_id           TEXT NOT NULL DEFAULT '',
    deployment_timestamp    TIMESTAMPTZ,
    service_config_version  TEXT NOT NULL DEFAULT '',
    candidate_fingerprint   TEXT NOT NULL DEFAULT '',
    decision                TEXT NOT NULL DEFAULT 'PENDING',
    reasons                 JSONB NOT NULL DEFAULT '[]'::jsonb,
    created_at              TIMESTAMPTZ NOT NULL DEFAULT now(),
    decided_at              TIMESTAMPTZ,
    UNIQUE (tenant_id, id)
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_release_gate_idempotency
    ON release_gates (tenant_id, release_id, profile, candidate_fingerprint);
CREATE INDEX IF NOT EXISTS idx_release_gates_scope
    ON release_gates (tenant_id, environment, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_release_gates_candidate
    ON release_gates (tenant_id, candidate_run_id);

CREATE TABLE IF NOT EXISTS release_gate_evidence (
    id              TEXT PRIMARY KEY,
    tenant_id       TEXT NOT NULL DEFAULT '',
    gate_id         TEXT NOT NULL,
    evidence_type   TEXT NOT NULL,
    evidence_table  TEXT NOT NULL,
    evidence_id     TEXT NOT NULL,
    evidence_hash   TEXT NOT NULL DEFAULT '',
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (gate_id, evidence_type, evidence_table, evidence_id),
    FOREIGN KEY (tenant_id, gate_id) REFERENCES release_gates(tenant_id, id) ON DELETE CASCADE
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_release_gate_evidence_tenant
    ON release_gate_evidence (tenant_id, id);

CREATE TABLE IF NOT EXISTS quality_scorecards (
    id                     TEXT PRIMARY KEY,
    tenant_id              TEXT NOT NULL DEFAULT '',
    scope_key              TEXT NOT NULL,
    environment            TEXT NOT NULL,
    profile                TEXT NOT NULL DEFAULT 'router_quality_profile',
    deployment_id          TEXT NOT NULL DEFAULT '',
    image_digest           TEXT NOT NULL DEFAULT '',
    service_config_version TEXT NOT NULL DEFAULT '',
    window_start           TIMESTAMPTZ NOT NULL,
    window_end             TIMESTAMPTZ NOT NULL,
    snapshot               JSONB NOT NULL DEFAULT '{}'::jsonb,
    source_run_ids         JSONB NOT NULL DEFAULT '[]'::jsonb,
    computed_at            TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, scope_key, environment, profile, window_start, window_end)
);

CREATE TABLE IF NOT EXISTS quality_approvals (
    id            TEXT PRIMARY KEY,
    tenant_id     TEXT NOT NULL DEFAULT '',
    gate_id       TEXT NOT NULL,
    actor         TEXT NOT NULL,
    state         TEXT NOT NULL,
    reason        TEXT NOT NULL DEFAULT '',
    evidence_hash TEXT NOT NULL DEFAULT '',
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (state IN ('PENDING', 'APPROVED', 'REJECTED', 'ACCEPTED_WITH_RISK')),
    FOREIGN KEY (tenant_id, gate_id) REFERENCES release_gates(tenant_id, id) ON DELETE CASCADE
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_quality_approval_tenant
    ON quality_approvals (tenant_id, id);
CREATE INDEX IF NOT EXISTS idx_quality_approval_gate
    ON quality_approvals (tenant_id, gate_id, created_at DESC);
