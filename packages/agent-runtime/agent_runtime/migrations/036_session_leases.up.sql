-- v36: 分布式 SessionCoordinator lease 表。
--
-- 用途：多副本 / 多 worker 部署时，用 DB 行级单飞替代进程内 InMemoryLeaseBackend，
-- 防止同一 session 的两个请求落到不同进程后并行写同一 checkpoint。
-- tenant_id 是唯一安全边界，与 session_id 组成复合主键，禁止跨租户碰撞。
-- 过期时间由 owner 写入并周期性续租；owner 崩溃后 expires_at 到期可被接管。
-- 注意：本表只解决“执行权竞争”，不解决跨进程 queue 唤醒；distributed + queue
-- 必须在应用启动期 fail-fast，不得伪装为已支持。

CREATE TABLE IF NOT EXISTS session_leases (
    tenant_id TEXT NOT NULL DEFAULT '',
    session_id TEXT NOT NULL,
    owner TEXT NOT NULL,
    expires_at TIMESTAMPTZ NOT NULL,
    PRIMARY KEY (tenant_id, session_id)
);

CREATE INDEX IF NOT EXISTS idx_session_leases_expires
    ON session_leases (expires_at);
