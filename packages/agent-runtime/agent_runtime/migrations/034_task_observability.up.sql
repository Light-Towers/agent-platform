-- v34: 任务级可观测性持久化（任务过程回放：事件时间线 + 依据列表）
--
-- 三张表共享同一归属键（tenant_id / thread_id / request_id）：
--   · task_runs     —— 任务主记录（一次 /query 调用 = 一个任务；request_id 即 execution_id
--                      与 X-Trace-Id 响应头同源）。状态机 running → completed / failed / rejected。
--   · task_events   —— SSE 帧原始 payload（JSONB）。**刻意不物化展示文本**：前端回放时把
--                      payload 重喂给既有 applyFrame 归约器重建时间线/依据/答案，服务端与
--                      前端只有一套文案生成器（避免两处各自实现漂移）。
--   · task_evidence —— evidence 帧的结构化摘要（node/count/preview），供独立依据视图。
--
-- 幂等：task_events / task_evidence 以 UNIQUE (request_id, seq) + ON CONFLICT DO NOTHING
-- 保证同一请求的同一 seq 不会因重放/重复回调产生重复行；task_runs 以 request_id 主键
-- + ON CONFLICT 归属保护 upsert（同 conversations.py 的单语句判据，禁止先 SELECT 再 INSERT）。

CREATE TABLE IF NOT EXISTS task_runs (
    request_id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    thread_id TEXT NOT NULL,
    session_id TEXT NOT NULL DEFAULT '',
    user_id TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'running',
    question_preview TEXT NOT NULL DEFAULT '',
    answer_preview TEXT NOT NULL DEFAULT '',
    error TEXT NOT NULL DEFAULT '',
    started_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at TIMESTAMPTZ,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_task_runs_session
    ON task_runs (tenant_id, session_id, user_id, started_at);
CREATE INDEX IF NOT EXISTS idx_task_runs_thread
    ON task_runs (tenant_id, thread_id, started_at);

CREATE TABLE IF NOT EXISTS task_events (
    id BIGSERIAL PRIMARY KEY,
    request_id TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    thread_id TEXT NOT NULL,
    seq INTEGER NOT NULL,
    event TEXT NOT NULL,
    payload JSONB NOT NULL DEFAULT '{}',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (request_id, seq)
);

CREATE INDEX IF NOT EXISTS idx_task_events_tenant
    ON task_events (tenant_id, request_id, seq);

CREATE TABLE IF NOT EXISTS task_evidence (
    id BIGSERIAL PRIMARY KEY,
    request_id TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    thread_id TEXT NOT NULL,
    seq INTEGER NOT NULL,
    node TEXT NOT NULL DEFAULT '',
    count INTEGER NOT NULL DEFAULT 0,
    preview TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (request_id, seq)
);

CREATE INDEX IF NOT EXISTS idx_task_evidence_tenant
    ON task_evidence (tenant_id, request_id, seq);
