-- v34 down: 撤除任务级可观测性三表（含索引；索引随表 DROP 自动级联，显式列出以自明）。

DROP TABLE IF EXISTS task_evidence;
DROP INDEX IF EXISTS idx_task_evidence_tenant;

DROP TABLE IF EXISTS task_events;
DROP INDEX IF EXISTS idx_task_events_tenant;

DROP TABLE IF EXISTS task_runs;
DROP INDEX IF EXISTS idx_task_runs_session;
DROP INDEX IF EXISTS idx_task_runs_thread;
