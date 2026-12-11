-- v34 down: 撤除任务级可观测性三表。
-- 索引（idx_task_*）随其表的 DROP 级联消失，不写显式 DROP INDEX（写了也是 no-op，
-- 反而让读者误以为索引可以脱离表存在）。三表删除顺序与 up 的创建顺序相反。
DROP TABLE IF EXISTS task_evidence;
DROP TABLE IF EXISTS task_events;
DROP TABLE IF EXISTS task_runs;
