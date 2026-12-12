-- v35: chat_files 表（对话上传文件问答，plan-chat-file-upload-history-2026-12-12）
--
-- 用户在会话里上传的文档（pdf/docx/txt/md）以 bytea 存共享 PG；只抽文本喂模型，不入知识库。
-- ref 不透明（chat-files/<tenant>/<session>/<uuid>.<ext>），租户隔离：tenant_id + ref 前缀双重约束。
-- name 保留用户原始文件名（历史 chip 显示）；content_type 记录上传的 MIME。

CREATE TABLE IF NOT EXISTS chat_files (
    ref           TEXT PRIMARY KEY,
    tenant_id     TEXT NOT NULL,
    session_id    TEXT NOT NULL,
    name          TEXT NOT NULL DEFAULT '',
    content       BYTEA NOT NULL,
    content_type  TEXT NOT NULL,
    byte_size     INTEGER NOT NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_chat_files_tenant_session ON chat_files (tenant_id, session_id);
CREATE INDEX IF NOT EXISTS idx_chat_files_created_at ON chat_files (created_at);
