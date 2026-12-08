-- v31: Release Management — 发布对象、发布状态、部署记录与审计事件

CREATE TABLE IF NOT EXISTS release_artifacts (
    id             TEXT PRIMARY KEY,
    tenant_id      TEXT NOT NULL DEFAULT '',
    release_id     TEXT NOT NULL,
    git_rev        TEXT NOT NULL DEFAULT '',
    image_digest   TEXT NOT NULL DEFAULT '',
    config_version TEXT NOT NULL DEFAULT '',
    artifact_hash  TEXT NOT NULL,
    source         TEXT NOT NULL DEFAULT '',
    created_by     TEXT NOT NULL DEFAULT '',
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, id),
    UNIQUE (tenant_id, release_id, artifact_hash)
);

CREATE TABLE IF NOT EXISTS releases (
    id              TEXT PRIMARY KEY,
    tenant_id       TEXT NOT NULL DEFAULT '',
    release_id      TEXT NOT NULL,
    artifact_id     TEXT NOT NULL,
    environment     TEXT NOT NULL,
    gate_id         TEXT NOT NULL,
    approval_id     TEXT NOT NULL DEFAULT '',
    gate_fingerprint TEXT NOT NULL DEFAULT '',
    status          TEXT NOT NULL DEFAULT 'DRAFT',
    status_reason   TEXT NOT NULL DEFAULT '',
    requested_by    TEXT NOT NULL DEFAULT '',
    authorized_by   TEXT NOT NULL DEFAULT '',
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    authorized_at   TIMESTAMPTZ,
    finished_at     TIMESTAMPTZ,
    UNIQUE (tenant_id, id),
    UNIQUE (tenant_id, id, environment),
    UNIQUE (tenant_id, release_id, environment),
    FOREIGN KEY (tenant_id, artifact_id) REFERENCES release_artifacts(tenant_id, id) ON DELETE CASCADE,
    CHECK (status IN (
        'DRAFT','VALIDATING','BLOCKED','READY','AUTHORIZED','DEPLOYING',
        'DEPLOYED','FAILED','ROLLING_BACK','ROLLED_BACK','CANCELLED'
    ))
);

CREATE TABLE IF NOT EXISTS release_deployments (
    id             TEXT PRIMARY KEY,
    tenant_id      TEXT NOT NULL DEFAULT '',
    release_id     TEXT NOT NULL,
    deployment_id  TEXT NOT NULL,
    kind           TEXT NOT NULL,
    status         TEXT NOT NULL DEFAULT 'INTENTED',
    provider       TEXT NOT NULL DEFAULT 'manual',
    environment    TEXT NOT NULL DEFAULT '',
    image_digest   TEXT NOT NULL DEFAULT '',
    config_version TEXT NOT NULL DEFAULT '',
    result_detail  JSONB NOT NULL DEFAULT '{}'::jsonb,
    started_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at    TIMESTAMPTZ,
    UNIQUE (tenant_id, id),
    UNIQUE (tenant_id, release_id, deployment_id),
    FOREIGN KEY (tenant_id, release_id, environment)
        REFERENCES releases(tenant_id, id, environment) ON DELETE CASCADE,
    CHECK (kind IN ('DEPLOY','ROLLBACK','PROMOTE')),
    CHECK (status IN ('INTENTED','IN_PROGRESS','SUCCEEDED','FAILED','CANCELLED'))
);

CREATE TABLE IF NOT EXISTS release_audit_events (
    id           TEXT PRIMARY KEY,
    tenant_id    TEXT NOT NULL DEFAULT '',
    release_id   TEXT NOT NULL,
    environment  TEXT NOT NULL DEFAULT '',
    event_type   TEXT NOT NULL,
    actor        TEXT NOT NULL DEFAULT '',
    payload_hash TEXT NOT NULL,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, id),
    FOREIGN KEY (tenant_id, release_id, environment)
        REFERENCES releases(tenant_id, release_id, environment) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_release_audit_scope
    ON release_audit_events (tenant_id, release_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_releases_scope
    ON releases (tenant_id, environment, created_at DESC);
